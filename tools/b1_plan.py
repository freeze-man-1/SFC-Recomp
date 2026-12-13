#!/usr/bin/env python3
"""Play chapter 1 battle 1 to the end with a greedy turn policy, every press found from RAM (docs/tas.md).

  b1_plan.py STATE OUT.mov [--show]

Policy, per party turn:
  * attack the Zombie that the predictor says we can kill or hurt most, if it is in reach now or after a short walk
    (at most MAX_WALK_AP of movement, keeping at least 3 AP for a level III);
  * choose each attack's level with the predictor (tas_battle): the cheapest level that kills, else the highest the
    AP allows;
  * with nothing in reach, end the turn at once (0 AP used: the unit comes round again soonest) and let the Zombies
    walk in during their phase.
Enemy phases run with Square held (fast-forward) and tutorial lines skipped as soon as they take a press.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tas_actions import (C, U, tap, MENU, PICKED, ST_ATTACK, TMP, X, active, cursor_to, end_turn, menu, move_to, pick,  # noqa: E402
                         pos, press_asap, skill, start_turn, state, wait_ready)
from tas_battle import BATTLE, Battle  # noqa: E402
from tas_ctl import Game  # noqa: E402
from tas_path import Map, centre, walk  # noqa: E402

ZOMBIES = [f'Z{i}' for i in range(10)]
MAX_WALK_AP = 2  # (no longer used: units now walk as far as they need, keeping 1 AP to attack, if the spot is safe)
LURE = 78.5      # a Zombie advances in its turn when a party unit is within this: 76.8 and 78.6 woke one, 79.6 did not
LURE_AP = 3      # most AP an idle unit spends walking to wake a far Zombie
COST = {1: 225, 2: 265, 3: 315}   # frames per attack at each level, about
HOLD = {1: 2, 2: 42, 3: 92}


def reach(b, n):
    rec = b.unit(n).rec
    shape, rng, width = b.i32(rec + 0x288), b.f32(rec + 0x28c), b.f32(rec + 0x290)
    # CalcAttackReach 0x129528 / CollectAttackTargets 0x139058 (docs/battle-ram.md): shape 2 is a rectangle in front
    # (FaceAttackTarget turns so a far target sits at its corner), 3 a cone, 4 a circle of radius width round an
    # aim point up to range away (Chiku's bow)
    if shape == 2:
        return math.hypot(rng, width / 2)
    if shape == 4:
        return rng + width
    return rng


def same_level_needed(b, n):
    """Normal attacks of shapes 1-3 hit only targets on the attacker's height level (|dy| < 1); shape 4 any."""
    return b.i32(b.unit(n).rec + 0x288) != 4


def can_target(b, n, z):
    return not same_level_needed(b, n) or abs(b.unit(n).pos[1] - b.unit(z).pos[1]) < 1


def walk_ap(d):
    return 0 if d < 3.34 else int(d / 10 - 1 / 3) + 1


def snapshot(g):
    """The battle model on just the RAM it reads (a few KB instead of all 32 MB, which took the game a long pause
    to send): the unit array, each unit's record, the battle object, the rand state and the framework timers."""
    from tas_battle import FRAMEWORK, IMPURE, NAMES, UNITS
    ram = bytearray(0x2000000)

    def put(a, n):
        a &= 0x1ffffff
        ram[a:a + n] = g.peek(a, n)

    put(UNITS, len(NAMES) * 0x540)
    for i in range(len(NAMES)):
        rec = int.from_bytes(ram[UNITS + i * 0x540 + 8:UNITS + i * 0x540 + 12], 'little') & 0x1ffffff
        if rec:
            put(rec, 0x300)
    put(BATTLE, 0x900)
    put(IMPURE, 4)
    put(int.from_bytes(ram[IMPURE:IMPURE + 4], 'little') + 0x58, 4)
    put(FRAMEWORK, 0x2420)
    return Battle(bytes(ram))


def alive(b):
    return [z for z in ZOMBIES if b.unit(z).hp > 0]


def dist(b, a, z):
    (x1, _, z1), (x2, _, z2) = b.unit(a).pos, b.unit(z).pos
    return math.hypot(x1 - x2, z1 - z2)


def choose_level(b, n, ap):
    """The level for the next attack: the cheapest that kills a target (by the predictor), else the highest affordable."""
    tg = b.targets()
    for lv in (1, 2, 3):
        if lv > ap:
            break
        sim = Battle(b.ram)
        sim.attack(sim.unit(n), lv, [sim.unit(t.name) for t in tg])
        if any(sim.hp[t.name] == 0 for t in tg):
            return lv, tg
    return min(3, ap), tg


def plan_levels(b, n, ap):
    """The first level of the best sequence of attacks on the current targets for the AP left: most kills, then most
    damage, then fewest frames (predictor, exact while the target list stays the same)."""
    import itertools
    tg = [t for t in b.targets() if b.hp[t.name] > 0]
    best = None
    for k in range(1, ap + 1):
        for seq in itertools.product((1, 2, 3), repeat=k):
            if sum(seq) > ap:
                continue
            sim = Battle(b.ram)
            used = 0
            for lv in seq:
                sim.attack(sim.unit(n), lv, [sim.unit(t.name) for t in tg])
                used += 1
                if all(sim.hp[t.name] == 0 for t in tg):
                    break
            if used < len(seq):
                continue  # same as a shorter sequence
            kills = sum(sim.hp[t.name] == 0 for t in tg)
            dmg = sum(b.hp[t.name] - sim.hp[t.name] for t in tg)
            key = (-kills, -dmg, sum(COST[lv] for lv in seq))
            if best is None or key < best[0]:
                best = (key, seq)
    return best[1][0], tg


