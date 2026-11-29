# Battle formulas

Read from the game's code (Ghidra decompilation of SLPM_659.67). Addresses are the functions; `u+0x…` are fields of
a battle unit, `rec+0x…` of its character record (`u+8`, parsed from the PAF file by ParseCharacterFile 0x146e88).
`rand()` is the game's own newlib LCG (`docs/tas.md`); `rand()%n` below is exactly what the code does.

**Verified:** max HP, against all 5 units of a live battle state; one normal attack (Sato, level III, on a LV 2 Zombie
at morale 101: 38 damage, inside the predicted 37-39; Sato gained 38 SP = round(100 * 38 / 101); it cost 3 AP).
Everything else is a straight reading of the code, not yet measured.

**Controls in battle:** left stick moves (AP drains with distance; hold toward a ledge to hop up), right stick turns
the camera, Circle opens the command menu (Attack, Extra, Item, Status, Change, End). Attack needs an enemy in range;
then a fresh held Circle fills the I/II/III gauge (II at 41 frames, III at 91) and releasing it strikes.

## Records and stats

| Field | Meaning |
| --- | --- |
| `rec+0x20c` | class: 1 A, 2 T, 3 W, 4 B, 5 M |
| `rec+0x214..0x230` | base LV, HP, WT, STR, VIT, AGL, INT, LUK |
| `rec+0x234..0x250` | resistances % (fire, water, ice, lightning, wind, earth, dark, holy) |
| `rec+0x280` | attack type: 1 physical, else magic |
| `u+0x30` | side: 1 player, 2 enemy |
| `u+0x128` | level |
| `u+0x130` | HP |
| `u+0x134` | SP (0-300) |
| `u+0x13c` | flat max HP bonus |
| `u+0x174` | ability flags: bit (id-1) for abilities 1-20 (table below) |

An effective stat is the base plus six bonus slots, e.g. VIT (0x143af8) = `rec+0x224 + u+0x144 + u+0x19c + u+0x1e8 +
u+0x234 + u+0x280 + u+0x2d0` (the slots are presumably equipment and level-up gains). Same pattern for STR (0x143aa0),
AGL (0x143b50), INT (0x143ba8), LUK (0x143c00), and each resistance (0x143d10.., clamped to ±99).

## Max HP (0x143490), verified

```
maxHP = int((baseHP + (LV + VIT) * 4) * (LV + 99) / 100 + u+0x13c)
if Vitality: maxHP = int(maxHP * 1.2)
maxHP = min(maxHP, 999)
```

Sato at LV 1: (110 + (1 + 5) * 4) * 100% = 134.

## Normal attack (0x130d10)

For each target. `L` = the attack's level 1-3 (`battle+0x75c`), `morale` = the side's morale (the PLAYER/ENEMY bar,
100 = neutral).

**Hit** (0x130b68), unless Sure Shot (then 100):
```
hit = clamp(AGL_a - AGL_d, -40, 40) + LUK_a/2 + 60
    + {20, 28, 35}[L]
    - 10 if target class A, - 20 if target class T
    + 20 Charge + 50 Assault - 50 if target has Mind's Eye - 50 if attacker u+0x60 == 1 (a status)
    + 30 per equipment slot with flag 0x10 (CountEquipFlag 0x143a60: u+0x1cc, +0x218, +0x264, +0x2b0)
    + DEF_d/10 if the target is on the player side   (probably a bug, see Quirks)
hit = max(hit, 5);   hits when rand()%100 < hit
```

**Crit** when `rand()%100 < LUK_a/2 + 10 + {0,5,10}[L] + (10 class W, 20 class B) + 10 Charge + 30 Assault
+ 20 per equipment slot with flag 0x20`. A crit adds +0.5 to the multiplier and raises the minimum damage from 1 to 2.

**Damage:**
```
power   = physical attacker: {0.3008, 0.633, 1.0}[L]      magic attacker: {0.4813, 1.013, 1.6}[L]
attack  = physical: (W1 + W2) * 1.15 + STR * 4.5 + flat bonuses   (0x144008, min 1)
          magic:    (M1 + M2) * 0.2  + INT * 1.5                  (0x144168, min 1)
defense = physical: VIT + armor slots (0x144268, min 0)          magic: 0
resist  = physical: 1                                            magic: (100 - clamp(INT_d, ±99)) / 100
mult    = min(4, 1 + (LV_a - 1)/100 + (morale - 100) * 0.005 + crit 0.5 + bonus)
mult   *= power * (90 + rand()%(LUK_a + 1)) / 100 * resist * lowHP
damage  = max(1 or 2, (attack - defense) * mult)
```
`lowHP` = 0.6 when the attacker's HP < max/4, unless it has Last Stand.

