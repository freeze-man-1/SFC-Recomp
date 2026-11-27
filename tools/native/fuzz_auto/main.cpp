// Differential fuzz of lifted functions: whole register state, pc, cycles and memory trace must match.
#include "ps2_runtime_macros.h"
#include "ps2_runtime.h"
#include "sfc_native_auto.h"
#include "sfc_native_auto_tables.inc"
#include <cstdio>
#include <cstring>
#include <memory>
#include <random>
#include <unordered_map>
#include <vector>
#include <csetjmp>
#include <string>
#include <cstdlib>
#include <csignal>
#include <sys/time.h>
#include <ctime>
#include <set>
#include <algorithm>
struct FzFixed { uint32_t a, w; }; static const FzFixed g_fixed[] = {
#include "fixed.inc"
  {0xffffffffu, 0u}};
uint32_t g_fixedLo = g_fixed[0].a, g_fixedHi = g_fixed[sizeof g_fixed / sizeof *g_fixed - 2].a;
const uint32_t *fzFixedWord(uint32_t a) { auto *p = std::lower_bound(std::begin(g_fixed), std::end(g_fixed), a, [](const FzFixed &f, uint32_t x) { return f.a < x; }); return p->a == a ? &p->w : nullptr; }
static sigjmp_buf g_jmp; static volatile int g_side; static void onAlarm(int n) { siglongjmp(g_jmp, n); }
uint64_t g_trace; uint32_t g_accesses; uint8_t g_arena[0x10000 + 16];
uint32_t g_events; static jmp_buf g_stop; void fzEvent() { if (--g_events == 0) longjmp(g_stop, 1); }
static uint64_t g_cycles; static uint32_t g_left;
uint8_t g_stack[0x10000 + 16]; uint32_t g_sp = 0x2F708000u, g_frame; unsigned g_inClean; // the original of a clean function is running: no thread switches inside
void PS2Runtime::eeChargeCycles(uint32_t c) noexcept { g_cycles += c; fzEvent(); }
bool PS2Runtime::eeCheckpointDue(uint32_t c) noexcept { g_cycles += c; fzEvent(); if (g_inClean) return false; if (g_left-- == 0) { g_guestUnwinding = true; return true; } return false; }
static uint64_t mix(uint64_t h, const void *p, size_t n) { auto b = (const uint8_t *)p; while (n >= 8) { uint64_t w; std::memcpy(&w, b, 8); h = (h ^ w) * 0xD6E8FEB86659FD93ull; h ^= h >> 31; b += 8; n -= 8; } return h; }
static std::vector<uint32_t> g_hint; // constants of the function under test and of what it calls
static uint64_t g_calls, g_callSeed; static bool g_opaque; // opaque: calls to lifted functions are stand-ins too
#include "guided.inc"
static const std::unordered_map<uint32_t, int> g_openFns = [] { std::unordered_map<uint32_t, int> m; for (uint32_t a : {
#include "sfc_native_open.inc"
  }) m[a] = 1; return m; }();
