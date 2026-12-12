// Native disc file system: the game's RenderWare file calls (SIF RPC server 0x00525446) are answered on the host by
// sfc::fs::Server (sfc_fs.h), so RTFSSIOP.IRX is never loaded onto the IOP. The EE-side client (0x213fa0-0x215270)
// stays as it is; only the server behind the RPC changes. Contract: docs/native-fs-contract.md.
#include "runtime/ps2_subtitles.h"
#include "sfc_fs.h"
#include "ps2_runtime.h"
#include "ps2_runtime_macros.h"
#include "runtime/ps2_memory.h"
#include "runtime/ps2_savestate.h"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

namespace
{
    constexpr uint32_t kRtfsSid = 0x00525446u;
    constexpr uint32_t kCmdDone = 4u; // IOP -> EE: a read or seek finished (EE handler 0x215140)
    constexpr uint32_t kDeviceCdrom = 2u;

    enum Rpc : uint32_t
    {
        Init = 1,
        Open = 3,
        Close = 4,
        Read = 5,
        Seek = 6,
        SetDevice = 7,
        SetAsync = 8,
        HddName = 9,
        HddId = 10,
        HddPassword = 11,
        HddSetup = 12,
        Shutdown = 13,
    };

    std::unique_ptr<sfc::fs::Server> g_server;
    uint32_t g_device = 0u;
    bool g_trace = false;

    bool guestRange(uint32_t addr, size_t size) { return size <= PS2_RAM_SIZE && (addr & (PS2_RAM_SIZE - 1u)) <= PS2_RAM_SIZE - size; }

    uint32_t word(uint8_t *rdram, const ps2x::iop::RpcRequest &r, uint32_t index)
    {
        uint32_t v = 0;
        if (r.send.address != 0u && r.send.size >= (index + 1u) * 4u && guestRange(r.send.address + index * 4u, 4))
            std::memcpy(&v, getMemPtr(rdram, r.send.address + index * 4u), 4);
        return v;
    }

    void reply(uint8_t *rdram, const ps2x::iop::RpcRequest &r, std::initializer_list<uint32_t> words)
    {
        if (r.receive.address == 0u || r.receive.size == 0u || !guestRange(r.receive.address, r.receive.size))
            return;
        std::vector<uint8_t> out(r.receive.size, 0u);
        std::memcpy(out.data(), words.begin(), std::min<size_t>(out.size(), words.size() * 4u));
        std::memcpy(getMemPtr(rdram, r.receive.address), out.data(), out.size());
    }

    // What RTFSSIOP's sceSifSendCmd(4, ...) carries: the slot (handle - 1) in the low byte of the header's opt word,
    // and a value above it (sectors left unread, or the new position) that the EE handler ignores.
    void sendDone(PS2Runtime &runtime, int32_t fd, uint32_t value)
    {
        std::array<uint32_t, 4> packet{0x10u, 0u, kCmdDone, (static_cast<uint32_t>(fd - 1) & 0xFFu) | (value << 8)};
        if (!runtime.sendSifCommandToEe(kCmdDone, packet.data(), sizeof(packet)))
            std::cerr << "[sfc-fs] completion for handle " << fd << " not delivered" << std::endl;
    }

    void logOnce(uint32_t rpc)
    {
        static uint32_t seen = 0u;
        if (rpc < 32u && (seen & (1u << rpc)) == 0u)
        {
            seen |= 1u << rpc;
            std::cerr << "[sfc-fs] rpc " << rpc << " ignored (not used by this game)" << std::endl;
        }
    }

