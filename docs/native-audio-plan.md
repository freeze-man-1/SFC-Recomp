# Native audio plan

Goal: game sound with no PS2 emulation. No IOP CPU, no ZENXFA.IRX/LIBSD.IRX, no SPU2 registers, no SIF RPC, and no
cdvdman. Done on 26 Nov 2026: the native path replaced the emulated one (IOP + SPU2 emulator), which is now removed.

## Where to cut

The game talks to sound only through the EE library ZenAudio. All of its entry points are already named in
`config/function_labels.csv` (0x1FC068–0x1FD418, plus the game-side wrappers InitAudio, PlaySoundEffect,
PlayBgm, StopBgm…). Below that line it is all PS2: ZenAudio packs batch commands, sends them by SIF RPC
(sid 0x00fc0001), ZenXFA runs on the IOP, and LIBSD drives the SPU2.

The native engine replaces **ZenAudio_* on the EE side**. Every caller above that line stays as it is, so nothing
else in the game changes.

| Layer before (emulated) | Native replacement |
|---|---|
| ZenAudio_* (EE, lifted C++) → RPC batches | `sfc::audio::Engine` with the same ZenAudio_* signatures and return values |
| ZENXFA.IRX stream/voice manager (IOP) | Engine voice and stream manager (C++) |
| LIBSD.IRX + SPU2 emulator (ADPCM, ADSR, mix) | Software mixer: PS-ADPCM decoder, ADSR, volume, pan, pitch |
| cdvdman + ZenXFA's own ISO9660 walk | Host file reads, from extracted files or a host-side ISO reader |
| SDL3 `streamPcm16` | Kept as it is: the engine pushes 48 kHz stereo frames into it |

## Steps

1. **Pin the contract.**
   - For each ZenAudio_* function, record its arguments, return values, handle and status semantics, and what it
     reads from or writes to EE memory.
   - Sources: the lifted code, plus `[IOP:rpc]` traces of the emulated path, taken as a golden log.
   - The XAU stream format and the sample bank format (0xa400 uploads of PS-ADPCM from EE memory) come from the
     ZenXFA decompile (`zenxfa_n.c`): FUN_ae64 open, FUN_a404 refill, FUN_e090 voice polling.
2. **Write the decoder and mixer as plain C++ with no PS2 types.**
   - PS-ADPCM decode, ADSR, sweep, pitch, mix.
   - The SPU2 emulator's verified code (`iop_spu2.cpp`) is the reference.
   - Unit-test the decoder against the emulator's output, sample for sample, on the same blocks.
3. **Engine.**
   - Sound effects: PlayMem/PlayIndexMem. BGM streams: PlayByName/XAU, including looping (SetInnerLp).
   - Also: master and per-sound volume, StopSound, GetSoundStatus, DoWork as a no-op tick or a status pump.
   - Runs on its own audio thread and feeds `streamPcm16`.
4. **Switch.**
   - `PS2X_AUDIO=native|emulated`, default emulated until parity. Bind the native ZenAudio_* through
     `overrides/` (an address table, like `kSifModuleHle`).
   - With `native`, ZenAudio_Create skips the IRX loads and RPC binds, so the IOP never starts its sound modules.
5. **Parity check.**
   - Record the WAV for the same scripted run (nav2: title → battle) on both paths.
   - Compare the timing of sound starts and stops, levels, and spectra with `wavstat.py`.
   - Listen to a sample of tracks.
6. **Removal (later, after parity, and on your OK).**
   - Delete the RPC trace hooks.
   - Delete the IOP sound path: ZENXFA/LIBSD loads, the libsd HLE, and `iop_spu2` if nothing else uses it.
   - Delete the "stale RAM" heap fill.
   - Movie audio is on the native mixer. The `ps2_stubs::sceSdRemote` stub in Audio.cpp is only used by
     `PS2X_AUDIO=emulated`.

## Status (26 Nov 2026): done

All six steps are done:
- **Contract:** `docs/native-audio-contract.md`.
- **Engine:** `overrides/sfc_audio.{h,cpp}`. Its tests, `tools/native/audio_test.cpp`, include a bit-exact decoder
  check.
- **Bindings:** `overrides/sfc_audio_bind.cpp`, always on. It covers the ZenAudio calls and the movie player's sound
  calls (`sendToIOP`, `sceSdRemote`, the PSS audio callback).
- **Parity** (measured before the removal): same scripted run, title → battle. Every 5-second window matched the
  emulated path within a few percent. The effects-only windows matched exactly (RMS 56/156, peaks 4610 vs 4613). Movie
  sound is bit-exact against the disc.
- **Removal:**
  - The game's boot loader still asks for LIBSD, SDRDRV and ZENXFA. `PS2Runtime::provideIopModuleNatively` answers
    those loads with ids from 0x100 up, without loading anything onto the IOP (log: `load-native`).
  - The SPU2 emulator (`iop_spu2`), its IOP scheduler tick and the `audioOutput` host hook are deleted. SPU DMA is back
    to its earlier completion (status bit and interrupt).
  - The 0xFF "stale RAM" fill of EE-side IOP heap blocks is deleted. The `PS2X_AUDIO` switch is gone.
  - The IOP diagnostics stay, renamed to `PS2X_IOP_TRACE` (file calls, faults, allocations).

Hardware detail found along the way: the driver's voices sit at half envelope (ADSR 0x000f: the first decay step
halves the level before the sustain check), so the engine applies ×0.5.

Kept, because they are correct IOP behaviour rather than sound workarounds: the first-fit IOP heap, sysclib
strtok/sprintf, sifcmd `sceSifGetOtherData`, the cdvdman ISO path (`PS2X_CD_IMAGE`, which the native engine also reads
from), the `sceSifFreeIopHeap`/`FreeSysMemory` bindings, and `MPEG.cpp` consuming whole packets.

## Defaults chosen (change any of them)

- Native code works at the ZenAudio API, not at libsd or SPU2 registers. That is the smallest surface with no PS2
  concepts left in it.
- Assets are read from the disc image at run time, not converted in advance. The engine gets a small host ISO9660
  reader, so extracted files work too.
- No reverb: the game disables effects on both SPU2 cores (proof in the contract).
