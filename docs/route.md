# First full-clear route

Goal: beat the game once with the TAS tools, safely rather than fast, starting from the level 1 run of chapter 1
battle 1 (`tas/b1-plan-r31.end.state`). Once it is beaten, we optimise.

Sources: the disc data (`tools/data/units.py`), the code (`docs/battle-formulas.md`, `config/function_labels.csv`)
and two save states. **Read in code** means taken straight from the disassembly; **measured** means seen in a run;
**to check** means we confirm it on the first pass.

## What the game gives us

**EXP and gold come only from kills (read in code: CalcKillExp 0x131c08, AwardKill 0x131d10).**

- Each kill gives `enemy LV × 50 × (90 + rand()%(LUK+1))/100`, times the stage multiplier, into the shared unit EXP pool.
- A second total gets 0.6 of that, and is almost certainly the gold.
- Measured on battle 1: the multiplier is 1.0, the totals were 692 EXP and 415.2, and gold started at 1,000.
- Effort (Chic, level 25) adds ×1.2 to the EXP of kills she lands.

**Levels are bought, not earned.** Under Organize Unit, going from level L to L+1 costs L × 100 unit EXP, so level 1 → L
costs 50·L·(L−1) in total (level 30 is 43,500; level 45 is 99,000). A level adds no stats of its own. What it gives:

- 1 point to put in any stat;
- max HP (`(HP + (LV+VIT)·4)·(LV+99)/100`);
- the damage multiplier `+ (LV−1)/100`;
- skill power `· (LV+99)/100`;
- skill and ability unlocks.

**Weapons are most of the damage.** Physical attack = `weapon × 1.15 + STR × 4.5`, so a level 9 weapon (≈200) is worth
more than 50 STR. Weapon upgrades cost gold:

| Weapon level | 3 | 5 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|
| Hiro, Gate of Heaven: attack / total cost | 30 / 2.8k | 75 / 11.8k | 128 / 29.3k | 160 / 42.3k | 200 / 60.3k | 250 / 260k |
| Sato, Kunai | 28 / 2.4k | 72 / 10.6k | 115 / 27.1k | 150 / 39.6k | 190 / 55.6k | 230 / 236k |
| Zakifon, Two-Hand Sword | 32 / 2.6k | 80 / 11.4k | 130 / 28.3k | 160 / 41.1k | 195 / 58.6k | 240 / 239k |
| Chic, Handgun | 24 / 2.1k | 68 / 9.8k | 110 / 25.6k | 145 / 37.6k | 180 / 53.1k | 210 / 233k |

Weapon level 10 costs 200k on its own and is not worth it this run. **Level 9 on every weapon is the target**
(about 230k for all four).