`bonus` (0x130970): +0.25 Last Stand, +0.25 Elation, +0.5 Adversity (physical only); +0.5 Overdrive, +0.5 Flame Child;
-0.1 target Defense, -0.3 target Iron Wall, -0.5 target Last Ditch. A target with Grit nullifies the hit with chance
min(LV_d/2, 50)%. (Conditional abilities such as "Morale 130+" seem to have their flag set only while the condition
holds.)

**Guts** (0x130b10): a lethal hit leaves the target at 1 HP when `rand()%100 <= 19`.

**SP:** the attacker gains `round(100 * dealt / maxHP_d)`, the target twice that (min 1 each, cap 300).

## Skills (0x1314d8)

Skill record: `+8` element (0 physical, 1-8 fire..holy, 9 heal), `+0x24` power P, `+0xc` status effect 1-4. The
charge level (1-3) adds `(level-1) * 5` to P.

```
heal:     amount = maxHP_t * max(1, P + INT_a) / 100
physical: attack = P * (LV_a + 99)/100 + (W1 + W2) * 1.3 + STR + flat;  defense = physical defense
                   (unit type 0x7b: attack at least 500)
element:  attack = P * (LV_a + 99)/100 + M1 + M2 + INT_a;  defense = INT_d;  * (100 - resist_d[element]) / 100
mult   = min(4, 1 + (LV_a - 1)/100 + (morale - 100) * 0.005 + bonus) * (90 + rand()%(LUK_a+1))/100 * resist * lowHP
damage = max(1, (attack - defense) * mult)
```
Skills cannot crit and always hit. Status chance after a non-lethal hit: `LV_a * 0.2 + LUK_a - LUK_d - VIT_d/2` %.

## Random numbers (rand 0x1ded28, RunFrame 0x103718)

`rand()` is newlib's LCG on `*(u32*)0x31686c + 0x58`: `next = next * 1103515245 + 12345`, returns `next & 0x7fffffff`.
It is called only when something is decided, never every frame. A normal attack makes, per target in the order of
the target list (`battle+0x69c`, count at `+0x6c4`): the hit roll (`rand()%100 < hit`); on a hit, the damage roll
(`90 + rand()%(LUK+1)`) and then the crit roll; a kill by the player side adds the EXP roll. Nothing else calls
`rand()` during a player's turn, so the outcome of an attack follows from the RNG state and the choices made (which
attacks, in what order), not from when Circle is released. `tools/tas_battle.py` models this and matches the game.

The RNG is reseeded about every 20 s of game time: RunFrame adds the elapsed milliseconds (GetTimeMs 0x114ca8) to
`framework+0x241c` (framework at 0x87c5c0) and, when it passes 20000, calls `srand(GetTimeMs())` and clears it. In a
deterministic run the clock follows the frame count, so each reseed happens at a fixed frame with a fixed seed. An
attack that resolves after a reseed rolls on the fresh seed; that is why moving a release by a few frames sometimes
changed the damage.

## EXP and morale (0x131c08, 0x131d10)

A kill by a player unit gives `LV_target * 50 * (90 + rand()%(LUK_a+1))/100 * stage multiplier (battle+0x794)`
EXP, x1.2 with Effort; a second total gets 0.6 of it. The EXP does not go to the killer: AwardKill (0x131d10) adds it
to battle-wide totals (`battle+0x798`, `+0x7a0`), the squad EXP (部隊経験値) that the Level Up menu spends on any unit.
So who lands the kill only matters through the killer's LUK (the roll) and Effort. A kill moves the killer's side's
morale by +3 (+6 with Rally) and the other side's by -4. Morale is `battle+0x784` (player) and `+0x788` (enemy),
clamped to 0-150; the battle object is at 0xbbddc0 in battle 1.

## Quirks

- **Death explosion (0x13c3d0):** when a unit of type 0x91 or 0x22 dies, every other unit within range takes a flat
  999 damage, and kills of enemies by it still score EXP.
