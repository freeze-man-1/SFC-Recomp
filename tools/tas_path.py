#!/usr/bin/env python3
"""Paths over the battle map (docs/battle-ram.md, "Terrain"), and walking them with the stick.

The field is a grid of 10x10 cells (StageMap_GetCell 0x169c88): each has a height level (y = 10 * level) and a
blocked flag. A unit walks freely between cells of one level; it changes level only by a hop across the edge
between two side-by-side cells exactly one level apart (TerrainCollideMove 0x151eb0), landing 6 units past the
edge, which must be clear of other units. Walking costs AP by the straight distance from where the turn started
(only the end point counts), so every point of the path must stay inside that disc.

    m = Map.read(g)
    reach = m.reachable(g, b, 'Hiro')        # {cell: path of cells from the start}
    walk(g, 'Hiro', m, reach[cell])
"""
import collections
import math
import os
import struct

TRACE = os.environ.get('TAS_PATH_TRACE')

from tas_actions import U, pos, stick

MAP_ROOT = 0x3F3CA0  # G; G+0x24 = map: +0 cells (0x14 bytes each: +0 flags, +4 level), +4 width, +8 height
BLOCKED = 0x20


def walk_ap(d):
    return 0 if d < 3.34 else int(d / 10 - 1 / 3) + 1


def centre(c):
    return c[0] * 10 + 5.0, c[1] * 10 + 5.0