def attack_once(g, n, level=None):
    """Open the menu, pick Attack, read the targets, charge to the chosen level (level: as planned by the caller, else
    plan_levels on the game's own target list). False if nothing is in range."""
    menu(g, n)
    cursor_to(g, 0)
    try:
        pick(g)
    except RuntimeError:  # nothing in range: Attack cannot be picked; the menu stays open for End
        print(f'    {n}: Attack not available here', flush=True)
        return False
    g.step(22)  # the target list (battle+0x69c) is filled about 21 frames after picking Attack
    b = snapshot(g)
    if not b.targets() or not any(b.hp[t.name] > 0 for t in b.targets()):
        print(f'    {n}: no target in reach, back out', flush=True)
        press_asap(g, X, k=6, ok=lambda g: g.i32(PICKED) == 0)  # back out
        return False
    lv, tg = plan_levels(b, n, b.unit(n).ap)
    if level:
        lv = min(level, b.unit(n).ap)
    pred = Battle(b.ram).attack(b.unit(n), lv, tg)
    press_asap(g, C, hold=HOLD[lv], k=12, ok=lambda g: state(g, n) == ST_ATTACK)
    wait_ready(g, n)
    print(f'    {n} L{lv} -> {pred}  now {[(t.name, g.i32(U[t.name] + 0x130)) for t in tg]}', flush=True)
    return True


def sweep_spots(b, m, n, need=3):
    """Cells Hiro (a multi-target cone unit) could walk to on her next turn and hit `need` or more Zombies from with
    one swing. Other units should not end a move on them (run 18: Zakifon's bait walk took cell (17, 21), the one
    spot in front of three Zombies in a row)."""
    sweeper = next((p for p in PARTY if p != n and b.unit(p).hp > 0 and b.i32(b.unit(p).rec + 0x284) and
                    b.i32(b.unit(p).rec + 0x288) == 3), None)
    if sweeper is None:
        return set()
    zs = alive(b)
    spots = set()
    for c in m.reachable(b, sweeper, ap=6):
        if len(cone_hits(b, sweeper, centre(c), m.level[c] * 10.0, None, zs)) >= need:
            spots.add(c)
    return spots


def advance(g, b, n, m, zs):
    """Nothing to hit this turn: path over the whole map (tas_path, hops included) to the nearest spot n could attack
    some Zombie from, and walk as far along it as this turn's AP allows, stopping at the furthest point that is safe.
    False if there is no way or no safe step."""
    u = b.unit(n)
    x0, _, z0 = u.pos
    # no point walking up if the rest of the party can likely finish every Zombie before n acts again (run 18:
    # Skeleton E spent its turn walking 6 cells and the battle ended before its next turn)
    others = follow_up(b, n, m, everyone=True)
    # never for Hiro (her sweep needs her close: run 20 she stayed back with 4 left and missed the closing triple)
    # and only near the end, where the estimate is short enough to trust
    # (each teammate's turn on one Zombie, covered(); run 28: Skeleton E and Chiku walked up with 4 left and the
    # battle ended before either acted again)
    if n != 'Hiro' and set(zs) <= covered(b, n, m, True):
        print(f'  {n}: the others can finish the last {len(zs)} before its next turn: no advance', flush=True)
        return None  # (None: do not lure either)
    r = reach(b, n) - 3
    level_needed = same_level_needed(b, n)
    # a sweeper (Hiro's cone and circle) heads for the biggest bunch, not the nearest Zombie: run 22 she walked east to
    # a lone Z8 the others finished, then needed 6 AP to reach the closing three in the west and had 1 left
    sweeper = b.i32(u.rec + 0x288) == 3
    bunch = {z: sum(1 for o in zs if math.hypot(b.unit(o).pos[0] - b.unit(z).pos[0],
                                                b.unit(o).pos[2] - b.unit(z).pos[2]) <= 35) for z in zs}
    best = None
    for c, path in m.reachable(b, n, ap='any').items():
        p, y = centre(c), m.level[c] * 10.0
        for z in zs:
            zx, zy, zz = b.unit(z).pos
            if (level_needed and abs(zy - y) >= 1) or math.hypot(zx - p[0], zz - p[1]) > r:
                continue
            # a Zombie the others can finish before n's next turn is no goal (run 27: Hiro walked to Z1, which
            # had 160 damage coming against 96 HP, not to Z0 or Z9 that nobody else could kill)
            key = (others.get(z, 0) >= b.unit(z).hp, len(path), b.unit(z).hp)  # (bunch-first, run 24: worse)
            if best is None or key < best[0]:
                best = (key, z, path)
    if best is None:
        return False
    _, z, path = best
    disc = 10 * u.ap + 3.33
    k = 0
    while k + 1 < len(path) and math.hypot(centre(path[k + 1])[0] - x0, centre(path[k + 1])[1] - z0) <= disc:
        k += 1
    # advancing is judged on a typical Zombie hit, not the worst: run 15's units crept 1-2 cells a turn at the end
    # (a death still rolls back to the unit's earlier turn)
    keep = sweep_spots(b, m, n)
    near = lambda c: any(math.hypot(centre(c)[0] - centre(q)[0], centre(c)[1] - centre(q)[1]) < 10 for q in keep)
    while k > 0 and (b.unit(n).hp <= ADVANCE_HIT * len(threats(b, centre(path[k]), (), n)) or near(path[k])):
        k -= 1
    if k == 0:
        return False
    walk(g, n, m, path[:k + 1])
    print(f'  {n}: advances toward {z} ({len(path) - 1} cells away), {k} cells to {path[k]}, AP {g.i32(U[n] + 0x12c)}',
          flush=True)
    return True


