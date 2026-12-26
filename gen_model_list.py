#!/usr/bin/env python3
"""Generate model_list.csv: one row per scene model of the unpacked game.

Classifies each model as 'skeletal' (has a Bip01 bone hierarchy and/or
skinned 0x74 geometry) or 'static' (no bones, no skinned geometry).

Usage:
    python gen_model_list.py [unpacked_dir] [output_csv]
"""
import csv
import os
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import view_webfoot as v


def classify(model):
    has_bip = any(
        isinstance(n, dict) and n.get("kind") == "named"
        and "bip" in (n.get("name") or "").lower()
        for n in model["nodes"].values())
    has_74 = any(
        isinstance(n, dict) and n.get("type") == 0x74
        for n in model["nodes"].values())
    return "skeletal" if (has_bip or has_74) else "static"


def model_name(model):
    root = model["root"]
    if not (isinstance(root, dict) and root.get("kind") == "named"):
        return ""
    for c in root.get("children", []):
        if not isinstance(c, dict):
            continue
        nm = c.get("name") or ""
        low = nm.lower()
        if "bip" in low or "collision" in low or "?" in nm:
            continue
        if nm:
            return nm
    return ""


def model_files(unpacked):
    """(path, CRC) of every .dss file and every CRC-named .bin file.

    A named file's CRC is the CRC-32 of its archive path in lower case. A file
    without a known name is written as XXXXXXXX.bin, so the name is the CRC.
    """
    for dp, dirs, files in os.walk(unpacked):
        dirs.sort()
        for fn in sorted(files):
            low = fn.lower()
            path = os.path.join(dp, fn)
            if low.endswith(".dss"):
                rel = os.path.relpath(path, unpacked).replace(os.sep, "\\")
                yield path, "%08X" % (zlib.crc32(rel.lower().encode()) & 0xFFFFFFFF)
            elif low.endswith(".bin") and len(fn) == 12:
                try:
                    int(fn[:8], 16)
                except ValueError:
                    continue
                yield path, fn[:8].upper()


def main():
    unpacked = sys.argv[1] if len(sys.argv) > 1 else v.DEFAULT_UNPACKED
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "model_list.csv")
    rows = []
    for path, crc in model_files(unpacked):
        try:
            model = v.parse_model(path)
        except Exception:
            continue
        root = model["root"]
        if not (isinstance(root, dict) and root.get("kind") == "named"
                and "scene" in str(root.get("name", "")).lower()):
            continue
        geom_nodes = sum(
            1 for n in model["nodes"].values()
            if isinstance(n, dict) and n.get("type") in (0x70, 0x71, 0x73, 0x74))
        has_collision = any(
            isinstance(n, dict) and n.get("kind") == "named"
            and "collision" in (n.get("name") or "").lower()
            for n in model["nodes"].values())
        rows.append({
            "crc": crc,
            "type": classify(model),
            "model_name": model_name(model),
            "node_count": model["node_count"],
            "geom_nodes": geom_nodes,
            "has_collision": "yes" if has_collision else "no",
        })
    rows.sort(key=lambda r: (r["type"], r["model_name"].lower(), r["crc"]))
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[
            "crc", "type", "model_name", "node_count", "geom_nodes",
            "has_collision"])
        w.writeheader()
        w.writerows(rows)
    print("wrote", len(rows), "rows to", out)


if __name__ == "__main__":
    main()