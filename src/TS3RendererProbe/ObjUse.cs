using System;
using System.Collections.Generic;
using Sims3.Gameplay;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Autonomy;
using Sims3.Gameplay.Core;
using Sims3.Gameplay.Interactions;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;

namespace TS3RendererProbe
{
    // "ts3r_objuse x<objd> <interaction type> [seconds]": a mod's object and one of its own interactions run by the active
    // Sim, as the player would push it, recorded whole: the mod's routing and its chain of clips (start, loops, stop),
    // what ts3r_objclip plays one clip at a time from the Sim's idle.
    //
    // The object (its OBJD instance, in hex) is made two metres in front of the active Sim. The interaction is the first
    // of the object's whose definition's type name contains <interaction type> (case ignored; name:<text> matches the
    // name the pie menu shows instead; "?" lists them in a mark
    // and stops). The recording traces the Sim and the object; it stops when the Sim's queue is empty, or after
    // `seconds` (default 40), when the interaction is cancelled and given 8 s to end, then `hold` seconds more (default
    // 2: a Sim left seated is recorded seated). Every run starts from the same place: the active Sim's spot at the first
    // ts3r_objuse, where a Sim left seated or lying by the run before is reset to, standing (2026-12-18: after a lounge
    // chair every later Sit found the Sim already seated and ended at once).
    internal static class ObjUse
    {
        private const float kInFront = 2f;
        private const float kSettle = 3f;
        private static bool sHomeSet;
        private static Vector3 sHome, sHomeForward;

        internal static string Start(object[] p)
        {
            if (p.Length < 2) return "ts3r_objuse x<objd> <interaction type> [seconds] [hold] [camera degrees] [turn degrees]";
            Sim sim = Sim.ActiveActor;
            if (sim == null) return "no active Sim";
            ulong objd = Convert.ToUInt64(p[0].ToString().Replace("0x", "").TrimStart('x', 'X'), 16);
            string wanted = p[1].ToString();
            float seconds = p.Length > 2 ? float.Parse(p[2].ToString(), System.Globalization.CultureInfo.InvariantCulture) : 40f;
            float hold = p.Length > 3 ? float.Parse(p[3].ToString(), System.Globalization.CultureInfo.InvariantCulture) : 2f;
            // the camera's side of the Sim while it acts: 0 in front, 90 on its right, -90 on its left (default 20)
            sCameraAngle = p.Length > 4 ? float.Parse(p[4].ToString(), System.Globalization.CultureInfo.InvariantCulture) * (float)Math.PI / 180f : 0.35f;
            // the object turned about the vertical from facing the way the Sim faces (0: its back to the Sim; 180: its
            // front)
            float turn = p.Length > 5 ? float.Parse(p[5].ToString(), System.Globalization.CultureInfo.InvariantCulture) * (float)Math.PI / 180f : 0f;
            if (!sHomeSet)
            {
                sHome = sim.Position;
                sHomeForward = sim.ForwardVector;
                sHomeForward.y = 0f;
                sHomeSet = true;
            }
            else if (sim.Posture != sim.Standing || (sim.Position - sHome).LengthSqr() > 0.01f)
            {
                sim.InteractionQueue.CancelAllInteractions();
                sim.SetObjectToReset();
                sim.SetPosition(sHome);
                sim.SetForward(sHomeForward);
            }
            GameObject obj = GlobalFunctions.CreateObjectOutOfWorld(new ResourceKey(objd, 0x319E4F1D, 0u)) as GameObject;
            if (obj == null) return "no object with OBJD " + objd.ToString("X16");
            if (obj is FailureObject)
            {
                obj.Destroy();
                return "OBJD " + objd.ToString("X16") + " made a FailureObject (its package did not load)";
            }
            float tc = (float)Math.Cos(turn), ts = (float)Math.Sin(turn);
            Vector3 forward = new Vector3(sHomeForward.x * tc + sHomeForward.z * ts, 0f, sHomeForward.z * tc - sHomeForward.x * ts);
            Vector3 position = sHome + sHomeForward * kInFront;
            if (!GlobalFunctions.FindGoodLocationNearby(obj, ref position, ref forward))
            {
                obj.Destroy();
                return "no free spot in front of the Sim";
            }
            obj.SetPosition(position);
            obj.SetForward(forward);
            obj.AddToWorld();
            // the camera on the spot between the Sim and the object, for screenshots of the use
            CameraController.RequestLerpToTarget((sHome + position) * 0.5f, 0.5f, false);
            List<InteractionObjectPair> pairs = obj.GetAllInteractionsForActor(sim);
            InteractionObjectPair found = null;
            string names = "";
            foreach (InteractionObjectPair pair in pairs)
            {
                string type = pair.InteractionDefinition.GetType().FullName;
                string shown = "";
                try
                {
                    InteractionInstanceParameters parameters = new InteractionInstanceParameters(pair, sim,
                        new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true);
                    shown = pair.InteractionDefinition.GetInteractionName(ref parameters) ?? "";
                }
                catch (Exception)
                {
                }
                names += (names.Length > 0 ? "|" : "") + type + (shown.Length > 0 ? "=" + shown : "");
                // name:<text> picks by the name the pie menu shows (a mod's debug entry per clip), else by the type
                bool match = wanted.StartsWith("name:", StringComparison.OrdinalIgnoreCase)
                    ? shown.ToLowerInvariant().Contains(wanted.Substring(5).ToLowerInvariant())
                    : type.ToLowerInvariant().Contains(wanted.ToLowerInvariant());
                if (found == null && wanted != "?" && match) found = pair;
            }
            if (found == null)
            {
                obj.Destroy();
                return "objuse: no interaction " + wanted + " among " + names;
            }
            InteractionObjectPair chosen = found;
            Simulator.AddObject(new Scenes.Director(delegate
            {
                Run(sim, obj, chosen, seconds, hold);
            }));
            return "objuse: " + sim.FullName + " " + chosen.InteractionDefinition.GetType().FullName + " on " + objd.ToString("X16");
        }

