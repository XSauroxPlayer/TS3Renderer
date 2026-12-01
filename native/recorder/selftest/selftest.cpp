// selftest.cpp - host for TS3Rec.asi outside the game. It exports two functions with the same calling conventions as
// the hooked TS3W.exe functions, loads the .asi in selftest mode, drives one recording through record.txt / stop.txt
// and calls the fakes with known data. tests/test_recorder_selftest.py then checks the .ts3rec file.
// Usage: TS3RecSelfTest.exe <path to TS3Rec.asi> <output folder>
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include "../Recorder.h"

using namespace ts3rec;

#pragma comment(linker, "/EXPORT:SelfTestBuildMatrices=@SelfTestBuildMatrices@12")

struct FakePose { float seed; };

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

// ObjectUpdate stand-in: evaluates "the pose" (seed from the frame) and builds the matrices, like the game.
extern "C" __declspec(dllexport) __declspec(noinline) int __cdecl SelfTestObjectUpdate(uint32_t simFrame, int*, int*,
                                                                                        float interp, int*) {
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

int main(int argc, char** argv) {
    if (argc < 3) { fprintf(stderr, "usage: TS3RecSelfTest <TS3Rec.asi> <folder>\n"); return 2; }
    CreateDirectoryA(argv[2], NULL);
    SetEnvironmentVariableA("TS3REC_SELFTEST", "1");
    SetEnvironmentVariableA("TS3REC_DIR", argv[2]);
    gBuild = (BuildFn)GetProcAddress(GetModuleHandleA(NULL), "SelfTestBuildMatrices");
    typedef int(__cdecl* UpdateFn)(uint32_t, int*, int*, float, int*);
    UpdateFn update = (UpdateFn)GetProcAddress(GetModuleHandleA(NULL), "SelfTestObjectUpdate");
    HMODULE asi = LoadLibraryA(argv[1]);
    if (!asi || !gBuild || !update) { fprintf(stderr, "FAIL: load\n"); return 1; }
    typedef LONG(__cdecl* StateFn)();
    StateFn state = (StateFn)GetProcAddress(asi, "TS3RecState");
    if (!state || !WaitState(state, 1, 5000)) { fprintf(stderr, "FAIL: hooks not ready\n"); return 1; }

    // Fake object graph: obj {vtable, id}, component {id, world}, render state {rig, matrices}, rig with 3 bones.
    static void* vtable[8] = { NULL, NULL, NULL, (void*)FakeQuery };
    static BYTE obj[kObjHeadBytes];
    *(void***)obj = vtable;
    *(uint32_t*)(obj + kObjIdLo) = 0x11223344; *(uint32_t*)(obj + kObjIdHi) = 0x55667788;
    *(uint32_t*)(gComp + kObjIdLo) = 0xAABBCCDD; *(uint32_t*)(gComp + kObjIdHi) = 0x01020304;
    float* world = (float*)(gComp + kCompWorld);
    for (int i = 0; i < 16; ++i) world[i] = (float)(i % 5 == 0);
    world[12] = 1; world[13] = 2; world[14] = 3;
    static BYTE bones[3 * kBoneEntry];
    for (int i = 0; i < (int)sizeof(bones); ++i) bones[i] = (BYTE)(i / kBoneEntry + 1);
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
    if (!WriteText(argv[2], "stop.txt", "")) { fprintf(stderr, "FAIL: stop.txt\n"); return 1; }
    if (!WaitState(state, 1, 5000)) { fprintf(stderr, "FAIL: recording did not stop\n"); return 1; }
    printf("SELFTEST DRIVEN\n");
    return 0;
}
