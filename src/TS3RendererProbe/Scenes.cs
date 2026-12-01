using System;
using Sims3.Gameplay;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.ActorSystems;
using Sims3.Gameplay.Autonomy;
using Sims3.Gameplay.Interactions;
using Sims3.Gameplay.InteractionsShared;
using Sims3.Gameplay.Interfaces;
using Sims3.Gameplay.Objects.Electronics;
using Sims3.SimIFace;

namespace TS3RendererProbe
{
    // Golden scenes with EA content (docs/spec/2026-12-01-design.md), started by "ts3r_scene <name> [seconds]":
    //   sit       the active Sim sits on the nearest free seat, stays, stands up
    //   computer  the Sim at the nearest computer (or the active Sim, sent to play games) types, then is cancelled
    //   carry     the active Sim picks a newspaper up from the floor, walks with it and puts it down
    // Each scene traces the actor and the object and marks its steps ("scene <name> <step>").
    internal static class Scenes
    {
        // Seconds the Sim stays in the loop (seated, typing) before the scene asks for the exit.
        private const float kHold = 7f;
        // The recording starts when the actor is this close to the object, so the walk there is not recorded.
        private const float kNear = 2.5f;
        private const float kRouteTimeout = 40f;
        // Seconds recorded after the scene asks for the exit, when the scene itself stops the recording.
        private const float kExit = 6f;

        internal static string Start(string name, float seconds)
        {
            Sim active = Sim.ActiveActor;
            if (active == null) return "no active Sim";
            switch (name)
            {
                case "sit":
                    {
                        GameObject seat = NearestSeat(active);
                        if (seat == null) return "no free seat";
                        InteractionInstance sit = Sit.Singleton.CreateInstance(seat, active,
                            new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true);
                        if (!active.InteractionQueue.AddNext(sit)) return "the queue refused Sit";
                        Simulator.AddObject(new Director(delegate { RunSit(active, seat, seconds); }));
                        return "sit: " + active.FullName + " on " + seat.GetType().Name;
                    }
                case "computer":
                    {
                        Computer computer = Nearest<Computer>(active, false);
                        if (computer == null) return "no computer";
                        Sim user = computer.UseCount > 0 ? computer.ActorsUsingMe[0] : null;
                        if (user == null)
                        {
                            InteractionInstance play = new Computer.PlayComputerGames.Definition(ComputerGames.BaseGames)
                                .CreateInstance(computer, active, new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true);
                            if (!active.InteractionQueue.AddNext(play)) return "the queue refused PlayComputerGames";
                        }
                        Simulator.AddObject(new Director(delegate { RunComputer(user ?? active, computer, user != null, seconds); }));
                        return "computer: " + (user ?? active).FullName + (user != null ? " (already there)" : "");
                    }
                case "carry":
                    {
                        Carry carry = Carry.Singleton.CreateInstance(active, active,
                            new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true) as Carry;
                        if (carry == null) return "cannot create the interaction";
                        carry.Seconds = seconds;
                        if (!active.InteractionQueue.AddNext(carry)) return "the queue refused the interaction";
                        return "carry: " + active.FullName;
                    }
            }
            return "unknown scene '" + name + "' (sit, computer, carry)";
        }

        private static void RunSit(Sim sim, GameObject seat, float seconds)
        {
            WaitUntil(delegate { return Distance(sim, seat) < kNear; }, kRouteTimeout);
            // The way to the seat can be long (stairs) even from close by: the time asked for is the limit to get
            // seated, and the scene stops the recording itself once the Sim has stood up.
            Recorder.Start(seconds + kHold + kExit, "sit", sim.ObjectId, seat.ObjectId);
            Recorder.Mark("scene sit begin");
            if (!WaitUntil(delegate { return sim.Posture != null && sim.Posture.Container == seat; }, seconds))
            {
                Recorder.Mark("scene sit never seated");
                Recorder.Stop();
                return;
            }
            Recorder.Mark("scene sit seated");
            Wait(kHold);
            Recorder.Mark("scene sit stand");
            sim.InteractionQueue.AddNext(Stand.Singleton.CreateInstance(seat, sim,
                new InteractionPriority(InteractionPriorityLevel.UserDirected), false, true));
            Wait(kExit);
            Recorder.Stop();
        }

