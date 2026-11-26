// Native disc file system: the game's RenderWare file calls (SIF RPC server 0x00525446) are answered on the host by
// sfc::fs::Server (sfc_fs.h), so RTFSSIOP.IRX is never loaded onto the IOP. The EE-side client (0x213fa0-0x215270)
// stays as it is; only the server behind the RPC changes. Contract: docs/native-fs-contract.md.
#include "sfc_fs.h"
#include "ps2_runtime.h"
#include "ps2_runtime_macros.h"
#include "runtime/ps2_memory.h"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <cstring>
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

void registerSfcFs(PS2Runtime &runtime)
{
    // LoadIopModules (0x115400) still asks for RTFSSIOP; the server below takes its place.
    runtime.provideIopModuleNatively("RTFSSIOP.IRX");
    const auto &paths = PS2Runtime::getIoPaths();
    const bool image = !paths.cdImage.empty();
    g_server = std::make_unique<sfc::fs::Server>(image ? sfc::fs::Disc::image(paths.cdImage.string())
                                                       : sfc::fs::Disc::directory(paths.cdRoot));
    g_trace = std::getenv("PS2X_FS_TRACE") != nullptr;
    runtime.provideRpcServerNatively(kRtfsSid, [&runtime](uint8_t *rdram, const ps2x::iop::RpcRequest &r) {
        return serve(runtime, rdram, r);
    });
    std::cerr << "[sfc-fs] native disc file server (files from "
              << (image ? paths.cdImage.string() : paths.cdRoot.string()) << ")" << std::endl;
}
