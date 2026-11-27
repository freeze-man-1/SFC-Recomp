// Native sound engine (see sfc_audio.h). Playback mirrors what the game's sound driver made the SPU2 do: one voice per
// channel, 12-bit pitch steps with linear interpolation, volume levels from the ZenAudio scale, no reverb.
#include "sfc_audio.h"
#include "runtime/ps2_savestate.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstring>
#include <fstream>

namespace sfc::audio
{
    namespace
    {
        constexpr int kPos[5] = {0, 60, 115, 98, 122};
        constexpr int kNeg[5] = {0, 0, -52, -55, -60};
        constexpr uint32_t kXauData = 0x800u;
        constexpr uint32_t kInterleave = 0x8000u;
        constexpr uint32_t kSector = 2048u;
        constexpr int32_t kSustainEnvelope = 0x4000; // see render()

        int16_t clamp16(int32_t v) { return static_cast<int16_t>(std::clamp(v, -32768, 32767)); }
        uint32_t be32(const uint8_t *p) { return uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3]; }
        uint32_t le32(const uint8_t *p) { return uint32_t(p[3]) << 24 | uint32_t(p[2]) << 16 | uint32_t(p[1]) << 8 | p[0]; }

        std::string upper(std::string s)
        {
            for (char &c : s)
                c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
            return s;
        }
    }

    uint8_t decodeAdpcmBlock(const uint8_t *block, int32_t &hist1, int32_t &hist2, int16_t out[28])
    {
        int shift = block[0] & 0xF;
        if (shift > 12)
            shift = 9;
        const int filter = std::min((block[0] >> 4) & 7, 4);
        for (int i = 0; i < 28; ++i)
        {
            const int nibble = (block[2 + i / 2] >> ((i & 1) * 4)) & 0xF;
            int32_t s = static_cast<int16_t>(static_cast<uint16_t>(nibble << 12)) >> shift;
            s += (hist1 * kPos[filter] + hist2 * kNeg[filter] + 32) >> 6;
            const int16_t v = clamp16(s);
            hist2 = hist1;
            hist1 = v;
            out[i] = v;
        }
        return block[1];
    }

    std::optional<XauInfo> parseXau(std::span<const uint8_t> file)
    {
        if (file.size() < kXauData || std::memcmp(file.data(), "XAU", 3) != 0 || file[0x0c] != 'P' || file[0x0d] != 'S' ||
            file[0x0e] != '2' || std::memcmp(file.data() + 0x40, "VAGp", 4) != 0)
            return std::nullopt;
        XauInfo info;
        info.channels = static_cast<int>(le32(file.data() + 0x18));
        info.bytesPerChannel = be32(file.data() + 0x4c);
        info.rate = static_cast<int>(be32(file.data() + 0x50));
        if (info.channels < 1 || info.channels > 2 || info.rate <= 0 || info.rate > 96000 ||
            kXauData + uint64_t(info.bytesPerChannel) * info.channels > file.size())
            return std::nullopt;
        return info;
    }

    std::vector<std::vector<uint8_t>> splitXauChannels(std::span<const uint8_t> file, const XauInfo &info)
    {
        std::vector<std::vector<uint8_t>> out(static_cast<size_t>(info.channels));
        size_t pos = kXauData;
        for (uint32_t done = 0; done < info.bytesPerChannel;)
        {
            const uint32_t n = std::min(kInterleave, info.bytesPerChannel - done);
            for (auto &c : out)
            {
                c.insert(c.end(), file.begin() + static_cast<ptrdiff_t>(pos), file.begin() + static_cast<ptrdiff_t>(pos + n));
                pos += n;
            }
            done += n;
        }
        return out;
    }

    uint16_t volumeLevel(uint32_t zenVolume)
    {
        // ZenAudio_SetSoundVolume / SetMasterVolume: (u16)pow(2.0, v/1000*84/6) in single-precision steps, capped.
        const float v = static_cast<float>(std::min(zenVolume, 1000u));
        const double level = std::pow(2.0, static_cast<double>(((v / 1000.0f) * 84.0f) / 6.0f));
        return static_cast<uint16_t>(std::min(level, 16383.0));
    }

    uint32_t linearToZenVolume(uint32_t linear)
    {
        if (linear >= 1001u)
            return 1000u;
        if (linear == 0u)
            return 0u;
        float f = std::log(static_cast<float>(linear) / 1000.0f + 1.0f);
        f = std::log(f / 0.6931472f);
        const float r = (f / 1.325f) * 200.0f + 1000.0f;
        return r <= 0.0f ? 0u : static_cast<uint32_t>(r);
    }

    IsoReader::IsoReader(std::string imagePath) : m_path(std::move(imagePath)) {}

    bool IsoReader::readSectors(uint32_t lbn, uint32_t bytes, std::vector<uint8_t> &out) const
    {
        std::ifstream f(m_path, std::ios::binary);
        if (!f)
            return false;
        out.resize(bytes);
        f.seekg(static_cast<std::streamoff>(lbn) * kSector);
        f.read(reinterpret_cast<char *>(out.data()), bytes);
        return static_cast<uint32_t>(f.gcount()) == bytes;
    }

    bool IsoReader::read(const std::string &path, std::vector<uint8_t> &out) const
    {
        uint32_t lbn = 0, size = 0;
        if (!locate(path, lbn, size) || !readSectors(lbn, (size + kSector - 1) / kSector * kSector, out))
            return false;
        out.resize(size);
        return true;
    }

    bool IsoReader::locate(const std::string &path, uint32_t &lbnOut, uint32_t &sizeOut) const
    {
        std::vector<uint8_t> pvd;
        if (!readSectors(16, kSector, pvd) || pvd[0] != 1 || std::memcmp(pvd.data() + 1, "CD001", 5) != 0)
            return false;
        uint32_t lbn = le32(pvd.data() + 156 + 2), size = le32(pvd.data() + 156 + 10);
        std::string rest = upper(path);
        if (const auto semi = rest.find(';'); semi != std::string::npos)
            rest.resize(semi);
        while (!rest.empty())
        {
            while (!rest.empty() && (rest[0] == '\\' || rest[0] == '/'))
                rest.erase(0, 1);
            const size_t cut = rest.find_first_of("\\/");
            const std::string part = rest.substr(0, cut);
            rest = cut == std::string::npos ? std::string() : rest.substr(cut);
            std::vector<uint8_t> dir;
            if (part.empty() || !readSectors(lbn, (size + kSector - 1) / kSector * kSector, dir))
                return false;
            bool found = false;
            for (size_t i = 0; i < dir.size();)
            {
                const uint8_t len = dir[i];
                if (len == 0)
                {
                    i = (i / kSector + 1) * kSector;
                    continue;
                }
                std::string name(reinterpret_cast<const char *>(dir.data() + i + 33), dir[i + 32]);
                if (const auto semi = name.find(';'); semi != std::string::npos)
                    name.resize(semi);
                if (upper(name) == part)
                {
                    lbn = le32(dir.data() + i + 2);
                    size = le32(dir.data() + i + 10);
                    found = true;
                    break;
                }
                i += len;
            }
            if (!found)
                return false;
        }
        lbnOut = lbn;
        sizeOut = size;
        return true;
    }

    Engine::Engine(FileLoader loader) : m_loader(std::move(loader)) {}

    int Engine::createHandle()
    {
        std::lock_guard lock(m_mutex);
        for (int i = 0; i < MaxHandles; ++i)
            if (!m_voices[i].used)
            {
                m_voices[i] = Voice{};
                m_voices[i].used = true;
                return i;
            }
        return -1;
    }

    void Engine::destroyHandle(int handle)
    {
        std::lock_guard lock(m_mutex);
        if (handle >= 0 && handle < MaxHandles)
            m_voices[handle] = Voice{};
    }

    void Engine::restart(Channel &c)
    {
        c.block = 0;
        c.hist1 = c.hist2 = 0;
        c.index = 28;
    }

    bool Engine::start(Voice &v, std::span<const uint8_t> file, bool loop)
    {
        const auto info = parseXau(file);
        if (!info)
            return false;
        v.channels.clear();
        for (auto &data : splitXauChannels(file, *info))
        {
            Channel c;
            c.adpcm = std::move(data);
            v.channels.push_back(std::move(c));
        }
        v.loop = loop;
        v.step = std::min<uint32_t>(static_cast<uint32_t>(info->rate) * 4096u / OutputRate, 0x3fffu);
        v.phase = 0;
        for (auto &c : v.channels)
        {
            // Key on: decode the first block; interpolation starts from silence, as on the SPU2.
            c.prev = 0;
            advance(c, loop);
            c.cur = c.pcm[0];
        }
        v.state = Status::Playing;
        return true;
    }

    bool Engine::advance(Channel &c, bool loop)
    {
        if (++c.index < 28)
            return true;
        if (c.block * 16 + 16 > c.adpcm.size())
            return false;
        // A block flagged "end" is played in full; what follows it depends on the loop flag.
        if (c.block > 0 && (c.adpcm[(c.block - 1) * 16 + 1] & 1u))
        {
            if (!loop)
                return false;
            restart(c);
        }
        int16_t pcm[28];
        decodeAdpcmBlock(c.adpcm.data() + c.block * 16, c.hist1, c.hist2, pcm);
        std::copy(std::begin(pcm), std::end(pcm), c.pcm.begin());
        ++c.block;
        c.index = 0;
        return true;
    }

    bool Engine::playMemory(int handle, std::span<const uint8_t> xau, bool loop)
    {
        std::lock_guard lock(m_mutex);
        if (handle < 0 || handle >= MaxHandles || !m_voices[handle].used)
            return false;
        return start(m_voices[handle], xau, loop);
    }

    bool Engine::playFile(int handle, const std::string &path, bool loop)
    {
        std::vector<uint8_t> data;
        if (!m_loader || !m_loader(path, data)) // load outside the lock: render() keeps running
            return false;
        std::lock_guard lock(m_mutex);
        if (handle < 0 || handle >= MaxHandles || !m_voices[handle].used)
            return false;
        return start(m_voices[handle], data, loop);
    }

    void Engine::stop(int handle)
    {
        std::lock_guard lock(m_mutex);
        if (handle >= 0 && handle < MaxHandles)
        {
            m_voices[handle].state = Status::Stopped;
            m_voices[handle].channels.clear();
        }
    }

    void Engine::pause(int handle)
    {
        std::lock_guard lock(m_mutex);
        if (handle >= 0 && handle < MaxHandles && m_voices[handle].state == Status::Playing)
            m_voices[handle].state = Status::Paused;
    }

    void Engine::resume(int handle)
    {
        std::lock_guard lock(m_mutex);
        if (handle >= 0 && handle < MaxHandles && m_voices[handle].state == Status::Paused)
            m_voices[handle].state = Status::Playing;
    }

    void Engine::setVolume(int handle, uint32_t zenVolume)
    {
        std::lock_guard lock(m_mutex);
        if (handle >= 0 && handle < MaxHandles)
            m_voices[handle].level = volumeLevel(zenVolume);
    }

    void Engine::setMasterVolume(uint32_t zenVolume)
    {
        std::lock_guard lock(m_mutex);
        m_master = volumeLevel(zenVolume);
    }

    Status Engine::status(int handle) const
    {
        std::lock_guard lock(m_mutex);
        return handle >= 0 && handle < MaxHandles ? m_voices[handle].state : Status::Stopped;
    }

    void Engine::pcmRingStart(std::span<const uint8_t> contents, size_t startOffset)
    {
        std::lock_guard lock(m_mutex);
        const size_t chunks = contents.size() / PcmChunkBytes;
        m_ring.assign(contents.begin(), contents.begin() + static_cast<std::ptrdiff_t>(chunks * PcmChunkBytes));
        m_ringFrame = m_ring.empty() ? 0 : (startOffset % m_ring.size()) / 4;
        m_ringUnread = m_ring.size();
        m_ringActive = !m_ring.empty();
    }

    void Engine::pcmRingWrite(size_t offset, std::span<const uint8_t> data)
    {
        std::lock_guard lock(m_mutex);
        if (m_ring.empty())
            return;
        for (size_t i = 0; i < data.size(); ++i)
            m_ring[(offset + i) % m_ring.size()] = data[i];
        m_ringUnread = std::min(m_ring.size(), m_ringUnread + data.size());
    }

    size_t Engine::pcmRingStop()
    {
        std::lock_guard lock(m_mutex);
        m_ringActive = false;
        return m_ring.empty() ? 0 : (m_ringFrame * 4) % m_ring.size();
    }

    size_t Engine::pcmRingPosition() const
    {
        std::lock_guard lock(m_mutex);
        if (m_ring.empty())
            return 0;
        const size_t byte = (m_ringFrame * 4) % m_ring.size();
        return byte - byte % PcmChunkBytes;
    }

    bool Engine::pcmRingActive() const
    {
        std::lock_guard lock(m_mutex);
        return m_ringActive;
    }

    void Engine::setPcmRingGain(uint16_t left, uint16_t right)
    {
        std::lock_guard lock(m_mutex);
        m_ringGainL = left;
        m_ringGainR = right;
    }

    void Engine::render(int16_t *out, size_t frames)
    {
        std::lock_guard lock(m_mutex);
        const int32_t master = int32_t(m_master) << 1;
        const size_t ringFrames = m_ring.size() / 4;
        for (size_t f = 0; f < frames; ++f)
        {
            int32_t ml = 0, mr = 0; // movie sound, outside the game's master volume
            if (m_ringActive && ringFrames && m_ringUnread >= 4)
            {
                const size_t frame = m_ringFrame % ringFrames;
                const uint8_t *chunk = m_ring.data() + (frame / 256) * PcmChunkBytes;
                const size_t j = (frame % 256) * 2;
                const int16_t sl = static_cast<int16_t>(chunk[j] | (chunk[j + 1] << 8));
                const int16_t sr = static_cast<int16_t>(chunk[0x200 + j] | (chunk[0x200 + j + 1] << 8));
                ml = (sl * m_ringGainL) >> 15;
                mr = (sr * m_ringGainR) >> 15;
                m_ringFrame = frame + 1;
                m_ringUnread -= 4;
            }
            int32_t l = 0, r = 0;
            for (Voice &v : m_voices)
            {
                if (v.state != Status::Playing || v.channels.empty())
                    continue;
                const int32_t gain = int32_t(v.level) << 1; // voice volume register = level, read as level*2/0x8000
                bool ended = false;
                for (size_t ci = 0; ci < v.channels.size(); ++ci)
                {
                    Channel &c = v.channels[ci];
                    const int32_t s = c.prev + (((c.cur - c.prev) * static_cast<int32_t>(v.phase)) >> 12);
                    // The driver keys every voice on with ADSR 0x000f/0x1fc0: sustain level 0xF means the decay phase
                    // ends after its first step, and that rate-0 exponential step halves the envelope (0x7fff ->
                    // 0x4000), where it then stays. Measured against the SPU2 path: 0.504.
                    const int32_t g = (((s * kSustainEnvelope) >> 15) * gain) >> 15;
                    if (v.channels.size() == 1)
                    {
                        l += g;
                        r += g;
                    }
                    else if (ci == 0)
                        l += g;
                    else
                        r += g;
                }
                v.phase += v.step;
                while (v.phase >= 0x1000u && !ended)
                {
                    v.phase -= 0x1000u;
                    for (Channel &c : v.channels)
                    {
                        c.prev = c.cur;
                        if (!advance(c, v.loop))
                        {
                            ended = true;
                            break;
                        }
                        c.cur = c.pcm[c.index];
                    }
                }
                if (ended)
                {
                    v.state = Status::Stopped;
                    v.channels.clear();
                }
            }
            out[2 * f] = clamp16(((clamp16(l) * master) >> 15) + ml);
            out[2 * f + 1] = clamp16(((clamp16(r) * master) >> 15) + mr);
        }
    }

    void Engine::saveState(std::vector<uint8_t> &out) const
    {
        std::lock_guard lock(m_mutex);
        ps2x::savestate::Writer w;
        w.u32(1u); // layout version
        w.u32(static_cast<uint32_t>(m_voices.size()));
        for (const Voice &v : m_voices)
        {
            w.pod(v.used);
            w.pod(v.state);
            w.pod(v.loop);
            w.u32(v.step);
            w.u32(v.phase);
            w.pod(v.level);
            w.u32(static_cast<uint32_t>(v.channels.size()));
            for (const Channel &c : v.channels)
            {
                w.blob(c.adpcm);
                w.u64(c.block);
                w.pod(c.hist1);
                w.pod(c.hist2);
                w.pod(c.pcm);
                w.pod(c.index);
                w.pod(c.prev);
                w.pod(c.cur);
            }
        }
        w.pod(m_master);
        out.insert(out.end(), w.data().begin(), w.data().end());
    }

    bool Engine::loadState(const std::vector<uint8_t> &in)
    {
        ps2x::savestate::Reader r(in.data(), in.size());
        if (r.u32() != 1u || r.u32() != MaxHandles)
            return false;
        std::array<Voice, MaxHandles> voices{};
        for (Voice &v : voices)
        {
            r.pod(v.used);
            r.pod(v.state);
            r.pod(v.loop);
            v.step = r.u32();
            v.phase = r.u32();
            r.pod(v.level);
            const uint32_t channels = r.u32();
            if (channels > 16u)
                return false;
            v.channels.resize(channels);
            for (Channel &c : v.channels)
            {
                c.adpcm = r.blob();
                c.block = static_cast<size_t>(r.u64());
                r.pod(c.hist1);
                r.pod(c.hist2);
                r.pod(c.pcm);
                r.pod(c.index);
                r.pod(c.prev);
                r.pod(c.cur);
            }
        }
        const uint16_t master = r.pod<uint16_t>();
        if (r.failed() || r.remaining() != 0)
            return false;
        std::lock_guard lock(m_mutex);
        m_voices = std::move(voices);
        m_master = master;
        m_ring.clear();
        m_ringFrame = m_ringUnread = 0;
        m_ringActive = false;
        return true;
    }
}
