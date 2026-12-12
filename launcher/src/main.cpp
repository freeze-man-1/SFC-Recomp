// Launcher for the recompiled Spectral Force Chronicle: the first-run and start-up screen.
//
//   1. Game files: the player picks their disc image (.iso), which is copied out to the data folder, or a folder with
//      the disc's files. Either is checked against the SHA-1 of every file of SLPM-65967 (data/slpm_65967.sha1).
//   2. Build: no game code ships with the release, so the game is made on this machine from the player's disc
//      (tools/setup/build_game.py: recompiler, native ports, VU1 translation, then the C++ compiler).
//   3. Play: starts the built program, which finds the game files through the shared settings file.
//
// Command line (also used by tests): --extract <iso> <dir>, --check <dir>, --hash-tree <dir> (prints a manifest).
// --prepare [--game=<iso or folder>] is RecompLauncher's setup step (recomplauncher.json), without a window.
// --make-android [--install-ndk] makes the game file for the Android app (docs/android.md), without a window.
#include "game_files.h"
#include "runtime/ps2_settings.h"

#include <SDL3/SDL.h>
#include <SDL3/SDL_main.h>

#include "imgui.h"
#include "imgui_impl_sdl3.h"
#include "imgui_impl_sdlrenderer3.h"

#include <algorithm>
#include <cctype>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#else
#include <signal.h>
#endif

namespace fs = std::filesystem;
using ps2x::settings::pathFromUtf8;
using ps2x::settings::pathToUtf8;

namespace
{
    constexpr const char *kTitle = "Spectral Force Chronicle (recompiled)";
    constexpr const char *kElf = "SLPM_659.67";
#if defined(_WIN32)
    constexpr const char *kExe = ".exe";
    constexpr char kPathSep = ';';
#else
    constexpr const char *kExe = "";
    constexpr char kPathSep = ':';
#endif

    // The folder holding tools/setup/build_game.py: SFC_ROOT, else the launcher's folder or one above it.
    fs::path findRoot()
    {
        if (const char *r = std::getenv("SFC_ROOT"); r && *r)
            return pathFromUtf8(r);
        fs::path dir = ps2x::settings::executableDir();
        for (int i = 0; i < 4 && !dir.empty(); ++i, dir = dir.parent_path())
        {
            std::error_code ec;
            if (fs::exists(dir / "tools" / "setup" / "build_game.py", ec))
                return dir;
            if (dir == dir.parent_path())
                break;
        }
        return ps2x::settings::executableDir();
    }

    std::optional<fs::path> findOnPath(const std::vector<std::string> &names)
    {
        const char *path = std::getenv("PATH");
        if (!path)
            return std::nullopt;
        std::string all = path;
        size_t start = 0;
        while (start <= all.size())
        {
            const size_t end = std::min(all.find(kPathSep, start), all.size());
            const fs::path dir = all.substr(start, end - start);
            for (const std::string &n : names)
            {
                std::error_code ec;
                const fs::path p = dir / n;
                if (!dir.empty() && fs::is_regular_file(p, ec))
                    return p;
            }
            start = end + 1;
        }
        return std::nullopt;
    }

    bool hasBundledToolchain(const fs::path &root)
    {
        std::error_code ec;
        return fs::is_regular_file(root / "deps" / "toolchain" / "llvm-mingw" / "bin" / "clang++.exe", ec);
    }

    std::vector<std::string> pythonCommand([[maybe_unused]] const fs::path &root)
    {
#if defined(_WIN32)
        // The Windows release carries its own Python with the compiler (deps/toolchain); build_game.py uses the rest.
        std::error_code ec;
        if (const fs::path p = root / "deps" / "toolchain" / "python" / "python.exe"; fs::is_regular_file(p, ec))
            return {pathToUtf8(p)};
        if (auto p = findOnPath({"py.exe"}))
            return {pathToUtf8(*p), "-3"};
        for (const char *n : {"python.exe", "python3.exe"})
            if (auto p = findOnPath({n}); p && p->string().find("WindowsApps") == std::string::npos)
                return {pathToUtf8(*p)};
#else
        for (const char *n : {"python3", "python"})
            if (auto p = findOnPath({n}))
                return {pathToUtf8(*p)};
#endif
        return {};
    }

    std::string humanSize(uint64_t bytes)
    {
        char buf[32];
        if (bytes >= (1ull << 30))
            std::snprintf(buf, sizeof(buf), "%.2f GB", bytes / double(1ull << 30));
        else
            std::snprintf(buf, sizeof(buf), "%.1f MB", bytes / double(1ull << 20));
        return buf;
    }

    // ---- background jobs ---------------------------------------------------------------------------------------

    struct Job
    {
        std::thread thread;
        std::atomic<bool> running{false};
        game_files::Progress progress;
        std::mutex mutex;
        std::string label;  // what it is doing
        std::string result; // set when it ends
        bool success = false;
        std::vector<std::string> log;
        std::string step; // "@@step" text of the build
        SDL_Process *process = nullptr;
        void *tree = nullptr; // Windows: the job object holding the script and everything it starts

        // Stops the script and what it started (CMake, Ninja, the compilers), not only the script: those would go on
        // building, and a new build in the same folder would fight them.
        void killTree()
        {
            SDL_Process *p = process;
            if (!p)
                return;
#if defined(_WIN32)
            if (tree)
                TerminateJobObject(static_cast<HANDLE>(tree), 1);
#else
            // build_game.py makes itself a process-group leader (SFC_LAUNCHER), so its group is the whole build.
            const auto pid = static_cast<pid_t>(
                SDL_GetNumberProperty(SDL_GetProcessProperties(p), SDL_PROP_PROCESS_PID_NUMBER, 0));
            if (pid > 0)
                kill(-pid, SIGKILL);
#endif
            SDL_KillProcess(p, true);
        }

        void start(std::string what, std::function<void(Job &)> work)
        {
            if (thread.joinable())
                thread.join();
            progress.done = 0;
            progress.total = 0;
            progress.cancel = false;
            {
                std::lock_guard lock(mutex);
                label = std::move(what);
                result.clear();
                step.clear();
                log.clear();
                success = false;
            }
            running = true;
            thread = std::thread([this, work = std::move(work)] {
                work(*this);
                running = false;
            });
        }
        void finish(bool ok, std::string text)
        {
            std::lock_guard lock(mutex);
            success = ok;
            result = std::move(text);
        }
        void addLog(const std::string &line)
        {
            std::lock_guard lock(mutex);
            log.push_back(line);
            if (log.size() > 5000)
                log.erase(log.begin(), log.begin() + 1000);
        }
        ~Job()
        {
            progress.cancel = true;
            killTree();
            if (thread.joinable())
                thread.join();
        }
    };

    struct App
    {
        fs::path root;
        fs::path manifestPath;
        game_files::Manifest manifest;
        std::string manifestError;

        enum class Files
        {
            None,
            Unchecked,
            Ready,
            Problem
        } files = Files::None;
        std::string filesMessage;

        Job filesJob;
        Job buildJob;
        Job langJob;
        Job webJob;
        bool webAskBuild = false;   // "Make a web version?" is open
        bool webAskEmsdk = false;   // "Download Emscripten?" is open
        SDL_Process *webServer = nullptr; // tools/web/serve.py on 127.0.0.1, while the launcher is open
        std::string webServerLanguage;    // the language it offers
        std::string webError;
        Job androidJob;
        bool androidAskBuild = false; // "Make the Android game file?" is open
        bool androidAskNdk = false;   // "Download the Android NDK?" is open
        char packUrl[512] = "";
        std::string removeCode; // language waiting for "Remove?" to be confirmed
        std::optional<std::pair<std::string, std::string>> replaceAsk; // {pack source, question} from pack.py

        enum class Pick
        {
            Folder,
            Iso,
            Pack
        };
        std::mutex dialogMutex;
        std::optional<std::pair<Pick, std::string>> dialogResult;

        bool autoScroll = true;
        bool launched = false;
        std::string launchError;
    };

    auto &settings() { return ps2x::settings::global(); }

    fs::path discDir() { return pathFromUtf8(settings().get("game.disc_dir")); }

    fs::path programPath()
    {
        const std::string p = settings().get("game.program");
        return p.empty() ? fs::path() : pathFromUtf8(p);
    }

    bool programBuilt()
    {
        std::error_code ec;
        const fs::path p = programPath();
        return !p.empty() && fs::is_regular_file(p, ec);
    }

    void refreshFiles(App &app)
    {
        const fs::path dir = discDir();
        if (dir.empty())
        {
            app.files = App::Files::None;
            app.filesMessage = "Choose your copy of the game.";
            return;
        }
        if (!game_files::quickCheck(dir, app.manifest))
        {
            app.files = App::Files::Problem;
            app.filesMessage = "Files missing or changed in " + pathToUtf8(dir) + ". Choose the game again.";
            return;
        }
        if (settings().get("game.disc_checked") == app.manifest.isoSha1)
        {
            app.files = App::Files::Ready;
            app.filesMessage = "Checked: " + app.manifest.title;
        }
        else
        {
            app.files = App::Files::Unchecked;
            app.filesMessage = "Not checked yet.";
        }
    }

    void acceptFolder(App &app, const fs::path &dir)
    {
        settings().set("game.disc_dir", pathToUtf8(dir));
        settings().set("game.elf", kElf);
        settings().set("game.disc_checked", app.manifest.isoSha1);
        ps2x::settings::saveGlobal();
    }