bool fzStandIn(uint32_t t) { return g_opaque && !g_inClean && g_openFns.count(t) != 0; }
static std::unordered_map<uint32_t, PS2Runtime::RecompiledFunction> g_lifted; // direct calls between lifted functions really run
bool PS2Runtime::isStopRequested() const { return false; }
// Any other call records everything the callee could see, then scrambles registers deterministically.
bool PS2Runtime::dispatchGuestBranch(uint8_t *m, R5900Context *c, uint32_t t, uint32_t src, uint32_t ft, GuestBranchKind k, const char *) {
  if (k == GuestBranchKind::DirectCall && fzStandIn(t)) src = 0; else if (k == GuestBranchKind::DirectCall) if (auto it = g_lifted.find(t); it != g_lifted.end()) {
    c->pc = t; g_cycles += 8; fzEvent(); if (!g_inClean && g_left-- == 0) { g_guestUnwinding = true; return false; }
    it->second(m, c, this); if (c->pc == 0u) { g_guestUnwinding = true; return false; }
    if (c->pc == t && !g_guestUnwinding) c->pc = ft; if (c->pc == ft) return true; g_guestUnwinding = true; return false; }
  g_cycles += 8; fzEvent(); ++g_calls; uint64_t h = mix(0x1234 + t * 3ull + src * 5ull + ft * 7ull + (uint64_t)k + c->pc * 11ull + g_trace, c->r, sizeof c->r);
  h = mix(h, c->f, sizeof c->f); h = mix(h, &c->hi, 8); h = mix(h, &c->lo, 8); h ^= c->fcr31; g_trace ^= h; ++g_accesses; h = mix(g_callSeed + g_calls * 0x9E3779B97F4A7C15ull, &t, 4);
  auto next = [&] { h = h * 0x9E3779B97F4A7C15ull + 0x632BE5ABull; return (h ^ (h >> 29)) * 0xBF58476D1CE4E5B9ull; };
  uint32_t args[4]; for (int r = 0; r < 4; ++r) args[r] = (uint32_t)_mm_cvtsi128_si64(c->r[4 + r]);
  for (int r = 1; r < 32; ++r) { if (r == 29 || r == 28 || next() % 4 == 0) continue; uint64_t v = next(), s = next() % 7; v = s >= 5 && !g_hint.empty() ? (uint64_t)(int64_t)(int32_t)g_hint[v % g_hint.size()] : s == 0 ? 0 : s == 1 ? v % 8 : s == 2 ? (uint64_t)(int64_t)(int32_t)v : s == 3 ? v : 0x100000u + (v & 0xFFF0u); c->r[r] = _mm_set_epi64x((int64_t)next(), (int64_t)v); }
  if (g_guided) fzCallHook(c); // and some callees fill in what they were given
  if (next() % 2) for (int r : {4, 5, 6, 7}) if (next() % 4 == 0) for (unsigned k = 0, e = next() % 8; k < e; ++k) { uint32_t w = next() % 3 ? (uint32_t)(next() % 8) : (uint32_t)next(); std::memcpy(g_arena + ((args[r - 4] + 4 * k) & 0xFFFFu), &w, 4); }
  for (int r = 0; r < 32; ++r) if (next() % 2) { c->f[r] = (int)(next() % 20001) / 64.f - 100.f; if (next() % 16 == 0) { uint32_t w = next() % 2 ? 0x7fc00000u : 0x7f800000u; std::memcpy(&c->f[r], &w, 4); } }
  c->hi = next(); c->lo = next(); c->fcr31 = (uint32_t)next();
  if (ft == 0 || g_left-- == 0) { c->pc = (uint32_t)next(); g_guestUnwinding = true; return false; }
  c->pc = ft; return true; }
// MMIO, exceptions and system calls: recorded with everything they could see.
uint32_t PS2Runtime::Load32(uint8_t *, R5900Context *, uint32_t a) { return fzRead<uint32_t>(a); }
uint64_t PS2Runtime::Load64(uint8_t *, R5900Context *, uint32_t a) { return fzRead<uint64_t>(a); }
void PS2Runtime::Store32(uint8_t *, R5900Context *, uint32_t a, uint32_t v) { fzWrite<uint32_t>(a, v); }
void PS2Runtime::Store64(uint8_t *, R5900Context *, uint32_t a, uint64_t v) { fzWrite<uint64_t>(a, v); }
void PS2Runtime::Store128(uint8_t *, R5900Context *, uint32_t a, __m128i v) { fzWrite128(a, v); }
static void fzRaise(R5900Context *c, uint32_t what) { fzLog(200 + what, c->in_delay_slot ? c->branch_pc : c->pc, c->in_delay_slot); c->cop0_epc = c->in_delay_slot ? c->branch_pc : c->pc; c->cop0_cause = what * 4u; c->cop0_status |= 2u; c->pc = 0x80000180u; c->in_delay_slot = false; }
void PS2Runtime::handleBreak(uint8_t *, R5900Context *c) { fzRaise(c, 9); }
void PS2Runtime::SignalException(R5900Context *c, PS2Exception e) { fzRaise(c, (uint32_t)e); }
void PS2Runtime::clearLLBit(R5900Context *) { fzLog(300, 0, 0); }
void PS2Runtime::handleSyscall(uint8_t *m, R5900Context *c, uint32_t n) { c->pc ^= 0u; (void)dispatchGuestBranch(m, c, c->pc, n, 1u, GuestBranchKind::Return, ""); }
// A function outside the lifted set that is jumped to directly (stubs.cpp).
void fzOutside(uint8_t *m, R5900Context *c, uint32_t id) { (void)((PS2Runtime *)nullptr)->dispatchGuestBranch(m, c, id, 0u, 1u, PS2Runtime::GuestBranchKind::Return, ""); c->pc = (uint32_t)_mm_cvtsi128_si64(c->r[31]); }
#ifdef FZ_COVER

