// Native sound engine for Spectral Force Chronicle: plays the game's XAU sounds (PS-ADPCM) and mixes them to 48 kHz
// stereo. Plain C++ with no PS2 types; the ZenAudio_* bindings in the override layer translate guest calls into
// this API (docs/native-audio-contract.md). Thread-safe: the game thread calls the control functions while the host
// audio thread calls render().
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <span>
#include <string>
#include <vector>

namespace sfc::audio
{
    constexpr int OutputRate = 48000;

    // One 16-byte PS-ADPCM block -> 28 samples. Returns the block's flag byte (1 end, 2 repeat, 4 loop start).
    uint8_t decodeAdpcmBlock(const uint8_t *block, int32_t &hist1, int32_t &hist2, int16_t out[28]);

    // XAU header: "XAU", "PS2" at 0x0c, channel count at 0x18, VAGp header at 0x40 (big-endian bytes per channel at
    // 0x4c, rate at 0x50), ADPCM from 0x800 with the channels interleaved in 0x8000-byte blocks.
    struct XauInfo
    {
        int channels = 0;
        int rate = 0;
        uint32_t bytesPerChannel = 0;
    };
    std::optional<XauInfo> parseXau(std::span<const uint8_t> file);
    // Splits the interleaved ADPCM of an XAU file into one contiguous byte stream per channel.
    std::vector<std::vector<uint8_t>> splitXauChannels(std::span<const uint8_t> file, const XauInfo &info);

    // ZenAudio volume (0..1000, 6 dB per 1000/14) -> the 14-bit hardware level the sound driver writes.
    uint16_t volumeLevel(uint32_t zenVolume);
    // The game's linear 0..1000 -> ZenAudio volume (FUN_001fd778).
    uint32_t linearToZenVolume(uint32_t linear);

    // Read-only ISO9660 access for loading files straight from the disc image ("\DIR\FILE.EXT", ";1" optional).
    class IsoReader
    {
    public:
        explicit IsoReader(std::string imagePath);
        [[nodiscard]] bool read(const std::string &path, std::vector<uint8_t> &out) const;
        // Finds a file ("\DAT\HIRO.ICO", ";1" optional, any case): its first sector and its size in bytes.
        [[nodiscard]] bool locate(const std::string &path, uint32_t &lbn, uint32_t &size) const;
        bool readSectors(uint32_t lbn, uint32_t bytes, std::vector<uint8_t> &out) const;

    private:
        std::string m_path;
    };

    enum class Status : int
    {
        Stopped = 0,
        Playing = 1,
        Paused = 2,
    };

    class Engine
    {
    public:
        static constexpr int MaxHandles = 16; // ZenAudio_CreateHandle's limit

        using FileLoader = std::function<bool(const std::string &path, std::vector<uint8_t> &out)>;
        explicit Engine(FileLoader loader);

        int createHandle();                 // -1 when all handles are used
        void destroyHandle(int handle);
        bool playMemory(int handle, std::span<const uint8_t> xau, bool loop); // copies the data
        bool playFile(int handle, const std::string &path, bool loop);
        void stop(int handle);
        void pause(int handle);
        void resume(int handle);
        void setVolume(int handle, uint32_t zenVolume);
        void setMasterVolume(uint32_t zenVolume);
        [[nodiscard]] Status status(int handle) const;

        // Movie sound: a looping ring of 16-bit PCM at OutputRate, stored in 0x400-byte chunks of 256 left samples
        // followed by 256 right samples (the layout the game's movie player produces). The player writes ahead of the
        // read position and polls it to know which part of the ring is free again. The ring starts full; when playback
        // catches up with what has been written (the game fell behind), it waits silently instead of replaying old
        // data, and the position holds still until more arrives.
        static constexpr size_t PcmChunkBytes = 0x400;
        void pcmRingStart(std::span<const uint8_t> contents, size_t startOffset); // ring size = contents.size()
        void pcmRingWrite(size_t offset, std::span<const uint8_t> data);         // wraps at the ring size
        size_t pcmRingStop();                                                    // returns the offset reached
        [[nodiscard]] size_t pcmRingPosition() const; // start of the chunk being played
        [[nodiscard]] bool pcmRingActive() const;
        void setPcmRingGain(uint16_t left, uint16_t right); // 0x8000 = unity

        // Mixes `frames` stereo frames (interleaved L,R) at OutputRate.
        void render(int16_t *out, size_t frames);

        // Save states: every voice (its sound data, play position, state and level) and the master volume, appended
        // to / read from a byte buffer. Movie sound is not saved: no state is taken while pcmRingActive().
        void saveState(std::vector<uint8_t> &out) const;
        [[nodiscard]] bool loadState(const std::vector<uint8_t> &in);

    private:
        struct Channel
        {
            std::vector<uint8_t> adpcm;
            size_t block = 0;                // next block to decode
            int32_t hist1 = 0, hist2 = 0;
            std::array<int16_t, 28> pcm{};
            int index = 28;                  // 28 = decode the next block
            int16_t prev = 0, cur = 0;
        };
        struct Voice
        {
            bool used = false;
            Status state = Status::Stopped;
            bool loop = false;
            uint32_t step = 0;               // pitch, 4096 = 1:1 at OutputRate
            uint32_t phase = 0;
            uint16_t level = 0x3fff;         // from setVolume
            std::vector<Channel> channels;
        };
        bool start(Voice &v, std::span<const uint8_t> file, bool loop);
        bool advance(Channel &c, bool loop); // false when the sound ended
        static void restart(Channel &c);

        FileLoader m_loader;
        mutable std::mutex m_mutex;
        std::array<Voice, MaxHandles> m_voices{};
        uint16_t m_master = 0x3fff;

        std::vector<uint8_t> m_ring;
        size_t m_ringFrame = 0;  // read position in frames (4 bytes each)
        size_t m_ringUnread = 0; // bytes written but not yet played
        bool m_ringActive = false;
        int32_t m_ringGainL = 0x8000, m_ringGainR = 0x8000;
    };
}
