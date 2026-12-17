// Game-specific runtime overrides for Spectral Force Chronicle (SLPM-65967, NTSC-J v1.02).
// Symlinked into PS2Recomp/ps2xRuntime/src/runner/ so it links directly into ps2EntryRunner.
#include "game_overrides.h"
#include "ps2_runtime.h"
#include "ps2_sif_module_hle.h"
#include "ps2_stubs.h"
#include "ps2_host_backend.h"
#include "runtime/ps2_movie.h"
#include "runtime/ee_scheduler.h"
#include "runtime/gs/gs_gpu_backend.h"
#include "sfc_shader_seed.h"

#include <bit>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <unordered_map>
#include "ps2_runtime_macros.h"

namespace ps2x::widescreen
{
    float widen(); // runtime gs_widescreen.h: 4/3 for 16:9, more for "fit" on a longer screen
}

void registerSfcNative(PS2Runtime &runtime); // sfc_native.cpp
void registerSfcAudio(PS2Runtime &runtime);  // sfc_audio_bind.cpp
void registerSfcFs(PS2Runtime &runtime);     // sfc_fs_bind.cpp
void registerSfcIop(PS2Runtime &runtime);    // sfc_iop_bind.cpp

namespace
{
    // The game's own newlib malloc grows via sbrk from the end of .bss (0x45afa0) up to
    // EndOfHeap(). Runtime HLE helpers (sceGsResetGraph packets, SIF packets, thread
    // stacks, IOP host buffers) allocate through guestMalloc from the same SetupHeap base,
    // so the first sceGsResetGraph packet landed on 0x45afa0 and overwrote a game-allocated
    // handler record at 0x45afe0 -> JALR to null at 0x2a74a0 (FUN_002a7470).
    // Confine runtime allocations to the top of the heap instead. Keep it small: the game heap runs from
    // 0x45afa0 to the main stack, as on the console, and needs that room. With a 4 MB reserve the game heap
    // ended at 0x1b00000; on tower floor 9 a 512 KB texture dictionary (0601110.bmp) then failed to load,
    // RwTexDictionaryStreamRead returned NULL and LoadTexDictFromMemory (0x10a028) walked a NULL dictionary,
    // linking junk from RAM address 8 into the current one and hanging the battle. The runtime itself uses
    // about 2 KB per open movie plus short-lived SIF/GS packets.
    constexpr uint32_t kRuntimeHeapReserve = 128u * 1024u;

    // Contract for anything placed in the guest function table: set ctx->pc = $ra, exactly
    // like the recompiler's generated stub wrappers. dispatchGuestBranch() can take an EE
    // checkpoint *before* the call with ctx->pc already at the callee; the scheduler later
    // resumes the thread by calling whatever sits at ctx->pc and keeps doing so until pc
    // moves. A handler that leaves pc alone is re-entered forever: sceGifPkAddGsAD below
    // then streamed TRXDIR A+D qwords through all of RAM (0x2113xxxx .. 0xC0000000),
    // clobbering the decode thread's stack and libkernel's alarm state (crash in
    // cbTimerHandler at 0x30adbc after the logo movies).
    inline void returnToCaller(R5900Context *ctx)
    {
        ctx->pc = GPR_U32(ctx, 31);
    }
    template <PS2Runtime::RecompiledFunction Handler>
    void returnToCallerThen(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        Handler(rdram, ctx, runtime);
    }

