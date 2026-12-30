# TS3Renderer

[Italiano](README.it.md)

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/xsauroxplayer)

An offline replica of The Sims 3's animation engine, built to fix animations between Sims, pets and objects in mods
without starting the game. It records what the real game computes (TS3W.exe 1.67), replays the same pipeline in
Python and compares the two, bone by bone, to the bit.

## Status

On every recording made so far (sitting, computer, carrying, fridge, hugs, a child, a dog, a cat) the engine gives
the game's bone matrices **bit for bit**: clip sampling, blends, mixer, additive body shape, IK onto object slots,
look-at, heading, cached frames, and the pets' own nodes (breathing, root bind, their look-at and heading). What
still comes from the game is input, not computation: routing, the script's choices (what a Sim looks at) and draw
timing. `docs/albero-pose.md` lists every node and rule, with the game function it comes
from.

The chain from a scene's script calls to the bones is in place, piece by piece, each checked against the game:
Jazz driver → tracks (`engine/driver.py`, `engine/sequence.py`), tracks → the simulation's pose tree
(`engine/simtree.py`, `tools/simtree.py`), pose tree → drawn pose (`engine/poser.py`, `tools/posercheck.py`, which
runs every recorded update from the simulation's trees alone).

`tools/scene.py` plays a scene through that chain with no game running: objects, the Jazz state machines the
scripts would drive, and the scripts' calls tick by tick (`examples/hug.json`, two Sims hugging). It writes every
object's bone matrices per tick. What the game would decide elsewhere has a default: chance from a seed, no routing,
no look-at unless asked. A Sim's outfit in the scene gives its body shape and its meshes:
`tools/meshview.py` draws them skinned by the scene's matrices (flat shading, no textures or fat/fit morphs).
A Sim with `"life": true` gets what the game gives every Sim it creates: its first idle, then the idle and face
drivers with its age and sex; checked on all 13 Sims born in the recordings, whose requests to their tracks come out
equal to the game's (`tools/scenecheck.py --plays --steps`, with the idle's chance from `tools/jazzwalk.py`). A
driver's `"choices"` replays such a run; a `"play"` call starts a clip straight on a track. Scene files may name
states, parameters and values (`"param": "x:Age", "value": "Adult"`); `tools/jazznames.py` finds the names of most Jazz hashes in the
installed game's script assemblies and writes them to `out/` for the tools' output.

`tools/scenecheck.py` holds a scene against a recording of the same moment, drawing when the game drew. In
`examples/hug.json` (two idles, the social, the bridge between them) the game's 86 ticks of the hug come out with every
bone matrix of both Sims equal bit for bit, from four ticks after the clips start (before that, Pablo's head comes
out of a look-at the scene does not have). `tools/rec2scene.py` writes a scene from a stretch of a recording: the
objects where the game had them, the drivers acquired in the stretch with their chance, the scripts' calls, and
with options what the scripts did beside Jazz (look-at targets, cuts, other requests to the tracks) and what the
tracks and pose states held when the stretch starts. The fridge (Pablo opens it, takes out the ice cream carton,
closes it: two machines, three objects) comes out equal bit for bit from its third tick until the game routes
Pablo away, 127 ticks, with every request to the three objects' tracks equal.

Mods too: a scene may load extra packages (`"packages"`), make an object from its OBJD (`"objd"`, drawn with its
own mesh) and place it relative to another (`"at"`). A TS2 reward converted by TheSims3AspirationSystem (the Smart
Milk, a Sim clip and the object's paired clip, recorded with the probe's `ts3r_objclip`) comes out equal bit for bit
from the moment the converted clip starts. `tools/animcheck.py` looks for the defects of a played scene: the body
inside an object or itself, feet under the floor or sliding, sudden jumps. On the Smart Milk it finds the jump the
game shows too: the idle's IK (hands on the thighs, feet and root held in the world) lets go at once when the
0.53 s blend into a converted clip without IK chains ends.
`tools/ikfix.py` plays the scene again with the clip given the IK channels the game's own clips carry (computed from
its pose: world bones, hand offsets, poles): no jump left, and after the blend the pose stays the clip's (0.09 cm on
average). `tools/clipcheck.py` reads every Sim clip of a mod's packages, no scene needed: missing IK chains, unkeyed
poles, bones turning more in one frame than the game's clips do (a flipped wrist), hands that swing off their path
between two keys where an arm switches targets. `tools/clipfix.py` writes the
fix: a copy of the package whose adult Sim clips carry those IK channels and have their one-frame flips smoothed,
along with hands, feet or a head that leave their path for one to three keys and come back, and a key of the body's
core that turns off a spin; every clip read back and checked, every other resource copied as it is. The thresholds
leave all of the game's own adult Sim clips (FullBuild0) untouched. Checked in game: the Smart Milk's
`getSmartMilk_success` played from the written package no longer jumps when its blend in ends (root 5.5 cm, left
hand 55 cm in one frame before; under 1 cm and 2 cm after, as the clip moves). Over the 145 reward clips of
TheSims3AspirationSystem recorded both ways, clips with a jump over 10 cm in the blend in went from 93 to 4, and
clips with a jump over 30 cm after it from 9 to 1.

