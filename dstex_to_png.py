#!/usr/bin/env python3
"""Convert Webfoot .dstex textures to PNG.

Usage:
    python dstex_to_png.py path/to/texture.dstex
    python dstex_to_png.py path/to/folder -o out_dir
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from view_webfoot import decode_dstex

from PIL import Image


def convert_one(src, dst):
    with open(src, 'rb') as f:
        data = f.read()
    tex = decode_dstex(data)
    if tex is None:
        print('SKIP (not decodable):', src)
        return False
    w, h = tex['w'], tex['h']
    rgba = tex['rgba']
    img = Image.frombytes('RGBA', (w, h), rgba)
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or '.', exist_ok=True)
    img.save(dst)
    print('Wrote', dst, '(%dx%d)' % (w, h))
    return True


def main():
    ap = argparse.ArgumentParser(description='Convert .dstex textures to PNG')
    ap.add_argument('input', help='a .dstex file or a directory')
    ap.add_argument('-o', '--output', default=None,
                    help='output file or directory')
    args = ap.parse_args()

    if os.path.isdir(args.input):
        out_dir = args.output if args.output else args.input + '_png'
        os.makedirs(out_dir, exist_ok=True)
        n = 0
        for dp, dn, fn in os.walk(args.input):
            for name in sorted(fn):
                if not name.lower().endswith('.dstex'):
                    continue
                src = os.path.join(dp, name)
                rel = os.path.relpath(dp, args.input)
                target_dir = out_dir if rel == '.' else os.path.join(out_dir, rel)
                os.makedirs(target_dir, exist_ok=True)
                dst = os.path.join(target_dir, name[:-6] + '.png')
                if convert_one(src, dst):
                    n += 1
        print('Converted %d textures to %s' % (n, out_dir))
    else:
        src = args.input
        if args.output:
            dst = args.output
        else:
            base = os.path.splitext(src)[0]
            dst = base + '.png'
        convert_one(src, dst)


if __name__ == '__main__':
    main()