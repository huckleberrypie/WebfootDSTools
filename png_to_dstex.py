#!/usr/bin/env python3
"""Convert a PNG to a Webfoot .dstex texture.  The counterpart of dstex_to_png.py.

Usage:
    python png_to_dstex.py picture.png [-o texture.dstex] [-f FORMAT]

Each side has to be a power of two from 8 to 1024.  Without -f the smallest
format that suits the picture is used: A5I3 (6) or A3I5 (1) if it is partly
transparent, else 4 (2), 16 (3) or 256 colours (4).

Needs Pillow and numpy.  Blender's own Python has both.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import numpy as np
    from PIL import Image
except ImportError as e:
    sys.exit('%s. This tool needs Pillow and numpy: python -m pip install pillow numpy' % e)
from view_webfoot import TEXTURE_FORMATS
from webfoot_dss import DssError, encode_dstex


def main():
    ap = argparse.ArgumentParser(description='Convert a PNG to .dstex')
    ap.add_argument('input', help='a .png file')
    ap.add_argument('-o', '--output', help='default: the same name with .dstex')
    ap.add_argument('-f', '--format', type=int, choices=sorted(TEXTURE_FORMATS))
    args = ap.parse_args()
    dst = args.output or os.path.splitext(args.input)[0] + '.dstex'
    with Image.open(args.input) as img:
        rgba = np.asarray(img.convert('RGBA'), np.uint8)
    try:
        data = encode_dstex(rgba, args.format)
    except DssError as e:
        sys.exit('%s: %s' % (args.input, e))
    with open(dst, 'wb') as f:
        f.write(data)
    print('Wrote %s: %dx%d, %s, %d bytes'
          % (dst, rgba.shape[1], rgba.shape[0], TEXTURE_FORMATS[data[0]], len(data)))


if __name__ == '__main__':
    main()