class Map:
    def __init__(self, w, h, level, blocked):
        self.w, self.h, self.level, self.blocked = w, h, level, blocked

    @classmethod
    def read(cls, g):
        G = g.i32(MAP_ROOT) & 0x1ffffff
        M = g.i32(G + 0x24) & 0x1ffffff
        cells, w, h = g.i32(M) & 0x1ffffff, g.i32(M + 4), g.i32(M + 8)
        raw = g.peek(cells, 0x14 * w * h)
        level, blocked = {}, set()
        for z in range(h):
            for x in range(w):
                f, lv = struct.unpack_from('<ii', raw, 0x14 * (z * w + x))
                level[x, z] = lv
                if f & BLOCKED:
                    blocked.add((x, z))
        return cls(w, h, level, blocked)

    @staticmethod
    def cell(p):
        return int(p[0] // 10), int(p[-1] // 10)

    def free(self, c, occupied):
        return c in self.level and c not in self.blocked and c not in occupied

    def reachable(self, b, n, ap=None, others=None):
        """Cells n can end its walk in this turn, each with its path (list of cells from n's own). Other living units
        (dead or alive) block their cells. ap: AP to spend (default all n has)."""
        u = b.unit(n)
        ap = u.ap if ap is None else ap
        x0, _, z0 = u.pos
        radius = 1e9 if ap == 'any' else 10 * ap + 3.33  # 'any': the whole map (paths for later turns)
        # other units (the fallen too: a dead Zombie's body stopped a walk) are circles of radius rec+0x208
        # (GetUnitCollisionRadius 0x143410): a cell is shut when its centre is within both radii (and a margin)
        if others is None:
            me = b.f32(u.rec + 0x208)
            others = set()
            for k, v in b.units.items():
                if k == n:
                    continue
                gap = me + b.f32(v.rec + 0x208) + 1.5
                vx, _, vz = v.pos
                for cx in range(int((vx - gap - 5) // 10), int((vx + gap + 5) // 10) + 1):
                    for cz in range(int((vz - gap - 5) // 10), int((vz + gap + 5) // 10) + 1):
                        if math.hypot(cx * 10 + 5 - vx, cz * 10 + 5 - vz) < gap:
                            others.add((cx, cz))
        occupied = others
        circles = [(v.pos[0], v.pos[2], b.f32(u.rec + 0x208) + b.f32(v.rec + 0x208)) for k, v in b.units.items()
                   if k != n]
        start = self.cell(u.pos)
        inside = lambda c: math.hypot(centre(c)[0] - x0, centre(c)[1] - z0) <= radius
        paths = {start: [start]}
        q = collections.deque([start])
        while q:
            c = q.popleft()
            lv = self.level[c]
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                nb = (c[0] + dx, c[1] + dz)
                if nb in paths or not self.free(nb, occupied) or not inside(nb):
                    continue
                dl = self.level[nb] - lv
                if dx and dz:
                    # diagonal: only on one level, and the two cells beside the corner must be open too
                    if dl or any(not self.free(s, occupied) or self.level[s] != lv for s in ((c[0] + dx, c[1]),
                                                                                           (c[0], c[1] + dz))):
                        continue
                elif abs(dl) > 1:
                    continue  # two levels or more: a wall
                elif dl:
                    # hop: the probe 6 units ahead of the unit at the edge (radius 2 from it) must be clear of every
                    # other unit's circle (both radii) with a margin, or the game refuses the hop
                    land = (centre(c)[0] + 9 * dx, centre(c)[1] + 9 * dz)
                    if any(math.hypot(land[0] - q[0], land[1] - q[1]) < q[2] + 2.5 for q in circles):
                        continue
                paths[nb] = paths[c] + [nb]
                q.append(nb)
        return paths


def _stick(g, dx, dz, gentle=False):
    """Stick toward world (dx, dz), turned for the camera (tas_actions.stick). gentle: slow down within 4 units so
    the unit settles on the point instead of running past it."""
    d = math.hypot(dx, dz) or 1.0
    return stick(g, dx, dz, 127 * (min(1.0, max(0.35, d / 4)) if gentle else 1.0))


def _go(g, n, p, stop, limit, gentle=False):
    """Run to p. False if the unit stalled (pressed against another unit or a wall: under 1.5 units of progress in
    12 frames) or ran out of time."""
    t0 = g.tick
    mark, t_mark = pos(g, n), g.tick
    start = mark
    moved = False  # a stall counts only once the unit is under way (after a hop it stands for its landing first)
    ok = False
    while g.tick - t0 < limit:
        x, _, z = pos(g, n)
        dx, dz = p[0] - x, p[1] - z
        if math.hypot(dx, dz) <= stop:
            ok = True
            break
        moved = moved or math.hypot(x - start[0], z - start[2]) > 1.0
        if g.tick - t_mark >= 12:
            # (only away from the goal: a slow gentle finish moves little and is not a stall)
            if moved and math.hypot(dx, dz) > 3 and math.hypot(x - mark[0], z - mark[2]) < 1.5:
                if TRACE:
                    print(f'    stalled at {[round(v, 1) for v in (x, z)]} heading for {p} t {g.tick}', flush=True)
                break
            mark, t_mark = (x, 0, z), g.tick
        g.pad(0, *_stick(g, dx, dz, gentle))
        g.step(1)
    g.pad(0)
    return ok


def _clear(g, n, m, a, c, lv):
    """A straight run from point a to the centre of cell c stays on level lv, off blocked cells, and clear of other
    units (radius 2 each, plus a margin)."""
    bx, bz = centre(c)
    d = math.hypot(bx - a[0], bz - a[1])
    # each unit's real collision radius (rec+0x208, GetUnitCollisionRadius 0x143410), both radii plus a margin: the
    # fixed 6.5 let run 21's straight runs graze allies and get stopped on them
    rad = lambda k: g.f32((g.i32(U[k] + 8) & 0x1ffffff) + 0x208)
    me = rad(n)
    others = [(g.f32(U[k] + 0x84), g.f32(U[k] + 0x8c), me + rad(k) + 3.0) for k in U if k != n]
    for i in range(int(d / 1.5) + 2):
        f = min(1.0, i * 1.5 / d) if d else 1.0
        x, z = a[0] + (bx - a[0]) * f, a[1] + (bz - a[1]) * f
        for ox, oz in ((0, 0), (2.5, 0), (-2.5, 0), (0, 2.5), (0, -2.5)):
            q = (int((x + ox) // 10), int((z + oz) // 10))
            if q not in m.level or q in m.blocked or m.level[q] != lv:
                return False
        if any(math.hypot(x - ux, z - uz) < max(6.5, r) for ux, uz, r in others):
            return False
    return True


def walk(g, n, m, path, limit=900):
    """Walk n along a cell path from Map.reachable: straight runs between cell centres, and for a level change line
    up on the edge's axis and hold the stick along it until the hop lands (about 0.4 s of push, then the hop)."""
    t0 = g.tick
    i = 0
    pull = True  # straight runs to the furthest clear cell; off after a stall (then cell by cell)
    while i + 1 < len(path):
        if g.tick - t0 > limit:
            break
        a, c = path[i], path[i + 1]
        if m.level[c] == m.level[a]:
            # head straight for the furthest cell of this level run that a straight line reaches (no zig-zag
            # through every cell centre: each turn costs frames)
            j = i + 1
            here = pos(g, n)
            while pull and j + 1 < len(path) and m.level[path[j + 1]] == m.level[a] and \
                    _clear(g, n, m, (here[0], here[2]), path[j + 1], m.level[a]):
                j += 1
            if TRACE:
                print(f'    walk {a}->{path[j]} lv {m.level[a]} at {[round(v, 1) for v in here]} t {g.tick}', flush=True)
            last = j == len(path) - 1
            nxt_hop = not last and m.level[path[j + 1]] != m.level[path[j]]
            # before a hop just run up (the hop code centres on the cell itself); the gentle stop at 0.8 used to
            # circle the centre until the 240-frame limit (run 20: Sato's first turn 185 frames slower)
            if not _go(g, n, centre(path[j]), 0.8 if last else 1.5, 240) and pull and j > i + 1:
                # bumped into someone on the straight line: walk the path's own cells from here (it goes round them)
                pull = False
                here = pos(g, n)
                i = min(range(i, j + 1), key=lambda k: math.hypot(centre(path[k])[0] - here[0],
                                                                 centre(path[k])[1] - here[2]))
                continue
            i = j
            continue
        if TRACE:
            print(f'    hop {a}->{c} lv {m.level[a]}->{m.level[c]} at {[round(v, 1) for v in pos(g, n)]} t {g.tick}', flush=True)
        # line up head-on: centred on the cell (the hop wants the stick within ~30 degrees of the axis and the unit
        # near the middle of the edge), then push straight along the axis
        _go(g, n, centre(a), 0.6, 40, gentle=True)
        dx, dz = c[0] - a[0], c[1] - a[1]
        want = m.level[c] * 10.0
        for _ in range(120):
            if abs(pos(g, n)[1] - want) < 0.5:
                break
            g.pad(0, *_stick(g, dx, dz))
            g.step(1)
        g.pad(0)
        _go(g, n, centre(c), 0.8 if i + 2 == len(path) else 1.5, 60)
        i += 1
    return pos(g, n)