extern "C" __attribute__((no_sanitize_coverage)) void __sanitizer_cov_trace_pc() { if (!g_seen.empty()) { const size_t at = (char *)__builtin_return_address(0) - &__executable_start; g_seen[at] = 1; if (g_rec) fzEdge(at); } }
#endif
static const long FZ_TIME = std::getenv("FZ_TIME") ? std::atol(std::getenv("FZ_TIME")) : 60;
std::mt19937_64 R(12345);
static const unsigned ODD = std::getenv("FZ_ODD") ? std::atoi(std::getenv("FZ_ODD")) : 24; // one value in so many is a special one
static uint64_t val() { if (!g_hint.empty() && R() % 3 == 0) return (uint64_t)(int64_t)(int32_t)(g_hint[R() % g_hint.size()] + (R() % 4 ? 0 : (uint32_t)(R() % 3) - 1)); if (R() % ODD == 0) { static const uint64_t odd[] = {0x7ffffffcull, 0x7fffffc8ull, 0xffffffff80000000ull, 0xffffffff80000004ull, 0x7fc000007fc00000ull, 0x7ff0000000000000ull, 0xfff0000000000000ull, 0x7ff8000000000000ull, 0x7fefffffffffffffull, 0x4024000000000000ull, 0x433fffffffffffffull, 0x0010000000000000ull, 1ull << 63, 0x80000000ull, 0x7fffffffull, ~0ull, 0xffffffffull, 0x7ff00000ull, 0x44000000ull}; return odd[R() % 19]; }
  switch (R() % 8) { case 0: return 0; case 1: return R() % 8; case 2: return (int64_t)(int32_t)R(); case 3: return R();
  case 4: return (uint64_t)-(int64_t)(R() % 64); case 5: return R() % 256; default: return 0x100000u + (R() & 0xFFF0u); } }
static float fval() { if (R() % ODD == 0) { static const uint32_t odd[] = {0x7fc00000u, 0xffc00000u, 0x7f800000u, 0xff800000u, 0x7f7fffffu, 0xff7fffffu, 1u, 0x80000001u, 0x4f000000u, 0xcf000000u, 0x4effffffu, 0x5f000000u}; float f; std::memcpy(&f, &odd[R() % 12], 4); return f; } if (!g_hint.empty() && R() % 6 == 0) { uint32_t h = g_hint[R() % g_hint.size()]; if (R() % 3 == 0) h ^= 0x80000000u; if (R() % 3 == 0) h += (uint32_t)(R() % 3) - 1; float f; std::memcpy(&f, &h, 4); return f; } switch (R() % 8) { case 0: return 0.f; case 1: return -0.f; case 2: return R() % 2 ? 1.f : -1.f; case 3: { uint32_t b = (uint32_t)R(); float f; std::memcpy(&f, &b, 4); return f; }
  default: return ((int)(R() % 20001) - 10000) / 64.f; } }
static const std::unordered_map<uint32_t, int> g_clean = [] { std::unordered_map<uint32_t, int> m; for (uint32_t a : std::initializer_list<uint32_t>{
#include "clean_list.inc"
  }) m[a] = 1; return m; }(); // clean functions start at the start
