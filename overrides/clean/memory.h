// What clean game functions use: the game's memory, and PS2 arithmetic where it differs from the host's.
#pragma once
#include "ps2_runtime_macros.h"
#include "ps2_runtime.h"
#include <algorithm>
#include <bit>
#include <cstdint>
#include <cstring>
namespace sfc {

// A PS2 float: no infinities or NaNs, denormals count as zero.
struct Real {
    float v;
    Real() = default;
    Real(float f) : v(f) {}
    friend Real operator+(Real a, Real b) { return FPU_ADD_S(a.v, b.v); }
    friend Real operator-(Real a, Real b) { return FPU_SUB_S(a.v, b.v); }
    friend Real operator*(Real a, Real b) { return FPU_MUL_S(a.v, b.v); }
    friend Real operator/(Real a, Real b) { return FPU_DIV_S(a.v, b.v); }
    Real &operator+=(Real b) { return *this = *this + b; }
    Real &operator-=(Real b) { return *this = *this - b; }
    friend Real operator-(Real a) { return FPU_NEG_S(a.v); }
    friend bool operator==(Real a, Real b) { return FPU_C_EQ_S(a.v, b.v); }
    friend bool operator<(Real a, Real b) { return FPU_C_OLT_S(a.v, b.v); }
    friend bool operator<=(Real a, Real b) { return FPU_C_OLE_S(a.v, b.v); }
};
inline Real abs(Real a) { return FPU_ABS_S(a.v); }
inline Real sqrt(Real a) { return FPU_SQRT_S(a.v); }
inline Real min(Real a, Real b) { return std::min(a.v, b.v); }
inline Real max(Real a, Real b) { return std::max(a.v, b.v); }
inline int toInt(Real a) { return FPU_CVT_W_S(a.v); }
inline Real toFloat(int a) { return FPU_CVT_S_W(a); }
inline Real asFloat(int bits) { return std::bit_cast<float>(bits); }
inline int64_t pack(int low, int high) { return (int64_t)((uint64_t)(uint32_t)high << 32 | (uint32_t)low); }
inline int asBits(Real a) { return std::bit_cast<int>(a.v); }

// Division as the EE does it: no faults.
inline int quotient(int a, int b) { return b == 0 ? (a < 0 ? 1 : -1) : b == -1 ? (int)(0u - (uint32_t)a) : a / b; }
inline int remainder(int a, int b) { return b == 0 ? a : b == -1 ? 0 : a % b; }
inline int quotientUnsigned(int a, int b) { return b == 0 ? -1 : (int)((uint32_t)a / (uint32_t)b); }
inline int remainderUnsigned(int a, int b) { return b == 0 ? a : (int)((uint32_t)a % (uint32_t)b); }
inline int mulHigh(int a, int b) { return (int)(((int64_t)a * b) >> 32); }
inline int mulHighUnsigned(int a, int b) { return (int)(((uint64_t)(uint32_t)a * (uint32_t)b) >> 32); }

struct Memory {
    uint8_t *rdram;
    R5900Context *ctx;
    PS2Runtime *runtime;
    int gp = 0; // the game's small-data pointer: its globals are near it
    int s8(uint32_t a) const { return (int8_t)READ8(a); }
    int u8(uint32_t a) const { return READ8(a); }
    int s16(uint32_t a) const { return (int16_t)READ16(a); }
    int u16(uint32_t a) const { return READ16(a); }
    int s32(uint32_t a) const { return (int)READ32(a); }
    uint32_t u32(uint32_t a) const { return READ32(a); }
    int64_t s64(uint32_t a) const { return (int64_t)READ64(a); }
    Real f32(uint32_t a) const { return std::bit_cast<float>((uint32_t)READ32(a)); }
    void set8(uint32_t a, int v) const { WRITE8(a, (uint8_t)v); }
    void set16(uint32_t a, int v) const { WRITE16(a, (uint16_t)v); }
    void set32(uint32_t a, int v) const { WRITE32(a, (uint32_t)v); }
    void set64(uint32_t a, int64_t v) const { WRITE64(a, (uint64_t)v); }
    void setF32(uint32_t a, Real v) const { WRITE32(a, std::bit_cast<uint32_t>(v.v)); }
    __m128i u128(uint32_t a) const { return READ128(a); }
    void set128(uint32_t a, __m128i v) const { WRITE128(a, v); }
    // A call takes game time too.
    const Memory &call() const { runtime->eeChargeCycles(8u); return *this; }
    const Memory &tail() const { return *this; } // a plain jump into a callee costs nothing more than the callee
    // A turn of a loop takes game time (threads and interrupts get their turn at the caller's next check).
    void tick() const { runtime->eeChargeCycles(32u); }
    bool again(bool more) const { if (more) tick(); return more; }
    // Any alignment, as the EE's ldl/ldr and sdl/sdr pairs do it (upper part first).
    int64_t unaligned64(uint32_t a) const {
        const uint32_t hi = a + 7u, n = (hi & 7u), k = a & 7u;
        const uint64_t top = READ64(hi & ~7u), low = READ64(a & ~7u);
        const uint32_t up = (7u - n) * 8u;
        const uint64_t v = top << up, keep = k == 0u ? 0ull : ~0ull << ((8u - k) * 8u);
        return (int64_t)((v & keep) | (low >> (k * 8u)));
    }
    void setUnaligned64(uint32_t a, int64_t v) const {
        const uint32_t hi = a + 7u, up = (7u - (hi & 7u)) * 8u, down = (a & 7u) * 8u;
        const uint64_t m1 = ~0ull >> up, m2 = ~0ull << down, x = (uint64_t)v;
        const uint64_t o1 = READ64(hi & ~7u);
        WRITE64(hi & ~7u, (o1 & ~m1) | ((x >> up) & m1));
        const uint64_t o2 = READ64(a & ~7u);
        WRITE64(a & ~7u, (o2 & ~m2) | ((x << down) & m2));
    }
};

}
#include "hand.h"   // hand-written clean library functions (memset, memcpy, strcpy)
