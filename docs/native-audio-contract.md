# Native audio contract (step 1 of native-audio-plan.md)

Everything here comes from the game ELF (Ghidra decompile of the functions named below), the ZenXFA.IRX
decompile, or the disc files themselves. Addresses are EE addresses in SLPM_659.67.

## Formats

### XAU (one sound or one music track)
| Offset | Content |
|---|---|
| 0x00 | `"XAU\0"`, u32 0x100 (version), u32 0x40 |
| 0x0c | `"PS2\0"` — ZenAudio_PlayMem only checks the bytes 'P','S','2' |
| 0x10, 0x14 | u32, read by PlayMem into its upload command (zero in every file seen) |
| 0x18 | u32 channel count (BGM 2, SFX 1) |
| 0x40 | standard `VAGp` header: big-endian data bytes **per channel** at 0x4c, big-endian sample rate at 0x50, name at 0x60 |
| 0x800 | PS-ADPCM data. Channels alternate in 0x8000-byte blocks (L, R, L, R…); the last block of each channel is short |

Check: 0x800 + channels × size equals the file size for all 21 BGM files and all 1049 effects.
Each channel ends with an ADPCM block carrying flag 1 (end), followed by a block carrying flag 7.
There are no loop-start flags: looping is the driver's choice (see `loop` below).

- BGM: `\RESOURCE\MEDIA\BGM\40xxx00.XAU`, 21 files, stereo 44100 Hz, 29–107 s.
- SFX: mono 22050 Hz, 1049 files, packed in `\JAPPACK\SFX\SFX.STR`.

### SFX.STR (pack)
- 0x18: u32 count (1049).
- 0x1c + 140·k: char path[132] (`\RESOURCE\MEDIA\SFX\ddddddd.XAU`), then u32 size and u32 index.
- Data starts at 0x23dc8; the files follow back to back in directory order.

The game reads the pack via RTFSSIOP into EE memory (LoadSoundEffectPack 0x119C40). PlaySoundEffect then passes
each XAU, exactly as stored, to ZenAudio_PlayMem.

## Volumes
- `ZenAudio_SetMasterVolume(v)` and `ZenAudio_SetSoundVolume(h, v)`: v is clamped to 0–1000, and the hardware value
  sent is `min(0x3fff, 2^(14·v/1000))`, i.e. 6 dB per 1000/14 units. The handle record keeps v at +0x68.
- FUN_001fd778 converts the game's linear 0–1000 into that scale: 0 → 0; ≥1000 → 1000; otherwise
  `(uint)(1000 + 200·ln(log2(1 + p/1000)) / 1.325)`.
- Callers: InitAudio sets the master volume; PlayBgm uses p = 350 (0x15e); PlaySoundEffect uses p = 400 normally and
  750 (0x2ee) on its flag path.
- Output gain = sound volume × master volume. On the SPU2 path, the 0x3fff master volume and voice volume 0x12a9 gave
  RMS ≈ 0.146 × the decoded level (measured: about 1,000 against about 9,500).

## Functions the game calls (all other ZenAudio_* functions are never called)
Handles are small ints indexing a 0x94-byte record table (gp−0x66e8 / DAT_003f4e08). Errors return 0x80004005.

| Function | Called by | Contract |
|---|---|---|
| ZenFS_Setup 0x1FED60 | InitAudio | "cdrom0:" file system setup. The native path makes this a no-op |
| ZenAudio_Create 0x1FC068 | InitAudio | Loads IRXs, binds RPC, sets the initialised flag (gp−0x66c0). Native: start the engine |
| ZenAudio_CreateHandle 0x1FC7E0 | InitAudio (×2) | (?, iopBuf (64-aligned), ?, spuBuf, size, ?, int *outHandle). At most 16 handles. Native: allocate a voice slot and ignore the buffers |
| ZenAudio_PlayByName 0x1FCA00 | PlayBgm | (h, path, loop): stream the XAU from disc. PlayBgm passes loop = 1 |
| ZenAudio_PlayMem 0x1FCCF8 | PlaySoundEffect | (h, xau*, loop): play from EE memory. Validates the header |
| ZenAudio_GetSoundStatus 0x1FD2F0 | game wrappers | (h, int *out): 0 stopped, 1 playing, 2 paused, otherwise the raw state |
| FUN_001fdde8 | PlaySoundEffect, after in-battle movies | (h, int *out) = record +0x64, set while the sound is paused. If it is set, the game calls ResumeSound. Around a special move's movie the game pauses the music (FUN_0011a258) and resumes it afterwards only when this reads 1 (FUN_0011a328), so the native engine must report its paused state |
| ZenAudio_SetMasterVolume 0x1FD660 | InitAudio | see Volumes |
| ZenAudio_SetSoundVolume 0x1FD840 | PlayBgm, PlaySoundEffect | see Volumes |
| ZenAudio_ResumeSound 0x1FDD68 | wrappers | batch 0x9c00 |
| ZenAudio_PauseSound 0x1FDE40 | wrappers | batch 0x9d00 path (log tag PauseSound) |
| ZenAudio_StopSound 0x1FDEC0 | StopBgm, wrappers, Shutdown | batch 0x9e00 |
| ZenAudio_DestroySound 0x1FDF48 | ShutdownAudio | frees the handle |
| ZenAudio_DoWork 0x1FC628 | many | Sends the queued batch (RPC 0x91F0) and pulls state back. Returns 0x80004005 while the previous batch is in flight, and callers spin until 0. Native: return 0 and refresh the status fields |

