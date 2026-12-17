// Native audio: the game's ZenAudio calls and the movie player's sound calls go to the native engine (sfc_audio.h).
// The PS2 sound stack (ZENXFA.IRX -> LIBSD.IRX -> SPU2) is never loaded: the runtime answers those module loads itself.
// Contract: docs/native-audio-contract.md. Listing these addresses here also keeps
// them out of the lifter (tools/native/lift.py claims every address in overrides/*.cpp), so every caller dispatches
// through the runtime and reaches whichever version is bound.
#include "sfc_audio.h"

#include "ps2_host_backend.h"
#include "ps2_runtime.h"
#include "ps2_runtime_macros.h"
#include "runtime/ps2_memory.h"
#include "runtime/ps2_movie.h"
#include "runtime/ps2_subtitles.h"
#include "runtime/ps2_savestate.h"
#include "runtime/ps2_host_file.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace
{
    using sfc::audio::Engine;
    using sfc::audio::Status;

    constexpr int32_t kFail = static_cast<int32_t>(0x80004005u); // E_FAIL, what ZenAudio returns on errors

    std::unique_ptr<Engine> g_engine;
    std::unique_ptr<sfc::audio::IsoReader> g_iso;

    void ret(R5900Context *ctx, int32_t value)
    {
        ctx->pc = GPR_U32(ctx, 31);
        SET_GPR_S32(ctx, 2, value);
    }

    // Game paths look like "cdrom0:\RESOURCE\MEDIA\BGM\4000100.XAU" (";1" optional).
    std::string discPath(std::string p)
    {
        if (const auto colon = p.find(':'); colon != std::string::npos)
            p.erase(0, colon + 1);
        if (const auto semi = p.find(';'); semi != std::string::npos)
            p.resize(semi);
        return p;
    }

    bool loadDiscFile(const std::string &gamePath, std::vector<uint8_t> &out)
    {
        const std::string path = discPath(gamePath);
        if (g_iso)
            return g_iso->read(path, out);
        std::string rel = path;
        for (char &c : rel)
            if (c == '\\')
                c = '/';
        while (!rel.empty() && rel[0] == '/')
            rel.erase(0, 1);
        const std::filesystem::path file = PS2Runtime::getIoPaths().cdRoot / rel;
        std::error_code ec;
        const uint64_t size = std::filesystem::file_size(file, ec);
        if (ec)
            return false;
        out.resize(static_cast<size_t>(size));
        return ps2x::hostfile::readAt(file, 0, out.data(), out.size()) == static_cast<long long>(size);
    }

    // Deterministic runs (ps2_movie.h): the engine is rendered on the EE thread, a fixed number of frames per vertical
    // blank, so voice states and the movie ring position follow guest time, and each frame's sound goes straight to the
    // host stream (it queues; a paced run consumes it at the rate it is made). Unpaced runs are silent.
    uint64_t framesUpTo(uint64_t tick) { return tick * sfc::audio::OutputRate * 1001u / 60000u; } // NTSC 59.94 Hz

    void renderForVBlank(uint64_t tick)
    {
        const size_t n = static_cast<size_t>(framesUpTo(tick) - framesUpTo(tick - 1u));
        static std::vector<int16_t> buf;
        buf.resize(n * 2);
        g_engine->render(buf.data(), n);
        if (ps2x::movie::paced())
            ps2x::host::streamPcm16(buf.data(), n);
    }

    // Feeds the host audio stream in real time: 5 ms steps, rendering whatever 48 kHz frames are due.
    void startOutput()
    {
        if (ps2x::movie::deterministic())
            return; // renderForVBlank feeds the host instead
        static std::once_flag once;
        std::call_once(once, [] {
            std::thread([] {
                using clock = std::chrono::steady_clock;
                const auto t0 = clock::now();
                uint64_t done = 0;
                std::vector<int16_t> buf;
                // PS2X_AUDIO_WAV=file.wav: also write everything sent to the host (48 kHz stereo; header patched as it grows).
                std::ofstream wav;
                uint32_t wavBytes = 0;
                if (const char *path = std::getenv("PS2X_AUDIO_WAV"); path && *path)
                    wav.open(path, std::ios::binary);
                auto u32 = [&](uint32_t v) { wav.write(reinterpret_cast<const char *>(&v), 4); };
                auto u16 = [&](uint16_t v) { wav.write(reinterpret_cast<const char *>(&v), 2); };
                auto wavHeader = [&] {
                    wav.seekp(0);
                    wav.write("RIFF", 4); u32(36 + wavBytes); wav.write("WAVEfmt ", 8); u32(16); u16(1); u16(2);
                    u32(sfc::audio::OutputRate); u32(sfc::audio::OutputRate * 4); u16(4); u16(16);
                    wav.write("data", 4); u32(wavBytes);
                    wav.seekp(0, std::ios::end);
                };
                if (wav)
                    wavHeader();
                for (;;)
                {
                    std::this_thread::sleep_for(std::chrono::milliseconds(5));
                    const auto us = std::chrono::duration_cast<std::chrono::microseconds>(clock::now() - t0).count();
                    uint64_t due = static_cast<uint64_t>(us) * sfc::audio::OutputRate / 1000000u + 960u; // 20 ms ahead
                    if (due - done > 9600u)
                        done = due - 9600u; // fell behind (debugger, load): skip rather than burst
                    const size_t n = static_cast<size_t>(due - done);
                    if (n == 0)
                        continue;
                    buf.resize(n * 2);
                    g_engine->render(buf.data(), n);
                    ps2x::host::streamPcm16(buf.data(), n);
                    if (wav)
                    {
                        wav.write(reinterpret_cast<const char *>(buf.data()), static_cast<std::streamsize>(n * 4));
                        wavBytes += static_cast<uint32_t>(n * 4);
                        if ((wavBytes & 0x3FFFFu) < n * 4) // about every 1.4 s
                        {
                            wavHeader();
                            wav.flush();
                        }
                    }
                    done = due;
                }
            }).detach();
        });
    }

    // ZenFS_Setup(&{"cdrom0:", 2}): the PS2 file system layer; nothing to do natively.
    void zenFsSetup(uint8_t *, R5900Context *ctx, PS2Runtime *) { ret(ctx, 0); }

    // ZenAudio_Create(...): starts the engine instead of loading the sound IRXs and binding the RPC server.
    void create(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        startOutput();
        ret(ctx, 0);
    }

    void destroy(uint8_t *, R5900Context *ctx, PS2Runtime *) { ret(ctx, 0); }

    // ZenAudio_DoWork(): sends the queued batch on the PS2; native calls take effect at once.
    void doWork(uint8_t *, R5900Context *ctx, PS2Runtime *) { ret(ctx, 0); }

    // ZenAudio_CreateHandle(flags, iopBuf, iopSize, spuBuf, spuSize, ?, int *outHandle): the buffers belong to the PS2
    // driver and are not needed.
    void createHandle(uint8_t *rdram, R5900Context *ctx, PS2Runtime *)
    {
        const uint32_t out = GPR_U32(ctx, 10);
        const int h = g_engine->createHandle();
        if (out)
            std::memcpy(getMemPtr(rdram, out), &h, 4);
        ret(ctx, h < 0 ? kFail : 0);
    }

    // ZenAudio_PlayByName(handle, path, loop)
    void playByName(uint8_t *rdram, R5900Context *ctx, PS2Runtime *)
    {
        const char *p = reinterpret_cast<const char *>(getMemPtr(rdram, GPR_U32(ctx, 5)));
        const std::string path(p, strnlen(p, 256));
        const bool ok = g_engine->playFile(static_cast<int>(GPR_U32(ctx, 4)), path, GPR_U32(ctx, 6) != 0u);
        if (!ok)
            std::cerr << "[sfc-audio] cannot play " << path << std::endl;
        ret(ctx, ok ? 0 : kFail);
    }

    // ZenAudio_PlayMem(handle, xau, loop): the XAU sits in EE memory exactly as stored in SFX.STR.
    void playMem(uint8_t *rdram, R5900Context *ctx, PS2Runtime *)
    {
        const uint32_t addr = GPR_U32(ctx, 5);
        const uint8_t *data = getMemPtr(rdram, addr);
        const size_t available = PS2_RAM_SIZE - (addr & (PS2_RAM_SIZE - 1u)); // parseXau checks the size against this
        const auto info = sfc::audio::parseXau({data, available});
        if (!info)
        {
            ret(ctx, kFail);
            return;
        }
        const size_t size = 0x800u + size_t(info->channels) * info->bytesPerChannel;
        ret(ctx, g_engine->playMemory(static_cast<int>(GPR_U32(ctx, 4)), {data, size}, GPR_U32(ctx, 6) != 0u) ? 0 : kFail);
    }

    // ZenAudio_GetSoundStatus(handle, int *status): 0 stopped, 1 playing, 2 paused.
    void getSoundStatus(uint8_t *rdram, R5900Context *ctx, PS2Runtime *)
    {
        const uint32_t out = GPR_U32(ctx, 5);
        if (!out)
        {
            ret(ctx, kFail);
            return;
        }
        const int32_t s = static_cast<int32_t>(g_engine->status(static_cast<int>(GPR_S32(ctx, 4))));
        std::memcpy(getMemPtr(rdram, out), &s, 4);
        ret(ctx, 0);
    }

    // FUN_001fdde8(handle, int *out): reads handle record +0x64, the driver's "paused" flag. The game asks it before
    // ZenAudio_ResumeSound: after an in-battle movie (FUN_0011a258 pauses the music, FUN_0011a328 resumes it only when
    // this reads non-zero) and for newly played effects. Reading 0 for a paused sound left the music silent for the
    // rest of the battle after a special move's movie.
    void handleFlag(uint8_t *rdram, R5900Context *ctx, PS2Runtime *)
    {
        const int32_t paused = g_engine->status(static_cast<int>(GPR_S32(ctx, 4))) == Status::Paused ? 1 : 0;
        if (const uint32_t out = GPR_U32(ctx, 5))
            std::memcpy(getMemPtr(rdram, out), &paused, 4);
        ret(ctx, 0);
    }

    void setMasterVolume(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        g_engine->setMasterVolume(GPR_U32(ctx, 4));
        ret(ctx, 0);
    }

    void setSoundVolume(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        g_engine->setVolume(static_cast<int>(GPR_U32(ctx, 4)), GPR_U32(ctx, 5));
        ret(ctx, 0);
    }

    void resumeSound(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        g_engine->resume(static_cast<int>(GPR_U32(ctx, 4)));
        ret(ctx, 0);
    }

    void pauseSound(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        g_engine->pause(static_cast<int>(GPR_U32(ctx, 4)));
        ret(ctx, 0);
    }

    void stopSound(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        g_engine->stop(static_cast<int>(GPR_U32(ctx, 4)));
        ret(ctx, 0);
    }

    void destroySound(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        g_engine->destroyHandle(static_cast<int>(GPR_U32(ctx, 4)));
        ret(ctx, 0);
    }

    // Movie sound. The game's movie player (Sony's ezmpeg/playpss code) decodes the PSS audio into 16-bit PCM, copies
    // it into a ring it allocated in IOP memory with sendToIOP, and has the SPU2 play that ring by a looping block
    // transfer driven through sceSdRemote. Natively the copies land in a host buffer indexed by the same addresses,
    // the ring plays in the engine, and the transfer position the player polls is the engine's read position.
    constexpr uint32_t kIopSpace = 0x200000u; // the addresses the player gets from sceSifAllocIopHeap
    std::vector<uint8_t> g_movieBytes(kIopSpace);
    std::mutex g_movieMutex;
    uint32_t g_ringBase = 0, g_ringSize = 0;
    uint16_t g_inputVolume[2] = {0x7fff, 0x7fff}; // block input volume, left/right (0x7fff = unity)
    uint16_t g_movieMaster[2] = {0x3fff, 0x3fff}; // core master volume, left/right (0x3fff = unity)

    void applyMovieGain()
    {
        // Full scale is 0x7fff input and 0x3fff master; together they must be exactly unity (0x8000) so the movie
        // PCM comes out bit-exact.
        auto gain = [](uint16_t input, uint16_t master) {
            const int64_t in = std::min<int64_t>(input, 0x7fff), m = std::min<int64_t>(master, 0x3fff);
            return static_cast<uint16_t>((in * m * 0x8000 + (0x7fffll * 0x3fff) / 2) / (0x7fffll * 0x3fff));
        };
        g_engine->setPcmRingGain(gain(g_inputVolume[0], g_movieMaster[0]), gain(g_inputVolume[1], g_movieMaster[1]));
    }

    // The movie audio decoder (Sony's audiodec, one instance at 0x45aaf0): state at +0x00 (0 while it collects the
    // 0x28-byte SShd/SSbd header into +0x04, count at +0x2c), then a PCM ring: data +0x30, write offset +0x34,
    // bytes held +0x38, size +0x3c, total received +0x40.
    constexpr uint32_t kAudioDec = 0x0045AAF0u;
    std::vector<uint8_t> g_moviePending; // PCM the decoder had no room for yet, oldest first

    uint32_t rd32(uint8_t *rdram, uint32_t addr)
    {
        uint32_t v;
        std::memcpy(&v, getMemPtr(rdram, addr), 4);
        return v;
    }
    void wr32(uint8_t *rdram, uint32_t addr, uint32_t v) { std::memcpy(getMemPtr(rdram, addr), &v, 4); }

    // Moves pending movie PCM into the decoder as far as it has room, exactly as audioDecBeginPut/EndPut would.
    void drainMoviePending(uint8_t *rdram)
    {
        size_t used = 0;
        if (rd32(rdram, kAudioDec) == 0u && used < g_moviePending.size())
        {
            const uint32_t have = rd32(rdram, kAudioDec + 0x2Cu);
            const size_t k = std::min<size_t>(0x28u - std::min(have, 0x28u), g_moviePending.size());
            std::memcpy(getMemPtr(rdram, kAudioDec + 4u + have), g_moviePending.data(), k);
            used += k;
            wr32(rdram, kAudioDec + 0x2Cu, have + static_cast<uint32_t>(k));
            if (have + k >= 0x28u)
                wr32(rdram, kAudioDec, 1u); // header complete: preset state
        }
        if (rd32(rdram, kAudioDec) != 0u)
        {
            const uint32_t data = rd32(rdram, kAudioDec + 0x30u), size = rd32(rdram, kAudioDec + 0x3Cu);
            uint32_t put = rd32(rdram, kAudioDec + 0x34u), count = rd32(rdram, kAudioDec + 0x38u);
            if (size != 0u && count < size)
            {
                const size_t k = std::min<size_t>(size - count, g_moviePending.size() - used);
                for (size_t i = 0; i < k;)
                {
                    const size_t run = std::min<size_t>(k - i, size - put);
                    std::memcpy(getMemPtr(rdram, data + put), g_moviePending.data() + used + i, run);
                    put = static_cast<uint32_t>((put + run) % size);
                    i += run;
                }
                used += k;
                wr32(rdram, kAudioDec + 0x34u, put);
                wr32(rdram, kAudioDec + 0x38u, count + static_cast<uint32_t>(k));
                wr32(rdram, kAudioDec + 0x40u, rd32(rdram, kAudioDec + 0x40u) + static_cast<uint32_t>(k));
            }
        }
        g_moviePending.erase(g_moviePending.begin(), g_moviePending.begin() + static_cast<std::ptrdiff_t>(used));
    }

    // A freshly reset decoder (state 0, no header bytes) owns nothing still pending: those bytes are left over from a
    // movie that was aborted. Called before anything can be drained into the new decoder, from both the packet
    // callback and sendToIop (the new movie's zero block arrives before its first packet). Drained into the new header,
    // they would shift all of its sound by an odd number of bytes: loud noise until the next skip.
    void discardStalePending(uint8_t *rdram)
    {
        if (rd32(rdram, kAudioDec) == 0u && rd32(rdram, kAudioDec + 0x2Cu) == 0u)
            g_moviePending.clear();
    }

    // moviePssAudioCallback(mpeg, sceMpegCbDataStr *, readBuf): the demuxer's audio packet callback. The game's version
    // drops a whole packet when the decoder is full and relies on the real library to offer it again; the runtime's
    // demuxer cannot, and a dropped packet (an odd number of PCM bytes) shifts all later audio by a byte. This keeps
    // what does not fit and delivers it first next time.
    void movieAudioCallback(uint8_t *rdram, R5900Context *ctx, PS2Runtime *)
    {
        const uint32_t cb = GPR_U32(ctx, 5), readBuf = GPR_U32(ctx, 6);
        uint32_t src = rd32(rdram, cb + 8u) + 4u; // skip the 4-byte private stream header
        const int32_t len = static_cast<int32_t>(rd32(rdram, cb + 0xCu)) - 4;
        const uint32_t ringSize = rd32(rdram, readBuf + 0x50008u), ringEnd = readBuf + ringSize;
        std::lock_guard lock(g_movieMutex); // g_moviePending is shared with sendToIop
        discardStalePending(rdram);
        if (len > 0)
        {
            if (src >= ringEnd)
                src -= ringSize;
            const uint32_t first = std::min<uint32_t>(static_cast<uint32_t>(len), ringEnd - src);
            const uint8_t *a = getMemPtr(rdram, src);
            g_moviePending.insert(g_moviePending.end(), a, a + first);
            if (static_cast<uint32_t>(len) > first)
            {
                const uint8_t *b = getMemPtr(rdram, readBuf);
                g_moviePending.insert(g_moviePending.end(), b, b + (static_cast<uint32_t>(len) - first));
            }
        }
        drainMoviePending(rdram);
        ret(ctx, 1);
    }

    // sendToIOP(iopAddr, eeAddr, size) -> size: the player's copy into its IOP ring (or its zero block).
    void sendToIop(uint8_t *rdram, R5900Context *ctx, PS2Runtime *)
    {
        const uint32_t dst = GPR_U32(ctx, 4) & (kIopSpace - 1u);
        const uint32_t src = GPR_U32(ctx, 5);
        const int32_t size = GPR_S32(ctx, 6);
        if (size <= 0)
        {
            ret(ctx, 0);
            return;
        }
        const uint32_t n = std::min<uint32_t>(static_cast<uint32_t>(size), kIopSpace - dst);
        const uint8_t *from = getMemPtr(rdram, src);
        if (std::getenv("PS2X_AUDIO_TRACE"))
        {
            static int traced = 0;
            if (++traced <= 40)
            {
                double num = 0, den = 0;
                const int16_t *s = reinterpret_cast<const int16_t *>(from);
                const size_t k = std::min<size_t>(n / 2, 256);
                for (size_t i = 0; i + 1 < k; ++i)
                {
                    num += double(s[i]) * s[i + 1];
                    den += double(s[i]) * s[i];
                }
                std::fprintf(stderr, "[sfc-audio] sendToIOP dst=%x src=%x size=%x ringActive=%d smooth=%.2f first=%d,%d,%d,%d\n", dst,
                             src, size, g_engine->pcmRingActive() ? 1 : 0, den > 0 ? num / den : 0.0, s[0], s[1], s[2], s[3]);
            }
        }
        std::lock_guard lock(g_movieMutex);
        discardStalePending(rdram);
        std::memcpy(g_movieBytes.data() + dst, from, n);
        if (g_engine->pcmRingActive() && dst >= g_ringBase && dst < g_ringBase + g_ringSize)
            g_engine->pcmRingWrite(dst - g_ringBase, {from, std::min(n, g_ringBase + g_ringSize - dst)});
        ret(ctx, size);
        drainMoviePending(rdram); // the decoder is about to free what it sent; refill once audioDecSendToIOP returns
    }

    // sceSdRemote(1, command, ...): the EE-side libsd calls the movie player makes. Commands and arguments are those
    // of the IOP libsd functions they forward to (a2 onwards).
    void sdRemote(uint8_t *, R5900Context *ctx, PS2Runtime *)
    {
        constexpr uint32_t kInit = 0x8000u, kSetParam = 0x8010u, kVoiceTrans = 0x80D0u, kBlockTrans = 0x80E0u,
                           kVoiceTransStatus = 0x80F0u, kBlockTransStatus = 0x8100u;
        const uint32_t command = GPR_U32(ctx, 5);
        const uint32_t arg0 = GPR_U32(ctx, 6), arg1 = GPR_U32(ctx, 7);
        const uint32_t addr = GPR_U32(ctx, 8), size = GPR_U32(ctx, 9), start = GPR_U32(ctx, 10);
        std::lock_guard lock(g_movieMutex);
        if (std::getenv("PS2X_AUDIO_TRACE"))
        {
            static int traced = 0;
            if (++traced <= 60 && command != 0x8100u)
                std::fprintf(stderr, "[sfc-audio] sdRemote %x a2=%x a3=%x t0=%x t1=%x t2=%x\n", command, arg0, arg1, addr, size, start);
        }
        auto transferStatus = [&] {
            // The hardware reports the transfer address, one 0x400 chunk ahead of the chunk being heard (that one is
            // already in the SPU2's buffer). The player treats the ring up to (address - 0x400) as free, so reporting
            // the heard chunk itself would make "just started" (address == its write offset) read as an empty ring,
            // and it would overwrite audio that has not played yet.
            const uint32_t pos = g_ringSize ? (static_cast<uint32_t>(g_engine->pcmRingPosition()) +
                                               static_cast<uint32_t>(Engine::PcmChunkBytes)) % g_ringSize
                                            : 0u;
            const uint32_t bank = pos >= g_ringSize / 2 ? 1u : 0u; // which half of the ring is playing
            return static_cast<int32_t>((bank << 24) | ((g_ringBase + pos) & 0x00FFFFFFu));
        };
        switch (command)
        {
        case kSetParam:
        {
            // param = (register << 8) | core: 0x09/0x0a master volume L/R, 0x0f/0x10 block input volume L/R.
            const uint32_t reg = (arg0 >> 8) & 0xFFu;
            const uint16_t value = static_cast<uint16_t>(arg1);
            if ((arg0 & 1u) == 0u) // core 0 carries the block transfer
            {
                if (reg == 0x09u || reg == 0x0au)
                    g_movieMaster[reg - 0x09u] = value;
                else if (reg == 0x0fu || reg == 0x10u)
                    g_inputVolume[reg - 0x0fu] = value;
                applyMovieGain();
            }
            ret(ctx, 0);
            return;
        }
        case kBlockTrans:
            if ((arg1 & 3u) == 2u) // stop: returns where the transfer was
            {
                const int32_t where = transferStatus();
                g_engine->pcmRingStop();
                // Every movie ends here, skipped or not. The game's sceMpegDelete (0x2F50D0) is an empty leaf that is
                // inlined into its caller, so the decoder's own end never comes and the last subtitle would stay up.
                ps2x::subtitles::movieEnded();
                ret(ctx, where);
                return;
            }
            if (addr == 0u || size == 0u)
            {
                ret(ctx, -1);
                return;
            }
            g_ringBase = addr & (kIopSpace - 1u);
            g_ringSize = std::min(size, kIopSpace - g_ringBase);
            {
                // mode 3 ("write from") starts at `start`, otherwise at the beginning of the ring
                const uint32_t from = (arg1 & 3u) == 3u && start ? ((start & (kIopSpace - 1u)) - g_ringBase) : 0u;
                g_engine->pcmRingStart({g_movieBytes.data() + g_ringBase, g_ringSize}, from < g_ringSize ? from : 0u);
                static int starts = 0;
                if (++starts <= 8)
                    std::cerr << "[sfc-audio] movie sound start ring=0x" << std::hex << g_ringBase << " size=0x" << g_ringSize
                              << " from=0x" << from << std::dec << std::endl;
            }
            ret(ctx, 0);
            return;
        case kBlockTransStatus:
            ret(ctx, transferStatus());
            return;
        case kVoiceTrans: // copies the player's zero block into sound memory on pause; nothing to keep
            ret(ctx, static_cast<int32_t>(start));
            return;
        case kVoiceTransStatus:
            ret(ctx, 1);
            return;
        case kInit:
        default:
            ret(ctx, 0);
            return;
        }
    }

    struct Binding
    {
        uint32_t address;
        PS2Runtime::RecompiledFunction fn;
        const char *name;
    };
    constexpr Binding kBindings[] = {
        {0x001FED60u, &zenFsSetup, "ZenFS_Setup"},
        {0x001FC068u, &create, "ZenAudio_Create"},
        {0x001FC5A0u, &destroy, "ZenAudio_Destroy"},
        {0x001FC628u, &doWork, "ZenAudio_DoWork"},
        {0x001FC7E0u, &createHandle, "ZenAudio_CreateHandle"},
        {0x001FCA00u, &playByName, "ZenAudio_PlayByName"},
        {0x001FCCF8u, &playMem, "ZenAudio_PlayMem"},
        {0x001FD2F0u, &getSoundStatus, "ZenAudio_GetSoundStatus"},
        {0x001FDDE8u, &handleFlag, "FUN_001fdde8"},
        {0x001FD660u, &setMasterVolume, "ZenAudio_SetMasterVolume"},
        {0x001FD840u, &setSoundVolume, "ZenAudio_SetSoundVolume"},
        {0x001FDD68u, &resumeSound, "ZenAudio_ResumeSound"},
        {0x001FDE40u, &pauseSound, "ZenAudio_PauseSound"},
        {0x001FDEC0u, &stopSound, "ZenAudio_StopSound"},
        {0x001FDF48u, &destroySound, "ZenAudio_DestroySound"},
        {0x002E1BB8u, &sdRemote, "sceSdRemote"},
        {0x002EE0A8u, &sendToIop, "sendToIOP"},
        {0x002EEC80u, &movieAudioCallback, "moviePssAudioCallback"},
    };
}