- **Morale is a damage multiplier for everything:** each point away from 100 is ±0.5% on every hit and skill.
- **Low-HP penalty:** under a quarter HP a unit deals only 60% damage unless it has Last Stand, which also adds +25%.
- **Luck widens the damage roll:** the roll is 90% to (90 + LUK)%, so high-LUK units have a higher ceiling and more
  variance to manipulate with the RNG.
- **Your sturdier units are easier to hit (probably a bug):** the hit chance gets `+ physical defense / 10` of the
  *target* when the target is on the player side. Checked in the machine code (0x130c58-0x130c78): `$s3` is the
  target (the attack loads it from the target list at `+0x69c`, and it is the unit that loses HP); its side word
  `+0x30` is compared with 1, and `FUN_00144268($s3) / 10` is added with `addu`, no negation. Every other
  target-side term in the formula lowers the chance (class A -10, class T -20, Mind's Eye -50), and enemies get no
  such term. So this looks like a sign error, or a check meant for the attacker. Either way it is what the game does:
  +1 to +6 points at typical defense, only felt when the chance is under 100. The enemy AI's target scoring
  (0x135348, damage * (0.5 + hit/200)) calls the same function, so it also nudges enemies toward high-defense units.

## Ability flags (`u+0x174`)

| Bit | Ability | Bit | Ability |
| --- | --- | --- | --- |
| 0x1 | Defense | 0x400 | Guts |
| 0x2 | Iron Wall | 0x800 | Rally |
| 0x4 | Charge | 0x1000 | Charisma |
| 0x8 | Assault | 0x2000 | Sure Shot |
| 0x10 | Haste | 0x4000 | Adversity |
| 0x20 | Godspeed | 0x8000 | Last Ditch |
| 0x40 | Last Stand | 0x10000 | Vitality |
| 0x80 | Elation | 0x20000 | Overdrive |
| 0x100 | Effort | 0x40000 | Grit |
| 0x200 | Mind's Eye | 0x80000 | Flame Child |

## Turn order (0x143718, 0x143850, 0x12ae98), verified

```
wait = int(1.5 * (STR + VIT + INT)) - 3 * AGL + 400 + WT          (WT from the character record, may be negative)
wait = int(wait * 0.9) with Haste, else int(wait * 0.8) with Godspeed;  999 under status u+0x60 == 4
wait = clamp(wait, 200, 999)
```

- **Battle start:** every unit's CT (`u+0x138`) is its wait.
- **Next turn:** the unit with the lowest CT acts. The game keeps the units sorted by CT in a list (`battle+0x6d4`,
  the NEXT TURN strip), and when a turn starts it subtracts that unit's CT from every unit.
- **After acting**, the unit's CT is set to
  `clamp(int(wait * (0.6 + 0.05 * AP used + 0.05 * u+0x11c + 0.05 * u+0x120)), 200, 999)`, where AP used is
  `7 - u+0x12c` (AP left). Ending a turn without spending AP gives 60% of the wait, and spending all 7 gives 95%.
  So a turn that spends less comes round again sooner. `u+0x120` is the AP converted by Change, so converted AP
  counts twice (it is also gone from AP left): Change on a full 7 AP gives 0.6 + 0.35 + 0.35 = 130% of the wait
  (measured: Sato 351 -> CT 456). `u+0x11c` is 0 at the start of a turn; what raises it is not decoded yet.
- **Charisma:** every time a turn starts, each Charisma unit gives its side +5 morale. The in-game description says
  "starting morale +5", but the code applies it on every turn.

Checked on the chapter 1 opening battle: the waits are Hiro 406, Sato 351, Zakifon 442, Chiku 409, Zombie 507.
Sato goes first, and subtracting 351 gives exactly the CTs in RAM: 55, 0, 91, 58, 156.

## AP: movement, attacks, Change (measured on battle 1)

A turn starts with 7 AP (`u+0x124` = AP at turn start, `u+0x12c` = AP left).

- **Movement (MoveDistanceToAP 0x140468, called by UpdateUnitMove 0x1422a8):** AP left is recomputed every frame as
  `u+0x124 - cost(d)`, where `d` is the horizontal distance from where the turn started (`u+0x78`/`u+0x80`; height
  is ignored) and `cost(d) = 0 if d < 3.33, else floor(d/10 - 1/3) + 1`. So there is a free 3.3-unit radius, then
  1 AP per 10 units, and walking back toward the start gives the AP back. Only the end point counts, not the path.
  A unit runs about 0.48 units per frame on flat ground. Going up a ledge needs the stick held toward it; the unit
  stops at the edge for about 30 frames, then hops.
- **Normal attack:** level I costs 1 AP, II 2 AP, III 3 AP (measured). After choosing Attack with an enemy in
  range, a fresh Circle press starts the gauge: released before 41 frames it is level I (a tap works), from 41
  frames level II, from 91 frames level III. The release frame also moves the damage roll (two level III releases 6
  frames apart left the Zombie at 62 and 63 HP), so the release frame can manipulate the RNG.
- **Change** (5th menu item) turns all remaining AP into SP at 10 SP per AP (7 AP -> 70 SP) and ends the turn. It
  is slow: see the CT formula above. Sato's SP then rose from 70 to 75 by the next turn; not traced yet.

Measured on Sato (LV 1) against the LV 2 Zombie at 101 HP: levels I/II/III did 11/25/39 damage, and SP gained was
round(100 * damage / 101) each time.

## Enemy AI (AIRunEnemyTurn 0x135fc8, AIChooseAttackTarget 0x1357e8)

**Reach.** An enemy only goes for party units it can reach this turn. For a normal attack the radius is
`attack reach - 0.01 + 63.33`, which is 6 AP of movement plus the free 3.33 units, keeping 1 AP to attack.
Attack reach comes from the record (CalcAttackReach 0x129528): shape `rec+0x288`, range `rec+0x28c`, width
`rec+0x290`; shape 1 or 3 = range, 2 = `sqrt((range-0.1)^2 + (width/2-0.1)^2)`, 4 = range + width. Distances are
x/z only. A Zombie (shape 2, 15.9 x 9.8) reaches 16.5, so it threatens everything within **79.8 units**; anything
further and it ends its turn without moving (and comes back sooner, at 60% of its wait).

**Target choice.** Among reachable party units, by the side's tactic code (GetUnitAITactic 0x1443c0, `rec+0x2fc` of
`battle+0x690`):

