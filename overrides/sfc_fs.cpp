#include "sfc_fs.h"
#include "sfc_audio.h"
#include "runtime/ps2_savestate.h"

#include <algorithm>
#include <cctype>
#include <cstring>
#include <fstream>

namespace sfc::fs
{
    namespace
    {
        uint32_t sectorsFor(uint32_t bytes) { return (bytes + kSector - 1u) / kSector; }

        class ImageDisc final : public Disc
        {
        public:
            explicit ImageDisc(std::string path) : m_iso(std::make_unique<audio::IsoReader>(std::move(path))) {}

            bool find(const std::string &path, File &out) const override
            {
                out = File{};
                return m_iso->locate(path, out.lbn, out.size);
            }

            bool readSectors(const File &file, uint32_t first, uint32_t count, uint8_t *out) const override
            {
                std::memset(out, 0, static_cast<size_t>(count) * kSector);
                const uint32_t total = sectorsFor(file.size);
                if (first >= total)
                    return true;
                const uint32_t n = std::min(count, total - first);
                std::vector<uint8_t> data;
                if (!m_iso->readSectors(file.lbn + first, n * kSector, data))
                    return false;
                std::memcpy(out, data.data(), data.size());
                return true;
            }

        private:
            std::unique_ptr<audio::IsoReader> m_iso;
        };

        class DirectoryDisc final : public Disc
        {
        public:
            explicit DirectoryDisc(std::filesystem::path root) : m_root(std::move(root)) {}

            bool find(const std::string &path, File &out) const override
            {
                std::string rel = path;
                if (const auto semi = rel.find(';'); semi != std::string::npos)
                    rel.resize(semi);
                std::replace(rel.begin(), rel.end(), '\\', '/');
                rel.erase(0, rel.find_first_not_of('/'));
                std::string upper = rel;
                for (char &c : upper)
                    c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
                for (const std::string &candidate : {upper, rel})
                {
                    std::error_code ec;
                    const std::filesystem::path p = m_root / candidate;
                    if (std::filesystem::is_regular_file(p, ec))
                    {
                        out = File{};
                        out.size = static_cast<uint32_t>(std::filesystem::file_size(p, ec));
                        out.host = p;
                        return !ec;
                    }
                }
                return false;
            }

            bool readSectors(const File &file, uint32_t first, uint32_t count, uint8_t *out) const override
            {
                std::memset(out, 0, static_cast<size_t>(count) * kSector);
                const uint64_t offset = static_cast<uint64_t>(first) * kSector;
                if (offset >= file.size)
                    return true;
                std::ifstream f(file.host, std::ios::binary);
                if (!f)
                    return false;
                f.seekg(static_cast<std::streamoff>(offset));
                const uint64_t want = std::min<uint64_t>(static_cast<uint64_t>(count) * kSector, file.size - offset);
                f.read(reinterpret_cast<char *>(out), static_cast<std::streamsize>(want));
                return static_cast<uint64_t>(f.gcount()) == want;
            }

        private:
            std::filesystem::path m_root;
        };

        class LayeredDisc final : public Disc
        {
        public:
            LayeredDisc(std::filesystem::path top, std::unique_ptr<Disc> base)
                : m_top(std::move(top)), m_base(std::move(base))
            {
            }

            bool find(const std::string &path, File &out) const override
            {
                return m_top.find(path, out) || m_base->find(path, out);
            }

            bool readSectors(const File &file, uint32_t first, uint32_t count, uint8_t *out) const override
            {
                // A file with a host path is read from that path, whichever layer found it.
                return file.host.empty() ? m_base->readSectors(file, first, count, out)
                                         : m_top.readSectors(file, first, count, out);
            }

        private:
            DirectoryDisc m_top;
            std::unique_ptr<Disc> m_base;
        };
    }

    std::unique_ptr<Disc> Disc::image(std::string isoPath) { return std::make_unique<ImageDisc>(std::move(isoPath)); }

    std::unique_ptr<Disc> Disc::directory(std::filesystem::path root)
    {
        return std::make_unique<DirectoryDisc>(std::move(root));
    }

    std::unique_ptr<Disc> Disc::layered(std::filesystem::path top, std::unique_ptr<Disc> base)
    {
        return std::make_unique<LayeredDisc>(std::move(top), std::move(base));
    }

