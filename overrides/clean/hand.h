// Hand-written clean versions of library functions whose originals the generator cannot express (128-bit and MMI
// code), so that clean functions may call them. Listed in hand.tsv, which tools/native/leaves.py reads.
//
// In fuzz builds (SFC_FUZZ) each one does what its original does, access by access: the same reads and writes, of
// the same width, in the same order, with a tick wherever the original takes a backward branch.
// In the game a fast path does the same work at once and charges the same total as the hand ports in
// overrides/sfc_native.cpp: 32 cycles per turn of a wide loop, kByteTick per turn of a byte loop.
// Unlike those ports they never let another thread run in the middle (no clean function does).
#pragma once
namespace sfc {

#ifdef SFC_FUZZ
constexpr uint32_t kByteTick = 32u;   // what the original charges: the fuzz compares cycles exactly
#else
constexpr uint32_t kByteTick = 4u;    // as sfc_native.cpp kByteLoopCycles: a byte loop turn is 3 EE cycles, not 32
#endif
inline void byteTick(const Memory &g) { g.runtime->eeChargeCycles(kByteTick); }
inline void charge(const Memory &g, uint64_t cycles) { if (cycles) g.runtime->eeChargeCycles((uint32_t)cycles); }

// Plain RAM from a for n bytes (no scratchpad, no hardware registers, no wrap): what the fast paths may touch directly.
inline bool plainRam(uint32_t a, uint32_t n) {
    return n == 0u || (!PS2Runtime::isSpecialAddress(a) && !PS2Runtime::isSpecialAddress(a + n - 1u) &&
                       (a & PS2_RAM_MASK) + (uint64_t)n <= PS2_RAM_SIZE);
}
inline bool anyZeroByte(uint64_t x) { return ((x - 0x0101010101010101ull) & ~x & 0x8080808080808080ull) != 0; }
inline bool anyZeroByte(__m128i x) { return anyZeroByte((uint64_t)_mm_cvtsi128_si64(x)) || anyZeroByte((uint64_t)_mm_extract_epi64(x, 1)); }

// 0x1dc270 libc_memset(dst, c, n): returns dst (all 64 bits of a0). 16-aligned and n >= 8: 32-byte blocks (two sq), then 8-byte sd; then bytes.
inline int64_t libc_memset(const Memory &g, int64_t dst, int c, int64_t size) {
    uint32_t p = (uint32_t)dst; int64_t n = size;   // a2 as the guest holds it: compared as 64 bits
#ifndef SFC_FUZZ
    if (n >= 0 && n < 0x80000000ll && plainRam(p, (uint32_t)n)) {
        const uint64_t un = (uint64_t)n; uint64_t wide = 0, edges = 0;
        if (un >= 8 && (p & 15u) == 0) { const uint64_t blocks = un / 32, eights = un % 32 / 8; wide = un & ~7ull; edges = (blocks > 1 ? blocks - 1 : 0) + eights; }
        std::memset(g.rdram + (p & PS2_RAM_MASK), c & 0xFF, (size_t)un);
        const uint64_t rest = un - wide;
        charge(g, edges * 32u + (rest ? rest - 1 : 0) * kByteTick);
        return dst;
    }
#endif
    if ((uint64_t)n >= 8 && (p & 15u) == 0) {
        const uint64_t v = 0x0101010101010101ull * (uint8_t)c;
        const __m128i q = _mm_set1_epi64x((int64_t)v);
        if ((uint64_t)n >= 32) for (;;) {
            g.set128(p, q); n = (int32_t)(n - 32); p += 16u; const bool more = (uint64_t)n >= 32;
            g.set128(p, q); p += 16u;
            if (!more) break;
            g.tick();
        }
        while ((uint64_t)n >= 8) { g.set64(p, (int64_t)v); g.tick(); n = (int32_t)(n - 8); p += 8u; }
    }
    for (int32_t left = (int32_t)n - 1; left != -1;) {
        g.set8(p, c); --left;
        if (left == -1) break;
        ++p; byteTick(g);
    }
    return dst;
}

// 0x1dc0c8 libc_memcpy(dst, src, n): returns dst (all 64 bits of a0). Both 16-aligned and n >= 32: 32-byte blocks (lq/sq pairs), then
// 8-byte ld/sd while 8 are left; then bytes upward (overlapping copies smear as on the console).
inline int64_t libc_memcpy(const Memory &g, int64_t dst, int src, int64_t size) {
    uint32_t p = (uint32_t)dst, s = (uint32_t)src; int64_t n = size;
#ifndef SFC_FUZZ
    if (n >= 0 && n < 0x80000000ll && plainRam(p, (uint32_t)n) && plainRam(s, (uint32_t)n)) {
        const uint64_t un = (uint64_t)n; uint64_t wide = 0, edges = 0, i = 0;
        uint8_t *const d8 = g.rdram + (p & PS2_RAM_MASK); const uint8_t *const s8 = g.rdram + (s & PS2_RAM_MASK);
        if (un >= 32 && ((s | p) & 15u) == 0) {
            const uint64_t blocks = un / 32, eights = un % 32 / 8;
            wide = un & ~7ull; edges = blocks - 1 + (eights > 1 ? eights - 1 : 0);
            for (; i < blocks * 32; i += 16) std::memmove(d8 + i, s8 + i, 16);
            for (; i < wide; i += 8) std::memmove(d8 + i, s8 + i, 8);
        }
        for (; i < un; ++i) d8[i] = s8[i];
        const uint64_t rest = un - wide;
        charge(g, edges * 32u + (rest ? rest - 1 : 0) * kByteTick);
        return dst;
    }
#endif
    if ((uint64_t)n >= 32 && ((s | p) & 15u) == 0) {
        for (;;) {
            const __m128i x = g.u128(s); n = (int32_t)(n - 32); s += 16u; const bool more = (uint64_t)n >= 32;
            g.set128(p, x); p += 16u;
            const __m128i y = g.u128(s); s += 16u;
            g.set128(p, y); p += 16u;
            if (!more) break;
            g.tick();
        }
        if ((uint64_t)n >= 8) for (;;) {
            const int64_t x = g.s64(s); n = (int32_t)(n - 8); s += 8u; const bool more = (uint64_t)n >= 8;
            g.set64(p, x); p += 8u;
            if (!more) break;
            g.tick();
        }
    }
    for (int32_t left = (int32_t)n - 1; left != -1;) {
        const int b = g.u8(s); --left; ++s;
        g.set8(p, b);
        if (left == -1) break;
        ++p; byteTick(g);
    }
    return dst;
}

// 0x1dc744 libc_strcpy(dst, src): returns dst (all 64 bits of a0). Both 16-aligned: 16-byte blocks while no byte is 0; both 8-aligned:
// 8-byte blocks the same way; the rest (from the block holding the 0) byte by byte. Every turn charges 32, as the hand port.
inline int64_t libc_strcpy(const Memory &g, int64_t dst, int src) {
    uint32_t p = (uint32_t)dst, s = (uint32_t)src;
    const uint32_t both = s | p;
    if ((both & 7u) == 0) {
        if ((both & 15u) == 0) {
            __m128i x = g.u128(s);
            if (!anyZeroByte(x)) for (;;) {
                g.set128(p, x); s += 16u; x = g.u128(s);
                const bool z = anyZeroByte(x); p += 16u;
                if (z) break;
                g.tick();
            }
        } else {
            uint64_t x = (uint64_t)g.s64(s);
            if (!anyZeroByte(x)) for (;;) {
                g.set64(p, (int64_t)x); s += 8u; x = (uint64_t)g.s64(s);
                const bool z = anyZeroByte(x); p += 8u;
                if (z) break;
                g.tick();
            }
        }
    }
    for (;;) {
        const int b = g.u8(s); ++s;
        g.set8(p, b);
        if (b == 0) break;
        ++p; g.tick();
    }
    return dst;
}

inline bool same128(__m128i x, __m128i y) { return _mm_cvtsi128_si64(x) == _mm_cvtsi128_si64(y) && _mm_extract_epi64(x, 1) == _mm_extract_epi64(y, 1); }

// 0x1dc85c libc_strlen(s). 16-aligned: 16-byte blocks while no byte is 0; 8-aligned: 8-byte blocks the same way; then byte by
// byte from the block holding the 0. Every turn charges 32, as the hand port.
inline int libc_strlen(const Memory &g, int s) {
    const uint32_t a = (uint32_t)s; uint32_t p = a;
    if ((a & 7u) == 0) {
        if ((a & 15u) == 0) {
            if (!anyZeroByte(g.u128(p))) for (;;) { p += 16u; if (anyZeroByte(g.u128(p))) break; g.tick(); }
        } else {
            if (!anyZeroByte((uint64_t)g.s64(p))) for (;;) { p += 8u; if (anyZeroByte((uint64_t)g.s64(p))) break; g.tick(); }
        }
    }
    while (g.s8(p) != 0) { ++p; g.tick(); }
    return (int)(p - a);
}

// 0x1dc5f8 libc_strcmp(a, b): byte difference as unsigned chars. Both 16-aligned: 16-byte blocks while equal and no byte is 0
// (each block of a read twice, as the original); both 8-aligned: 8-byte blocks the same way; then byte by byte.
inline int libc_strcmp(const Memory &g, int sa, int sb) {
    uint32_t p = (uint32_t)sa, q = (uint32_t)sb;
    const uint32_t both = p | q;
    int v0;   // the signed byte at p the byte loop starts from
    if ((both & 7u) != 0) v0 = g.s8(p);
    else {
        const uint64_t first = (uint64_t)g.s64(q);   // read in the delay slot of the 16-aligned test, so on both paths
        if ((both & 15u) == 0) {
            __m128i x = g.u128(p); const __m128i y = g.u128(q);
            if (!same128(x, y)) v0 = g.s8(p);
            else {
                x = g.u128(p);
                for (;;) {
                    const bool z = anyZeroByte(x); p += 16u;
                    if (z) return 0;
                    q += 16u; x = g.u128(p); const __m128i y2 = g.u128(q);
                    if (!same128(x, y2)) { v0 = g.s8(p); break; }
                    g.tick();
                }
            }
        } else {
            uint64_t x = (uint64_t)g.s64(p);
            if (x != first) v0 = g.s8(p);
            else {
                x = (uint64_t)g.s64(p);
                for (;;) {
                    const bool z = anyZeroByte(x); p += 8u;
                    if (z) return 0;
                    q += 8u; x = (uint64_t)g.s64(p); const uint64_t y = (uint64_t)g.s64(q);
                    if (x != y) { v0 = g.s8(p); break; }
                    g.tick();
                }
            }
        }
    }
    for (;;) {
        const int c = g.u8(p);
        if (v0 == 0) return c - g.u8(q);
        g.tick();
        const int b = g.s8(q);
        if ((int)(int8_t)c != b) { const int d = g.u8(p); return d - g.u8(q); }
        ++p; ++q; v0 = g.s8(p);
    }
}

}
