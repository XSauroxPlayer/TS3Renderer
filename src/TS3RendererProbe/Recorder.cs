using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.CAS;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;
using Sims3.SimIFace.CAS;

namespace TS3RendererProbe
{
    // Talks to TS3Rec.asi. Scripts cannot write files except export files (Simulator.CreateExportFile), which land in
    // Documents\Electronic Arts\The Sims 3 as "<prefix>Export_<hash>.xml"; the ASI polls that folder for
    // TS3RecCmd_*.xml every 100 ms and runs each <Cmd> in order (native/recorder/dllmain.cpp, TakeProbeCommands).
    // Anything that goes wrong is written to TS3RendererProbe_Error_*.xml in the same folder: command handlers run
    // inside the game's console, which swallows exceptions silently.
    internal static class Recorder
    {
        // Objects within this distance of the active Sim go into the manifest, besides every Sim.
        private const float kManifestRadius = 20f;
        private static int sFileCounter;

        // Starts a recording, then stamps the manifest: one "obj" mark per Sim and per nearby object, so the native
        // pointers in the recording can be tied to script objects (by position at the start, and by ObjectId once its
        // native offset is known), plus a "clock" mark with the simulation time. The record command goes first, in
        // its own file, so a failing manifest cannot stop the recording.
        internal static string Start(float seconds, string label)
        {
            Sim active = Sim.ActiveActor;
            return active != null ? Start(seconds, label, active.ObjectId) : Start(seconds, label, new ObjectGuid[0]);
        }

        // The pose trees of the traced objects are recorded node by node (TREE and NODE chunks).
        internal static string Start(float seconds, string label, params ObjectGuid[] traced)
        {
            List<string> first = new List<string>(new string[] { "record " + F(seconds) + " " + label });
            foreach (ObjectGuid id in traced) first.Add("trace " + id.Value.ToString("X16"));
            Send("TS3RecCmd", first);
            List<string> cmds = new List<string>();
            List<string> errors = new List<string>();
            cmds.Add("mark " + Clock());
            foreach (GameObject obj in ManifestObjects(errors))
            {
                try
                {
                    cmds.Add("mark " + Describe(obj));
                    Sim sim = obj as Sim;
                    if (sim != null) cmds.Add("mark " + DescribeOutfit(sim));
                }
                catch (Exception ex)
                {
                    errors.Add("describe " + obj.GetType().FullName + ": " + ex);
                }
            }
            Send("TS3RecCmd", cmds);
            if (errors.Count > 0) Send("TS3RendererProbe_Error", errors);
            return "recording " + F(seconds) + " s '" + label + "', " + (cmds.Count - 1) + " objects in the manifest"
                + (errors.Count > 0 ? ", " + errors.Count + " errors" : "");
        }

        internal static void Mark(string text)
        {
            Send("TS3RecCmd", new List<string>(new string[] { "mark " + Clock() + " " + text }));
        }

        internal static void Stop()
        {
            Send("TS3RecCmd", new List<string>(new string[] { "stop" }));
        }

        // TS3RendererProbe_Info_*.xml: shows that the probe loaded and can write export files.
        internal static void Info(string text)
        {
            Send("TS3RendererProbe_Info", new List<string>(new string[] { text }));
        }

        internal static void Error(string what, Exception ex)
        {
            Send("TS3RendererProbe_Error", new List<string>(new string[] { what + ": " + ex }));
        }

        private static string Clock()
        {
            return "clock simticks=" + SimClock.CurrentTicks;
        }

        private static List<GameObject> ManifestObjects(List<string> errors)
        {
            List<GameObject> objs = new List<GameObject>();
            Dictionary<ulong, bool> seen = new Dictionary<ulong, bool>();
            try
            {
                foreach (Sim sim in Sims3.Gameplay.Queries.GetObjects<Sim>())
                {
                    seen[sim.ObjectId.Value] = true;
                    objs.Add(sim);
                }
            }
            catch (Exception ex)
            {
                errors.Add("sims: " + ex);
            }
            try
            {
                Sim active = Sim.ActiveActor;
                if (active != null)
                {
                    foreach (GameObject obj in Sims3.Gameplay.Queries.GetObjects<GameObject>(active.Position, kManifestRadius))
                    {
                        if (seen.ContainsKey(obj.ObjectId.Value)) continue;
                        seen[obj.ObjectId.Value] = true;
                        objs.Add(obj);
                    }
                }
            }
            catch (Exception ex)
            {
                errors.Add("objects: " + ex);
            }
            return objs;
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

        // "outfit <id> <age|gender|species flags> <MorphWeightA..D> parts <CASP>,... blends <FACE>=<amount>,...":
        // what the game builds the Sim's body shape from (engine/bodyshape.py). Floats as their bits in hex.
        private static string DescribeOutfit(Sim sim)
        {
            SimOutfit outfit = sim.CurrentOutfit;
            SimDescription d = sim.SimDescription;
            StringBuilder text = new StringBuilder("outfit " + sim.ObjectId.Value.ToString("X16") + " "
                + ((uint)d.Age | (uint)d.Gender | (uint)d.Species).ToString("X") + " " + Bits(outfit.MorphWeightA) + " "
                + Bits(outfit.MorphWeightB) + " " + Bits(outfit.MorphWeightC) + " " + Bits(outfit.MorphWeightD) + " parts ");
            CASPart[] parts = outfit.Parts;
            for (int i = 0; i < parts.Length; i++)
            {
                text.Append(i > 0 ? "," : "").Append(parts[i].Key.InstanceId.ToString("X16"));
            }
            text.Append(" blends ");
            SimOutfit.BlendInfo[] blends = outfit.Blends;
            for (int i = 0; i < blends.Length; i++)
            {
                text.Append(i > 0 ? "," : "").Append(blends[i].key.InstanceId.ToString("X16")).Append("=")
                    .Append(Bits(blends[i].amount));
            }
            return text.ToString();
        }

        private static string Bits(float v)
        {
            return BitConverter.ToUInt32(BitConverter.GetBytes(v), 0).ToString("X8");
        }

        private static string F(float v)
        {
            return v.ToString("0.####", CultureInfo.InvariantCulture);
        }

        // One export file per call, root element = prefix, one element per entry. The name sorts in sending order:
        // the ASI runs its files by name.
        private static void Send(string prefix, List<string> entries)
        {
            uint handle = 0u;
            try
            {
                Simulator.CreateExportFile(ref handle, prefix + "_" + DateTime.Now.ToString("yyyyMMddHHmmss") + "_"
                    + (++sFileCounter).ToString("D6") + "__");
                if (handle == 0u)
                {
                    Boot.Notify("TS3Renderer: cannot create the export file " + prefix);
                    return;
                }
                CustomXmlWriter writer = new CustomXmlWriter(handle);
                writer.WriteStartDocument();
                writer.WriteStartElement(prefix);
                foreach (string entry in entries)
                    writer.WriteElementString(prefix == "TS3RecCmd" ? "Cmd" : "Line",
                        entry.Replace("&", "&amp;").Replace("<", "&lt;").Replace(">", "&gt;"));
                writer.WriteEndDocument();   // also closes the file
                handle = 0u;
            }
            catch (Exception ex)
            {
                Boot.Notify("TS3Renderer: cannot write " + prefix + ": " + ex.Message);
            }
            finally
            {
                if (handle != 0u) Simulator.CloseScriptErrorFile(handle);
            }
        }
    }
}