def lure(g, b, n, zs):
    """Nothing to hit: if a Zombie is out of every party unit's wake-up distance and n can get within it on a short
    walk, walk just that far toward it so it comes to us in its turn; else stand still (0 AP spent)."""
    party = [p for p in ('Hiro', 'Sato', 'Zak', 'Chiku', 'SkD', 'SkE') if b.unit(p).hp > 0]
    asleep = [z for z in zs if min(dist(b, p, z) for p in party) > LURE]
    best = None
    for z in asleep:
        need = dist(b, n, z) - (LURE - 1)
        if 0 < need <= LURE_AP * 10 - 1 and safe(b, n, toward(b, n, z, LURE - 1)) and (best is None or need < best[0]):
            best = (need, z)
    if best is None:
        print(f'  {n}: nothing in reach, end', flush=True)
        return False
    need, z = best
    d = move_to(g, n, z, stop=LURE - 1, limit=600)
    print(f'  {n}: walks {need:.1f} toward {z} to lure it (now {d:.1f}), AP {g.i32(U[n] + 0x12c)}', flush=True)
    return True


ZOMBIE_REACH = 79.0  # a Zombie can walk and hit anyone this close in its turn (= LURE, measured)
ZOMBIE_HIT = 65      # most one Zombie took off a unit in one enemy phase (it can attack more than once: Skeleton D
                     # lost 125 to two in run 9)
ADVANCE_HIT = 45     # a typical Zombie phase on one unit (run 9-15 hits: 12-46 each, two attacks at most)
WAIT_FIRST = {'Hiro'}  # end the first turn on the spot: the Zombies walk in and bunch up for Hiro's cone
# TAS_BAIT=1: Hiro is the bait instead: she walks up on her first turn so the Zombies line up in front of her for a
# sweep, and the others do not advance or lure on their first turn (they still attack what they can reach)
BAIT = os.environ.get('TAS_BAIT') == '1'
if BAIT:
    WAIT_FIRST = set()
HOLD_FIRST = {'Sato', 'Zak', 'Chiku', 'SkD', 'SkE'} if BAIT else set()
PARTY = ('Hiro', 'Sato', 'Zak', 'Chiku', 'SkD', 'SkE')
HOME = {}            # where each party unit started: the way back to safety
SEEN = set()         # units that have had a turn
CAUTIOUS = {}        # unit -> how careful (after it died): no walking up to attack, no luring, keep back


def threats(b, p, skip=(), n=None):
    """Living Zombies that could reach point p (x, z) in the coming enemy phase. With n (the unit that would stand at
    p): only those for which p is nearer than every other living party unit, since a Zombie (AI tactic 0) goes for
    the nearest one (docs/battle-formulas.md, "Enemy wake-up distance")."""
    out = []
    for z in alive(b):
        if z in skip:
            continue
        zx, _, zz = b.unit(z).pos
        d = math.hypot(zx - p[0], zz - p[1])
        if d > ZOMBIE_REACH:
            continue
        if n is not None and any(math.hypot(zx - b.unit(q).pos[0], zz - b.unit(q).pos[2]) < d - 2
                                 for q in PARTY if q != n and b.unit(q).hp > 0):
            continue
        out.append(z)
    return out


def safe(b, n, p, hp=None, skip=()):
    """n would live through every Zombie that would go for it at p."""
    return (b.unit(n).hp if hp is None else hp) > ZOMBIE_HIT * len(threats(b, p, skip, n))


def cone_hits(b, n, p, y, z, zs, face=None, with_face=False):
    """Zombies a multi-target cone (shape 3, Hiro) hits from p: same level, within range and within the half-angle
    (rec+0x294, kept a little inside) of the way the attack faces. The first attack of a turn turns the attacker to
    the first unit in turn order that is in reach (FindFirstTargetInReach 0x1387e0; run 16's Hiro faced Z0 and missed
    Z2); later attacks keep that facing (face, radians) while anything is still inside the cone (run 17: after Z0
    died the second level III still faced Z0's way and hit only Z1). z: the facing when nothing is in reach."""
    rec = b.unit(n).rec
    rng, half = b.f32(rec + 0x28c) - 1, b.f32(rec + 0x294) * 0.85
    inreach = [o for o in zs if abs(b.unit(o).pos[1] - y) < 1 and
               math.hypot(b.unit(o).pos[0] - p[0], b.unit(o).pos[2] - p[1]) <= rng]
    ang = {o: math.atan2(b.unit(o).pos[2] - p[1], b.unit(o).pos[0] - p[0]) for o in inreach}
    inside = lambda a0, o: abs((math.degrees(ang[o] - a0) + 180) % 360 - 180) < half
    hits = [o for o in inreach if face is not None and inside(face, o)]
    if not hits:
        first = next((o for o in turn_order(b) if o in inreach), None) or z
        if first is None:
            return ([], None) if with_face else []
        face = ang[first] if first in ang else math.atan2(b.unit(first).pos[2] - p[1], b.unit(first).pos[0] - p[0])
        hits = [o for o in inreach if o == first or inside(face, o)]
    return (hits, face) if with_face else hits