    ps2x::iop::RpcResult serve(PS2Runtime &runtime, uint8_t *rdram, const ps2x::iop::RpcRequest &r)
    {
        ps2x::iop::RpcResult result{};
        result.handled = true;
        result.resultAddress = r.receive.address;
        switch (r.function)
        {
        case Init: // {max files, extra files, buffer sectors, ?, cmd handler flag, device}
            g_server->init(word(rdram, r, 0) + word(rdram, r, 1));
            g_device = word(rdram, r, 5);
            reply(rdram, r, {1u}); // nonzero: initialised (RTFSSIOP returns a pointer to its name)
            break;
        case SetDevice:
            g_device = word(rdram, r, 0);
            if (g_device != kDeviceCdrom)
                std::cerr << "[sfc-fs] device type " << g_device << " requested; files still come from the disc" << std::endl;
            break;
        case Open:
        {
            std::string path;
            if (r.send.address != 0u && guestRange(r.send.address, r.send.size))
            {
                const char *p = reinterpret_cast<const char *>(getMemPtr(rdram, r.send.address));
                path.assign(p, strnlen(p, r.send.size));
            }
            uint32_t bytes = 0, sectors = 0;
            const int32_t fd = g_server->open(path, bytes, sectors);
            if (fd >= 0)
                ps2x::subtitles::noteFileOpened(path);
            if (fd < 0)
                std::cerr << "[sfc-fs] open failed: " << path << std::endl;
            else if (g_trace)
                std::cerr << "[sfc-fs] open " << path << " -> " << fd << " (" << bytes << " bytes)" << std::endl;
            reply(rdram, r, {static_cast<uint32_t>(fd), bytes, sectors});
            break;
        }
        case Close:
            g_server->close(static_cast<int32_t>(word(rdram, r, 0)));
            break;
        case Read: // {handle, sectors, EE address}; the data and the completion arrive before the EE waits for them
        {
            const auto fd = static_cast<int32_t>(word(rdram, r, 0));
            const uint32_t sectors = word(rdram, r, 1), dest = word(rdram, r, 2);
            std::vector<uint8_t> data;
            const int32_t left = g_server->read(fd, sectors, data);
            if (left < 0)
                std::cerr << "[sfc-fs] read on bad handle " << fd << std::endl;
            else if (guestRange(dest, data.size()))
                std::memcpy(getMemPtr(rdram, dest), data.data(), data.size());
            else
                std::cerr << "[sfc-fs] read to bad address 0x" << std::hex << dest << std::dec << std::endl;
            if (g_trace)
                std::cerr << "[sfc-fs] read " << fd << " x" << sectors << " -> 0x" << std::hex << dest << std::dec
                          << (left > 0 ? " (past end)" : "") << std::endl;
            reply(rdram, r, {1u});
            sendDone(runtime, fd, left < 0 ? sectors : static_cast<uint32_t>(left));
            break;
        }
        case Seek: // {handle, sector, whence}
        {
            const auto fd = static_cast<int32_t>(word(rdram, r, 0));
            const int64_t pos = g_server->seek(fd, static_cast<int32_t>(word(rdram, r, 1)), static_cast<int32_t>(word(rdram, r, 2)));
            reply(rdram, r, {1u});
            sendDone(runtime, fd, pos < 0 ? 0u : static_cast<uint32_t>(pos));
            break;
        }
        case Shutdown:
            g_server->closeAll();
            break;
        case SetAsync: // reads complete at once, so streaming mode changes nothing
        case HddName:
        case HddId:
        case HddPassword:
        case HddSetup:
        default:
            // RTFSSIOP answers these with its reply buffer as it was, so the EE's buffer stays as it is too.
            logOnce(r.function);
            break;
        }
        return result;
    }
}

namespace
{
    std::string trim(std::string s)
    {
        const auto b = s.find_first_not_of(" \t\r\n");
        const auto e = s.find_last_not_of(" \t\r\n");
        return b == std::string::npos ? std::string{} : s.substr(b, e - b + 1);
    }

    // The language to show: PS2X_LANG, else `language = <code>` in <lang dir>/settings.ini, else Japanese ("ja",
    // the disc as it is). The lang dir is PS2X_LANG_DIR, else "lang" next to the disc folder or image.
    std::filesystem::path languagePack(const std::filesystem::path &discPlace, std::string &code)
    {
        std::filesystem::path place = discPlace;
        if (place.filename().empty())
            place = place.parent_path();
        std::filesystem::path dir;
        if (const char *d = std::getenv("PS2X_LANG_DIR"); d && *d)
            dir = d;
        else
            dir = place.parent_path() / "lang";
        if (const char *l = std::getenv("PS2X_LANG"); l && *l)
            code = l;
        else if (std::ifstream ini(dir / "settings.ini"); ini)
            for (std::string line; std::getline(ini, line);)
            {
                line = trim(line.substr(0, line.find('#')));
                if (const auto eq = line.find('='); eq != std::string::npos && trim(line.substr(0, eq)) == "language")
                    code = trim(line.substr(eq + 1));
            }
        if (code.empty())
            code = "ja";
        return dir / code / "build";
    }