**Budget for a full clear,** killing everything (estimated from every battle's enemy levels):

- **EXP:** about 185k through chapter 10, about 405k by the end of the Return to Neugard route.
- **Gold:** about 0.6 of the EXP, so 243k.
- **Without the training plans:** money is the tight one: that's barely the four level 9 weapons and no armor.

**Training plans (`UI/TEXT.STR:WARRIOR.WPF`, read from the data).** Between battles the game offers 3 of these, and
you pick one. Each needs a stage to be cleared first:

| Plan | Cost | Gives | Unlocks after stage |
|---|---|---|---|
| Boost trade | 500 | +2,000 / 5,000 / 10,000 / 20,000 gold | 0 / 2 / 6 / 11 |
| Mock battle | 1,000 | +1,000 / 2,000 / 5,000 / 10,000 / 20,000 EXP | 0 / 2 / 6 / 9 / 12 |
| Train one unit | 1,000 | +1 to one stat | 0 |
| Train everyone | 10,000 | +1 to one stat, every unit | 3 |
| Drill one unit | 5,000 | +1 to all stats | 8 |
| Drill everyone | 20,000 | +1 to all stats, every unit | 11 |

**Policy:** take Boost trade whenever it is offered: it is +1,500 to +19,500 gold for 500. Otherwise take Mock battle.

**To check:**
- How the 3 offers are drawn. If it uses `rand()`, we steer it.
- Whether a round allows more than one pick.

## Combo (follow-up) attacks: read in code, to check in battle

FindSupportAttacker (0x12a188), called from BattleMain at 0x12dcdc, decides when an ally joins a normal attack. The
ally joins only when both of these hold:

- the attacker is **below ¼ of its max HP**;
- the attack is **level III**.

When both hold, the ally on our side **closest to the attacker** that can reach one of the attack's targets
(CalcAttackReach / IsPointWithinReach) is picked. It turns to face the target and attacks it too, at no cost to its
own turn.

How we use it:

- **Sato** gets **Last Stand at level 6**: below ¼ HP he skips the 0.6 damage penalty and gets +25%.
- **Hiro** gets Last Stand at level 20.
- **Chic** has the reach: her handgun's range is 55, against about 15 for the swords. Kept a few steps behind the
  low-HP attacker, she is the closest ally that can reach, so every level III hit also gets her shot.
- **Guts** (Sato at level 15, also Big Mama, Mayura and Prominent) leaves the unit at 1 HP after a lethal hit 20%
  of the time. It is a safety net while the unit stays low.
- **Keeping HP low:** let enemies chip the attacker below ¼. Chic's Recovery Spray heals by percent, so she can top
  the others up while the attacker stays low.
- **To check:**
  - the low-HP condition, which is what the code says;
  - that the follow-up damage uses the ally's own stats;
  - that it costs the ally nothing.

There are also **combined skills** (合体技: Hiro + Sato, Zakifon + Chic, Hiro + Orochimaru, and others).
**To check:** how they are unlocked and started.

## Souls

A soul (魔魂) goes into a skeleton soldier: the skeleton gets the soul's bonus stats and skills (the spirit items
206–229). **Soul Orb** (bought from stage 7, 6,000) is a consumable with value 100; it probably levels a spirit up so
its later skills unlock (**to check**).

Souls on this route:

| Soul | Where | Gives | Use |
|---|---|---|---|
| Big Mama | 3-3 (choose to finish off the Goblin Queen) | ATK +10, DEF +10, VIT +10; Aqua Wave, Blade Barrage at 15 | first skeleton, early tank |
| Manbee | 4-3 | ATK +5, DEF +5, AGL +10, LUK +5; Fireball, Sealing Flash at 18 | fast hitter |
| Mayura | 5-3 (choose to go after her) | MAG +30, INT +10; Ice Needle, Demon Freeze, **Green Noah** at 20 | magic plus heals; second skeleton |
| Bulmak | 6-2 | ATK +5, DEF +8, wind +50 | skip |
| Guriza | 9-2 | ATK +10, MAG +15, DEF +20, STR +5, holy +30; La Delfes, Langguth at 20 | replaces Big Mama |
| Ares | 18-2 (Neugard route) | ATK +10, DEF +15, STR +10; Sealing Flash, **Sword R.S.V** at 30 | best physical soul on the route |

## Equipment and shopping

**Slots:** each unit has a weapon (upgraded, never bought), an armor and two accessories. Shop stock opens by stage.

| Order | When | What |
|---|---|---|
| 1 | always | Weapon upgrades: Hiro and Sato first, then Chic, then Zakifon. Keep the four within a level of each other up to level 7, then push the two hardest hitters to 9. |
| 2 | stage 5 | **Bird Eye** (3,000): +30 hit. One for Chic, so her follow-up shots land. |
| 3 | stages 6 and 9 | **Killer Emblem** (3,000) / **Assassin Badge** (7,000): +20 crit, ×1.5 damage. One for Hiro. |
| 4 | from stage 7 | **Power Ring II** (5,000, STR +5) on the carries; **Attack Ring** (5,000, ATK +10) is worth about the same. |
| 5 | when ahead on gold | Armor, best you can afford: Copper Bracelet (stage 1, 1,500) → Iron Bracelet (3, 2,200) → Silver Bracelet (4, 2,900) → Gold Bracelet (5, 4,000) → Platinum Bracelet (6, 4,800) → Jade Bracelet (7, 6,500) → Platinum Gloves (8, 8,000) → Emerald Gloves (9, 10,000) → Crystal Bracelet (11, 14,000). Battles also drop much of this; equip drops before buying. |
| 6 | for long fights | Grass / High Grass / Cure Grass for healing, Clear Herb for status, Battle Trumpet (morale +10, from stage 1, 3,000). |

