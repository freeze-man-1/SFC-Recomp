# Save states

The runtime can write the whole machine to a file and load it back later, so a battle can be retried from just
before it starts.

| Key | Does |
| --- | --- |
| F5 | Save to the current slot |
| F7 | Load the current slot |
| F6 / Shift+F6 | Next / previous slot (1-9) |

The window title shows the slot and the result ("Saved slot1.state (420 ms)", or why it could not). Slots are
`states/slot<N>.state` beside the disc folder (here: the repository root, which ignores `states/`). `PS2X_STATE_DIR`
puts them elsewhere.

## When it works

**Loading works anywhere** once the game has booted: during a movie, on the title screen, in a menu or mid-battle. A
load replaces every thread, so whatever the game was in the middle of is simply dropped, along with the host-side work
around it (a movie, pending transfers, a memory card command).

**Saving needs a quiet moment**: between two of the game's functions, with no interrupt handler or callback running.
Some moments cannot be written down, and then F5 waits up to five seconds and gives up with the reason:

- a movie is playing (the boot logos, the opening, story movies);
- the memory card is being read or written;
- a DMA transfer or a disc stream is in flight.

F5 then F7 in quick succession does both, in order. Load a state only into the same build of the game: a state from
another build is refused.

## What is in a state

EE RAM and scratchpad, the EE kernel (threads, semaphores, event flags, alarms, interrupt handlers, timers), the CPU,
VU0/VU1, DMA/VIF/GS registers, GS local memory and drawing state, IOP memory, the native sound engine's voices and the
native file server's open files. Things set up once at boot (loaded modules, RPC bindings) are not, which is why a
state needs a booted game.

States are compressed with zstd (about 10 MB instead of 47 MB), on every platform and in the web build: its source is built with the runtime (`PS2X_ENABLE_ZSTD=OFF` stores them raw). They are read and written in one unbuffered call each, because the web build pays for every buffered chunk: a raw 47 MB state took 15 s to load in Chrome, a compressed one read through `ifstream` 3 s, and one read at once 0.2 s (saving 0.3-0.4 s). They hold the game's RAM, so they
are copyrighted data like the disc: keep them out of the repository.

## For scripted tests

`PS2X_STATE_SAVE=<file>` saves at the first possible moment after `PS2X_STATE_SAVE_DELAY` seconds (default 0);
`PS2X_STATE_LOAD=<file>` loads likewise after `PS2X_STATE_LOAD_DELAY`. These wait as long as needed instead of giving
up. Code: `PS2Recomp/ps2xRuntime/src/lib/ps2_savestate.cpp`; the game's own sections are registered in
`overrides/sfc_audio_bind.cpp` and `overrides/sfc_fs_bind.cpp`.
