#!/usr/bin/env python3
"""Battle state from RAM and an offline model of the normal attack (docs/battle-formulas.md).

The game's rand() runs only when something is decided (a hit, a damage roll, an AI choice), never per frame, so the
outcome of an attack follows from the RNG state in RAM and the choices made, not from when Circle is released.

    from tas_battle import Battle
    b = Battle(ram)                       # ram: bytes of EE RAM from 0 (Game.peek(0, 0x2000000) or a dump)
    b.attack(b.unit('Hiro'), level=3)     # -> results per target, using b.targets() and b.rng
"""
import struct

BATTLE = 0xbbddc0          # battle object (chapter 1, battle 1; found by its morale words)
UNITS = 0x12ff8c0           # first unit; units are 0x540 apart
NAMES = ['Hiro', 'Sato', 'Zak', 'Chiku'] + [f'Z{i}' for i in range(10)] + ['SkD', 'SkE']
IMPURE = 0x31686c           # newlib _impure_ptr; rand state at +0x58
# RunFrame (0x103718) adds the elapsed guest milliseconds to framework+0x241c and, once that passes 20000, calls
# srand(guest ms timer at framework+0xc) and clears it: the RNG is reseeded about every 20 s of game time (1200
# frames), with a seed fixed by the frame. Between reseeds only the number of rand() calls matters.
FRAMEWORK = 0x87c5c0


def lcg(state):
    state = (state * 1103515245 + 12345) & 0xffffffff
    return state, state & 0x7fffffff


class Unit:
    STAT = {'STR': (0x220, 0x140), 'VIT': (0x224, 0x144), 'AGL': (0x228, 0x148), 'INT': (0x22c, 0x14c),
            'LUK': (0x230, 0x150)}

    def __init__(self, b, addr, name):
        self.b, self.u, self.name = b, addr, name
        self.rec = b.i32(addr + 8) & 0x1ffffff

    def i(self, o):
        return self.b.i32(self.u + o)

    def stat(self, s):
        base, slot = self.STAT[s]
        return self.b.i32(self.rec + base) + sum(self.i(slot + d) for d in (0, 0x58, 0xa4, 0xf0, 0x13c, 0x18c))

    side = property(lambda s: s.i(0x30))
    lv = property(lambda s: s.i(0x128))
    hp = property(lambda s: s.i(0x130))
    ap = property(lambda s: s.i(0x12c))
    sp = property(lambda s: s.i(0x134))
    flags = property(lambda s: s.i(0x174))
    cls = property(lambda s: s.b.i32(s.rec + 0x20c))
    pos = property(lambda s: struct.unpack_from('<fff', s.b.ram, s.u + 0x84))

    def equip_count(self, bit):  # CountEquipFlag 0x143a60
        return sum(1 for o in (0x1cc, 0x218, 0x264, 0x2b0) if self.i(o) & bit)

    @property
    def max_hp(self):
        base, vit = self.b.i32(self.rec + 0x218), self.stat('VIT')
        m = int((base + (self.lv + vit) * 4) * (self.lv + 99) / 100 + self.i(0x13c))
        if self.flags & 0x10000:
            m = int(m * 1.2)
        return min(m, 999)

    @property
    def phys_attack(self):  # 0x144008
        a = self.stat('STR') * 4.5 + (self.i(0x18c) + self.i(0x2c0)) * 1.15 + self.i(0x1dc) + self.i(0x228) + \
            self.i(0x274)
        return max(a, 1.0)

    @property
    def phys_defense(self):  # 0x144268
        d = self.stat('VIT') + self.i(0x1e0) + self.i(0x2c8) + self.i(0x194) + self.i(0x22c) + self.i(0x278)
        return max(d, 0)


