// selftest.cpp - host for TS3Rec.asi outside the game. It exports two functions with the same calling conventions as
// the hooked TS3W.exe functions, loads the .asi in selftest mode, drives one recording through record.txt / stop.txt
// and calls the fakes with known data. tests/test_recorder_selftest.py then checks the .ts3rec file.
// Usage: TS3RecSelfTest.exe <path to TS3Rec.asi> <output folder> [background]
// With "background": the background mode instead (BackgroundTest below), checked by tests/test_recorder_background.py.
#include <windows.h>
#include <d3d9.h>
#include <string>
#include <stdio.h>
#include <string.h>
#include "../Recorder.h"

using namespace ts3rec;

#pragma comment(linker, "/EXPORT:SelfTestBuildMatrices=@SelfTestBuildMatrices@12")
#pragma comment(linker, "/EXPORT:SelfTestNodeEvaluate=@SelfTestNodeEvaluate@16")

struct FakePose { float seed; };
struct FakeNode { void* vtable; float value; FakeNode* child; };

// Pose node Evaluate stand-in: evaluates its child, then LOCAL float i = value + i and the node's value changes (the
// recorder must have copied the node before the call).
typedef void(__fastcall* NodeFn)(void*, void*, void*, void*);
volatile NodeFn gNode = NULL;
extern "C" __declspec(dllexport) __declspec(noinline) void __fastcall SelfTestNodeEvaluate(void* node, void*, void* ctx,
                                                                                          void* pose) {
    FakeNode* n = (FakeNode*)node;
    ++((BYTE*)ctx)[kCtxBytes - 1];   // the recorder dumps the ctx before and after
    if (n->child) gNode(n->child, NULL, ctx, pose);
    float* local = *(float**)((BYTE*)pose + kPoseLocal);
    uint32_t count = *(uint16_t*)((BYTE*)pose + kPoseBones) * kLocalStride / 4;
    for (uint32_t i = 0; i < count; ++i) local[i] = n->value + (float)i;
    n->value = -1.0f;
}

// RenderState::BuildWorldMatrices stand-in: matrix k of bone b = seed + 16 * b + k.
extern "C" __declspec(dllexport) __declspec(noinline) void __fastcall SelfTestBuildMatrices(void* rs, void*, void* pose) {
    BYTE* rig = *(BYTE**)((BYTE*)rs + kRsRig);
    float* mats = *(float**)((BYTE*)rs + kRsMatrices);
    uint32_t n = (*(uint32_t*)(rig + kRigBonesEnd) - *(uint32_t*)(rig + kRigBonesBegin)) / kBoneEntry;
    for (uint32_t i = 0; i < n * 16; ++i) mats[i] = ((FakePose*)pose)->seed + (float)i;
}

typedef void(__fastcall* BuildFn)(void*, void*, void*);
volatile BuildFn gBuild = NULL;   // through the export address, so the hooked entry runs
void* gRs = NULL;
FakePose gPose = {};
void* gTreeRoot = NULL;   // when set, the fake update evaluates this node into gTreePose first
void* gTreeCtx = NULL;
void* gTreePose = NULL;

// ObjectUpdate stand-in: evaluates "the pose" (seed from the frame) and builds the matrices, like the game.
extern "C" __declspec(dllexport) __declspec(noinline) int __cdecl SelfTestObjectUpdate(uint32_t simFrame, int*, int*,
                                                                                        float interp, int*) {
    if (gTreeRoot) gNode(gTreeRoot, NULL, gTreeCtx, gTreePose);
    gPose.seed = (float)simFrame * 1000.0f + interp;
    gBuild(gRs, NULL, &gPose);
    return 1;
}

static BYTE gComp[kCompHeadBytes];
static void* __fastcall FakeQuery(void*, void*, uint32_t iid) { return iid == kIidAnimComponent ? gComp : NULL; }

static bool WaitState(LONG(__cdecl* state)(), LONG want, DWORD ms) {
    for (DWORD t = GetTickCount(); GetTickCount() - t < ms; Sleep(20))
        if (state() == want) return true;
    return false;
}

