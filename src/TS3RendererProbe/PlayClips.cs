using System;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Autonomy;
using Sims3.Gameplay.Interactions;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;

namespace TS3RendererProbe
{
    // Golden scene "pure clip": the Sim plays named clips one after the other while the recorder runs, so the engine
    // can be checked against the game on a single clip with no other layer. A name starting with '+' plays through
    // "solo_generic" (with the state machine's blend); any other through "solo_generic_noblend" (Sim.PlaySoloAnimation).
    // Marks around each clip: "clip begin <name>", "clip end <name>".
    public sealed class PlayClips : Interaction<Sim, Sim>
    {
        public string[] Clips;
        public float Seconds;

        [DoesntRequireTuning]
        private sealed class Definition : InteractionDefinition<Sim, Sim, PlayClips>
        {
            public override string GetInteractionName(Sim a, Sim target, InteractionObjectPair interaction)
            {
                return "TS3Renderer clips";
            }

            public override bool Test(Sim a, Sim target, bool isAutonomous, ref GreyedOutTooltipCallback greyedOutTooltipCallback)
            {
                return true;
            }
        }

        public static readonly InteractionDefinition Singleton = new Definition();

        internal static string Push(float seconds, string[] clips)
        {
            Sim sim = Sim.ActiveActor;
            if (sim == null) return "no active Sim";
            PlayClips play = Singleton.CreateInstance(sim, sim, new InteractionPriority(InteractionPriorityLevel.UserDirected),
                false, true) as PlayClips;
            if (play == null) return "cannot create the interaction";
            play.Clips = clips;
            play.Seconds = seconds;
            if (!sim.InteractionQueue.AddNext(play)) return "the queue refused the interaction";
            return "queued " + clips.Length + " clips on " + sim.FullName;
        }

        public override bool Run()
        {
            try
            {
                Recorder.Start(Seconds, "clips");
                foreach (string entry in Clips)
                {
                    bool blend = entry.StartsWith("+");
                    string clip = blend ? entry.Substring(1) : entry;
                    Recorder.Mark("clip begin " + clip + (blend ? " blend" : " noblend"));
                    Actor.PlaySoloAnimation(clip, true, ProductVersion.BaseGame, blend);
                    Recorder.Mark("clip end " + clip);
                }
            }
            catch (Exception ex)
            {
                Recorder.Error("PlayClips.Run", ex);
            }
            return true;
        }
    }
}
