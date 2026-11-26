// Native C++ versions of game functions (names in config/function_labels.csv).
//
// Each port is a plain C++ function (namespace sfc) plus a thin adapter that unpacks guest
// registers. Once a function's callers are native too they call sfc:: directly and the adapter
// can go. A port must match the recompiled original in memory, return value, preserved registers
// AND cycles charged: guest time advances 32 cycles per backward branch, and the game's loaders
// depend on it (a native memset that charged nothing hung the game after the XPEC movie).
// tools/native/fuzz.sh checks all of that against the generated code.
#include "ps2_runtime.h"
#include "ps2_runtime_macros.h"

#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <unordered_map>

// Functions lifted automatically by tools/native/lift.py (fuzzed by tools/native/fuzz_auto.sh).
#ifndef SFC_NO_AUTO
#include "sfc_native_auto.h"
#include "sfc_native_auto_tables.inc"
#endif

namespace sfc
{
    constexpr uint32_t kEdgeCycles = 32u; // what generated code charges per backward branch
    // The byte loops of memset, memcpy and memmove are 6 instructions each. The game clears a 128 KB
    // buffer and copies files through them, hundreds of times while it loads, so 32 cycles per byte
    // made the runtime sleep for guest time a PS2 never spends (a 13 s black screen after the memory
    // card check). The EE issues them in 3 cycles; 4 leaves room for cache misses. fuzz.sh
    // (SFC_NO_AUTO) keeps the generated charge, so its cycle comparison stays exact.
#ifdef SFC_NO_AUTO
    constexpr uint32_t kByteLoopCycles = kEdgeCycles;
#else
    constexpr uint32_t kByteLoopCycles = 4u;
#endif

    struct Guest
    {
        uint8_t *rdram;
        uint8_t *at(uint32_t a) const { return rdram + (a & PS2_RAM_MASK); }
    };

    bool isRam(uint32_t a, uint32_t n)
    {
        return n == 0u || (!PS2Runtime::isSpecialAddress(a) && !PS2Runtime::isSpecialAddress(a + n - 1u) &&
                           (a & PS2_RAM_MASK) + static_cast<uint64_t>(n) <= PS2_RAM_SIZE);
    }
    // Length of a NUL-terminated guest string, or -1 when it leaves plain RAM.
    int32_t safeStrlen(const Guest &g, uint32_t a)
    {
        if (PS2Runtime::isSpecialAddress(a))
            return -1;
        const uint32_t off = a & PS2_RAM_MASK;
        const uint32_t room = PS2_RAM_SIZE - off;
        const void *p = std::memchr(g.rdram + off, 0, room);
        if (!p)
            return -1;
        const uint32_t n = static_cast<uint32_t>(static_cast<const uint8_t *>(p) - (g.rdram + off));
        return isRam(a, ((n + 16u) & ~15u) + 16u) ? static_cast<int32_t>(n) : -1;
    }
    // Backward branches of the scan loops shared by strlen/strcpy/strcat: whole aligned blocks
    // first (the first block is tested before the loop), then byte by byte.
    uint32_t scanEdges(uint32_t alignBits, uint32_t len)
    {
        const uint32_t block = (alignBits & 7u) ? 0u : (alignBits & 15u) ? 8u : 16u;
        if (block == 0u)
            return len;
        const uint32_t k = len / block;
        return (k > 1u ? k - 1u : 0u) + len % block;
    }
    uint32_t strlen(const Guest &, uint32_t s, uint32_t len, uint32_t &edges)
    {
        edges += scanEdges(s, len);
        return len;
    }
    void strcpy(const Guest &g, uint32_t d, uint32_t s, uint32_t len, uint32_t &edges)
    {
        edges += scanEdges(d | s, len);
        std::memcpy(g.at(d), g.at(s), len + 1u);
    }
    int32_t strcmp(const Guest &g, uint32_t a, uint32_t b, uint32_t &edges)
    {
        const uint32_t block = ((a | b) & 7u) ? 0u : ((a | b) & 15u) ? 8u : 16u;
        if (block != 0u && std::memcmp(g.at(a), g.at(b), block) == 0)
        {
            for (;;)
            {
                if (std::memchr(g.at(a), 0, block))
                    return 0;
                a += block;
                b += block;
                if (std::memcmp(g.at(a), g.at(b), block) != 0)
                    break;
                ++edges;
            }
        }
        for (;; ++a, ++b)
        {
            const uint8_t x = *g.at(a), y = *g.at(b);
            if (x == 0u)
                return static_cast<int32_t>(x) - y;
            ++edges;
            if (x != y)
                return static_cast<int32_t>(x) - y;
        }
    }
    uint32_t strchr(const Guest &g, uint32_t a, uint8_t c, uint32_t &edges)
    {
        const uint32_t block = (a & 7u) ? 0u : (a & 15u) ? 8u : 16u;
        if (block != 0u)
        {
            uint32_t passed = 0u;
            while (!std::memchr(g.at(a), 0, block) && !std::memchr(g.at(a), c, block))
            {
                a += block;
                ++passed;
            }
            edges += block == 16u ? passed : passed > 1u ? passed - 1u : 0u;
        }
        uint8_t v = *g.at(a);
        while (v != 0u)
        {
            ++edges;
            if (v == c)
                return a;
            v = *g.at(++a);
        }
        return c == 0u ? a : 0u;
    }
    constexpr uint32_t kCallCycles = 8u; // what generated code charges per guest call