    // SDK loadfile / sysmem helpers that the recompiled code would otherwise run as-is:
    // they spin in _lf_bind (0x308DA8) on sceSifBindRpc(LOADFILE 0x80000006), which the
    // IOP emulation never registers. Callers: mcdrv.c (FUN_00209cb4: search/stop/unload
    // "mcman"/"mcserv" before loading the disc's MCMAN.IRX), ZenXFA zenCheckHDDModule
    // ("atad"/"dev9"/"pfs"), and IOP free-memory checks around FUN_00115cd0.
    struct HleBinding
    {
        uint32_t address;
        PS2Runtime::RecompiledFunction fn;
        const char *name;
    };
    constexpr HleBinding kSifModuleHle[] = {
        {0x00308B58u, &returnToCallerThen<&ps2_sif_module_hle::sceSifQueryMemSize>, "sceSifQueryMemSize"},
        {0x00308BC8u, &returnToCallerThen<&ps2_sif_module_hle::sceSifQueryMaxFreeMemSize>, "sceSifQueryMaxFreeMemSize"},
        {0x00308C38u, &returnToCallerThen<&ps2_sif_module_hle::sceSifQueryTotalFreeMemSize>, "sceSifQueryTotalFreeMemSize"},
        {0x00309380u, &returnToCallerThen<&ps2_sif_module_hle::sceSifUnloadModule>, "sceSifUnloadModule"},
        {0x00309410u, &returnToCallerThen<&ps2_sif_module_hle::sceSifSearchModuleByName>, "sceSifSearchModuleByName"},
        {0x003094B0u, &returnToCallerThen<&ps2_sif_module_hle::sceSifSearchModuleByAddress>, "sceSifSearchModuleByAddress"},
        // sceSifFreeIopHeap / sceSifFreeSysMemory: the game's copies send IOP-heap RPC fn 2 through a client the runtime's
        // sceSifInitIopHeap never binds, so nothing was freed. Every scene leaked its 0x6000 + 0x800 + 0x28010 IOP
        // buffers until sceSifAllocIopHeap failed on the third load.
        {0x003089D0u, &returnToCallerThen<&ps2_stubs::sceSifFreeIopHeap>, "sceSifFreeIopHeap"},
        {0x00308A48u, &returnToCallerThen<&ps2_stubs::sceSifFreeSysMemory>, "sceSifFreeSysMemory"},
    };

    // libgifpk (sceGifPacket = {u_int *pCurrent, *pBase, *pDmaTag, *pGifTag}):
    // the analyzer bound sceGifPkAddGsAD / sceGifPkCloseGifTag to runtime HLE, whose shared
    // packet-builder helpers eagerly rewrite the open DMA tag's QWC on every write. In this
    // game sceGifPkCnt / _sceGifPkTerminate (0x300130 / 0x3000D8) run as recompiled SDK code,
    // which *adds* (pCurrent - pDmaTag)/16 - 1 to the tag when it closes it, so the QWC was
    // doubled (CNT 6 instead of 3). The GIF DMA then swallowed the following CNT tag as
    // payload and the movie's per-macroblock TRXPOS/TRXDIR/IMAGE uploads (FUN_002ee458)
    // never reached the GS -> black logo movie. These follow the SDK contract instead:
    // touch only pCurrent and the open GIF tag, never the DMA tag.
    void gifPkAddGsAD(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        const uint32_t pk = GPR_U32(ctx, 4);
        const uint32_t cur = READ32(pk);
        WRITE64(cur, GPR_U64(ctx, 6));
        WRITE64(cur + 8u, static_cast<uint64_t>(GPR_U32(ctx, 5)));
        WRITE32(pk, cur + 16u);
    }

    void gifPkCloseGifTag(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        const uint32_t pk = GPR_U32(ctx, 4);
        const uint32_t tag = READ32(pk + 12u);
        uint32_t cur = READ32(pk);
        if (tag == 0u)
        {
            return;
        }
        uint64_t tagValue = READ64(tag);
        const uint32_t flg = static_cast<uint32_t>((tagValue >> 58) & 0x3u);
        uint32_t nreg = static_cast<uint32_t>((tagValue >> 60) & 0xFu);
        if (nreg == 0u)
        {
            nreg = 16u;
        }
        const uint32_t dataBytes = cur - (tag + 16u);
        uint32_t nloop;
        if (flg == 0u) // PACKED: one qword per register
            nloop = (dataBytes / 16u + nreg - 1u) / nreg;
        else if (flg == 1u) // REGLIST: one dword per register
            nloop = (dataBytes / 8u + nreg - 1u) / nreg;
        else // IMAGE: NLOOP counts qwords
            nloop = (dataBytes + 15u) / 16u;
        tagValue = (tagValue & ~0x7FFFull) | (nloop & 0x7FFFu);
        WRITE64(tag, tagValue);
        while ((cur & 0xCu) != 0u)
        {
            WRITE32(cur, 0u);
            cur += 4u;
        }
        WRITE32(pk, cur);
        WRITE32(pk + 12u, 0u);
    }