Morale is ±0.5% damage per point away from 100, for everything.

## Levels and points

Pour the EXP into the four main units first, the skeletons last. These are the unlocks to aim for:

| Unit | Points into | Key levels |
|---|---|---|
| Sato | STR | **6 Last Stand**, **15 Guts**, 33 Godspeed (−20% wait), 44 Overdrive (+50%) |
| Hiro | STR | 11 Wraith Slash, **20 Last Stand**, 28 Demon Blaze, 35 Rally, **45 Flame Child** (+50% all damage) |
| Chic | STR (her shots), some INT (heals scale with INT) | **4 Sure Shot**, 12 Mind's Eye, **25 Effort** (×1.2 EXP on her kills) |
| Zakifon | STR, some VIT | 5 Charge, 14 Elation, 32 Iron Wall |

The game puts STR, VIT, AGL and INT over 99 into LUK, so nothing is lost there.

Rough targets, splitting full-clear EXP over the 4 main units (plus whatever Mock battle adds):

| By the end of | Party level | Enemy levels there |
|---|---|---|
| chapter 3 | 9 | up to 13 |
| chapter 5 | 16 | up to 21 |
| chapter 7 | 21 | up to 27 |
| chapter 10 | 30 | up to 37 |
| chapter 20 | 40 | up to 48 |
| chapter 22 | 45 | up to 50 |

The party trails the enemy by a few levels throughout. Weapons, gear and the follow-up attacks close the gap. If a
boss wall appears, grind tower floors 1–50: tower enemies' level follows your party's average (see the field guide).

## Route

**Branch:** at the end of chapter 10, **Return to Neugard** (chapters 17–22).

| | Battles | Enemy level, max | Final boss |
|---|---|---|---|
| Return to Neugard | 13 | 50 | Mugen |
| Stop Jadou (11–15) | 17 | 58 | Super Coliea |

Neugard also gives the Ares soul.

- **"Defeat X":** most battles end the moment the named target dies (`WIN: 1` in the stage file). For EXP and gold
  we still clear the others first while it is safe. When a fight goes badly, kill the target and leave.
- **"Rout":** every enemy must die.
- **Lose conditions:**
  - in 2-1 and 2-2, losing Hiro loses the battle;
  - everywhere else the stage file names unit 1 as the lose target.
  - **To check:** whether unit 1 is Hiro or "everyone".

| Battle | Win | Enemies (max level) | Notes |
|---|---|---|---|
| 1-1 | rout | 10 Zombies (3) | done: `b1-plan-r31` |
| 1-2 | rout | Pols, Big Pols (3) | |
| 2-1 | defeat Chris | humans (4) | losing Hiro loses |
| 2-2 | defeat Langeais | humans (7) | losing Hiro loses |
| 3-1, 3-2 | rout | Goblins (12) | goblins hit hard: fight at range (briefing) |
| 3-3 | rout | Goblins, Big Mama (13) | **choose to finish off the Queen** → Big Mama soul |
| 4-1 | rout | Vampire Soldiers (13) | |
| 4-2 | defeat Angel Cannon | Bandits (15) | |
| 4-3 | defeat Ryu | (17) | Manbee soul |
| 5-1 | defeat Ryuhein | (18) | |
| 5-2 | defeat Fenrir | one Fenrir (21) | |
| 5-3 | rout | Mayura and demons (20) | **choose to go after her** → Mayura soul |
| 6-1 | rout | Birdmen (21) | spears: mid-range |
| 6-2 | defeat Aira | Birdmen (23) | Bulmak soul |
| 7-1 | rout | Ninja, Musketeers (20) | musket range: kill them first |
| 7-2 | defeat Orochimaru | (27) | |
| 8-1, 8-2 | rout | Knights (25) | |
| 9-1 | rout | 10 Knights (25) | |
| 9-2 | defeat Guriza | (31) | Guriza soul |
| 10-1 | rout | humans (32) | |
| 10-2 | defeat Chiffon | (34) | |
| 10-3 | defeat Jadou | Demon Soldiers (35) | |
| 10-4 | defeat Neo Jadou | Demon Soldiers (37) | then **Return to Neugard** |
| 17-1 | rout | 10 Demon Furies (32) | |
| 17-2 | special (`WIN: 2`) | Demon Furies, Aliwess (35) | **only 2 party units**: work out the goal on the first try |
| 18-1 | rout | (35) | |
| 18-2 | defeat Ares | (38) | Ares soul |
| 19-1 | defeat Golbeliath | (39) | |
| 19-2 | defeat Golbeliath+ | alone (42) | |
| 20-1 | rout | 10 Demon Furies (39) | |
| 20-2 | defeat Zarack | Jadou, Ludora, Bayard (45) | |
| 20-3 | defeat Neo Jadou | (48) | |
| 21-1 | defeat Key Falon | Rebels (45) | |
| 21-2 | defeat Salty | (47) | |
| 22-1 | defeat Gigas | Devil Knights (48) | |
| 22-2 | defeat Mugen | Devil Knights (50) | end |