    // Length in 16-bit units, or -1 when the string leaves plain RAM.
    int32_t safeWcslen(const Guest &g, uint32_t a)
    {
        if ((a & 1u) != 0u)
            return -1;
        for (uint32_t n = 0u; n < 0x10000u; ++n)
        {
            if (!isRam(a + n * 2u, 2u))
                return -1;
            uint16_t c;
            std::memcpy(&c, g.at(a + n * 2u), 2u);
            if (c == 0u)
                return static_cast<int32_t>(n);
        }
        return -1;
    }
    uint16_t load16(const Guest &g, uint32_t a)
    {
        uint16_t v;
        std::memcpy(&v, g.at(a), 2u);
        return v;
    }
    uint32_t wcslenEdges(uint32_t n) { return n >= 1u ? (n - 1u) / 2u : 0u; }
    uint32_t memcpyEdges(uint32_t d, uint32_t s, uint32_t n)
    {
        uint32_t e = 0u;
        if (n >= 32u && ((d | s) & 15u) == 0u)
        {
            const uint32_t eights = (n % 32u) / 8u;
            e = n / 32u - 1u + (eights > 1u ? eights - 1u : 0u);
            n %= 8u;
        }
        return e + (n > 1u ? n - 1u : 0u);
    }
    // Copies `len` wide characters plus the terminator.
    void wcscpy(const Guest &g, uint32_t d, uint32_t s, uint32_t len)
    {
        std::memcpy(g.at(d), g.at(s), len * 2u);
        std::memset(g.at(d + len * 2u), 0, 2u);
    }
    int32_t wcscmp(const Guest &g, uint32_t a, uint32_t b, uint32_t &edges)
    {
        for (;;)
        {
            const uint16_t x = load16(g, a), y = load16(g, b);
            if (x == 0u && y == 0u)
                return 0;
            ++edges;
            if (x != y)
                return static_cast<int32_t>(x) - y;
            a += 2u;
            b += 2u;
        }
    }
    uint32_t wcschr(const Guest &g, uint32_t s, uint16_t c, uint32_t &edges)
    {
        for (uint16_t v = load16(g, s); v != 0u;)
        {
            if (v == c)
                return s;
            s += 2u;
            v = load16(g, s);
            if (v != 0u)
                ++edges;
        }
        return 0u;
    }
    uint32_t strstr(const Guest &g, uint32_t hay, uint32_t needle, uint32_t &edges)
    {
        if (*g.at(hay) == 0u)
            return *g.at(needle) == 0u ? hay : 0u;
        for (;;)
        {
            if (*g.at(needle) == 0u)
            {
                ++edges;
                return hay;
            }
            if (*g.at(hay) == *g.at(needle))
            {
                for (uint32_t i = 1u;; ++i)
                {
                    if (*g.at(needle + i) == 0u)
                    {
                        ++edges;
                        return hay;
                    }
                    if (*g.at(hay + i) != *g.at(needle + i))
                        break;
                    ++edges;
                }
            }
            ++hay;
            if (*g.at(hay) == 0u)
                return 0u;
            ++edges;
        }
    }
    // strtok_r: returns the token or 0 and updates `save`.
    uint32_t strtok(const Guest &g, uint32_t s, uint32_t delim, uint32_t &save, uint32_t &edges)
    {
        if (s == 0u && (s = save) == 0u)
            return 0u;
        for (;;) // skip leading delimiters
        {
            const uint8_t c = *g.at(s);
            uint32_t d = delim;
            while (*g.at(d) != 0u && *g.at(d) != c)
            {
                ++d;
                if (*g.at(d) != 0u)
                    ++edges;
            }
            if (*g.at(d) == 0u)
                break;
            ++edges;
            ++s;
        }
        if (*g.at(s) == 0u)
        {
            save = 0u;
            return 0u;
        }
        const uint32_t token = s++;
        for (;; ++s)
        {
            const uint8_t c = *g.at(s);
            for (uint32_t d = delim;; ++d)
            {
                const uint8_t v = *g.at(d);
                if (v == c)
                {
                    if (v != 0u)
                        *g.at(s) = 0u;
                    save = v != 0u ? s + 1u : 0u;
                    return token;
                }
                ++edges; // next delimiter, or next character after the last delimiter
                if (v == 0u)
                    break;
            }
        }
    }

    // UI quads: 3 or 4 vertices of 0x40 bytes; x/y/z at 0, colour floats at 0x20, u/v at 0x10.
    void setQuadPositions(const Guest &g, uint32_t verts, float x0, float y0, float x1, float y1, uint32_t count)
    {
        const float xs[2] = {x0, x1}, ys[2] = {y0, y1}, rhw = 10.0f;
        const uint32_t zero = 0u;
        for (uint32_t i = 0; i < count; ++i)
        {
            const uint32_t v = verts + i * 0x40u;
            std::memcpy(g.at(v), &xs[i & 1u], 4u);
            std::memcpy(g.at(v + 4u), &ys[i >> 1], 4u);
            std::memcpy(g.at(v + 8u), &zero, 4u);
            std::memcpy(g.at(v + 0x18u), &rhw, 4u);
        }
    }
    void setQuadColor(const Guest &g, uint32_t verts, uint8_t a, uint8_t r, uint8_t gr, uint8_t b, uint32_t count)
    {
        const float rgba[4] = {static_cast<float>(r), static_cast<float>(gr), static_cast<float>(b), static_cast<float>(a)};
        for (uint32_t i = 0; i < count; ++i)
            std::memcpy(g.at(verts + 0x20u + i * 0x40u), rgba, sizeof(rgba));
    }
}

