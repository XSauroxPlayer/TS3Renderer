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
    // of the object's whose definition's type name contains <interaction type> (case ignored; "?" lists them in a mark
    // and stops). The recording traces the Sim and the object; it stops when the Sim's queue is empty, or after
    // `seconds` (default 40), when the interaction is cancelled and given 8 s to end.
    internal static class ObjUse
    {
        private const float kInFront = 2f;
        private const float kSettle = 3f;

        internal static string Start(object[] p)
        {
            if (p.Length < 2) return "ts3r_objuse x<objd> <interaction type> [seconds]";
            Sim sim = Sim.ActiveActor;
            if (sim == null) return "no active Sim";
            ulong objd = Convert.ToUInt64(p[0].ToString().Replace("0x", "").TrimStart('x', 'X'), 16);
            string wanted = p[1].ToString();
            float seconds = p.Length > 2 ? float.Parse(p[2].ToString(), System.Globalization.CultureInfo.InvariantCulture) : 40f;
            GameObject obj = GlobalFunctions.CreateObjectOutOfWorld(new ResourceKey(objd, 0x319E4F1D, 0u)) as GameObject;
            if (obj == null) return "no object with OBJD " + objd.ToString("X16");
            if (obj is FailureObject)
            {
                obj.Destroy();
                return "OBJD " + objd.ToString("X16") + " made a FailureObject (its package did not load)";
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
            List<InteractionObjectPair> pairs = obj.GetAllInteractionsForActor(sim);
            InteractionObjectPair found = null;
            string names = "";
            foreach (InteractionObjectPair pair in pairs)
            {
                string type = pair.InteractionDefinition.GetType().FullName;
                names += (names.Length > 0 ? "|" : "") + type;
                if (found == null && wanted != "?" && type.ToLowerInvariant().Contains(wanted.ToLowerInvariant())) found = pair;
            }
            if (found == null)
            {
                obj.Destroy();
                return "objuse: no interaction " + wanted + " among " + names;
            }
            InteractionObjectPair chosen = found;
            Simulator.AddObject(new Scenes.Director(delegate
            {
                Run(sim, obj, chosen, seconds);
            }));
            return "objuse: " + sim.FullName + " " + chosen.InteractionDefinition.GetType().FullName + " on " + objd.ToString("X16");
        }

        private static void Run(Sim sim, GameObject obj, InteractionObjectPair pair, float seconds)
        {
            sim.InteractionQueue.CancelAllInteractions();
            sim.Motives.MaxEverything();
            sim.Autonomy.IncrementAutonomyDisabled();
            try
            {
                Scenes.Wait(kSettle);
                Recorder.Start(seconds + 30f, "objuse", sim.ObjectId, obj.ObjectId);
                Recorder.Mark("scene objuse begin " + obj.ObjectId.Value.ToString("X16") + " " + pair.InteractionDefinition.GetType().Name);
                InteractionInstance instance = pair.InteractionDefinition.CreateInstance(obj, sim,
                    new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true);
                if (!sim.InteractionQueue.AddNext(instance))
                {
                    Recorder.Mark("scene objuse refused");
                }
                else
                {
                    Scenes.WaitUntil(delegate { return sim.InteractionQueue.Count == 0; }, seconds);
                    if (sim.InteractionQueue.Count > 0)
                    {
                        Recorder.Mark("scene objuse cancel");
                        sim.InteractionQueue.CancelAllInteractions();
                        Scenes.WaitUntil(delegate { return sim.InteractionQueue.Count == 0; }, 8f);
                    }
                }
                Scenes.Wait(2f);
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
