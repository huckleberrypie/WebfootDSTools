#!/usr/bin/env python3
"""Build a clean Lua source tree from the raw decompiled output.

The raw outputs in decompiled_lua_bin are named <CRC>.bin.lua. This tool
writes one .lua file per archive path under decompiled_lua, plus
decompiled_lua/_unnamed/<CRC>.lua for the Lua files that still have no name.

The game uses 12-bit fixed-point numbers (1.0 = 4096). The raw decompiler
read them as 32-bit floats, so small values became denormals like 5.74E-42
and negative values became "(0/0)". This tool reads the real integer
constants from the bytecode and writes the correct decimal values.

Usage:
    python build_lua_source_tree.py

AGWebfoot_unpacked (with _manifest.csv), decompiled_lua_bin and decompiled_lua
are beside this repository. What was in decompiled_lua before is deleted.
"""
import csv
import os
import re
import shutil
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNPACKED = os.path.join(ROOT, 'AGWebfoot_unpacked')
MANIFEST = os.path.join(UNPACKED, '_manifest.csv')
RAW_DIR = os.path.join(ROOT, 'decompiled_lua_bin')
OUT_DIR = os.path.join(ROOT, 'decompiled_lua')
INDEX_PATH = os.path.join(OUT_DIR, '_index.csv')
FIXED_ONE = 4096

PROTECT = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|--\[(=*)\[.*?\]\1\]|--[^\n]*',
    re.S,
)
NUMBER = re.compile(
    r'\(0/0\)|(?<![A-Za-z0-9_.])(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?'
)
FUNC_START = re.compile(r'(?m)^function\b')


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def read(self, n):
        v = self.data[self.pos:self.pos + n]
        self.pos += n
        return v

    def u8(self):
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u32(self):
        v = struct.unpack_from('<I', self.data, self.pos)[0]
        self.pos += 4
        return v

    def string(self):
        n = self.u32()
        if n == 0:
            return None
        return self.read(n)[:-1]


def parse_protos(data):
    """Return prototypes in pre-order as (negative constant list)."""
    r = Reader(data)
    assert r.read(4) == b'\x1bLua'
    r.read(8)
    protos = []

    def proto():
        r.string()
        r.u32(); r.u32()
        r.u8(); r.u8(); r.u8(); r.u8()
        code_n = r.u32()
        r.read(4 * code_n)
        const_n = r.u32()
        neg = []
        for _ in range(const_n):
            t = r.u8()
            if t == 0:
                pass
            elif t == 1:
                r.u8()
            elif t == 3:
                v = struct.unpack('<i', r.read(4))[0]
                if v < 0:
                    neg.append(v)
            elif t == 4:
                r.string()
            else:
                raise ValueError('bad Lua constant type %d' % t)
        protos.append(neg)
        child_n = r.u32()
        for _ in range(child_n):
            proto()
        r.read(4 * r.u32())
        loc_n = r.u32()
        for _ in range(loc_n):
            r.string(); r.u32(); r.u32()
        up_n = r.u32()
        for _ in range(up_n):
            r.string()

    proto()
    assert r.pos == len(data), (r.pos, len(data))
    return protos


def all_numbers(data):
    """Return every number constant, positive or negative."""
    # Reuse parse_protos style but keep all numbers.
    r = Reader(data)
    assert r.read(4) == b'\x1bLua'
    r.read(8)
    nums = []

    def proto():
        r.string()
        r.u32(); r.u32()
        r.u8(); r.u8(); r.u8(); r.u8()
        r.read(4 * r.u32())
        const_n = r.u32()
        for _ in range(const_n):
            t = r.u8()
            if t == 0:
                pass
            elif t == 1:
                r.u8()
            elif t == 3:
                nums.append(struct.unpack('<i', r.read(4))[0])
            elif t == 4:
                r.string()
        for _ in range(r.u32()):
            proto()
        r.read(4 * r.u32())
        for _ in range(r.u32()):
            r.string(); r.u32(); r.u32()
        for _ in range(r.u32()):
            r.string()

    proto()
    return nums


