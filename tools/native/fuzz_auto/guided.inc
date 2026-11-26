// Coverage-guided search for inputs that reach what the random ones did not. Every input runs on both sides and is compared.
// Inputs are changed where they matter: each comparison the original makes is recorded with both operands, and a read, call
// result or register that held one operand gets the other one (or a neighbour of it).
bool g_guided = false; uint32_t g_reads = 0; static bool g_rec = false;
using Ovr = std::unordered_map<uint64_t, uint64_t>;
static const Ovr *g_ovrRead = nullptr, *g_ovrCall = nullptr;
struct Src { uint8_t kind, size; uint32_t index; uint64_t v; }; // kind 0 = read, 1 = call result (call * 64 + register)
static std::vector<Src> g_src;
struct Cmp { uint32_t site; uint32_t src; uint8_t size; bool fp; uint64_t x, y; };
static std::vector<Cmp> g_cmp; static std::vector<uint8_t> g_site, g_siteRun; static std::vector<uint32_t> g_siteUsed;
void fzReadHook(void *v, size_t n, uint32_t a) {
  if (!g_guided) return; const uint32_t i = g_reads++; uint64_t x = 0; std::memcpy(&x, v, n < 8 ? n : 8);
  if (g_ovrRead) if (auto it = g_ovrRead->find(i); it != g_ovrRead->end()) { x = it->second; std::memcpy(v, &x, n < 8 ? n : 8); }
  if (g_rec && g_src.size() < 4000) { uint64_t y = 0; std::memcpy(&y, v, n < 8 ? n : 8); g_src.push_back({0, (uint8_t)n, i, y}); }
}
static void fzCallHook(R5900Context *c) {
  for (int r : {2, 3, 64}) { uint64_t key = g_calls * 128 + r;
    if (g_ovrCall) if (auto it = g_ovrCall->find(key); it != g_ovrCall->end()) { if (r < 32) c->r[r] = _mm_set_epi64x(0, (int64_t)it->second); else { uint32_t b = (uint32_t)it->second; std::memcpy(&c->f[0], &b, 4); } }
    if (g_rec && g_src.size() < 4000) { uint64_t v = 0; if (r < 32) v = (uint64_t)_mm_cvtsi128_si64(c->r[r]); else std::memcpy(&v, &c->f[0], 4); g_src.push_back({1, (uint8_t)(r < 32 ? 8 : 4), (uint32_t)key, v}); } }
}
static size_t g_lo, g_hi, g_prev; static std::vector<uint8_t> g_edge; static std::vector<uint32_t> g_fresh; static unsigned g_new;
__attribute__((no_sanitize_coverage)) static void fzEdge(size_t at) { if (at < g_lo || at > g_hi) return; const size_t e = ((g_prev * 31) ^ at) & (g_edge.size() - 1); g_prev = at >> 1; if (!g_edge[e]) { g_edge[e] = 1; ++g_new; } }
#ifdef FZ_COVER
extern "C" char __executable_start, etext; static std::vector<uint8_t> g_seen;
__attribute__((noinline)) static void fzCmp(void *ret, uint64_t x, uint64_t y, uint8_t size, bool fp, int order) {
  if (!g_rec || x == 0 && y == 0 && false) return; const size_t at = (char *)ret - &__executable_start; if (at < g_lo || at > g_hi) return;
  uint8_t &seen = g_site[at - g_lo]; const uint8_t bit = order < 0 ? 1 : order == 0 ? 2 : order == 1 ? 4 : 8; if (!(seen & bit)) { seen |= bit; ++g_new; }
  uint8_t &r = g_siteRun[at - g_lo]; if (r >= 3) return; if (!r++) g_siteUsed.push_back((uint32_t)(at - g_lo));
  g_cmp.push_back({(uint32_t)(at - g_lo), (uint32_t)g_src.size(), size, fp, x, y}); }
#define C_(n, T) extern "C" void __sanitizer_cov_trace_cmp##n(T x, T y) { fzCmp(__builtin_return_address(0), x, y, n, false, x < y ? -1 : x > y); } \
  extern "C" void __sanitizer_cov_trace_const_cmp##n(T x, T y) { fzCmp(__builtin_return_address(0), x, y, n, false, x < y ? -1 : x > y); }