namespace
{
    using Fn = PS2Runtime::RecompiledFunction;
    Fn g_memset, g_memcpy, g_memmove, g_strlen, g_strcpy, g_strcmp, g_strchr, g_quadColor, g_quadUv;

    inline void finish(R5900Context *ctx, PS2Runtime *runtime, uint32_t edges)
    {
        ctx->pc = GPR_U32(ctx, 31);
        if (edges != 0u)
            (void)runtime->eeCheckpointDue(edges * sfc::kEdgeCycles);
    }
    // Byte loops charge in slices so vblank and friends still interrupt a long fill or copy at
    // (almost) the same point as the original loop would.
    constexpr uint32_t kSlice = 256u;

    // Runs `n` bytes; step(i, count). Returns bytes done; `due` set when the thread must yield.
    template <class Step>
    uint32_t byteLoop(PS2Runtime *runtime, uint32_t n, bool &due, Step step)
    {
        uint32_t done = 0u;
        due = false;
        while (done < n)
        {
            const uint32_t c = n - done < kSlice ? n - done : kSlice;
            step(done, c);
            done += c;
            const uint32_t edges = done == n ? c - 1u : c;
            if (edges != 0u && runtime->eeCheckpointDue(edges * sfc::kByteLoopCycles) && done < n)
            {
                due = true;
                break;
            }
        }
        return done;
    }

    void memsetBytes(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t d, uint32_t n)
    {
        const sfc::Guest g{rdram};
        const int v = static_cast<int>(GPR_U32(ctx, 5) & 0xFFu);
        bool due;
        const uint32_t done = byteLoop(runtime, n, due, [&](uint32_t i, uint32_t c) { std::memset(g.at(d + i), v, c); });
        if (due)
        {
            SET_GPR_S32(ctx, 3, static_cast<int32_t>(d + done));
            SET_GPR_S32(ctx, 6, static_cast<int32_t>(n - done - 1u));
            SET_GPR_S32(ctx, 2, -1);
            ctx->pc = 0x1DC308u;
            return;
        }
        SET_GPR_U64(ctx, 2, GPR_U64(ctx, 4));
        ctx->pc = GPR_U32(ctx, 31);
    }
    void nativeMemset(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t d = GPR_U32(ctx, 4), n = GPR_U32(ctx, 6);
        if (!sfc::isRam(d, n))
            return g_memset(rdram, ctx, runtime);
        const sfc::Guest g{rdram};
        uint32_t wide = 0u;
        if (n >= 8u && (d & 15u) == 0u)
        {
            const uint32_t blocks = n / 32u, eights = (n % 32u) / 8u;
            wide = n & ~7u;
            std::memset(g.at(d), static_cast<int>(GPR_U32(ctx, 5) & 0xFFu), wide);
            const uint32_t edges = (blocks > 1u ? blocks - 1u : 0u) + eights;
            if (edges != 0u)
                (void)runtime->eeCheckpointDue(edges * sfc::kEdgeCycles);
        }
        memsetBytes(rdram, ctx, runtime, d + wide, n - wide);
    }
    void nativeMemsetResume(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t d = GPR_U32(ctx, 3), n = GPR_U32(ctx, 6) + 1u;
        if (n == 0u || !sfc::isRam(d, n))
            return g_memset(rdram, ctx, runtime); // the original resumes at ctx->pc
        memsetBytes(rdram, ctx, runtime, d, n);
    }

    // Shared tail of memcpy/memmove(forward). Guest loop state: a1 src, v1 dst, a2 left-1, a0 -1, t0 dst0.
    void copyBytes(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t d, uint32_t s, uint32_t n, uint32_t loopPc)
    {
        const sfc::Guest g{rdram};
        bool due;
        const uint32_t done = byteLoop(runtime, n, due, [&](uint32_t i, uint32_t c) {
            uint8_t *dst = g.at(d + i);
            const uint8_t *src = g.at(s + i);
            for (uint32_t k = 0; k < c; ++k) // ascending bytes: overlapping copies smear like the guest's
                dst[k] = src[k];
        });
        if (due)
        {
            SET_GPR_S32(ctx, 5, static_cast<int32_t>(s + done));
            SET_GPR_S32(ctx, 3, static_cast<int32_t>(d + done));
            SET_GPR_S32(ctx, 6, static_cast<int32_t>(n - done - 1u));
            SET_GPR_S32(ctx, 4, -1);
            ctx->pc = loopPc;
            return;
        }
        SET_GPR_U64(ctx, 2, GPR_U64(ctx, 8));
        ctx->pc = GPR_U32(ctx, 31);
    }
    void copyForward(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t loopPc)
    {
        const uint32_t d = GPR_U32(ctx, 4), s = GPR_U32(ctx, 5), n = GPR_U32(ctx, 6);
        const sfc::Guest g{rdram};
        SET_GPR_U64(ctx, 8, GPR_U64(ctx, 4));
        uint32_t wide = 0u;
        if (n >= 32u && ((s | d) & 15u) == 0u)
        {
            const uint32_t blocks = n / 32u, eights = (n % 32u) / 8u;
            wide = n & ~7u;
            uint32_t i = 0u;
            for (; i < blocks * 32u; i += 16u)
                std::memmove(g.at(d + i), g.at(s + i), 16u);
            for (; i < wide; i += 8u)
                std::memmove(g.at(d + i), g.at(s + i), 8u);
            const uint32_t edges = blocks - 1u + (eights > 1u ? eights - 1u : 0u);
            if (edges != 0u)
                (void)runtime->eeCheckpointDue(edges * sfc::kEdgeCycles);
        }
        copyBytes(rdram, ctx, runtime, d + wide, s + wide, n - wide, loopPc);
    }
    void nativeMemcpy(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t n = GPR_U32(ctx, 6);
        if (!sfc::isRam(GPR_U32(ctx, 4), n) || !sfc::isRam(GPR_U32(ctx, 5), n))
            return g_memcpy(rdram, ctx, runtime);
        copyForward(rdram, ctx, runtime, 0x1DC154u);
    }
    void nativeMemmove(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t d = GPR_U32(ctx, 4), s = GPR_U32(ctx, 5), n = GPR_U32(ctx, 6);
        // Overlapping backward copies keep the original (rare).
        if (!sfc::isRam(d, n) || !sfc::isRam(s, n) || (s < d && d < s + n))
            return g_memmove(rdram, ctx, runtime);
        copyForward(rdram, ctx, runtime, 0x1DC250u);
    }
    template <Fn *Original, uint32_t LoopPc>
    void nativeCopyResume(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t d = GPR_U32(ctx, 3), s = GPR_U32(ctx, 5), n = GPR_U32(ctx, 6) + 1u;
        if (n == 0u || !sfc::isRam(d, n) || !sfc::isRam(s, n))
            return (*Original)(rdram, ctx, runtime);
        copyBytes(rdram, ctx, runtime, d, s, n, LoopPc);
    }

