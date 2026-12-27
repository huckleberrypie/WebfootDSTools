#!/usr/bin/env python3
"""Put an Impulse Tracker module into a mod, as a song the game can play.

Usage:
    python it_to_music.py song.it MOD [-n NAME] [--volume PERCENT]

MOD is the folder of your mod, the one with mod.xml in it.  This writes
game/musics/NAME.music and one .sample file for each instrument, and adds the
song to ui/sounds.xml.  Doing it again replaces the song.  Then the mod can use
it: music="NAME" in an <area> of mod.xml, or MusicPlay(Music.NAME) in a script.

To get an .it file, open a MIDI file or any module in OpenMPT, give each part an
instrument, and save it as "Impulse Tracker (.it)".  The game's own instruments
are in the files that music_to_it.py makes.  They stay in the game: your mod only
refers to them.

The game plays ten notes at a time and has one effect for each note and row.  If
a module needs more, the quietest notes go first.  What could not be kept is
listed at the end.  Needs only Python 3.
"""
import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from xml.sax.saxutils import quoteattr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from webfoot_music import (CHANNELS, DELAY, DOWN, FINE_VIBRATO, GLIDE, JUMP, OFF, PAN, RETRIGGER, SPEED, TEMPO, UP,
                           VIBRATO, VOLUME, Cell, MusicError, Player, Sample, encode_sample, read_it, slide, write_music)

# Checksums of the game's instruments as music_to_it.py writes them.  A mod refers to them by number and need not contain them.
GAME = {
    0x2e96b254: 0, 0x1a5e7687: 1, 0x234eca3b: 2, 0xc82d4c2f: 3, 0xfae6b8c5: 4, 0xc4b3de00: 5, 0xa29bb52c: 6,
    0x12610eb4: 7, 0x59301a60: 8, 0x955e49a1: 9, 0xa7e63e96: 10, 0x7cc32080: 11, 0xa092d2b2: 12, 0x0ac2804d: 13,
    0x05ade41f: 14, 0xb54a9f85: 15, 0xddecfc79: 16, 0xb54adfaf: 17, 0xf29d4f84: 18, 0x2fe73067: 19, 0x7cbbf26e: 20,
    0xe4f5f298: 21, 0x4d49f3bb: 22, 0x1badd5b1: 23, 0xc7fede89: 24, 0xcea398fb: 25}
OWN = 26                    # the first number for the instruments of a module
MOST_ROWS = 60000           # a module that goes on longer than this has no end
GLIDES = (0, 1, 4, 8, 16, 32, 64, 96, 128, 255)     # G1 to G9 in the volume column
LOST = {9: 'tremor (Ixy)', 10: 'arpeggios (Jxy)', 15: 'the start inside a sample (Oxx)', 18: 'tremolo (Rxy)',
        25: 'panbrello (Yxy)', 26: 'filters (Zxx)'}


# ---- instruments ------------------------------------------------------------

def make_sample(s, boost=1.0):
    """The game knows one kind of loop: from some value to the last one.  The number of values has to be even, and a loop
    should not begin at once, because the packed format needs a moment to get as loud as the sound."""
    pcm, loop = s.pcm[:], s.loop or s.sustain
    if boost != 1:
        for k, v in enumerate(pcm):
            pcm[k] = round(v * boost)
    if not loop:
        if len(pcm) % 2:
            pcm.append(0)
        return Sample(pcm, s.rate, -1, s.name)
    first, end, back = loop
    del pcm[end:]
    if back:
        pcm.extend(reversed(pcm[first:]))
    size, more = len(pcm) - first, max(0, 64 - first)
    more += (len(pcm) + more) % 2
    for _ in range(more):
        pcm.append(pcm[-size])
    return Sample(pcm, s.rate, first + more, s.name)


# ---- the state of the module ------------------------------------------------

