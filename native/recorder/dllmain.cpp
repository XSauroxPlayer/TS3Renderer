// dllmain.cpp - TS3Rec.asi: records the final bone matrices of every animated object the game draws, frame by frame.
// DllMain only starts the control thread. The control thread checks the TS3W.exe build, hooks ObjectUpdate,
// BuildWorldMatrices and every pose node's Evaluate with MinHook, then polls the output folder: record.txt ("<seconds> [label]") starts a recording
// into <folder>\<time>[_label].ts3rec (or into the folder named by output.txt), stop.txt or the time limit ends it. Script mods drive it with export files
// (TakeProbeCommands). Format: Recorder.h, reader: tools/ts3rec.py.
#include <windows.h>
#include <shlobj.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <algorithm>
#include <string>
#include <vector>
#include "MinHook.h"
#include "Recorder.h"
#include "Background.h"

using namespace ts3rec;

namespace {

char gDir[MAX_PATH];
char gOutDir[MAX_PATH];    // where recordings go: gDir, or the folder named on the first line of gDir\output.txt
HANDLE gLog = INVALID_HANDLE_VALUE;
CRITICAL_SECTION gLogLock;

void Log(const char* fmt, ...) {
    if (gLog == INVALID_HANDLE_VALUE) return;
    char buf[1024];
    SYSTEMTIME st; GetLocalTime(&st);
    int n = _snprintf_s(buf, sizeof(buf), _TRUNCATE, "%04d-%02d-%02d %02d:%02d:%02d.%03d ", st.wYear, st.wMonth,
                        st.wDay, st.wHour, st.wMinute, st.wSecond, st.wMilliseconds);
    va_list ap; va_start(ap, fmt);
    int m = _vsnprintf_s(buf + n, sizeof(buf) - n, _TRUNCATE, fmt, ap);
    va_end(ap);
    n += m < 0 ? (int)strlen(buf + n) : m;
    if (n > (int)sizeof(buf) - 3) n = (int)sizeof(buf) - 3;
    buf[n++] = '\r'; buf[n++] = '\n';
    EnterCriticalSection(&gLogLock);
    DWORD written; WriteFile(gLog, buf, (DWORD)n, &written, NULL);
    LeaveCriticalSection(&gLogLock);
}

// ---- output file: one buffer, one lock, flushed by the control thread and when full ----
constexpr DWORD kBufSize = 8u << 20;
CRITICAL_SECTION gOutLock;
HANDLE gOut = INVALID_HANDLE_VALUE;
BYTE* gBuf = NULL;
DWORD gBufLen = 0;
uint64_t gOutBytes = 0;
uint32_t gPoseSeq = 0, gRigs = 0, gObjs = 0;
volatile LONG gRecording = 0;
bool gSelfTest = false;

void FlushLocked() {
    if (gOut != INVALID_HANDLE_VALUE && gBufLen) { DWORD w; WriteFile(gOut, gBuf, gBufLen, &w, NULL); }
    gBufLen = 0;
}

void AppendLocked(const void* p, DWORD n) {
    if (gBufLen + n > kBufSize) FlushLocked();
    if (n > kBufSize) { DWORD w; WriteFile(gOut, p, n, &w, NULL); }
    else { memcpy(gBuf + gBufLen, p, n); gBufLen += n; }
    gOutBytes += n;
}

void ChunkLocked(uint32_t tag, const void* a, DWORD na, const void* b = NULL, DWORD nb = 0, const void* c = NULL,
                 DWORD nc = 0) {
    uint32_t head[2] = { tag, na + nb + nc };
    AppendLocked(head, sizeof(head));
    if (na) AppendLocked(a, na);
    if (nb) AppendLocked(b, nb);
    if (nc) AppendLocked(c, nc);
}

uint64_t Qpc() { LARGE_INTEGER t; QueryPerformanceCounter(&t); return (uint64_t)t.QuadPart; }

// Pointers already dumped in this recording (RIG and OBJ chunks are written once per pointer).
constexpr int kSeenSlots = 8192;
uintptr_t gSeenRig[kSeenSlots], gSeenObj[kSeenSlots];
bool FirstSeenLocked(uintptr_t* set, uintptr_t p) {
    for (int i = (int)((p >> 4) % kSeenSlots), k = 0; k < kSeenSlots; ++k, i = (i + 1) % kSeenSlots) {
        if (set[i] == p) return false;
        if (!set[i]) { set[i] = p; return true; }
    }
    return false;  // full: stop dumping new pointers
}

bool SafeCopy(void* dst, const void* src, size_t n) {
    __try { memcpy(dst, src, n); return true; }
    __except (EXCEPTION_EXECUTE_HANDLER) { memset(dst, 0, n); return false; }
}

// ---- hooks ----
struct UpdateCtx {
    uint32_t simFrame; float interp; uint32_t obj; uint32_t comp; UpdateCtx* outer;
    bool traced; uint32_t update, nextEnter, depth;
};

// Objects whose pose tree is traced (TREE and NODE chunks): script ObjectIds from "trace <hex id>", or all objects
// after "trace *". Cleared when a recording starts.
constexpr int kMaxTraced = 16;
volatile uint64_t gTraced[kMaxTraced];
volatile LONG gTracedCount = 0, gTraceAll = 0;
volatile LONG gUpdateSeq = 0;
uint32_t gTrees = 0, gNodes = 0, gAdditives = 0, gTargets = 0;
volatile LONG gSimFrame = (LONG)kNoFrame;
uint32_t gFrames = 0, gJazz = 0, gAnims = 0, gSteps = 0, gInside = 0;

bool IsTraced(uint32_t obj) {
    if (gTraceAll) return true;
    LONG n = gTracedCount;
    uint64_t id = 0;
    if (!n || !obj || !SafeCopy(&id, (BYTE*)(uintptr_t)obj + kObjScriptId, 8) || !id) return false;
    for (LONG i = 0; i < n; ++i)
        if (gTraced[i] == id) return true;
    return false;
}

// The object's record in a FrameDB stream, from the cursor: int32 size, then the body. 0 bytes when unreadable.
uint32_t StreamRecord(int* stream, BYTE* out) {
    int head[4];
    if (!stream || !SafeCopy(head, stream, sizeof(head)) || head[kStreamCursor] >= 0) return 0;
    const BYTE* at = (const BYTE*)(uintptr_t)(uint32_t)head[kStreamBase] + 1 + head[kStreamCursor];
    uint32_t left = (uint32_t)-head[kStreamCursor], size = 0;
    if (left < 4 || !SafeCopy(&size, at, 4)) return 0;
    uint32_t n = size < left - 4 ? size + 4 : left;
    if (n > kMaxTreeBytes) n = kMaxTreeBytes;
    return SafeCopy(out, at, n) ? n : 0;
}

void RecordTree(const UpdateCtx& ctx, int* cur, int* prev) {
    static BYTE buf[2][kMaxTreeBytes];   // used under gOutLock only
    EnterCriticalSection(&gOutLock);
    if (gOut != INVALID_HANDLE_VALUE && gRecording) {
        TreeHeader h = { Qpc(), GetCurrentThreadId(), ctx.simFrame, ctx.interp, ctx.obj, ctx.update,
                         StreamRecord(cur, buf[0]), StreamRecord(prev, buf[1]) };
        ChunkLocked(kTagTree, &h, sizeof(h), buf[0], h.curBytes, buf[1], h.prevBytes);
        ++gTrees;
    }
    LeaveCriticalSection(&gOutLock);
}
DWORD gTls = TLS_OUT_OF_INDEXES;
volatile LONG gUpdateCalls = 0, gBuildCalls = 0;

typedef int(__cdecl* ObjectUpdateFn)(uint32_t, int*, int*, float, int*);
typedef void(__fastcall* BuildFn)(void*, void*, void*);  // __thiscall(rs, pose) seen as __fastcall(rs, edx, pose)
ObjectUpdateFn gOrigUpdate = NULL;
BuildFn gOrigBuild = NULL;

uint32_t QueryComponent(int* obj) {
    __try {
        typedef void*(__fastcall* QueryFn)(void*, void*, uint32_t);
        QueryFn q = *(QueryFn*)(*(BYTE**)obj + kObjVtQuery);
        return (uint32_t)(uintptr_t)q(obj, NULL, kIidAnimComponent);
    } __except (EXCEPTION_EXECUTE_HANDLER) { return 0; }
}

int __cdecl HookObjectUpdate(uint32_t simFrame, int* cur, int* prev, float interp, int* obj) {
    InterlockedIncrement(&gUpdateCalls);
    if (!gRecording) return gOrigUpdate(simFrame, cur, prev, interp, obj);
    UpdateCtx ctx = { simFrame, interp, (uint32_t)(uintptr_t)obj, obj ? QueryComponent(obj) : 0,
                      (UpdateCtx*)TlsGetValue(gTls), IsTraced((uint32_t)(uintptr_t)obj), 0, 0, 0 };
    if (ctx.traced) {
        ctx.update = (uint32_t)InterlockedIncrement(&gUpdateSeq) - 1;
        RecordTree(ctx, cur, prev);
    }
    TlsSetValue(gTls, &ctx);
    int r = gOrigUpdate(simFrame, cur, prev, interp, obj);
    TlsSetValue(gTls, ctx.outer);
    return r;
}

void RecordPose(void* rs, const UpdateCtx* ctx) {
    PoseHeader h = {};
    h.qpc = Qpc();
    h.thread = GetCurrentThreadId();
    h.simFrame = ctx ? ctx->simFrame : kNoFrame;
    h.interp = ctx ? ctx->interp : 0.0f;
    h.obj = ctx ? ctx->obj : 0;
    h.comp = ctx ? ctx->comp : 0;
    h.renderState = (uint32_t)(uintptr_t)rs;
    h.update = ctx && ctx->traced ? ctx->update : kNoFrame;
    if (h.obj) SafeCopy(h.objId, (BYTE*)(uintptr_t)h.obj + kObjIdLo, 8);
    if (h.comp) {
        SafeCopy(h.compId, (BYTE*)(uintptr_t)h.comp + kObjIdLo, 8);
        SafeCopy(h.world, (BYTE*)(uintptr_t)h.comp + kCompWorld, sizeof(h.world));
    }
    uint32_t mats = 0, begin = 0, end = 0;
    if (!SafeCopy(&h.rig, (BYTE*)rs + kRsRig, 4) || !SafeCopy(&mats, (BYTE*)rs + kRsMatrices, 4) || !h.rig || !mats)
        return;
    if (!SafeCopy(&begin, (BYTE*)(uintptr_t)h.rig + kRigBonesBegin, 4) ||
        !SafeCopy(&end, (BYTE*)(uintptr_t)h.rig + kRigBonesEnd, 4) || end < begin)
        return;
    h.nBones = (end - begin) / kBoneEntry;
    if (!h.nBones || h.nBones > kMaxBones) return;
    static float matBuf[kMaxBones * 16];   // used under gOutLock only
    EnterCriticalSection(&gOutLock);
    if (gOut != INVALID_HANDLE_VALUE && gRecording) {
        if (FirstSeenLocked(gSeenRig, h.rig)) {
            static BYTE rigBuf[kRigHeadBytes + kMaxBones * kBoneEntry];
            RigHeader rh = { h.rig, h.nBones };
            SafeCopy(rigBuf, (void*)(uintptr_t)h.rig, kRigHeadBytes);
            SafeCopy(rigBuf + kRigHeadBytes, (void*)(uintptr_t)begin, h.nBones * kBoneEntry);
            static BYTE nameBuf[kMaxBones * (kMaxBoneName + 1)];
            DWORD nameLen = 0;
            for (uint32_t i = 0; i < h.nBones; ++i) {
                const BYTE* e = rigBuf + kRigHeadBytes + i * kBoneEntry;
                uint32_t nb = *(const uint32_t*)(e + kBoneNameBegin), ne = *(const uint32_t*)(e + kBoneNameEnd);
                uint32_t len = ne > nb && ne - nb <= kMaxBoneName ? ne - nb : 0;
                if (len && !SafeCopy(nameBuf + nameLen + 1, (void*)(uintptr_t)nb, len)) len = 0;
                nameBuf[nameLen] = (BYTE)len;
                nameLen += 1 + len;
            }
            ChunkLocked(kTagRig, &rh, sizeof(rh), rigBuf, kRigHeadBytes + h.nBones * kBoneEntry, nameBuf, nameLen);
            ++gRigs;
        }
        if (h.obj && FirstSeenLocked(gSeenObj, h.obj)) {
            static BYTE objBuf[kObjHeadBytes + kCompHeadBytes];
            ObjHeader oh = { h.obj, h.comp };
            SafeCopy(objBuf, (void*)(uintptr_t)h.obj, kObjHeadBytes);
            if (h.comp) SafeCopy(objBuf + kObjHeadBytes, (void*)(uintptr_t)h.comp, kCompHeadBytes);
            else memset(objBuf + kObjHeadBytes, 0, kCompHeadBytes);
            ChunkLocked(kTagObj, &oh, sizeof(oh), objBuf, sizeof(objBuf));
            ++gObjs;
        }
        if (SafeCopy(matBuf, (void*)(uintptr_t)mats, h.nBones * 64)) {
            h.seq = gPoseSeq++;
            ChunkLocked(kTagPose, &h, sizeof(h), matBuf, h.nBones * 64);
        }
    }
    LeaveCriticalSection(&gOutLock);
}

void __fastcall HookBuild(void* rs, void* edx, void* pose) {
    InterlockedIncrement(&gBuildCalls);
    gOrigBuild(rs, edx, pose);
    if (gRecording && rs && pose) RecordPose(rs, (const UpdateCtx*)TlsGetValue(gTls));
}

// Pose tree nodes: one detour per node class, all through NodeEvaluate. __thiscall(node, ctx, pose) seen as
// __fastcall(node, edx, ctx, pose); whatever the original leaves in eax goes back to the caller.
typedef uintptr_t(__fastcall* NodeFn)(void*, void*, void*, void*);
NodeFn gOrigNode[kNodeEvaluates];
volatile LONG gNodeCalls = 0;

// The additive buffer the ctx points at (LOCAL-shaped deltas): dumped when its address, size or content is new.
// Returns the index of the ADD chunk holding it.
uint32_t AdditiveLocked(const UpdateCtx* u, const BYTE* ctx, uint32_t bones) {
    static BYTE last[kMaxPoseBones * kLocalStride], now[kMaxPoseBones * kLocalStride];
    static uint32_t lastBuffer = 0, lastBones = 0;
    uint32_t buffer;
    memcpy(&buffer, ctx + kCtxAdditive, 4);
    if (!buffer || !bones || !SafeCopy(now, (void*)(uintptr_t)buffer, bones * kLocalStride)) return kNoFrame;
    if (!gAdditives || buffer != lastBuffer || bones != lastBones || memcmp(now, last, bones * kLocalStride)) {
        AdditiveHeader h = { gAdditives++, u->update, buffer, bones };
        ChunkLocked(kTagAdditive, &h, sizeof(h), now, bones * kLocalStride);
        memcpy(last, now, bones * kLocalStride);
        lastBuffer = buffer; lastBones = bones;
    }
    return gAdditives - 1;
}

struct TargetRef { uint32_t id[2]; int32_t slot; };
constexpr uint32_t kMaxTargetRefs = 16;

void AddTargetRef(TargetRef* refs, uint32_t* count, const BYTE* idAndSlot) {
    TargetRef r;
    memcpy(r.id, idAndSlot, 8);
    memcpy(&r.slot, idAndSlot + 8, 4);
    if (!(r.id[0] | r.id[1])) return;
    for (uint32_t i = 0; i < *count; ++i)
        if (!memcmp(&refs[i], &r, sizeof(r))) return;
    if (*count < kMaxTargetRefs) refs[(*count)++] = r;
}

// The pose's IK target table, serialized into out (Recorder.h, NODE chunk); the objects it names go to refs.
uint32_t IkTable(uint32_t table, BYTE* out, TargetRef* refs, uint32_t* refCount) {
    static BYTE entries[kIkChains * kIkEntryBytes];   // used under gOutLock only
    if (!table || !SafeCopy(entries, (void*)(uintptr_t)table, sizeof(entries))) return 0;
    uint32_t n = 0;
    for (uint32_t c = 0; c < kIkChains; ++c) {
        const BYTE* e = entries + c * kIkEntryBytes;
        IkChainHeader ch = { table + c * kIkEntryBytes, 0, 0, 0, 0.0f };
        memcpy(&ch.begin, e, 8);
        memcpy(&ch.total, e + kIkEntryTotal, 4);
        uint32_t want = ch.end > ch.begin ? (std::min)((ch.end - ch.begin) / kIkGroupBytes, kMaxIkGroups) : 0;
        BYTE* chainAt = out + n;
        n += sizeof(ch);
        for (; ch.nGroups < want; ++ch.nGroups) {
            IkGroupHeader gh = { ch.begin + ch.nGroups * kIkGroupBytes, 0, 0, 0 };
            BYTE* raw = out + n + sizeof(gh);
            if (!SafeCopy(raw, (void*)(uintptr_t)gh.group, kIkGroupBytes)) break;
            memcpy(&gh.begin, raw, 8);
            if (gh.end > gh.begin) gh.nTargets = (std::min)((gh.end - gh.begin) / kIkTargetBytes, kMaxIkTargets);
            BYTE* targets = raw + kIkGroupBytes;
            if (gh.nTargets && !SafeCopy(targets, (void*)(uintptr_t)gh.begin, gh.nTargets * kIkTargetBytes))
                gh.nTargets = 0;
            for (uint32_t t = 0; t < gh.nTargets; ++t)
                AddTargetRef(refs, refCount, targets + t * kIkTargetBytes + kIkTargetId);
            memcpy(out + n, &gh, sizeof(gh));
            n += sizeof(gh) + kIkGroupBytes + gh.nTargets * kIkTargetBytes;
        }
        memcpy(chainAt, &ch, sizeof(ch));
    }
    return n;
}
constexpr uint32_t kMaxIkTableBytes = kIkChains * (sizeof(IkChainHeader) + kMaxIkGroups *
    (sizeof(IkGroupHeader) + kIkGroupBytes + kMaxIkTargets * kIkTargetBytes));

// Asks the game what it asked itself: the component of an object id (ctx's lookup, vt[0]) and, for another object,
// the matrix of one of its slots.
void ResolveTarget(const BYTE* ctx, TargetHeader* t) {
    memcpy(&t->self, ctx + kCtxComp, 4);
    uint32_t lookup;
    memcpy(&lookup, ctx + kCtxLookup, 4);
    if (!lookup) return;
    __declspec(align(16)) float slot[16] = {};
    __try {
        typedef void*(__fastcall* LookupFn)(void*, void*, uint32_t, uint32_t);
        typedef bool(__fastcall* SlotFn)(void*, void*, int32_t, float*);
        void* comp = (**(LookupFn**)(uintptr_t)lookup)((void*)(uintptr_t)lookup, NULL, t->id[0], t->id[1]);
        t->comp = (uint32_t)(uintptr_t)comp;
        if (comp) {
            memcpy(t->world, (BYTE*)comp + kCompWorld, sizeof(t->world));
            memcpy(t->box, (BYTE*)comp + kCompBox, sizeof(t->box));
            if (t->comp != t->self && t->slot != -1) {
                SlotFn slotMatrix = *(SlotFn*)(*(BYTE**)comp + kCompVtSlotMatrix);
                t->hasSlot = slotMatrix(comp, NULL, t->slot, slot) ? 1 : 0;
                memcpy(t->slotMatrix, slot, sizeof(slot));
            }
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {}
}

void RecordNode(const UpdateCtx* u, int which, uint32_t enter, uint32_t depth, void* node, const BYTE* nodeBefore,
                const BYTE* ctxBefore, void* ctx, void* pose) {
    NodeHeader h = {};
    h.qpc = Qpc();
    h.thread = GetCurrentThreadId();
    h.obj = u->obj;
    h.update = u->update;
    h.enter = enter;
    h.depth = depth;
    h.node = (uint32_t)(uintptr_t)node;
    memcpy(&h.vtable, nodeBefore, 4);
    h.ctx = (uint32_t)(uintptr_t)ctx;
    h.pose = (uint32_t)(uintptr_t)pose;
    h.additive = kNoFrame;
    SafeCopy(&h.clock, (const void*)(uintptr_t)kClock, sizeof(h.clock));
    BYTE fixed[kCtxBytes + kPoseHeadBytes + kPoseTailBytes] = {};
    if (ctx)
        for (uint32_t at = 0; at < kCtxBytes; at += 0x80) SafeCopy(fixed + at, (BYTE*)ctx + at, 0x80);
    BYTE* head = fixed + kCtxBytes;
    uint16_t bones = 0;
    uint32_t table = 0;
    if (pose && SafeCopy(head, pose, kPoseHeadBytes)) {
        memcpy(&h.local, head + kPoseLocal, 4);
        memcpy(&bones, head + kPoseBones, 2);
        memcpy(&table, head + kPoseIkTable, 4);
        SafeCopy(head + kPoseHeadBytes, (BYTE*)pose + kPoseTail, kPoseTailBytes);
    }
    TargetRef refs[kMaxTargetRefs];
    uint32_t refCount = 0;
    if (which == (int)kNodeLookAt) {
        BYTE idAndSlot[12];
        if (SafeCopy(idAndSlot, (BYTE*)node + kLookAtId, sizeof(idAndSlot))) AddTargetRef(refs, &refCount, idAndSlot);
    }
    static BYTE local[kMaxPoseBones * kLocalStride];   // used under gOutLock only
    static BYTE tableBuf[kMaxIkTableBytes];
    bool written = false;
    EnterCriticalSection(&gOutLock);
    if (gOut != INVALID_HANDLE_VALUE && gRecording) {
        if (h.local && bones && bones <= kMaxPoseBones &&
            SafeCopy(local, (void*)(uintptr_t)h.local, bones * kLocalStride))
            h.nBones = bones;
        if (ctx && h.nBones) h.additive = AdditiveLocked(u, fixed, h.nBones);
        TargetRef tableRefs[kMaxTargetRefs];
        uint32_t tableRefCount = 0;
        h.tableBytes = IkTable(table, tableBuf, tableRefs, &tableRefCount);
        if (which == (int)kNodeIk) { memcpy(refs, tableRefs, sizeof(refs)); refCount = tableRefCount; }
        uint32_t chunk[2] = { kTagNode, (uint32_t)(sizeof(h) + 2 * kCtxBytes + kNodeBytes + kPoseHeadBytes +
                                                   kPoseTailBytes + h.nBones * kLocalStride + h.tableBytes) };
        AppendLocked(chunk, sizeof(chunk));
        AppendLocked(&h, sizeof(h));
        AppendLocked(ctxBefore, kCtxBytes);
        AppendLocked(fixed, kCtxBytes);
        AppendLocked(nodeBefore, kNodeBytes);
        AppendLocked(head, kPoseHeadBytes + kPoseTailBytes);
        if (h.nBones) AppendLocked(local, h.nBones * kLocalStride);
        if (h.tableBytes) AppendLocked(tableBuf, h.tableBytes);
        ++gNodes;
        written = true;
    }
    LeaveCriticalSection(&gOutLock);
    if (!written || !ctx || !refCount) return;
    TargetHeader targets[kMaxTargetRefs] = {};
    for (uint32_t i = 0; i < refCount; ++i) {   // game calls: outside the lock
        targets[i].update = u->update; targets[i].enter = enter;
        memcpy(targets[i].id, refs[i].id, 8);
        targets[i].slot = refs[i].slot;
        ResolveTarget(fixed, &targets[i]);
    }
    EnterCriticalSection(&gOutLock);
    if (gOut != INVALID_HANDLE_VALUE && gRecording)
        for (uint32_t i = 0; i < refCount; ++i, ++gTargets) ChunkLocked(kTagTarget, &targets[i], sizeof(targets[i]));
    LeaveCriticalSection(&gOutLock);
}

uintptr_t NodeEvaluate(int which, void* node, void* edx, void* ctx, void* pose) {
    InterlockedIncrement(&gNodeCalls);
    UpdateCtx* u = gRecording ? (UpdateCtx*)TlsGetValue(gTls) : NULL;
    if (!u || !u->traced || !node) return gOrigNode[which](node, edx, ctx, pose);
    BYTE before[kNodeBytes], ctxBefore[kCtxBytes] = {};
    for (uint32_t at = 0; at < kNodeBytes; at += 0x100) SafeCopy(before + at, (BYTE*)node + at, 0x100);
    if (ctx)
        for (uint32_t at = 0; at < kCtxBytes; at += 0x80) SafeCopy(ctxBefore + at, (BYTE*)ctx + at, 0x80);
    uint32_t enter = u->nextEnter++, depth = u->depth++;
    uintptr_t r = gOrigNode[which](node, edx, ctx, pose);
    --u->depth;
    RecordNode(u, which, enter, depth, node, before, ctxBefore, ctx, pose);
    return r;
}

template <int N> uintptr_t __fastcall HookNode(void* node, void* edx, void* ctx, void* pose) {
    return NodeEvaluate(N, node, edx, ctx, pose);
}
const NodeFn kNodeHooks[] = {
    HookNode<0>, HookNode<1>, HookNode<2>, HookNode<3>, HookNode<4>, HookNode<5>, HookNode<6>, HookNode<7>,
    HookNode<8>, HookNode<9>, HookNode<10>, HookNode<11>, HookNode<12>, HookNode<13>, HookNode<14>, HookNode<15>,
    HookNode<16>, HookNode<17>, HookNode<18> };
static_assert(sizeof(kNodeHooks) / sizeof(NodeFn) == kNodeEvaluates, "one detour per node class");

// ---- recording control ----
volatile LONG gState = 0;   // 0 = not hooked, 1 = hooked and idle, 2 = recording

void PathIn(char* out, const char* name) { _snprintf_s(out, MAX_PATH, _TRUNCATE, "%s\\%s", gDir, name); }

void StartRecording(double seconds, const char* label) {
    SYSTEMTIME st; GetLocalTime(&st);
    char name[MAX_PATH], path[MAX_PATH];
    _snprintf_s(name, sizeof(name), _TRUNCATE, "%04d%02d%02d-%02d%02d%02d%s%s.ts3rec", st.wYear, st.wMonth, st.wDay,
                st.wHour, st.wMinute, st.wSecond, *label ? "_" : "", label);
    _snprintf_s(path, MAX_PATH, _TRUNCATE, "%s\\%s", gOutDir, name);
    HANDLE h = CreateFileA(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) { Log("[rec] cannot create %s (error %lu)", path, GetLastError()); return; }
    LARGE_INTEGER f; QueryPerformanceFrequency(&f);
    FileHeader fh = {};
    memcpy(fh.magic, kMagic, sizeof(kMagic));
    fh.version = kVersion;
    fh.exeStamp = kExeTimestamp;
    fh.qpcFrequency = (uint64_t)f.QuadPart;
    EnterCriticalSection(&gOutLock);
    gOut = h; gBufLen = 0; gOutBytes = 0; gPoseSeq = gRigs = gObjs = 0;
    gTrees = gNodes = gAdditives = gTargets = gFrames = gJazz = gAnims = gSteps = gInside = 0;
    InterlockedExchange(&gUpdateSeq, 0);
    InterlockedExchange(&gSimFrame, (LONG)kNoFrame);
    InterlockedExchange(&gTracedCount, 0); InterlockedExchange(&gTraceAll, 0);
    memset(gSeenRig, 0, sizeof(gSeenRig)); memset(gSeenObj, 0, sizeof(gSeenObj));
    AppendLocked(&fh, sizeof(fh));
    uint64_t q = Qpc();
    char text[160];
    int n = _snprintf_s(text, sizeof(text), _TRUNCATE, "start %.3f s %s", seconds, label);
    ChunkLocked(kTagMark, &q, 8, text, (DWORD)n);
    if (!gSelfTest) {   // the regions are TS3W.exe's
        BYTE* exe = (BYTE*)GetModuleHandleA(NULL);
        DWORD total = 0;
        for (const auto& g : kGlobals) total += 8 + g[1];
        uint32_t chunk[2] = { kTagGlobals, total };
        AppendLocked(chunk, sizeof(chunk));
        for (const auto& g : kGlobals) {
            AppendLocked(g, 8);
            AppendLocked(exe + (g[0] - 0x400000), g[1]);
        }
    }
    LeaveCriticalSection(&gOutLock);
    InterlockedExchange(&gRecording, 1);
    InterlockedExchange(&gState, 2);
    Log("[rec] recording %.3f s into %s", seconds, path);
}

void StopRecording(const char* why) {
    InterlockedExchange(&gRecording, 0);
    EnterCriticalSection(&gOutLock);
    uint64_t q = Qpc();
    ChunkLocked(kTagMark, &q, 8, why, (DWORD)strlen(why));
    FlushLocked();
    CloseHandle(gOut);
    gOut = INVALID_HANDLE_VALUE;
    Log("[rec] stopped (%s): %u poses, %u rigs, %u objects, %u trees, %u nodes, %u additives, %u targets, "
        "%u frames, %u Jazz calls, %u animation requests, %u steps, %u driver calls, %llu bytes",
        why, gPoseSeq, gRigs, gObjs, gTrees, gNodes, gAdditives, gTargets, gFrames, gJazz, gAnims, gSteps, gInside,
        (unsigned long long)gOutBytes);
    LeaveCriticalSection(&gOutLock);
    InterlockedExchange(&gState, 1);
}

void AddMark(const char* text) {
    EnterCriticalSection(&gOutLock);
    if (gOut != INVALID_HANDLE_VALUE && gRecording) {
        uint64_t q = Qpc();
        ChunkLocked(kTagMark, &q, 8, text, (DWORD)strnlen(text, kMaxMark));
    }
    LeaveCriticalSection(&gOutLock);
}

// "<hex ObjectId>" or "*": from now on this recording also holds the pose tree of that object (or of all).
void AddTrace(const char* text) {
    while (*text == ' ') ++text;
    if (*text == '*') { InterlockedExchange(&gTraceAll, 1); AddMark("trace *"); return; }
    uint64_t id = _strtoui64(text, NULL, 16);
    LONG n = gTracedCount;
    if (!id || n >= kMaxTraced) { Log("[rec] trace: bad id or table full: %.40s", text); return; }
    gTraced[n] = id;
    InterlockedExchange(&gTracedCount, n + 1);
    char mark[64];
    _snprintf_s(mark, sizeof(mark), _TRUNCATE, "trace %016llX", (unsigned long long)id);
    AddMark(mark);
}

DWORD gRecEnd = 0;

// "<seconds> [label]" (record.txt, or the probe's "record" command); label keeps [A-Za-z0-9_-] only.
void StartFromRequest(const char* text) {
    char raw[128] = {}, label[64];
    double s = 0;
    int got = sscanf_s(text, "%lf %127s", &s, raw, (unsigned)sizeof(raw));
    double seconds = got >= 1 && s > 0 ? s : 10.0;
    size_t k = 0;
    for (const char* p = raw; *p && k + 1 < sizeof(label); ++p)
        if ((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') || *p == '_' || *p == '-')
            label[k++] = *p;
    label[k] = 0;
    StartRecording(seconds, label);
    gRecEnd = GetTickCount() + (DWORD)(seconds * 1000.0);
}

bool ReadSmallFile(const char* path, char* text, DWORD size) {
    HANDLE h = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
                           OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return false;
    DWORD n = 0;
    BOOL ok = ReadFile(h, text, size - 1, &n, NULL);
    CloseHandle(h);
    text[ok ? n : 0] = 0;
    return ok != 0;
}

bool TakeRequest(char* text, DWORD size) {
    char path[MAX_PATH]; PathIn(path, "record.txt");
    if (!ReadSmallFile(path, text, size)) return false;
    DeleteFileA(path);
    return true;
}

// Commands from script mods. TS3 scripts write files only as export files (Simulator.CreateExportFile), named
// "<name>__Export_<hash>.xml" in the folder above gDir. Each TS3RecCmd_*.xml holds <Cmd>...</Cmd> elements, run in
// file name order, then the file is deleted. A file without its closing </TS3RecCmd> is still being written: left for
// the next pass.
//   record <seconds> [label]   starts a recording (ignored while recording)
//   stop                       stops the recording
//   mark <text>                MARK chunk stamped when the command is read (up to 100 ms after the script wrote it)
//   trace <hex ObjectId> | *   also record that object's pose tree (TREE and NODE chunks) until the recording ends
char gCmdDir[MAX_PATH];

void Unescape(char* s) {
    static const struct { const char* from; char to; } kEnt[] = {
        { "&lt;", '<' }, { "&gt;", '>' }, { "&quot;", '"' }, { "&apos;", '\'' }, { "&amp;", '&' } };
    char* w = s;
    for (const char* r = s; *r;) {
        bool hit = false;
        for (const auto& e : kEnt) {
            size_t n = strlen(e.from);
            if (!strncmp(r, e.from, n)) { *w++ = e.to; r += n; hit = true; break; }
        }
        if (!hit) *w++ = *r++;
    }
    *w = 0;
}

void RunCommand(char* cmd) {
    Unescape(cmd);
    if (!strncmp(cmd, "record ", 7)) {
        if (gState == 1) StartFromRequest(cmd + 7);
        else Log("[rec] probe: already recording, ignored: %s", cmd);
    } else if (!strcmp(cmd, "stop")) {
        if (gState == 2) StopRecording("probe stop");
    } else if (!strncmp(cmd, "mark ", 5)) {
        AddMark(cmd + 5);
    } else if (!strncmp(cmd, "trace ", 6)) {
        if (gState == 2) AddTrace(cmd + 6);
    } else {
        Log("[rec] probe: unknown command: %.80s", cmd);
    }
}

void TakeProbeCommands() {
    char pattern[MAX_PATH];
    _snprintf_s(pattern, sizeof(pattern), _TRUNCATE, "%s\\TS3RecCmd_*.xml", gCmdDir);
    std::vector<std::string> names;
    WIN32_FIND_DATAA fd;
    HANDLE f = FindFirstFileA(pattern, &fd);
    if (f == INVALID_HANDLE_VALUE) return;
    do names.push_back(fd.cFileName); while (FindNextFileA(f, &fd));
    FindClose(f);
    std::sort(names.begin(), names.end());
    static char text[256 * 1024];
    for (const std::string& name : names) {
        char path[MAX_PATH];
        _snprintf_s(path, sizeof(path), _TRUNCATE, "%s\\%s", gCmdDir, name.c_str());
        if (!ReadSmallFile(path, text, sizeof(text)) || !strstr(text, "</TS3RecCmd>")) continue;
        DeleteFileA(path);
        for (char* p = strstr(text, "<Cmd>"); p; p = strstr(p, "<Cmd>")) {
            p += 5;
            char* end = strstr(p, "</Cmd>");
            if (!end) break;
            *end = 0;
            RunCommand(p);
            p = end + 6;
        }
    }
}

bool TakeStop() {
    char path[MAX_PATH]; PathIn(path, "stop.txt");
    return DeleteFileA(path) != 0;
}

bool InstallHook(const char* name, void* target, void* detour, void** original) {
    MH_STATUS s = MH_CreateHook(target, detour, original);
    if (s == MH_OK) s = MH_EnableHook(target);
    if (s != MH_OK) { Log("[rec] hook %s at %p failed: %s", name, target, MH_StatusToString(s)); return false; }
    return true;
}

// ---- simulation side: frames and Jazz requests ----
typedef void(__fastcall* FrameFn)(uint32_t*, void*, float);
FrameFn gOrigFrame = NULL;

void __fastcall HookFrameWrite(uint32_t* writer, void* edx, float time) {
    if (gRecording) {
        FrameHeader h = { Qpc(), GetCurrentThreadId(), 0, time, 0 };
        uint32_t head[2] = {};
        SafeCopy(head, writer, sizeof(head));
        h.frame = head[0]; h.pending = head[1] & 0xFF;
        InterlockedExchange(&gSimFrame, (LONG)h.frame);
        EnterCriticalSection(&gOutLock);
        if (gOut != INVALID_HANDLE_VALUE && gRecording) { ChunkLocked(kTagFrame, &h, sizeof(h)); ++gFrames; }
        LeaveCriticalSection(&gOutLock);
    }
    gOrigFrame(writer, edx, time);
}

// One detour per call, all of the widest shape: the calls are __cdecl, so the extra arguments are stack the callee
// never reads.
typedef uint32_t(__cdecl* JazzFn)(uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t);
JazzFn gOrigJazz[kJazzCallCount];

void RecordJazz(int call, const uint32_t* args, uint64_t qpcEnter, uint32_t frameEnter, uint32_t result) {
    const JazzCall& c = kJazzCalls[call];
    static BYTE buf[kJazzArgs * (8 + kMaxJazzString * 2)];   // used under gOutLock only
    EnterCriticalSection(&gOutLock);
    if (gOut != INVALID_HANDLE_VALUE && gRecording) {
        JazzHeader h = { qpcEnter, Qpc(), GetCurrentThreadId(), frameEnter, (uint32_t)gSimFrame, result,
                         (uint32_t)strlen(c.name), c.args };
        DWORD n = c.args * 4;
        memcpy(buf, args, n);
        for (uint32_t i = 0; i < c.args; ++i) {
            if (!(c.strings >> i & 1)) continue;
            uint32_t chars = 0;
            const BYTE* s = (const BYTE*)(uintptr_t)args[i];
            if (!s || !SafeCopy(&chars, s + kMonoStringLength, 4) || chars > kMaxJazzString ||
                !SafeCopy(buf + n + 4, s + kMonoStringChars, chars * 2))
                chars = 0;
            memcpy(buf + n, &chars, 4);
            n += 4 + chars * 2;
        }
        ChunkLocked(kTagJazz, &h, sizeof(h), c.name, h.nameBytes, buf, n);
        ++gJazz;
    }
    LeaveCriticalSection(&gOutLock);
}

template <int N> uint32_t __cdecl HookJazz(uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3, uint32_t a4,
                                           uint32_t a5, uint32_t a6, uint32_t a7) {
    if (!gRecording) return gOrigJazz[N](a0, a1, a2, a3, a4, a5, a6, a7);
    const uint32_t args[kJazzArgs] = { a0, a1, a2, a3, a4, a5, a6, a7 };
    uint64_t qpc = Qpc();
    uint32_t frame = (uint32_t)gSimFrame;
    uint32_t result = gOrigJazz[N](a0, a1, a2, a3, a4, a5, a6, a7);
    RecordJazz(N, args, qpc, frame, result);
    return result;
}
const JazzFn kJazzHooks[] = {
    HookJazz<0>, HookJazz<1>, HookJazz<2>, HookJazz<3>, HookJazz<4>, HookJazz<5>, HookJazz<6>, HookJazz<7>,
    HookJazz<8>, HookJazz<9>, HookJazz<10>, HookJazz<11>, HookJazz<12>, HookJazz<13>, HookJazz<14>, HookJazz<15>,
    HookJazz<16> };
static_assert(sizeof(kJazzHooks) / sizeof(JazzFn) == kJazzCallCount, "one detour per Jazz call");

// ---- simulation side: what reaches the animation tracks ----
BYTE* gExe = NULL;

uint32_t Dword(const void* base, uint32_t at) {
    uint32_t v = 0;
    if (base) SafeCopy(&v, (const BYTE*)base + at, 4);
    return v;
}

void RecordAnim(uint32_t kind, void* self, const uint32_t* args, uint32_t nArgs, uint32_t controller) {
    AnimHeader h = {};
    h.qpc = Qpc(); h.thread = GetCurrentThreadId(); h.frame = (uint32_t)gSimFrame; h.kind = kind;
    h.self = (uint32_t)(uintptr_t)self; h.nArgs = nArgs; h.controller = controller;
    for (uint32_t i = 0; i < nArgs; ++i) h.args[i] = args[i];
    if (kind <= kAnimStopAll) {
        uint32_t owner = 0, runtime = 0;
        SafeCopy(h.raw, self, 0x30);
        memcpy(&owner, h.raw + kCompOwner, 4); memcpy(&runtime, h.raw + kCompRuntime, 4);
        if (owner) SafeCopy(h.raw + 0x30, (void*)(uintptr_t)owner, 0x40);
        if (runtime) SafeCopy(h.raw + 0x70, (BYTE*)(uintptr_t)runtime + kRuntimeTracks, 4);
    } else SafeCopy(h.raw, self, 0x70);
    uint32_t clipController = controller;
    if (controller && SafeCopy(&h.controllerVt, (void*)(uintptr_t)controller, 4) &&
        h.controllerVt == (uint32_t)(uintptr_t)(gExe + kRvaScaledControllerVt)) {
        clipController = Dword((void*)(uintptr_t)controller, kScaledInner);
        SafeCopy(h.raw + kAnimSpeedAt, (BYTE*)(uintptr_t)controller + kScaledSpeed, 4);
    }
    if (clipController && Dword((void*)(uintptr_t)clipController, 0) == (uint32_t)(uintptr_t)(gExe + kRvaClipControllerVt) &&
        SafeCopy(h.clipState, (BYTE*)(uintptr_t)clipController + kClipControllerClip, sizeof(h.clipState))) {
        memcpy(&h.clip, h.clipState, 4);
        if (h.clip) SafeCopy(h.clipKey, (BYTE*)(uintptr_t)h.clip + kClipKey, sizeof(h.clipKey));
    }
    EnterCriticalSection(&gOutLock);
    if (gOut != INVALID_HANDLE_VALUE && gRecording) { ChunkLocked(kTagAnim, &h, sizeof(h)); ++gAnims; }
    LeaveCriticalSection(&gOutLock);
}

typedef uint32_t(__fastcall* Anim9Fn)(void*, void*, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t,
                                      uint32_t, uint32_t, uint32_t);
typedef uint32_t(__fastcall* Anim7Fn)(void*, void*, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t,
                                      uint32_t);
typedef uint32_t(__fastcall* Anim5Fn)(void*, void*, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t);
typedef uint32_t(__fastcall* Anim1Fn)(void*, void*, uint32_t);
typedef uint32_t(__fastcall* Anim0Fn)(void*, void*);
typedef void(__fastcall* StepFn)(void*, void*, float);
Anim9Fn gOrigCompPlay = NULL;
Anim1Fn gOrigCompStopTrack = NULL;
Anim0Fn gOrigCompStopAll = NULL, gOrigSeqStop = NULL;
Anim7Fn gOrigSeqQueue = NULL, gOrigSeqNext = NULL;
Anim5Fn gOrigSeqNow = NULL;
StepFn gOrigCompStep = NULL;

uint32_t __fastcall HookCompPlay(void* self, void* edx, uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3,
                                 uint32_t a4, uint32_t a5, uint32_t a6, uint32_t a7, uint32_t a8) {
    if (gRecording) {
        const uint32_t args[9] = { a0, a1, a2, a3, a4, a5, a6, a7, a8 };
        RecordAnim(kAnimPlay, (BYTE*)self - kCompInterface, args, 9, a1);
    }
    return gOrigCompPlay(self, edx, a0, a1, a2, a3, a4, a5, a6, a7, a8);
}
uint32_t __fastcall HookCompStopTrack(void* self, void* edx, uint32_t priority) {
    if (gRecording) RecordAnim(kAnimStopTrack, (BYTE*)self - kCompInterface, &priority, 1, 0);
    return gOrigCompStopTrack(self, edx, priority);
}
uint32_t __fastcall HookCompStopAll(void* self, void* edx) {
    if (gRecording) RecordAnim(kAnimStopAll, (BYTE*)self - kCompInterface, NULL, 0, 0);
    return gOrigCompStopAll(self, edx);
}
template <uint32_t Kind, Anim7Fn* Orig>
uint32_t __fastcall HookSeq7(void* self, void* edx, uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3, uint32_t a4,
                             uint32_t a5, uint32_t a6) {
    if (gRecording) {
        const uint32_t args[7] = { a0, a1, a2, a3, a4, a5, a6 };
        RecordAnim(Kind, self, args, 7, a0);
    }
    return (*Orig)(self, edx, a0, a1, a2, a3, a4, a5, a6);
}
uint32_t __fastcall HookSeqNow(void* self, void* edx, uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3,
                               uint32_t a4) {
    if (gRecording) {
        const uint32_t args[5] = { a0, a1, a2, a3, a4 };
        RecordAnim(kAnimSeqNow, self, args, 5, a0);
    }
    return gOrigSeqNow(self, edx, a0, a1, a2, a3, a4);
}
uint32_t __fastcall HookSeqStop(void* self, void* edx) {
    if (gRecording) RecordAnim(kAnimSeqStop, self, NULL, 0, 0);
    return gOrigSeqStop(self, edx);
}
// ---- inside the Jazz driver ----
InsideHeader InsideEnter(uint32_t kind, void* self, void* actor) {
    InsideHeader h = { Qpc(), GetCurrentThreadId(), (uint32_t)gSimFrame, kind, (uint32_t)(uintptr_t)self,
                       (uint32_t)(uintptr_t)actor };
    if (actor) {
        h.waitBefore = (int32_t)Dword(actor, kActorWait);
        const uint32_t at[4] = { kActorState, kActorLoop, kActorNext, kActorTarget };
        for (int i = 0; i < 4; ++i) {
            uint32_t state = Dword(actor, at[i]);
            h.state[i] = state ? Dword((void*)(uintptr_t)state, kStateName) : 0;
        }
    }
    return h;
}

void InsideLeave(InsideHeader& h) {
    if (h.actor) h.waitAfter = (int32_t)Dword((void*)(uintptr_t)h.actor, kActorWait);
    EnterCriticalSection(&gOutLock);
    if (gOut != INVALID_HANDLE_VALUE && gRecording) { ChunkLocked(kTagInside, &h, sizeof(h)); ++gInside; }
    LeaveCriticalSection(&gOutLock);
}

typedef uint32_t(__fastcall* SetStateFn)(void*, void*, int);
typedef void(__fastcall* DriverFn)(void*, void*);
typedef void(__fastcall* ActorFn)(void*, void*, void*);
typedef void(__fastcall* WatchFn)(void*, void*, void**, uint32_t);
SetStateFn gOrigSetState = NULL;
DriverFn gOrigDriver = NULL;
ActorFn gOrigActor = NULL;
WatchFn gOrigWatch[3];

uint32_t __fastcall HookSetState(void* actor, void* edx, int state) {
    if (!gRecording) return gOrigSetState(actor, edx, state);
    InsideHeader h = InsideEnter(kInSetState, actor, actor);
    uint32_t result = gOrigSetState(actor, edx, state);
    h.value[0] = (uint32_t)state; h.value[1] = result & 0xFF;
    InsideLeave(h);
    return result;
}

void __fastcall HookDriver(void* driver, void* edx) {
    if (!gRecording) { gOrigDriver(driver, edx); return; }
    InsideHeader h = InsideEnter(kInDriver, driver, NULL);
    h.value[0] = Dword(driver, kDriverPending + 4) - Dword(driver, kDriverPending);
    h.value[1] = Dword(driver, kDriverFlags);
    gOrigDriver(driver, edx);
    InsideLeave(h);
}

void __fastcall HookActor(void* driver, void* edx, void* actor) {
    if (!gRecording) { gOrigActor(driver, edx, actor); return; }
    InsideHeader h = InsideEnter(kInActor, driver, actor);
    h.value[0] = Dword(actor, kActorBytes);
    gOrigActor(driver, edx, actor);
    h.value[1] = Dword(actor, kActorBytes);
    InsideLeave(h);
}

template <int N> void __fastcall HookWatch(void* watcher, void* edx, void** notification, uint32_t x) {
    if (!gRecording) { gOrigWatch[N](watcher, edx, notification, x); return; }
    InsideHeader h = InsideEnter(kInStarted + N, watcher, (void*)(uintptr_t)Dword(watcher, kWatcherActor));
    void* controller = (void*)(uintptr_t)Dword(notification, 0);
    h.value[0] = Dword(controller, kControllerId);
    h.value[1] = Dword(notification, kNotifyFlags);
    h.value[2] = Dword(watcher, kWatcherClip);
    h.value[3] = Dword(watcher, kWatcherTarget) & 0xFF;
    if (Dword(controller, 0) == (uint32_t)(uintptr_t)(gExe + kRvaClipControllerVt)) {
        h.value[4] = Dword(controller, kClipLocal);
        h.value[5] = Dword(controller, kClipDuration);
    }
    gOrigWatch[N](watcher, edx, notification, x);
    InsideLeave(h);
}

void __fastcall HookCompStep(void* self, void* edx, float dt) {
    if (gRecording) {
        StepHeader h = { Qpc(), GetCurrentThreadId(), (uint32_t)gSimFrame, (uint32_t)(uintptr_t)self, 0, dt };
        SafeCopy(&h.owner, (BYTE*)self + kCompOwner, 4);
        EnterCriticalSection(&gOutLock);
        if (gOut != INVALID_HANDLE_VALUE && gRecording) { ChunkLocked(kTagStep, &h, sizeof(h)); ++gSteps; }
        LeaveCriticalSection(&gOutLock);
    }
    gOrigCompStep(self, edx, dt);
}

// Without the recorder's hooks the background mode still guards the window and takes the test's input.
DWORD Idle() {
    for (;;) { Sleep(100); ts3bg::Tick(); }
}

DWORD WINAPI Control(LPVOID) {
    const char* envDir = getenv("TS3REC_DIR");
    if (envDir && *envDir) _snprintf_s(gDir, sizeof(gDir), _TRUNCATE, "%s", envDir);
    else {
        char docs[MAX_PATH];
        if (FAILED(SHGetFolderPathA(NULL, CSIDL_PERSONAL, NULL, SHGFP_TYPE_CURRENT, docs))) return 0;
        _snprintf_s(gDir, sizeof(gDir), _TRUNCATE, "%s\\Electronic Arts\\The Sims 3\\TS3Rec", docs);
    }
    SHCreateDirectoryExA(NULL, gDir, NULL);
    _snprintf_s(gOutDir, sizeof(gOutDir), _TRUNCATE, "%s", gDir);
    {
        char outPath[MAX_PATH]; PathIn(outPath, "output.txt");
        FILE* f = NULL;
        if (fopen_s(&f, outPath, "r") == 0 && f) {
            char line[MAX_PATH] = {};
            if (fgets(line, sizeof(line), f)) {
                for (size_t n = strlen(line); n && (line[n - 1] == '\n' || line[n - 1] == '\r' || line[n - 1] == ' '); --n)
                    line[n - 1] = 0;
                if (*line) _snprintf_s(gOutDir, sizeof(gOutDir), _TRUNCATE, "%s", line);
            }
            fclose(f);
        }
        SHCreateDirectoryExA(NULL, gOutDir, NULL);
    }
    _snprintf_s(gCmdDir, sizeof(gCmdDir), _TRUNCATE, "%s", gDir);   // export files land in the folder above gDir
    if (char* slash = strrchr(gCmdDir, '\\')) *slash = 0;
    char logPath[MAX_PATH]; PathIn(logPath, "TS3Rec.log");
    gLog = CreateFileA(logPath, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS,
                       FILE_ATTRIBUTE_NORMAL, NULL);
    HMODULE exe = GetModuleHandleA(NULL);
    IMAGE_NT_HEADERS* nt = (IMAGE_NT_HEADERS*)((BYTE*)exe + ((IMAGE_DOS_HEADER*)exe)->e_lfanew);
    DWORD stamp = nt->FileHeader.TimeDateStamp;
    bool selftest = gSelfTest = getenv("TS3REC_SELFTEST") != NULL;
    Log("[rec] TS3Rec.asi base=0x%08X stamp=0x%08X pid=%lu%s", (unsigned)(UINT_PTR)exe, (unsigned)stamp,
        GetCurrentProcessId(), selftest ? " selftest" : "");
    if (MH_Initialize() != MH_OK) { Log("[rec] MinHook init failed: no hooks"); return 0; }
    ts3bg::Start(gDir, Log);   // before the game shows a window
    void* updateTarget; void* buildTarget;
    void* nodeTarget[kNodeEvaluates] = {};
    if (selftest) {
        nodeTarget[0] = (void*)GetProcAddress(exe, "SelfTestNodeEvaluate");
        updateTarget = (void*)GetProcAddress(exe, "SelfTestObjectUpdate");
        buildTarget = (void*)GetProcAddress(exe, "SelfTestBuildMatrices");
        if (!updateTarget || !buildTarget) { Log("[rec] selftest exports missing: no hooks"); return Idle(); }
    } else {
        if (stamp != kExeTimestamp) { Log("[rec] unsupported TS3W.exe build: no hooks"); return Idle(); }
        updateTarget = (BYTE*)exe + kRvaObjectUpdate;
        buildTarget = (BYTE*)exe + kRvaBuildWorldMatrices;
        for (uint32_t i = 0; i < kNodeEvaluates; ++i) nodeTarget[i] = (BYTE*)exe + kRvaNodeEvaluate[i];
    }
    gTls = TlsAlloc();
    gBuf = (BYTE*)VirtualAlloc(NULL, kBufSize, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (gTls == TLS_OUT_OF_INDEXES || !gBuf) { Log("[rec] init failed: no hooks"); return Idle(); }
    if (!InstallHook("BuildWorldMatrices", buildTarget, (void*)HookBuild, (void**)&gOrigBuild) ||
        !InstallHook("ObjectUpdate", updateTarget, (void*)HookObjectUpdate, (void**)&gOrigUpdate))
        return Idle();
    for (uint32_t i = 0; i < kNodeEvaluates; ++i) {
        char name[32]; _snprintf_s(name, sizeof(name), _TRUNCATE, "NodeEvaluate[%u]", i);
        if (nodeTarget[i] && !InstallHook(name, nodeTarget[i], (void*)kNodeHooks[i], (void**)&gOrigNode[i]))
            return Idle();
    }
    if (!selftest) {   // the simulation side is TS3W.exe's only
        if (!InstallHook("FrameWrite", (BYTE*)exe + kRvaFrameWrite, (void*)HookFrameWrite, (void**)&gOrigFrame))
            return Idle();
        for (uint32_t i = 0; i < kJazzCallCount; ++i)
            if (!InstallHook(kJazzCalls[i].name, (BYTE*)exe + kJazzCalls[i].rva, (void*)kJazzHooks[i],
                             (void**)&gOrigJazz[i]))
                return Idle();
        gExe = (BYTE*)exe;
        if (!InstallHook("CompPlay", gExe + kRvaCompPlay, (void*)HookCompPlay, (void**)&gOrigCompPlay) ||
            !InstallHook("CompStopTrack", gExe + kRvaCompStopTrack, (void*)HookCompStopTrack,
                         (void**)&gOrigCompStopTrack) ||
            !InstallHook("CompStopAll", gExe + kRvaCompStopAll, (void*)HookCompStopAll, (void**)&gOrigCompStopAll) ||
            !InstallHook("SeqQueue", gExe + kRvaSeqQueue, (void*)HookSeq7<kAnimSeqQueue, &gOrigSeqQueue>,
                         (void**)&gOrigSeqQueue) ||
            !InstallHook("SeqNext", gExe + kRvaSeqNext, (void*)HookSeq7<kAnimSeqNext, &gOrigSeqNext>,
                         (void**)&gOrigSeqNext) ||
            !InstallHook("SeqNow", gExe + kRvaSeqNow, (void*)HookSeqNow, (void**)&gOrigSeqNow) ||
            !InstallHook("SeqStop", gExe + kRvaSeqStop, (void*)HookSeqStop, (void**)&gOrigSeqStop) ||
            !InstallHook("CompStep", gExe + kRvaCompStep, (void*)HookCompStep, (void**)&gOrigCompStep) ||
            !InstallHook("ActorSetState", gExe + kRvaActorSetState, (void*)HookSetState, (void**)&gOrigSetState) ||
            !InstallHook("DriverUpdate", gExe + kRvaDriverUpdate, (void*)HookDriver, (void**)&gOrigDriver) ||
            !InstallHook("ActorUpdate", gExe + kRvaActorUpdate, (void*)HookActor, (void**)&gOrigActor) ||
            !InstallHook("WatchStarted", gExe + kRvaWatchStarted, (void*)HookWatch<0>, (void**)&gOrigWatch[0]) ||
            !InstallHook("WatchProgress", gExe + kRvaWatchProgress, (void*)HookWatch<1>, (void**)&gOrigWatch[1]) ||
            !InstallHook("WatchEnded", gExe + kRvaWatchEnded, (void*)HookWatch<2>, (void**)&gOrigWatch[2]))
            return Idle();
    }
    Log("[rec] hooks ok; folder %s, recordings into %s", gDir, gOutDir);
    InterlockedExchange(&gState, 1);
    DWORD lastReport = GetTickCount();
    for (;;) {
        Sleep(100);
        ts3bg::Tick();
        TakeProbeCommands();
        if (gState == 1) {
            char text[256];
            if (TakeRequest(text, sizeof(text))) {
                TakeStop();   // a stale stop.txt must not end the new recording
                StartFromRequest(text);
            }
        } else if (gState == 2) {
            if (TakeStop()) StopRecording("stop.txt");
            else if ((int)(GetTickCount() - gRecEnd) >= 0) StopRecording("time limit");
            else { EnterCriticalSection(&gOutLock); FlushLocked(); LeaveCriticalSection(&gOutLock); }
        }
        if (GetTickCount() - lastReport >= 30000) {
            lastReport = GetTickCount();
            Log("[rec] calls in the last 30 s: ObjectUpdate %ld, BuildWorldMatrices %ld, NodeEvaluate %ld",
                InterlockedExchange(&gUpdateCalls, 0), InterlockedExchange(&gBuildCalls, 0),
                InterlockedExchange(&gNodeCalls, 0));
        }
    }
}

}  // namespace

// 0 = not hooked, 1 = hooked and idle, 2 = recording. Used by the selftest host and the automation.
extern "C" __declspec(dllexport) LONG __cdecl TS3RecState() { return gState; }

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(module);
        InitializeCriticalSection(&gLogLock);
        InitializeCriticalSection(&gOutLock);
        HANDLE t = CreateThread(NULL, 0, Control, NULL, 0, NULL);
        if (t) CloseHandle(t);
    }
    return TRUE;
}