    void nativeStrlen(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const sfc::Guest g{rdram};
        const uint32_t s = GPR_U32(ctx, 4);
        const int32_t len = sfc::safeStrlen(g, s);
        if (len < 0)
            return g_strlen(rdram, ctx, runtime);
        uint32_t edges = 0u;
        SET_GPR_S32(ctx, 2, static_cast<int32_t>(sfc::strlen(g, s, static_cast<uint32_t>(len), edges)));
        finish(ctx, runtime, edges);
    }
    void nativeStrcpy(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const sfc::Guest g{rdram};
        const uint32_t d = GPR_U32(ctx, 4), s = GPR_U32(ctx, 5);
        const int32_t len = sfc::safeStrlen(g, s);
        const uint32_t n = static_cast<uint32_t>(len) + 1u;
        const uint32_t od = d & PS2_RAM_MASK, os = s & PS2_RAM_MASK;
        if (len < 0 || !sfc::isRam(d, n) || (od < os + n && os < od + n))
            return g_strcpy(rdram, ctx, runtime);
        uint32_t edges = 0u;
        sfc::strcpy(g, d, s, static_cast<uint32_t>(len), edges);
        SET_GPR_U64(ctx, 2, GPR_U64(ctx, 4));
        finish(ctx, runtime, edges);
    }
    void nativeStrcmp(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const sfc::Guest g{rdram};
        const uint32_t a = GPR_U32(ctx, 4), b = GPR_U32(ctx, 5);
        if (sfc::safeStrlen(g, a) < 0 || sfc::safeStrlen(g, b) < 0)
            return g_strcmp(rdram, ctx, runtime);
        uint32_t edges = 0u;
        SET_GPR_S32(ctx, 2, sfc::strcmp(g, a, b, edges));
        finish(ctx, runtime, edges);
    }
    void nativeStrchr(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const sfc::Guest g{rdram};
        const uint32_t a = GPR_U32(ctx, 4);
        if (sfc::safeStrlen(g, a) < 0)
            return g_strchr(rdram, ctx, runtime);
        uint32_t edges = 0u;
        SET_GPR_S32(ctx, 2, static_cast<int32_t>(sfc::strchr(g, a, static_cast<uint8_t>(GPR_U32(ctx, 5)), edges)));
        finish(ctx, runtime, edges);
    }
    void nativeSetQuadColor(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t v = GPR_U32(ctx, 5), count = GPR_U32(ctx, 10);
        if ((count != 3u && count != 4u) || !sfc::isRam(v, 0x100u))
            return g_quadColor(rdram, ctx, runtime);
        sfc::setQuadColor(sfc::Guest{rdram}, v, static_cast<uint8_t>(GPR_U32(ctx, 6)), static_cast<uint8_t>(GPR_U32(ctx, 7)),
                          static_cast<uint8_t>(GPR_U32(ctx, 8)), static_cast<uint8_t>(GPR_U32(ctx, 9)), count);
        finish(ctx, runtime, 0u);
    }
    // SetQuadTexCoords(this, verts, count, u0, v0, u1, v1): f12 u0, f13 v0, f14 u1, f15 v1.
    void nativeSetQuadTexCoords(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t v = GPR_U32(ctx, 5), count = GPR_U32(ctx, 6);
        if ((count != 3u && count != 4u) || !sfc::isRam(v, 0x100u))
            return g_quadUv(rdram, ctx, runtime);
        const sfc::Guest g{rdram};
        const auto put = [&](uint32_t off, float f) { std::memcpy(g.at(v + off), &f, 4u); };
        const float u0 = ctx->f[12], v0 = ctx->f[13], u1 = ctx->f[14], v1 = ctx->f[15];
        put(0x10u, u0);
        put(0x14u, v0);
        put(0x50u, u1);
        put(0x54u, v0);
        put(0x90u, u0);
        put(0x94u, v1);
        if (count == 4u)
        {
            put(0xD0u, u1);
            put(0xD4u, v1);
        }
        finish(ctx, runtime, 0u);
    }

