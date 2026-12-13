#!/usr/bin/env python3
"""Charge more EE time per pass in known idle loops of the generated code.

DmaQueue_Submit spins at 0x2b8190 until the display queue drains, doing no work. At the default
32 cycles per pass, one video frame (~4.9M cycles) needs ~150,000 scheduler checkpoints, each
far slower than the loop itself. A pass still polls for interrupts, so only the step changes.
Run after every regen (tools/regen.sh does).
"""
import sys
LOOPS = [("DmaQueue_Submit_0x2b80b8.cpp", "0x2B8190u", 16384)]
root = sys.argv[1]
for name, pc, cycles in LOOPS:
    path = f"{root}/{name}"
    text = open(path, encoding="utf-8").read()
    old = f"ctx->pc = {pc};\n            if (runtime->eeCheckpointDue()) {{"
    new = f"ctx->pc = {pc};\n            if (runtime->eeCheckpointDue({cycles}u)) {{"
    if new in text:
        continue
    assert text.count(old) == 1, (name, text.count(old))
    open(path, "w", encoding="utf-8").write(text.replace(old, new))
    print("patched", name, pc)

# 0x2c3d70 turns on the engine's interlaced-field mode: every frame is drawn half a line higher or lower
# depending on the TV field it expects (0x2c5de0 and others). We show whole frames, so that is a visible
# one-line shake. Store 0 instead, as 0x2c3d6c does for a non-interlaced mode.
path = f"{root}/FUN_002c30b8_0x2c30b8.cpp"
text = open(path, encoding="utf-8").read()
old = "WRITE8(ADD32(GPR_U32(ctx, 28), 4294944748), (uint8_t)GPR_U32(ctx, 18));"
new = "WRITE8(ADD32(GPR_U32(ctx, 28), 4294944748), (uint8_t)0u); // no field offset (tools/patch_idle_loops.py)"
if new not in text:
    assert text.count(old) == 1, (path, text.count(old))
    open(path, "w", encoding="utf-8").write(text.replace(old, new))
    print("patched field offset")