The recorder can also run the game in the background (`tools/bgrun.py`), for recordings on a PC someone is using:
the window stays behind the others and is never activated, the real mouse and keyboard never reach the game, and
the test drives it with clicks, keys and console lines, and takes screenshots from the back buffer.

## Requirements

- Windows, Python 3.12+ with `numpy` (`pip install -r requirements.txt`). `engine/f32.py` runs the x86 `rsqrtss` /
  `rcpss` instructions themselves, so the engine needs an x86-64 CPU.
- The Sims 3 installed. Resources are read from the installed packages, never copied: the folder is found from the
  registry, or set `TS3_ROOT` to the folder holding `The Sims 3` and its packs. `TS3_USER` overrides the Documents
  folder (for mods).
- To record: Visual Studio 2022 (C++ x86) for the recorder, .NET SDK and s3pe for the script probe (see
  [CONTRIBUTING.md](CONTRIBUTING.md)). Runs in the background (`tools/bgrun.py`) also need the elevated helper of
  TS3PlayTestingTools, a separate tool not published here; the fixes for mods need none of this.

## Quick start

```
pip install -r requirements.txt
python -m pytest -q tests                      # no game needed
python tools/compare.py <recording.ts3rec>     # engine against game on a recording, node by node
python tools/posercheck.py <recording.ts3rec>  # the drawn poses from the simulation's trees alone
python tools/scene.py examples/hug.json         # a scene played by the engine alone: bone matrices per tick
python tools/meshview.py examples/hug.npz       # its Sims drawn with their outfits' meshes
python tools/scenecheck.py examples/hug.json <hug recording> 3629 84   # the scene against the game
python tools/rec2scene.py <rec> <first> <last> <object ids> --choices --looks --others --before --out s.json
python tools/bodyshape.py <recording.ts3rec>   # a Sim's body shape from its outfit
python tools/animcheck.py s.npz --start <tick>  # defects of a played scene: inside objects, floor, slides, jumps
python tools/ikfix.py s.json <clip> fixed.npz     # the same scene with the clip given the game's IK channels
python tools/ikpull.py <recording.ts3rec> --names mod.package  # how far the game's IK moved each clip's hands, feet, pelvis
python tools/rec2npz.py <recording.ts3rec> s.npz --objd <OBJD>  # a recording's own poses as a scene npz, for animcheck
python tools/seatcheck.py --package mod.package   # every seat of a mod, offline: does a Sim float, sink, sit half off
python tools/seatcheck.py --clips --package mod.package  # a mod's own seated clips on the game's chairs and sofa
python tools/seatcheck.py s.npz                   # the same for a Sim recorded on a mod's seat
python tools/clipcheck.py <mod package or folder> # quick check of a mod's Sim clips, no scene
python tools/clipdiff.py <old> <new>              # two versions of a mod's Sim clips: what got better or worse
python tools/paircheck.py <mod package or folder> # each Sim clip against its object's clip (a2o/o2a)
python tools/jazzcheck.py <mod package or folder> [--out fixed] # Jazz machines not laid out as EA's, mended
python tools/clipfix.py mod.package fixed.package  # the mod's adult Sim clips with the fixes written
python tools/modfix.py <mod folder> --out fixed      # clipfix on every package, and a report for the author
python tools/bgrun.py start                         # the game in the background, for a recording on a PC in use
```

Recordings are `.ts3rec` files written by the recorder into `out\recs` of this repository (the folder named in
`Documents\Electronic Arts\The Sims 3\TS3Rec\output.txt`, written by `tools\install-recorder.ps1`; without it, `TS3Rec`). They hold
data computed by the game, so they are not shared here: make your own (`docs/registratore.md`).

## Fixing a mod's Sim animations

For modders, no recording and no game run needed (the game must be installed: its packages give the Sim rig):

```
python tools/modfix.py "<Mods folder of the mod, or some of its packages>" --out fixed
```