    // ---- batch 2 ----
    constexpr uint32_t kReentPtr = 0x31686Cu; // newlib _impure_ptr; strtok state at +0x5C
    Fn g_strtokR, g_strtok, g_wcslen, g_wcscpy, g_wcscat, g_wcscmp, g_wcschr, g_strstr, g_quadPos;
    Fn g_rbBeginPut, g_rbEndPut, g_rbBeginGet, g_rbEndGet, g_rbReset;
    Fn g_vdGetState, g_vdSetState, g_vdAbort, g_vdReset, g_voReset, g_voIsFull, g_voIsEmpty, g_voGetTag, g_voDec;
    Fn g_setNextScreen, g_vertexX, g_vertexY;

    inline void finishCycles(R5900Context *ctx, PS2Runtime *runtime, uint32_t cycles)
    {
        ctx->pc = GPR_U32(ctx, 31);
        if (cycles != 0u)
            (void)runtime->eeCheckpointDue(cycles);
    }
    inline uint32_t ld32(const sfc::Guest &g, uint32_t a)
    {
        uint32_t v;
        std::memcpy(&v, g.at(a), 4u);
        return v;
    }
    inline void st32(const sfc::Guest &g, uint32_t a, uint32_t v) { std::memcpy(g.at(a), &v, 4u); }
    inline bool ram4(uint32_t a, uint32_t n) { return (a & 3u) == 0u && sfc::isRam(a, n); }

