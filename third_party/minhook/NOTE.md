# MinHook (vendored)

- Version: 1.3.3 (tag `v1.3.3`, 8 Jan 2017)
- Source: https://github.com/TsudaKageyu/minhook/archive/refs/tags/v1.3.3.zip (SHA-256 `7c20d5101b50fb83296f3a3ee3889b0fb52a969c445fe41bc6f810853cc271b7`)
- License: BSD 2-Clause (`LICENSE.txt`, includes the Hacker Disassembler Engine notice)
- Vendored on: 2026-10-01
- Files: `include/MinHook.h`, `src/*.c`, `src/*.h`, `src/hde/*`, `LICENSE.txt`, copied unmodified.
  `MinHook.h` carries no version string; the version is the tag of the archive (its `dll_resources/MinHook.rc` says `FILEVERSION 1,3,3,0`).
- Copied from `TheSims3Decomp/third_party/minhook` (commit fe366c81) on 2026-12-01.
- Used by `native/recorder` (x86 only: `hde32.c` is compiled, `hde64.c` is guarded by `_M_X64` and is not in the project).