    void startCheckFolder(App &app, const fs::path &dir)
    {
        app.filesJob.start("Checking " + pathToUtf8(dir), [&app, dir](Job &job) {
            const auto r = game_files::checkFolder(dir, app.manifest, job.progress);
            if (job.progress.cancel)
                return job.finish(false, "Cancelled.");
            if (!r.ok)
            {
                std::string text = "This is not an unchanged copy of " + app.manifest.title + ".";
                if (!r.missing.empty())
                    text += "\nMissing (" + std::to_string(r.missing.size()) + "): " + r.missing.front() + (r.missing.size() > 1 ? ", ..." : "");
                if (!r.wrong.empty())
                    text += "\nDifferent (" + std::to_string(r.wrong.size()) + "): " + r.wrong.front() + (r.wrong.size() > 1 ? ", ..." : "");
                return job.finish(false, text);
            }
            acceptFolder(app, dir);
            job.finish(true, "All " + std::to_string(app.manifest.files.size()) + " files match.");
        });
    }

    void startImportIso(App &app, const fs::path &iso)
    {
        const fs::path dir = ps2x::settings::dataDir() / "disc";
        app.filesJob.start("Copying the game out of " + pathToUtf8(iso.filename()), [&app, iso, dir](Job &job) {
            std::vector<game_files::IsoEntry> entries;
            std::string error, sha;
            if (!game_files::listIso(iso, entries, error))
                return job.finish(false, error);
            const bool hasElf = std::any_of(entries.begin(), entries.end(), [](const auto &e) { return e.path == kElf; });
            if (!hasElf)
                return job.finish(false, "This disc is not Spectral Force Chronicle (SLPM-65967): no " + std::string(kElf) + " on it.");
            if (!game_files::extractIso(iso, dir, job.progress, sha, error))
                return job.finish(false, error);
            if (sha == app.manifest.isoSha1)
            {
                acceptFolder(app, dir);
                return job.finish(true, "The image matches the known good dump (SHA-1 " + sha + ").");
            }
            // Another dump of the same disc (different padding): the files are what matters.
            job.addLog("image SHA-1 " + sha + " is not the known dump; checking the files instead");
            {
                std::lock_guard lock(job.mutex);
                job.label = "Checking the copied files";
            }
            const auto r = game_files::checkFolder(dir, app.manifest, job.progress);
            if (!r.ok)
                return job.finish(false, "The disc's files differ from SLPM-65967 (" + std::to_string(r.missing.size() + r.wrong.size()) +
                                             " files). Only the original Japanese release is supported.");
            acceptFolder(app, dir);
            job.finish(true, "All " + std::to_string(app.manifest.files.size()) + " files match.");
        });
    }

