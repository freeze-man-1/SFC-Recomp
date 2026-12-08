// Force-included (-include) into every translation unit of the web (Emscripten) build by tools/web/build_web.sh.
// Fills the x86 gaps of Emscripten's SSE-on-wasm-SIMD headers that the runtime relies on.
#pragma once
#if defined(__EMSCRIPTEN__) && defined(__cplusplus)
#include <immintrin.h>

// WebAssembly has one floating-point environment: round to nearest, denormals kept. There is no MXCSR, so the
// VU1 paths that switch to round-toward-zero / FTZ+DAZ run with round-to-nearest instead (last-bit differences in
// VU1 results; see docs/web.md). Emscripten provides _mm_getcsr (a constant) but no _mm_setcsr. _MM_ROUND_TOWARD_ZERO and friends are already defined by Emscripten's xmmintrin.h.
#ifndef PS2X_WEB_HAVE_MXCSR
static inline void _mm_setcsr(unsigned int) {}
#define PS2X_WEB_HAVE_MXCSR 1
#endif

// Float -> int32 conversions. Emscripten emulates _mm_cvttps_epi32/_mm_cvtps_epi32 with four lrint() library calls
// plus four scalar conversions, and returns 0x7FFFFFFF (large positive) or 0 (NaN) where x86 gives 0x80000000. The
// VU1 programs' FTOI uses them for every vertex (lrintf was 2.6% of the game thread in battle). These are wasm SIMD
// saturating truncation plus a select: x86 results bit for bit (NaN and out of range -> 0x80000000).
#include <stdint.h>
#include <wasm_simd128.h>
static inline __m128i ps2x_web_cvttps_epi32(__m128 a)
{
    const v128_t v = (v128_t)a;
    const v128_t inRange = wasm_v128_and(wasm_f32x4_lt(v, wasm_f32x4_splat(2147483648.0f)),
                                         wasm_f32x4_ge(v, wasm_f32x4_splat(-2147483648.0f)));
    return (__m128i)wasm_v128_bitselect(wasm_i32x4_trunc_sat_f32x4(v), wasm_i32x4_splat(INT32_MIN), inRange);
}
// Round to nearest even (the MXCSR default; wasm has no other mode), then as above.
static inline __m128i ps2x_web_cvtps_epi32(__m128 a)
{
    return ps2x_web_cvttps_epi32((__m128)wasm_f32x4_nearest((v128_t)a));
}
#define _mm_cvttps_epi32 ps2x_web_cvttps_epi32
#define _mm_cvtps_epi32 ps2x_web_cvtps_epi32

// AVX2 _mm_blend_epi32 (4 x 32-bit lanes) as SSE4.1 _mm_blend_epi16; imm must be a constant.
#ifndef _mm_blend_epi32
#define _mm_blend_epi32(a, b, imm)                                                                            \
    _mm_blend_epi16((a), (b), (((imm) & 1) ? 0x03 : 0) | (((imm) & 2) ? 0x0C : 0) | (((imm) & 4) ? 0x30 : 0) | \
                                  (((imm) & 8) ? 0xC0 : 0))
#endif
#endif
