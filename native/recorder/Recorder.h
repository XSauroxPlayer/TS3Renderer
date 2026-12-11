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
constexpr uint32_t kCompBox = 0x50;                // bounding box in the component: min and max, 4 floats each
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
constexpr uint32_t kObjScriptId = 0x10;            // ISceneObject -> uint64 script ObjectId (seen in game, F1)

// Pose tree. ObjectUpdate reads one serialized tree per simulation frame from the two FrameDB streams (cur, prev),
// rebuilds the nodes and evaluates them: node->vt[2](ctx, pose), __thiscall. Stream: int[0] = cursor (negative, 0 at
// the end), int[3] = base, next byte to read at base + 1 + cursor; an object's record starts with its int32 size.
constexpr uint32_t kStreamCursor = 0, kStreamBase = 3;
constexpr uint32_t kMaxTreeBytes = 1u << 16;
// Evaluate of every concrete node class (vtables 0xFC210C..0xFC29A8, slot 2), found from the callers of the node base
// constructor FUN_0054c540. Type ids (vt[0]) in docs/albero-pose.md.
constexpr uint32_t kRvaNodeEvaluate[] = {
    0x14CD70, 0x14D090, 0x14D210, 0x14D380, 0x14DAF0, 0x14E950, 0x14F360, 0x150920, 0x154CA0, 0x159360,
    0x15BE00, 0x15CC70, 0x15D2E0, 0x15D4B0, 0x15DCB0, 0x15E8A0, 0x162970, 0x1655E0, 0x165980 };
constexpr uint32_t kNodeEvaluates = sizeof(kRvaNodeEvaluate) / sizeof(kRvaNodeEvaluate[0]);
constexpr uint32_t kNodeBytes = 0x400;             // raw node memory dumped per evaluation (clip node: 0x3CC used)
// Evaluation context: world 4x4, +0x40 rig, +0x44 comp, +0x48 object lookup, +0x4C additive buffer, +0x50 dt,
// +0x54 flags, +0x60 node state of the previous update, +0xE0 node state written by this update, +0x160 dirty byte.
constexpr uint32_t kCtxBytes = 0x200;              // dumped before and after each evaluation (v4; 0x60 after only in v3)
constexpr uint32_t kCtxComp = 0x44, kCtxLookup = 0x48, kCtxAdditive = 0x4C;
// IK target table at *(pose + 0x44): one entry of 0x3020 bytes per chain type (2 arms, 2 legs, root, spare). Entry:
// +0 groups begin, +4 groups end, +0x3010 float total weight. Group (0x300 bytes): +0 targets begin, +4 targets end,
// +0x2F0 weight sum, +0x2F4 weight, +0x2F8 mask. Target (0x40 bytes): +0 quat, +0x10 position, +0x20 uint64 object
// id, +0x28 int32 slot bone.
constexpr uint32_t kPoseIkTable = 0x44, kIkChains = 6, kIkEntryBytes = 0x3020, kIkEntryTotal = 0x3010,
                   kIkGroupBytes = 0x300, kIkTargetBytes = 0x40, kIkTargetId = 0x20, kIkTargetSlot = 0x28,
                   kMaxIkGroups = 32, kMaxIkTargets = 32;
constexpr uint32_t kNodeIk = 7, kNodeLookAt = 9;   // indices in kRvaNodeEvaluate
constexpr uint32_t kLookAtId = 0x40, kLookAtSlot = 0x48;   // look-at node: uint64 target object id, int32 slot bone
constexpr uint32_t kCompVtSlotMatrix = 0x2C;       // bool __thiscall comp->vt[11](int slotBone, float out[16])
// The animation clock in seconds, read by pose nodes (FUN_005655e0, a pet's breathing); written through a pointer.
constexpr uint32_t kClock = 0x11CEDA8;
// Tunables and debug switches of the pose nodes, dumped once per recording (GLOB chunk).
constexpr uint32_t kGlobals[][2] = { { 0x1150280, 0x3C0 }, { 0x11CE7F0, 0x20 } };   // {VA, bytes}
// RigPose (0x19B30 bytes): +0x30 rig, +0x34 LOCAL (0x30 per bone: pos, quat, scale), +0x52 uint16 bone count,
// +0x19B10 root delta (two vec4).
constexpr uint32_t kPoseLocal = 0x34, kPoseBones = 0x52, kPoseHeadBytes = 0x60, kPoseTail = 0x19B10,
                   kPoseTailBytes = 0x20, kLocalStride = 0x30, kMaxPoseBones = 300;