        private static void RunComputer(Sim sim, Computer computer, bool alreadyThere, float seconds)
        {
            if (!alreadyThere) WaitUntil(delegate { return Distance(sim, computer) < kNear; }, kRouteTimeout);
            Recorder.Start(seconds, "computer", sim.ObjectId, computer.ObjectId);
            Recorder.Mark("scene computer begin" + (alreadyThere ? " in use" : ""));
            if (!WaitUntil(delegate { return computer.UseCount > 0; }, seconds))
            {
                Recorder.Mark("scene computer never used");
                return;
            }
            Recorder.Mark("scene computer using");
            Wait(alreadyThere ? kHold : kHold * 2f);
            Recorder.Mark("scene computer cancel");
            sim.InteractionQueue.CancelAllInteractions();
        }

        private static GameObject NearestSeat(Sim sim)
        {
            GameObject best = null;
            float bestDistance = float.MaxValue;
            foreach (GameObject obj in Sims3.Gameplay.Queries.GetObjects<GameObject>(sim.Position, 30f))
            {
                if (!obj.IsSittable || obj.InUse || SittingHelpers.CastToSittable(obj) == null) continue;
                float d = Distance(sim, obj);
                if (d < bestDistance)
                {
                    best = obj;
                    bestDistance = d;
                }
            }
            return best;
        }

        private static T Nearest<T>(Sim sim, bool freeOnly) where T : GameObject
        {
            T best = null;
            float bestDistance = float.MaxValue;
            foreach (T obj in Sims3.Gameplay.Queries.GetObjects<T>(sim.Position, 30f))
            {
                if (freeOnly && obj.InUse) continue;
                float d = Distance(sim, obj);
                if (d < bestDistance)
                {
                    best = obj;
                    bestDistance = d;
                }
            }
            return best;
        }

        private static float Distance(GameObject a, GameObject b)
        {
            return (a.Position - b.Position).Length();
        }

        private delegate bool Condition();

        // Polls once per simulator tick; false when the real-time limit passes first.
        private static bool WaitUntil(Condition condition, float seconds)
        {
            DateTime end = DateTime.Now.AddSeconds(seconds);
            while (!condition())
            {
                if (DateTime.Now > end) return false;
                Simulator.Sleep(0);
            }
            return true;
        }

        private static void Wait(float seconds)
        {
            WaitUntil(delegate { return false; }, seconds);
        }

        // A script task of its own, so a scene can wait for the Sim without sitting in the Sim's interaction queue.
        private sealed class Director : Task
        {
            private readonly Function mRun;

            internal Director(Function run)
            {
                mRun = run;
            }

            public override void Simulate()
            {
                try
                {
                    mRun();
                }
                catch (Exception ex)
                {
                    Recorder.Error("scene", ex);
                }
                Simulator.DestroyObject(ObjectId);
            }
        }

        // The carry scene runs on the Sim's own thread: CarrySystem and routing block the caller.
        public sealed class Carry : Interaction<Sim, Sim>
        {
            public float Seconds;

            [DoesntRequireTuning]
            private sealed class Definition : InteractionDefinition<Sim, Sim, Carry>
            {
                public override string GetInteractionName(Sim a, Sim target, InteractionObjectPair interaction)
                {
                    return "TS3Renderer carry";
                }

                public override bool Test(Sim a, Sim target, bool isAutonomous, ref GreyedOutTooltipCallback greyedOutTooltipCallback)
                {
                    return true;
                }
            }

            public static readonly InteractionDefinition Singleton = new Definition();

            public override bool Run()
            {
                try
                {
                    Vector3 start = Actor.Position;
                    Vector3 forward = Actor.ForwardVector;
                    ICarryable paper = GlobalFunctions.CreateObject("Newspaper", start + forward * 1.5f, Actor.Level, forward) as ICarryable;
                    if (paper == null)
                    {
                        Recorder.Error("carry", new Exception("cannot create the newspaper"));
                        return false;
                    }
                    Recorder.Start(Seconds, "carry", Actor.ObjectId, paper.ObjectId);
                    Recorder.Mark("scene carry pick up");
                    bool held = CarrySystem.PickUp(Actor, paper);
                    Recorder.Mark("scene carry walk held=" + held);
                    bool routed = Actor.RouteToPoint(start + forward * 4f);
                    Recorder.Mark("scene carry put down routed=" + routed);
                    CarrySystem.PutDownOnFloor(Actor);
                    Recorder.Mark("scene carry end");
                }
                catch (Exception ex)
                {
                    Recorder.Error("Carry.Run", ex);
                }
                return true;
            }
        }
    }
}
