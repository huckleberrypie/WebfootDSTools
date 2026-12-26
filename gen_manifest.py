#!/usr/bin/env python3
"""Write _manifest.csv into a folder with the unpacked files of FileSystem.pak.

Run after unpack_filesystem_pak.py so the manifest matches the on-disk
files. Named entries keep their relative path; unnamed entries are
XXXXXXXX.bin, whose name is the CRC32.

Usage:
    python gen_manifest.py PATH/TO/unpacked
"""
import csv
import os
import sys
import zlib


def main():
    if len(sys.argv) != 2:
        print("usage: gen_manifest.py <unpacked_dir>", file=sys.stderr)
        sys.exit(2)
    root = sys.argv[1]
    out = os.path.join(root, "_manifest.csv")
    rows = []
    idx = 0
    for dp, dn, fn in os.walk(root):
        for name in fn:
            if name == "_manifest.csv":
                continue
            full = os.path.join(dp, name)
            rel = os.path.relpath(full, root).replace(os.sep, chr(92))
            if (name.lower().endswith(".bin") and len(name) == 12
                    and name[:-4].isalnum()):
                try:
                    crc = int(name[:-4], 16)
                except ValueError:
                    crc = zlib.crc32(rel.lower().encode("utf-8")) & 0xFFFFFFFF
            else:
                crc = zlib.crc32(rel.lower().encode("utf-8")) & 0xFFFFFFFF
            rows.append((idx, crc, rel, os.path.getsize(full)))
            idx += 1
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["index", "crc", "name", "size"])
        for idx0, crc, rel, size in rows:
            w.writerow([idx0, "%08X" % crc, rel, size])
    print("wrote", len(rows), "rows to", out)


if __name__ == "__main__":
    main()