    bool strtokImpl(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t saveAddr, uint32_t extraCycles)
    {
        const sfc::Guest g{rdram};
        const uint32_t s = GPR_U32(ctx, 4), delim = GPR_U32(ctx, 5);
        if (!ram4(saveAddr, 4u))
            return false;
        uint32_t save = ld32(g, saveAddr);
        const uint32_t start = s != 0u ? s : save;
        if ((start != 0u && sfc::safeStrlen(g, start) < 0) || sfc::safeStrlen(g, delim) < 0)
            return false;
        uint32_t edges = 0u;
        const bool noString = start == 0u; // the original leaves the saved pointer alone then
        const uint32_t token = sfc::strtok(g, s, delim, save, edges);
        if (!noString)
            st32(g, saveAddr, save);
        SET_GPR_S32(ctx, 2, static_cast<int32_t>(token));
        finishCycles(ctx, runtime, edges * sfc::kEdgeCycles + extraCycles);
        return true;
    }
    void nativeStrtokR(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (!strtokImpl(rdram, ctx, runtime, GPR_U32(ctx, 6), 0u))
            g_strtokR(rdram, ctx, runtime);
    }
    void nativeStrtok(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t reent = ld32(sfc::Guest{rdram}, kReentPtr);
        if (!strtokImpl(rdram, ctx, runtime, reent + 0x5Cu, sfc::kCallCycles))
            g_strtok(rdram, ctx, runtime);
    }
    void nativeWcslen(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const int32_t n = sfc::safeWcslen(sfc::Guest{rdram}, GPR_U32(ctx, 4));
        if (n < 0)
            return g_wcslen(rdram, ctx, runtime);
        SET_GPR_S32(ctx, 2, n);
        finish(ctx, runtime, sfc::wcslenEdges(static_cast<uint32_t>(n)));
    }
    // Shared by wcscpy and wcscat (which appends at `to`).
    bool wideCopy(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, uint32_t to, uint32_t from, uint32_t cycles)
    {
        const sfc::Guest g{rdram};
        const int32_t n = sfc::safeWcslen(g, from);
        const uint32_t bytes = (static_cast<uint32_t>(n) + 1u) * 2u;
        const uint32_t od = to & PS2_RAM_MASK, os = from & PS2_RAM_MASK;
        if (n < 0 || (to & 1u) != 0u || !sfc::isRam(to, bytes) || (od < os + bytes && os < od + bytes))
            return false;
        sfc::wcscpy(g, to, from, static_cast<uint32_t>(n));
        SET_GPR_U64(ctx, 2, GPR_U64(ctx, 4));
        finishCycles(ctx, runtime, cycles + (sfc::wcslenEdges(static_cast<uint32_t>(n)) + sfc::memcpyEdges(to, from, static_cast<uint32_t>(n) * 2u)) * sfc::kEdgeCycles);
        return true;
    }
    void nativeWcscpy(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        if (!wideCopy(rdram, ctx, runtime, GPR_U32(ctx, 4), GPR_U32(ctx, 5), 2u * sfc::kCallCycles))
            g_wcscpy(rdram, ctx, runtime);
    }
    void nativeWcscat(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t d = GPR_U32(ctx, 4);
        const int32_t n = sfc::safeWcslen(sfc::Guest{rdram}, d);
        const uint32_t s = GPR_U32(ctx, 5);
        const bool overlap = n >= 0 && (s & PS2_RAM_MASK) >= (d & PS2_RAM_MASK) && (s & PS2_RAM_MASK) <= (d & PS2_RAM_MASK) + static_cast<uint32_t>(n) * 2u;
        if (n < 0 || overlap ||
            !wideCopy(rdram, ctx, runtime, d + static_cast<uint32_t>(n) * 2u, s, 3u * sfc::kCallCycles + sfc::wcslenEdges(static_cast<uint32_t>(n)) * sfc::kEdgeCycles))
            g_wcscat(rdram, ctx, runtime);
    }
    void nativeWcscmp(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const sfc::Guest g{rdram};
        if (sfc::safeWcslen(g, GPR_U32(ctx, 4)) < 0 || sfc::safeWcslen(g, GPR_U32(ctx, 5)) < 0)
            return g_wcscmp(rdram, ctx, runtime);
        uint32_t edges = 0u;
        SET_GPR_S32(ctx, 2, sfc::wcscmp(g, GPR_U32(ctx, 4), GPR_U32(ctx, 5), edges));
        finish(ctx, runtime, edges);
    }
    void nativeWcschr(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const sfc::Guest g{rdram};
        if (sfc::safeWcslen(g, GPR_U32(ctx, 4)) < 0)
            return g_wcschr(rdram, ctx, runtime);
        uint32_t edges = 0u;
        SET_GPR_S32(ctx, 2, static_cast<int32_t>(sfc::wcschr(g, GPR_U32(ctx, 4), static_cast<uint16_t>(GPR_U32(ctx, 5)), edges)));
        finish(ctx, runtime, edges);
    }
    void nativeStrstr(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const sfc::Guest g{rdram};
        if (sfc::safeStrlen(g, GPR_U32(ctx, 4)) < 0 || sfc::safeStrlen(g, GPR_U32(ctx, 5)) < 0)
            return g_strstr(rdram, ctx, runtime);
        uint32_t edges = 0u;
        SET_GPR_S32(ctx, 2, static_cast<int32_t>(sfc::strstr(g, GPR_U32(ctx, 4), GPR_U32(ctx, 5), edges)));
        finish(ctx, runtime, edges);
    }
    // SetQuadPositions(this, verts, count, x0, y0, x1, y1): calls SetVertexX/Y once per vertex each.
    void nativeSetQuadPositions(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t v = GPR_U32(ctx, 5), count = GPR_U32(ctx, 6);
        if ((count != 3u && count != 4u) || !ram4(v, 0x100u))
            return g_quadPos(rdram, ctx, runtime);
        sfc::setQuadPositions(sfc::Guest{rdram}, v, ctx->f[12], ctx->f[13], ctx->f[14], ctx->f[15], count);
        finishCycles(ctx, runtime, 2u * count * sfc::kCallCycles);
    }
    template <Fn *Original, uint32_t Offset>
    void nativeStoreFloat(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t a = GPR_U32(ctx, 4) + Offset;
        if (!ram4(a, 4u))
            return (*Original)(rdram, ctx, runtime);
        std::memcpy(sfc::Guest{rdram}.at(a), &ctx->f[12], 4u);
        finish(ctx, runtime, 0u);
    }
    // Movie read ring: 0x50000 data bytes, then put offset / byte count / size.
    constexpr uint32_t kRingBytes = 0x50000u;
    template <Fn *Original, class Body>
    void ring(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, Body body)
    {
        const sfc::Guest g{rdram};
        const uint32_t rb = GPR_U32(ctx, 4), st = rb + kRingBytes;
        if (!ram4(st, 12u) || ld32(g, st + 8u) == 0u || !body(g, rb, st))
            return (*Original)(rdram, ctx, runtime);
        finish(ctx, runtime, 0u);
    }
    inline int32_t wrapMod(uint32_t num, uint32_t den)
    {
        return static_cast<int32_t>(static_cast<int64_t>(static_cast<int32_t>(num)) % static_cast<int32_t>(den));
    }
    void nativeRbBeginPut(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        ring<&g_rbBeginPut>(rdram, ctx, runtime, [&](const sfc::Guest &g, uint32_t rb, uint32_t st) {
            const uint32_t room = ld32(g, st + 8u) - ld32(g, st + 4u), out = GPR_U32(ctx, 5);
            if (room != 0u)
            {
                if (!ram4(out, 4u))
                    return false;
                st32(g, out, rb + ld32(g, st));
            }
            SET_GPR_S32(ctx, 2, static_cast<int32_t>(room));
            return true;
        });
    }
    void nativeRbEndPut(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        ring<&g_rbEndPut>(rdram, ctx, runtime, [&](const sfc::Guest &g, uint32_t, uint32_t st) {
            const uint32_t size = ld32(g, st + 8u), count = ld32(g, st + 4u);
            int32_t n = static_cast<int32_t>(size - count);
            if (GPR_S32(ctx, 5) < n)
                n = GPR_S32(ctx, 5);
            st32(g, st + 4u, count + static_cast<uint32_t>(n));
            st32(g, st, static_cast<uint32_t>(wrapMod(ld32(g, st) + static_cast<uint32_t>(n), size)));
            SET_GPR_S32(ctx, 2, n);
            return true;
        });
    }
    void nativeRbBeginGet(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        ring<&g_rbBeginGet>(rdram, ctx, runtime, [&](const sfc::Guest &g, uint32_t rb, uint32_t st) {
            const uint32_t count = ld32(g, st + 4u), size = ld32(g, st + 8u), out = GPR_U32(ctx, 5);
            if (count != 0u)
            {
                if (!ram4(out, 4u))
                    return false;
                st32(g, out, rb + static_cast<uint32_t>(wrapMod(ld32(g, st) - count + size, size)));
            }
            SET_GPR_S32(ctx, 2, static_cast<int32_t>(count));
            return true;
        });
    }
    void nativeRbEndGet(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        ring<&g_rbEndGet>(rdram, ctx, runtime, [&](const sfc::Guest &g, uint32_t, uint32_t st) {
            const int32_t count = static_cast<int32_t>(ld32(g, st + 4u));
            const int32_t n = GPR_S32(ctx, 5) < count ? GPR_S32(ctx, 5) : count;
            st32(g, st + 4u, static_cast<uint32_t>(count) - static_cast<uint32_t>(n));
            SET_GPR_S32(ctx, 2, n);
            return true;
        });
    }
    void nativeRbReset(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const uint32_t st = GPR_U32(ctx, 4) + kRingBytes;
        if (!ram4(st, 12u))
            return g_rbReset(rdram, ctx, runtime);
        const sfc::Guest g{rdram};
        st32(g, st, 0u);
        st32(g, st + 4u, 0u);
        st32(g, st + 8u, kRingBytes);
        finish(ctx, runtime, 0u);
    }
    // Small accessors on one object in $a0: body(guest, object).
    template <Fn *Original, uint32_t Size, class Body>
    void object(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime, Body body, uint32_t cycles = 0u)
    {
        const uint32_t o = GPR_U32(ctx, 4);
        if (!ram4(o, Size))
            return (*Original)(rdram, ctx, runtime);
        body(sfc::Guest{rdram}, o);
        finishCycles(ctx, runtime, cycles);
    }
#define SFC_ACCESSOR(NAME, ORIGINAL, SIZE, ...)                                         \
    void NAME(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)                   \
    {                                                                                   \
        object<&ORIGINAL, SIZE>(rdram, ctx, runtime, [&](const sfc::Guest &g, uint32_t o) __VA_ARGS__); \
    }
    SFC_ACCESSOR(nativeVdGetState, g_vdGetState, 0xACu, { SET_GPR_S32(ctx, 2, static_cast<int32_t>(ld32(g, o + 0xA8u))); })
    SFC_ACCESSOR(nativeVdSetState, g_vdSetState, 0xACu, { SET_GPR_S32(ctx, 2, static_cast<int32_t>(ld32(g, o + 0xA8u))); st32(g, o + 0xA8u, GPR_U32(ctx, 5)); })
    SFC_ACCESSOR(nativeVdAbort, g_vdAbort, 0xACu, { st32(g, o + 0xA8u, 1u); SET_GPR_S32(ctx, 2, 1); })
    SFC_ACCESSOR(nativeVdReset, g_vdReset, 0xB8u, { st32(g, o + 0xB4u, 0u); st32(g, o + 0xA8u, 0u); st32(g, o + 0xB0u, 0u); })
    SFC_ACCESSOR(nativeVoReset, g_voReset, 0x14u, { st32(g, o + 0xCu, 0u); st32(g, o + 8u, 0u); })
    SFC_ACCESSOR(nativeVoIsFull, g_voIsFull, 0x14u, { SET_GPR_S32(ctx, 2, ld32(g, o + 0xCu) == ld32(g, o + 0x10u)); })
    SFC_ACCESSOR(nativeVoIsEmpty, g_voIsEmpty, 0x14u, { SET_GPR_S32(ctx, 2, ld32(g, o + 0xCu) == 0u); })
    SFC_ACCESSOR(nativeVoDec, g_voDec, 0x14u, { const int32_t n = static_cast<int32_t>(ld32(g, o + 0xCu)); if (n > 0) st32(g, o + 0xCu, static_cast<uint32_t>(n - 1)); })
    SFC_ACCESSOR(nativeSetNextScreen, g_setNextScreen, 0xCu, { st32(g, o + 8u, GPR_U32(ctx, 5)); })
    // voBufGetTag: oldest filled 12-byte tag, or 0. Calls voBufIsEmpty.
    void nativeVoGetTag(uint8_t *rdram, R5900Context *ctx, PS2Runtime *runtime)
    {
        const sfc::Guest g{rdram};
        const uint32_t o = GPR_U32(ctx, 4);
        if (!ram4(o, 0x14u) || (ld32(g, o + 0xCu) != 0u && ld32(g, o + 0x10u) == 0u))
            return g_voGetTag(rdram, ctx, runtime);
        const uint32_t count = ld32(g, o + 0xCu), size = ld32(g, o + 0x10u);
        const uint32_t tag = count == 0u ? 0u : ld32(g, o + 4u) + 12u * static_cast<uint32_t>(wrapMod(ld32(g, o + 8u) - count + size, size));
        SET_GPR_S32(ctx, 2, static_cast<int32_t>(tag));
        finishCycles(ctx, runtime, sfc::kCallCycles);
    }
}