class Voice:
    """A note.  The last one of a channel belongs to it; older ones may ring on if their instrument says so."""

    def __init__(self, source, sample, ins, note, gain):
        self.source, self.sample, self.ins, self.note, self.own_gain = source, sample, ins, note, gain
        self.out = None                 # its channel in the game, or None if there is no room for it
        self.volume, self.gain, self.pan = 0, 1.0, 128
        self.released, self.fading, self.fade, self.tick = False, False, 1.0, 0

    def envelope(self):
        if not self.ins or not self.ins.envelope:
            return 1.0
        nodes = self.ins.envelope[0]
        for (t1, v1), (t2, v2) in zip(nodes, nodes[1:]):
            if t1 <= self.tick < t2:
                return (v1 + (v2 - v1) * (self.tick - t1) / (t2 - t1)) / 64
        return nodes[-1][1] / 64 if self.tick else nodes[0][1] / 64

    def level(self):
        return self.volume * self.gain * self.own_gain * self.fade * self.envelope()

    def advance(self):
        """One tick later."""
        if self.ins and self.ins.envelope:
            nodes, loop, sustain = self.ins.envelope
            span = sustain if sustain and not self.released else loop
            self.tick += 1
            if span and self.tick > span[1]:
                self.tick = span[0]
            elif self.tick > nodes[-1][0]:
                self.tick, self.fading = nodes[-1][0], True
                if not nodes[-1][1]:
                    self.fade = 0.0
        if self.fading and self.ins:
            self.fade = max(0.0, self.fade - self.ins.fadeout / 1024)

    def release(self):
        self.released = True
        if self.ins and (not self.ins.envelope or self.ins.envelope[1]):
            self.fading = True


class Source:
    """A channel of the module: how it is set, and what its effects remember."""

    def __init__(self, pan, gain):
        self.pan, self.gain, self.volume = pan * 4, gain, 0         # pan: 0 to 256
        self.ins = self.note = self.voice = None
        self.slide = self.pitch = self.glide = self.wave = self.again = self.special = self.tempo = 0
        self.gain_slide = self.pan_slide = self.all_slide = 0
        self.loop_row = self.loop_left = 0
        self.new_row()

    def new_row(self):
        self.change = self.gain_change = 0      # values of the effects D and N in this row
        self.late = self.cut = 0                # ticks: when the note begins and when it is cut off
        self.placed = False                     # the row says where it is heard, left or right


def fit(curve, before, now, fresh, free, native):
    """The volume and the value of the effect D that come closest to a curve with one volume for each tick.
    before: the volume that the module had before the row.  now: what the game has.  fresh: a new note, which always
    needs a volume.  free: the effect can be used.  native: its value in the module."""
    def whole(v):
        return min(64, max(0, int(v + 0.5)))
    starts = list(dict.fromkeys(([] if fresh else [now]) + [whole(curve[0]), whole(before)]))
    best = None

    def attempt(values):
        nonlocal best
        for val in values:
            for start in starts:
                got = slide(start, val, len(curve)) if val else [start] * len(curve)
                miss = sum((a - b) ** 2 for a, b in zip(got, curve))
                score = miss + (0.3 if start != now and not fresh else 0) + (0.3 * len(curve) if val and val != native else 0)
                if best is None or score < best[0] - 1e-9:
                    best = score, start, val, miss
    attempt([native, 0] if native and free else [0])
    if free and best[3] > len(curve):
        attempt([v << 4 for v in range(1, 16)] + list(range(1, 16)))
    return best[1], best[2]


# ---- from the module to the game --------------------------------------------