    // playpss ViBuf (video ES input ring, vdec+0x48): {data, tag, n, dmaStart@0xC, dmaN@0x10,
    // readBytes@0x14, buffSize@0x18, ..., sema@0x40, total@0x48 (u64)}. On hardware libmpeg's
    // NODATA callback DMAs filled 2 KB blocks to the IPU and releases them; the HLE decoder
    // reads the PSS stream directly and never does, so the ring filled up and the player hung
    // after the logo movie waiting for room for the 4-byte sequence-end code (FUN_002ece50)
    // and for the ring to drain (FUN_002ecf20). viBufEndPut(vb, size) is
    //   WaitSema(vb->sema); vb->readBytes += size; vb->total += size; SignalSema(vb->sema);
    // Reimplemented whole (a host function cannot be preempted, so the semaphore is moot) and
    // everything put is released at once, as if the IPU had consumed it immediately.
    void viBufEndPut(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        const uint32_t vb = GPR_U32(ctx, 4);
        const uint32_t size = GPR_U32(ctx, 5);
        WRITE64(vb + 0x48u, READ64(vb + 0x48u) + size);
        const uint32_t n = READ32(vb + 0x08u);
        const uint32_t readBytes = READ32(vb + 0x14u) + size;
        if (n != 0u)
        {
            const uint32_t dmaStart = READ32(vb + 0x0Cu);
            const uint32_t dmaN = READ32(vb + 0x10u);
            WRITE32(vb + 0x0Cu, (dmaStart + dmaN + (readBytes + 2047u) / 2048u) % n);
        }
        WRITE32(vb + 0x10u, 0u);
        WRITE32(vb + 0x14u, 0u);
    }

    // ---- libpad2 / libdbc (DualShock 2 input) ------------------------------------------
    // The game reads the pad only through libpad2 (scePad2*, linked as recompiled EE code),
    // which talks to DBCMAN/DS2U on the IOP over SIF RPC plus a DMA'd button buffer. None of
    // that IOP side is emulated, so no input ever reached the game (scePadRead is never
    // called). The EE-side API is replaced instead, as a consistent pair:
    //   scePad2Read(socket, data)            -> DS2 report: data[0..1] digital buttons,
    //                                          active low; data[2..5] RX RY LX LY;
    //                                          data[6..17] pressures (0 / 255)
    //   scePad2GetButtonInfo(socket, data, i) -> decodes it with libpad2's button numbering:
    //     0 SELECT 1 L3 2 R3 3 START 4 UP 5 RIGHT 6 DOWN 7 LEFT 8 L2 9 R2 10 L1 11 R1
    //     12 TRIANGLE 13 CIRCLE 14 CROSS 15 SQUARE, 16 RX 17 RY 18 LX 19 LY,
    //     20.. pressure RIGHT LEFT UP DOWN TRIANGLE CIRCLE CROSS SQUARE L1 R1 L2 R2.
    // Evidence for the numbering: the game's state poll (FUN_001178b8) treats profile[0] ==
    // 0xF9 (all digital bits but L3/R3) as a 14-button digital pad, else 20 buttons; its
    // reader (FUN_00117c90) asks GetButtonInfo for indices 0..3 first. The PS2 digital report
    // uses the same bit order (ps2_pad.cpp PAD_* masks), so the host pad backend's bytes map
    // straight through. Socket i is port i; only port 0 has a controller.
    constexpr int kPad2Port0Socket = 0;
    int g_pad2NextSocket = 0;

    void logPad2Once(const char *what)
    {
        static std::atomic<uint32_t> s_logged{0};
        const uint32_t n = s_logged.fetch_add(1u);
        if (n < 16u)
            std::cerr << "[sfc-pad2] " << what << std::endl;
    }