struct SfcNativePort
{
    uint32_t address;
    PS2Runtime::RecompiledFunction fn;
    PS2Runtime::RecompiledFunction *original; // filled in from the function table
    const char *name;
};
// Resume entries (mid-function addresses) share the original slot of their function.
SfcNativePort g_sfcNativePorts[] = {
    {0x1DC270u, &nativeMemset, &g_memset, "libc_memset"},
    {0x1DC308u, &nativeMemsetResume, &g_memset, "libc_memset+resume"},
    {0x1DC0C8u, &nativeMemcpy, &g_memcpy, "libc_memcpy"},
    {0x1DC154u, &nativeCopyResume<&g_memcpy, 0x1DC154u>, &g_memcpy, "libc_memcpy+resume"},
    {0x1DC174u, &nativeMemmove, &g_memmove, "libc_memmove"},
    {0x1DC250u, &nativeCopyResume<&g_memmove, 0x1DC250u>, &g_memmove, "libc_memmove+resume"},
    {0x1DC85Cu, &nativeStrlen, &g_strlen, "libc_strlen"},
    {0x1DC744u, &nativeStrcpy, &g_strcpy, "libc_strcpy"},
    {0x1DC5F8u, &nativeStrcmp, &g_strcmp, "libc_strcmp"},
    {0x1DC458u, &nativeStrchr, &g_strchr, "libc_strchr"},
    {0x1CDF28u, &nativeSetQuadColor, &g_quadColor, "SetQuadColor"},
    {0x1CDE20u, &nativeSetQuadTexCoords, &g_quadUv, "SetQuadTexCoords"},
    {0x1E01D8u, &nativeStrtokR, &g_strtokR, "libc_strtok_r"},
    {0x1E01B0u, &nativeStrtok, &g_strtok, "libc_strtok"},
    {0x1E0460u, &nativeWcslen, &g_wcslen, "libc_wcslen"},
    {0x1E0400u, &nativeWcscpy, &g_wcscpy, "libc_wcscpy"},
    {0x1E02F8u, &nativeWcscat, &g_wcscat, "libc_wcscat"},
    {0x1E03A8u, &nativeWcscmp, &g_wcscmp, "libc_wcscmp"},
    {0x1E0370u, &nativeWcschr, &g_wcschr, "libc_wcschr"},
    {0x1E0138u, &nativeStrstr, &g_strstr, "libc_strstr"},
    {0x1CDC88u, &nativeSetQuadPositions, &g_quadPos, "SetQuadPositions"},
    {0x10DA48u, &nativeStoreFloat<&g_vertexX, 0u>, &g_vertexX, "SetVertexX"},
    {0x10DA50u, &nativeStoreFloat<&g_vertexY, 4u>, &g_vertexY, "SetVertexY"},
    {0x2EEF08u, &nativeRbBeginPut, &g_rbBeginPut, "readBufBeginPut"},
    {0x2EEF38u, &nativeRbEndPut, &g_rbEndPut, "readBufEndPut"},
    {0x2EEF80u, &nativeRbBeginGet, &g_rbBeginGet, "readBufBeginGet"},
    {0x2EEFC8u, &nativeRbEndGet, &g_rbEndGet, "readBufEndGet"},
    {0x2EEFF0u, &nativeRbReset, &g_rbReset, "readBufReset"},
    {0x2ECDA0u, &nativeVdGetState, &g_vdGetState, "videoDecGetState"},
    {0x2ECDA8u, &nativeVdSetState, &g_vdSetState, "videoDecSetState"},
    {0x2ECD90u, &nativeVdAbort, &g_vdAbort, "videoDecAbort"},
    {0x2ECD40u, &nativeVdReset, &g_vdReset, "videoDecReset"},
    {0x2ED6C0u, &nativeVoReset, &g_voReset, "voBufReset"},
    {0x2ED6D0u, &nativeVoIsFull, &g_voIsFull, "voBufIsFull"},
    {0x2ED7A0u, &nativeVoIsEmpty, &g_voIsEmpty, "voBufIsEmpty"},
    {0x2ED810u, &nativeVoDec, &g_voDec, "voBufDecCount"},
    {0x2ED7B0u, &nativeVoGetTag, &g_voGetTag, "voBufGetTag"},
    {0x1CDA08u, &nativeSetNextScreen, &g_setNextScreen, "UiManager_SetNextScreen"},
};
extern const size_t g_sfcNativePortCount = sizeof(g_sfcNativePorts) / sizeof(g_sfcNativePorts[0]);