`fixed/` gets a copy of every package whose adult Sim clips needed something, under the same names; put them in
place of the originals (keep the originals out of `Mods`). A clip's actor is read from its name, past a prefix of
the mod's own (`cpTS4_a2o_cowplant_feed_idle_x` is an adult's), and by its ending (`a2p_..._y` is the toddler's);
children's, toddlers' and pets' clips (`ad`, `al`, `ac`, `ah`...) are left out. What the copies get:

- the IK chains the game's own clips carry (feet and root in the world, hands, poles), computed from each clip's own
  pose, so the clip blends in from the Sims' idles without the jump at the end of the blend;
- one-frame flips of a bone smoothed (a wrist turned over for a key), hands, feet or a head that leave their path for
  one to three keys and come back, and a key of the body that leaves a spin;
- a twist the source kept within -90..90 degrees turned on past 90 (a wrist whose skin spun 170 degrees in a frame);
- in an object's clip paired with a Sim clip (`o2a_x` with `a2o_x`), a bone keyed off its turn for a frame (a crank's
  counter-rotation keyed halfway across the 360 degree wrap, so the slot the Sim holds by IK turned 148 degrees and
  the hand swung 30 cm), and the arms of the Sim clip that hold that object over the same frames (the converter had
  taken them from the bad key). Of the game's 3503 object clips one has such a key;
- a clip that already has world targets but no live target on an arm gets the arm's too (Open for Business's 24
  shopping-bag clips: the left hand's only target never weighs, so the game held that hand where the clip before put
  it for the whole blend and it jumped 33 cm when the blend ended). Targets keyed at weight 0 throughout do the
  same: TS4 conversions such as CowplantTS4 and edited phone clips jumped 17.6 cm at the median in game, 1.65 cm
  fixed (50 clips). A Sim seated or lying on an object (feet and root held on its `sit_template`) is left as it is;