class Battle:
    def __init__(self, ram):
        self.ram = ram
        self.units = {n: Unit(self, UNITS + i * 0x540, n) for i, n in enumerate(NAMES)}
        self.rng = self.i32(self.i32(IMPURE) + 0x58) & 0xffffffff
        self.morale = {1: self.i32(BATTLE + 0x784), 2: self.i32(BATTLE + 0x788)}
        self.hp = {n: u.hp for n, u in self.units.items()}  # simulated HP; attack() updates it
        self.ms = self.i32(FRAMEWORK + 0xc)             # guest milliseconds (1000 per 60 frames)
        self.reseed_acc = self.i32(FRAMEWORK + 0x241c)  # reseed when this passes 20000

    def frames_to_reseed(self):
        """About how many frames until the next srand (the check runs every ~200 ms, so give or take 12)."""
        return max(0, (20000 - self.reseed_acc) * 60 // 1000)

    def i32(self, a):
        return struct.unpack_from('<i', self.ram, a)[0]

    def f32(self, a):
        return struct.unpack_from('<f', self.ram, a)[0]

    def unit(self, n):
        return self.units[n]

    def by_addr(self, a):
        return next(u for u in self.units.values() if u.u == a & 0x1ffffff)

    def targets(self):
        """The current attack's targets (battle+0x69c, count at +0x6c4), in the order they are rolled."""
        n = self.i32(BATTLE + 0x6c4)
        return [self.by_addr(self.i32(BATTLE + 0x69c + 4 * k)) for k in range(n)]

    def rand(self):
        self.rng, v = lcg(self.rng)
        return v

    def hit_chance(self, a, d, level):  # 0x130b68
        h = max(-40, min(40, a.stat('AGL') - d.stat('AGL'))) + a.stat('LUK') // 2 + 60 + {1: 20, 2: 28, 3: 35}[level]
        h += {1: -10, 2: -20}.get(d.cls, 0)
        h += 20 if a.flags & 4 else 0
        h += 50 if a.flags & 8 else 0
        h -= 50 if d.flags & 0x200 else 0
        h -= 50 if a.i(0x60) == 1 else 0
        h += 30 * a.equip_count(0x10)
        if d.side == 1:
            h += d.phys_defense // 10
        return 100 if a.flags & 0x2000 else max(h, 5)

    def crit_chance(self, a, level):
        c = a.stat('LUK') // 2 + 10 + {1: 0, 2: 5, 3: 10}[level] + {3: 10, 4: 20}.get(a.cls, 0)
        c += (10 if a.flags & 4 else 0) + (30 if a.flags & 8 else 0) + 20 * a.equip_count(0x20)
        return c

    def attack(self, a, level, targets=None, apply=True):
        """Roll a normal attack like 0x130d10. Returns [(target, hit, damage, crit)] and advances self.rng."""
        out = []
        for d in targets if targets is not None else self.targets():
            if self.hp[d.name] <= 0:
                continue
            hit = self.rand() % 100 < self.hit_chance(a, d, level)
            if not hit:
                out.append((d.name, False, 0, False))
                continue
            roll = 90 + self.rand() % (a.stat('LUK') + 1)
            crit = self.rand() % 100 < self.crit_chance(a, level)
            mult = min(4.0, 1 + (a.lv - 1) / 100 + (self.morale[a.side] - 100) * 0.005 + (0.5 if crit else 0))
            mult *= {1: 0.3008, 2: 0.633, 3: 1.0}[level] * roll / 100
            if a.hp < a.max_hp / 4 and not a.flags & 0x40:
                mult *= 0.6
            dmg = max(2 if crit else 1, int((a.phys_attack - d.phys_defense) * mult))
            kill = dmg >= self.hp[d.name]
            if apply:
                self.hp[d.name] = max(0, self.hp[d.name] - dmg)
            if kill:
                if a.side == 1:
                    self.rand()  # kill EXP roll (0x131c58)
                # morale: killer's side +3 (+6 Rally), the other -4, clamped 0..150 (0x13b6b8, 0x13b718)
                other = 3 - a.side
                self.morale[a.side] = min(150, self.morale[a.side] + (6 if a.flags & 0x800 else 3))
                self.morale[other] = max(0, self.morale[other] - 4)
            out.append((d.name, True, dmg, crit))
        return out
