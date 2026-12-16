using System;
using Sims3.Gameplay;
using Sims3.Gameplay.Core;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;
using Sims3.UI;

namespace TS3RendererProbe
{
    // The [Tunable] field makes the game read the tuning XML named after this class (instance =
    // FNV64("TS3RendererProbe.Boot"), written by tools\build-probe.ps1), which runs the static constructor.
    //
    // Console commands (they work without testingcheatsenabled):
    //   ts3r_rec [seconds] [label]   starts a TS3Rec.asi recording (default 10 s) and stamps the scene manifest into it
    //   ts3r_mark <text>             stamps a MARK into the running recording
    //   ts3r_stop                    stops the running recording
    //   ts3r_clips <seconds> <clip>… records the active Sim playing clips (PlayClips)
    //   ts3r_scene <name> [seconds]  records a golden scene (Scenes)
    //   ts3r_objclip x<objd> ...      records a mod's object and a Sim clip played with it (ObjClip)
    public static class Boot
    {
#pragma warning disable CS0414   // read by the game's tuning loader, not by code
        [Tunable]
        private static bool kInstantiator = false;
#pragma warning restore CS0414

        static Boot()
        {
            World.OnWorldLoadFinishedEventHandler += OnWorldLoadFinished;
        }

        private static void OnWorldLoadFinished(object sender, EventArgs e)
        {
            Register("ts3r_rec", "TS3Renderer: ts3r_rec [seconds] [label] records the scene with TS3Rec.asi.", OnRec);
            Register("ts3r_mark", "TS3Renderer: ts3r_mark <text> marks the running recording.", OnMark);
            Register("ts3r_stop", "TS3Renderer: ts3r_stop stops the running recording.", OnStop);
            Register("ts3r_clips", "TS3Renderer: ts3r_clips <seconds> <clip> [+clip ...] records the active Sim playing clips (+ = with blend).", OnClips);
            Register("ts3r_scene", "TS3Renderer: ts3r_scene sit|computer|carry|fridge|hug|child|dog|puppy|cat [seconds] records a golden scene.", OnScene);
            Register("ts3r_objclip", "TS3Renderer: ts3r_objclip x<objd> <machine> <sim clip> <object clip|-> <x> <z> <fx> <fz> [actor] [seconds] records a mod object's clip with the active Sim.", OnObjClip);
            Register("ts3r_objuse", "TS3Renderer: ts3r_objuse x<objd> <interaction type> [seconds] records the active Sim running a mod object's interaction.", OnObjUse);
            Recorder.Info("commands registered");
            Simulator.AddObject(new Sims3.Gameplay.OneShotFunctionTask(Status, StopWatch.TickStyles.Seconds, 5f));
        }

        // Every 5 s for 2 minutes after the world loads: whether the loading screen is gone, the game paused, a modal
        // window open (what a test run in the background cannot see when the UI does not show).
        private static int sStatus;

        private static void Status()
        {
            try
            {
                WindowBase modal = UIManager.GetModalWindow();
                Recorder.Info("status " + sStatus * 5 + " s: loading " + (LoadingScreenController.Instance != null)
                    + " layout " + LoadingScreenController.IsLayoutLoaded() + " paused " + GameUtils.IsPaused()
                    + " live " + GameStates.IsLiveState + " modal " + (modal != null ? modal.GetType().Name : "none")
                    + " tasks " + UIManager.TaskCount + " ticks " + SimClock.CurrentTicks);
            }
            catch (Exception ex)
            {
                Recorder.Error("status", ex);
            }
            if (++sStatus < 24) Simulator.AddObject(new Sims3.Gameplay.OneShotFunctionTask(Status, StopWatch.TickStyles.Seconds, 5f));
        }

        private static void Register(string name, string help, CommandHandler handler)
        {
            Commands.sGameCommands.Unregister(name);
            Commands.sGameCommands.Register(name, help, Commands.CommandType.General, handler);
        }

        // The console swallows exceptions from command handlers: each handler reports its own.
        private static int OnRec(object[] parameters)
        {
            try
            {
                float seconds = 10f;
                string label = "rec";
                if (parameters.Length > 0) float.TryParse(parameters[0].ToString(), out seconds);
                if (parameters.Length > 1) label = parameters[1].ToString();
                Notify("TS3Renderer: " + Recorder.Start(seconds, label));
            }
            catch (Exception ex)
            {
                Fail("ts3r_rec", ex);
            }
            return 1;
        }

        private static int OnMark(object[] parameters)
        {
            try
            {
                Recorder.Mark(string.Join(" ", Array.ConvertAll(parameters, delegate (object p) { return p.ToString(); })));
            }
            catch (Exception ex)
            {
                Fail("ts3r_mark", ex);
            }
            return 1;
        }

        private static int OnClips(object[] parameters)
        {
            try
            {
                if (parameters.Length < 2)
                {
                    Notify("TS3Renderer: ts3r_clips <seconds> <clip> [+clip ...]");
                    return 1;
                }
                float seconds;
                if (!float.TryParse(parameters[0].ToString(), out seconds)) seconds = 20f;
                string[] clips = new string[parameters.Length - 1];
                for (int i = 1; i < parameters.Length; i++) clips[i - 1] = parameters[i].ToString();
                Notify("TS3Renderer: " + PlayClips.Push(seconds, clips));
            }
            catch (Exception ex)
            {
                Fail("ts3r_clips", ex);
            }
            return 1;
        }

        private static int OnScene(object[] parameters)
        {
            try
            {
                float seconds = 25f;
                if (parameters.Length > 1) float.TryParse(parameters[1].ToString(), out seconds);
                Notify("TS3Renderer: " + (parameters.Length > 0 ? Scenes.Start(parameters[0].ToString(), seconds)
                    : "ts3r_scene sit|computer|carry|fridge|hug|child|dog|puppy|cat [seconds]"));
            }
            catch (Exception ex)
            {
                Fail("ts3r_scene", ex);
            }
            return 1;
        }

        private static int OnObjUse(object[] parameters)
        {
            try
            {
                Notify("TS3Renderer: " + ObjUse.Start(parameters));
            }
            catch (Exception ex)
            {
                Fail("ts3r_objuse", ex);
            }
            return 1;
        }

        private static int OnObjClip(object[] parameters)
        {
            try
            {
                Notify("TS3Renderer: " + ObjClip.Start(parameters));
            }
            catch (Exception ex)
            {
                Fail("ts3r_objclip", ex);
            }
            return 1;
        }

        private static int OnStop(object[] parameters)
        {
            try
            {
                Recorder.Stop();
            }
            catch (Exception ex)
            {
                Fail("ts3r_stop", ex);
            }
            return 1;
        }

        private static void Fail(string command, Exception ex)
        {
            Notify("TS3Renderer: " + command + " failed: " + ex.Message);
            Recorder.Error(command, ex);
        }

        internal static void Notify(string text)
        {
            // In the log too: a run in the background cannot see the notification.
            Recorder.Info(text);
            try
            {
                if (GameStates.IsInWorld())
                    StyledNotification.Show(new StyledNotification.Format(text, StyledNotification.NotificationStyle.kSystemMessage));
            }
            catch (Exception)
            {
                // Never let a notification break the game.
            }
        }
    }
}
