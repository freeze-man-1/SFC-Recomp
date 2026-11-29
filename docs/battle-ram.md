# Battle RAM map (what the TAS tools read)

Everything `tools/tas_actions.py`, `tools/tas_battle.py` and `tools/b1_plan.py` need to play a battle from RAM alone:
when a press will be taken, whose turn it is, where everyone stands and what an attack will do. Addresses are for
chapter 1, battle 1 (heap objects may move in other battles; the way each one was found is given so it can be found
again). Functions are named as in `config/function_labels.csv`. Formulas are in `battle-formulas.md`.

## Finding writers and readers

`tas_ctl.Game.watch(addr, n, reads=False)` / `hits()` (ctl `watch ADDR LEN [r]`, `hits`, `unwatch`): the RAM pages
are protected and every access to the range is logged with the recompiled function doing it and its callers, e.g.
`(11321, '0x180950', 0x11fff28, 1, [...])`. Reads need `reads=True` (the page is then fully unmapped, so watch a
quiet page or only a few frames).

## Units

Party and enemy units are 0x540 apart from 0x12ff8c0, in the order Hiro, Sato, Zakifon, Chiku, Zombie 0-9,
Skeleton D, Skeleton E.

| Offset | What |
|---|---|
| +0x08 | record pointer (base stats, attack shape at rec+0x288, range rec+0x28c, width rec+0x290) |
| +0x30 | side: 1 party, 2 enemy |
| +0x34 | turn state: 0 waiting (also during dialogue), 2 turn intro, 3 has control, 5 walking, 9 attacking, 15 turn ended |
| +0x84 | position x, y, z (floats; the map is x/z) |
| +0x128 | level |
| +0x12c | AP left this turn |
| +0x130 | HP |
| +0x134 | SP |
| +0x174 | status flags |

## Battle object 0xbbddc0

| Offset | What |
|---|---|
| +0x690 | active unit (pointer) |
| +0x69c | target list of the attack being aimed (pointers), filled about 21 frames after Attack is picked |
| +0x6c4 | target count |
| +0x6d4 | turn order |
| +0x784 / +0x788 | party / enemy morale (0-150) |
| +0x8dc | Circle copy for this frame (BattleCopyInput 0x162640) |

## Command menu

| Address | What |
|---|---|
| 0x11fff28 | menu open (BattleMenuOpen 0x180950 sets it) |
| 0x11fff1c | an item is picked (target or charge screen) |
| 0x11fff18 | cursor: 0 Attack ... 4 Change, 5 End |

A unit can be given commands when it is the active unit, on side 1, in state 3 and nothing is picked
(`controllable`). Menu items take presses 3-4 frames apart; the charge gauge takes Circle about 20 frames after
Attack is picked and is held 2 / 42 / 92 frames for level I / II / III.

## Dialogue (event text, tutorials)

DialogueManagerUpdate 0x17bc08 walks a list each frame; in this battle it is at **0xc05680**: +0 array of dialogue
object pointers, +4 count, +8 set while any is active. (Found as the word pointing to the array that holds a
dialogue object; the object was found by its shape, below.)

Dialogue object: +0x10 active, +0x14 done, +0x18 current message (0 = none), +0x1c message array (32 bytes each),
+0x24 message count, +0x2c typing timer (float), +0x34 current index, +0x38 next index.

Message: +0x1c phase, stepped by DialogueStepMessage 0x17ad30:

- 2: draw the text, go to 3;
- 3: typing; Circle (PadButtonTriggered 0x1cefc0, button 0) adds 1000 to the timer so the rest shows at once,
  then 4;
- 4: shown; Circle closes it.

So Circle is taken exactly when an active, unfinished object's current message is in phase 3 or 4
(`tas_actions.dialog_phase`). Pressing on those frames got Hiro's tutorial to his control at 9650, 6 frames sooner
than searching for each press by rewinding (9656).

The Win/Lose window at the start of the battle is a UI layer (UiClickLatch 0x18b6b8): it takes Circle on its first
frame.

## Pad

The pad is read natively (ReadPads 0x117c90) into a per-button table at 0x4369c0 (Circle pressed 0x4369ec, Cross
0x4369f0, Left 0x436a04), copied by InputReadButtons 0x116ca8 (0xe29a08, 0xe29b04) and per object (0xc21f04,
0xc21fc4, 0xc22084; battle+0x8dc). PadButtonTriggered 0x1cefc0 is the query the game logic uses.

## Random numbers

rand() state at `*(u32*)0x31686c + 0x58` (LCG); framework 0x87c5c0: +0xc guest ms, +0x241c reseed accumulator
(srand every ~20 s of game time). Only decisions call rand (hit, damage, crit, kill EXP), so an attack's result
follows from RAM; `tas_battle.Battle.attack` predicts it exactly.

## Enemy AI (Zombies)

A Zombie advances in its turn only when a party unit is within about 79 units (measured; see `battle-formulas.md`).
Its distance checks go through DistanceSquared2D 0x16ca40; the deciding function is not traced yet.

## Battle phase and victory

| Address | What |
|---|---|
| battle+0x80 (0xbbde40) | phase, written by SetBattlePhase 0x13ab38: 2 free control, 3 menu, 4 aiming, 5 / 6 attacking, 0x29 on the killing blow |
| battle+0x7a4 (0xbbe564) | battle won: set to 1 by BattleMain 0x12ae98 about 90 frames after the last enemy falls, and stays 1 on the results (loot) screen |

After the last kill the attacker stays in state 3 with an item picked (0x11fff1c = 1) for good, so "wait until the
unit takes commands again" never ends; wait for battle+0x7a4 instead (`tas_actions.BATTLE_WON`). After a kill that
does not end the battle, the attacker's menu can come back already open (state 4).

Savestates can be read offline with `tools/tas_state.py` (the 'memory' section of the zstd payload is the EE RAM).

## Skills (Extra)

Command menu item 1 opens the Extra submenu (`[0x11fff04]`: +0x78 open, +0x60 cursor); Circle on slot 1 starts
aiming (battle+0x80 = 4, battle+0x84 = 9). The aimed unit is battle+0x694 and the shape-4 aim point is
caster + battle+0x838 (floats), moved camera-relatively by the left stick; Circle fires once battle+0x6c4 > 0.
`tas_actions.skill(g, n, target)` does all of it. Measured from the first menu press until the unit takes commands
again: Sato's shot about 560 frames, Hiro's fire circle about 900 (a level I-III attack: 225-315). Details, the
per-unit skill table and proposed labels: runs/tas-scratch/research/sp-skills.md.