static bool WriteText(const char* dir, const char* name, const char* text) {
    char path[MAX_PATH]; _snprintf_s(path, sizeof(path), _TRUNCATE, "%s\\%s", dir, name);
    FILE* f = NULL;
    if (fopen_s(&f, path, "wb") || !f) return false;
    fputs(text, f); fclose(f);
    return true;
}

static bool WaitGone(const char* dir, const char* name) {
    char path[MAX_PATH]; _snprintf_s(path, sizeof(path), _TRUNCATE, "%s\\%s", dir, name);
    for (DWORD t = GetTickCount(); GetTickCount() - t < 5000; Sleep(20))
        if (GetFileAttributesA(path) == INVALID_FILE_ATTRIBUTES) return true;
    return false;
}

// ---- background mode ----
// A window and a Direct3D 9 device like the game's: the window must never become active, a mouse message that does
// not come from input.txt must be dropped, the commands of input.txt must arrive as messages with our cursor and
// keys, "shot" must write the back buffer, "quit" must end the process (exit code 2021). What the window got goes to
// background_selftest.txt.
static std::string gSeen;
static HWND gBgWnd;

static void Seen(const char* fmt, ...) {
    char line[160];
    va_list ap; va_start(ap, fmt);
    _vsnprintf_s(line, sizeof(line), _TRUNCATE, fmt, ap);
    va_end(ap);
    gSeen += line; gSeen += '\n';
}

static LRESULT CALLBACK BgProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
        case WM_MOUSEMOVE: Seen("move %d %d", (short)LOWORD(lp), (short)HIWORD(lp)); break;
        case WM_LBUTTONDOWN: {
            POINT p; GetCursorPos(&p); ScreenToClient(h, &p);
            Seen("ldown %d %d cursor %ld %ld async %d", (short)LOWORD(lp), (short)HIWORD(lp), p.x, p.y,
                 (GetAsyncKeyState(VK_LBUTTON) & 0x8000) != 0);
            break;
        }
        case WM_LBUTTONUP: Seen("lup %d %d", (short)LOWORD(lp), (short)HIWORD(lp)); break;
        case WM_KEYDOWN: Seen("keydown %d ctrl %d", (int)wp, GetKeyState(VK_CONTROL) < 0); break;
        case WM_KEYUP: Seen("keyup %d", (int)wp); break;
        case WM_CHAR: Seen("char %d", (int)wp); break;
        case WM_ACTIVATEAPP: Seen("activateapp %d", (int)wp); break;
        case WM_DESTROY: PostQuitMessage(0); break;
        default: break;
    }
    return DefWindowProcA(h, m, wp, lp);
}