def expected_kills(b, n, targets, ap, cache):
    """Zombies among targets the predictor says n kills with ap AP of attacks (level III while it can, the rest at
    what is left)."""
    key = (tuple(sorted(targets)), ap)
    if key not in cache:
        sim = Battle(b.ram)
        while ap > 0 and any(sim.hp[t] > 0 for t in targets):
            lv = min(3, ap)
            sim.attack(sim.unit(n), lv, [sim.unit(t) for t in targets if sim.hp[t] > 0])
            ap -= lv
        cache[key] = {t for t in targets if sim.hp[t] <= 0}
    return cache[key]


def toward(b, n, z, stop):
    """The point stop units short of Zombie z on the line from n (where move_to ends up)."""
    (x, _, y), (zx, _, zy) = b.unit(n).pos, b.unit(z).pos
    d = math.hypot(zx - x, zy - y)
    if d <= stop:
        return x, y
    f = (d - stop) / d
    return x + (zx - x) * f, y + (zy - y) * f


def retreat(g, n):
    """With AP left and in danger, walk back toward the start until safe (or out of AP)."""
    b = snapshot(g)
    while g.i32(U[n] + 0x12c) > 0:
        x, _, z = b.unit(n).pos
        if safe(b, n, (x, z)):
            return
        hx, hz = HOME[n]
        if math.hypot(hx - x, hz - z) < 2:
            return
        ap = g.i32(U[n] + 0x12c)
        move_to(g, n, (hx, 0.0, hz), stop=1.0, limit=120)
        b = snapshot(g)
        print(f'  {n}: falls back to ({b.unit(n).pos[0]:.0f}, {b.unit(n).pos[2]:.0f}), AP {ap} -> '
              f'{g.i32(U[n] + 0x12c)}', flush=True)
        if g.i32(U[n] + 0x12c) == ap:
            return  # cannot move further


# Slot-1 skills in this battle (runs/tas-scratch/research/sp-skills.md): 1 AP + 100 SP each, always hit, no height
# check. dmg: the low end against a Zombie at morale 100 (about +0.5% per morale point above); frames: from the menu
# press until the unit takes commands again (measured: Sato 560, Hiro 900).
SKILL = {
    'Hiro': dict(kind='circle', reach=34.0, dmg=62, frames=900, morale=100, morale_cost=5),  # every enemy within 35
    'Sato': dict(kind='shot', reach=59.0, dmg=43, frames=560),  # r=5 circle aimed up to 55 away: one target
    'Zak': dict(kind='shot', reach=59.0, dmg=43, frames=560),
    'SkD': dict(kind='shot', reach=59.0, dmg=36, frames=560),
    'Chiku': dict(kind='heal', reach=59.0, frac=0.50, frames=560),
    'SkE': dict(kind='heal', reach=59.0, frac=0.31, frames=560),
}


class Sim:
    """Just the state a turn's actions change: HP, the RNG, morale (copied cheaply for the sequence search)."""
    def __init__(self, b, hp=None, rng=None, morale=None, face=None):
        self.b = b
        self.face = face
        self.hp = dict(b.hp if hp is None else hp)
        self.rng = b.rng if rng is None else rng
        self.morale = dict(b.morale if morale is None else morale)

    def copy(self):
        return Sim(self.b, self.hp, self.rng, self.morale, self.face)

    def attack(self, n, lv, targets):
        """Returns the SP the attacker gains: round(100 * dealt / maxHP_d) per hit, at least 1 (battle-formulas.md),
        so a level III can pay for a skill later in the same turn."""
        sim = Battle(self.b.ram)
        sim.hp, sim.rng, sim.morale = self.hp, self.rng, self.morale
        out = sim.attack(sim.unit(n), lv, [sim.unit(t) for t in targets if self.hp[t] > 0])
        self.rng = sim.rng
        return sum(max(1, round(100 * d / self.b.unit(t).max_hp)) for t, hit, d, _ in out if hit)

    def skill(self, n, targets):
        sk = SKILL[n]
        d = int(sk['dmg'] * (1 + (self.morale[1] - 100) * 0.005))
        for t in targets:
            if self.hp[t] <= 0:
                continue
            self.rng = tas_lcg(self.rng)  # one damage roll per target
            self.hp[t] = max(0, self.hp[t] - d)
            if self.hp[t] == 0:
                self.rng = tas_lcg(self.rng)  # kill EXP roll
                self.morale[1] = min(150, self.morale[1] + 3)
                self.morale[2] = max(0, self.morale[2] - 4)
        self.morale[1] = max(0, self.morale[1] - sk.get('morale_cost', 0))


def tas_lcg(state):
    return (state * 1103515245 + 12345) & 0xffffffff


VALUE_PER_FRAME = 0.04  # damage that does not kill must beat this per frame spent (run 13 at 0.12: units held back AP and
                        # the Zombies lived longer; L III ~0.17, a shot ~0.09, Chiku's arrow ~0.065)


SETUP = 0.8      # a Zombie left low enough for the units that act before it to finish counts as this much of a kill


def turn_order(b):
    """Units in the order they act next (battle+0x6d4, sorted by CT u+0x138; InsertUnitByCT 0x13a5b8)."""
    if getattr(b, '_order', None) is not None:
        return b._order
    out = []
    for k in range(32):
        a = b.i32(BATTLE + 0x6d4 + 4 * k) & 0x1ffffff
        if a:
            u = next((v for v in b.units.values() if v.u == a), None)
            if u and u.hp > 0:
                out.append(u.name)
    b._order = out
    return out


