// Fuzz build only: the real macros, with guest memory replaced by a journaled arena so every
// access (kind, address, value, order) is recorded and any address is safe.
#pragma once
#include <cstdint>
#include <immintrin.h>
#include <cstring>
#include_next "ps2_runtime_macros.h"
extern uint64_t g_trace; extern uint32_t g_accesses; extern uint8_t g_arena[0x10000 + 16];
extern uint32_t g_events;
// The original of a clean function runs on a stack of its own: clean ones keep their locals elsewhere, so these accesses are not compared.
extern unsigned g_inClean; extern uint8_t g_stack[0x10000 + 16]; extern uint32_t g_sp, g_frame;
static inline uint8_t *fzStack(uint32_t a) { return g_inClean && g_sp - a - 1u < g_frame ? g_stack + (a & 0xFFFFu) : nullptr; }
#define SFC_FUZZ
bool fzStandIn(uint32_t target);
void fzEvent(); // stops both sides after the same number of events on inputs that never end
static inline void fzLog(uint64_t k, uint32_t a, uint64_t v) { g_trace = (g_trace ^ (k + a * 0x9E3779B97F4A7C15ull + v)) * 0xD6E8FEB86659FD93ull; g_trace ^= g_trace >> 29; ++g_accesses; fzEvent(); }
extern bool g_guided; // the guided search replaces the result of the n-th read, the same on both sides
extern uint32_t g_reads; void fzReadHook(void *v, size_t n, uint32_t a);
// Jump tables (leaf.py --switch-tables): read-only words the game never writes. Clean code has them built in, so reading them is not compared.
extern uint32_t g_fixedLo, g_fixedHi; const uint32_t *fzFixedWord(uint32_t a);
template <class T> static inline T fzRead(uint32_t a) { T v; if (auto *p = fzStack(a)) { std::memcpy(&v, p, sizeof v); return v; }
  if (sizeof(T) == 4 && a - g_fixedLo <= g_fixedHi - g_fixedLo) if (const uint32_t *w = fzFixedWord(a)) { std::memcpy(&v, w, 4); return v; } std::memcpy(&v, g_arena + (a & 0xFFFFu), sizeof v); fzReadHook(&v, sizeof v, a); fzLog(sizeof(T), a, 0); return v; }
template <class T> static inline void fzWrite(uint32_t a, T v) { if (auto *p = fzStack(a)) { std::memcpy(p, &v, sizeof v); return; } uint64_t x = 0; std::memcpy(&x, &v, sizeof v); fzLog(100 + sizeof(T), a, x); std::memcpy(g_arena + (a & 0xFFFFu), &v, sizeof v); }
#undef READ8
#undef READ16
#undef READ32
#undef READ64
#undef WRITE8
#undef WRITE16
#undef WRITE32
#undef WRITE64
#undef FAST_READ8
#undef FAST_READ16
#undef FAST_READ32
#undef FAST_READ64
#define READ8(a) fzRead<uint8_t>(a)
#define READ16(a) fzRead<uint16_t>(a)
#define READ32(a) fzRead<uint32_t>(a)
#define READ64(a) fzRead<uint64_t>(a)
#define FAST_READ8 READ8
#define FAST_READ16 READ16
#define FAST_READ32 READ32
#define FAST_READ64 READ64
#define WRITE8(a, v) fzWrite<uint8_t>(a, (uint8_t)(v))
#define WRITE16(a, v) fzWrite<uint16_t>(a, (uint16_t)(v))
#define WRITE32(a, v) fzWrite<uint32_t>(a, (uint32_t)(v))
#define WRITE64(a, v) fzWrite<uint64_t>(a, (uint64_t)(v))
#undef READ128
#undef WRITE128
#undef FAST_READ128
#define READ128(a) fzRead128(a)
#define FAST_READ128 READ128
#define WRITE128(a, v) fzWrite128(a, v)
static inline __m128i fzRead128(uint32_t a) { __m128i v; if (auto *p = fzStack(a)) { std::memcpy(&v, p, 16); return v; } std::memcpy(&v, g_arena + (a & 0xFFFFu), 16); fzReadHook(&v, 16, a); fzLog(16, a, 0); return v; }
static inline void fzWrite128(uint32_t a, __m128i v) { if (auto *p = fzStack(a)) { std::memcpy(p, &v, 16); return; } fzLog(116, a, (uint64_t)_mm_extract_epi64(v, 0)); fzLog(117, a, (uint64_t)_mm_extract_epi64(v, 1)); std::memcpy(g_arena + (a & 0xFFFFu), &v, 16); }
#undef FAST_WRITE8
#undef FAST_WRITE16
#undef FAST_WRITE32
#undef FAST_WRITE64
#undef FAST_WRITE128
#define FAST_WRITE8 WRITE8
#define FAST_WRITE16 WRITE16
#define FAST_WRITE32 WRITE32
#define FAST_WRITE64 WRITE64
#define FAST_WRITE128 WRITE128