static int BackgroundTest(const char* asiPath, const char* dir) {
    CreateDirectoryA(dir, NULL);
    SetEnvironmentVariableA("TS3REC_SELFTEST", "1");
    SetEnvironmentVariableA("TS3REC_DIR", dir);
    char path[MAX_PATH];
    _snprintf_s(path, sizeof(path), _TRUNCATE, "%s\\background_selftest.txt", dir);
    DeleteFileA(path);
    _snprintf_s(path, sizeof(path), _TRUNCATE, "%s\\bgshot.bmp", dir);
    DeleteFileA(path);
    if (!WriteText(dir, "background.txt", "")) { fprintf(stderr, "FAIL: background.txt\n"); return 1; }
    HMODULE d3d9 = LoadLibraryA("d3d9.dll");   // loaded before the .asi, as the game's import
    HMODULE asi = LoadLibraryA(asiPath);
    if (!d3d9 || !asi) { fprintf(stderr, "FAIL: load\n"); return 1; }
    typedef LONG(__cdecl* StateFn)();
    StateFn state = (StateFn)GetProcAddress(asi, "TS3RecState");
    if (!state || !WaitState(state, 1, 5000)) { fprintf(stderr, "FAIL: hooks not ready\n"); return 1; }

    WNDCLASSA wc = {};
    wc.lpfnWndProc = BgProc; wc.hInstance = GetModuleHandleA(NULL); wc.lpszClassName = "TS3RecBgSelfTest";
    wc.hCursor = LoadCursor(NULL, IDC_ARROW);
    RegisterClassA(&wc);
    RECT r = { 0, 0, 640, 360 };
    AdjustWindowRect(&r, WS_OVERLAPPEDWINDOW, FALSE);
    gBgWnd = CreateWindowExA(WS_EX_TOPMOST, wc.lpszClassName, "TS3Rec background selftest", WS_OVERLAPPEDWINDOW,
                             100, 100, r.right - r.left, r.bottom - r.top, NULL, NULL, wc.hInstance, NULL);
    ShowWindow(gBgWnd, SW_SHOWNORMAL);
    SetForegroundWindow(gBgWnd);
    SetActiveWindow(gBgWnd);
    SetFocus(gBgWnd);
    typedef IDirect3D9*(WINAPI* CreateFn)(UINT);
    IDirect3D9* d3d = ((CreateFn)GetProcAddress(d3d9, "Direct3DCreate9"))(D3D_SDK_VERSION);
    D3DPRESENT_PARAMETERS pp = {};
    pp.Windowed = TRUE; pp.SwapEffect = D3DSWAPEFFECT_DISCARD; pp.BackBufferWidth = 640; pp.BackBufferHeight = 360;
    pp.BackBufferFormat = D3DFMT_X8R8G8B8; pp.hDeviceWindow = gBgWnd;
    IDirect3DDevice9* dev = NULL;
    if (!d3d || FAILED(d3d->CreateDevice(D3DADAPTER_DEFAULT, D3DDEVTYPE_HAL, gBgWnd,
                                         D3DCREATE_SOFTWARE_VERTEXPROCESSING, &pp, &dev))) {
        fprintf(stderr, "FAIL: no Direct3D 9 device\n");
        return 1;
    }
    bool posted = false, wrote = false;
    int activeOurs = 0;
    for (DWORD start = GetTickCount(); GetTickCount() - start < 15000;) {
        MSG m;
        while (PeekMessageA(&m, NULL, 0, 0, PM_REMOVE)) { TranslateMessage(&m); DispatchMessageA(&m); }
        dev->Clear(0, NULL, D3DCLEAR_TARGET, D3DCOLOR_XRGB(0x33, 0x66, 0x99), 1.0f, 0);
        dev->Present(NULL, NULL, NULL, NULL);
        GUITHREADINFO gti = { sizeof(gti) };
        if (GetGUIThreadInfo(0, &gti) && gti.hwndActive == gBgWnd) activeOurs = 1;
        DWORD t = GetTickCount() - start;
        if (!posted && t > 1000) {
            PostMessageA(gBgWnd, WM_MOUSEMOVE, 0, MAKELPARAM(3, 4));   // as from the person's mouse: dropped
            WriteText(dir, "input.txt", "move 100 50\nclick 200 100\ndown 17\nkey 67\nup 17\ntext Hi!\nshot bgshot\n");
            posted = true;
        }
        if (posted && !wrote && gSeen.find("char 33") != std::string::npos &&
            GetFileAttributesA(path) != INVALID_FILE_ATTRIBUTES) {
            Seen("foreground_ours %d", activeOurs);
            Seen("fake_foreground %d", GetForegroundWindow() == gBgWnd);
            FILE* f = NULL;
            char out[MAX_PATH];
            _snprintf_s(out, sizeof(out), _TRUNCATE, "%s\\background_selftest.txt", dir);
            if (!fopen_s(&f, out, "wb") && f) { fputs(gSeen.c_str(), f); fclose(f); }
            WriteText(dir, "input.txt", "quit\n");
            wrote = true;
        }
        Sleep(10);
    }
    fprintf(stderr, wrote ? "FAIL: quit did not end the process\n" : "FAIL: input did not arrive\n%s", gSeen.c_str());
    return 1;
}

