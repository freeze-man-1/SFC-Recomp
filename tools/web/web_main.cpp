// Entry point of the web (Emscripten) build: mounts the browser's Origin Private File System (OPFS) at /opfs, then
// runs the runtime's own main() (src/main.cpp, compiled as ps2x_web_real_main for this build).
//
// The page (tools/web/index.html) copies the player's own disc folder into OPFS under disc/ once; nothing from the
// disc is ever served over HTTP. Settings (XDG_CONFIG_HOME) and memory cards (/opfs/saves) live in OPFS too, so
// they persist between visits.
#include <emscripten.h>
#include <emscripten/wasmfs.h>

#include <atomic>
#include <cerrno>
#include <memory>
#include <thread>
#include <unistd.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <sys/stat.h>

extern int ps2x_web_real_main(int argc, char *argv[]);

namespace ps2x::pacing
{
    extern std::atomic<uint64_t> g_vblanks; // ps2_runtime.cpp: guest vertical blanks so far
}

// Every 5 s: guest vertical blanks per second (about 60 = full speed), for the page's speed readout.
static void startSpeedMeter()
{
    std::thread([] {
        uint64_t last = ps2x::pacing::g_vblanks.load();
        for (;;)
        {
            usleep(5'000'000);
            const uint64_t now = ps2x::pacing::g_vblanks.load();
            std::fprintf(stderr, "[web:speed] %.1f vblank/s (60 = full speed)\n", (now - last) / 5.0);
            last = now;
        }
    }).detach();
}

// GLES 3.1 entry points WebGL2 does not have. The GPU GS backend only takes its compute path (the sprite compositor)
// on a 3.1 context, and the web build runs the CPU GS anyway, so these only satisfy the linker.
extern "C"
{
    void glBindImageTexture(unsigned, unsigned, int, unsigned char, int, unsigned, unsigned) {}
    void glDispatchCompute(unsigned, unsigned, unsigned) {}
    void glMemoryBarrier(unsigned) {}
}

// Emscripten 3.1.69's ProxyWorker (system/lib/wasmfs/thread_utils.h), which the OPFS backend starts, declares its
// std::thread before the flag, mutex and condition variable the thread signals: when the thread runs first, the
// constructor then resets the flag and waits forever (seen about one start in three). So the backend is made on a
// helper thread, and made again when it is not ready in a few seconds; a stuck attempt only keeps an idle thread.
static backend_t createOpfsBackend()
{
    for (int attempt = 1; attempt <= 5; ++attempt)
    {
        auto result = std::make_shared<std::atomic<backend_t>>(nullptr);
        std::thread([result] { result->store(wasmfs_create_opfs_backend()); }).detach();
        for (int waited = 0; waited < 300 && !result->load(); ++waited)
            usleep(10000);
        if (backend_t b = result->load())
        {
            if (attempt > 1)
                std::fprintf(stderr, "[web] OPFS backend ready on attempt %d\n", attempt);
            return b;
        }
        std::fprintf(stderr, "[web] OPFS backend start stalled (Emscripten ProxyWorker race), retrying\n");
    }
    return nullptr;
}

int main(int argc, char *argv[])
{
    // Runs on the application pthread (-sPROXY_TO_PTHREAD), where the OPFS backend may block on its access handles.
    backend_t opfs = createOpfsBackend();
    if (!opfs || wasmfs_create_directory("/opfs", 0777, opfs) != 0)
    {
        std::fprintf(stderr, "[web] could not mount OPFS at /opfs (errno %d)\n", errno);
        return 1;
    }
    mkdir("/opfs/config", 0777);
    setenv("XDG_CONFIG_HOME", "/opfs/config", 1);
    // Memory cards live in /opfs/saves/mc0 and mc1, apart from the disc copy, so removing the disc keeps them and
    // the page can import and export them.
    mkdir("/opfs/saves", 0777);
    setenv("PS2X_MC_DIR", "/opfs/saves/mc0", 0);
    setenv("HOME", "/opfs", 1);
    // Translations the page copied in (lang/<code>/build, from the launcher's server or "Import language folder"):
    // the game and the options' language list look here.
    mkdir("/opfs/lang", 0777);
    setenv("PS2X_LANG_DIR", "/opfs/lang", 0);

    struct stat st{};
    const char *elf = argc >= 2 ? argv[1] : "/opfs/disc/SLPM_659.67";
    if (stat(elf, &st) != 0)
    {
        std::fprintf(stderr, "[web] %s is missing: copy the disc folder in with the page's \"Choose disc folder\"\n", elf);
        return 1;
    }
    std::fprintf(stderr, "[web] booting %s (%lld bytes)\n", elf, static_cast<long long>(st.st_size));
    startSpeedMeter();
    char *args[] = {argv[0], const_cast<char *>(elf), nullptr};
    return ps2x_web_real_main(2, args);
}
