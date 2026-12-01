// dllmain.cpp - TS3Rec.asi: records the final bone matrices of every animated object the game draws, frame by frame.
// DllMain only starts the control thread. The control thread checks the TS3W.exe build, hooks ObjectUpdate and
// BuildWorldMatrices with MinHook, then polls the output folder: record.txt ("<seconds> [label]") starts a recording
// into <folder>\<time>[_label].ts3rec, stop.txt or the time limit ends it. Script mods drive it with export files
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

using namespace ts3rec;

namespace {

char gDir[MAX_PATH];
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
struct UpdateCtx { uint32_t simFrame; float interp; uint32_t obj; uint32_t comp; UpdateCtx* outer; };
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
                      (UpdateCtx*)TlsGetValue(gTls) };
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

// ---- recording control ----
volatile LONG gState = 0;   // 0 = not hooked, 1 = hooked and idle, 2 = recording

void PathIn(char* out, const char* name) { _snprintf_s(out, MAX_PATH, _TRUNCATE, "%s\\%s", gDir, name); }

void StartRecording(double seconds, const char* label) {
    SYSTEMTIME st; GetLocalTime(&st);
    char name[MAX_PATH], path[MAX_PATH];
    _snprintf_s(name, sizeof(name), _TRUNCATE, "%04d%02d%02d-%02d%02d%02d%s%s.ts3rec", st.wYear, st.wMonth, st.wDay,
                st.wHour, st.wMinute, st.wSecond, *label ? "_" : "", label);
    PathIn(path, name);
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
    memset(gSeenRig, 0, sizeof(gSeenRig)); memset(gSeenObj, 0, sizeof(gSeenObj));
    AppendLocked(&fh, sizeof(fh));
    uint64_t q = Qpc();
    char text[160];
    int n = _snprintf_s(text, sizeof(text), _TRUNCATE, "start %.3f s %s", seconds, label);
    ChunkLocked(kTagMark, &q, 8, text, (DWORD)n);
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
    Log("[rec] stopped (%s): %u poses, %u rigs, %u objects, %llu bytes", why, gPoseSeq, gRigs, gObjs,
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

DWORD WINAPI Control(LPVOID) {
    const char* envDir = getenv("TS3REC_DIR");
    if (envDir && *envDir) _snprintf_s(gDir, sizeof(gDir), _TRUNCATE, "%s", envDir);
    else {
        char docs[MAX_PATH];
        if (FAILED(SHGetFolderPathA(NULL, CSIDL_PERSONAL, NULL, SHGFP_TYPE_CURRENT, docs))) return 0;
        _snprintf_s(gDir, sizeof(gDir), _TRUNCATE, "%s\\Electronic Arts\\The Sims 3\\TS3Rec", docs);
    }
    SHCreateDirectoryExA(NULL, gDir, NULL);
    _snprintf_s(gCmdDir, sizeof(gCmdDir), _TRUNCATE, "%s", gDir);   // export files land in the folder above gDir
    if (char* slash = strrchr(gCmdDir, '\\')) *slash = 0;
    char logPath[MAX_PATH]; PathIn(logPath, "TS3Rec.log");
    gLog = CreateFileA(logPath, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS,
                       FILE_ATTRIBUTE_NORMAL, NULL);
    HMODULE exe = GetModuleHandleA(NULL);
    IMAGE_NT_HEADERS* nt = (IMAGE_NT_HEADERS*)((BYTE*)exe + ((IMAGE_DOS_HEADER*)exe)->e_lfanew);
    DWORD stamp = nt->FileHeader.TimeDateStamp;
    bool selftest = getenv("TS3REC_SELFTEST") != NULL;
    Log("[rec] TS3Rec.asi base=0x%08X stamp=0x%08X pid=%lu%s", (unsigned)(UINT_PTR)exe, (unsigned)stamp,
        GetCurrentProcessId(), selftest ? " selftest" : "");
    void* updateTarget; void* buildTarget;
    if (selftest) {
        updateTarget = (void*)GetProcAddress(exe, "SelfTestObjectUpdate");
        buildTarget = (void*)GetProcAddress(exe, "SelfTestBuildMatrices");
        if (!updateTarget || !buildTarget) { Log("[rec] selftest exports missing: no hooks"); return 0; }
    } else {
        if (stamp != kExeTimestamp) { Log("[rec] unsupported TS3W.exe build: no hooks"); return 0; }
        updateTarget = (BYTE*)exe + kRvaObjectUpdate;
        buildTarget = (BYTE*)exe + kRvaBuildWorldMatrices;
    }
    gTls = TlsAlloc();
    gBuf = (BYTE*)VirtualAlloc(NULL, kBufSize, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (gTls == TLS_OUT_OF_INDEXES || !gBuf || MH_Initialize() != MH_OK) { Log("[rec] init failed: no hooks"); return 0; }
    if (!InstallHook("BuildWorldMatrices", buildTarget, (void*)HookBuild, (void**)&gOrigBuild) ||
        !InstallHook("ObjectUpdate", updateTarget, (void*)HookObjectUpdate, (void**)&gOrigUpdate))
        return 0;
    Log("[rec] hooks ok; folder %s", gDir);
    InterlockedExchange(&gState, 1);
    DWORD lastReport = GetTickCount();
    for (;;) {
        Sleep(100);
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
            Log("[rec] calls in the last 30 s: ObjectUpdate %ld, BuildWorldMatrices %ld",
                InterlockedExchange(&gUpdateCalls, 0), InterlockedExchange(&gBuildCalls, 0));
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
