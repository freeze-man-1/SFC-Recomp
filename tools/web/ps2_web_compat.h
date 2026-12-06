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

// AVX2 _mm_blend_epi32 (4 x 32-bit lanes) as SSE4.1 _mm_blend_epi16; imm must be a constant.
#ifndef _mm_blend_epi32
#define _mm_blend_epi32(a, b, imm)                                                                            \
    _mm_blend_epi16((a), (b), (((imm) & 1) ? 0x03 : 0) | (((imm) & 2) ? 0x0C : 0) | (((imm) & 4) ? 0x30 : 0) | \
                                  (((imm) & 8) ? 0xC0 : 0))
#endif
#endif
