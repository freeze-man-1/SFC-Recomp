// Checks for the native sound engine (overrides/sfc_audio.cpp). Build and run:
//   g++ -std=c++20 -O2 -I overrides tools/native/audio_test.cpp overrides/sfc_audio.cpp -o /tmp/audio_test
//   /tmp/audio_test <iso> [reference.raw] [out.wav]
// reference.raw: 16-bit stereo PCM of 4000100.XAU decoded at its own rate by an independent decoder (xau.py).
#include "sfc_audio.h"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

using namespace sfc::audio;

static int failures = 0;
#define CHECK(cond, ...)                                    \
    do                                                      \
    {                                                       \
        if (!(cond))                                        \
        {                                                   \
            ++failures;                                     \
            std::printf("FAIL %s:%d: ", __FILE__, __LINE__); \
            std::printf(__VA_ARGS__);                       \
            std::printf("\n");                              \
        }                                                   \
    } while (0)

static void writeWav(const std::string &path, const std::vector<int16_t> &pcm, int rate)
{
    std::ofstream w(path, std::ios::binary);
    const uint32_t bytes = static_cast<uint32_t>(pcm.size() * 2);
    auto u32 = [&](uint32_t v) { w.write(reinterpret_cast<const char *>(&v), 4); };
    auto u16 = [&](uint16_t v) { w.write(reinterpret_cast<const char *>(&v), 2); };
    w.write("RIFF", 4); u32(36 + bytes); w.write("WAVEfmt ", 8); u32(16); u16(1); u16(2); u32(rate); u32(rate * 4); u16(4); u16(16);
    w.write("data", 4); u32(bytes);
    w.write(reinterpret_cast<const char *>(pcm.data()), bytes);
}

