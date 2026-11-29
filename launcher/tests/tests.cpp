// Tests for the launcher's file handling and the shared settings file. They use only made-up data (a tiny synthetic
// ISO 9660 image), so they run in CI without any game files.
#include "game_files.h"
#include "runtime/ps2_settings.h"
#include "sha1.h"

#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

namespace fs = std::filesystem;

static int g_failures = 0;
#define CHECK(cond)                                                                \
    do                                                                             \
    {                                                                              \
        if (!(cond))                                                               \
        {                                                                          \
            std::fprintf(stderr, "%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #cond); \
            ++g_failures;                                                          \
        }                                                                          \
    } while (0)

static std::string sha1Of(const std::string &s)
{
    Sha1 h;
    h.update(s.data(), s.size());
    return h.hex();
}

static void put32(std::vector<uint8_t> &img, size_t at, uint32_t v)
{
    for (int i = 0; i < 4; ++i)
        img[at + i] = static_cast<uint8_t>(v >> (8 * i)); // little-endian half of the both-endian fields
}

static void dirRecord(std::vector<uint8_t> &img, size_t &at, uint32_t lba, uint32_t size, bool dir, const std::string &name)
{
    const uint8_t len = static_cast<uint8_t>(33 + name.size() + ((name.size() % 2) == 0 ? 1 : 0));
    img[at] = len;
    put32(img, at + 2, lba);
    put32(img, at + 10, size);
    img[at + 25] = dir ? 2 : 0;
    img[at + 32] = static_cast<uint8_t>(name.size());
    std::memcpy(img.data() + at + 33, name.data(), name.size());
    at += len;
}

// Sectors: 16 PVD, 18 root dir, 19 DAT dir, 20 SYSTEM.CNF, 21-22 DAT/BIG.BIN (3000 bytes).
static std::vector<uint8_t> makeIso(const std::string &cnf, const std::string &big)
{
    std::vector<uint8_t> img(23 * 2048, 0);
    img[16 * 2048] = 1;
    std::memcpy(img.data() + 16 * 2048 + 1, "CD001", 5);
    size_t at = 16 * 2048 + 156;
    dirRecord(img, at, 18, 2048, true, std::string(1, '\0'));
    at = 18 * 2048;
    dirRecord(img, at, 18, 2048, true, std::string(1, '\0'));
    dirRecord(img, at, 18, 2048, true, std::string(1, '\1'));
    dirRecord(img, at, 19, 2048, true, "DAT");
    dirRecord(img, at, 20, static_cast<uint32_t>(cnf.size()), false, "SYSTEM.CNF;1");
    at = 19 * 2048;
    dirRecord(img, at, 19, 2048, true, std::string(1, '\0'));
    dirRecord(img, at, 18, 2048, true, std::string(1, '\1'));
    dirRecord(img, at, 21, static_cast<uint32_t>(big.size()), false, "BIG.BIN;1");
    std::memcpy(img.data() + 20 * 2048, cnf.data(), cnf.size());
    std::memcpy(img.data() + 21 * 2048, big.data(), big.size());
    return img;
}

int main()
{
    // SHA-1 test vectors (FIPS 180-2).
    CHECK(sha1Of("") == "da39a3ee5e6b4b0d3255bfef95601890afd80709");
    CHECK(sha1Of("abc") == "a9993e364706816aba3e25717850c26c9cd0d89d");
    CHECK(sha1Of("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq") == "84983e441c3bd26ebaae4aa1f95129e5e54670f1");
    CHECK(sha1Of(std::string(1000000, 'a')) == "34aa973cd4c4daa4f61eeb2bdbad27316534016f");

    const fs::path tmp = fs::temp_directory_path() / "sfc_launcher_tests";
    fs::remove_all(tmp);
    fs::create_directories(tmp);

    // Settings: round trip, typed getters, sections, environment.
    {
        ps2x::settings::Settings s;
        s.set("display.mode", "borderless");
        s.setInt("display.window_width", 1440);
        s.setBool("display.vsync", false);
        s.setFloat("audio.gain", 0.5f);
        s.set("keys.cross", "Left Shift");
        s.set("game.disc_dir", "/home/someone/ゲーム/disc");
        CHECK(s.save(tmp / "settings.ini"));
        ps2x::settings::Settings r;
        CHECK(r.load(tmp / "settings.ini"));
        CHECK(r.get("display.mode") == "borderless");
        CHECK(r.getInt("display.window_width", 0) == 1440);
        CHECK(!r.getBool("display.vsync", true));
        CHECK(r.getFloat("audio.gain", 0.0f) == 0.5f);
        CHECK(r.get("keys.cross") == "Left Shift");
        CHECK(r.get("game.disc_dir") == "/home/someone/ゲーム/disc");
        CHECK(r.getInt("missing.key", 7) == 7);
        r.eraseSection("keys");
        CHECK(!r.has("keys.cross"));
        CHECK(ps2x::settings::pathToUtf8(ps2x::settings::pathFromUtf8("a/ゲーム")) == "a/ゲーム");

        ps2x::settings::setEnv("PS2X_GS_SCALE", "3");
        ps2x::settings::Settings e;
        e.setInt("display.render_scale", 2);
        e.set("game.language", "en");
        ps2x::settings::applyToEnvironment(e);
        CHECK(std::string(std::getenv("PS2X_GS_SCALE")) == "3"); // an explicit variable wins
        CHECK(std::string(std::getenv("PS2X_LANG")) == "en");

        fs::create_directories(tmp / "lang" / "de" / "build");
        std::ofstream(tmp / "lang" / "de" / "language.ini") << "name = Deutsch\n";
        fs::create_directories(tmp / "lang" / "fr"); // no build: not offered
        const auto langs = ps2x::settings::availableLanguages(tmp / "lang");
        CHECK(langs.size() == 2 && langs[0].code == "ja" && langs[1].code == "de" && langs[1].name == "Deutsch");
    }

    // ISO listing, extraction and checking.
    {
        const std::string cnf = "BOOT2 = cdrom0:\\SLPM_000.00;1\r\n";
        std::string big(3000, '\0');
        for (size_t i = 0; i < big.size(); ++i)
            big[i] = static_cast<char>(i * 7);
        const auto img = makeIso(cnf, big);
        {
            std::ofstream(tmp / "disc.iso", std::ios::binary).write(reinterpret_cast<const char *>(img.data()), static_cast<std::streamsize>(img.size()));
        }
        std::vector<game_files::IsoEntry> entries;
        std::string error;
        CHECK(game_files::listIso(tmp / "disc.iso", entries, error));
        CHECK(entries.size() == 2);

        game_files::Progress p;
        std::string isoSha;
        CHECK(game_files::extractIso(tmp / "disc.iso", tmp / "out", p, isoSha, error));
        CHECK(isoSha == sha1Of(std::string(img.begin(), img.end())));
        CHECK(game_files::sha1File(tmp / "out" / "SYSTEM.CNF") == sha1Of(cnf));
        CHECK(game_files::sha1File(tmp / "out" / "DAT" / "BIG.BIN") == sha1Of(big));

        std::ofstream(tmp / "m.sha1") << "# title: test disc\n# iso-sha1: " << isoSha << "\n"
                                       << sha1Of(big) << " 3000 DAT/BIG.BIN\n"
                                       << sha1Of(cnf) << " " << cnf.size() << " SYSTEM.CNF\n";
        game_files::Manifest m;
        CHECK(game_files::loadManifest(tmp / "m.sha1", m, error));
        CHECK(m.files.size() == 2 && m.title == "test disc" && m.isoSha1 == isoSha);
        game_files::Progress q;
        CHECK(game_files::checkFolder(tmp / "out", m, q).ok);
        CHECK(game_files::quickCheck(tmp / "out", m));
        {
            std::fstream f(tmp / "out" / "DAT" / "BIG.BIN", std::ios::in | std::ios::out | std::ios::binary);
            f.seekp(100);
            f.put('x');
        }
        game_files::Progress r;
        const auto bad = game_files::checkFolder(tmp / "out", m, r);
        CHECK(!bad.ok && bad.wrong.size() == 1 && bad.wrong[0] == "DAT/BIG.BIN");
        fs::remove(tmp / "out" / "SYSTEM.CNF");
        CHECK(!game_files::quickCheck(tmp / "out", m));

        std::ofstream(tmp / "not.iso") << "hello";
        CHECK(!game_files::listIso(tmp / "not.iso", entries, error));
    }

    fs::remove_all(tmp);
    if (g_failures == 0)
        std::printf("launcher tests passed\n");
    return g_failures == 0 ? 0 : 1;
}