    void pad2Init(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        g_pad2NextSocket = 0;
        logPad2Once("scePad2Init");
        SET_GPR_S32(ctx, 2, 1);
    }

    void pad2ReturnOne(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        SET_GPR_S32(ctx, 2, 1);
    }

    // scePad2CreateSocket(scePad2SocketParam *param, void *dmaBuf): NULL param = next port.
    void pad2CreateSocket(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        const uint32_t param = GPR_U32(ctx, 4);
        const int socket = param != 0u ? static_cast<int>(READ32(param + 4u)) : g_pad2NextSocket++;
        logPad2Once(socket == kPad2Port0Socket ? "scePad2CreateSocket port 0" : "scePad2CreateSocket other port");
        SET_GPR_S32(ctx, 2, socket);
    }

    // 1 = stable (FUN_001178b8 only proceeds on 1); other ports report no stable device.
    void pad2GetState(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        SET_GPR_S32(ctx, 2, static_cast<int>(GPR_U32(ctx, 4)) == kPad2Port0Socket ? 1 : 0);
    }

    // Profile: bitmask of the buttons above; a DualShock 2 has all 32. Returns its length.
    void pad2GetButtonProfile(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        const uint32_t out = GPR_U32(ctx, 5);
        if (static_cast<int>(GPR_U32(ctx, 4)) != kPad2Port0Socket)
        {
            SET_GPR_S32(ctx, 2, -1);
            return;
        }
        for (uint32_t i = 0; i < 4u; ++i)
            WRITE8(out + i, 0xFFu);
        SET_GPR_S32(ctx, 2, 4);
    }

    constexpr uint32_t kPad2ReportBytes = 18u;

    void pad2Read(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        const uint32_t out = GPR_U32(ctx, 5);
        uint8_t report[kPad2ReportBytes];
        std::memset(report, 0, sizeof(report));
        report[0] = report[1] = 0xFFu;
        report[2] = report[3] = report[4] = report[5] = 0x80u;
        const bool connected = static_cast<int>(GPR_U32(ctx, 4)) == kPad2Port0Socket;
        uint8_t raw[32];
        if (connected && runtime->padBackend().readState(0, 0, raw, sizeof(raw)))
        {
            report[0] = raw[2];
            report[1] = raw[3];
            std::memcpy(report + 2, raw + 4, 4u); // RX RY LX LY
            static constexpr uint8_t kPressureBit[12] = {5, 7, 4, 6, 12, 13, 14, 15, 10, 11, 8, 9};
            const uint16_t buttons = static_cast<uint16_t>(raw[2] | (raw[3] << 8));
            for (int i = 0; i < 12; ++i)
                report[6 + i] = (buttons & (1u << kPressureBit[i])) == 0u ? 0xFFu : 0u;
            if ((buttons & 0x0008u) == 0u)
                logPad2Once("START pressed (scePad2Read)");
        }
        for (uint32_t i = 0; i < kPad2ReportBytes; ++i)
            WRITE8(out + i, report[i]);
        SET_GPR_S32(ctx, 2, connected ? static_cast<int>(kPad2ReportBytes) : 0);
    }

    // Digital buttons: 1 pressed / 0 released; analog and pressure: the byte; else -1.
    void pad2GetButtonInfo(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        const uint32_t data = GPR_U32(ctx, 5);
        const uint32_t index = GPR_U32(ctx, 6);
        int32_t value = -1;
        if (index < 16u)
            value = ((READ8(data + index / 8u) >> (index % 8u)) & 1u) != 0u ? 0 : 1;
        else if (index < 32u)
            value = READ8(data + 2u + (index - 16u));
        SET_GPR_S32(ctx, 2, value);
    }

    // sceVibGetProfile(socket, profile): no actuators.
    void vibGetProfile(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        returnToCaller(ctx);
        WRITE8(GPR_U32(ctx, 5), 0u);
        SET_GPR_S32(ctx, 2, 0);
    }

