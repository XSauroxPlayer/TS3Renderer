using System;
using Sims3.Gameplay;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Core;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;

namespace TS3RendererProbe
{
    // "ts3r_objclip x<objd> <machine> <sim clip> <object clip|-> <x> <z> <fx> <fz> [actor] [seconds]": a mod's object
    // and a Sim clip played with it, as a golden scene for tools/rec2scene.py and tools/scenecheck.py.
    //
    // The object (its OBJD instance, in hex) is made two metres in front of the active Sim; the Sim is put on the spot
    // (x, z) of the object's space (x right, z the object's forward), facing (fx, fz) there, as a mod's routing would
    // leave it. After three seconds standing the recording starts, tracing the Sim and the object; then the calls a
    // mod makes to play a clip with an object (TheSims3AspirationSystem, Ts2Object.PlayWithObject and PlayClipOn):
    //   object: solo_generic, AnimationName = <object clip>, x = object, Enter, Play Animation, Exit (no wait); an
    //           object without a Sacs component (packages built before it) plays the clip bare, as the mod does;
    //   Sim:    <machine>, AnimationName = <sim clip>, x = Sim, <actor> (default ts2object, "-" none) = object, Enter,
    //           Play Animation, Exit (each waits, as on the Sim's own thread). A clip without an IK machine is the
    //           mod's Sim.PlaySoloAnimation: machine solo_generic, actor "-".
    // The object's clip starts when the Sim's machine enters Play Animation, so the two start together as in the
    // mod's interactions.
    // The recording stops `seconds` (default 4) after the Sim's Exit returns.
    internal static class ObjClip
    {
        private const float kInFront = 2f;
        private const float kSettle = 3f;
        // Where the Sim stood at the first objclip of the game session: every scene starts from there. Each scene moves
        // the Sim to the clip's spot, so without this a long run walked the Sim 30 m across the lot (into walls, off the
        // camera, where the game stopped evaluating its pose tree in full; 2026-12-14).
        private static bool sHomeSet;
        private static Vector3 sHome, sHomeForward;

        internal static string Start(object[] p)
        {
            if (p.Length < 8)
                return "ts3r_objclip x<objd> <machine> <sim clip> <object clip|-> <x> <z> <fx> <fz> [actor] [seconds]";
            Sim sim = Sim.ActiveActor;
            if (sim == null) return "no active Sim";
            // The console turns a word that starts with a digit into a number (0 for most OBJDs): write it as x<hex>.
            ulong objd = Convert.ToUInt64(Text(p[0]).Replace("0x", "").TrimStart('x', 'X'), 16);
            string machine = Text(p[1]), simClip = Text(p[2]), objectClip = Text(p[3]);
            float x = Number(p[4]), z = Number(p[5]), fx = Number(p[6]), fz = Number(p[7]);
            string actor = p.Length > 8 ? Text(p[8]) : "ts2object";
            float after = p.Length > 9 ? Number(p[9]) : 4f;
            GameObject obj = GlobalFunctions.CreateObjectOutOfWorld(new ResourceKey(objd, 0x319E4F1D, 0u)) as GameObject;
            if (obj == null) return "no object with OBJD " + objd.ToString("X16");
            if (obj is FailureObject)
            {
                obj.Destroy();
                return "OBJD " + objd.ToString("X16") + " made a FailureObject (its package did not load)";
            }
            if (!sHomeSet)
            {
                sHome = sim.Position;
                sHomeForward = sim.ForwardVector;
                sHomeSet = true;
            }
            else
            {
                sim.SetPosition(sHome);
                sim.SetForward(sHomeForward);
            }
            try
            {
                Camera.FocusOnSelectedSim();
            }
            catch (Exception)
            {
                // the camera is a nicety: the scene goes on without it
            }
            Vector3 forward = sim.ForwardVector;
            forward.y = 0f;
            Vector3 position = sim.Position + forward * kInFront;
            if (!GlobalFunctions.FindGoodLocationNearby(obj, ref position, ref forward))
            {
                obj.Destroy();
                return "no free spot in front of the Sim";
            }
            obj.SetPosition(position);
            obj.SetForward(forward);
            obj.AddToWorld();
            // The spot in world space (TheSims3AspirationSystem Ts2Route.Place): the object's x axis is (fz, -fx).
            Vector3 of = obj.ForwardVector;
            Vector3 spot = new Vector3(position.x + x * of.z + z * of.x, position.y, position.z - x * of.x + z * of.z);
            Vector3 facing = new Vector3(fx * of.z + fz * of.x, 0f, -fx * of.x + fz * of.z);
            sim.SetPosition(spot);
            sim.SetForward(facing);
            Simulator.AddObject(new Scenes.Director(delegate
            {
                Run(sim, obj, machine, simClip, objectClip, actor, after);
            }));
            return "objclip: " + sim.FullName + " at " + obj.GetType().Name + " " + objd.ToString("X16");
        }