def format_fixed(v):
    sign = '-' if v < 0 else ''
    a = abs(v)
    whole, rem = divmod(a, FIXED_ONE)
    if rem == 0:
        return sign + str(whole)
    frac = str(rem * (10 ** 12 // FIXED_ONE)).rjust(12, '0').rstrip('0')
    return sign + str(whole) + '.' + frac


def nan_positions(text, raw_parts):
    """Find (0/0) positions outside strings and comments."""
    positions = []
    for start, end, protected in raw_parts:
        if protected:
            continue
        seg = text[start:end]
        for m in re.finditer(r'\(0/0\)', seg):
            positions.append(start + m.start())
    return positions


def split_parts(text):
    """Yield (start, end, protected) parts using PROTECT matches."""
    parts = []
    last = 0
    for m in PROTECT.finditer(text):
        if m.start() > last:
            parts.append((last, m.start(), False))
        parts.append((m.start(), m.end(), True))
        last = m.end()
    if last < len(text):
        parts.append((last, len(text), False))
    return parts


def assign_nan_values(text, parts, protos):
    positions = nan_positions(text, parts)
    negs = [v for p in protos for v in p]
    unique = sorted(set(negs))
    if not positions:
        return {}
    values = None
    if len(unique) == 1:
        values = [format_fixed(unique[0])] * len(positions)
    else:
        # Multiple negative constants: match each function block to one proto.
        starts = [m.start() for m in FUNC_START.finditer(text)]
        if len(starts) != len(protos) - 1:
            raise ValueError('function count does not match prototypes')
        boundaries = [0] + starts + [len(text)]
        values = []
        for i, start in enumerate(starts):
            end = boundaries[i + 2]
            block = text[start:end]
            block_pos = [p for p in positions if start <= p < end]
            block_neg = protos[i + 1]
            if len(block_pos) != len(block_neg):
                if len(block_neg) == 1:
                    vals = [format_fixed(block_neg[0])] * len(block_pos)
                else:
                    raise ValueError('cannot map negative constants in block %d' % i)
            else:
                vals = [format_fixed(v) for v in block_neg]
            values.extend(zip(block_pos, vals))
        values = [v for _, v in sorted(values)]
        if len(values) != len(positions):
            raise ValueError('negative constant count mismatch: %d vs %d' % (len(values), len(positions)))
    return dict(zip(positions, values))


def fix_source(text, bytecode):
    numbers = all_numbers(bytecode)
    pool = set(numbers)
    protos = parse_protos(bytecode)
    parts = split_parts(text)
    nan_map = assign_nan_values(text, parts, protos)
    out = []
    fixed_count = 0
    for start, end, protected in parts:
        seg = text[start:end]
        if protected:
            out.append(seg)
            continue
        pos = 0
        for m in NUMBER.finditer(seg):
            tok = m.group(0)
            abs_pos = start + m.start()
            replacement = None
            if tok == '(0/0)':
                if abs_pos not in nan_map:
                    raise ValueError('no value for NaN at %d' % abs_pos)
                replacement = nan_map[abs_pos]
            elif 'e' in tok.lower():
                bits = struct.unpack('<I', struct.pack('<f', float(tok)))[0]
                if bits == 0 or bits >= 0x80000000 or bits not in pool:
                    raise ValueError('float token %s has unknown bits %#x' % (tok, bits))
                replacement = format_fixed(bits)
            if replacement is not None:
                out.append(seg[pos:m.start()])
                out.append(replacement)
                pos = m.end()
                fixed_count += 1
        out.append(seg[pos:])
    return ''.join(out), fixed_count


def main():
    rows = []
    with open(MANIFEST, newline='', encoding='utf-8') as f:
        for r in csv.DictReader(f):
            rows.append(r)

    raw_by_crc = {}
    for name in os.listdir(RAW_DIR):
        if name.lower().endswith('.bin.lua'):
            raw_by_crc[name[:-8].upper()] = os.path.join(RAW_DIR, name)

    plan = []
    used = set()
    for r in rows:
        path = r['name']
        crc = r['crc'].upper()
        if not path.lower().endswith('.lua'):
            continue
        raw = raw_by_crc.get(crc)
        if not raw:
            raise FileNotFoundError('missing raw output for %s %s' % (crc, path))
        used.add(crc)
        plan.append((crc, path, os.path.join(UNPACKED, path.replace('\\', os.sep)), raw, path))

    for crc, raw in sorted(raw_by_crc.items()):
        if crc in used:
            continue
        plan.append((crc, '', os.path.join(UNPACKED, crc + '.bin'), raw, os.path.join('_unnamed', crc + '.lua')))

    if os.path.isdir(OUT_DIR):
        for name in os.listdir(OUT_DIR):
            p = os.path.join(OUT_DIR, name)
            if os.path.isdir(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
    else:
        os.makedirs(OUT_DIR)

    index_rows = []
    total_fixed = 0
    for crc, archive_path, bytecode_path, raw_path, out_rel in sorted(plan, key=lambda x: x[4].lower()):
        if not os.path.exists(bytecode_path):
            raise FileNotFoundError(bytecode_path)
        raw_text = open(raw_path, encoding='utf-8', newline='').read()
        bytecode = open(bytecode_path, 'rb').read()
        fixed_text, count = fix_source(raw_text, bytecode)
        out_path = os.path.join(OUT_DIR, out_rel.replace('/', os.sep))
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, 'w', encoding='utf-8', newline='') as f:
            f.write(fixed_text)
        total_fixed += count
        index_rows.append((crc, archive_path, os.path.relpath(out_path, ROOT).replace(os.sep, '/'), count))

    with open(INDEX_PATH, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['crc', 'archive_path', 'source_path', 'numbers_fixed'])
        for row in index_rows:
            w.writerow(row)

    named = sum(1 for r in index_rows if r[1])
    unnamed = len(index_rows) - named
    print('wrote %d Lua sources (%d named, %d unnamed), fixed %d numbers' % (len(index_rows), named, unnamed, total_fixed))


if __name__ == '__main__':
    main()
