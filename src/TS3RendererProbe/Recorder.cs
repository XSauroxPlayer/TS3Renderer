using System;
using System.Collections.Generic;
using System.Globalization;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;

namespace TS3RendererProbe
{
    // Talks to TS3Rec.asi. Scripts cannot write files except export files (Simulator.CreateExportFile), which land in
    // Documents\Electronic Arts\The Sims 3 as "<prefix>Export_<hash>.xml"; the ASI polls that folder for
    // TS3RecCmd_*.xml every 100 ms and runs each <Cmd> in order (native/recorder/dllmain.cpp, TakeProbeCommands).
    internal static class Recorder
    {
        // Objects within this distance of the active Sim go into the manifest, besides every Sim.
        private const float kManifestRadius = 20f;
        private static int sFileCounter;

        // Starts a recording and stamps the manifest: one "obj" mark per Sim and per nearby object, so the native
        // pointers in the recording can be tied to script objects (by position at the start, and by ObjectId once its
        // native offset is known), plus a "clock" mark with the simulation time.
        internal static string Start(float seconds, string label)
        {
            List<string> cmds = new List<string>();
            cmds.Add("record " + F(seconds) + " " + label);
            cmds.Add("mark " + Clock());
            int n = 0;
            foreach (GameObject obj in ManifestObjects())
            {
                cmds.Add("mark " + Describe(obj));
                ++n;
            }
            Send(cmds);
            return "recording " + F(seconds) + " s '" + label + "', " + n + " objects in the manifest";
        }

        internal static void Mark(string text)
        {
            Send(new List<string>(new string[] { "mark " + Clock() + " " + text }));
        }

        internal static void Stop()
        {
            Send(new List<string>(new string[] { "stop" }));
        }

        private static string Clock()
        {
            return "clock simticks=" + SimClock.CurrentTicks;
        }

        private static IEnumerable<GameObject> ManifestObjects()
        {
            Dictionary<ulong, bool> seen = new Dictionary<ulong, bool>();
            foreach (Sim sim in Sims3.Gameplay.Queries.GetObjects<Sim>())
            {
                seen[sim.ObjectId.Value] = true;
                yield return sim;
            }
            Sim active = Sim.ActiveActor;
            if (active == null) yield break;
            foreach (GameObject obj in Sims3.Gameplay.Queries.GetObjects<GameObject>(active.Position, kManifestRadius))
            {
                if (seen.ContainsKey(obj.ObjectId.Value)) continue;
                seen[obj.ObjectId.Value] = true;
                yield return obj;
            }
        }

        // "obj <id> <x> <y> <z> <fx> <fy> <fz> <class> <name>": the name may contain spaces and comes last.
        private static string Describe(GameObject obj)
        {
            Vector3 p = obj.Position;
            Vector3 f = obj.ForwardVector;
            string name;
            try
            {
                Sim sim = obj as Sim;
                name = sim != null ? sim.FullName : obj.CatalogName;
            }
            catch (Exception)
            {
                name = "";
            }
            return "obj " + obj.ObjectId.Value.ToString("X16") + " " + F(p.x) + " " + F(p.y) + " " + F(p.z) + " " + F(f.x) + " "
                + F(f.y) + " " + F(f.z) + " " + obj.GetType().FullName + " " + name;
        }

        private static string F(float v)
        {
            return v.ToString("0.####", CultureInfo.InvariantCulture);
        }

        private static void Send(List<string> cmds)
        {
            uint handle = 0u;
            try
            {
                // The name sorts in sending order: the ASI runs the files by name.
                Simulator.CreateExportFile(ref handle, "TS3RecCmd_" + DateTime.Now.ToString("yyyyMMddHHmmss") + "_"
                    + (++sFileCounter).ToString("D6") + "__");
                if (handle == 0u) return;
                CustomXmlWriter writer = new CustomXmlWriter(handle);
                writer.WriteStartDocument();
                writer.WriteStartElement("TS3RecCmd");
                foreach (string cmd in cmds)
                    writer.WriteElementString("Cmd", cmd.Replace("&", "&amp;").Replace("<", "&lt;").Replace(">", "&gt;"));
                writer.WriteEndDocument();   // also closes the file
                handle = 0u;
            }
            catch (Exception ex)
            {
                Boot.Notify("TS3Renderer: cannot write the command file: " + ex.Message);
            }
            finally
            {
                if (handle != 0u) Simulator.CloseScriptErrorFile(handle);
            }
        }
    }
}