class Converter:
    def __init__(self, module, loudness=1.0):
        self.m, self.loudness, self.lost = module, loudness * module.mix / 48, Counter()        # 48 is the usual mix volume
        self.instruments, self.numbers, self.exported = {}, {}, []      # numbers: of the module -> of the song
        self.boosts, self.loudest = {}, 0       # a volume cannot be above 64, so a loud module gets louder samples
        self.know_game()
        self.gain, self.speed, self.tempo = min(128, module.gain), max(1, module.speed), max(16, module.tempo)
        self.first_speed, self.first_tempo = self.speed, self.tempo
        self.player = Player(self.tempo, self.speed, self.instruments)
        self.sources = [Source(module.pan[i], module.volume[i]) for i in range(64)]
        self.voices, self.rows, self.cuts = [], [], {0}
        played = {i for i in module.orders if i < len(module.patterns)}
        used = sorted({ch for i in played for row in module.patterns[i] for ch in row if not module.muted[ch]})
        self.channels, self.home = len(used), {ch: k for k, ch in enumerate(used[:CHANNELS])}

    # ---- instruments

    def know_game(self):
        for k, s in enumerate(self.m.samples, 1):
            if s.pcm and not s.sustain and (not s.loop or s.loop[1:] == (len(s.pcm), False)):
                same = Sample(s.pcm, s.rate, s.loop[0] if s.loop else -1, s.name)
                number = GAME.get(same.checksum())
                if number is not None:
                    self.numbers[k], self.instruments[number] = number, same

    def number(self, k):
        """The number of sample k in the song.  Only what is played becomes a file."""
        if k not in self.numbers:
            n = OWN + len(self.exported)
            if n > 255:
                raise MusicError('there are more than %d instruments' % (256 - OWN))
            pcm = self.m.samples[k - 1].pcm
            self.boosts[k] = max(1.0, min(self.loudness, 32767 / max(1, max(pcm), -min(pcm))))
            self.numbers[k], self.instruments[n] = n, make_sample(self.m.samples[k - 1], self.boosts[k])
            self.exported.append(n)
        return self.numbers[k]

    def find(self, ins, note):
        """What a note really plays: number of the sample (or None), instrument and note."""
        i = None
        if ins and self.m.instruments is not None:
            if ins > len(self.m.instruments):
                return None, None, note
            i = self.m.instruments[ins - 1]
            note, ins = i.keys[note]
        if not ins or ins > len(self.m.samples) or not self.m.samples[ins - 1].pcm:
            return None, i, note
        return ins, i, note

    # ---- notes

    def sounds(self, v):
        return v.out is not None and v.fade > 0 and self.player.ch[v.out].ins is not None

    def room(self, s, number):
        """The channel of the game for a new note."""
        if s.voice and s.voice.out is not None:
            return s.voice.out
        busy = {v.out: v for v in self.voices if self.sounds(v)}
        home = self.home.get(number)
        if home is not None and home not in busy:
            return home
        free = [k for k in range(CHANNELS) if k not in busy]
        if free:
            return min(free, key=lambda k: k in self.home.values())
        self.lost['notes that end early, because ten others are playing'] += 1
        ringing = [k for k, v in busy.items() if self.sources[v.source].voice is not v]
        return min(ringing or busy, key=lambda k: busy[k].level())

    def begin(self, s, number, sample, ins, note, row):
        old = s.voice
        if ins and ins.dct:                         # notes that are the same must not pile up
            for v in self.voices:
                if v.source == number and v.ins is ins and {1: v.note == note, 2: v.sample == sample}.get(ins.dct, True):
                    if ins.dca == 1:
                        v.release()
                    elif ins.dca == 2:
                        v.fading = True
                    else:
                        v.fade = 0.0
        if old and old.ins and old.ins.nna and self.sounds(old):     # it rings on, in another channel than the new one
            if old.ins.nna == 2:
                old.release()
            elif old.ins.nna == 3:
                old.fading = True
            s.voice = None
        info, cell = self.m.samples[sample - 1], Cell(note, self.number(sample))
        v = Voice(number, sample, ins, note, info.gain / 64 * (ins.gain / 128 if ins else 1) * self.loudness / self.boosts.get(sample, 1))
        v.out = self.room(s, number)
        for other in self.voices:
            if other.out == v.out:
                other.out = None
        self.voices = [o for o in self.voices if o.out is not None] + [v]
        s.voice = v
        row[v.out] = cell
        for what in ins.more if ins else ():
            self.lost[what] += 1
        if info.vibrato:
            self.lost['the automatic vibrato of samples'] += 1

    # ---- one row

    def play(self, cells, again=False):
        """again: the row is only held longer (SEx), so its notes do not begin once more."""
        row, ticks, tempo, all_change = {}, self.speed, self.tempo, 0
        for s in self.sources:
            s.new_row()
        for ch, (_, _, _, fx, val) in sorted(cells.items()):         # what concerns the whole song
            s = self.sources[ch]
            if fx == 1 and val:
                ticks = self.speed = val
            elif fx == 20:
                val = s.tempo = val or s.tempo
                if val >= 32:
                    tempo = self.tempo = val
                else:                       # a slide.  The new tempo comes with the next row.
                    self.tempo = min(255, max(32, self.tempo + (val & 15) * (1 if val >> 4 else -1) * (ticks - 1)))
            elif fx == 22 and val <= 128:
                self.gain = val
            elif fx == 23:
                all_change = s.all_slide = val or s.all_slide
        for ch, (_, _, _, fx, val) in cells.items():
            if fx == 19 and (val or self.sources[ch].special) >> 4 == 6:
                ticks += (val or self.sources[ch].special) & 15
        for ch, cell in sorted(cells.items()):
            if not self.m.muted[ch]:
                self.channel(self.sources[ch], ch, cell, row, ticks, again)
        for v in self.voices:               # what has ended in the module ends in the game too
            if v.fade <= 0 and v.out is not None and self.player.ch[v.out].ins is not None and (v.out not in row or row[v.out].note is None):
                row[v.out] = Cell(OFF)
        self.voices = [v for v in self.voices if v.fade > 0]
        for s in self.sources:
            if s.voice and s.voice.fade <= 0:
                s.voice = None
        self.volumes(row, ticks, all_change)
        self.pans(row)
        for effect, letter, value, now in ((SPEED, 1, ticks, self.player.speed), (TEMPO, 20, tempo, self.player.tempo)):
            if value != now:
                self.place(row, effect, value, [self.home.get(ch) for ch, c in cells.items() if c[3] == letter])
        self.rows.append(row)
        self.player.row(row)

    def channel(self, s, number, cell, row, ticks, again):
        note, ins, vol, fx, val = cell
        special = 0
        if fx == 19:
            special = s.special = val or s.special
            if special >> 4 == 13:
                s.late = max(1, special & 15)
            elif special >> 4 == 12:
                s.cut = max(1, special & 15)
        if again or s.late >= ticks:        # a note that would begin after the end of the row is not played
            note = ins = None
            vol = vol if vol is not None and 85 <= vol <= 124 and not s.late else None
            s.late = 0
        by_column = vol is not None and 193 <= vol <= 202
        out = self.note(s, number, note, ins, fx in (7, 12) or by_column, row)

        # volume and panning
        if vol is not None:
            if vol <= 64:
                s.volume = vol
            elif vol <= 84:
                s.volume = min(64, max(0, s.volume + (vol - 65 if vol < 75 else 75 - vol)))
            elif vol <= 104:
                s.change = (vol - 85) << 4 if vol < 95 else vol - 95
            elif 128 <= vol <= 192:
                s.pan, s.placed = (vol - 128) * 4, True
        if fx in (4, 11, 12):
            s.change = s.slide = val or s.slide
        elif fx == 13 and val <= 64:
            s.gain = val
        elif fx == 14:
            s.gain_change = s.gain_slide = val or s.gain_slide
        elif fx == 16:                      # P: the first digit slides to the left
            s.pan_slide = val or s.pan_slide
            s.pan = 256 - 4 * slide(64 - s.pan // 4, s.pan_slide, ticks)[-1]
        elif fx == 24:
            s.pan, s.placed = 256 if val == 255 else val, True
        elif special >> 4 == 8:
            s.pan, s.placed = (special & 15) * 17, True

        want = self.effect(s, fx, val, special) if fx else None
        if vol is not None and (105 <= vol <= 124 or 193 <= vol <= 212):
            extra = self.column(s, vol)
            if want and extra:
                self.lost['a second effect in the volume column'] += 1
            want = extra if by_column else want or extra
        if want and want[0] in (DOWN, UP, GLIDE) and not self.m.linear:
            self.lost['exact slides (the module has "Amiga slides", the game linear ones)'] += 1
        v = s.voice
        if v is None or v.out is None:
            return
        cell = row.get(v.out)
        if out and want and want[0] == GLIDE:
            cell = out
        if want and (cell or self.sounds(v)):
            cell = cell or Cell()
            cell.fx, cell.val = want
            row[v.out] = cell

    def note(self, s, number, note, ins, glide, row):
        """The note of a row.  Returns the target if the old note slides to it, instead of beginning a new one."""
        if ins:
            s.ins = ins
        fresh = ins and self.find(ins, s.note if note is None or note > 119 else note)[0] if note is not None or s.note is not None else None
        if fresh:
            info, i = self.m.samples[fresh - 1], self.m.instruments[ins - 1] if self.m.instruments is not None else None
            s.volume = info.volume
            pan = info.pan if info.pan is not None else i.pan if i else None
            s.pan = s.pan if pan is None else pan * 4
        if note is None:
            if not fresh or not s.voice or fresh == s.voice.sample or glide:
                if fresh and s.voice and not s.voice.released:      # its envelope begins again
                    s.voice.tick, s.voice.fading, s.voice.fade = 0, False, 1.0
                return None
            note = s.note                   # another instrument goes on with the same note
        if note > 119:
            v, home = s.voice, self.home.get(number)
            if not v and home is not None and not any(o.out == home for o in self.voices):
                row.setdefault(home, Cell(OFF))     # nothing sounds yet, but perhaps when the song comes around again
            if v and note == 254:
                v.fade = 0.0
            elif v and note == 255:
                v.release()
                if v.ins is None and self.m.samples[v.sample - 1].sustain:
                    v.fade = 0.0
            elif v:
                v.fading = True
            return None
        s.note = note
        sample, i, real = self.find(s.ins, note)
        if sample is None:
            if s.voice:
                s.voice.fade = 0.0
        elif glide and s.voice and self.sounds(s.voice):
            s.voice.note = real
            return Cell(real, self.number(sample))
        else:
            self.begin(s, number, sample, i, real, row)
        return None

    def effect(self, s, fx, val, special):
        """The effect of the game for one of the module, if it has it, and what the channel remembers."""
        if fx in (5, 6):
            s.pitch = val or s.pitch
            if not self.m.own_glide:
                s.glide = s.pitch
            return (fx, s.pitch) if s.pitch else None
        if fx in (7, 12):
            if fx == 7 and val:
                s.glide = val
                if not self.m.own_glide:
                    s.pitch = val
            return (GLIDE, s.glide) if s.glide else None
        if fx in (8, 11, 21):
            if fx != 11:
                s.wave = (val & 0xf0 or s.wave & 0xf0) | (val & 15 or s.wave & 15)
            fast, deep = s.wave & 0xf0, min(15, (s.wave & 15) * (2 if self.m.old_effects else 1))
            return (FINE_VIBRATO if fx == 21 else VIBRATO, fast | deep) if fast and deep else None
        if fx == 17:
            s.again = val or s.again
            if s.again >> 4 not in (0, 8):
                self.lost['the change of volume in Qxy'] += 1
            return (RETRIGGER, s.again & 15) if s.again & 15 else None
        if s.late:
            return DELAY, s.late
        if special >> 4 in (3, 4, 5) and special & 15:
            self.lost['waves other than a sine (S3x to S5x)'] += 1
        if special in (0x9e, 0x9f):
            self.lost['samples played backwards (S9F)'] += 1
        if fx in LOST:
            self.lost[LOST[fx]] += 1
        return None

    def column(self, s, vol):
        """The same for the volume column."""
        if vol >= 203:
            s.wave = s.wave & 0xf0 | (vol - 203 or s.wave & 15)
            return (VIBRATO, s.wave) if s.wave & 0xf0 and s.wave & 15 else None
        if vol >= 193:
            s.glide = GLIDES[vol - 193] or s.glide
            return (GLIDE, s.glide) if s.glide else None
        s.pitch = (vol - 105) % 10 * 4 or s.pitch
        return (DOWN if vol < 115 else UP, s.pitch) if s.pitch else None

    def volumes(self, row, ticks, all_change):
        """Follows the volume of every note through the ticks of the row, and gives the game the closest it can do."""
        volume = {i: slide(s.volume, s.change, ticks) if s.change else [s.volume] * ticks for i, s in enumerate(self.sources)}
        gain = {i: slide(s.gain, s.gain_change, ticks) if s.gain_change else [s.gain] * ticks for i, s in enumerate(self.sources)}
        everything = slide(self.gain, all_change, ticks, 128) if all_change else [self.gain] * ticks
        before, curves = {}, {}
        for t in range(ticks):
            for v in self.voices:
                s = self.sources[v.source]
                if s.voice is v:
                    if t < s.late:
                        continue
                    v.volume, v.gain, v.pan = volume[v.source][t], gain[v.source][t] / 64, s.pan
                curves.setdefault(v, []).append(v.level() * everything[t] / 128)
                if v not in before:
                    before[v] = curves[v][0] * s.volume / v.volume if s.voice is v and v.volume else s.volume * v.gain * v.own_gain * everything[t] / 128
                v.advance()
        for v, curve in curves.items():
            s, c, cell = self.sources[v.source], self.player.ch[v.out], row.get(v.out) or Cell()
            fresh = cell.note is not None and cell.fx != GLIDE
            if not fresh and c.ins is None or cell.note == OFF:
                continue
            native = s.change if s.voice is v else 0
            self.loudest = max(self.loudest, max(curve))
            start, val = fit(curve, before[v], c.vol, fresh, cell.fx is None, native)
            if fresh or start != c.vol:
                cell.vol = start
            if val:
                cell.fx, cell.val = VOLUME, val
            if not cell.empty():
                row[v.out] = cell
            if s.voice is v and s.cut and s.cut < ticks:
                v.fade = 0.0                # silent from the next row on
        for i, s in enumerate(self.sources):
            s.volume, s.gain = volume[i][-1], gain[i][-1]
        self.gain = everything[-1]

    def pans(self, row):
        for v in self.voices:
            c, cell = self.player.ch[v.out], row.get(v.out)
            fresh, want = cell is not None and cell.note not in (None, OFF), min(127, int(v.pan) >> 1)
            # What the module says is always repeated, even if it changes nothing: so the song is the same each time it comes around
            if want == c.pan and not self.sources[v.source].placed or not fresh and c.ins is None:
                continue
            if cell is None or cell.fx is None:
                cell = row.setdefault(v.out, Cell())
                cell.fx, cell.val = PAN, want
            elif fresh and self.rows and len(self.rows) not in self.starts:     # one row earlier, or as soon as there is room
                was = self.rows[-1].setdefault(v.out, Cell())
                if was.fx is None:
                    was.fx, was.val = PAN, want
                    c.pan = want

    def place(self, row, effect, value, wishes=()):
        """An effect for the whole song goes to any channel that has room for it."""
        def has_room(k):
            return k is not None and (k not in row or row[k].fx is None)
        spots = [k for k in wishes if has_room(k)] or [k for k in reversed(range(CHANNELS)) if has_room(k)]
        if not spots:
            spots = [k for k in row if row[k].fx in (VOLUME, PAN)] or list(row)
            self.lost['an effect, because the speed or a jump needed its place'] += 1
        cell = row.setdefault(spots[0], Cell())
        cell.fx, cell.val = effect, value

    # ---- the whole song

    def run(self):
        """Plays the module until it repeats itself.  Returns the rows and the number of the one where it goes on."""
        m, seen, passes, where = self.m, {}, [], None
        self.starts = {0}
        at, r = self.order(0), 0
        while True:
            if (at, r) in seen:             # it begins again, perhaps with other settings than the first time
                if where is None:
                    where = seen[at, r]
                passes.append((where if not passes else passes[-1][1], len(self.rows), self.player.copy()))
                if len(passes) == 1:
                    lost = Counter(self.lost)
                elif self.same(*passes[-2:]) or len(passes) == 3:
                    self.lost = lost        # counted once
                    first, end, _ = passes[-2]
                    return self.rows[:end], first
                seen = {}
                self.cuts.add(len(self.rows))
                self.starts.add(len(self.rows))
            seen[at, r] = len(self.rows)
            pattern = m.patterns[m.orders[at]]
            if r >= len(pattern):
                r = 0
            cells = pattern[r]
            self.play(cells)
            to, held, back, jump = None, None, None, False
            for ch, (_, _, _, fx, val) in sorted(cells.items()):
                s = self.sources[ch]
                if fx == 2:
                    to, jump = (val, to[1] if to else 0), True
                elif fx == 3:
                    to = to[0] if to else at + 1, val
                elif fx == 19 and val >> 4 == 14:
                    held = val & 15 if held is None else held       # only the first one counts
                elif fx == 19 and val >> 4 == 11:
                    if not val & 15:
                        s.loop_row = r
                    elif s.loop_left == 1:
                        s.loop_left, s.loop_row = 0, r + 1
                    else:
                        s.loop_left = s.loop_left - 1 if s.loop_left else val & 15
                        back = s.loop_row
            for _ in range(held or 0):
                self.play(cells, True)
            if len(self.rows) > MOST_ROWS:
                raise MusicError('the module does not come to an end')
            if back is not None and not jump:   # Cxx does not end a loop, Bxx does
                for k in range(back, r + 1):
                    seen.pop((at, k), None)
                if back < len(pattern):
                    r = back
                    continue
                to, r = None, len(pattern)
            r += 1
            if to is not None or r >= len(pattern):
                at, r = self.order(to[0] if to else at + 1), to[1] if to else 0
                if r >= len(m.patterns[m.orders[at]]):
                    r = 0
                self.cuts.add(len(self.rows))

    def same(self, one, two):
        """Whether the rows of one round can be played instead of those of the next."""
        rows = [self.rows[a:b] for a, b, _ in (one, two)]
        players = one[2].copy(), one[2].copy()
        if len(rows[0]) != len(rows[1]):
            return False
        for pair in zip(*rows):
            for player, row in zip(players, pair):
                player.row(row)
            if players[0].heard() != players[1].heard():
                return False
        return True

    def order(self, at):
        """The next place of the order that has a pattern.  After the last one, the first."""
        orders = self.m.orders
        for _ in range(2):
            while at < len(orders) and orders[at] != 255:
                if orders[at] < len(self.m.patterns):
                    return at
                at += 1
            at = 0
        raise MusicError('the module has no patterns in its order list')

    @staticmethod
    def key(row):
        return tuple((k, row[k].key()) for k in sorted(row) if not row[k].empty())

    def song(self):
        """The patterns and their order."""
        rows, first = self.run()
        cuts = sorted(c for c in self.cuts | {first, len(rows)} if c <= len(rows))
        parts = []
        for a, b in zip(cuts, cuts[1:]):
            parts += [(k, min(b, k + 200)) for k in range(a, b, 200)]
        while len(parts) > 254:             # put short ones together
            sizes = [(parts[k + 1][1] - parts[k][0], k) for k in range(len(parts) - 1) if parts[k + 1][0] != first]
            size, k = min(sizes, default=(256, 0))
            if size > 255:
                raise MusicError('the module is too long')
            parts[k:k + 2] = [(parts[k][0], parts[k + 1][1])]
        if first:
            last = {k: Cell(*c.key()) for k, c in rows[-1].items()}
            self.place(last, JUMP, [a for a, _ in parts].index(first))
            rows[-1] = last
        patterns, numbers, order = [], {}, []
        for a, b in parts:
            key = tuple(self.key(row) for row in rows[a:b])
            if key not in numbers:
                numbers[key] = len(patterns)
                patterns.append(rows[a:b])
            order.append(numbers[key])
        self.seconds = Player(self.first_tempo, self.first_speed, self.instruments)
        for row in rows:
            self.seconds.row(row)
        self.seconds = self.seconds.seconds
        return patterns, order


def convert(module, loudness=1.0):
    """Returns the Converter with the instruments, the patterns, their order, and how loud the song is now."""
    conv = Converter(module, loudness)
    song = conv.song()
    if conv.loudest <= 64.5:
        return (conv, *song, loudness)
    # Too loud for the channels of the game.  All of it gets quieter, so that the notes keep their balance.
    loudness *= 64 / conv.loudest
    conv = Converter(module, loudness)
    return (conv, *conv.song(), loudness)


# ---- into the mod -----------------------------------------------------------

def put_song(path, name, block):
    """Writes the <song> into ui/sounds.xml, in place of the one with the same name.  Returns the old one."""
    text = '<sounds>\n</sounds>\n'
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            text = f.read()
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise MusicError('%s: %s' % (path, e)) from None
    if root.tag != 'sounds':
        raise MusicError('%s: the outermost element is not <sounds>' % path)
    end = '\r\n' if '\r\n' in text else '\n'
    block = block.replace('\n', end)
    bare = re.sub(r'<!--.*?-->', lambda c: ' ' * len(c[0]), text, flags=re.S)       # nothing in a comment counts
    old = None
    for found in re.finditer(r'<song\b[^>]*?(/>|>.*?</song\s*>)', bare, re.S):
        if ET.fromstring(found[0]).get('name') == name:
            old = text[found.start():found.end()]
            text = text[:found.start()] + block.strip() + text[found.end():]
            break
    else:
        close = bare.rfind('</sounds')
        if close < 0:                       # <sounds/>
            text = text.replace(re.search(r'<sounds\b[^>]*/>', bare)[0], '<sounds>' + end + '</sounds>')
            close = text.rfind('</sounds')
        line = text.rfind('\n', 0, close) + 1
        if text[line:close].strip():        # </sounds> is not at the beginning of its line
            block, line = end + block, close
        text = text[:line] + block + end + text[line:]
    ET.fromstring(text)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(text)
    return old


def main():
    ap = argparse.ArgumentParser(description='Put an Impulse Tracker module into a mod')
    ap.add_argument('input', help='an .it file')
    ap.add_argument('mod', help='the folder of the mod, with mod.xml in it')
    ap.add_argument('-n', '--name', help='name of the song in the scripts (default: the name of the file)')
    ap.add_argument('--volume', type=float, default=100, metavar='PERCENT', help='how loud, compared with the module (default: 100)')
    args = ap.parse_args()
    name = args.name or re.sub(r'\W+', '_', os.path.splitext(os.path.basename(args.input))[0], flags=re.A).strip('_')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,30}', name):
        sys.exit('"%s" cannot be the name of a song. Use -n with letters, digits and _, 31 characters at most.' % name)
    if not 1 <= args.volume <= 1000:
        sys.exit('--volume goes from 1 to 1000. The usual volume is 100.')
    if not os.path.exists(os.path.join(args.mod, 'mod.xml')):
        sys.exit('%s has no mod.xml. The second argument is the folder of your mod.' % args.mod)
    try:
        with open(args.input, 'rb') as f:
            conv, patterns, order, loudness = convert(read_it(f.read()), args.volume / 100)
        music = write_music(patterns)
        block = '  <song name="%s" file="musics/%s.music" tempo="%d" speed="%d" order="%s"' % (
            name, name.lower(), conv.first_tempo, conv.first_speed, ' '.join(map(str, order)))
        files, memory = {name.lower() + '.music': music}, 0
        for n in conv.exported:
            s, file = conv.instruments[n], '%s_%d.sample' % (name.lower(), n)
            files[file] = encode_sample(s.pcm)
            memory += 2 * len(s.pcm)
            block += '%s\n    <instrument id="%d"%s file="musics/%s" rate="%d"%s/>' % (
                '>' if n == OWN else '', n, ' name=' + quoteattr(s.name) if s.name.isprintable() and s.name else '', file, s.rate, ' loop="%d"' % s.loop if s.loop >= 0 else '')
            if not 1000 <= s.rate <= 192000:
                raise MusicError('sample "%s" has %d values a second. The game takes 1000 to 192000' % (s.name, s.rate))
        block += '\n  </song>' if conv.exported else '/>'
        old = put_song(os.path.join(args.mod, 'ui', 'sounds.xml'), name, block)
    except (OSError, MusicError) as e:
        sys.exit('%s: %s' % (args.input, e))
    folder = os.path.join(args.mod, 'game', 'musics')
    os.makedirs(folder, exist_ok=True)
    for file in re.findall(r'musics/(%s_\d+\.sample)"' % re.escape(name.lower()), old or ''):
        if file not in files and os.path.exists(os.path.join(folder, file)):
            os.remove(os.path.join(folder, file))       # an instrument of the song as it was before
    for file, data in files.items():
        with open(os.path.join(folder, file), 'wb') as f:
            f.write(data)

    game = {c.ins for p in patterns for row in p for c in row.values() if c.ins is not None and c.ins < OWN}
    print('%s %s: %d:%02d long, %d patterns, %d channels' % ('Replaced' if old else 'Added', name, conv.seconds // 60, conv.seconds % 60, len(patterns), conv.channels))
    print('Instruments: %d of the game, %d in the mod (%d KB, %d KB in memory while it plays)' % (len(game), len(conv.exported), (sum(map(len, files.values())) - len(music) + 1023) // 1024, (memory + 1023) // 1024))
    if loudness < args.volume / 100:
        print('It is quieter than the module (%d %%), because no channel of the game can be louder.' % round(loudness * 100))
    if conv.lost:
        print('What the game cannot do, and how often it was needed:')
        for what, count in conv.lost.most_common():
            print('  %5d  %s' % (count, what))
    print('Use it with music="%s" in an <area>, or MusicPlay(Music.%s) in a script.' % (name, name))


if __name__ == '__main__':
    main()
