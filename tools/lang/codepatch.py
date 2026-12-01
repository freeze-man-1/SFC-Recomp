"""Layout changes a translation needs in the game's code, kept as data in the language's build folder.

Some pictures are placed by the game's code, not by their texture. A language asks for a change in
lang/<code>/images.json ("layout": {...}); build.py copies it to lang/<code>/build/LAYOUT.INI. Two places read it:
  - the PC runtime (overrides/sfc_fs_bind.cpp), which applies it while that language is active;
  - tools/make_en_iso.py, which turns it into ELF patches (elf_patches below) for the console image.
LAYOUT.INI is not a disc file, so it is never copied onto an image as one.

Settings:
  banner_half_offset = N   The battle banner is built once per battle (ShowBattleBanner, 0x193CE0) for BATTLE START,
                           with its two halves at x = -86 and +86 from the centre of the screen; BATTLE / START (184
                           and 157 px wide) meet there. When the battle ends, BattleBanner_SetMode (0x194270; a1 = 1
                           win, 2 lose) swaps in the halves of 勝利 / 敗北, 72 px each, and resizes the sprites
                           without moving them, so a translated "YOU" "WIN" stands 100 px apart. N puts the win/lose
                           halves at -N and +N instead (36: they touch; English uses 42, a word space). BATTLE START keeps -86/+86.
  floor_suffix = C         The tower's floor list (Main menu > Tower) labels each range with swprintf "%s-%s%c" (UTF-16 at
                           0x3E71D8) and the character 階 (0x968E, an immediate in the code at 0x199C6C), so the
                           list read "011-020階" whatever the text files say. C (one ASCII character, e.g. F) replaces
                           "%c" in the format with C itself: "011-020F". The runtime writes it into guest RAM; the
                           console image gets it in the ELF.
"""
import os
import struct

NAME = 'LAYOUT.INI'
KEYS = ('banner_half_offset', 'floor_suffix')
FLOOR_FORMAT_C = 0x3E71E2  # the "%c" of UTF-16 "%s-%s%c" at 0x3E71D8; its NUL follows at 0x3E71E6

# BattleBanner_SetMode (a0 = banner widget, a1 = mode) picks the sizes per mode into sp+0x00..0x0c and the rect
# index into s7, then resizes the four half sprites (widget+0xEC, +0xF0 in a container at x = -86 / +86, widget+0xF4,
# +0xF8 on screen at x = 320-86 / 320+86); resizing re-applies each sprite's stored position (sprite+0x18 = x).
# Rewritten so modes 1 and 2 also store the new x there. Sizes are stored as integer bit patterns, the dispatch is
# shorter (s7 = mode * 2 serves all three cases) and mode 0 falls through to the loop at 0x194320 as before.
BANNER_ORIGINAL = {
    0x19429C: 0x10A20013, 0x1942A0: 0xFFBF0050, 0x1942A4: 0x10A00005, 0x1942A8: 0x24020002,
    0x1942AC: 0x10A20013, 0x1942B0: 0x0000A82D, 0x1942B4: 0x1000001C, 0x1942B8: 0x26D400F4,
    0x1942BC: 0x3C014290, 0x1942C0: 0x44810000, 0x1942C4: 0x0000B82D, 0x1942C8: 0x3C014338,
    0x1942CC: 0x44810800, 0x1942D0: 0x3C01431D, 0x1942D4: 0x44811000, 0x1942D8: 0xE7A10000,
    0x1942DC: 0xE7A20008, 0x1942E0: 0xE7A0000C, 0x1942E4: 0x1000000E, 0x1942E8: 0xE7A00004,
    0x1942EC: 0x3C014290, 0x1942F0: 0x44810800, 0x1942F4: 0x10000004, 0x1942F8: 0x24170002,
    0x1942FC: 0x3C014290, 0x194300: 0x44810800, 0x194304: 0x24170004, 0x194308: 0x3C01428C,
    0x19430C: 0x44810000, 0x194310: 0xE7A10000, 0x194314: 0xE7A00004, 0x194318: 0xE7A10008,
    0x19431C: 0xE7A0000C,
}


def _hi(f):
    bits = struct.unpack('<I', struct.pack('<f', f))[0]
    assert bits & 0xFFFF == 0, 'offset must be a float with a zero low half (whole numbers up to 255 are)'
    return bits >> 16


