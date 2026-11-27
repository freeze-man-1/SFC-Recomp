#pragma once
// Native disc file server: what RTFSSIOP.IRX (RenderWare's IOP file system, "rtfsiop") does for the game, on the host.
// Plain C++ with no PS2 types; sfc_fs_bind.cpp connects it to the game's RPC calls. Contract: docs/native-fs-contract.md.
#include <cstdint>
#include <filesystem>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

namespace sfc::audio
{
    class IsoReader;
}

namespace sfc::fs
{
    constexpr uint32_t kSector = 2048u;

    // Where the files come from: the disc image, or a directory holding the extracted disc.
    class Disc
    {
    public:
        struct File
        {
            uint32_t size = 0;         // bytes
            uint32_t lbn = 0;          // first sector on the image
            std::filesystem::path host; // extracted file
        };

        static std::unique_ptr<Disc> image(std::string isoPath);
        static std::unique_ptr<Disc> directory(std::filesystem::path root);
        // Files under `top` (same layout as the disc) are served in place of the disc's; everything else comes from
        // `base`. Used for language packs: lang/<code>/build holds the changed archives and font.
        static std::unique_ptr<Disc> layered(std::filesystem::path top, std::unique_ptr<Disc> base);
        virtual ~Disc() = default;

        // path: "\DAT\HIRO.ICO" (";1" optional, any case).
        [[nodiscard]] virtual bool find(const std::string &path, File &out) const = 0;
        // Sectors [first, first + count) of the file into out (count * kSector bytes). Past the file's data the
        // bytes are zero.
        virtual bool readSectors(const File &file, uint32_t first, uint32_t count, uint8_t *out) const = 0;
    };

    // RTFSSIOP's file table and file positions. Positions and lengths are in sectors, as on the wire.
    class Server
    {
    public:
        explicit Server(std::unique_ptr<Disc> disc);

        void init(uint32_t maxFiles);
        // Returns the handle (from 1), or -1 when the file is missing or every slot is in use.
        int32_t open(const std::string &path, uint32_t &sizeBytes, uint32_t &sizeSectors);
        void close(int32_t fd);
        void closeAll();
        // whence 0: from the start, 1: from the position, 2: back from the end. Returns the new position, or -1.
        int64_t seek(int32_t fd, int32_t offset, int32_t whence);
        // Reads `sectors` from the position into out (resized to sectors * kSector, zero past the end of the file)
        // and advances the position. Returns the number of sectors that lay past the end, or -1 for a bad handle.
        int32_t read(int32_t fd, uint32_t sectors, std::vector<uint8_t> &out);
        [[nodiscard]] size_t openFiles() const;

        // Save states: the file table by path and position (appended to / read from a byte buffer). A load opens
        // each file again by name, so it also works after the language pack changed. False when a file is missing.
        void saveState(std::vector<uint8_t> &out) const;
        [[nodiscard]] bool loadState(const std::vector<uint8_t> &in);

    private:
        struct Slot
        {
            bool used = false;
            Disc::File file;
            uint32_t sectors = 0;  // file length in sectors
            uint32_t position = 0; // next sector to read
            std::string path;      // as the game opened it
        };
        Slot *slot(int32_t fd);

        std::unique_ptr<Disc> m_disc;
        mutable std::mutex m_mutex;
        std::vector<Slot> m_slots;
    };
}