    // Debug: PS2X_SKIP_MOVIES=N skips the first N movies through the game's own abort path.
    // FUN_00119290 is the callback playpss polls during playback (returns 1 = abort, which
    // calls videoDecAbort; 0x7FFFFFFF = continue); 0x3F5B50 holds the movie's start time.
    constexpr uint32_t kMovieSkipCallback = 0x00119290u;
    constexpr uint32_t kMovieStartTime = 0x003F5B50u;
    constexpr uint64_t kSkipAfterTicks = 30u; // the game itself ignores input for 500 ms
    PS2Runtime::RecompiledFunction g_movieSkipOriginal = nullptr;
    long g_moviesToSkip = 0;

    void movieSkipCallback(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        static uint32_t s_movie = 0xFFFFFFFFu;
        static uint64_t s_firstTick = 0u;
        static long s_index = 0;
        static bool s_logged = false;
        uint32_t start;
        std::memcpy(&start, rdram + kMovieStartTime, sizeof(start));
        const uint64_t now = runtime->eeScheduler().currentVSyncTick();
        if (start != s_movie)
        {
            s_movie = start;
            s_firstTick = now;
            s_logged = false;
            ++s_index;
        }
        if (s_index <= g_moviesToSkip && now - s_firstTick >= kSkipAfterTicks)
        {
            if (!s_logged)
                std::cerr << "[sfc-debug] skipping movie " << s_index << " at tick " << now << std::endl;
            s_logged = true;
            returnToCaller(ctx);
            SET_GPR_S32(ctx, 2, 1);
            return;
        }
        g_movieSkipOriginal(rdram, ctx, runtime);
    }

    // Story scenes, for the touch controls (ps2x::host::setStoryScene hides them until the screen is touched).
    // RunFrame 0x103718 gets the framework (0x87c5c0, docs/battle-formulas.md); framework+56 is the game object
    // (0xbb5600 from the title on). Its +0xB0 is the mode: 1 while a story scene plays (the field engine's talk
    // after a battle), 2 in battle, 0 on the base menus; checked against ~70 save states on 2026-12-11. Read once per
    // vertical blank. PS2X_SCENE_LOG=1 logs each mode change.
    constexpr uint32_t kFramework = 0x0087C5C0u;
    constexpr uint32_t kModeStory = 1u;

    void watchStoryScene(PS2Runtime &runtime)
    {
        static const bool s_log = std::getenv("PS2X_SCENE_LOG") != nullptr;
        static uint32_t s_mode = ~0u;
        const uint8_t *ram = runtime.memory().getRDRAM();
        const auto read = [&](uint32_t a) {
            uint32_t v;
            std::memcpy(&v, ram + (a & 0x01FFFFFCu), sizeof(v));
            return v;
        };
        uint32_t scene = read(kFramework + 56u) & 0x1FFFFFFFu;
        const uint32_t mode = (scene >= 0x00100000u && scene + 0x100u <= 0x02000000u) ? read(scene + 0xB0u) : ~0u;
        if (mode == s_mode)
            return;
        const bool was = s_mode == kModeStory;
        s_mode = mode;
        if (s_log)
            std::fprintf(stderr, "[sfc-scene] mode %d (game object 0x%x)\n", static_cast<int>(mode), scene);
        if (was != (mode == kModeStory))
            ps2x::host::setStoryScene(mode == kModeStory);
    }

    // Cutscene text that keeps up with its voice. EventDialogue_Update (0x165D58) types a line at a fixed 14 letters a
    // second from the line's own clock and takes the line away when its time (the voice's length) is over. Japanese
    // fits; a translation has two to three times the letters, and short lines were cut off half typed. In a
    // translation, a line that would not be complete by kTextShare of its time gets its clock run faster, just
    // enough to be. Every other line keeps the game's pace. The clock drives nothing but the number of letters shown.
    //   scene +0x20 -> in-game event, +0x04 -> dialogue manager, +0x20 -> current line (0 between lines), +0x00 -> cue:
    //   +0x00 page (+0x00 text, +0x08 letters), +0x04 start s, +0x08 duration s, +0x10 started, +0x18 clock s
    constexpr float kLettersPerSecond = 14.0f;
    constexpr float kTextShare = 0.6f;

