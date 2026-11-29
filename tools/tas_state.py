#!/usr/bin/env python3
"""Read a runtime savestate (PS2XSTAT) offline: the EE RAM, without starting the game.

Format: 'PS2XSTAT' header, then from byte 0x28 one zstd frame holding sections (u32 name length, name, u64 size,
payload). The 'memory' section's payload starts with the 32 MB EE RAM.

    ram = read_ram('runs/tas-scratch/ctl/turns/12485.state')
    g = OfflineGame(ram)          # i32/f32/peek like tas_ctl.Game, for code that only reads
"""
import struct
import subprocess

RAM_SIZE = 0x2000000


def read_ram(path):
    data = open(path, 'rb').read()
    assert data[:8] == b'PS2XSTAT', path
    raw = subprocess.run(['zstd', '-d', '-c', '-q'], input=data[0x28:], capture_output=True, check=True).stdout
    o = 0
    while o < len(raw):
        n = struct.unpack_from('<I', raw, o)[0]
        name = raw[o + 4:o + 4 + n]
        size = struct.unpack_from('<Q', raw, o + 4 + n)[0]
        if name == b'memory':
            return raw[o + 12 + n:o + 12 + n + RAM_SIZE]
        o += 12 + n + size
    raise ValueError(f'no memory section in {path}')


class OfflineGame:
    def __init__(self, ram):
        self.ram = ram
        self.tick = 0

    def i32(self, a):
        return struct.unpack_from('<i', self.ram, a & 0x1ffffff)[0]

    def f32(self, a):
        return struct.unpack_from('<f', self.ram, a & 0x1ffffff)[0]

    def peek(self, a, n):
        a &= 0x1ffffff
        return self.ram[a:a + n]