| Tactic | Target |
| --- | --- |
| 0 | the nearest; a designated unit (`+0x358`) instead if it is in reach |
| 1 | lowest current HP |
| 2 | any unit under 1/4 HP (lowest first), else the highest AIScoreAttackTarget (0x135348) |
| 3 | the designated unit (`+0x354`) if in reach, else lowest HP |
| 4 | like 2, but passes over the designated unit |

Zombies have tactic 0: nearest reachable unit. **Spending.** Observed on battle 1: the Zombie walks just into range
and spends the rest of its 7 AP on attacks (Z5 walked 60 units for 6 AP and hit once at level I; Z7 walked 30 for
3 AP and hit at III then I; Z6 hopped down 20 units and hit twice, one a crit). The turn code also works out how
many AP it can spend while still coming round before nearby opponents (`battle+0x7a8`); not traced in full yet.

Battle 1, first enemy round (all party units had ended their turns where they started): Z5 and Z7 went for Hiro
(8, then 34 + 7 damage), Z6 for Skeleton E (31 + 28 crit); the other seven were out of reach and idled.

**Morale drift (observed, not traced):** each side's bar went up by 1 at its turn starts (player 101 -> 107 over the
first round) and the enemy's rose to 110 from its hits.

**Fast-forward:** a tutorial line on the first enemy turn says holding a button fast-forwards enemy actions (the
button glyph is garbled in the English text); which button it is still needs testing.

## Not yet decoded

What raises `u+0x11c`, tie-breaks between equal CTs, the +5 SP after Change, the AI's AP reserve (`battle+0x7a8`)
and how it picks the attack level, and the fast-forward button.

## Enemy wake-up distance (chapter 1, battle 1, Zombies)

Measured, not yet read from the code: in its turn a Zombie walks toward the party only when some party unit is within
about 79 units (x/z) of it. 76.8 and 78.6 woke one (it then walked about 60, its full movement); 79.6, 80.6 and more
did not, and it stood still. Movement plus reach (60 + 15.9 + 9.8 / 2 = 80.8) is close to this, so it is probably
"could it reach someone this turn". Units block each other's paths. The AI's cell searches are around 0x133cc8 and
0x139058 (callers of the distance helper 0x16ca40), not labelled yet.
