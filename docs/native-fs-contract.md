# Native disc file system: contract

The game reads its disc files through RenderWare's file system. The EE side is a client library (0x213fa0–0x215270,
lifted as it is). The IOP side was `RTFSSIOP.IRX` ("rtfsiop", RtSkyIOPFSystem), a SIF RPC server with SID
`0x00525446`. The native version (`overrides/sfc_fs.{h,cpp}`, bound in `overrides/sfc_fs_bind.cpp`) replaces only
the server. The runtime answers the module load (`provideIopModuleNatively`) and routes the SID to the host
(`PS2Runtime::provideRpcServerNatively`). The EE client stays as it is.

Sources: the RTFSSIOP disassembly (dispatch at 0x6b8, jump table at 0x3f20), the lifted EE client, and an
`PS2X_IOP_TRACE` run from the title screen to a battle. In that run the game used RPCs 1, 3, 4, 5, 6 and 7 only.

## RPCs

All calls are synchronous (mode 0). The send buffer is at EE 0x443ac0. Sizes and positions are in 2048-byte
sectors.

| # | Meaning | Send | Reply |
|---|---|---|---|
| 1 | Init | `{max files 4, extra 0, ring sectors 0x30, 0x10, cmd-handler flag 1, device 2}` | 0x20 bytes at 0x443b00; word 0 must be nonzero |
| 3 | Open | path, 0x40 bytes, e.g. `\DAT\HIRO.ICO` | 0x10 bytes at 0x443b80: `{handle (from 1) or -1, size in bytes, size in sectors}` |
| 4 | Close | `{handle}` | none |
| 5 | Read | `{handle, sectors, EE address}` | none; completion by command 4 |
| 6 | Seek | `{handle, sector, whence}`; the EE always sends whence 0 | none; completion by command 4 |
| 7 | Device type | `{2}` (1 host, 2 cdrom, 3 hdd); sent before every open | none |
| 8 | Async mode | `{handle, async, flags}`; only for files opened with flag 0x10, which this game never uses | buffer left as it is |
| 9–12 | HDD name, id, password, setup | unused | buffer left as it is |
| 13 | Shut down: close all | | none |

Open on the cdrom device adds a leading `\` and a trailing `;1` if they are missing, upper-cases the path, and looks
the file up on the disc. A path of 0x200 bytes or more fails.

## Completion: SIF command 4 (IOP → EE)

Read and seek only queue work on the IOP. When the work is done, RTFSSIOP sends `sceSifSendCmd(4, packet, 0x10)`. The
packet's opt word (+0xC) holds `slot | value << 8`, where slot = handle − 1. Value is the number of sectors left
unread, or the new position after a seek.

The EE handler 0x215140 (registered by init at 0x214d08) reads only the slot byte. It is interrupt-style code
(iReferSemaStatus / iPollSema / iSignalSema): it marks the file done (+0x38 = 2) and wakes the file's semaphore
(+0x60).

Before the RPC, the client drains that semaphore. After the RPC, it waits on it (vtable +0x14). The wakeup is
therefore correct whether it comes before or after the client starts waiting. The native server copies the data into
EE RAM and queues command 4 during the RPC call (`PS2Runtime::sendSifCommandToEe`).

Command 5 (IOP → EE, handler 0x215218) reports HDD states and is never sent for the cdrom device. Command 4
(EE → IOP) cancels an async read (0x214f70), which this game also never sends.

## Data

A read writes `sectors × 2048` bytes at the EE address, straight from the file's sectors on the disc. The EE rounds
the last read of a file up to a whole sector, so bytes past the end of the file come from the padding of its last
sector (zero). The native server reads the same sectors from the image, or from the extracted file, with zero
padding.

`tools/native/fs_test.cpp` reads every disc file through both sources and compares it with the extracted copy. It
also checks seek, reads past the end, the slot limit and bad handles.