// PS2X_NATIVE=0 keeps the recompiled originals.
void registerSfcNative(PS2Runtime &runtime)
{
    if (const char *env = std::getenv("PS2X_NATIVE"); env && env[0] == '0')
#ifdef SFC_NO_ORIGINALS
        std::cerr << "[sfc-native] PS2X_NATIVE=0 needs a build with SFC_ORIGINALS=ON; carrying on natively" << std::endl;
#else
        return;
#endif
#ifndef SFC_NO_AUTO
    unsigned lifted = 0u, slots = 0u;
#ifdef SFC_NO_ORIGINALS // the table holds native code from the start
    for (const SfcAutoTable &t : g_sfcAutoTables)
        for (unsigned i = 0u; i < *t.count; ++i)
            lifted += runtime.lookupFunction(t.ports[i].address) == t.ports[i].fn;
    std::cerr << "[sfc-native] " << lifted << " lifted functions, recompiled originals left out" << std::endl;
#else
    const char *autoEnv = std::getenv("PS2X_NATIVE_AUTO"); // 0 = hand ports only
    if (!autoEnv || autoEnv[0] != '0')
    {
        std::unordered_map<PS2Runtime::RecompiledFunction, PS2Runtime::RecompiledFunction> native;
        for (const SfcAutoTable &t : g_sfcAutoTables)
            for (unsigned i = 0u; i < *t.count; ++i)
            {
                native.emplace(t.ports[i].original, t.ports[i].fn);
                lifted += runtime.lookupFunction(t.ports[i].address) == t.ports[i].original;
            }
        // Start and resume addresses alike, but only where the recompiled original is installed.
        for (uint32_t i = 0u; i < g_ps2RecompiledFunctionTableSlotCount; ++i)
        {
            auto &slot = g_ps2RecompiledFunctionTable[i];
            if (!slot)
                continue;
            if (const auto it = native.find(slot); it != native.end())
            {
                slot = it->second;
                ++slots;
            }
        }
    }
    std::cerr << "[sfc-native] " << lifted << " lifted functions (" << slots << " entry and resume points)" << std::endl;
#endif // SFC_NO_ORIGINALS
#endif
    unsigned bound = 0u;
    for (SfcNativePort &p : g_sfcNativePorts)
    {
        const auto original = runtime.lookupFunction(p.address);
        if (!original)
            continue;
        if (!*p.original)
            *p.original = original;
        if (runtime.replaceFunction(p.address, p.fn))
            ++bound;
        else
            std::cerr << "[sfc-native] could not bind " << p.name << std::endl;
    }
    std::cerr << "[sfc-native] " << bound << " native entry points" << std::endl;
}