The story choices (`UI/HIRODEC.STR`, 4 prompts) are taken as above. **To check:** which prompt is which, at each
prompt.

## How we play it

- **Per battle:** start from the previous battle's end state. Run a turn plan with the battle 1 tools, generalised
  (`b1_plan.py` / `tas_battle.py` / `tas_search.py`).
- **Every turn:**
  1. Pick the attack and level with the damage predictor.
  2. Line up a level III from a low-HP Last Stand unit with Chic nearby, so the follow-up fires.
  3. End idle turns with 0 AP spent; the unit comes round sooner.
- **Enemy phases:** fast-forward with Square.
- **Between battles:**
  1. Training plan.
  2. Level up the carries to the next unlock.
  3. Upgrade weapons, buy gear and equip drops.
  4. Put souls into the skeletons.
  5. Save a state for each battle in `tas/route/`.
  6. No in-game saves while re-recording.
- **First-pass checks, before relying on them:**
  1. the follow-up rule;
  2. how training offers are drawn and whether you can pick more than one;
  3. how souls equip and what Soul Orb does;
  4. combined skills;
  5. the 17-2 goal;
  6. who the lose target "unit 1" is.

## Found while playing (first pass)

- **Lose condition** is "all allies retreat" in every battle so far; 2-1 and 2-2 add a CT limit (75 and 100), not
  Hiro's survival. The CT counter is shown top right in battle.
- **Training plans:** one pick per round (after each chapter), from 3 offers. Boost cost 500 and paid 2,000 at
  stages 1 and 2. Offers seen: Boost, Zakifon VIT, Zakifon STR (after ch1); Sato INT, Boost, Hold (1,000; after ch2).
- **Shop** opens from chapter 2 in the main menu: Buy, Sell and **Forge** (weapon upgrades, level 1 to 2 cost
  800 / 600 / 700 / 500 for Hiro / Sato / Zakifon / Chic; 2 to 3 cost 2,000 / 1,800 / 1,900 / 1,600).
- **Spectral Tower** opens at the start of chapter 3 (main menu, Explore Tower). Its sortie screen starts empty.
- **Unit EXP** reaches the pool during battle; the results screen's EXP figure is something else (it showed 73
  and 0 while the pool grew by about 880 and 1,050).
- **Skill kills give EXP** like normal-attack kills (BattleSkillAttack calls AwardKill at 0x131bac when damage ≥ HP;
  measured on tower 9F/10F: +157.5 for a Lv7 Zombie). Use skills to finish weak enemies.
- Story scenes and movies skip with Start.
- The battle object stays at 0xbbddc0 (units at +0); the command menu object is `[0x8821a0]` and the dialogue list
  `[0xbb5680]` (both move between battles). The bot that plays battles is runs/tas-scratch/route/auto.py.