Batch commands seen (ZenXFA dispatcher module+0xdce4): 0x9400 marker, 0x9600 sound volume, 0x9b00 master volume,
0x9c00 resume, 0x9e00 stop, 0xa100 create handle, 0xa200 open by name, 0xa400 upload from EE, 0x91e0 play
(arg 2 = loop: ZenXFA FUN_b628 stores it at stream +0x6c, and FUN_a404 keeps refilling past the end block while it
is set).

## Native engine responsibilities
1. Decode PS-ADPCM (filters {0,60,115,98,122}/{0,0,−52,−55,−60}; shift > 12 → 9).
2. Resample 22050/44100 → 48000; apply volume; loop the whole file when `loop` is set, otherwise stop at the end
   flag.
3. Keep, per handle: state (stopped/playing/paused), volume, pause flag.
   `GetSoundStatus` must report "playing" from the moment of Play: the game polls it to find free effect slots.
4. Read BGM files from the disc image (host ISO9660 reader, or extracted files), and SFX from the EE pointer.

## Still to confirm during implementation
- The meaning of CreateHandle arguments 1, 3 and 6. The native engine can ignore them unless the game reads them back.
- Whether BGM loops seamlessly in the emulated path (leave the title screen for more than 76 s) — this is the
  reference for parity.

## Movie sound (PSS)
Movies are MPEG-2 program streams. Audio is in private stream 1 (0xbd), substream 0xff, behind an "SShd" header: type 1
(16-bit little-endian PCM), 48000 Hz, 2 channels, interleave 0x200. The player is Sony's ezmpeg/playpss sample code
(names in `config/function_labels.csv`, 0x2EA560–0x2EEFF0). Its audio decoder (struct at 0x45aaf0) writes 0x400-byte
chunks (256 left samples, then 256 right) into a 0x6000-byte ring it allocates in IOP memory.

| Call | Contract |
|---|---|
| sendToIOP 0x2EE0A8 | (iopAddr, eeAddr, size) → size. Copies into the ring, or into its 0x800-byte zero block |
| sceSdRemote 0x2E1BB8 | (1, command, arg0, arg1, t0, t1, t2). The commands are 0x8000 init, 0x8010 SetParam(param, value), 0x80E0 BlockTrans(channel, mode, addr, size, start), 0x8100 BlockTransStatus, 0x80D0 VoiceTrans and 0x80F0 VoiceTransStatus |
| BlockTrans mode | Low 2 bits: 0 write, 2 stop (returns the current address), 3 write from `start`. 0x10 means loop. audioDecResume uses 0x13 |
| BlockTransStatus | (bank << 24) \| current address. iopGetArea treats everything up to position − 0x400 as free |
| SetParam | param = (register << 8) \| 0x80 \| core. 0x09/0x0a: core master volume L/R, which the player sets to gp−0x5b00 on both cores. 0x0f/0x10: block input volume L/R; 0 on pause, 0x7fff on resume |

| moviePssAudioCallback 0x2EEC80 | (mpeg, cbData, readBuf). Copies payload + 4 (after the private-stream header) into the audio decoder at 0x45aaf0. The decoder collects the 0x28-byte SShd/SSbd header into +0x04 (state +0x00 goes 0 → 1, header count at +0x2c), then fills a PCM ring: data +0x30, write offset +0x34, bytes held +0x38, size +0x3c, total +0x40. **When the ring is full, it drops the whole packet** and relies on libmpeg to offer the packet again |

Status positions: the hardware reports the transfer address, one 0x400 chunk ahead of the chunk being heard. The
player treats everything up to address − 0x400 as free. Reporting the heard chunk instead makes "just started" look
like an empty ring, and the player overwrites audio that has not played yet.

Dropped packets: the runtime's libmpeg stand-in (`MPEG.cpp`) queues stream callbacks to run later and ignores their
return value. Every packet the decoder rejected was therefore lost. Packets carry an odd number of PCM bytes, so each
loss shifted all later audio by one byte, which played as static. The native callback keeps what does not fit and
delivers it first next time, both on the next packet and after each `sendToIOP`. `sceMpegDemuxPssRing` now also
consumes whole packets only, as libmpeg does.

Verified on the intro (IFLOGO, XPEC): the native output matches the PCM decoded straight from the disc at gain
1.0000. 2743 of 2803 chunks with sound are bit-exact. Most of the rest are in the last 0.4 s of IFLOGO, where the
ring repeats until the player stops it, as on hardware. The title-song movie (`MOVIE\0\2200000.PSS`, 90.3 s) is
bit-exact in 16828 chunks, with no gaps, at a fixed offset. The only differences are in the last 0.11 s, where the
title screen takes over. This holds both on an idle machine and with four busy CPU processes running. For this the
movie gain must be exactly unity: input 0x7fff with master 0x3fff gives 0x8000.

Starvation: when the game falls behind and the ring has no fresh data, the engine waits silently and holds its
position instead of replaying the previous 128 ms. Looping stale data is what sounded like crackling when the CPU was
contended, for example by two game instances or a build.

Tool: `PS2X_AUDIO_WAV=out.wav` dumps the native mixer output.

The native path (`sfc_audio_bind.cpp`) keeps the copies in a host buffer indexed by the same addresses. The engine
plays the ring at 48 kHz (`Engine::pcmRing*`), and the status reports the engine's read position. Without a native
path the old runtime stub only advanced a fake position, so movies were silent on the emulated path too.

## Reverb: none
The game never enables effects. ZenXFA does not import sceSdSetEffectAttr or sceSdClearEffectWorkArea. Its only
sceSdSetCoreAttr calls are (2, 0) and (3, 0), which switch effects off on cores 0 and 1. The SPU2 trace shows the
same: the ATTR effect bit stays clear (0xc000/0xc001), EVOL and VMIXEL/VMIXER are 0, and no effect register is ever
written. The movie player sets only master and input volumes. Matching the hardware therefore means no reverb.