    // Runs a Python script, puts its output in the job's log and reads the "@@step", "@@done <value>" and
    // "@@error <message>" lines. Returns the exit code; *done and *error get the last of those lines.
    int runPython(Job &job, const std::vector<std::string> &python, const std::vector<std::string> &scriptArgs,
                  std::string &done, std::string &error, std::string *confirm = nullptr)
    {
        std::vector<std::string> args = python;
        args.insert(args.end(), scriptArgs.begin(), scriptArgs.end());
        std::vector<const char *> argv;
        for (const auto &a : args)
            argv.push_back(a.c_str());
        argv.push_back(nullptr);
        job.addLog("$ " + [&] { std::string s; for (const auto &a : args) s += a + " "; return s; }());

        SDL_Environment *env = SDL_CreateEnvironment(true);
        SDL_SetEnvironmentVariable(env, "PYTHONUNBUFFERED", "1", true);
        SDL_SetEnvironmentVariable(env, "PYTHONIOENCODING", "utf-8", true);
        SDL_SetEnvironmentVariable(env, "SFC_LAUNCHER", "1", true);
        SDL_PropertiesID props = SDL_CreateProperties();
        SDL_SetPointerProperty(props, SDL_PROP_PROCESS_CREATE_ARGS_POINTER, argv.data());
        SDL_SetPointerProperty(props, SDL_PROP_PROCESS_CREATE_ENVIRONMENT_POINTER, env);
        SDL_SetNumberProperty(props, SDL_PROP_PROCESS_CREATE_STDIN_NUMBER, SDL_PROCESS_STDIO_NULL);
        SDL_SetNumberProperty(props, SDL_PROP_PROCESS_CREATE_STDOUT_NUMBER, SDL_PROCESS_STDIO_APP);
        SDL_SetBooleanProperty(props, SDL_PROP_PROCESS_CREATE_STDERR_TO_STDOUT_BOOLEAN, true);
        SDL_Process *proc = SDL_CreateProcessWithProperties(props);
        SDL_DestroyProperties(props);
        SDL_DestroyEnvironment(env);
        if (!proc)
        {
            error = std::string("Could not start Python: ") + SDL_GetError();
            return -1;
        }
#if defined(_WIN32)
        // One job object for the script and everything it starts: Cancel ends them all, and so does closing the
        // launcher (the job is killed when its last handle closes).
        if (HANDLE jobObject = CreateJobObjectW(nullptr, nullptr))
        {
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            SetInformationJobObject(jobObject, JobObjectExtendedLimitInformation, &limits, sizeof(limits));
            const auto pid = static_cast<DWORD>(
                SDL_GetNumberProperty(SDL_GetProcessProperties(proc), SDL_PROP_PROCESS_PID_NUMBER, 0));
            HANDLE handle = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, FALSE, pid);
            if (handle && AssignProcessToJobObject(jobObject, handle))
                job.tree = jobObject;
            else
                CloseHandle(jobObject);
            if (handle)
                CloseHandle(handle);
        }
#endif
        job.process = proc;
        SDL_IOStream *out_stream = SDL_GetProcessOutput(proc);
        std::string pending;
        char buf[4096];
        for (;;)
        {
            const size_t n = SDL_ReadIO(out_stream, buf, sizeof(buf));
            if (n == 0)
            {
                if (SDL_GetIOStatus(out_stream) == SDL_IO_STATUS_NOT_READY)
                {
                    SDL_Delay(20);
                    continue;
                }
                break;
            }
            pending.append(buf, n);
            for (size_t nl; (nl = pending.find_first_of("\r\n")) != std::string::npos;)
            {
                std::string line = pending.substr(0, nl);
                pending.erase(0, nl + 1);
                if (line.empty())
                    continue;
                if (line.rfind("@@step ", 0) == 0)
                {
                    std::lock_guard lock(job.mutex);
                    job.step = line.substr(7);
                }
                else if (line.rfind("@@done ", 0) == 0)
                    done = line.substr(7);
                else if (line.rfind("@@error ", 0) == 0)
                    error = line.substr(8);
                else if (confirm && line.rfind("@@confirm ", 0) == 0)
                    *confirm = line.substr(10);
                // Compiler progress: "[ 42%]" (Make) or "[123/4567]" (Ninja).
                unsigned a = 0, b = 0;
                if (std::sscanf(line.c_str(), "[%u/%u]", &a, &b) == 2 && b > 0)
                    job.progress.done = a, job.progress.total = b;
                else if (std::sscanf(line.c_str(), "[%u%%]", &a) == 1)
                    job.progress.done = a, job.progress.total = 100;
                job.addLog(line);
            }
        }
        int code = -1;
        SDL_WaitProcess(proc, true, &code);
        job.process = nullptr;
#if defined(_WIN32)
        if (job.tree)
            CloseHandle(static_cast<HANDLE>(job.tree)); // also ends anything the script left running
        job.tree = nullptr;
#endif
        SDL_DestroyProcess(proc);
        return code;
    }

    void startBuild(App &app)
    {
        const auto python = pythonCommand(app.root);
        app.buildJob.start("Building the game", [&app, python](Job &job) {
            if (python.empty())
                return job.finish(false, "Python 3 was not found. Install it (python.org), then try again.");
            const fs::path out = app.root / "game";
            std::string program, error;
            const int code = runPython(job, python,
                                       {pathToUtf8(app.root / "tools" / "setup" / "build_game.py"), "--elf",
                                        pathToUtf8(discDir() / settings().get("game.elf", kElf)), "--out", pathToUtf8(out)},
                                       program, error);
            if (job.progress.cancel)
                return job.finish(false, "Cancelled.");
            if (code != 0 || program.empty())
                return job.finish(false, error.empty() ? "The build failed (exit " + std::to_string(code) + "); see the log." : error);
            settings().set("game.program", program);
            ps2x::settings::saveGlobal();
            job.finish(true, "Built " + program);
        });
    }

    // ---- language packs ---------------------------------------------------------------------------------------
    // A pack (.sfclang) holds a translation without the game's own text; tools/lang/pack.py matches it to the
    // player's disc and builds the language's game files into <lang dir>/<code>/build. No pack comes with the
    // release and the launcher names none: the player brings the file or its address.

    fs::path langDir()
    {
        const std::string d = settings().get("paths.lang_dir");
        return d.empty() ? ps2x::settings::dataDir() / "lang" : pathFromUtf8(d);
    }

    void startInstallPack(App &app, const std::string &source, bool replace = false)
    {
        const auto python = pythonCommand(app.root);
        app.langJob.start("Adding the language pack", [&app, python, source, replace](Job &job) {
            if (python.empty())
                return job.finish(false, "Python 3 was not found. Install it (python.org), then try again.");
            const fs::path dir = langDir();
            std::error_code ec;
            fs::create_directories(dir, ec);
            std::string code, error, question;
            std::vector<std::string> args = {pathToUtf8(app.root / "tools" / "lang" / "pack.py"), "install", source,
                                             "--disc", pathToUtf8(discDir()), "--lang", pathToUtf8(dir)};
            if (replace)
                args.push_back("--replace");
            const int rc = runPython(job, python, args, code, error, &question);
            if (job.progress.cancel)
                return job.finish(false, "Cancelled.");
            if (rc == 3 && !question.empty())
            {
                // The same language is installed from another pack: the player decides.
                std::lock_guard lock(app.dialogMutex);
                app.replaceAsk = std::make_pair(source, question);
                return job.finish(false, "");
            }
            if (rc != 0 || code.empty())
                return job.finish(false, error.empty() ? "Adding the pack failed (exit " + std::to_string(rc) + "); see the log." : error);
            if (settings().get("paths.lang_dir").empty())
                settings().set("paths.lang_dir", pathToUtf8(dir));
            settings().set("game.language", code);
            ps2x::settings::saveGlobal();
            std::string placed;
            {
                std::lock_guard lock(job.mutex);
                for (const auto &l : job.log)
                    if (l.find(" translations placed;") != std::string::npos)
                        placed = l;
            }
            job.finish(true, "Added. The game now starts in this language (change it below or in the game's options)." +
                                 (placed.empty() ? std::string() : "\n" + placed));
        });
    }

    void removeLanguage(const std::string &code)
    {
        if (code.empty() || code == "ja" || code.find_first_of("/\\.") != std::string::npos)
            return;
        std::error_code ec;
        fs::remove_all(langDir() / pathFromUtf8(code), ec);
        if (settings().get("game.language") == code)
            settings().set("game.language", "ja");
        ps2x::settings::saveGlobal();
    }

    // ---- web version ------------------------------------------------------------------------------------------
    // tools/web/make_web.py compiles the code build_game.py placed, once more, for the browser (Emscripten). Like the
    // game it is made from the player's disc, so it stays on this computer: serve.py offers it on 127.0.0.1 only.

    constexpr int kWebPort = 8642;

    bool webBuilt(const App &app)
    {
        std::error_code ec;
        return fs::is_regular_file(app.root / "PS2Recomp" / "out" / "web" / "site" / "ps2EntryRunner.wasm", ec);
    }

    void startWebBuild(App &app, bool installEmscripten)
    {
        const auto python = pythonCommand(app.root);
        app.webJob.start("Making the web version", [&app, python, installEmscripten](Job &job) {
            if (python.empty())
                return job.finish(false, "Python 3 was not found. Install it (python.org), then try again.");
            const std::string script = pathToUtf8(app.root / "tools" / "web" / "make_web.py");
            std::string done, error;
            if (installEmscripten)
            {
                const int rc = runPython(job, python, {script, "install-emsdk"}, done, error);
                if (job.progress.cancel)
                    return job.finish(false, "Cancelled.");
                if (rc != 0)
                    return job.finish(false, error.empty() ? "Installing Emscripten failed; see the log." : error);
            }
            done.clear();
            const int check = runPython(job, python, {script, "check"}, done, error);
            if (check == 2 && error.find("Emscripten") != std::string::npos)
            {
                app.webAskEmsdk = true; // the player decides whether to download it
                return job.finish(false, "");
            }
            if (check != 0)
                return job.finish(false, error.empty() ? "The web build cannot start; see the log." : error);
            done.clear();
            const int rc = runPython(job, python, {script, "build"}, done, error);
            if (job.progress.cancel)
                return job.finish(false, "Cancelled.");
            if (rc != 0 || done.empty())
                return job.finish(false, error.empty() ? "The web build failed (exit " + std::to_string(rc) + "); see the log." : error);
            job.finish(true, "Made the web version in " + done + ". It stays on this computer.");
        });
    }

    void stopWebServer(App &app)
    {
        if (!app.webServer)
            return;
        SDL_KillProcess(app.webServer, true);
        SDL_WaitProcess(app.webServer, true, nullptr);
        SDL_DestroyProcess(app.webServer);
        app.webServer = nullptr;
    }

    void playInBrowser(App &app)
    {
        app.webError.clear();
        if (app.webServer && app.webServerLanguage != settings().get("game.language", "ja"))
            stopWebServer(app); // offer the language chosen since
        if (app.webServer)
        {
            int code = 0;
            if (SDL_WaitProcess(app.webServer, false, &code)) // it ended (the port was taken, for example)
            {
                SDL_DestroyProcess(app.webServer);
                app.webServer = nullptr;
            }
        }
        if (!app.webServer)
        {
            auto args = pythonCommand(app.root);
            if (args.empty())
            {
                app.webError = "Python 3 was not found.";
                return;
            }
            // The language chosen in step 3 goes along: the page copies its build with the disc and starts in it.
            args.insert(args.end(), {pathToUtf8(app.root / "tools" / "web" / "serve.py"), "--port", std::to_string(kWebPort),
                                     "--disc", pathToUtf8(discDir()), "--lang", pathToUtf8(langDir()),
                                     "--language", settings().get("game.language", "ja")});
            std::vector<const char *> argv;
            for (const auto &a : args)
                argv.push_back(a.c_str());
            argv.push_back(nullptr);
            SDL_PropertiesID props = SDL_CreateProperties();
            SDL_SetPointerProperty(props, SDL_PROP_PROCESS_CREATE_ARGS_POINTER, argv.data());
            SDL_SetNumberProperty(props, SDL_PROP_PROCESS_CREATE_STDIN_NUMBER, SDL_PROCESS_STDIO_NULL);
            SDL_SetNumberProperty(props, SDL_PROP_PROCESS_CREATE_STDOUT_NUMBER, SDL_PROCESS_STDIO_NULL);
            SDL_SetNumberProperty(props, SDL_PROP_PROCESS_CREATE_STDERR_NUMBER, SDL_PROCESS_STDIO_NULL);
            app.webServer = SDL_CreateProcessWithProperties(props);
            SDL_DestroyProperties(props);
            app.webServerLanguage = settings().get("game.language", "ja");
            if (!app.webServer)
            {
                app.webError = std::string("Could not start the local web server: ") + SDL_GetError();
                return;
            }
            SDL_Delay(500);
        }
        const std::string url = "http://127.0.0.1:" + std::to_string(kWebPort) + "/";
        if (!SDL_OpenURL(url.c_str()))
            app.webError = "Open " + url + " in Chrome or Edge.";
    }

    bool launchGame(App &app)
    {
        const std::string program = pathToUtf8(programPath());
        const char *argv[] = {program.c_str(), nullptr};
        SDL_PropertiesID props = SDL_CreateProperties();
        SDL_SetPointerProperty(props, SDL_PROP_PROCESS_CREATE_ARGS_POINTER, argv);
        SDL_SetBooleanProperty(props, SDL_PROP_PROCESS_CREATE_BACKGROUND_BOOLEAN, true);
        SDL_Process *proc = SDL_CreateProcessWithProperties(props);
        SDL_DestroyProperties(props);
        if (!proc)
        {
            app.launchError = std::string("Could not start the game: ") + SDL_GetError();
            return false;
        }
        SDL_DestroyProcess(proc);
        return true;
    }

    // ---- Android ------------------------------------------------------------------------------------------------
    // "PC builds, phone plays": build_game.py --target android-arm64 compiles the same code for 64-bit ARM Android with
    // the NDK (tools/setup/android.py downloads it when the player agrees) and packs one file for the phone. The app
    // (a separate download, with no game in it) copies that file in. Made from the player's disc: it stays theirs.

    fs::path androidOut(const App &app) { return app.root / "game-android"; }

    fs::path androidFile(const App &app) { return androidOut(app) / "sfc-android.sfcgame"; }

    void startAndroidBuild(App &app, bool installNdk)
    {
        const auto python = pythonCommand(app.root);
        app.androidJob.start("Making the Android game file", [&app, python, installNdk](Job &job) {
            if (python.empty())
                return job.finish(false, "Python 3 was not found. Install it (python.org), then try again.");
            const std::string tool = pathToUtf8(app.root / "tools" / "setup" / "android.py");
            std::string done, error;
            if (installNdk)
            {
                const int rc = runPython(job, python, {tool, "install-ndk"}, done, error);
                if (job.progress.cancel)
                    return job.finish(false, "Cancelled.");
                if (rc != 0)
                    return job.finish(false, error.empty() ? "Installing the Android NDK failed; see the log." : error);
            }
            done.clear();
            const int check = runPython(job, python, {tool, "check"}, done, error);
            if (check == 2 && error.find("NDK") != std::string::npos)
            {
                app.androidAskNdk = true; // the player decides whether to download it
                return job.finish(false, "");
            }
            if (check != 0)
                return job.finish(false, error.empty() ? "The Android build cannot start; see the log." : error);
            done.clear();
            const int rc = runPython(job, python,
                                     {pathToUtf8(app.root / "tools" / "setup" / "build_game.py"), "--target", "android-arm64",
                                      "--elf", pathToUtf8(discDir() / settings().get("game.elf", kElf)),
                                      "--out", pathToUtf8(androidOut(app)), "--lang", pathToUtf8(langDir()),
                                      "--language", settings().get("game.language", "ja")},
                                     done, error);
            if (job.progress.cancel)
                return job.finish(false, "Cancelled.");
            if (rc != 0 || done.empty())
                return job.finish(false, error.empty() ? "The Android build failed (exit " + std::to_string(rc) + "); see the log." : error);
            job.finish(true, "Made " + done + ". Copy it to your phone or tablet and choose it in the app.");
        });
    }

    void SDLCALL onDialog(void *user, const char *const *files, int filter)
    {
        (void)filter;
        auto *pending = static_cast<std::pair<App *, App::Pick> *>(user);
        App &app = *pending->first;
        const App::Pick kind = pending->second;
        delete pending;
        if (!files || !files[0])
            return;
        std::lock_guard lock(app.dialogMutex);
        app.dialogResult = std::make_pair(kind, std::string(files[0]));
    }

    // Grey text that wraps (paths can be long).
    void note(const std::string &text)
    {
        ImGui::PushStyleColor(ImGuiCol_Text, ImGui::GetStyleColorVec4(ImGuiCol_TextDisabled));
        ImGui::TextWrapped("%s", text.c_str());
        ImGui::PopStyleColor();
    }

    void progressBar(Job &job)
    {
        const uint64_t done = job.progress.done, total = job.progress.total;
        const float f = total ? static_cast<float>(double(done) / double(total)) : 0.0f;
        char overlay[64] = "";
        if (total > 1000)
            std::snprintf(overlay, sizeof(overlay), "%s / %s", humanSize(done).c_str(), humanSize(total).c_str());
        else if (total)
            std::snprintf(overlay, sizeof(overlay), "%d%%", static_cast<int>(f * 100.0f));
        ImGui::ProgressBar(total ? f : -1.0f * static_cast<float>(ImGui::GetTime()), ImVec2(-FLT_MIN, 0), overlay);
    }

    void drawResult(Job &job)
    {
        std::lock_guard lock(job.mutex);
        if (job.result.empty())
            return;
        ImGui::PushStyleColor(ImGuiCol_Text, job.success ? ImVec4(0.5f, 0.9f, 0.5f, 1) : ImVec4(1.0f, 0.5f, 0.4f, 1));
        ImGui::TextWrapped("%s", job.result.c_str());
        ImGui::PopStyleColor();
    }

    void drawWeb(App &app, bool otherBusy)
    {
        const bool busy = app.webJob.running;
        if (!ImGui::CollapsingHeader("5. Web version (optional, experimental)", busy ? ImGuiTreeNodeFlags_DefaultOpen : 0))
            return;
        ImGui::TextWrapped("Plays the game in Chrome or Edge instead of its own window. It is compiled on this computer from "
                           "the game you built in step 2, and only this computer can open it (http://127.0.0.1:%d/). "
                           "It needs Emscripten (the launcher can download it) and takes from about 20 minutes to an hour.",
                           kWebPort);
        ImGui::BeginDisabled(busy || otherBusy || !programBuilt());
        if (ImGui::Button(webBuilt(app) ? "Remake web version..." : "Make web version..."))
            app.webAskBuild = true;
        ImGui::EndDisabled();
        if (busy)
        {
            ImGui::SameLine();
            if (ImGui::Button("Cancel##web"))
            {
                app.webJob.progress.cancel = true;
                app.webJob.killTree();
            }
        }
        if (webBuilt(app) && !busy)
        {
            ImGui::SameLine();
            if (ImGui::Button("Play in browser"))
                playInBrowser(app);
            if (app.webServer)
            {
                ImGui::SameLine();
                if (ImGui::Button("Stop web server"))
                    stopWebServer(app);
                note("The first time, press \"Copy from local server\" on the page, then Start. The game's files and the "
                     "language chosen in step 3 are copied into the browser's own storage on this computer (press it "
                     "again after changing the language). The server stops when the launcher closes.");
            }
        }
        if (!app.webError.empty())
            ImGui::TextColored(ImVec4(1, 0.5f, 0.4f, 1), "%s", app.webError.c_str());
        if (busy)
        {
            {
                std::lock_guard lock(app.webJob.mutex);
                ImGui::TextUnformatted(app.webJob.step.c_str());
            }
            progressBar(app.webJob);
        }
        else
            drawResult(app.webJob);
        bool hasLog;
        {
            std::lock_guard lock(app.webJob.mutex);
            hasLog = !app.webJob.log.empty();
        }
        if (hasLog && ImGui::TreeNode("Web build log"))
        {
            ImGui::BeginChild("weblog", ImVec2(0, 220), ImGuiChildFlags_Borders, ImGuiWindowFlags_HorizontalScrollbar);
            {
                std::lock_guard lock(app.webJob.mutex);
                ImGuiListClipper clip;
                clip.Begin(static_cast<int>(app.webJob.log.size()));
                while (clip.Step())
                    for (int i = clip.DisplayStart; i < clip.DisplayEnd; ++i)
                        ImGui::TextUnformatted(app.webJob.log[static_cast<size_t>(i)].c_str());
            }
            if (busy)
                ImGui::SetScrollHereY(1.0f);
            ImGui::EndChild();
            ImGui::TreePop();
        }

        if (app.webAskBuild)
            ImGui::OpenPopup("Make a web version?");
        if (ImGui::BeginPopupModal("Make a web version?", nullptr, ImGuiWindowFlags_AlwaysAutoResize))
        {
            ImGui::TextUnformatted("The game you built is compiled once more, for the browser (WebAssembly).");
            ImGui::TextUnformatted("It is made from your disc, so it stays on this computer: never upload or share it.");
            ImGui::TextUnformatted("This takes from about 20 minutes to an hour. You can keep playing meanwhile.");
            if (ImGui::Button("Make it"))
            {
                app.webAskBuild = false;
                app.webError.clear();
                stopWebServer(app);
                startWebBuild(app, false);
                ImGui::CloseCurrentPopup();
            }
            ImGui::SameLine();
            if (ImGui::Button("Not now"))
            {
                app.webAskBuild = false;
                ImGui::CloseCurrentPopup();
            }
            ImGui::EndPopup();
        }
        if (app.webAskEmsdk && !busy)
            ImGui::OpenPopup("Download Emscripten?");
        if (ImGui::BeginPopupModal("Download Emscripten?", nullptr, ImGuiWindowFlags_AlwaysAutoResize))
        {
            ImGui::TextUnformatted("The web version is compiled with Emscripten, which is not installed.");
            ImGui::TextWrapped("Download it now from github.com/emscripten-core/emsdk into %s? It needs git and about 1 GB.",
                               pathToUtf8(app.root / "deps" / "emsdk").c_str());
            ImGui::TextUnformatted("Or install it yourself (emscripten.org) and set EMSDK.");
            if (ImGui::Button("Download and build"))
            {
                app.webAskEmsdk = false;
                startWebBuild(app, true);
                ImGui::CloseCurrentPopup();
            }
            ImGui::SameLine();
            if (ImGui::Button("Cancel##emsdk"))
            {
                app.webAskEmsdk = false;
                ImGui::CloseCurrentPopup();
            }
            ImGui::EndPopup();
        }
    }

    void drawAndroid(App &app, bool otherBusy)
    {
        Job &job = app.androidJob;
        const bool busy = job.running;
        if (!ImGui::CollapsingHeader("6. Android phone or tablet (optional, experimental)", busy ? ImGuiTreeNodeFlags_DefaultOpen : 0))
            return;
        ImGui::TextWrapped("Plays the game on a 64-bit Android device (Android 8 or later, OpenGL ES 3.0). This computer "
                           "compiles the game for it from your disc and makes one file to copy to the device (about 3 GB). "
                           "Install the SFC-Recomp Android app (it holds no game), then choose that file in it. "
                           "This needs the Android NDK (the launcher can download it) and takes from about 20 minutes "
                           "to an hour. The language chosen in step 3 goes along.");
        std::error_code ec;
        const bool made = fs::is_regular_file(androidFile(app), ec);
        ImGui::BeginDisabled(busy || otherBusy || app.files != App::Files::Ready);
        if (ImGui::Button(made ? "Remake the Android game file..." : "Make the Android game file..."))
            app.androidAskBuild = true;
        ImGui::EndDisabled();
        if (busy)
        {
            ImGui::SameLine();
            if (ImGui::Button("Cancel##android"))
            {
                job.progress.cancel = true;
                job.killTree();
            }
        }
        if (made && !busy)
        {
            ImGui::SameLine();
            if (ImGui::Button("Open its folder"))
                SDL_OpenURL(("file:///" + pathToUtf8(androidOut(app))).c_str());
            note(pathToUtf8(androidFile(app)) + " (" + humanSize(fs::file_size(androidFile(app), ec)) +
                 "). Made from your disc: copy it only to your own devices, never share it.");
        }
        if (busy)
        {
            {
                std::lock_guard lock(job.mutex);
                ImGui::TextUnformatted(job.step.c_str());
            }
            progressBar(job);
        }
        else
            drawResult(job);
        bool hasLog;
        {
            std::lock_guard lock(job.mutex);
            hasLog = !job.log.empty();
        }
        if (hasLog && ImGui::TreeNode("Android build log"))
        {
            ImGui::BeginChild("androidlog", ImVec2(0, 220), ImGuiChildFlags_Borders, ImGuiWindowFlags_HorizontalScrollbar);
            {
                std::lock_guard lock(job.mutex);
                ImGuiListClipper clip;
                clip.Begin(static_cast<int>(job.log.size()));
                while (clip.Step())
                    for (int i = clip.DisplayStart; i < clip.DisplayEnd; ++i)
                        ImGui::TextUnformatted(job.log[static_cast<size_t>(i)].c_str());
            }
            if (busy)
                ImGui::SetScrollHereY(1.0f);
            ImGui::EndChild();
            ImGui::TreePop();
        }

        if (app.androidAskBuild)
            ImGui::OpenPopup("Make the Android game file?");
        if (ImGui::BeginPopupModal("Make the Android game file?", nullptr, ImGuiWindowFlags_AlwaysAutoResize))
        {
            ImGui::TextUnformatted("The game is compiled once more, for 64-bit ARM Android, and packed with your disc's files.");
            ImGui::TextUnformatted("It is made from your disc, so it is yours alone: never upload or share it.");
            ImGui::TextUnformatted("This takes from about 20 minutes to an hour and about 4 GB of disk space.");
            if (ImGui::Button("Make it"))
            {
                app.androidAskBuild = false;
                startAndroidBuild(app, false);
                ImGui::CloseCurrentPopup();
            }
            ImGui::SameLine();
            if (ImGui::Button("Not now##android"))
            {
                app.androidAskBuild = false;
                ImGui::CloseCurrentPopup();
            }
            ImGui::EndPopup();
        }
        if (app.androidAskNdk && !busy)
            ImGui::OpenPopup("Download the Android NDK?");
        if (ImGui::BeginPopupModal("Download the Android NDK?", nullptr, ImGuiWindowFlags_AlwaysAutoResize))
        {
            ImGui::TextUnformatted("The game is compiled for Android with Google's Android NDK, which is not installed.");
            ImGui::TextWrapped("Download it now from dl.google.com into %s? About 750 MB to download and 2 GB on disk.",
                               pathToUtf8(app.root / "deps" / "android-ndk").c_str());
            ImGui::TextUnformatted("The NDK comes under Google's Android SDK License Agreement:");
            ImGui::TextLinkOpenURL("developer.android.com/studio/terms", "https://developer.android.com/studio/terms");
            ImGui::TextUnformatted("Or install the NDK yourself (r27 or later) and set ANDROID_NDK_HOME.");
            if (ImGui::Button("Accept, download and build"))
            {
                app.androidAskNdk = false;
                startAndroidBuild(app, true);
                ImGui::CloseCurrentPopup();
            }
            ImGui::SameLine();
            if (ImGui::Button("Cancel##ndk"))
            {
                app.androidAskNdk = false;
                ImGui::CloseCurrentPopup();
            }
            ImGui::EndPopup();
        }
    }

    void drawUi(App &app, SDL_Window *window)
    {
        {
            std::optional<std::pair<App::Pick, std::string>> picked;
            {
                std::lock_guard lock(app.dialogMutex);
                picked.swap(app.dialogResult);
            }
            if (picked)
            {
                if (picked->first == App::Pick::Iso)
                    startImportIso(app, pathFromUtf8(picked->second));
                else if (picked->first == App::Pick::Folder)
                    startCheckFolder(app, pathFromUtf8(picked->second));
                else
                    startInstallPack(app, picked->second);
            }
        }
        static bool wasRunning = false;
        const bool filesBusy = app.filesJob.running, buildBusy = app.buildJob.running, langBusy = app.langJob.running;
        if (wasRunning && !filesBusy)
            refreshFiles(app);
        wasRunning = filesBusy;

        const ImGuiViewport *vp = ImGui::GetMainViewport();
        ImGui::SetNextWindowPos(vp->WorkPos);
        ImGui::SetNextWindowSize(vp->WorkSize);
        ImGui::Begin("launcher", nullptr, ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoSavedSettings);

        ImGui::TextUnformatted(kTitle);
        note("You need your own copy of the game: Spectral Force Chronicle, Japanese PS2 release SLPM-65967.");
        note("An unofficial fan project, not affiliated with or endorsed by Idea Factory. Spectral Force is their "
             "trademark, named only to say which game this works with.");
        if (!app.manifestError.empty())
        {
            ImGui::TextColored(ImVec4(1, 0.4f, 0.4f, 1), "%s", app.manifestError.c_str());
            ImGui::End();
            return;
        }

        ImGui::SeparatorText("1. Game files");
        const ImVec4 colors[] = {ImVec4(0.8f, 0.8f, 0.8f, 1), ImVec4(1, 0.85f, 0.4f, 1), ImVec4(0.5f, 0.9f, 0.5f, 1), ImVec4(1, 0.5f, 0.4f, 1)};
        ImGui::TextColored(colors[static_cast<int>(app.files)], "%s", app.filesMessage.c_str());
        if (!discDir().empty())
            note(pathToUtf8(discDir()));
        ImGui::BeginDisabled(filesBusy || buildBusy || langBusy);
        if (ImGui::Button("Choose disc image (.iso)..."))
        {
            static const SDL_DialogFileFilter filters[] = {{"PS2 disc image", "iso"}, {"All files", "*"}};
            SDL_ShowOpenFileDialog(onDialog, new std::pair<App *, App::Pick>(&app, App::Pick::Iso), window, filters, 2, nullptr, false);
        }
        ImGui::SameLine();
        if (ImGui::Button("Choose disc folder..."))
            SDL_ShowOpenFolderDialog(onDialog, new std::pair<App *, App::Pick>(&app, App::Pick::Folder), window, nullptr, false);
        if (app.files == App::Files::Unchecked)
        {
            ImGui::SameLine();
            if (ImGui::Button("Check files"))
                startCheckFolder(app, discDir());
        }
        ImGui::EndDisabled();
        note("An image is copied out to " + pathToUtf8(ps2x::settings::dataDir() / "disc") + " (about 3 GB).");
        if (filesBusy)
        {
            {
                std::lock_guard lock(app.filesJob.mutex);
                ImGui::TextUnformatted(app.filesJob.label.c_str());
            }
            progressBar(app.filesJob);
            if (ImGui::Button("Cancel##files"))
                app.filesJob.progress.cancel = true;
        }
        else
            drawResult(app.filesJob);

        ImGui::SeparatorText("2. Build the game");
        if (hasBundledToolchain(app.root))
            ImGui::TextWrapped("The game's code is converted and compiled on this computer from your disc; nothing of the "
                               "game comes with this download. The compiler and tools it needs come with it (deps/toolchain). "
                               "It takes from about 15 minutes to an hour.");
        else
            ImGui::TextWrapped("The game's code is converted and compiled on this computer from your disc; nothing of the "
                               "game comes with this download. It needs Python 3, CMake and a C++ compiler, and takes from "
                               "about 15 minutes to an hour.");
        if (programBuilt())
        {
            ImGui::PushStyleColor(ImGuiCol_Text, colors[2]);
            ImGui::TextWrapped("Built: %s", pathToUtf8(programPath()).c_str());
            ImGui::PopStyleColor();
        }
        ImGui::BeginDisabled(filesBusy || buildBusy || langBusy || app.webJob.running || app.androidJob.running ||
                             app.files != App::Files::Ready);
        if (ImGui::Button(programBuilt() ? "Rebuild" : "Build"))
            startBuild(app);
        ImGui::EndDisabled();
        if (buildBusy)
        {
            ImGui::SameLine();
            if (ImGui::Button("Cancel##build"))
            {
                app.buildJob.progress.cancel = true;
                app.buildJob.killTree();
            }
            std::lock_guard lock(app.buildJob.mutex);
            ImGui::TextUnformatted(app.buildJob.step.c_str());
        }
        if (buildBusy)
            progressBar(app.buildJob);
        else
            drawResult(app.buildJob);
        bool hasLog;
        {
            std::lock_guard lock(app.buildJob.mutex);
            hasLog = !app.buildJob.log.empty();
        }
        if (hasLog && ImGui::CollapsingHeader("Build log", buildBusy ? ImGuiTreeNodeFlags_DefaultOpen : 0))
        {
            ImGui::Checkbox("Follow", &app.autoScroll);
            ImGui::BeginChild("log", ImVec2(0, ImGui::GetContentRegionAvail().y - ImGui::GetFrameHeightWithSpacing() * 3.2f),
                              ImGuiChildFlags_Borders, ImGuiWindowFlags_HorizontalScrollbar);
            {
                std::lock_guard lock(app.buildJob.mutex);
                ImGuiListClipper clip;
                clip.Begin(static_cast<int>(app.buildJob.log.size()));
                while (clip.Step())
                    for (int i = clip.DisplayStart; i < clip.DisplayEnd; ++i)
                        ImGui::TextUnformatted(app.buildJob.log[static_cast<size_t>(i)].c_str());
            }
            if (app.autoScroll && buildBusy)
                ImGui::SetScrollHereY(1.0f);
            ImGui::EndChild();
        }

        ImGui::SeparatorText("3. Language (optional)");
        {
            const auto langs = ps2x::settings::availableLanguages(langDir());
            std::string current = settings().get("game.language", "ja");
            if (std::none_of(langs.begin(), langs.end(), [&](const auto &l) { return l.code == current; }))
                current = "ja";
            ImGui::TextWrapped("The game is in Japanese. A language pack adds a translation made by someone else; none "
                               "comes with this release. A pack holds only the translated text: it is matched to your "
                               "disc and built from it here.");
            std::string currentName = "Japanese (original)";
            for (const auto &l : langs)
                if (l.code == current)
                    currentName = l.name;
            ImGui::SetNextItemWidth(260);
            ImGui::BeginDisabled(langBusy);
            if (ImGui::BeginCombo("Language", currentName.c_str()))
            {
                for (const auto &l : langs)
                    if (ImGui::Selectable(l.name.c_str(), l.code == current))
                    {
                        settings().set("game.language", l.code);
                        ps2x::settings::saveGlobal();
                    }
                ImGui::EndCombo();
            }
            for (const auto &l : langs)
            {
                if (l.code == "ja")
                    continue;
                const fs::path packIni = langDir() / pathFromUtf8(l.code) / "pack.ini";
                std::error_code ec;
                if (!fs::exists(packIni, ec))
                {
                    // Made on this computer (tools/lang): the launcher never removes or replaces it.
                    ImGui::BulletText("%s (%s), your own translation", l.name.c_str(), l.code.c_str());
                    continue;
                }
                ps2x::settings::Settings packInfo;
                packInfo.load(packIni);
                const std::string version = packInfo.get("version");
                const std::string author = packInfo.get("author");
                ImGui::BulletText("%s (%s)%s%s", l.name.c_str(), l.code.c_str(),
                                  version.empty() ? "" : (", version " + version).c_str(),
                                  author.empty() ? "" : (", by " + author).c_str());
                ImGui::SameLine();
                ImGui::PushID(l.code.c_str());
                if (ImGui::SmallButton("Remove"))
                {
                    app.removeCode = l.code;
                    ImGui::OpenPopup("remove");
                }
                if (ImGui::BeginPopupModal("remove", nullptr, ImGuiWindowFlags_AlwaysAutoResize))
                {
                    ImGui::Text("Remove %s? You can add the pack again later.", l.name.c_str());
                    if (ImGui::Button("Remove"))
                    {
                        removeLanguage(app.removeCode);
                        ImGui::CloseCurrentPopup();
                    }
                    ImGui::SameLine();
                    if (ImGui::Button("Keep"))
                        ImGui::CloseCurrentPopup();
                    ImGui::EndPopup();
                }
                ImGui::PopID();
            }
            ImGui::EndDisabled();
            ImGui::BeginDisabled(langBusy || filesBusy || app.files != App::Files::Ready);
            if (ImGui::Button("Add language pack (.sfclang)..."))
            {
                static const SDL_DialogFileFilter filters[] = {{"Language pack", "sfclang"}, {"All files", "*"}};
                SDL_ShowOpenFileDialog(onDialog, new std::pair<App *, App::Pick>(&app, App::Pick::Pack), window, filters, 2, nullptr, false);
            }
            ImGui::SetNextItemWidth(-160);
            ImGui::InputTextWithHint("##packurl", "or paste the pack's https:// address", app.packUrl, sizeof(app.packUrl));
            ImGui::SameLine();
            const bool urlOk = std::strncmp(app.packUrl, "https://", 8) == 0;
            ImGui::BeginDisabled(!urlOk);
            if (ImGui::Button("Download and add"))
                startInstallPack(app, app.packUrl);
            ImGui::EndDisabled();
            ImGui::EndDisabled();
            if (app.files != App::Files::Ready)
                note("Choose your game files first: a pack is built from them.");
            {
                std::optional<std::pair<std::string, std::string>> ask;
                {
                    std::lock_guard lock(app.dialogMutex);
                    ask = app.replaceAsk;
                }
                if (ask && !langBusy)
                {
                    if (!ImGui::IsPopupOpen("replace"))
                        ImGui::OpenPopup("replace");
                    if (ImGui::BeginPopupModal("replace", nullptr, ImGuiWindowFlags_AlwaysAutoResize))
                    {
                        ImGui::TextUnformatted(ask->second.c_str());
                        const bool yes = ImGui::Button("Replace");
                        ImGui::SameLine();
                        const bool no = ImGui::Button("Keep the installed one");
                        if (yes || no)
                        {
                            {
                                std::lock_guard lock(app.dialogMutex);
                                app.replaceAsk.reset();
                            }
                            ImGui::CloseCurrentPopup();
                            if (yes)
                                startInstallPack(app, ask->first, true);
                        }
                        ImGui::EndPopup();
                    }
                }
            }
            if (langBusy)
            {
                {
                    std::lock_guard lock(app.langJob.mutex);
                    ImGui::TextUnformatted(app.langJob.step.c_str());
                }
                progressBar(app.langJob);
            }
            else
                drawResult(app.langJob);
        }

        ImGui::SeparatorText("4. Play");
        const bool canPlay = app.files == App::Files::Ready && programBuilt() && !buildBusy && !filesBusy && !langBusy;
        ImGui::BeginDisabled(!canPlay);
        if (ImGui::Button("Play", ImVec2(200, 0)) || (canPlay && ImGui::IsKeyPressed(ImGuiKey_Enter, false)))
            app.launched = launchGame(app);
        ImGui::EndDisabled();
        note("In the game: F10 or the controller's Guide button opens the options (display, sound, controls, language); "
             "F5 / F7 save / load a state.");
        if (!app.launchError.empty())
            ImGui::TextColored(colors[3], "%s", app.launchError.c_str());
        drawWeb(app, filesBusy || buildBusy || langBusy || app.androidJob.running);
        drawAndroid(app, filesBusy || buildBusy || langBusy || app.webJob.running);
        note("Settings: " + pathToUtf8(ps2x::settings::settingsPath()));
        ImGui::End();
    }

    // ---- RecompLauncher's setup step -----------------------------------------------------------------------------
    // --prepare [--game=<iso or folder>]: no window; recomplauncher.json runs it with PS2X_CONFIG_DIR set to the
    // launcher's data folder for this game. Copies the disc to <data>/disc (checked against the manifest), builds the
    // game into <root>/game and writes <data>/prepare.done once the build is finished. Without --game it builds again
    // from the copy in <data>/disc. Prints "progress <0-1> <text>"; a wrong copy gets "wrong-input game <reason>".

    void prepareProgress(double p, const std::string &text)
    {
        std::printf("progress %.3f %s\n", std::clamp(p, 0.0, 1.0), text.c_str());
        std::fflush(stdout);
    }

    int prepareFail(const std::string &text, bool wrongInput = false)
    {
        if (wrongInput)
            std::printf("wrong-input game %s\n", text.c_str());
        else
            std::printf("%s\n", text.c_str());
        std::fflush(stdout);
        return 1;
    }

    // What a finished build depends on: this release (its launcher and recompiler) and the disc.
    std::string prepareKey(const App &app)
    {
        std::string key = "1 " + app.manifest.isoSha1;
        for (const fs::path &f : {ps2x::settings::executableDir() / (std::string("sfc-launcher") + kExe),
                                  app.root / "bin" / (std::string("ps2_recomp") + kExe),
                                  app.root / "tools" / "setup" / "build_game.py"})
        {
            std::error_code ec;
            key += " " + (fs::is_regular_file(f, ec) ? game_files::sha1File(f) : std::string("-"));
        }
        return key;
    }

    std::string readSmallFile(const fs::path &f)
    {
        std::ifstream in(f, std::ios::binary);
        std::string s((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        while (!s.empty() && (s.back() == '\n' || s.back() == '\r'))
            s.pop_back();
        return s;
    }

    // Runs a copy or check on this thread while printing its progress between `from` and `to`.
    template <typename F>
    auto withProgress(game_files::Progress &p, double from, double to, const std::string &text, F work)
    {
        std::atomic<bool> busy{true};
        std::thread ticker([&] {
            for (int t = 0; busy; ++t)
            {
                if (t % 25 == 0) // every 5 s
                {
                    const double total = double(p.total.load());
                    prepareProgress(from + (to - from) * (total > 0 ? double(p.done.load()) / total : 0.0), text);
                }
                SDL_Delay(200);
            }
        });
        auto result = work();
        busy = false;
        ticker.join();
        return result;
    }

    int prepareCommand(App &app, const std::string &gameArg)
    {
        std::string error;
        if (!game_files::loadManifest(app.manifestPath, app.manifest, error))
            return prepareFail("The launcher's data files are missing: " + error);
        const fs::path data = ps2x::settings::dataDir();
        const fs::path disc = data / "disc", part = data / "disc.part", stamp = data / "prepare.done";
        const fs::path program = app.root / "game" / (std::string("sfc-game") + kExe);
        std::error_code ec;
        fs::create_directories(data, ec);
        fs::remove_all(part, ec); // left by a copy that was cancelled

        if (!gameArg.empty())
        {
            // The cheap check first, so a wrong pick is refused before anything is copied.
            const fs::path src = pathFromUtf8(gameArg);
            const bool isFolder = fs::is_directory(src, ec);
            if (isFolder)
            {
                if (!fs::is_regular_file(src / kElf, ec))
                    return prepareFail(std::string("That folder has no ") + kElf + ". Choose the folder with the files of the Japanese disc (SLPM-65967), or its .iso.", true);
            }
            else
            {
                std::vector<game_files::IsoEntry> entries;
                if (!game_files::listIso(src, entries, error))
                {
                    if (!error.empty())
                        error[0] = static_cast<char>(std::toupper(static_cast<unsigned char>(error[0])));
                    return prepareFail(error + (error.empty() || error.back() == '.' ? "" : "."), true);
                }
                if (std::none_of(entries.begin(), entries.end(), [](const auto &e) { return e.path == kElf; }))
                    return prepareFail("That disc image is not Spectral Force Chronicle (SLPM-65967).", true);
            }

            const bool built = readSmallFile(stamp) == prepareKey(app) && fs::is_regular_file(program, ec) &&
                               game_files::quickCheck(disc, app.manifest);
            if (built)
            {
                prepareProgress(1, "Already built");
                return 0;
            }

            // Copy into disc.part, check every file, then put it in place of disc.
            game_files::Progress p;
            if (isFolder)
            {
                const auto r = withProgress(p, 0.0, 0.05, "Checking the game files", [&] { return game_files::checkFolder(src, app.manifest, p); });
                if (!r.ok)
                {
                    std::string text = "This is not an unchanged copy of " + app.manifest.title + ".";
                    if (!r.missing.empty())
                        text += " Missing: " + r.missing.front() + (r.missing.size() > 1 ? " and " + std::to_string(r.missing.size() - 1) + " more." : ".");
                    if (!r.wrong.empty())
                        text += " Different: " + r.wrong.front() + (r.wrong.size() > 1 ? " and " + std::to_string(r.wrong.size() - 1) + " more." : ".");
                    return prepareFail(text, true);
                }
                prepareProgress(0.05, "Copying the game files");
                fs::copy(src, part, fs::copy_options::recursive, ec);
                if (ec)
                    return prepareFail("Could not copy the game files: " + ec.message());
            }
            else
            {
                std::string isoSha1;
                const bool ok = withProgress(p, 0.0, 0.07, "Copying the game out of the disc image",
                                             [&] { return game_files::extractIso(src, part, p, isoSha1, error); });
                if (!ok)
                    return prepareFail("Could not copy the game out of the disc image: " + error);
                p.done = 0, p.total = 0;
                const auto r = withProgress(p, 0.07, 0.1, "Checking the game files", [&] { return game_files::checkFolder(part, app.manifest, p); });
                if (!r.ok)
                {
                    fs::remove_all(part, ec);
                    return prepareFail("This is not an unchanged copy of " + app.manifest.title + " (" +
                                           std::to_string(r.missing.size() + r.wrong.size()) + " files differ). Choose a clean dump of the disc.", true);
                }
            }
            fs::remove(stamp, ec);
            fs::remove_all(disc, ec);
            fs::rename(part, disc, ec);
            if (ec)
                return prepareFail("Could not move the game files into place: " + ec.message());
        }
        else
        {
            // Building again from the copy kept in <data>/disc.
            if (!game_files::quickCheck(disc, app.manifest))
                return prepareFail("The game files kept from the last setup are gone. Choose your copy of the game again.");
            if (readSmallFile(stamp) == prepareKey(app) && fs::is_regular_file(program, ec))
            {
                prepareProgress(1, "Already built");
                return 0;
            }
        }

        // The launcher's window and the game read the same settings (PS2X_CONFIG_DIR).
        settings().set("game.disc_dir", pathToUtf8(disc));
        settings().set("game.elf", kElf);
        settings().set("game.disc_checked", app.manifest.isoSha1);
        ps2x::settings::saveGlobal();

        fs::remove(stamp, ec); // before the build writes anything: a build cut short never looks finished
        const auto python = pythonCommand(app.root);
        if (python.empty())
            return prepareFail("Python 3 was not found. Install it, then set the game up again.");
        prepareProgress(0.1, "Building the game");
        app.buildJob.start("Building the game", [&app, python, disc](Job &job) {
            std::string built, err;
            const int code = runPython(job, python,
                                       {pathToUtf8(app.root / "tools" / "setup" / "build_game.py"), "--elf",
                                        pathToUtf8(disc / kElf), "--out", pathToUtf8(app.root / "game")},
                                       built, err);
            if (code != 0 || built.empty())
                return job.finish(false, err.empty() ? "The build failed (exit " + std::to_string(code) + ")." : err);
            job.finish(true, built);
        });
        // build_game.py's six steps, weighted by how long they take (the compile is most of it).
        static const double kWeight[6] = {0.02, 0.08, 0.05, 0.03, 0.80, 0.02};
        auto stepStart = [](int n) {
            double s = 0;
            for (int i = 0; i < n - 1 && i < 6; ++i)
                s += kWeight[i];
            return s;
        };
        int stepNo = 0;
        std::string stepText = "Building the game";
        uint64_t lastShown = 0;
        size_t shown = 0;
        auto drain = [&] {
            std::lock_guard lock(app.buildJob.mutex);
            for (; shown < app.buildJob.log.size(); ++shown)
            {
                const std::string &line = app.buildJob.log[shown];
                int n = 0, total = 0, used = 0;
                if (std::sscanf(line.c_str(), "@@step %d/%d %n", &n, &total, &used) == 2 && used > 0)
                {
                    stepNo = n, stepText = line.substr(used);
                    prepareProgress(0.1 + 0.9 * stepStart(n), stepText);
                }
                else if (line.rfind("@@", 0) != 0)
                    std::printf("%s\n", line.c_str());
            }
            const uint64_t done = app.buildJob.progress.done, total = app.buildJob.progress.total;
            if (stepNo == 5 && total > 0 && done != lastShown && (done - lastShown) * 100 >= total)
            {
                lastShown = done;
                prepareProgress(0.1 + 0.9 * (stepStart(5) + kWeight[4] * double(done) / double(total)),
                                stepText + " (" + std::to_string(done) + "/" + std::to_string(total) + ")");
            }
            std::fflush(stdout);
        };
        while (app.buildJob.running)
        {
            SDL_Delay(200);
            drain();
        }
        app.buildJob.thread.join();
        drain();
        if (!app.buildJob.success)
            return prepareFail(app.buildJob.result);
        settings().set("game.program", app.buildJob.result);
        ps2x::settings::saveGlobal();
        {
            std::ofstream outFile(stamp, std::ios::binary);
            outFile << prepareKey(app) << "\n";
            if (!outFile)
                return prepareFail("Could not write " + pathToUtf8(stamp) + ".");
        }
        prepareProgress(1, "Built");
        return 0;
    }

    // ---- command line -------------------------------------------------------------------------------------------

    int commandLine(int argc, char **argv, App &app)
    {
        const fs::path &manifestPath = app.manifestPath;
        const std::string cmd = argv[1];
        if (cmd == "--prepare" && argc <= 3)
        {
            std::string game;
            if (argc == 3)
            {
                const std::string a = argv[2];
                if (a.rfind("--game=", 0) != 0)
                    return prepareFail("usage: sfc-launcher --prepare [--game=ISO|FOLDER]");
                game = a.substr(7);
            }
            return prepareCommand(app, game);
        }
        if (cmd == "--build" && argc == 2)
        {
            // What the Build button does, without the window: builds from the saved game files, prints the log.
            std::string error;
            if (!game_files::loadManifest(manifestPath, app.manifest, error))
            {
                std::fprintf(stderr, "%s\n", error.c_str());
                return 2;
            }
            refreshFiles(app);
            if (app.files != App::Files::Ready)
            {
                std::fprintf(stderr, "game files not ready: %s\n", app.filesMessage.c_str());
                return 2;
            }
            startBuild(app);
            size_t shown = 0;
            while (app.buildJob.running || shown == 0)
            {
                SDL_Delay(200);
                std::lock_guard lock(app.buildJob.mutex);
                for (; shown < app.buildJob.log.size(); ++shown)
                    std::printf("%s\n", app.buildJob.log[shown].c_str());
                std::fflush(stdout);
                if (!app.buildJob.running && !app.buildJob.result.empty())
                    break;
            }
            app.buildJob.thread.join();
            std::lock_guard lock(app.buildJob.mutex);
            for (; shown < app.buildJob.log.size(); ++shown)
                std::printf("%s\n", app.buildJob.log[shown].c_str());
            std::printf("%s: %s\n", app.buildJob.success ? "ok" : "FAILED", app.buildJob.result.c_str());
            return app.buildJob.success ? 0 : 1;
        }
        if (cmd == "--make-web" && (argc == 2 || (argc == 3 && std::string(argv[2]) == "--install-emscripten")))
        {
            // What "Make web version" does, without the window.
            startWebBuild(app, argc == 3);
            size_t shown = 0;
            while (app.webJob.running)
            {
                SDL_Delay(200);
                std::lock_guard lock(app.webJob.mutex);
                for (; shown < app.webJob.log.size(); ++shown)
                    std::printf("%s\n", app.webJob.log[shown].c_str());
                std::fflush(stdout);
            }
            if (app.webJob.thread.joinable())
                app.webJob.thread.join();
            std::lock_guard lock(app.webJob.mutex);
            for (; shown < app.webJob.log.size(); ++shown)
                std::printf("%s\n", app.webJob.log[shown].c_str());
            if (app.webAskEmsdk)
            {
                std::printf("Emscripten is not installed (add --install-emscripten to download it)\n");
                return 3;
            }
            std::printf("%s: %s\n", app.webJob.success ? "ok" : "FAILED", app.webJob.result.c_str());
            return app.webJob.success ? 0 : 1;
        }
        if (cmd == "--make-android" && (argc == 2 || (argc == 3 && std::string(argv[2]) == "--install-ndk")))
        {
            // What "Make the Android game file" does, without the window.
            std::string error;
            if (!game_files::loadManifest(manifestPath, app.manifest, error))
            {
                std::fprintf(stderr, "%s\n", error.c_str());
                return 2;
            }
            refreshFiles(app);
            if (app.files != App::Files::Ready)
            {
                std::fprintf(stderr, "game files not ready: %s\n", app.filesMessage.c_str());
                return 2;
            }
            startAndroidBuild(app, argc == 3);
            size_t shown = 0;
            while (app.androidJob.running)
            {
                SDL_Delay(200);
                std::lock_guard lock(app.androidJob.mutex);
                for (; shown < app.androidJob.log.size(); ++shown)
                    std::printf("%s\n", app.androidJob.log[shown].c_str());
                std::fflush(stdout);
            }
            if (app.androidJob.thread.joinable())
                app.androidJob.thread.join();
            std::lock_guard lock(app.androidJob.mutex);
            for (; shown < app.androidJob.log.size(); ++shown)
                std::printf("%s\n", app.androidJob.log[shown].c_str());
            if (app.androidAskNdk)
            {
                std::printf("The Android NDK is not installed (add --install-ndk to download it; terms: "
                            "https://developer.android.com/studio/terms)\n");
                return 3;
            }
            std::printf("%s: %s\n", app.androidJob.success ? "ok" : "FAILED", app.androidJob.result.c_str());
            return app.androidJob.success ? 0 : 1;
        }
        if (cmd == "--add-language" && (argc == 3 || (argc == 4 && std::string(argv[3]) == "--replace")))
        {
            // What "Add language pack" does, without the window.
            std::string error;
            if (!game_files::loadManifest(manifestPath, app.manifest, error))
            {
                std::fprintf(stderr, "%s\n", error.c_str());
                return 2;
            }
            refreshFiles(app);
            if (app.files != App::Files::Ready)
            {
                std::fprintf(stderr, "game files not ready: %s\n", app.filesMessage.c_str());
                return 2;
            }
            startInstallPack(app, argv[2], argc == 4);
            while (app.langJob.running)
                SDL_Delay(100);
            app.langJob.thread.join();
            std::lock_guard lock(app.langJob.mutex);
            for (const auto &l : app.langJob.log)
                std::printf("%s\n", l.c_str());
            if (app.replaceAsk)
            {
                std::printf("%s (add --replace to replace it)\n", app.replaceAsk->second.c_str());
                return 3;
            }
            std::printf("%s: %s\n", app.langJob.success ? "ok" : "FAILED", app.langJob.result.c_str());
            return app.langJob.success ? 0 : 1;
        }
        if (cmd == "--hash-tree" && argc == 3)
        {
            std::vector<fs::path> files;
            for (const auto &e : fs::recursive_directory_iterator(pathFromUtf8(argv[2])))
                if (e.is_regular_file())
                    files.push_back(e.path());
            std::sort(files.begin(), files.end());
            for (const fs::path &f : files)
                std::printf("%s %llu %s\n", game_files::sha1File(f).c_str(), static_cast<unsigned long long>(fs::file_size(f)),
                            pathToUtf8(fs::relative(f, pathFromUtf8(argv[2]))).c_str());
            return 0;
        }
        game_files::Manifest m;
        std::string error;
        const bool haveManifest = game_files::loadManifest(manifestPath, m, error);
        if (!haveManifest && cmd != "--extract")
        {
            std::fprintf(stderr, "%s\n", error.c_str());
            return 2;
        }
        if (cmd == "--extract" && argc == 4)
        {
            game_files::Progress p;
            std::string sha;
            if (!game_files::extractIso(pathFromUtf8(argv[2]), pathFromUtf8(argv[3]), p, sha, error))
            {
                std::fprintf(stderr, "extract failed: %s\n", error.c_str());
                return 1;
            }
            std::printf("image sha1 %s (%s)\n", sha.c_str(), sha == m.isoSha1 ? "known good dump" : "not the known dump");
            return 0;
        }
        if (cmd == "--check" && argc == 3)
        {
            game_files::Progress p;
            const auto r = game_files::checkFolder(pathFromUtf8(argv[2]), m, p);
            for (const auto &f : r.missing)
                std::printf("missing %s\n", f.c_str());
            for (const auto &f : r.wrong)
                std::printf("different %s\n", f.c_str());
            std::printf("%s\n", r.ok ? "ok" : "FAILED");
            return r.ok ? 0 : 1;
        }
        std::fprintf(stderr, "usage: sfc-launcher [--prepare [--game=ISO|FOLDER] | --extract ISO DIR | --check DIR | --hash-tree DIR | --build | --make-web [--install-emscripten] | --add-language PACK|URL [--replace]]\n");
        return 2;
    }
}

int main(int argc, char **argv)
{
    App app;
    app.root = findRoot();
    app.manifestPath = ps2x::settings::executableDir() / "data" / "slpm_65967.sha1";
    if (std::error_code ec; !fs::exists(app.manifestPath, ec))
        app.manifestPath = app.root / "launcher" / "data" / "slpm_65967.sha1";
    if (argc > 1)
        return commandLine(argc, argv, app);
    if (!game_files::loadManifest(app.manifestPath, app.manifest, app.manifestError))
        app.manifestError = "The launcher's data files are missing: " + app.manifestError;
    else
        refreshFiles(app);

    if (!SDL_Init(SDL_INIT_VIDEO | SDL_INIT_GAMEPAD))
    {
        std::fprintf(stderr, "SDL_Init: %s\n", SDL_GetError());
        return 1;
    }
    const float scale = SDL_GetDisplayContentScale(SDL_GetPrimaryDisplay());
    const float ui = std::clamp(scale > 0 ? scale : 1.0f, 1.0f, 3.0f);
    SDL_Window *window = SDL_CreateWindow(kTitle, static_cast<int>(900 * ui), static_cast<int>(680 * ui),
                                          SDL_WINDOW_RESIZABLE | SDL_WINDOW_HIGH_PIXEL_DENSITY);
    SDL_Renderer *renderer = window ? SDL_CreateRenderer(window, nullptr) : nullptr;
    if (!renderer)
    {
        std::fprintf(stderr, "window: %s\n", SDL_GetError());
        SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR, kTitle, SDL_GetError(), nullptr);
        return 1;
    }
    SDL_SetRenderVSync(renderer, 1);
    for (const fs::path &p : {ps2x::settings::executableDir() / "data" / "icon.bmp", app.root / "launcher" / "data" / "icon.bmp"})
        if (SDL_Surface *icon = SDL_LoadBMP(pathToUtf8(p).c_str()))
        {
            SDL_SetWindowIcon(window, icon);
            SDL_DestroySurface(icon);
            break;
        }

    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImGuiIO &io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard | ImGuiConfigFlags_NavEnableGamepad;
    ImGui::StyleColorsDark();
    ImGuiStyle &style = ImGui::GetStyle();
    style.ScaleAllSizes(ui);
    style.FontScaleMain = 1.25f * ui;
    style.FrameRounding = 4.0f * ui;
    style.WindowPadding = ImVec2(18 * ui, 14 * ui);
    ImGui_ImplSDL3_InitForSDLRenderer(window, renderer);
    ImGui_ImplSDLRenderer3_Init(renderer);

    // SFC_LAUNCHER_SCREENSHOT=<file.bmp>: save one picture of the window after a second and quit (tests).
    const char *shot = std::getenv("SFC_LAUNCHER_SCREENSHOT");
    const uint64_t t0 = SDL_GetTicks();

    bool done = false;
    while (!done && !app.launched)
    {
        SDL_Event e;
        while (SDL_PollEvent(&e))
        {
            ImGui_ImplSDL3_ProcessEvent(&e);
            if (e.type == SDL_EVENT_QUIT || e.type == SDL_EVENT_WINDOW_CLOSE_REQUESTED)
                done = true;
        }
        if (SDL_GetWindowFlags(window) & SDL_WINDOW_MINIMIZED)
        {
            SDL_Delay(50);
            continue;
        }
        ImGui_ImplSDLRenderer3_NewFrame();
        ImGui_ImplSDL3_NewFrame();
        ImGui::NewFrame();
        drawUi(app, window);
        ImGui::Render();
        SDL_SetRenderScale(renderer, io.DisplayFramebufferScale.x, io.DisplayFramebufferScale.y);
        SDL_SetRenderDrawColor(renderer, 20, 22, 28, 255);
        SDL_RenderClear(renderer);
        ImGui_ImplSDLRenderer3_RenderDrawData(ImGui::GetDrawData(), renderer);
        if (shot && SDL_GetTicks() - t0 > 1500)
        {
            if (SDL_Surface *s = SDL_RenderReadPixels(renderer, nullptr))
            {
                SDL_SaveBMP(s, shot);
                SDL_DestroySurface(s);
            }
            done = true;
        }
        SDL_RenderPresent(renderer);
    }

    app.filesJob.progress.cancel = true;
    stopWebServer(app);
    ImGui_ImplSDLRenderer3_Shutdown();
    ImGui_ImplSDL3_Shutdown();
    ImGui::DestroyContext();
    SDL_DestroyRenderer(renderer);
    SDL_DestroyWindow(window);
    SDL_Quit();
    return 0;
}