C_(1, uint8_t) C_(2, uint16_t) C_(4, uint32_t) C_(8, uint64_t)
extern "C" void __sanitizer_cov_trace_cmpf(float x, float y) { uint32_t a, b; std::memcpy(&a, &x, 4); std::memcpy(&b, &y, 4); fzCmp(__builtin_return_address(0), a, b, 4, true, x < y ? -1 : x > y ? 1 : x == y ? 0 : 2); }
extern "C" void __sanitizer_cov_trace_cmpd(double x, double y) { float p = (float)x, q = (float)y; uint32_t a, b; std::memcpy(&a, &p, 4); std::memcpy(&b, &q, 4); fzCmp(__builtin_return_address(0), a, b, 4, true, x < y ? -1 : x > y); }
extern "C" void __sanitizer_cov_trace_switch(uint64_t v, uint64_t *c) { void *ret = __builtin_return_address(0); if (g_rec && c[0] && c[0] < 600) fzCmp(ret, v, c[2 + (g_reads + g_src.size() * 7 + v) % c[0]], (uint8_t)(c[1] / 8), false, 0); }
#endif
struct In { std::shared_ptr<std::vector<uint8_t>> m; R5900Context c; uint32_t left; uint64_t seed; bool opaque; Ovr rd, call; };
static uint64_t val(); static float fval(); extern std::mt19937_64 R;
static volatile unsigned long g_serial; static unsigned long g_lastSerial; static void onTick(int) { if (g_serial == g_lastSerial) siglongjmp(g_jmp, SIGALRM); g_lastSerial = g_serial; }
static uint64_t twist(uint64_t v) { switch (R() % 8) { case 0: return v ^ (1ull << (R() % 64)); case 1: return v ^ (1ull << (R() % 32)); case 2: return v + R() % 32 - 16; case 3: return v & 0xff; case 4: return (uint64_t)-(int64_t)v; case 5: return v << (R() % 8); case 6: return (uint32_t)(v >> (R() % 8)); default: return val(); } }
static const double budget = std::getenv("FZ_GUIDED") ? std::atof(std::getenv("FZ_GUIDED")) : 0;
static unsigned fzSearch(const SfcAutoPort &p, const std::vector<uint32_t> &entries, R5900Context &a, R5900Context &b) {
#ifndef FZ_COVER
  return 0;
#else
  static std::unordered_map<uint32_t, std::vector<uint64_t>> miss; static bool loaded = false;
  if (!loaded) { loaded = true; if (FILE *f = std::fopen("missing.txt", "r")) { uint32_t g; unsigned long lo, hi, n, x; while (std::fscanf(f, "%x %lx %lx %lu", &g, &lo, &hi, &n) == 4) { auto &v = miss[g]; v = {lo, hi}; while (n-- && std::fscanf(f, "%lx", &x) == 1) v.push_back(x); } std::fclose(f); } }
  auto it = miss.find(p.address); if (it == miss.end()) return 0; const size_t base0 = (size_t)&__executable_start;
  g_lo = it->second[0] - base0; g_hi = it->second[1] - base0; std::vector<size_t> want; for (size_t k = 2; k < it->second.size(); ++k) want.push_back(it->second[k] - base0); const size_t total = want.size();
  g_edge.assign(1 << 18, 0); g_site.assign(g_hi - g_lo + 1, 0); g_siteRun.assign(g_hi - g_lo + 1, 0); g_siteUsed.clear();
  static std::vector<In> corpus; corpus.clear(); static std::vector<uint8_t> ma(sizeof g_arena); static unsigned bad; static unsigned long runs; bad = 0; runs = 0; static In in;
  timespec t0; clock_gettime(CLOCK_MONOTONIC, &t0); std::signal(SIGALRM, onTick); itimerval tv{{2, 0}, {2, 0}}; setitimer(ITIMER_REAL, &tv, nullptr); static double last; last = 0; g_guided = true;
  static std::vector<Src> src; static std::vector<Cmp> cmps;
  auto secs = [&] { timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (t.tv_sec - t0.tv_sec) + (t.tv_nsec - t0.tv_nsec) * 1e-9; };
  if (int sig = sigsetjmp(g_jmp, 1)) { std::printf("HUNG %s %08x (%s, in the %s)\n", p.name, p.address, sig == SIGFPE ? "divide fault" : "time limit", g_side ? "lifted code" : "original"); ++bad; g_rec = false; }
  while (!want.empty() && bad < 4) {
    const double now = secs(); if (now > budget && now - last > budget || now > 8 * budget) break;
    const bool fresh = corpus.empty() || R() % 8 == 0;
    if (fresh) { in = In{}; if (corpus.empty() || R() % 4 == 0) { in.m = std::make_shared<std::vector<uint8_t>>(sizeof g_arena); for (size_t k = 0; k + 4 <= in.m->size(); k += 4) { uint32_t v; if (R() % 3 == 0) { float f = fval(); std::memcpy(&v, &f, 4); } else v = (uint32_t)val(); std::memcpy(in.m->data() + k, &v, 4); } if (R() % 5 == 0) for (size_t k = 0; k < in.m->size();) { /* text: numbers and words */ uint8_t *q = in.m->data(); auto ch = [&](char c) { if (k < in.m->size()) q[k++] = (uint8_t)c; }; for (unsigned s = R() % 2; s--;) ch(' '); if (R() % 4 == 0) ch("+-"[R() % 2]); for (unsigned d = R() % 22; d--;) ch(R() % 6 ? '0' + R() % 10 : '0'); if (R() % 2) { ch('.'); for (unsigned d = R() % 22; d--;) ch(R() % 3 ? '0' + R() % 10 : '0'); } if (R() % 2) { ch("eEdxX%s"[R() % 7]); if (R() % 2) ch("+-"[R() % 2]); for (unsigned d = R() % 4; d--;) ch('0' + R() % 10); } ch("\0\0,%\n"[R() % 5]); } } else in.m = corpus[R() % corpus.size()].m;
      std::memset((void *)&in.c, 0, sizeof in.c); R5900Context *base = &in.c;
      for (int r = 1; r < 32; ++r) base->r[r] = _mm_set_epi64x((int64_t)R(), (int64_t)val()); for (int r = 0; r < 32; ++r) base->f[r] = fval();
      base->hi = val(); base->lo = val(); base->fcr31 = (uint32_t)R(); for (auto &v : base->vu0_vf) v = _mm_set_ps(fval(), fval(), fval(), fval()); base->vu0_acc = _mm_set_ps(fval(), fval(), fval(), fval());
      base->sa = (uint32_t)(R() % 16) * 8; base->hi1 = val(); base->lo1 = val(); base->cop0_status = (uint32_t)R(); base->cop0_epc = (uint32_t)val(); base->cop0_errorepc = (uint32_t)val(); base->vu0_i = fval(); base->vu0_q = fval(); for (auto &v : base->vi) v = (uint16_t)val();
      base->pc = p.address; if (!entries.empty() && R() % 2) base->pc = entries[R() % entries.size()];  if (R() % 64 == 0) base->pc = p.address + 1; // a pc that is no entry point
      if (R() % 3 == 0) { // two values repeated in every register: equal NaNs, the overflowing division, sums at the limit
        static const uint32_t pick[] = {0x7fc00000u, 0xffc00000u, 0x7f800001u, 0x7f800000u, 0x7f7fffffu, 0x80000000u, 0xffffffffu, 0x7fffffffu, 0x7ffffff0u, 0x7ffffffcu, 0x00000001u, 0u}; uint32_t two[2]; for (auto &w : two) w = pick[R() % 12];
        if (R() % 2) for (int r = 0; r < 32; ++r) if (R() % 8) std::memcpy(&base->f[r], &two[R() % 2], 4);
        if (R() % 2) for (int r = 1; r < 32; ++r) if (R() % 8) base->r[r] = _mm_set_epi64x(0, (int64_t)(int32_t)two[R() % 2]);
        if (R() % 4 == 0) { in.m = std::make_shared<std::vector<uint8_t>>(*in.m); for (size_t k = 0; k + 4 <= in.m->size(); k += 4) std::memcpy(in.m->data() + k, &two[R() % 2], 4); } }
      in.left = R() % 4 ? 2000 : R() % 100; in.seed = R(); in.opaque = R() % 4 != 0;
    } else { // change a kept input, most often a recent one
      in = corpus[R() % 2 ? corpus.size() - 1 - R() % std::min<size_t>(corpus.size(), 8) : R() % corpus.size()];
      for (unsigned k = R() % 4; k--;) switch (R() % 10) {
        case 0: { int r = 1 + R() % 31; in.c.r[r] = _mm_set_epi64x((int64_t)R(), (int64_t)(R() % 2 ? val() : twist((uint64_t)_mm_cvtsi128_si64(in.c.r[r])))); break; }
        case 1: in.c.f[R() % 32] = fval(); break;
        case 2: in.seed = R(); in.call.clear(); break;
        case 3: in.left = R() % 2 ? 2000 : R() % 400; break;
        case 4: in.opaque = !in.opaque; break;
        case 5: if (!entries.empty()) in.c.pc = R() % 4 ? entries[R() % entries.size()] : p.address; break;
        case 6: in.rd.clear(); break;
        default: in.rd[R() % 64] = val(); } }
    // a first run of the original shows the comparisons; then follow them
    static R5900Context base; static uint64_t ta, ca; static uint32_t na; static bool sa;
    auto run = [&](PS2Runtime::RecompiledFunction fn, R5900Context &c, bool rec) { std::memcpy((void *)&c, (void *)&in.c, sizeof c); std::memcpy(g_arena, in.m->data(), sizeof g_arena); g_trace = 0; g_accesses = 0; g_calls = 0; g_reads = 0; g_cycles = 0; g_left = in.left; g_guestUnwinding = false; g_events = 5000; g_opaque = in.opaque; g_callSeed = in.seed; g_ovrRead = &in.rd; g_ovrCall = &in.call; g_prev = 0; ++g_serial;
      g_rec = rec; if (rec) { g_src.clear(); g_cmp.clear(); for (auto s : g_siteUsed) g_siteRun[s] = 0; g_siteUsed.clear(); g_new = 0; }
      static bool stopped; stopped = setjmp(g_stop); if (!stopped) fn(g_arena, &c, nullptr); g_rec = false; return stopped; };
    auto both = [&] { ++runs; g_side = 0; sa = run(p.original, a, true); ta = g_trace; ca = g_cycles; na = g_accesses; std::memcpy(ma.data(), g_arena, ma.size());
      g_side = 1; const bool sb = run(p.fn, b, false); if (sa && sb) std::memcpy((void *)&a, (void *)&b, sizeof a);
      a.branch_pc = b.branch_pc = 0; a.in_delay_slot = b.in_delay_slot = false;
      if (sa != sb || ta != g_trace || ca != g_cycles || na != g_accesses || std::memcmp((void *)&a, (void *)&b, sizeof a) || std::memcmp(ma.data(), g_arena, ma.size()))
        if (!bad++) { std::printf("%s %08x guided: trace %d cycles %llu/%llu acc %u/%u pc %x/%x ended %d/%d entry %x", p.name, p.address, ta == g_trace, (unsigned long long)ca, (unsigned long long)g_cycles, na, g_accesses, a.pc, b.pc, !sa, !sb, in.c.pc);
          for (int r = 1; r < 32; ++r) if (std::memcmp(&a.r[r], &b.r[r], 16)) std::printf(" r%d", r); for (int r = 0; r < 32; ++r) if (std::memcmp(&a.f[r], &b.f[r], 4)) std::printf(" f%d", r); std::puts(""); }
      const bool kept = g_new != 0; if (kept) { size_t w = want.size(); want.erase(std::remove_if(want.begin(), want.end(), [](size_t x) { return g_seen[x]; }), want.end()); if (want.size() != w) last = secs(); corpus.push_back(in); if (corpus.size() > 600) corpus.erase(corpus.begin() + R() % 300); }
      return kept; };
    both();
    for (unsigned hop = 0; hop < 12 && !want.empty() && bad < 4 && !g_cmp.empty(); ++hop) {
      src = g_src; cmps = g_cmp; // prefer comparisons that always came out the same way
      const Cmp *pick = nullptr; for (int t = 0; t < 8; ++t) { const Cmp &c = cmps[R() % 3 ? R() % cmps.size() : cmps.size() - 1 - R() % std::min<size_t>(cmps.size(), 6)]; pick = &c; uint8_t s = g_site[c.site]; if (s == 1 || s == 2 || s == 4 || (R() % 4 == 0 && s < 15)) break; }
      const In before = in; uint64_t x = pick->x, y = pick->y; if (R() % 2) std::swap(x, y); if (!pick->fp && R() % 12 == 0) y = val();
      uint64_t to = y; if (pick->fp) { float f; std::memcpy(&f, &y, 4); switch (R() % 8) { case 4: case 5: f = fval(); break; case 0: f = f + 1.f; break; case 1: f = f - 1.f; break; case 2: f = -f; break; case 3: f = f * 2.f; break; default: break; } uint32_t u; std::memcpy(&u, &f, 4); to = u; } else switch (R() % 4) { case 0: ++to; break; case 1: --to; break; default: break; }
      std::vector<int> hit; const uint64_t mask = pick->size >= 8 ? ~0ull : (1ull << (8 * pick->size)) - 1;
      for (size_t k = 0; k < src.size() && k < pick->src + 1u; ++k) { uint64_t sm = src[k].size >= 8 ? ~0ull : (1ull << (8 * src[k].size)) - 1; uint64_t m = mask & sm; if ((src[k].v & m) == (x & m)) hit.push_back((int)k); }
      std::vector<int> regs; for (int r = 1; r < 32; ++r) if ((((uint64_t)_mm_cvtsi128_si64(in.c.r[r])) & mask) == (x & mask)) regs.push_back(r); for (int r = 0; r < 32; ++r) { uint32_t u; std::memcpy(&u, &in.c.f[r], 4); if (pick->size == 4 && u == (uint32_t)x) regs.push_back(64 + r); }
      auto put = [&](const Src &s, uint64_t v) { if (s.kind == 0) in.rd[s.index] = v; else in.call[s.index] = v; };
      const uint64_t sx = pick->size == 4 && !pick->fp ? (uint64_t)(int64_t)(int32_t)to : to;
      if (!regs.empty() && (hit.empty() || R() % 3 == 0)) { int r = regs[R() % regs.size()]; if (r < 64) in.c.r[r] = _mm_set_epi64x(0, (int64_t)sx); else { uint32_t u = (uint32_t)to; std::memcpy(&in.c.f[r - 64], &u, 4); } }
      else if (!hit.empty() && R() % 5) put(src[hit[R() % 2 ? hit.size() - 1 : R() % hit.size()]], sx);
      else if (!src.empty()) { size_t e = std::min<size_t>(src.size(), pick->src); size_t k = e ? e - 1 - std::min<size_t>(e - 1, R() % 2 ? R() % 4 : R() % 24) : 0; const Src &s = src[k]; switch (R() % 5) { case 0: put(s, sx); break; case 1: put(s, s.v + (to - x)); break; case 2: put(s, twist(s.v)); break; case 3: { float f = fval(); uint32_t u; std::memcpy(&u, &f, 4); put(s, u); break; } default: put(s, val()); } }
      else { int r = 1 + R() % 31; in.c.r[r] = _mm_set_epi64x(0, (int64_t)(R() % 2 ? sx : val())); }
      if (!both() && R() % 3) { in = before; g_src = src; g_cmp = cmps; } }
  }
  itimerval z{}; setitimer(ITIMER_REAL, &z, nullptr); g_guided = false; g_ovrRead = g_ovrCall = nullptr; g_opaque = false; std::signal(SIGALRM, onAlarm);
  std::printf("%s %08x reached %zu of %zu in %lu runs, %zu kept, %.0f s\n", p.name, p.address, total - want.size(), total, runs, corpus.size(), secs()); return bad;
#endif
}
