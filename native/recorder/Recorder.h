// Recorder.h - TS3Rec.asi: addresses in TS3W.exe 1.67 and the .ts3rec file format, shared with the selftest host.
// Findings behind every offset: docs/registratore.md.
#pragma once
#include <stdint.h>

namespace ts3rec {

constexpr uint32_t kExeTimestamp = 0x52D872DAu;   // TS3W.exe 1.67 PE stamp

// Per-object render-side pose update (FrameDB interpolation): int __cdecl(uint simFrame, int* cur, int* prev,
// float interp, ISceneObject* obj). It evaluates the pose tree into a RigPose and calls BuildWorldMatrices.
constexpr uint32_t kRvaObjectUpdate = 0x540B10;
// RenderState::BuildWorldMatrices: void __thiscall(RenderState* rs, RigPose* pose). Fills rs->worldMatrices with one
// 4x4 float matrix per bone, MODEL space (root bone = its local transform, child = parent * local).
constexpr uint32_t kRvaBuildWorldMatrices = 0x173430;

constexpr uint32_t kIidAnimComponent = 0x17F1D88;  // obj->vt[3](iid): component with the object world matrix
constexpr uint32_t kObjVtQuery = 0x0C;
constexpr uint32_t kObjIdLo = 0x08, kObjIdHi = 0x0C; // candidate 64-bit object id (as in IK target binding)
constexpr uint32_t kCompWorld = 0x80;              // 4x4 float world matrix in the component
constexpr uint32_t kRsRig = 0x20;                  // RenderState -> RigResource
constexpr uint32_t kRsMatrices = 0x28;             // RenderState -> float[nBones][16]
constexpr uint32_t kRigBonesBegin = 0x2C;          // RigResource bone vector (begin, end), entries of 0x70 bytes
constexpr uint32_t kRigBonesEnd = 0x30;
constexpr uint32_t kBoneEntry = 0x70;
constexpr uint32_t kBoneNameBegin = 0x40, kBoneNameEnd = 0x44; // bone name chars [begin, end), not terminated
constexpr uint32_t kBoneHash = 0x5C;               // FNV-1 32 of the lower-case name (seen in game, F0)
constexpr uint32_t kRigKey = 0x08;                 // rig head: uint64 instance, uint32 type 0x8EAF13DE (_RIG)
constexpr uint32_t kMaxBones = 1024;

// File: FileHeader, then chunks {uint32 tag, uint32 size, payload[size]}. Little-endian, packed.
constexpr char kMagic[8] = {'T', 'S', '3', 'R', 'E', 'C', 0, 0};
constexpr uint32_t kVersion = 2;
constexpr uint32_t kTagPose = 0x45534F50;  // "POSE": PoseHeader + float[nBones][16]
constexpr uint32_t kTagRig = 0x20474952;   // "RIG ": RigHeader + raw rig head + raw bone entries + names
                                           // (per bone: uint8 length + chars, v2)
constexpr uint32_t kTagObj = 0x204A424F;   // "OBJ ": ObjHeader + raw object head + raw component head
constexpr uint32_t kTagMark = 0x4B52414D;  // "MARK": uint64 qpc + text
constexpr uint32_t kRigHeadBytes = 0x40;
constexpr uint32_t kObjHeadBytes = 0x100;
constexpr uint32_t kCompHeadBytes = 0x300;
constexpr uint32_t kNoFrame = 0xFFFFFFFFu;
constexpr uint32_t kMaxBoneName = 127;
constexpr uint32_t kMaxMark = 4096;

#pragma pack(push, 1)
struct FileHeader {
    char magic[8];
    uint32_t version;
    uint32_t exeStamp;
    uint64_t qpcFrequency;
};
struct PoseHeader {
    uint64_t qpc;
    uint32_t seq;          // running index of POSE chunks in this file
    uint32_t thread;
    uint32_t simFrame;     // enclosing ObjectUpdate's simFrame, kNoFrame outside one
    float interp;          // enclosing ObjectUpdate's interp, 0 outside one
    uint32_t obj;          // ISceneObject*, 0 outside an ObjectUpdate
    uint32_t objId[2];     // obj + kObjIdLo / kObjIdHi
    uint32_t comp;         // obj->Query(kIidAnimComponent)
    uint32_t compId[2];    // comp + kObjIdLo / kObjIdHi
    float world[16];       // comp + kCompWorld, zeros without comp
    uint32_t renderState;
    uint32_t rig;
    uint32_t nBones;
};
struct RigHeader {
    uint32_t rig;
    uint32_t nBones;
};
struct ObjHeader {
    uint32_t obj;
    uint32_t comp;
};
#pragma pack(pop)

}  // namespace ts3rec