extern const SfcAutoPort g_sfcHand[]; extern const unsigned g_sfcHandCount; // hand-written clean functions (fuzz_wrap.py: hand_ports.cc)
static const std::vector<SfcAutoTable> g_tables = [] { std::vector<SfcAutoTable> v(std::begin(g_sfcAutoTables), std::end(g_sfcAutoTables)); v.push_back({g_sfcHand, &g_sfcHandCount}); return v; }();
int main(int argc, char **argv) {
  const unsigned runs = argc > 1 ? atoi(argv[1]) : 2000; unsigned funcs = 0, badf = 0, yielders = 0, moving = 0;
  std::unordered_map<uint32_t, std::vector<uint32_t>> resume; unsigned resumable = 0; // start address -> every registered entry
  if (FILE *f = std::fopen(argc > 2 ? argv[2] : "resume.txt", "r")) { uint32_t s, e; while (std::fscanf(f, "%x %x", &s, &e) == 2) resume[s].push_back(e); std::fclose(f); }
  else { std::puts("no resume list"); return 1; }
  for (auto &t : g_tables) for (unsigned i = 0; i < *t.count; ++i) g_lifted[t.ports[i].address] = t.ports[i].original;
#ifdef FZ_COVER
  g_seen.assign(&etext - &__executable_start + 16, 0);
#endif
  unsigned cut = 0, cutRuns = 0; std::unordered_map<uint32_t, int> only; // optional third argument: a file of addresses to test
  if (argc > 3) if (FILE *f = std::fopen(argv[3], "r")) { uint32_t s; while (std::fscanf(f, "%x", &s) == 1) only[s] = 1; std::fclose(f); }
  auto base = std::make_unique<R5900Context>(); auto a = std::make_unique<R5900Context>(), b = std::make_unique<R5900Context>();
  unsigned part = 0, parts = 1; if (const char *e = std::getenv("FZ_PART")) std::sscanf(e, "%u/%u", &part, &parts); if (const char *e = std::getenv("FZ_SEED")) R.seed(12345 + atoi(e));
  std::unordered_map<uint32_t, std::vector<uint32_t>> hints; if (FILE *f = std::fopen("hints.txt", "r")) { uint32_t a, v; while (std::fscanf(f, "%x %x", &a, &v) == 2) hints[a].push_back(v); std::fclose(f); }
  unsigned index = 0; std::setvbuf(stdout, nullptr, _IOLBF, 0); std::signal(SIGALRM, onAlarm); std::signal(SIGFPE, onAlarm); unsigned hung = 0;
  static uint8_t m0[sizeof g_arena], ma[sizeof g_arena];
  for (auto &t : g_tables) for (unsigned i = 0; i < *t.count; ++i) {
    const auto &p = t.ports[i]; if (index++ % parts != part) continue; g_hint = hints[p.address]; if (!only.empty() && !only.count(p.address)) continue; unsigned bad = 0; bool wasCut = false; bool yielded = false, differs = false; ++funcs;
    itimerval tv{{0, 0}, {FZ_TIME, 0}}; setitimer(ITIMER_REAL, &tv, nullptr);
    if (int sig = sigsetjmp(g_jmp, 1)) { std::printf("HUNG %s %08x (%s, in the %s)\n", p.name, p.address, sig == SIGFPE ? "divide fault" : "time limit", g_side ? "lifted code" : "original"); ++hung; continue; }
    if (std::getenv("FZ_GUIDED")) { itimerval z{}; setitimer(ITIMER_REAL, &z, nullptr); bad = fzSearch(p, g_clean.count(p.address) ? std::vector<uint32_t>{p.address} : resume[p.address], *a, *b); badf += bad != 0; continue; }
    for (unsigned n = 0; n < runs; ++n) {
      if (n % 16 == 0) for (size_t k = 0; k + 4 <= sizeof m0; k += 4) { uint32_t v; if (R() % 3 == 0) { float f = fval(); std::memcpy(&v, &f, 4); } else v = (uint32_t)val(); std::memcpy(m0 + k, &v, 4); }
      std::memset((void *)base.get(), 0, sizeof *base);
      for (int r = 1; r < 32; ++r) base->r[r] = _mm_set_epi64x((int64_t)R(), (int64_t)val());
      for (int r = 0; r < 32; ++r) base->f[r] = fval();
      base->hi = val(); base->lo = val(); base->fcr31 = (uint32_t)R(); for (auto &v : base->vu0_vf) v = _mm_set_ps(fval(), fval(), fval(), fval()); base->vu0_acc = _mm_set_ps(fval(), fval(), fval(), fval());
      base->sa = (uint32_t)(R() % 16) * 8; base->hi1 = val(); base->lo1 = val(); base->cop0_status = (uint32_t)R(); base->cop0_epc = (uint32_t)val(); base->cop0_errorepc = (uint32_t)val(); base->vu0_i = fval(); base->vu0_q = fval(); for (auto &v : base->vi) v = (uint16_t)val();
      base->pc = p.address; if (const auto &v = resume[p.address]; !v.empty() && n % 2 && !g_clean.count(p.address)) base->pc = v[n / 2 % v.size()];
      g_callSeed = R(); g_opaque = n % 4 == 2; const uint32_t left = R() % 4 ? R() % 200 : R() % 3;
      auto run = [&](PS2Runtime::RecompiledFunction fn, R5900Context &c, uint64_t &tr, uint64_t &cy, uint32_t &ac) {
        std::memcpy((void *)&c, base.get(), sizeof c); std::memcpy(g_arena, m0, sizeof m0); g_trace = 0; g_accesses = 0; g_calls = 0; g_reads = 0; g_cycles = 0; g_left = left; g_guestUnwinding = false; g_inClean = 0;
        g_events = 5000; const bool stopped = setjmp(g_stop); if (!stopped) fn(g_arena, &c, nullptr); tr = g_trace; cy = g_cycles; ac = g_accesses; return stopped; };
      uint64_t ta, tb, ca, cb; uint32_t na, nb;
      bool again = false; retry: g_frame = 0;
      g_side = 0; const bool sa = run(p.original, *a, ta, ca, na); std::memcpy(ma, g_arena, sizeof ma); if (g_left == ~0u) yielded = true;
      g_side = 1; const bool sb = run(p.fn, *b, tb, cb, nb);
      if (sa && sb) { ++cutRuns; wasCut = true; std::memcpy((void *)a.get(), b.get(), sizeof *a); } // registers of a function cut short are still in locals
      a->branch_pc = b->branch_pc = 0; a->in_delay_slot = b->in_delay_slot = false; // diagnostics only
      differs |= std::memcmp((void *)a.get(), (void *)base.get(), sizeof *a) != 0;
      if (g_frame && !again && (sa != sb || ta != tb || ca != cb || na != nb || std::memcmp((void *)a.get(), (void *)b.get(), sizeof *a) || std::memcmp(ma, g_arena, sizeof ma))) { // an input that hit the stack by accident: once more with the stack elsewhere
        again = true; g_sp ^= 0x55550000u; goto retry; }
      g_sp = 0x2F708000u; if (sa != sb || ta != tb || ca != cb || na != nb || std::memcmp((void *)a.get(), (void *)b.get(), sizeof *a) || std::memcmp(ma, g_arena, sizeof ma)) {
        if (!bad++) { std::printf("%s %08x: trace %d cycles %llu/%llu acc %u/%u pc %x/%x", p.name, p.address, ta == tb, (unsigned long long)ca, (unsigned long long)cb, na, nb, a->pc, b->pc);
          for (int r = 1; r < 32; ++r) if (std::memcmp(&a->r[r], &b->r[r], 16)) std::printf(" r%d", r);
          for (int r = 0; r < 32; ++r) if (std::memcmp(&a->f[r], &b->f[r], 4)) { uint32_t x, y; std::memcpy(&x, &a->f[r], 4); std::memcpy(&y, &b->f[r], 4); std::printf(" f%d:%08x/%08x", r, x, y); }
          if (a->hi != b->hi || a->lo != b->lo) std::printf(" hilo"); if (a->fcr31 != b->fcr31) std::printf(" fcr31"); std::puts(""); } } }
    cut += wasCut; resumable += resume[p.address].size() > 1; badf += bad != 0; yielders += yielded; moving += differs; }
  std::printf("%u functions with inputs on which they do not end (%u runs, compared up to 5000 events)\n", cut, cutRuns);
#ifdef FZ_COVER
  if (FILE *f = std::fopen(("cover" + std::to_string(part) + (std::getenv("FZ_GUIDED") ? "00" : "") + ".txt").c_str(), "w")) { for (size_t i = 0; i < g_seen.size(); ++i) if (g_seen[i]) std::fprintf(f, "%zx\n", i + (size_t)&__executable_start); std::fclose(f); }
#endif
  itimerval z{}; setitimer(ITIMER_REAL, &z, nullptr);
  std::printf("%u hung, %u with resume points; ", hung, resumable);
  std::printf("%u functions x %u runs: %u with mismatches; %u changed state, %u also compared while yielding\n", funcs, runs, badf, moving, yielders);
  return badf != 0; }
bool g_guestUnwinding = false; // ps2_runtime.cpp
