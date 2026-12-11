# Contributing

Thanks for helping. This project reproduces what The Sims 3 (TS3W.exe 1.67) computes, so a change is only right
when it matches the game.

## The rules

1. **Checked against the game, to the bit.** A new or changed rule comes with a recording where
   `python tools/compare.py <rec>` (or the tool of that part) shows 0 difference, and says how many cases it covers.
   "Close enough" is a finding to write down, not a result.
2. **Say where it comes from.** Name the game function (`FUN_00xxxxxx` of TS3W.exe 1.67) or the resource format it
   reproduces, in the docstring, and the float32 order of operations when it matters.
3. **No game data in the repo.** No packages, clips, rigs, decompiled game code or recordings. Read resources from
   the user's installation (`engine/pkg.py`).
4. **A unit test for each rule** in `tests/`, with synthetic data: the tests must pass without the game
   (`python -m pytest -q tests`).
5. Code, comments and commit messages in English. The docs in `docs/` are in Italian; English notes are welcome.

## Setting up

- Python 3.12+ and `pip install -r requirements.txt`.
- The game: found from the registry, or `TS3_ROOT` (the folder holding `The Sims 3` and its packs).
- Recorder (`native/recorder`, optional): Visual Studio 2022 with the C++ x86 tools, then `tools\build-recorder.ps1`
  (builds `TS3Rec.asi` and runs its self-test). It hooks TS3W.exe 1.67 at fixed addresses and refuses any other
  build. It needs an ASI loader in `Game\Bin`.
- Script probe (`src/TS3RendererProbe`, optional): the .NET SDK, the game's script DLLs with their members made
  public (folder in `TS3_SCRIPT_LIBS`), and s3pe (folder in `S3PE_DIR`). Then `tools\build-probe.ps1`.
- `tools\install-recorder.ps1` copies both into the game (`-Remove` takes them away); `docs/registratore.md` tells
  how to record.

## Where to start

- `docs/albero-pose.md`: every pose node, what it does and how it was verified.
- The open items in `README.md`: the scene runner and viewer; heading modes and pose nodes no recording has met yet.
- `tools/compare.py` prints, per node type, what it computed and what it still took from the recording: anything
  "from the recording" is a place to work.

## Pull requests

Small and focused. Describe what game behaviour the change reproduces, the recordings it was checked on and the
result (`worst 0.00e+00`), and run the unit tests.