        private static float sCameraAngle;

        private static void Run(Sim sim, GameObject obj, InteractionObjectPair pair, float seconds, float hold)
        {
            sim.InteractionQueue.CancelAllInteractions();
            sim.Motives.MaxEverything();
            sim.Autonomy.IncrementAutonomyDisabled();
            try
            {
                Scenes.Wait(kSettle);
                Recorder.Start(seconds + hold + 30f, "objuse", sim.ObjectId, obj.ObjectId);
                Recorder.Mark("scene objuse begin " + obj.ObjectId.Value.ToString("X16") + " " + pair.InteractionDefinition.GetType().Name);
                InteractionInstance instance = pair.InteractionDefinition.CreateInstance(obj, sim,
                    new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true);
                if (!sim.InteractionQueue.AddNext(instance))
                {
                    Recorder.Mark("scene objuse refused");
                }
                else
                {
                    // the camera follows the Sim's chest, for screenshots of the use
                    Scenes.WaitUntil(delegate
                    {
                        // in front of the Sim, a little to its right and above, looking at its chest and hands
                        var chest = sim.Position + new Vector3(0f, 1.1f, 0f);
                        var f = sim.ForwardVector;
                        float c = (float)Math.Cos(sCameraAngle), s = (float)Math.Sin(sCameraAngle);
                        var front = new Vector3(f.x * c + f.z * s, 0f, f.z * c - f.x * s) * 2.3f + new Vector3(0f, 0.9f, 0f);
                        CameraController.RequestLerpToPositionAndTarget(chest + front, chest, 0.2f, false);
                        return sim.InteractionQueue.Count == 0;
                    }, seconds);
                    // how it ended: a Sit that never routes ends with the Sim standing where it started
                    Recorder.Mark("scene objuse state " + (sim.Posture != null ? sim.Posture.GetType().Name : "none") + " dist "
                        + (sim.Position - obj.Position).Length().ToString("0.00", System.Globalization.CultureInfo.InvariantCulture)
                        + " queue " + sim.InteractionQueue.Count);
                    if (sim.InteractionQueue.Count > 0)
                    {
                        Recorder.Mark("scene objuse cancel");
                        sim.InteractionQueue.CancelAllInteractions();
                        Scenes.WaitUntil(delegate { return sim.InteractionQueue.Count == 0; }, 8f);
                    }
                }
                Scenes.Wait(hold);
                Recorder.Mark("scene objuse end");
                Recorder.Stop();
            }
            finally
            {
                sim.Autonomy.DecrementAutonomyDisabled();
                obj.Destroy();
            }
        }
    }
}