    Server::Server(std::unique_ptr<Disc> disc) : m_disc(std::move(disc)) {}

    void Server::init(uint32_t maxFiles)
    {
        std::lock_guard lock(m_mutex);
        m_slots.assign(maxFiles, Slot{});
    }

    Server::Slot *Server::slot(int32_t fd)
    {
        if (fd < 1 || static_cast<size_t>(fd) > m_slots.size() || !m_slots[fd - 1].used)
            return nullptr;
        return &m_slots[fd - 1];
    }

    int32_t Server::open(const std::string &path, uint32_t &sizeBytes, uint32_t &sizeSectors)
    {
        std::lock_guard lock(m_mutex);
        const auto free = std::find_if(m_slots.begin(), m_slots.end(), [](const Slot &s) { return !s.used; });
        Disc::File file;
        if (free == m_slots.end() || path.size() >= 0x200u || !m_disc || !m_disc->find(path, file))
            return -1;
        *free = Slot{true, file, sectorsFor(file.size), 0u, path};
        sizeBytes = file.size;
        sizeSectors = free->sectors;
        return static_cast<int32_t>(free - m_slots.begin()) + 1;
    }

    void Server::close(int32_t fd)
    {
        std::lock_guard lock(m_mutex);
        if (Slot *s = slot(fd))
            *s = Slot{};
    }

    void Server::closeAll()
    {
        std::lock_guard lock(m_mutex);
        std::fill(m_slots.begin(), m_slots.end(), Slot{});
    }

    int64_t Server::seek(int32_t fd, int32_t offset, int32_t whence)
    {
        std::lock_guard lock(m_mutex);
        Slot *s = slot(fd);
        if (!s)
            return -1;
        int64_t target = offset;
        if (whence == 1)
            target = static_cast<int64_t>(s->position) + offset;
        else if (whence == 2)
            target = static_cast<int64_t>(s->sectors) - offset;
        s->position = static_cast<uint32_t>(std::clamp<int64_t>(target, 0, s->sectors));
        return s->position;
    }

    int32_t Server::read(int32_t fd, uint32_t sectors, std::vector<uint8_t> &out)
    {
        std::lock_guard lock(m_mutex);
        Slot *s = slot(fd);
        if (!s)
            return -1;
        out.assign(static_cast<size_t>(sectors) * kSector, 0u);
        const uint32_t available = s->sectors - std::min(s->position, s->sectors);
        const uint32_t n = std::min(sectors, available);
        if (n != 0u && !m_disc->readSectors(s->file, s->position, n, out.data()))
            return -1;
        s->position += n;
        return static_cast<int32_t>(sectors - n);
    }

    size_t Server::openFiles() const
    {
        std::lock_guard lock(m_mutex);
        return static_cast<size_t>(std::count_if(m_slots.begin(), m_slots.end(), [](const Slot &s) { return s.used; }));
    }

    void Server::saveState(std::vector<uint8_t> &out) const
    {
        std::lock_guard lock(m_mutex);
        ps2x::savestate::Writer w;
        w.u32(static_cast<uint32_t>(m_slots.size()));
        for (const Slot &s : m_slots)
        {
            w.pod(s.used);
            w.str(s.used ? s.path : std::string());
            w.u32(s.position);
        }
        out.insert(out.end(), w.data().begin(), w.data().end());
    }

    bool Server::loadState(const std::vector<uint8_t> &in)
    {
        ps2x::savestate::Reader r(in.data(), in.size());
        const uint32_t count = r.u32();
        if (count > 4096u)
            return false;
        std::vector<Slot> slots(count);
        for (Slot &s : slots)
        {
            const bool used = r.pod<bool>();
            const std::string path = r.str();
            const uint32_t position = r.u32();
            if (r.failed())
                return false;
            if (!used)
                continue;
            Disc::File file;
            if (!m_disc || !m_disc->find(path, file))
                return false;
            s = Slot{true, file, sectorsFor(file.size), std::min(position, sectorsFor(file.size)), path};
        }
        if (r.failed() || r.remaining() != 0)
            return false;
        std::lock_guard lock(m_mutex);
        m_slots = std::move(slots);
        return true;
    }
}
