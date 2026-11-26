# Native audio plan

Goal: game sound with no PS2 emulation. No IOP CPU, no ZENXFA.IRX/LIBSD.IRX, no SPU2 registers, no SIF RPC, and no
cdvdman. The working emulated path (IOP + SPU2 emulator, 26 Nov 2026) stays in place, selectable at run time, until
the native path matches it. After that, its shims get removed.

## Where to cut

The game talks to sound only through the EE library ZenAudio. All of its entry points are already named in
`config/function_labels.csv` (0x1FC068–0x1FD418, plus the game-side wrappers InitAudio, PlaySoundEffect,
PlayBgm, StopBgm…). Below that line it is all PS2: ZenAudio packs batch commands, sends them by SIF RPC
(sid 0x00fc0001), ZenXFA runs on the IOP, and LIBSD drives the SPU2.

The native engine replaces **ZenAudio_* on the EE side**. Every caller above that line stays as it is, so nothing
else in the game changes.

| Layer today (emulated) | Native replacement |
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

## Status (26 Nov 2026)

Steps 1–5 are done:
- **Contract:** `docs/native-audio-contract.md`.
- **Engine:** `overrides/sfc_audio.{h,cpp}`. Its tests, `tools/native/audio_test.cpp`, include a bit-exact decoder
  check.
- **Bindings:** `overrides/sfc_audio_bind.cpp`, behind `PS2X_AUDIO=native`.
- **Parity:** same scripted run, title → battle. Every 5-second window matches the emulated path within a few
  percent. The effects-only windows match exactly (RMS 56/156, peaks 4610 vs 4613).

Hardware detail found along the way: the driver's voices sit at half envelope (ADSR 0x000f: the first decay step
halves the level before the sustain check), so the engine applies ×0.5.

Native audio is the default since 26 Nov 2026 (`PS2X_AUDIO=emulated` selects the IOP path). Movie audio is native
too: `sendToIOP` and `sceSdRemote` are bound, and the engine plays the PCM ring. Reverb: the game uses none (see the
contract), so there is nothing to add.

Not done: step 6 (removal).

## Compatibility shims to remove later

These exist only so the emulated path works. Each is marked in its source comment:
- `SIF.cpp`: the 0xFF fill of `sceSifAllocIopHeap` / `sceSifAllocSysMemory` blocks, needed for the ZenXFA FUN_8c18
  slot scan.
- `iop_memory.cpp`: the first-fit heap. Keep this one: it is correct behaviour, not a workaround.
- `overrides/slpm_65967_override.cpp`: the sceSifFreeIopHeap/FreeSysMemory bindings, which are still unverified
  (no frees seen yet).
- `ps2_iop_host.cpp`: `audioOutput` drops the emulated SPU2's output under `PS2X_AUDIO=native`. Without this, its
  silence was interleaved into the host stream.
- IOP sysclib strtok/sprintf, sifcmd GetOtherData, the cdvdman ISO path (`PS2X_CD_IMAGE`), and the
  `[IOP:*]`/`[SPU2:*]` traces.
- The SPU2 emulator: movie audio no longer needs it, so it goes with the rest of the emulated path.
- `MPEG.cpp` `sceMpegDemuxPssRing` consumes whole packets only. Keep this: it is libmpeg's behaviour, not a
  workaround.

## Defaults chosen (change any of them)

- Native code works at the ZenAudio API, not at libsd or SPU2 registers. That is the smallest surface with no PS2
  concepts left in it.
- Assets are read from the disc image at run time, not converted in advance. The engine gets a small host ISO9660
  reader, so extracted files work too.
- No reverb: the game disables effects on both SPU2 cores (proof in the contract).
