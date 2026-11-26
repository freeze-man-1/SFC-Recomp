// Checks for the native disc file server (overrides/sfc_fs.cpp). Build and run:
//   g++ -std=c++20 -O2 -I overrides tools/native/fs_test.cpp overrides/sfc_fs.cpp overrides/sfc_audio.cpp -o /tmp/fs_test
//   /tmp/fs_test <iso> <extracted disc dir>
// Every file is read through both disc sources and compared with the extracted copy.
#include "sfc_fs.h"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>

using namespace sfc::fs;

namespace
{
    int g_failures = 0;

    void check(bool ok, const std::string &what)
    {
        if (!ok)
        {
            ++g_failures;
            std::printf("FAIL %s\n", what.c_str());
        }
    }

    std::vector<uint8_t> slurp(const std::filesystem::path &p)
    {
        std::ifstream f(p, std::ios::binary);
        return {std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>()};
    }

    // Reads the whole file the way the game does: sector runs of `chunk`, then compares with the host copy.
    void readBack(Server &server, const std::string &path, const std::vector<uint8_t> &expect, uint32_t chunk)
    {
        uint32_t bytes = 0, sectors = 0;
        const int32_t fd = server.open(path, bytes, sectors);
        check(fd > 0, "open " + path);
        if (fd <= 0)
            return;
        check(bytes == expect.size() && sectors == (bytes + kSector - 1) / kSector, "size " + path);
        std::vector<uint8_t> all, part;
        for (uint32_t done = 0; done < sectors; done += chunk)
        {
            const int32_t left = server.read(fd, chunk, part);
            check(left == static_cast<int32_t>(done + chunk > sectors ? done + chunk - sectors : 0), "left " + path);
            all.insert(all.end(), part.begin(), part.end());
        }
        check(all.size() >= expect.size() && std::memcmp(all.data(), expect.data(), expect.size()) == 0, "data " + path);
        check(std::all_of(all.begin() + expect.size(), all.end(), [](uint8_t b) { return b == 0; }), "padding " + path);
        server.close(fd);
    }
}

int main(int argc, char **argv)
{
    if (argc < 3)
    {
        std::printf("usage: %s <iso> <extracted disc dir>\n", argv[0]);
        return 2;
    }
    const std::filesystem::path root = argv[2];
    Server image(Disc::image(argv[1])), dir(Disc::directory(root));
    image.init(4);
    dir.init(4);

    size_t files = 0;
    for (const auto &e : std::filesystem::recursive_directory_iterator(root))
    {
        if (!e.is_regular_file())
            continue;
        std::string rel = "\\" + std::filesystem::relative(e.path(), root).string();
        for (char &c : rel)
            if (c == '/')
                c = '\\';
        if (rel.find("\\mc") == 0)
            continue; // memory card folders beside the disc files
        const std::vector<uint8_t> expect = slurp(e.path());
        if (expect.size() > (64u << 20))
            continue; // movies: covered by the seek test below
        readBack(image, rel, expect, 0x32);
        readBack(dir, rel, expect, 7);
        ++files;
    }

    // Seek: the game seeks with whence 0 in sectors; 1 and 2 are relative to the position and the end.
    uint32_t bytes = 0, sectors = 0;
    const int32_t fd = image.open("\\JAPPACK\\UI\\MAP.STR", bytes, sectors);
    check(fd > 0 && sectors > 2, "open MAP.STR");
    const std::vector<uint8_t> map = slurp(root / "JAPPACK/UI/MAP.STR");
    std::vector<uint8_t> part;
    check(image.seek(fd, 1, 0) == 1, "seek set");
    check(image.read(fd, 1, part) == 0 && std::memcmp(part.data(), map.data() + kSector, kSector) == 0, "read after seek");
    check(image.seek(fd, 0, 1) == 2, "seek cur");
    check(image.seek(fd, 1, 2) == sectors - 1, "seek end");
    check(image.read(fd, 3, part) == 2, "read past end");
    check(image.seek(fd, 0, 0) == 0 && image.read(fd, 1, part) == 0 && std::memcmp(part.data(), map.data(), kSector) == 0, "rewind");
    image.close(fd);

    // Lookups the way the game sends them, plus the slot limit and bad handles.
    check(image.open("\\resource\\font\\japfont.xbf;1", bytes, sectors) > 0, "case and version");
    check(image.open("\\NOPE.BIN", bytes, sectors) == -1, "missing file");
    for (int i = 0; i < 3; ++i)
        image.open("\\DAT\\HIRO.ICO", bytes, sectors);
    check(image.open("\\DAT\\HIRO.ICO", bytes, sectors) == -1 && image.openFiles() == 4, "slot limit");
    image.closeAll();
    check(image.openFiles() == 0 && image.read(1, 1, part) == -1 && image.seek(9, 0, 0) == -1, "bad handles");

    std::printf("%zu files, %d failures\n", files, g_failures);
    return g_failures == 0 ? 0 : 1;
}