// Simulation side. FUN_0076c960, void __thiscall(FrameWriter* w, float time): closes the FrameDB message of one
// simulation frame; w[0] = frame number (the simFrame ObjectUpdate later gets), byte w[1] = something to write.
constexpr uint32_t kRvaFrameWrite = 0x36C960;
// Jazz requests of the scripts: the native ends of ScriptCore.SACS (icall_ScriptCore_SACS__SACS_*Impl), __cdecl.
// args = stack dwords (a ulong or an ObjectGuid takes two, a ResourceKey four: instance, type, group); strings = bit
// per dword that holds a MonoString*. The game's strings have no sync word: int32 length at +4, UTF-16 chars at +8
// (the SACS host reads them so: slot 0x58, 0xD711B0, gives the chars; slot 0x5C, 0xD711C0, the length).
struct JazzCall { const char* name; uint32_t rva; uint8_t args; uint8_t strings; };
constexpr JazzCall kJazzCalls[] = {
    { "AcquireDriver", 0x3684C0, 7, 0 },         // host id, machine instance, group, type, priority, callback
    { "AcquireDriverNoYield", 0x367830, 6, 0 },
    { "ReleaseDriver", 0x367410, 1, 0 },
    { "SetEventQueue", 0x366F90, 2, 0 },
    { "SetActor", 0x367940, 4, 0 },              // driver, actor hash, object id
    { "SetParam", 0x366FD0, 3, 0 },              // driver, parameter hash, value hash
    { "SetParamString", 0x367000, 3, 4 },
    { "SetParamComposite", 0x366DC0, 4, 6 },     // driver, prefix, name, value hash
    { "SetParamCompositeVal", 0x366E90, 4, 14 },
    { "EnterState", 0x3670A0, 3, 0 },            // driver, actor hash, state hash
    { "RequestState", 0x3674D0, 7, 0 },          // driver, actor, state, flags, timeout, bridge driver, bridge actor
    { "Pause", 0x367100, 2, 0 },
    { "Continue", 0x367130, 2, 0 },
    { "UpdateEventFilter", 0x367160, 5, 0 },
    { "StopAllAnimation", 0x367BB0, 2, 0 },
    { "SetClipInterruptible", 0x367C70, 4, 0 },
    { "SetRig", 0x368E90, 6, 0 } };
constexpr uint32_t kJazzCallCount = sizeof(kJazzCalls) / sizeof(kJazzCalls[0]);
constexpr uint32_t kJazzArgs = 8, kMaxJazzString = 256;
constexpr uint32_t kMonoStringLength = 4, kMonoStringChars = 8;

// Animation requests, simulation side (docs/registratore.md). The animation component (interface at component + 8,
// vtable 0x10443A0): Play = bool __thiscall(priority, controller, mode, float blendIn, float blendOut, byte, sync
// master, sync flag, byte), stop of one priority, stop of all. Component: +4 owner object, +0x24 runtime, runtime
// +0xB0 track manager. Each priority has a SequenceController (0x70 bytes, +0x68 priority): queue (7 arguments:
// controller, blendIn, blendOut, byte, sync master, sync flag, byte), next (the same), now (5: controller, blendIn,
// blendOut, two bytes), stop. A ClipController (vtable 0xFC2BB0) holds at +0x5D0 the clip (key at +8: instance,
// type, group) and its times.
constexpr uint32_t kRvaCompPlay = 0x53EBB0, kRvaCompStopTrack = 0x53CA40, kRvaCompStopAll = 0x53CA90;
constexpr uint32_t kRvaSeqQueue = 0x167070, kRvaSeqNext = 0x167C40, kRvaSeqNow = 0x167DB0, kRvaSeqStop = 0x167AC0;
// void __thiscall(component, float dt): one step of a component's tracks (FUN_00941680 cuts the frame's time in
// steps of 1/30 s).
constexpr uint32_t kRvaCompStep = 0x53EE60;
constexpr uint32_t kCompInterface = 8, kCompOwner = 4, kCompRuntime = 0x24, kRuntimeTracks = 0xB0;
constexpr uint32_t kRvaClipControllerVt = 0xBC2BB0, kClipControllerClip = 0x5D0, kClipKey = 8;
// A controller that plays another one at a speed (vtable 0xFC3140, FUN_0056fad0: +0x2C the inner controller, +0x30
// the speed; routing plays it, e.g. before an idle). Of one whose inner controller is a ClipController the record
// keeps that clip in clip/clipKey/clipState and the speed at raw + kAnimSpeedAt (free in both kinds of raw).
constexpr uint32_t kRvaScaledControllerVt = 0xBC3140, kScaledInner = 0x2C, kScaledSpeed = 0x30, kAnimSpeedAt = 0x7C;
enum AnimKind : uint32_t { kAnimPlay, kAnimStopTrack, kAnimStopAll, kAnimSeqQueue, kAnimSeqNext, kAnimSeqNow,
                           kAnimSeqStop };