    // Battle banner layout for a translation (lang/<code>/build/LAYOUT.INI, made by tools/lang/build.py; see
    // tools/lang/codepatch.py). The banner widget is built once per battle (ShowBattleBanner, 0x193CE0) for BATTLE
    // START, with its two halves at x = -86 / +86 from the centre: sprites +0xEC/+0xF0 at (-86, 0) / (86, 0) in
    // their container, sprites +0xF4/+0xF8 at (320-86, 224) / (320+86, 224) on screen. BATTLE / START (184 and
    // 157 px wide) meet there. When the battle ends, BattleBanner_SetMode (0x194270; a1 = 1 win, 2 lose) swaps in
    // the 72 x 70 halves of 勝利 / 敗北 and resizes the sprites, which re-applies each one's stored position
    // (sprite+0x18 x, +0x1C y) but never moves it, so a translated "YOU" "WIN" stands 100 px apart.
    // banner_half_offset = N stores x = -N / +N (and 320 -N / +N) for modes 1 and 2 before the original resizes
    // them. The console image gets the same change as an ELF patch (codepatch.elf_patches, tools/make_en_iso.py).
    constexpr uint32_t kBattleBannerSetMode = 0x00194270u;
    PS2Runtime::RecompiledFunction g_battleBannerSetModeOriginal = nullptr;
    float g_bannerHalfOffset = 0.0f;

    void battleBannerSetMode(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t banner = GPR_U32(ctx, 4);
        const uint32_t mode = GPR_U32(ctx, 5);
        if (banner && (mode == 1u || mode == 2u))
        {
            const float xs[4] = {-g_bannerHalfOffset, g_bannerHalfOffset, 320.0f - g_bannerHalfOffset,
                                 320.0f + g_bannerHalfOffset};
            for (uint32_t i = 0; i < 4; ++i)
            {
                const uint32_t sprite = READ32(banner + 0xECu + 4u * i);
                uint32_t bits;
                std::memcpy(&bits, &xs[i], 4);
                if (sprite)
                    WRITE32(sprite + 0x18u, bits);
            }
        }
        g_battleBannerSetModeOriginal(rdram, ctx, runtime);
    }

    // Tower floor list (Main menu > Tower): each range is labelled with swprintf(UTF-16 "%s-%s%c" at 0x3E71D8,
    // ..., 0x968E), the 階 being an immediate in the code (0x199C6C), so no text file can translate it.
    // floor_suffix = C turns the "%c" (0x3E71E2) into C plus the terminator: "011-020F". It is data in guest RAM,
    // so it is written at start and again after each state load (a state holds RAM from before).
    constexpr uint32_t kFloorFormatC = 0x003E71E2u;
    constexpr uint32_t kFloorFormatCOriginal = 0x00630025u; // UTF-16 "%c"
    uint32_t g_floorFormatC = 0u;                            // UTF-16 C, NUL; 0 = leave the game's
    uint8_t *g_layoutRdram = nullptr;

    void applyLayoutData()
    {
        if (!g_floorFormatC || !g_layoutRdram)
            return;
        uint8_t *p = g_layoutRdram + kFloorFormatC;
        uint32_t now;
        std::memcpy(&now, p, 4);
        if (now == kFloorFormatCOriginal)
            std::memcpy(p, &g_floorFormatC, 4);
    }