int main(int argc, char **argv)
{
    // Volume scale: PlayBgm's linear 350 must become the 0x12a9 voice level the sound driver wrote on the SPU2.
    const uint32_t bgmVol = linearToZenVolume(350);
    CHECK(volumeLevel(bgmVol) == 0x12a9, "BGM level %#x (zen %u), want 0x12a9", volumeLevel(bgmVol), bgmVol);
    CHECK(volumeLevel(1000) == 0x3fff, "full level %#x", volumeLevel(1000));
    CHECK(linearToZenVolume(0) == 0 && linearToZenVolume(1000) == 1000 && linearToZenVolume(5000) == 1000, "linear ends");

    // ADPCM: a block of nibble 1, shift 12, filter 0 decodes to constant 1; filter 1 accumulates (60/64 feedback).
    {
        uint8_t block[16] = {0x0C, 0};
        std::memset(block + 2, 0x11, 14);
        int32_t h1 = 0, h2 = 0;
        int16_t out[28];
        decodeAdpcmBlock(block, h1, h2, out);
        CHECK(out[0] == 1 && out[27] == 1, "filter 0: %d %d", out[0], out[27]);
        block[0] = 0x00; // shift 0, filter 0: nibble 1 -> 4096
        h1 = h2 = 0;
        decodeAdpcmBlock(block, h1, h2, out);
        CHECK(out[5] == 4096, "shift 0: %d", out[5]);
    }

    // Movie PCM ring: two 0x400 chunks (256 left samples, then 256 right), played at OutputRate and looping.
    {
        Engine ring(nullptr);
        std::vector<uint8_t> buf(2 * Engine::PcmChunkBytes);
        auto put = [&](size_t chunk, int16_t l, int16_t r) {
            for (size_t j = 0; j < 256; ++j)
            {
                std::memcpy(&buf[chunk * 0x400 + 2 * j], &l, 2);
                std::memcpy(&buf[chunk * 0x400 + 0x200 + 2 * j], &r, 2);
            }
        };
        put(0, 1000, -1000);
        put(1, 0, 0);
        ring.pcmRingStart(buf, 0);
        int16_t out[2 * 300];
        ring.render(out, 10);
        CHECK(out[0] == 1000 && out[1] == -1000 && out[18] == 1000, "ring chunk 0: %d %d", out[0], out[1]);
        CHECK(ring.pcmRingPosition() == 0, "position in chunk 0");
        ring.render(out, 250);
        CHECK(ring.pcmRingPosition() == 0x400 && out[2 * 249] == 0, "chunk 1 after 260 frames: pos %#zx", ring.pcmRingPosition());
        std::vector<uint8_t> loud(0x400);
        for (size_t j = 0; j < 256; ++j)
        {
            const int16_t l = 2000, r = 3000;
            std::memcpy(&loud[2 * j], &l, 2);
            std::memcpy(&loud[0x200 + 2 * j], &r, 2);
        }
        ring.pcmRingWrite(0, loud); // refill chunk 0 while chunk 1 plays
        ring.setPcmRingGain(0x4000, 0x8000);
        ring.render(out, 260);
        CHECK(out[2 * 255] == 1000 && out[2 * 255 + 1] == 3000, "looped into the refilled chunk: %d %d", out[510], out[511]);
        CHECK(ring.pcmRingStop() == 4 * ((520) % 512), "stop offset");
        // Starvation: a full ring plays once; with nothing new written it waits silently instead of looping old data.
        ring.pcmRingStart(buf, 0);
        ring.setPcmRingGain(0x8000, 0x8000);
        std::vector<int16_t> lots(2 * 600);
        ring.render(lots.data(), 600); // 512 frames of data, then 88 of waiting
        CHECK(lots[2 * 0] == 1000 && lots[2 * 511] == 0 && lots[2 * 512] == 0 && lots[2 * 599] == 0, "starved ring is silent");
        CHECK(ring.pcmRingPosition() == 0, "position holds while starved (%#zx)", ring.pcmRingPosition());
        ring.pcmRingWrite(0, loud);
        ring.render(lots.data(), 2);
        CHECK(lots[0] == 2000 && lots[1] == 3000, "resumes with the new data: %d %d", lots[0], lots[1]);
        ring.pcmRingStop();
        ring.render(out, 4);
        CHECK(out[0] == 0, "silent after stop");
    }

    if (argc < 2)
    {
        std::printf("%s\n", failures ? "FAILED" : "unit checks passed (pass an ISO for the disc checks)");
        return failures ? 1 : 0;
    }
    IsoReader iso(argv[1]);
    std::vector<uint8_t> bgm;
    CHECK(iso.read("\\RESOURCE\\MEDIA\\BGM\\4000100.XAU;1", bgm) && bgm.size() == 3853536, "BGM read (%zu bytes)", bgm.size());
    const auto info = parseXau(bgm);
    CHECK(info && info->channels == 2 && info->rate == 44100 && info->bytesPerChannel == 1925744, "BGM header");

    if (info && argc > 2)
    {
        // Bit-exact decode against the independent reference.
        auto chans = splitXauChannels(bgm, *info);
        std::vector<int16_t> got;
        std::vector<std::vector<int16_t>> dec(2);
        for (int c = 0; c < 2; ++c)
        {
            int32_t h1 = 0, h2 = 0;
            int16_t out[28];
            for (size_t b = 0; b + 16 <= chans[c].size(); b += 16)
            {
                decodeAdpcmBlock(chans[c].data() + b, h1, h2, out);
                dec[c].insert(dec[c].end(), out, out + 28);
            }
        }
        for (size_t i = 0; i < dec[0].size(); ++i)
        {
            got.push_back(dec[0][i]);
            got.push_back(dec[1][i]);
        }
        std::ifstream r2(argv[2], std::ios::binary | std::ios::ate);
        const size_t n = static_cast<size_t>(r2.tellg()) / 2;
        r2.seekg(0);
        std::vector<int16_t> refPcm(n);
        r2.read(reinterpret_cast<char *>(refPcm.data()), static_cast<std::streamsize>(n * 2));
        size_t mismatches = 0;
        for (size_t i = 0; i < std::min(n, got.size()); ++i)
            mismatches += refPcm[i] != got[i];
        CHECK(n == got.size() && mismatches == 0, "decode vs reference: %zu samples vs %zu, %zu mismatches", got.size(), n, mismatches);
        std::printf("decoder: %zu samples compared, %zu mismatches\n", std::min(n, got.size()), mismatches);
    }

    // Engine: BGM looping on handle 0, a one-shot effect from SFX.STR on handle 1.
    Engine engine([&](const std::string &path, std::vector<uint8_t> &out) { return iso.read(path, out); });
    const int hb = engine.createHandle(), hs = engine.createHandle();
    CHECK(hb == 0 && hs == 1, "handles %d %d", hb, hs);
    engine.setMasterVolume(1000);
    engine.setVolume(hb, bgmVol);
    CHECK(engine.playFile(hb, "\\RESOURCE\\MEDIA\\BGM\\4000300.XAU", true), "playFile");
    CHECK(engine.status(hb) == Status::Playing, "BGM status");

    std::vector<uint8_t> pack;
    CHECK(iso.read("\\JAPPACK\\SFX\\SFX.STR", pack) && pack.size() == 61553848, "SFX.STR read");
    // Directory: 1049 records of path[132] + u32 size + u32 index from 0x1c; data from 0x23dc8.
    size_t off = 0x23dc8, sfxSize = 0;
    for (int k = 0; k < 1049; ++k)
    {
        const uint8_t *rec = pack.data() + 0x1c + 140 * k;
        uint32_t size;
        std::memcpy(&size, rec + 132, 4);
        if (k == 5)
        {
            sfxSize = size;
            break;
        }
        off += size;
    }
    const std::span<const uint8_t> sfx(pack.data() + off, sfxSize);
    engine.setVolume(hs, linearToZenVolume(400));
    CHECK(engine.playMemory(hs, sfx, false), "playMemory");

    std::vector<int16_t> mix(size_t(OutputRate) * 2 * 45);
    for (size_t f = 0; f < mix.size() / 2; f += 256)
        engine.render(mix.data() + 2 * f, std::min<size_t>(256, mix.size() / 2 - f));
    CHECK(engine.status(hs) == Status::Stopped, "one-shot effect should have ended");
    CHECK(engine.status(hb) == Status::Playing, "38 s BGM should still be looping after 45 s");
    double sum = 0;
    for (size_t i = size_t(OutputRate) * 2 * 40; i < mix.size(); ++i)
        sum += double(mix[i]) * mix[i];
    const double rms = std::sqrt(sum / double(size_t(OutputRate) * 2 * 5));
    CHECK(rms > 300, "looped BGM is silent after the loop point (rms %.0f)", rms);
    std::printf("engine: rms after loop point %.0f\n", rms);
    engine.pause(hb);
    CHECK(engine.status(hb) == Status::Paused, "pause");
    engine.resume(hb);
    engine.stop(hb);
    CHECK(engine.status(hb) == Status::Stopped, "stop");
    if (argc > 3)
        writeWav(argv[3], mix, OutputRate);

    std::printf("%s\n", failures ? "FAILED" : "all checks passed");
    return failures ? 1 : 0;
}