    void paceSceneText(PS2Runtime &runtime)
    {
        static uint32_t s_cue = 0u;
        static float s_clock = 0.0f;
        uint8_t *ram = runtime.memory().getRDRAM();
        const auto read = [&](uint32_t a) {
            uint32_t v;
            std::memcpy(&v, ram + (a & 0x01FFFFFCu), sizeof(v));
            return v;
        };
        const auto readFloat = [&](uint32_t a) { return std::bit_cast<float>(read(a)); };
        const auto follow = [&](uint32_t a) { // the object a word points to, or 0 when it cannot be one
            const uint32_t p = read(a) & 0x1FFFFFFFu;
            return p >= 0x00100000u && p < 0x01FFFF00u && (p & 3u) == 0u ? p : 0u;
        };
        uint32_t at = follow(kFramework + 56u);
        uint32_t cue = 0u, page = 0u;
        if (at && read(at + 0xB0u) == kModeStory && (at = follow(at + 0x20u)) && (at = follow(at + 0x04u)) &&
            (at = follow(at + 0x20u)) && (cue = follow(at)) && read(cue + 0x10u) == 1u)
            page = follow(cue);
        if (!page)
        {
            s_cue = 0u;
            return;
        }
        const float clock = readFloat(cue + 0x18u), duration = readFloat(cue + 0x08u);
        const uint32_t letters = read(page + 0x08u);
        const float step = clock - s_clock; // what the game added since the last look
        const bool same = s_cue == cue;
        s_cue = cue;
        s_clock = clock;
        if (!same || !(step > 0.0f && step < 0.5f) || letters == 0u || letters > 255u || !(duration > 0.0f && duration < 600.0f))
            return;
        const float needed = static_cast<float>(letters) / (duration * kTextShare); // letters a second
        if (needed <= kLettersPerSecond)
            return;
        // Only text in an alphabet: Japanese keeps the original pace (letters are UTF-16, kana and kanji from U+3000).
        const uint32_t text = follow(page);
        uint32_t wide = 0u;
        for (uint32_t i = 0u; text && i < letters; ++i)
            wide += ram[text + i * 2u + 1u] >= 0x30u ? 1u : 0u;
        if (!text || wide * 2u > letters)
            return;
        s_clock = clock + step * (needed / kLettersPerSecond - 1.0f);
        std::memcpy(ram + cue + 0x18u, &s_clock, sizeof(s_clock));
    }

    // Widescreen (PS2X_WIDESCREEN=1, runtime gs_widescreen.h): Hor+ 3D. RenderWare's camera sync callback
    // (0x2ABB88, installed at camera +0x10 by RwCameraCreate 0x2AB278 and called through that pointer whenever the
    // camera's frame is dirty, which RwCameraSetViewWindow 0x2AB688 makes it) builds the view matrix and frustum from
    // the view window (+0x68 x, +0x6C y; +0x70/+0x74 their reciprocals). Before it runs, the horizontal view window of
    // a perspective camera (+0x14 == 1) that renders to a display-sized raster (+0x60, width +0x0C) is made wider
    // (by widescreen::widen(): 4/3 for 16:9, more for "fit" on a longer screen):
    // the frustum, culling and the VU1 projection then cover a 16:9 view, squeezed into the 640-pixel frame, and the
    // window shows that frame at 16:9. RwCameraSetViewWindow itself cannot be wrapped: lifted callers call it directly.
    // A camera is widened again only when its x no longer holds the value written here (the game set a new window).
    constexpr uint32_t kCameraSync = 0x002ABB88u;
    PS2Runtime::RecompiledFunction g_cameraSyncOriginal = nullptr;
    std::unordered_map<uint32_t, uint32_t> g_widenedCameras; // camera -> view window x bits written here
    void cameraSyncWide(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t camera = GPR_U32(ctx, 4);
        const uint32_t raster = camera ? READ32(camera + 0x60u) : 0u;
        if (camera && raster && READ32(camera + 0x14u) == 1u && READ32(raster + 0x0Cu) >= 512u)
        {
            const uint32_t bits = READ32(camera + 0x68u);
            const auto it = g_widenedCameras.find(camera);
            if (it == g_widenedCameras.end() || it->second != bits)
            {
                float x;
                std::memcpy(&x, &bits, 4);
                const float widen = ps2x::widescreen::widen();
                x *= widen;
                const float recip = 1.0f / x;
                uint32_t xBits, recipBits;
                std::memcpy(&xBits, &x, 4);
                std::memcpy(&recipBits, &recip, 4);
                WRITE32(camera + 0x68u, xBits);
                WRITE32(camera + 0x70u, recipBits);
                g_widenedCameras[camera] = xBits;
                if (std::getenv("PS2X_WIDESCREEN_LOG"))
                    std::fprintf(stderr, "[widescreen] camera %08x view window x %.4f -> %.4f (y %.4f)\n", camera,
                                 x / widen, x, [&] { float y; const uint32_t b = READ32(camera + 0x6Cu); std::memcpy(&y, &b, 4); return y; }());
            }
        }
        g_cameraSyncOriginal(rdram, ctx, runtime);
    }