def banner_words(offset):
    lui = lambda f: 0x3C010000 | _hi(f)        # lui at,f
    words = [
        0xFFBF0050,                            # 19429c sd ra,0x50(sp)
        0x10A00016,                            # 1942a0 beqz a1,0x1942fc (mode 0)
        0x0005B840,                            # 1942a4 sll s7,a1,1 (rect index 0 / 2 / 4)
        0x2CA20003,                            # 1942a8 sltiu v0,a1,3
        0x1040001C,                            # 1942ac beqz v0,0x194320 (other modes: sizes as they are)
        lui(72.0),                             # 1942b0 lui at,72.0
        # modes 1 and 2
        0xAFA10000, 0xAFA10008,                # 1942b4 sw at,0x0(sp); sw at,0x8(sp)
        lui(70.0), 0xAFA10004, 0xAFA1000C,     # 1942bc lui at,70.0; sw at,0x4(sp); sw at,0xc(sp)
        0x8EC800EC, 0x8EC900F0,                # 1942c8 lw t0,0xec(s6); lw t1,0xf0(s6)
        0x8ECA00F4, 0x8ECB00F8,                # 1942d0 lw t2,0xf4(s6); lw t3,0xf8(s6)
        lui(-offset), 0xAD010018,              # 1942d8 sw -N -> t0+0x18
        lui(offset), 0xAD210018,               # 1942e0 sw +N -> t1+0x18
        lui(320.0 - offset), 0xAD410018,       # 1942e8 sw 320-N -> t2+0x18
        lui(320.0 + offset),                   # 1942f0
        0x1000000A,                            # 1942f4 b 0x194320
        0xAD610018,                            # 1942f8 sw 320+N -> t3+0x18 (delay slot)
        # mode 0: 184 x 72 and 157 x 72
        lui(184.0), 0xAFA10000,                # 1942fc
        lui(157.0), 0xAFA10008,                # 194304
        lui(72.0), 0xAFA10004, 0xAFA1000C,     # 19430c
        0x00000000, 0x00000000,                # 194318 nop; nop -> 0x194320
    ]
    assert len(words) == len(BANNER_ORIGINAL)
    return dict(zip(sorted(BANNER_ORIGINAL), words))


def read(build_dir):
    """{key: number} from build_dir/LAYOUT.INI, or {} when there is none."""
    path = os.path.join(build_dir, NAME)
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding='utf-8'):
        line = line.split('#')[0].strip()
        if '=' in line:
            k, v = (s.strip() for s in line.split('=', 1))
            if k == 'banner_half_offset':
                out[k] = float(v)
            elif k == 'floor_suffix':
                out[k] = v
    return out


def write(build_dir, layout):
    """Writes LAYOUT.INI for the settings in layout (images.json "layout"), or removes it when there are none."""
    path = os.path.join(build_dir, NAME)
    layout = {k: v for k, v in (layout or {}).items() if k in KEYS}
    if not layout:
        if os.path.exists(path):
            os.remove(path)
        return None
    os.makedirs(build_dir, exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('# Made by tools/lang/build.py from images.json "layout"; see tools/lang/codepatch.py.\n')
        for k, v in layout.items():
            f.write(('%s = %g\n' if isinstance(v, (int, float)) else '%s = %s\n') % (k, v))
    return path


def elf_patches(build_dir):
    """[(vaddr, original bytes, new bytes, why)] for SLPM_659.67, for tools/make_en_iso.py's ELF_PATCHES."""
    layout = read(build_dir)
    out = []
    if 'banner_half_offset' in layout:
        new = banner_words(layout['banner_half_offset'])
        why = 'win/lose banner halves at +-%g px (LAYOUT.INI banner_half_offset)' % layout['banner_half_offset']
        for a in sorted(new):
            out.append((a, struct.pack('<I', BANNER_ORIGINAL[a]), struct.pack('<I', new[a]), why))
    if 'floor_suffix' in layout:
        c = layout['floor_suffix']
        assert len(c) == 1 and 0x21 <= ord(c) < 0x7F, 'floor_suffix must be one printable ASCII character'
        out.append((FLOOR_FORMAT_C, '%c'.encode('utf-16-le'), c.encode('utf-16-le') + b'\0\0',
                    'tower floor list suffix %s instead of 階 (LAYOUT.INI floor_suffix)' % c))
    return out
