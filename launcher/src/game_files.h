#pragma once
// The player's game files: reading a PS2 DVD image (ISO 9660, 2048-byte sectors), copying its files out, and checking a
// disc folder against the known hashes of SLPM-65967 (data/slpm_65967.sha1).
#include <atomic>
#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace game_files
{
    struct Progress
    {
        std::atomic<uint64_t> done{0};
        std::atomic<uint64_t> total{0};
        std::atomic<bool> cancel{false};
    };

    struct IsoEntry
    {
        std::string path; // "DAT/FOO.BIN" (version suffix ";1" removed)
        uint32_t lba = 0;
        uint64_t size = 0;
    };

    // Lists every file of an ISO 9660 image. False (with error set) when it is not one.
    bool listIso(const std::filesystem::path &iso, std::vector<IsoEntry> &out, std::string &error);
    // Copies every file of the image under dir. Hashes the whole image as it goes (isoSha1).
    bool extractIso(const std::filesystem::path &iso, const std::filesystem::path &dir, Progress &progress,
                    std::string &isoSha1, std::string &error);
    std::string sha1File(const std::filesystem::path &file, Progress *progress = nullptr);

    struct ManifestEntry
    {
        std::string sha1;
        uint64_t size = 0;
        std::string path;
    };
    struct Manifest
    {
        std::string title;   // "# title: ..." line
        std::string isoSha1; // "# iso-sha1: ..." line
        uint64_t isoSize = 0;
        std::vector<ManifestEntry> files;
    };
    // Format: "# key: value" header lines, then "<sha1> <size> <path>" per file.
    bool loadManifest(const std::filesystem::path &file, Manifest &out, std::string &error);

    struct CheckResult
    {
        bool ok = false;
        std::vector<std::string> missing;
        std::vector<std::string> wrong;
    };
    // Every manifest file must be in dir with its size and hash; extra files (memory cards, translations) are fine.
    CheckResult checkFolder(const std::filesystem::path &dir, const Manifest &m, Progress &progress);
    // The quick check used at start-up: every file present with its size.
    bool quickCheck(const std::filesystem::path &dir, const Manifest &m);
}
