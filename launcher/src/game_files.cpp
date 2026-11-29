#include "game_files.h"
#include "sha1.h"

#include <algorithm>
#include <cstring>
#include <fstream>
#include <functional>
#include <memory>
#include <sstream>

namespace game_files
{
    namespace
    {
        constexpr uint64_t kSector = 2048;

        uint32_t le32(const uint8_t *p) { return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24); }

        bool readAt(std::ifstream &in, uint64_t offset, void *dst, size_t size)
        {
            in.clear();
            in.seekg(static_cast<std::streamoff>(offset));
            in.read(static_cast<char *>(dst), static_cast<std::streamsize>(size));
            return static_cast<size_t>(in.gcount()) == size;
        }

        bool walk(std::ifstream &in, uint32_t lba, uint32_t size, const std::string &prefix, int depth,
                  std::vector<IsoEntry> &out, std::string &error)
        {
            if (depth > 16)
            {
                error = "directory tree too deep";
                return false;
            }
            std::vector<uint8_t> data(size);
            if (!readAt(in, lba * kSector, data.data(), size))
            {
                error = "truncated image (directory at sector " + std::to_string(lba) + ")";
                return false;
            }
            for (uint32_t pos = 0; pos < size;)
            {
                const uint8_t len = data[pos];
                if (len == 0)
                {
                    pos = static_cast<uint32_t>((pos / kSector + 1) * kSector); // records never cross a sector
                    continue;
                }
                if (pos + len > size || len < 34)
                    break;
                const uint8_t *r = data.data() + pos;
                const uint32_t childLba = le32(r + 2);
                const uint32_t childSize = le32(r + 10);
                const bool isDir = (r[25] & 2) != 0;
                const uint8_t nameLen = r[32];
                std::string name(reinterpret_cast<const char *>(r + 33), nameLen);
                pos += len;
                if (nameLen == 1 && (name[0] == 0 || name[0] == 1))
                    continue; // "." and ".."
                if (const auto semi = name.find(';'); semi != std::string::npos)
                    name.resize(semi);
                if (!name.empty() && name.back() == '.')
                    name.pop_back();
                if (name.empty() || name.find('/') != std::string::npos || name.find('\\') != std::string::npos || name == "..")
                {
                    error = "unexpected file name in image";
                    return false;
                }
                const std::string path = prefix.empty() ? name : prefix + "/" + name;
                if (isDir)
                {
                    if (!walk(in, childLba, childSize, path, depth + 1, out, error))
                        return false;
                }
                else
                    out.push_back({path, childLba, childSize});
            }
            return true;
        }
    }

    bool listIso(const std::filesystem::path &iso, std::vector<IsoEntry> &out, std::string &error)
    {
        std::ifstream in(iso, std::ios::binary);
        if (!in)
        {
            error = "cannot open " + iso.filename().string();
            return false;
        }
        uint8_t pvd[kSector];
        if (!readAt(in, 16 * kSector, pvd, sizeof(pvd)) || pvd[0] != 1 || std::memcmp(pvd + 1, "CD001", 5) != 0)
        {
            error = "not an ISO 9660 disc image (2048-byte sectors). BIN/CUE and compressed images (CSO, CHD) are not "
                    "supported: convert to .iso first.";
            return false;
        }
        const uint8_t *root = pvd + 156;
        out.clear();
        return walk(in, le32(root + 2), le32(root + 10), "", 0, out, error);
    }

    bool extractIso(const std::filesystem::path &iso, const std::filesystem::path &dir, Progress &progress,
                    std::string &isoSha1, std::string &error)
    {
        std::vector<IsoEntry> files;
        if (!listIso(iso, files, error))
            return false;
        std::error_code ec;
        const uint64_t imageSize = std::filesystem::file_size(iso, ec);
        if (ec)
        {
            error = ec.message();
            return false;
        }
        std::sort(files.begin(), files.end(), [](const IsoEntry &a, const IsoEntry &b) { return a.lba < b.lba; });
        for (const IsoEntry &f : files)
            if (f.lba * kSector + f.size > imageSize)
            {
                error = "the image is cut short (" + f.path + " runs past its end)";
                return false;
            }

        std::filesystem::create_directories(dir, ec);
        std::ifstream in(iso, std::ios::binary);
        progress.total = imageSize;
        progress.done = 0;
        Sha1 hash;
        constexpr size_t kChunk = 4u << 20;
        std::vector<char> buf(kChunk);
        // One pass over the image: hash everything and write each file's bytes as its extent goes by.
        size_t next = 0;                // first file not finished
        std::vector<std::unique_ptr<std::ofstream>> open(files.size());
        for (uint64_t pos = 0; pos < imageSize;)
        {
            if (progress.cancel)
            {
                error = "cancelled";
                return false;
            }
            const size_t n = static_cast<size_t>(std::min<uint64_t>(kChunk, imageSize - pos));
            in.read(buf.data(), static_cast<std::streamsize>(n));
            if (static_cast<size_t>(in.gcount()) != n)
            {
                error = "read error";
                return false;
            }
            hash.update(buf.data(), n);
            const uint64_t end = pos + n;
            for (size_t i = next; i < files.size() && files[i].lba * kSector < end; ++i)
            {
                const IsoEntry &f = files[i];
                const uint64_t fs = f.lba * kSector, fe = fs + f.size;
                if (!open[i])
                {
                    const std::filesystem::path out = dir / std::filesystem::path(std::u8string(f.path.begin(), f.path.end()));
                    std::filesystem::create_directories(out.parent_path(), ec);
                    open[i] = std::make_unique<std::ofstream>(out, std::ios::binary | std::ios::trunc);
                    if (!*open[i])
                    {
                        error = "cannot write " + out.string();
                        return false;
                    }
                }
                const uint64_t a = std::max(fs, pos), b = std::min(fe, end);
                if (b > a)
                    open[i]->write(buf.data() + (a - pos), static_cast<std::streamsize>(b - a));
                if (fe <= end)
                {
                    open[i]->close();
                    open[i].reset();
                    if (i == next)
                        ++next;
                }
            }
            while (next < files.size() && files[next].lba * kSector + files[next].size <= end && !open[next])
                ++next;
            pos = end;
            progress.done = pos;
        }
        isoSha1 = hash.hex();
        return true;
    }

    std::string sha1File(const std::filesystem::path &file, Progress *progress)
    {
        std::ifstream in(file, std::ios::binary);
        if (!in)
            return {};
        Sha1 hash;
        std::vector<char> buf(4u << 20);
        while (in)
        {
            if (progress && progress->cancel)
                return {};
            in.read(buf.data(), static_cast<std::streamsize>(buf.size()));
            const auto n = in.gcount();
            if (n <= 0)
                break;
            hash.update(buf.data(), static_cast<size_t>(n));
            if (progress)
                progress->done += static_cast<uint64_t>(n);
        }
        return hash.hex();
    }

    bool loadManifest(const std::filesystem::path &file, Manifest &out, std::string &error)
    {
        std::ifstream in(file);
        if (!in)
        {
            error = "missing " + file.string();
            return false;
        }
        out = {};
        for (std::string line; std::getline(in, line);)
        {
            if (!line.empty() && line.back() == '\r')
                line.pop_back();
            if (line.empty())
                continue;
            if (line[0] == '#')
            {
                const auto colon = line.find(':');
                if (colon == std::string::npos)
                    continue;
                std::string key = line.substr(1, colon - 1), value = line.substr(colon + 1);
                key.erase(0, key.find_first_not_of(' '));
                value.erase(0, value.find_first_not_of(' '));
                if (key == "title")
                    out.title = value;
                else if (key == "iso-sha1")
                    out.isoSha1 = value;
                else if (key == "iso-size")
                    out.isoSize = std::stoull(value);
                continue;
            }
            std::istringstream fields(line);
            ManifestEntry e;
            if (!(fields >> e.sha1 >> e.size) || e.sha1.size() != 40)
            {
                error = "bad line in " + file.filename().string() + ": " + line;
                return false;
            }
            std::getline(fields >> std::ws, e.path);
            out.files.push_back(e);
        }
        if (out.files.empty())
        {
            error = file.filename().string() + " lists no files";
            return false;
        }
        return true;
    }

    CheckResult checkFolder(const std::filesystem::path &dir, const Manifest &m, Progress &progress)
    {
        CheckResult r;
        uint64_t total = 0;
        for (const ManifestEntry &e : m.files)
            total += e.size;
        progress.total = total;
        progress.done = 0;
        for (const ManifestEntry &e : m.files)
        {
            if (progress.cancel)
                return r;
            const std::filesystem::path p = dir / std::filesystem::path(std::u8string(e.path.begin(), e.path.end()));
            std::error_code ec;
            const uint64_t size = std::filesystem::file_size(p, ec);
            if (ec)
            {
                r.missing.push_back(e.path);
                progress.done += e.size;
                continue;
            }
            if (size != e.size)
            {
                r.wrong.push_back(e.path);
                progress.done += e.size;
                continue;
            }
            if (sha1File(p, &progress) != e.sha1)
                r.wrong.push_back(e.path);
        }
        r.ok = !progress.cancel && r.missing.empty() && r.wrong.empty();
        return r;
    }

    bool quickCheck(const std::filesystem::path &dir, const Manifest &m)
    {
        for (const ManifestEntry &e : m.files)
        {
            std::error_code ec;
            const std::filesystem::path p = dir / std::filesystem::path(std::u8string(e.path.begin(), e.path.end()));
            if (std::filesystem::file_size(p, ec) != e.size || ec)
                return false;
        }
        return true;
    }
}
