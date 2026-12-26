#!/usr/bin/env python3
"""Check and dump Webfoot DS model files (.dss).

Each file is parsed with the parser in view_webfoot.py, which follows every
reference and fails if the file does not end exactly after the root node.  The
tool prints one summary line per model.  See docs/model-format.md of the port.

Usage:
    python parse_webfoot_model.py ONE.dss ANOTHER.dss
    python parse_webfoot_model.py PATH/TO/gamedata        # every .dss below it
    python parse_webfoot_model.py ONE.dss --tree
    python parse_webfoot_model.py ONE.dss -j models_parsed.json
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import view_webfoot as vw


def node_label(node):
    """One-line description of a node."""
    typ = node['type']
    text = '%d %s' % (node['id'], vw.TYPE_NAMES[typ])
    if node.get('name'):
        text += ' "%s"' % node['name']
    if typ in (0x22, 0x75, 0x94):
        text += ' %d frames at %g fps' % (node['count'], node['fps'])
    elif typ in (0x23, 0x24, 0x30):
        text += ' (%.3f, %.3f, %.3f)' % node['offset']
    elif typ == 0x60:
        text += ' %.4f' % node['value']
    elif typ in (0x61, 0x62, 0x80):
        text += ' %d keys' % node['count']
    elif typ in vw.STATIC_SHAPE_TYPES:
        text += ' %d groups, %d vertices' % (
            node['group_count'], sum(g['count'] for g in node['groups']))
    elif typ == 0x74:
        text += ' %d bones, %d vertices, %d triangles' % (
            node['group_count'], node['vertex_count'],
            sum(g['count'] for g in node['vertex_groups']))
    elif typ in (0x91, 0x93):
        text += ' 0x%04X' % node['value']
    elif typ == 0x92:
        text += ' DIF_AMB 0x%08X' % node['dif_amb']
    return text


def node_refs(node):
    """(label, node) for every reference that a node holds, in file order."""
    typ = node['type']
    if typ in vw.NAMED_EXTRA:
        names = ('transform', 'path') if typ == 0x13 else ('transform', 'shape', 'material')
        return ([('child', c) for c in node['children']]
                + list(zip(names, node['extra'])))
    if typ == 0x21:
        return list(zip(('position', 'rotation', 'scale'), node['refs']))
    if typ in (0x31, 0x41):
        return list(zip('xyz', node['refs']))
    if typ == 0x32:
        refs = [('param', node['param'])]
        for e in node['entries']:
            refs += [('spline', e['spline']), ('weight', e['weight'])]
        return refs
    if typ == 0x74:
        return [('bone', g['ref']) for g in node['groups']]
    if typ == 0xA0:
        return [('transform', node['transform'])]
    return [(str(i), r) for i, r in enumerate(node.get('refs', ()))]


def print_tree(model):
    seen = set()

    def visit(label, node, depth):
        pad = '  ' * depth + (label + ': ' if label else '')
        if node is None:
            print(pad + 'null')
        elif node['id'] in seen:
            print('%s-> %d' % (pad, node['id']))
        else:
            seen.add(node['id'])
            print(pad + node_label(node))
            for name, ref in node_refs(node):
                visit(name, ref, depth + 1)

    visit('', model['root'], 0)


def to_json(model):
    """Node table without vertex data.  References are node IDs."""
    skip = {'id', 'type', 'kind', 'raw', 'records', 'decoded', 'meta', 'uv_raw', 'index_raw',
            'index_count', 'unused_count', 'groups', 'vertex_groups', 'entries', 'children',
            'extra', 'refs', 'ref', 'transform', 'shape', 'material', 'path', 'param', 'a', 'b'}
    out = {}
    for nid, node in sorted(model['nodes'].items()):
        d = {'type': '0x%02X' % node['type'], 'class': vw.TYPE_NAMES[node['type']]}
        d.update((k, v) for k, v in node.items() if k not in skip)
        if node['kind'] == 'transform2':
            d['flags'] = [node['extra'], node['extra2']]
            del d['extra2'], d['transforms']
        refs = [[name, ref['id'] if ref else 0] for name, ref in node_refs(node)]
        if refs:
            d['refs'] = refs
        if 'groups' in node:
            d['groups'] = [g['count'] for g in node['groups']]
        if 'vertex_groups' in node:
            d['vertex_groups'] = [g['count'] for g in node['vertex_groups']]
        out[nid] = d
    return {'node_count': model['node_count'], 'root_id': model['root_id'], 'nodes': out}


def find_models(paths):
    for path in paths:
        if os.path.isdir(path):
            for dp, _, files in sorted(os.walk(path)):
                for fn in sorted(files):
                    if fn.lower().endswith('.dss'):
                        yield os.path.join(dp, fn)
        else:
            yield path


def main():
    ap = argparse.ArgumentParser(description='Check and dump Webfoot DS models')
    ap.add_argument('input', nargs='+', help='model files, or directories to search for .dss')
    ap.add_argument('-j', '--json', help='write the node tables to this JSON file')
    ap.add_argument('--tree', action='store_true', help='print the node tree')
    args = ap.parse_args()

    dump = {}
    good = bad = 0
    for path in find_models(args.input):
        try:
            model = vw.parse_model(path)
        except (OSError, ValueError) as e:
            print('FAIL %s: %s' % (path, e), file=sys.stderr)
            bad += 1
            continue
        good += 1
        nodes = model['nodes'].values()
        print('%s: %d bytes, nodes=%d named=%d textures=%d shapes=%d hidden=%d duration=%.2fs' % (
            path, os.path.getsize(path), model['node_count'],
            sum(n['kind'] == 'named' for n in nodes), sum(n['type'] == 0x92 for n in nodes),
            sum(n['type'] in vw.SHAPE_TYPES for n in nodes), len(vw.hidden_nodes(model)),
            vw.model_duration(model)))
        if args.tree:
            print_tree(model)
        if args.json:
            dump[path] = to_json(model)
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump(dump, f, indent=1)
        print('Wrote', args.json)
    print('%d parsed, %d failed' % (good, bad))
    sys.exit(1 if bad or not good else 0)


if __name__ == '__main__':
    main()