// Inside the Jazz driver (version 8). An actor (the driver's view of one object) waits in a state at +0x6C: 0 free,
// 1 its clip is queued, 2 started, 3 started and interruptible, 7 almost over. A watcher (vtable 0x1021380) listens
// to the clips the actor plays and moves that state; the driver's update then walks the machine.
//   SetState  bool __thiscall(actor, int state)           FUN_008019d0
//   Driver    void __thiscall(driver)                     FUN_008040d0, the driver's update
//   Actor     void __thiscall(driver, actor)              FUN_00803500, one actor's turn in it
//   Started / Progress / Ended  void __thiscall(watcher, notification*, x): a clip's first update, an update in its
//   last 35 frames, the one that ends it. notification = {controller, ..., bytes at +0x14: the clip's last needed
//   event has fired, +0x15, +0x16}.
constexpr uint32_t kRvaActorSetState = 0x4019D0, kRvaDriverUpdate = 0x4040D0, kRvaActorUpdate = 0x403500;
constexpr uint32_t kRvaWatchStarted = 0x405120, kRvaWatchProgress = 0x405250, kRvaWatchEnded = 0x405D70;
constexpr uint32_t kActorDriver = 4, kActorState = 0x10, kActorLoop = 0x18, kActorNext = 0x1C, kActorTarget = 0x24,
                   kActorWait = 0x6C, kActorBytes = 0x70, kStateName = 0x28;
constexpr uint32_t kDriverPending = 0x11C, kDriverFlags = 0x144;
constexpr uint32_t kWatcherClip = 0x14, kWatcherActor = 0x18, kWatcherTarget = 0x1C;
constexpr uint32_t kControllerId = 0x20, kClipLocal = 0x5DC, kClipDuration = 0x5E8, kNotifyFlags = 0x14;
enum InsideKind : uint32_t { kInSetState, kInDriver, kInActor, kInStarted, kInProgress, kInEnded };

// File: FileHeader, then chunks {uint32 tag, uint32 size, payload[size]}. Little-endian, packed.
constexpr char kMagic[8] = {'T', 'S', '3', 'R', 'E', 'C', 0, 0};
constexpr uint32_t kVersion = 9;
constexpr uint32_t kTagPose = 0x45534F50;  // "POSE": PoseHeader + float[nBones][16]
constexpr uint32_t kTagRig = 0x20474952;   // "RIG ": RigHeader + raw rig head + raw bone entries + names
                                           // (per bone: uint8 length + chars, v2)
constexpr uint32_t kTagObj = 0x204A424F;   // "OBJ ": ObjHeader + raw object head + raw component head
constexpr uint32_t kTagMark = 0x4B52414D;  // "MARK": uint64 qpc + text
constexpr uint32_t kTagTree = 0x45455254;  // "TREE" (v3): TreeHeader + cur record bytes + prev record bytes
constexpr uint32_t kTagNode = 0x45444F4E;  // "NODE" (v3): NodeHeader + ctx + node (before) + pose head + pose tail
                                           // + LOCAL[nBones] (after the evaluation). v4: NodeHeader + ctx before +
                                           // ctx after + node (before) + pose head + pose tail + LOCAL + IK table
                                           // (after): per chain IkChainHeader, per group IkGroupHeader + raw group
                                           // + targets
constexpr uint32_t kTagAdditive = 0x20444441;  // "ADD " (v4): AdditiveHeader + LOCAL-shaped deltas; written when a
                                               // traced node's ctx shows a buffer not dumped yet
constexpr uint32_t kTagTarget = 0x20544754;    // "TGT " (v4): TargetHeader, one per object an IK or look-at node
                                               // aimed at (v5: with the bounding box)
constexpr uint32_t kTagGlobals = 0x424F4C47;   // "GLOB" (v4): per region uint32 VA, uint32 bytes, data
constexpr uint32_t kTagFrame = 0x4D415246;     // "FRAM" (v6): FrameHeader, when the simulation closes a frame
constexpr uint32_t kTagJazz = 0x5A5A414A;      // "JAZZ" (v6): JazzHeader + name + args[nArgs] + per string argument
                                               // uint32 chars + UTF-16; written when the call returns