def mean_l3(b, p, z, tries=8):
    sim = Battle(b.ram)
    total = 0
    for k in range(tries):
        sim.rng = (b.rng + 7919 * k) & 0xffffffff
        total += sum(d for _, hit, d, _ in sim.attack(sim.unit(p), 3, [sim.unit(z)], apply=False))
    return total / tries


def follow_up(b, n, m=None, everyone=False, matrix=False):
    """For each living Zombie, the damage other party units can likely add before it acts: those ahead of it in the
    turn order (after n) who can get in reach of it in their turn (tas_path search with their full AP, so hops up a
    ledge count), with normal attacks (two level III from where they stand, one after walking) or skills."""
    order = turn_order(b)
    reach_cells = {}
    out = {}
    per = {}
    for z in alive(b):
        # everyone: all other party units (each acts once before n's next turn), not just those ahead of z
        before = [p for p in PARTY if p != n] if everyone else (order[:order.index(z)] if z in order else [])
        zu = b.unit(z)
        d = 0
        for p in before:
            if p == n or p not in PARTY:
                continue
            u = b.unit(p)
            gap = math.hypot(u.pos[0] - zu.pos[0], u.pos[2] - zu.pos[2])
            sk = SKILL.get(p, {})
            l3 = mean_l3(b, p, z)
            shot = int(sk['dmg'] * (1 + (b.morale[1] - 100) * 0.005)) if sk.get('kind') in ('shot', 'circle') else 0
            nshots = u.sp // 100 if shot else 0

            def turn(ap_left, melee_ok):
                # the best mix of shots (1 AP each) and attacks (level III per 3 AP) with ap_left (run 30: Sato's
                # shot plus two level III solo a full Z8, which "attacks or shots" did not see)
                best_ = 0
                for k in range(0, min(nshots, ap_left) + 1):
                    rest = ap_left - k
                    mel = (rest // 3) * l3 + (0.6 * l3 if rest % 3 == 2 else 0.3 * l3 if rest % 3 else 0)
                    best_ = max(best_, k * shot + (mel if melee_ok else 0))
                return best_
            r = reach(b, p) - 3
            level_ok = lambda yy: not same_level_needed(b, p) or abs(yy - zu.pos[1]) < 1
            best = 0
            if gap <= reach(b, p) - 0.5 and level_ok(u.pos[1]):  # in reach where it stands (run 30: Sato 14.4 from Z8)
                best = turn(7, True)
            elif m is not None and gap <= 10 * 7 + r:
                if p not in reach_cells:
                    reach_cells[p] = m.reachable(b, p, ap=6)
                if any(math.hypot(centre(c)[0] - zu.pos[0], centre(c)[1] - zu.pos[2]) <= r and
                       level_ok(m.level[c] * 10) for c in reach_cells[p]):
                    best = turn(4, True)  # after a walk: about 3 AP of it, the rest to hit
            if shot:  # (Hiro's circle too: it reaches 34 round her)
                if gap <= sk['reach']:
                    best = max(best, turn(7, False))
                elif gap <= 10 * 6 + sk['reach']:
                    best = max(best, turn(7 - math.ceil((gap - sk['reach']) / 10), False))
            melee, shots = best, 0
            d += max(melee, shots)
            per[p, z] = max(melee, shots)
        out[z] = d
    return (out, per) if matrix else out


def covered(b, n, m, everyone=False):
    """Zombies the other units are sure to finish (before the Zombie's turn, or with everyone=True before n's next
    turn), each teammate's turn spent on one Zombie only: follow_up adds a unit's damage to every Zombie it could
    reach, so three Zombies around Skeleton D all looked finished (run 28 check: Hiro then skipped her triple).
    Weakest first, each taking the strongest free hitters it needs."""
    _, per = follow_up(b, n, m, everyone, matrix=True)
    used, out = set(), set()
    top = {}
    for (p, q), d in per.items():
        top[p] = max(top.get(p, 0), d)
    for z in sorted(alive(b), key=lambda z: b.unit(z).hp):
        # teammates for whom z is (near) their best target first: run 30 gave Sato, the one who could solo Z8, to
        # Z0, which Hiro and Chiku could share
        hit = sorted(((d / top[p], d, p) for (p, q), d in per.items() if q == z and d > 0 and p not in used),
                     reverse=True)
        got, take = 0, []
        for _, d, p in hit:
            if got >= b.unit(z).hp:
                break
            got += d
            take.append(p)
        if got >= b.unit(z).hp:
            # (Hiro's circle hits every Zombie round her, so she can cover several)
            used.update(q for q in take if SKILL.get(q, {}).get('kind') != 'circle')
            out.add(z)
    return out


def worth(res):
    """How good a sequence result (kills, damage, frames, actions[, set-ups]) is: kills (a set-up for a finish
    before the Zombie's own turn counts SETUP of one: its turn costs frames and HP), then damage less its frames."""
    return res[0] + SETUP * (res[4] if len(res) > 4 else 0), res[1] - VALUE_PER_FRAME * res[2]


def best_sequence(b, n, melee, shot, ap, sp, cache, follow=None, cone=None, face0=None, follow_all=None,
                  cov=frozenset(), cov_all=frozenset()):
    """The best actions from one spot: normal attacks (levels I-III, exact predictor) on the melee targets and skill
    casts on the skill targets, within the AP and SP left. Best = most kills, then most damage that counts (none past
    0 HP), then fewest frames: a level I that finishes a Zombie beats a 560-frame skill that does the same.
    cone = (p, y, zs) for a cone unit: the attack's targets are worked out again after every action from who is
    still alive (a kill turns the next attack to the next Zombie in turn order), so "fire circle, then a level III
    on the two it left low" is seen.
    Returns (kills, damage, frames, [actions], set-ups, HP after) with actions ('A', level) or ('S', shot target or None for the circle)."""
    key = (melee, shot, ap, sp // 100, cone and (round(cone[0][0], 1), round(cone[0][1], 1)))
    if key in cache:
        return cache[key]
    sk = SKILL.get(n)
    names = set(melee) | set(shot)
    if cone:
        names |= set(cone_hits(b, n, cone[0], cone[1], None, cone[2])) | {
            o for o in cone[2] if abs(b.unit(o).pos[1] - cone[1]) < 1 and
            math.hypot(b.unit(o).pos[0] - cone[0][0], b.unit(o).pos[2] - cone[0][1]) <= reach(b, n)}
    start = {t: b.hp[t] for t in names}
    best = [(0, 0, 0, [], 0, dict(b.hp))]
    follow = follow or {}
    follow_all = follow if follow_all is None else follow_all
    # it may end the battle: every Zombie left is in reach AND their HP is within what this turn could deal (run 27:
    # all four were in Zakifon's shot range, 343 HP, and he shot a 45 HP one the others were sure to finish)
    endgame = set(alive(b)) <= names and \
        sum(max(0, b.hp[t]) for t in names) <= min(ap, sp // 100) * 60 + ap * 25

    def go(sim, ap, sp, frames, seq):
        # (kills and damage on Zombies the team covers count in full: run 30 discounted them and everyone left the
        # last Zombie to someone else for six turns, 31706; covered Zombies are only kept from specials, below)
        kills = sum(1 for t in names if sim.hp[t] <= 0)
        dmg = sum(start[t] - sim.hp[t] for t in names)
        setups = sum(1 for t in names if 0 < sim.hp[t] <= follow.get(t, 0) < start[t])
        if worth((kills, dmg, frames, seq, setups)) > worth(best[0]):
            best[0] = (kills, dmg, frames, list(seq), setups, dict(sim.hp))
        face = sim.face
        if cone:
            now, face = cone_hits(b, n, cone[0], cone[1], None, [t for t in cone[2] if sim.hp[t] > 0], sim.face, True)
            now = tuple(now)
        else:
            now = melee
        if any(sim.hp[t] > 0 for t in now):
            for lv in (1, 2, 3):
                if lv <= ap:
                    s2 = sim.copy()
                    s2.face = face
                    gain = s2.attack(n, lv, now)
                    go(s2, ap - lv, min(300, sp + gain), frames + COST[lv], seq + [('A', lv)])
        # a skill is worth its long cast only on work the others won't do anyway (run 20: Hiro cast her circle a
        # second time for one Zombie Skeleton D was about to finish, and later on a lone Zombie it didn't kill).
        # One target: only if nobody in the coming round could finish it, even after its turn (run 23: Zakifon
        # walked round Hiro and shot a 38 HP Zombie, 1164 frames, that Sato could finish right after its turn)
        # Every Zombie left is in this unit's reach: it may end the battle now, so any shot counts (run 24: Sato had
        # 300 SP and both last Zombies next to him, attacked one of them, and the battle went on 2900 frames)
        live = [t for t in shot if sim.hp[t] > 0]
        useful = [t for t in live if endgame or t not in cov_all]
        if shot and sk and sk['kind'] != 'heal' and ap >= 1 and sp >= 100 and sim.morale[1] >= sk.get('morale', 0):
            if sk['kind'] == 'circle':
                if len(live) >= 2 or any(sim.hp[t] <= sk['dmg'] for t in useful):
                    s2 = sim.copy()
                    s2.skill(n, shot)
                    go(s2, ap - 1, sp - 100, frames + sk['frames'], seq + [('S', None)])
            else:
                for t in useful:  # a shot hits one Zombie: each one in reach is its own choice
                    s2 = sim.copy()
                    s2.skill(n, [t])
                    go(s2, ap - 1, sp - 100, frames + sk['frames'], seq + [('S', t)])

    go(Sim(b, face=face0), ap, sp, 0, [])
    cache[key] = best[0]
    return best[0]


def skill_targets(b, n, p, z, zs):
    """Who n's damage skill hits from p: Hiro's circle every living Zombie within its radius; a shot any one Zombie in
    reach (2D: skills ignore height)."""
    sk = SKILL.get(n)
    if not sk or sk['kind'] == 'heal':
        return ()
    near = lambda t: math.hypot(b.unit(t).pos[0] - p[0], b.unit(t).pos[2] - p[1]) <= sk['reach']
    # (a shot: every Zombie in reach, as each is a choice of target; best_sequence picks)
    return tuple(sorted(t for t in zs if near(t)))


def heal_turn(g, n):
    """A healer with SP casts on the worst-hurt ally in reach while one is at half HP or less."""
    sk = SKILL.get(n)
    while sk and sk['kind'] == 'heal':
        b = snapshot(g)
        u = b.unit(n)
        if u.ap < 1 or u.sp < 100:
            return
        hurt = [(b.unit(a).hp / b.unit(a).max_hp, a) for a in PARTY if 0 < b.unit(a).hp <= b.unit(a).max_hp * 0.5 and
                math.hypot(b.unit(a).pos[0] - u.pos[0], b.unit(a).pos[2] - u.pos[2]) <= sk['reach']]
        # only an ally a Zombie could actually kill in the next enemy phase (run 23: Skeleton E healed Zakifon with
        # one 14 HP Zombie left, which died before anyone was hit again)
        hurt = [(f, a) for f, a in hurt if b.unit(a).hp <= ZOMBIE_HIT * len(threats(b, (b.unit(a).pos[0], b.unit(a).pos[2]), (), a))]
        if not hurt:
            return
        _, a = min(hurt)
        hp = b.unit(a).hp
        ok = skill(g, n, target=a)
        print(f'  {n}: heals {a} ({hp} -> {g.i32(U[a] + 0x130)} of {b.unit(a).max_hp})' if ok else
              f'  {n}: could not aim the heal at {a}', flush=True)
        if not ok:
            return


def party_turn(g, n):
    b = snapshot(g)
    zs = alive(b)
    if not zs:
        return
    r = reach(b, n) - 3
    careful = CAUTIOUS.get(n, 0)
    # every cell n can walk to this turn (tas_path: height levels, hops, other units), keeping 1 AP to attack; pick
    # the spot and Zombie that leave the most AP, where n survives the reply
    m = Map.read(g)
    x0, y0, z0 = b.unit(n).pos
    here = Map.cell(b.unit(n).pos)
    paths = {here: [here]} if careful or b.unit(n).ap < 2 else m.reachable(b, n, ap=b.unit(n).ap - 1)
    level_needed = same_level_needed(b, n)
    multi = b.i32(b.unit(n).rec + 0x284) and b.i32(b.unit(n).rec + 0x288) == 3
    if n in WAIT_FIRST and n not in SEEN:
        SEEN.add(n)
        print(f'  {n}: first turn, wait for the Zombies to come', flush=True)
        end_turn(g, n, idle=True)
        return
    heal_turn(g, n)
    b = snapshot(g)
    x0, y0, z0 = b.unit(n).pos
    best = None
    cache = {}
    follow = follow_up(b, n, m)
    follow_all = follow_up(b, n, m, everyone=True)
    cov, cov_all = covered(b, n, m), covered(b, n, m, True)
    now = len(threats(b, (x0, z0), (), n))  # Zombies that would go for n if it stayed put
    for c, path in paths.items():
        p = (x0, z0) if c == here else centre(c)
        y = y0 if c == here else m.level[c] * 10.0
        ap = walk_ap(math.hypot(p[0] - x0, p[1] - z0))
        if ap >= b.unit(n).ap:
            continue
        for z in zs + [None]:
            melee = ()
            if z is not None:
                zx, zy, zz = b.unit(z).pos
                if not (level_needed and abs(zy - y) >= 1) and \
                        math.hypot(zx - p[0], zz - p[1]) <= (r + 3 - 1 if c == here else r):
                    # a cone unit (Hiro) hits every Zombie in front: wants the spot that catches the most
                    melee = tuple(sorted(cone_hits(b, n, p, y, z, zs) if multi else [z]))
            shot = skill_targets(b, n, p, z, zs)
            if not melee and not shot:
                continue
            res = best_sequence(b, n, melee, shot, b.unit(n).ap - ap, b.unit(n).sp, cache, follow,
                                (p, y, tuple(zs)) if multi and melee else None, follow_all=follow_all,
                                cov=cov, cov_all=cov_all)
            kills, dmg, frames, seq = res[:4]
            if not seq:
                continue
            dead = {t for t in zs if res[5][t] <= 0}
            left = len(threats(b, p, dead, n))
            # standing to fight is fine if walking off would be no safer
            if not (safe(b, n, p, skip=dead) or (c == here and left <= now)):
                continue
            k_, v_ = worth(res)
            # focus fire: after kills and set-ups, the most hurt Zombie (the hill Zombie in run 11 died in round one
            # from three units on it; run 14 split onto a Zombie Hiro's sweep killed anyway)
            # (only between options worth about the same: run 15 walked off to put one skill on the weakest Zombie
            # instead of full attacks on a near one)
            score = (-k_, -round(v_ / 10), b.unit(z).hp if z else 999, -v_, left, ap, len(path))
            if best is None or score < best[0]:
                best = (score, z, c, path, len(set(melee) | set(shot)), kills, seq)
    first = n not in SEEN
    SEEN.add(n)
    if best is None:
        hold = first and n in HOLD_FIRST
        moved = False
        if not (careful or hold):
            moved = advance(g, b, n, m, zs)
            moved = False if moved is None else (moved or lure(g, b, n, zs))
        if not moved:
            retreat(g, n)
            moved = g.i32(U[n] + 0x12c) != b.unit(n).ap
        end_turn(g, n, idle=not moved)
        return
    _, z, c, path, k, kills, seq = best
    if c != here:
        walk(g, n, m, path)
    print(f'  {n}: going for {z} ({k} in reach, {kills} kills expected, plan {seq}) from {c} lv {m.level[c]}, '
          f'AP {g.i32(U[n] + 0x12c)}', flush=True)
    # carry the plan out one action at a time, planning again from what really happened after each (face: where this
    # turn's attacks have turned a cone unit, which the next attack keeps while it still covers a Zombie)
    face = None
    while g.i32(U[n] + 0x12c) > 0 and alive(snapshot(g)) and not g.i32(BATTLE + 0x7a4):
        b = snapshot(g)
        zs = alive(b)
        p = (b.unit(n).pos[0], b.unit(n).pos[2])
        y = b.unit(n).pos[1]
        aim = z if z in zs else None
        cands = [aim] + [t for t in zs if t != aim] if aim else zs
        pick_ = None
        fu = follow_up(b, n, m)  # once per action (it searches paths for every teammate)
        fu_all = follow_up(b, n, m, everyone=True)
        cv, cv_all = covered(b, n, m), covered(b, n, m, True)
        for t in cands + [None]:
            melee = ()
            if t is not None and can_target(b, n, t) and dist(b, n, t) <= r + 2:
                melee = tuple(sorted(cone_hits(b, n, p, y, t, zs) if multi else [t]))
            shot = skill_targets(b, n, p, t, zs)
            if melee or shot:
                res = best_sequence(b, n, melee, shot, b.unit(n).ap, b.unit(n).sp, {}, fu,
                                    (p, y, tuple(zs)) if multi and melee else None, face, follow_all=fu_all,
                                    cov=cv, cov_all=cv_all)
                if res[3] and (pick_ is None or worth(res) > worth(pick_[0])):
                    pick_ = (res, t, shot)
        if pick_ is None:
            break
        seq, t, shot = pick_[0][3], pick_[1], pick_[2]
        act = seq[0]
        if act[0] == 'S':
            if act[1]:
                shot = (act[1],)
            hp0 = {q: b.hp[q] for q in shot}
            if not skill(g, n, target=act[1]):
                print(f'    {n}: skill found no target', flush=True)
                break
            print(f'    {n} skill -> {[(q, hp0[q], g.i32(U[q] + 0x130)) for q in shot]}', flush=True)
        else:
            if multi:
                _, face = cone_hits(b, n, p, y, None, zs, face, True)
            if not attack_once(g, n, act[1]):
                break
    if g.i32(BATTLE + 0x7a4) or not alive(snapshot(g)):
        return  # won: the results screen follows, no turn to end
    if state(g, n) != 15:
        retreat(g, n)
        end_turn(g, n)


def main():
    """--resume PREFIX.mov: STATE is a later point of the run PREFIX.mov records; OUT gets PREFIX's lines up to it."""
    state_file, out = sys.argv[1], sys.argv[2]
    prefix = sys.argv[sys.argv.index('--resume') + 1] if '--resume' in sys.argv else None
    with Game(show='--show' in sys.argv) as g:
        g.step(30)
        g.load(state_file)
        start = g.tick
        if not prefix:
            tap(g, C)  # the Win/Lose window takes Circle on its first frame (UiClickLatch)
        b0 = snapshot(g)
        HOME.update({p: (b0.unit(p).pos[0], b0.unit(p).pos[2]) for p in PARTY})
        if prefix:
            for line in open(prefix, encoding="utf-8").read().split('\n')[1:]:
                w = line.split()
                if w and not w[0].startswith('#') and int(w[0]) < start:
                    g.inputs.append((int(w[0]), int(w[1], 16), *(int(x, 16) for x in (w[2:] or ['80'] * 4))))
            start = 0
            SEEN.update(PARTY)  # resuming mid-battle: everyone has had a first turn
        turns = os.path.join(TMP, 'turns')
        os.makedirs(turns, exist_ok=True)
        checkpoints = []  # (tick, unit, state file) at the start of every party turn
        while True:
            b = snapshot(g)
            if not alive(b) or g.i32(BATTLE + 0x7a4):
                print('all Zombies down at', g.tick, flush=True)
                break
            dead = [p for p in PARTY if b.unit(p).hp <= 0]
            if dead:
                # go back to the dead unit's last turn and play it (and the ones after) more carefully
                p = dead[0]
                CAUTIOUS[p] = CAUTIOUS.get(p, 0) + 1
                back = [c for c in checkpoints if c[1] == p]
                # each further death of the same unit goes one more of its turns back
                c = back[-min(CAUTIOUS[p], len(back))] if back else checkpoints[-1]
                checkpoints = checkpoints[:checkpoints.index(c) + 1]
                print(f'** {p} died by {g.tick}: back to {c[1]}\'s turn at {c[0]}, {p} careful '
                      f'(level {CAUTIOUS[p]})', flush=True)
                g.load(c[2])
                n = c[1]
            else:
                n = start_turn(g)
                path = os.path.join(turns, f'{g.tick}.state')
                g.save(path)
                checkpoints.append((g.tick, n, path))
            print(f'{g.tick}: {n} (Zombies left {len(alive(snapshot(g)))}, morale {snapshot(g).morale}, '
                  f'hp {[snapshot(g).unit(q).hp for q in PARTY]})', flush=True)
            try:
                party_turn(g, n)
            except RuntimeError as e:  # a press the game never took: redo this turn carefully
                print(f'** {n}: {e}; redo the turn carefully', flush=True)
                CAUTIOUS[n] = CAUTIOUS.get(n, 0) + 1
                g.load(checkpoints[-1][2])
                party_turn(g, n)
            g.write_movie(out, since=start)
        t0 = g.tick
        while not g.i32(BATTLE + 0x7a4) and g.tick - t0 < 600:
            g.step(1)
        print('battle won flag at', g.tick if g.i32(BATTLE + 0x7a4) else None, flush=True)
        g.step(60)
        g.write_movie(out, since=start)
        g.save(os.path.splitext(out)[0] + '.end.state')


if __name__ == '__main__':
    main()