    void useLayout(PS2Runtime &runtime, const std::filesystem::path &pack)
    {
        std::ifstream ini(pack / "LAYOUT.INI");
        for (std::string line; ini && std::getline(ini, line);)
        {
            line = trim(line.substr(0, line.find('#')));
            const auto eq = line.find('=');
            if (eq == std::string::npos)
                continue;
            const std::string key = trim(line.substr(0, eq)), value = trim(line.substr(eq + 1));
            if (key == "banner_half_offset")
                g_bannerHalfOffset = std::strtof(value.c_str(), nullptr);
            else if (key == "floor_suffix" && value.size() == 1 && value[0] > 0x20 && value[0] < 0x7F)
                g_floorFormatC = static_cast<uint8_t>(value[0]);
        }
        if (g_floorFormatC)
        {
            g_layoutRdram = runtime.memory().getRDRAM();
            applyLayoutData();
            std::cerr << "[sfc-fs] tower floor list suffix " << static_cast<char>(g_floorFormatC) << " (LAYOUT.INI)"
                      << std::endl;
        }
        if (g_bannerHalfOffset <= 0.0f)
            return;
        g_battleBannerSetModeOriginal = runtime.lookupFunction(kBattleBannerSetMode);
        if (!g_battleBannerSetModeOriginal || !runtime.replaceFunction(kBattleBannerSetMode, &battleBannerSetMode))
        {
            std::cerr << "[sfc-fs] LAYOUT.INI: battle banner function not found; win/lose banner left as it is"
                      << std::endl;
            return;
        }
        std::cerr << "[sfc-fs] win/lose banner halves at +-" << g_bannerHalfOffset << " (LAYOUT.INI)" << std::endl;
    }

    // Sharp text at PS2X_GS_SCALE > 1: the renderer swaps the game's character textures for the language's
    // high-resolution glyphs (tools/lang/hdfont.py writes them; PS2X_GS_GLYPHS set by hand wins).
    void useHdGlyphs(const std::filesystem::path &pack)
    {
        if (std::getenv("PS2X_GS_GLYPHS"))
            return;
        std::error_code ec;
        const std::filesystem::path file = pack / "HDFONT.BIN";
        if (std::filesystem::is_regular_file(file, ec))
        {
#if defined(_WIN32)
            _putenv_s("PS2X_GS_GLYPHS", file.string().c_str()); // unset: checked above
#else
            setenv("PS2X_GS_GLYPHS", file.string().c_str(), 0);
#endif
        }
    }
}

void registerSfcFs(PS2Runtime &runtime)
{
    // LoadIopModules (0x115400) still asks for RTFSSIOP; the server below takes its place.
    runtime.provideIopModuleNatively("RTFSSIOP.IRX");
    const auto &paths = PS2Runtime::getIoPaths();
    const bool image = !paths.cdImage.empty();
    auto disc = image ? sfc::fs::Disc::image(paths.cdImage.string()) : sfc::fs::Disc::directory(paths.cdRoot);
    std::string code;
    const std::filesystem::path pack = languagePack(image ? paths.cdImage : paths.cdRoot, code);
    useHdGlyphs(pack);
    if (code != "ja") // Japanese is the disc as it is
    {
        std::error_code ec;
        if (std::filesystem::is_directory(pack, ec))
        {
            disc = sfc::fs::Disc::layered(pack, std::move(disc));
            std::cerr << "[sfc-fs] language " << code << ": files from " << pack.string() << " first" << std::endl;
            useLayout(runtime, pack);
            // Movie subtitles (tools/lang/subtitles.py puts them there; ps2_subtitles.h).
            ps2x::subtitles::setDirectory(pack / "SUBTITLES");
        }
        else
            std::cerr << "[sfc-fs] language " << code << " has no build at " << pack.string()
                      << " (run tools/lang/build.py " << code << "); showing Japanese" << std::endl;
    }
    g_server = std::make_unique<sfc::fs::Server>(std::move(disc));
    ps2x::savestate::registerSection({
        "sfc.fs",
        {},
        [](ps2x::savestate::Writer &w) {
            w.u32(g_device);
            g_server->saveState(w.data());
        },
        [](ps2x::savestate::Reader &r) {
            const uint32_t device = r.u32();
            std::vector<uint8_t> data(r.remaining());
            r.bytes(data.data(), data.size());
            if (r.failed() || !g_server->loadState(data))
                return false;
            g_device = device;
            applyLayoutData(); // RAM was restored just before: put the language's data changes back
            return true;
        },
    });
    g_trace = std::getenv("PS2X_FS_TRACE") != nullptr;
    runtime.provideRpcServerNatively(kRtfsSid, [&runtime](uint8_t *rdram, const ps2x::iop::RpcRequest &r) {
        return serve(runtime, rdram, r);
    });
    std::cerr << "[sfc-fs] native disc file server (files from "
              << (image ? paths.cdImage.string() : paths.cdRoot.string()) << ")" << std::endl;
}