constexpr uint32_t kTagAnim = 0x4D494E41;      // "ANIM" (v7): AnimHeader, at the entry of an animation request
constexpr uint32_t kTagStep = 0x50455453;      // "STEP" (v7): StepHeader, at the entry of a component's step
constexpr uint32_t kTagInside = 0x544E494A;    // "JINT" (v8): InsideHeader, when a call inside the Jazz driver
                                               // returns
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
    uint32_t update;       // v3: the traced update this pose closes, kNoFrame when not traced
};
struct TreeHeader {       // written when a traced object's update starts
    uint64_t qpc;
    uint32_t thread;
    uint32_t simFrame;
    float interp;
    uint32_t obj;
    uint32_t update;       // running index of traced updates in this file; NODE and POSE chunks carry it too
    uint32_t curBytes;     // 0 when the stream is missing or in error
    uint32_t prevBytes;
};
struct NodeHeader {       // written when a node's Evaluate returns, inside a traced object's update
    uint64_t qpc;
    uint32_t thread;
    uint32_t obj;
    uint32_t update;       // running index of traced updates in this file: groups the nodes of one update
    uint32_t enter;        // order of entry inside the update (parents enter before their children)
    uint32_t depth;        // 0 = called from the update itself
    uint32_t node;
    uint32_t vtable;
    uint32_t ctx;
    uint32_t pose;
    uint32_t local;        // pose's LOCAL pointer
    uint32_t nBones;       // 0 when the pose could not be read
    uint32_t additive;     // v4: index of the ADD chunk the ctx pointed at, kNoFrame without buffer
    uint32_t tableBytes;   // v4: bytes of IK table after LOCAL, 0 when the pose has none
    float clock;           // v9: the animation clock (kClock) when the node returned; pets' breathing reads it
};
struct IkChainHeader { uint32_t entry, begin, end, nGroups; float total; };
struct IkGroupHeader { uint32_t group, begin, end, nTargets; };
struct AdditiveHeader { uint32_t index, update, buffer, nBones; };
struct TargetHeader {     // what the game's own lookups returned right after the node's evaluation
    uint32_t update, enter;
    uint32_t id[2];
    int32_t slot;
    uint32_t comp;         // lookup(id), 0 when the object is not there
    uint32_t self;         // ctx + kCtxComp
    uint32_t hasSlot;      // comp->SlotMatrix(slot) returned true (asked only for other objects, slot != -1)
    float world[16];       // comp + kCompWorld
    float slotMatrix[16];
    float box[8];          // v5: comp + kCompBox
};
struct FrameHeader {
    uint64_t qpc;
    uint32_t thread;
    uint32_t frame;
    float time;
    uint32_t pending;      // the writer's byte: 0 = nothing is written for this call
};
struct JazzHeader {
    uint64_t qpcEnter, qpcExit;   // a call can wait for the simulation (AcquireDriver, RequestState)
    uint32_t thread;
    uint32_t frameEnter, frameExit;   // frame of the last FRAM chunk at entry and at return, kNoFrame before the first
    uint32_t result;       // eax at return (noise for the void calls)
    uint32_t nameBytes;
    uint32_t nArgs;
};
struct AnimHeader {
    uint64_t qpc;
    uint32_t thread;
    uint32_t frame;        // frame of the last FRAM chunk, kNoFrame before the first
    uint32_t kind;         // AnimKind
    uint32_t self;         // the component (not its interface) or the SequenceController
    uint32_t nArgs;
    uint32_t args[9];      // stack dwords
    uint32_t controller;   // the controller argument, 0 for the stops
    uint32_t controllerVt;
    uint32_t clip;         // of a ClipController, else 0
    uint32_t clipKey[4];   // instance (two dwords), type, group
    uint8_t clipState[0x30];   // ClipController + 0x5D0
    uint8_t raw[0x80];     // component: its first 0x30 bytes, 0x40 of its owner, the track manager pointer;
                           // SequenceController: its 0x70 bytes
};
struct StepHeader {
    uint64_t qpc;
    uint32_t thread;
    uint32_t frame;
    uint32_t comp;
    uint32_t owner;
    float dt;
};
struct InsideHeader {
    uint64_t qpc;          // at entry
    uint32_t thread;
    uint32_t frame;
    uint32_t kind;         // InsideKind
    uint32_t self;         // actor (SetState, Actor: the second argument), driver, watcher
    uint32_t actor;        // the actor it is about, 0 for Driver
    int32_t waitBefore, waitAfter;   // the actor's wait state
    uint32_t state[4];     // name hashes of the actor's current, loop, next and target states at entry, 0 = none
    uint32_t value[6];     // SetState: state asked, result. Driver: pending bytes, flags dword at +0x144.
                           // Actor: the actor's dword at +0x70 before and after (+0x72 heads for a target from a
                           // loop, +0x73 came into a loop state and has played nothing since); 0 in older files.
                           // Watcher: controller id, notification bytes, the watcher's clip id, its target byte,
                           // the clip's time and duration (float bits; a ClipController's)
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