- a loop whose first frame or two hold another pose takes the pose its last frame closes on (a hand 66 cm off at the
  start of each round of `repossess_loopUpDown`; one clip of the rewards, one of Open for Business, none of 1500 of
  the game's).

The converted clips also get two fixes the game's own clips rarely need (`--keep-turns` leaves them out):
- a bone's turn over 90 degrees in one frame that stays there (a hand pose switched at once) is spread over a few
  frames, at most 30 degrees each, unless the bone is moving fast (a throw): in game
  `LemonadeStandAdult_SellAdult`'s hand went from 86 to 16 degrees per 1/60 s of change of turn, where the game's own
  clips stay under 30 (it would change 50 of the game's 3343 clips: finger grabs, a few wrists); a spread that makes
  a limb bone below it turn faster in the model than before is undone (a thigh and a foot turning against each other
  around a calf too fast to spread: the foot, still before, turned 127 degrees in one frame), after a second try that
  also spreads the fast bones hanging from a bone spread on that frame, whose speed is its turn, not a throw
  (the love tub's `hotTub_cuddler_makeout_reject`: 105 degrees a frame at the calf, 33 after);
- a limb that wobbles (a step over 45 degrees between steps the other way, where the way across is slow:
  reNuYuSenso_getOut's upper arm rolling +21, -63, +32 degrees between steps of 4 to 9) is smoothed, unless the
  hand or foot at its end keeps a steady path through it (a forearm twisting while the hand turns back the other
  way: smoothed alone, the hand would jump); reNuYuSenso_getOut's hand went from 70 to 8 degrees a frame. The
  game's own clips do it in 32 of 3343 (fires, fights), the rewards in 13 of 348, Open for Business in 47 of 901.

Arms are left to the IK where an object's target holds them in full. Over the rewards in game the bone turns over 60
degrees per 1/60 s after the blend in went from 11 clips to 1, and none got worse over repeated runs.

Each rule is calibrated on the game's own adult Sim clips (FullBuild0's 3343): the path and spin rules would change
none of them; the flip rule smooths 45 (19 of them on fingers only, most others in fights), and 13 share the twist
slip (wrists in bed cuddles). `fixed/report.md` lists,
per package and clip, what was changed and what is left for the author (a body that starts metres from the clip's
root, a hand pose switched in one frame, an arm switching targets at once...) with what to do about it. The report
also holds what the package's state machines, seats and seated clips give in the checks below (jazzcheck,
seatcheck --package and --clips: a seat a Sim floats over or sinks into, a seated clip with straight legs, a prop
object no package has), so one command covers a mod; `--no-seats` skips the seats.
`tools/clipcheck.py` gives the same findings without writing anything. Checked in game on TheSims3AspirationSystem's
rewards (145 clips recorded both ways): clips with a jump over 10 cm when they blend in went from 93 to 4. On
Elanvr's Open for Business conversion (59 clips, each recorded at least twice both ways), the median jump went from
20.8 to 1.7 cm (the game's own clips: 2.0) and clips over 10 cm from 39 to 1 (an electrocution loop,
which the game enters from its start clip, not from an idle as the test does).

`tools/paircheck.py` checks each Sim clip against its object's clip (`a2o_x` against `o2a_x`). Where the Sim's IK
holds a hand on the object at full weight, the game puts the hand on the object's slot plus the clip's offset, which
a converter makes from the clip's own hand: the two meet (0.1 cm in every pair of the rewards). It reports the frames
where they part (an arm changed without its object) and a slot that jumps for a frame (the counterfeiting machine's
crank: 17 cm at frame 41 of `counterfeit_stop`). The Sim's spot in the object's space is fitted when not given, and
comes out as the mod's own to the millimetre. modfix puts these findings in its report. Measured in game
(2026-12-17), the mod's interactions start a pair's two clips within 0.03 s, which is what paircheck assumes.

`tools/jazzcheck.py` reads a mod's Jazz state machines as the game's own are laid out (every machine of the game and
the 349 of 74 mod packages installed here read; two did not). A Play node's clip pattern written without the zero unit
EA puts after its characters (s3py's writer leaves it out) is mended: an even-length pattern such as `{Clip}` otherwise
ends 4 bytes early. With TheSims3AspirationSystem's Love Tub this crashed the game in its Jazz code at every get in
(ACCESS_VIOLATION at 0x007f74e3, twice); with the mended machines the Sim gets in and sits (2026-12-17). modfix mends
them too and lists them in its report.
It also lists the props a mod's machines make from an object no installed package has (the mod's own, the other
mods, the game's products): the game makes nothing and the Sim's hand stays empty. Of 540 such objects in the game's
and the installed mods' machines, five were missing here: store and expansion objects not installed, and a
third-party pregnancy mod's ultrasound device left out of its download. `--no-props` skips this (it reads every
installed package's index, about 30 s).

`tools/seatcheck.py` tells how a Sim sits on a mod's chair, sofa, stool or bench: how far the lower torso and thighs
float over the seat's upward faces, how deep they go into it, how much of them rests on it, and whether the arms go
into the armrests. A mod's seat runs the game's seating script and clips, so a mesh that does not match its seat bones
shows here. With `--package` it needs no game run: it seats a Sim on every seat bone with every loop the game plays
there and solves the clips' IK on the seat's bones as the game does; on 122 seats recorded in game it gives the same
numbers (gap within 0.1 cm for 9 in 10). The limits sit just past the game's own seats (205 of them, every posture,
none flagged); a seat 8 cm off is caught, 3 to 5 cm is within what the game's own seats do. With `--clips` it checks a
mod's own clips for a seated Sim instead, on base game chairs and a sofa: a clip that keeps the Sim over the seat or
in it, and one that leaves the legs straight (an upper body clip of another game, such as TS2's seated overlays,
made into a whole body clip: the Sim stands in the chair). Of the game's own 476 such clips only one goes past a
limit (a snack bowl eaten seated: the arms into a living chair's armrests). A clip made for an object's own seat (a
booth, a throne, an interrogation chair: a word of its name or an actor of its IK table says so) is tried on that
object instead, when it is installed or given; else it is listed as not checked. A recording made into an npz by `tools/rec2npz.py` can be checked the same way.

## Layout

| Folder | What |
|---|---|
| `engine/` | the replica: packages, clips, rigs, pose nodes, IK, look-at, Jazz driver, body shape, pets |
| `tools/` | recording reader (`ts3rec.py`), comparisons with the game, builds of the recorder and probe |
| `native/recorder/` | `TS3Rec.asi`, the in-game recorder (C++, MinHook) |
| `src/TS3RendererProbe/` | script mod with the console commands that start recordings and golden scenes |
| `docs/` | how each part of the engine works, in Italian (`albero-pose.md`, `jazz.md`, `registratore.md`, ...) |
| `tests/` | unit tests, no game needed |

## Contributing

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). The rule that keeps the engine honest: every
change is checked against the game, to the bit, and says which game function it reproduces.

## License

MIT, see [LICENSE](LICENSE). MinHook (`third_party/minhook`) has its own BSD license. The Sims 3 and its data belong
to their rights holders; nothing of the game is included.

## Support

If this tool helps you, you can support the work on [Ko-fi](https://ko-fi.com/xsauroxplayer).