        private static void Run(Sim sim, GameObject obj, string machine, string simClip, string objectClip,
            string actor, float after)
        {
            // The machine runs outside the Sim's queue: without this the Sim's own autonomy goes on beside it (a phone
            // idle at a higher priority hid the clip for 3.7 s, an interaction ended the clip early, 2026-12-14).
            sim.InteractionQueue.CancelAllInteractions();
            // Full motives: after a hundred scenes the Sim fell asleep on the floor in the middle of a clip.
            sim.Motives.MaxEverything();
            sim.Autonomy.IncrementAutonomyDisabled();
            try
            {
                Record(sim, obj, machine, simClip, objectClip, actor, after);
            }
            finally
            {
                sim.Autonomy.DecrementAutonomyDisabled();
                // Gone at the end, or the next objclip finds no free spot in front of the Sim.
                obj.Destroy();
            }
        }

        private static void Record(Sim sim, GameObject obj, string machine, string simClip, string objectClip,
            string actor, float after)
        {
            Scenes.Wait(kSettle);
            Recorder.Start(after + 60f, "objclip", sim.ObjectId, obj.ObjectId);
            Recorder.Mark("scene objclip begin " + obj.ObjectId.Value.ToString("X16") + " " + simClip);
            Scenes.Wait(1f);
            StateMachineClient[] objectMachine = new StateMachineClient[1];
            StateMachineClient simMachine = StateMachineClient.Acquire(sim, machine);
            try
            {
                simMachine.SetParameter("AnimationName", simClip, ProductVersion.BaseGame);
                simMachine.SetActor("x", sim);
                if (actor != "-") simMachine.SetActor(actor, obj);
                // The object's clip starts when the Sim's machine enters Play Animation. From the standing idle the Sim
                // first plays a_idleBlend_16frames_x (0.533 s, started by Enter, waited for by Play Animation); in the
                // mod's own interactions the Sim has left its idle before PlaySimClip (the walk, the clip before), so
                // there the object's clip and the Sim's start together (ts3r_objuse: 40 pairs within 0.031 s,
                // 2026-12-17). Started before the Sim's Enter, or right after it, the object ran 0.56-0.76 s ahead.
                if (objectClip != "-")
                    simMachine.AddOneShotStateEnteredEventHandler("Play Animation", delegate
                    {
                        objectMachine[0] = StartObjectClip(obj, objectClip);
                    });
                simMachine.EnterState("x", "Enter");
                Recorder.Mark("scene objclip play");
                simMachine.RequestState("x", "Play Animation");
                simMachine.RequestState("x", "Exit");
                Recorder.Mark("scene objclip exit");
            }
            finally
            {
                simMachine.Dispose();
            }
            Scenes.Wait(after);
            Recorder.Mark("scene objclip end");
            Recorder.Stop();
            if (objectMachine[0] != null) objectMachine[0].Dispose();
        }

        // TheSims3AspirationSystem Ts2Object.PlayClip: the object's solo_generic, no wait; null when it played bare.
        private static StateMachineClient StartObjectClip(GameObject obj, string objectClip)
        {
            try
            {
                StateMachineClient m = StateMachineClient.Acquire(obj.ObjectId, "solo_generic", AnimationPriority.kAPDefault, false);
                m.SetParameter("AnimationName", objectClip);
                m.SetActor("x", obj);
                m.EnterState("x", "Enter");
                m.RequestState(false, "x", "Play Animation");
                m.RequestState(false, "x", "Exit");
                return m;
            }
            catch (SacsErrorException)
            {
                // TheSims3AspirationSystem Ts2Object.PlayClipOn: no Sacs component, the clip without a machine.
                ulong clip = ResourceUtils.HashString64(objectClip) & 0x7FFFFFFFFFFFFFFFul;
                Animation.PlayAnimation(obj.ObjectId, 10000u, new ResourceKey(clip, 0x6B20C4F3, 0u));
                Recorder.Mark("scene objclip object bare " + objectClip);
                return null;
            }
        }

        private static string Text(object o)
        {
            return o.ToString();
        }

        private static float Number(object o)
        {
            return float.Parse(o.ToString(), System.Globalization.CultureInfo.InvariantCulture);
        }
    }
}
