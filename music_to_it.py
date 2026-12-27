#!/usr/bin/env python3
"""Turn the songs of the game into Impulse Tracker modules, to look at them or to
write new songs with the game's instruments.  The counterpart of it_to_music.py.

Usage:
    python music_to_it.py SOUNDS_XML UNPACKED [NAME ...] [-o FOLDER]

SOUNDS_XML is ui/sounds.xml of the port: it knows how fast the songs are and where
the instruments repeat.  UNPACKED is the folder with the unpacked files of the
game, which has the folder musics in it.  Without a NAME, all songs are written.

Every module has all 26 instruments of the game as samples, also those that the
song does not use.  Leave them as they are: it_to_music.py recognizes them, and
your mod can use them without containing them.  The modules hold sounds of the
game, so they are for you and not for others.  Needs only Python 3.
"""
import argparse
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from webfoot_music import (CHANNELS, DELAY, GLIDE, OFF, OFFSET, PAN, ItModule, ItSample, MusicError, Player, Sample,
                           decode_sample, read_music, write_it)


def load(folder, file):
    path = folder
    for part in file.replace('\\', '/').split('/'):     # upper and lower case do not matter to the game
        path = os.path.join(path, next((n for n in os.listdir(path) if n.lower() == part.lower()), part))
    with open(path, 'rb') as f:
        return f.read()


def read_table(path, folder):
    """The songs and the instruments of the game."""
    root = ET.parse(path).getroot()
    songs, instruments = {}, {}
    for e in root.findall('song'):
        songs[e.get('name')] = e.get('file'), int(e.get('tempo')), int(e.get('speed')), [int(n) for n in e.get('order').split()]
    for e in root.findall('instrument'):
        n = int(e.get('id'))
        instruments[n] = Sample(decode_sample(load(folder, e.get('file'))), int(e.get('rate')), int(e.get('loop', -1)), 'game %02d' % n)
    if not songs or not instruments:
        raise MusicError('%s has no songs. It has to be ui/sounds.xml of the port.' % path)
    return songs, instruments


def convert(name, patterns, tempo, speed, order, instruments):
    m = ItModule()
    m.name, m.tempo, m.speed, m.orders = name.replace('_', ' '), tempo, speed, list(order)
    for n in range(max(instruments) + 1):
        s, old = ItSample(), instruments.get(n)
        if old:
            s.pcm, s.rate, s.name = old.pcm, old.rate, old.name
            s.loop = (old.loop, len(old.pcm), False) if old.loop >= 0 else None
        m.samples.append(s)

    # A slide to a note is silent in the game if nothing sounds yet, but a tracker would begin the note.  So follow the song.
    player, silent = Player(tempo, speed, instruments), set()
    for i in order:
        for r, row in enumerate(patterns[i]):
            silent |= {(i, r, ch) for ch, c in row.items() if c.fx == GLIDE and player.ch[ch].ins is None}
            player.row(row)

    for i, rows in enumerate(patterns):
        out = []
        for r, row in enumerate(rows):
            line = {}
            for ch, c in row.items():
                note, ins, vol, fx, val = c.key()
                if fx == GLIDE:
                    ins = None              # or the volume would be reset
                    note = None if (i, r, ch) in silent else note
                if note == OFF:
                    note, ins = 254, None
                if fx == DELAY:
                    fx, val = 19, 0xd0 | min(val, 15)
                elif fx == PAN:
                    val = min(255, val * 2)
                elif fx == OFFSET:          # does nothing in the game
                    fx = None
                line[ch] = note, ins + 1 if ins is not None else None, vol, fx, val
            out.append(line)
        m.patterns.append(out)
    m.muted = [ch >= CHANNELS for ch in range(64)]
    return write_it(m)


def main():
    ap = argparse.ArgumentParser(description='Turn the songs of the game into Impulse Tracker modules')
    ap.add_argument('table', help='ui/sounds.xml of the port')
    ap.add_argument('unpacked', help='folder with the unpacked files of the game')
    ap.add_argument('names', nargs='*', help='songs, for example Menu (default: all)')
    ap.add_argument('-o', '--output', default='.', help='folder for the .it files (default: this one)')
    args = ap.parse_args()
    try:
        songs, instruments = read_table(args.table, args.unpacked)
        for name in args.names or songs:
            if name not in songs:
                sys.exit('There is no song %s. The game has: %s' % (name, ', '.join(songs)))
            file, tempo, speed, order = songs[name]
            data = convert(name, read_music(load(args.unpacked, file)), tempo, speed, order, instruments)
            os.makedirs(args.output, exist_ok=True)
            path = os.path.join(args.output, name + '.it')
            with open(path, 'wb') as f:
                f.write(data)
            print('Wrote %s: %d bytes' % (path, len(data)))
    except (OSError, ET.ParseError, MusicError) as e:
        sys.exit('%s: %s' % (type(e).__name__, e) if isinstance(e, OSError) else str(e))


if __name__ == '__main__':
    main()