void registerSfcAudio(PS2Runtime &runtime)
{
    // LoadIopModules (0x115400) still asks for the sound driver modules; nothing of them is needed any more.
    for (const char *module : {"LIBSD.IRX", "SDRDRV.IRX", "ZENXFA.IRX"})
        runtime.provideIopModuleNatively(module);
    const auto &paths = PS2Runtime::getIoPaths();
    if (!paths.cdImage.empty())
        g_iso = std::make_unique<sfc::audio::IsoReader>(paths.cdImage.string());
    g_engine = std::make_unique<Engine>(&loadDiscFile);
    if (ps2x::movie::deterministic())
        ps2x::movie::addVBlankHook(&renderForVBlank);
    ps2x::savestate::registerSection({
        "sfc.audio",
        [] { return g_engine->pcmRingActive() ? std::string("movie sound is playing") : std::string(); },
        [](ps2x::savestate::Writer &w) { g_engine->saveState(w.data()); },
        [](ps2x::savestate::Reader &r) {
            std::vector<uint8_t> data(r.remaining());
            r.bytes(data.data(), data.size());
            return g_engine->loadState(data);
        },
    });
    for (const Binding &b : kBindings)
        if (!runtime.replaceFunction(b.address, b.fn))
            std::cerr << "[sfc-audio] failed to bind " << b.name << std::endl;
    std::cerr << "[sfc-audio] native audio engine (files from "
              << (g_iso ? paths.cdImage.string() : paths.cdRoot.string()) << ")" << std::endl;
}