int main(int argc, char** argv) {
    if (argc < 3) { fprintf(stderr, "usage: TS3RecSelfTest <TS3Rec.asi> <folder> [background]\n"); return 2; }
    if (argc > 3 && !strcmp(argv[3], "background")) return BackgroundTest(argv[1], argv[2]);
    CreateDirectoryA(argv[2], NULL);
    SetEnvironmentVariableA("TS3REC_SELFTEST", "1");
    SetEnvironmentVariableA("TS3REC_DIR", argv[2]);
    gBuild = (BuildFn)GetProcAddress(GetModuleHandleA(NULL), "SelfTestBuildMatrices");
    typedef int(__cdecl* UpdateFn)(uint32_t, int*, int*, float, int*);
    UpdateFn update = (UpdateFn)GetProcAddress(GetModuleHandleA(NULL), "SelfTestObjectUpdate");
    gNode = (NodeFn)GetProcAddress(GetModuleHandleA(NULL), "SelfTestNodeEvaluate");
    HMODULE asi = LoadLibraryA(argv[1]);
    if (!asi || !gBuild || !update || !gNode) { fprintf(stderr, "FAIL: load\n"); return 1; }
    typedef LONG(__cdecl* StateFn)();
    StateFn state = (StateFn)GetProcAddress(asi, "TS3RecState");
    if (!state || !WaitState(state, 1, 5000)) { fprintf(stderr, "FAIL: hooks not ready\n"); return 1; }

    // Fake object graph: obj {vtable, id}, component {id, world}, render state {rig, matrices}, rig with 3 bones.
    static void* vtable[8] = { NULL, NULL, NULL, (void*)FakeQuery };
    static BYTE obj[kObjHeadBytes];
    *(void***)obj = vtable;
    *(uint32_t*)(obj + kObjIdLo) = 0x11223344; *(uint32_t*)(obj + kObjIdHi) = 0x55667788;
    *(uint64_t*)(obj + kObjScriptId) = 0x0A0B0C0D0E0F1011ull;
    *(uint32_t*)(gComp + kObjIdLo) = 0xAABBCCDD; *(uint32_t*)(gComp + kObjIdHi) = 0x01020304;
    float* world = (float*)(gComp + kCompWorld);
    for (int i = 0; i < 16; ++i) world[i] = (float)(i % 5 == 0);
    world[12] = 1; world[13] = 2; world[14] = 3;
    static BYTE bones[3 * kBoneEntry];
    for (int i = 0; i < (int)sizeof(bones); ++i) bones[i] = (BYTE)(i / kBoneEntry + 1);
    static const char kNames[] = "b__ROOT__bone_one";   // bone 3 has an empty name
    const char* nameAt[4] = { kNames, kNames + 9, kNames + 17, kNames + 17 };
    for (int b = 0; b < 3; ++b) {
        *(const char**)(bones + b * kBoneEntry + kBoneNameBegin) = nameAt[b];
        *(const char**)(bones + b * kBoneEntry + kBoneNameEnd) = nameAt[b + 1];
    }
    static BYTE rig[kRigHeadBytes];
    *(BYTE**)(rig + kRigBonesBegin) = bones;
    *(BYTE**)(rig + kRigBonesEnd) = bones + sizeof(bones);
    static float mats[3 * 16];
    static BYTE rs[0x40];
    *(BYTE**)(rs + kRsRig) = rig;
    *(float**)(rs + kRsMatrices) = mats;
    gRs = rs;

    update(5, NULL, NULL, 0.0f, (int*)obj);   // not recording yet: must not appear in the file
    if (!WriteText(argv[2], "record.txt", "30 selftest")) { fprintf(stderr, "FAIL: record.txt\n"); return 1; }
    if (!WaitState(state, 2, 5000)) { fprintf(stderr, "FAIL: recording did not start\n"); return 1; }
    update(7, NULL, NULL, 0.25f, (int*)obj);
    update(8, NULL, NULL, 0.5f, (int*)obj);
    gPose.seed = -1.0f;
    gBuild(gRs, NULL, &gPose);                // outside any ObjectUpdate
    // Probe commands are export files in the folder above the output folder.
    char cmdDir[MAX_PATH];
    _snprintf_s(cmdDir, sizeof(cmdDir), _TRUNCATE, "%s\\..", argv[2]);
    if (!WriteText(cmdDir, "TS3RecCmd_1__Export_00000001.xml",
                   "<?xml version=\"1.0\"?><TS3RecCmd><Cmd>mark obj 1 &lt;x&gt; &amp;</Cmd></TS3RecCmd>") ||
        !WaitGone(cmdDir, "TS3RecCmd_1__Export_00000001.xml")) { fprintf(stderr, "FAIL: probe mark\n"); return 1; }
    if (!WriteText(argv[2], "stop.txt", "")) { fprintf(stderr, "FAIL: stop.txt\n"); return 1; }
    if (!WaitState(state, 1, 5000)) { fprintf(stderr, "FAIL: recording did not stop\n"); return 1; }
    // A whole recording from one probe file: record, mark, stop in the same pass.
    if (!WriteText(cmdDir, "TS3RecCmd_2__Export_00000002.xml",
                   "<TS3RecCmd><Cmd>record 30 probe</Cmd><Cmd>mark hello</Cmd><Cmd>stop</Cmd></TS3RecCmd>") ||
        !WaitGone(cmdDir, "TS3RecCmd_2__Export_00000002.xml") || state() != 1) {
        fprintf(stderr, "FAIL: probe recording\n");
        return 1;
    }
    // A traced recording: the object's two stream records and its two nested node evaluations.
    if (!WriteText(cmdDir, "TS3RecCmd_3__Export_00000003.xml",
                   "<TS3RecCmd><Cmd>record 30 trace</Cmd><Cmd>trace 0a0b0c0d0e0f1011</Cmd></TS3RecCmd>") ||
        !WaitGone(cmdDir, "TS3RecCmd_3__Export_00000003.xml") || state() != 2) {
        fprintf(stderr, "FAIL: trace recording\n");
        return 1;
    }
    static BYTE curData[32], prevData[32];
    for (int i = 0; i < 32; ++i) { curData[i] = (BYTE)(0x40 + i); prevData[i] = (BYTE)(0x80 + i); }
    *(uint32_t*)curData = 8;      // record: size, then 8 bytes; 20 more bytes follow in the stream
    *(uint32_t*)prevData = 100;   // size beyond the stream: clipped to what is left (16 bytes)
    int cur[6] = {}, prev[6] = {};
    cur[kStreamCursor] = -32; cur[kStreamBase] = (int)(uintptr_t)(curData + 32 - 1);
    prev[kStreamCursor] = -16; prev[kStreamBase] = (int)(uintptr_t)(prevData + 16 - 1);
    static BYTE treePose[kPoseTail + kPoseTailBytes], treeCtx[kCtxBytes];
    static float local[2 * kLocalStride / 4];
    *(float**)(treePose + kPoseLocal) = local;
    *(uint16_t*)(treePose + kPoseBones) = 2;
    treePose[kPoseTail] = 0x77;
    treeCtx[0] = 0x66;
    // Additive buffer of the ctx and an IK target table with one group of one target on chain 2.
    static float additive[2 * kLocalStride / 4];
    for (int i = 0; i < 2 * (int)kLocalStride / 4; ++i) additive[i] = 0.5f * (float)i;
    *(float**)(treeCtx + kCtxAdditive) = additive;
    static BYTE table[kIkChains * kIkEntryBytes];
    BYTE* entry = table + 2 * kIkEntryBytes;
    BYTE* group = entry + 0x10;
    BYTE* target = group + 0x10;
    *(BYTE**)entry = group; *(BYTE**)(entry + 4) = group + kIkGroupBytes;
    *(float*)(entry + kIkEntryTotal) = 0.75f;
    *(BYTE**)group = target; *(BYTE**)(group + 4) = target + kIkTargetBytes;
    *(float*)(group + 0x2F4) = 0.25f;
    *(float*)target = 9.0f;
    *(uint64_t*)(target + kIkTargetId) = 0x1122334455667788ull;
    *(int32_t*)(target + kIkTargetSlot) = -1;
    *(BYTE**)(treePose + kPoseIkTable) = table;
    static void* nodeVtable[4];
    static BYTE nodeMem[2][kNodeBytes];
    FakeNode* parent = (FakeNode*)nodeMem[0];
    FakeNode* child = (FakeNode*)nodeMem[1];
    parent->vtable = child->vtable = nodeVtable;
    parent->value = 100.0f; parent->child = child;
    child->value = 200.0f;
    gTreeRoot = parent; gTreeCtx = treeCtx; gTreePose = treePose;
    update(9, cur, prev, 0.75f, (int*)obj);
    gTreeRoot = NULL;
    if (!WriteText(argv[2], "stop.txt", "")) { fprintf(stderr, "FAIL: stop.txt\n"); return 1; }
    if (!WaitState(state, 1, 5000)) { fprintf(stderr, "FAIL: trace recording did not stop\n"); return 1; }
    printf("SELFTEST DRIVEN\n");
    return 0;
}