    // newlib rand (0x1DED28), run as the game's own code. The analyzer bound it to the runtime's libc stub, which
    // answers with the host's std::rand(): a different sequence, a state outside guest RAM (so save states could not
    // replay a roll) and the game's srand seed ignored. The original is the 32-bit LCG on _impure_ptr->_next
    // (*(u32*)0x31686C + 0x58): next = next * 1103515245 + 12345, return next & 0x7FFFFFFF.
    constexpr uint32_t kRand = 0x001DED28u;
    constexpr uint32_t kImpurePtr = 0x0031686Cu;
    void nativeRand(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t state = READ32(kImpurePtr) + 0x58u;
        const uint32_t next = READ32(state) * 1103515245u + 12345u;
        WRITE32(state, next);
        // PS2X_RAND_LOG=<file>: one line per call, "<vsync> <caller> <value>", to see which call decides a roll.
        static std::FILE *s_log = [] {
            const char *p = std::getenv("PS2X_RAND_LOG");
            return p && *p ? std::fopen(p, "w") : nullptr;
        }();
        if (s_log)
        {
            std::fprintf(s_log, "%llu %08x %u\n", static_cast<unsigned long long>(runtime->memory().gs().vsyncTick.load()),
                         GPR_U32(ctx, 31), next & 0x7FFFFFFFu);
            std::fflush(s_log);
        }
        SET_GPR_S32(ctx, 2, static_cast<int32_t>(next & 0x7FFFFFFFu));
        returnToCaller(ctx);
    }

    void applySpectralForceChronicle(PS2Runtime &runtime)
    {
        runtime.setReservedRuntimeHeap(kRuntimeHeapReserve);
        // The GPU renderer's shader variants this game uses: each device builds them once, while the logos play, and
        // keeps them (gs_gpu_backend.cpp, shader cache), so no effect compiles in the middle of a battle.
        GSGpuBackend::setShaderSeed(kSfcShaderSeed);

        for (const HleBinding &b : kSifModuleHle)
        {
            if (!runtime.replaceFunction(b.address, b.fn))
            {
                std::cerr << "[sfc-override] failed to bind " << b.name << std::endl;
            }
        }
        // sceSifStopModule(modid, args, argp, *result) matches the runtime's SifStopModule ABI.
        ps2_game_overrides::bindAddressHandler(runtime, 0x00309178u, "SifStopModule");
        if (!runtime.replaceFunction(kRand, &nativeRand))
            std::cerr << "[sfc-override] failed to bind rand" << std::endl;

        registerSfcNative(runtime);
        registerSfcAudio(runtime);
        registerSfcFs(runtime);
        registerSfcIop(runtime);

        ps2x::movie::addVBlankHook([&runtime](uint64_t) { watchStoryScene(runtime); });
        ps2x::movie::addVBlankHook([&runtime](uint64_t) { paceSceneText(runtime); });

        if (const char *env = std::getenv("PS2X_SKIP_MOVIES"))
            g_moviesToSkip = std::strtol(env, nullptr, 10);
        if (g_moviesToSkip > 0)
        {
            g_movieSkipOriginal = runtime.lookupFunction(kMovieSkipCallback);
            if (g_movieSkipOriginal)
                runtime.replaceFunction(kMovieSkipCallback, &movieSkipCallback);
        }

        if (const char *wide = std::getenv("PS2X_WIDESCREEN"); wide && *wide && std::strcmp(wide, "0") != 0)
        {
            g_cameraSyncOriginal = runtime.lookupFunction(kCameraSync);
            if (g_cameraSyncOriginal)
                runtime.replaceFunction(kCameraSync, &cameraSyncWide);
            else
                std::cerr << "[sfc-override] widescreen: camera sync not found" << std::endl;
        }

        runtime.replaceFunction(0x00300390u, &gifPkAddGsAD);     // sceGifPkAddGsAD
        runtime.replaceFunction(0x003002E8u, &gifPkCloseGifTag); // sceGifPkCloseGifTag
        runtime.replaceFunction(0x002EBF40u, &viBufEndPut);      // playpss viBufEndPut

        // libpad2 / libvib / libdbc: see pad2Read above.
        runtime.replaceFunction(0x002E2D60u, &pad2ReturnOne);        // sceDbcInit
        runtime.replaceFunction(0x002E3000u, &pad2ReturnOne);        // sceDbcEnd
        runtime.replaceFunction(0x002E2450u, &pad2Init);             // scePad2Init
        runtime.replaceFunction(0x002E2490u, &pad2ReturnOne);        // scePad2End
        runtime.replaceFunction(0x002E24F8u, &pad2CreateSocket);     // scePad2CreateSocket
        runtime.replaceFunction(0x002E2600u, &pad2ReturnOne);        // scePad2DeleteSocket
        runtime.replaceFunction(0x002E2658u, &pad2Read);             // scePad2Read
        runtime.replaceFunction(0x002E2730u, &pad2GetButtonProfile); // scePad2GetButtonProfile
        runtime.replaceFunction(0x002E2800u, &pad2GetState);         // scePad2GetState
        runtime.replaceFunction(0x002E2940u, &pad2GetButtonInfo);    // scePad2GetButtonInfo
        runtime.replaceFunction(0x002E22E0u, &vibGetProfile);        // sceVibGetProfile
        runtime.replaceFunction(0x002E2360u, &pad2ReturnOne);        // sceVibSetActParam

        // libcdvd variants the config left as recompiled code: they issue cdvdfsv RPCs that
        // the IOP side never answers (title boot spun in sceCdLayerSearchFile @0x20F940).
        // Same a0/a1 ABI as the runtime handlers; the layer arg is irrelevant (single-layer root).
        struct NamedBinding
        {
            uint32_t address;
            const char *handler;
        };
        constexpr NamedBinding kCdvdHle[] = {
            {0x0020F8A0u, "sceCdSearchFile"},  // sceCdLayerSearchFile(fp, name, layer)
            {0x002109C8u, "sceCdGetDiskType"}, // sceCdGetDiskType2()
            {0x002103B0u, "sceCdDiskReady"},   // sceCdDiskReady_old(mode)
            // libmpeg sceMpegIsEnd (16-byte leaf the analyzer missed): returns mp->sys->isEnd,
            // which the HLE decoder never writes, so movie players never saw end-of-stream.
            {0x002F5238u, "sceMpegIsEnd"},
            {0x002F5248u, "sceMpegIsRefBuffEmpty"}, // same story: returns mp->sys->refCount == 0
        };
        for (const NamedBinding &b : kCdvdHle)
        {
            ps2_game_overrides::bindAddressHandler(runtime, b.address, b.handler);
        }
    }
}

PS2_REGISTER_GAME_OVERRIDE("Spectral Force Chronicle (SLPM-65967)",
                           "SLPM_659.67",
                           0x001000A0u,
                           0x8ACFEA57u,
                           applySpectralForceChronicle)
