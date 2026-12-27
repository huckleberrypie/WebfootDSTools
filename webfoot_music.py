"""The music of the Webfoot engine and Impulse Tracker modules.

A library for it_to_music.py and music_to_it.py.  It reads and writes

    .sample   one instrument, IMA ADPCM
    .music    the patterns of a song, for up to ten channels
    .it       Impulse Tracker, as OpenMPT and Schism Tracker save it

and Player follows a song the way the game plays it.  The formats are described
in docs/sound-format.md of the port.  Only the Python standard library is needed.
"""
import array
import copy
import struct
import sys
import zlib

CHANNELS = 10       # what the engine has for music
OFF = 255           # the note that ends a note
SPEED, JUMP, VOLUME, DOWN, UP, GLIDE, VIBRATO = 1, 2, 4, 5, 6, 7, 8
OFFSET, RETRIGGER, TEMPO, FINE_VIBRATO, PAN, DELAY = 15, 17, 20, 21, 24, 27


class MusicError(ValueError):
    pass


class Cell:
    """What one channel does in one row.  None: nothing of this kind."""
    __slots__ = ('note', 'ins', 'vol', 'fx', 'val')

    def __init__(self, note=None, ins=None, vol=None, fx=None, val=0):
        self.note, self.ins, self.vol, self.fx, self.val = note, ins, vol, fx, val

    def key(self):
        return self.note, self.ins, self.vol, self.fx, self.val

    def empty(self):
        return self.note is None and self.vol is None and self.fx is None


# ---- .sample ----------------------------------------------------------------

STEP = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
        50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230,
        253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963,
        1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327,
        3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487,
        12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767]
NEXT = (-1, -1, -1, -1, 2, 4, 6, 8)


def _by(code, k):
    """How far 4 bits move the value while the step is number k."""
    s = STEP[k]
    x = (s >> 3) + (s if code & 4 else 0) + (s >> 1 if code & 2 else 0) + (s >> 2 if code & 1 else 0)
    return -x if code & 8 else x


BY = [[_by(code, k) for code in range(16)] for k in range(89)]
AFTER = [[min(88, max(0, k + NEXT[code & 7])) for code in range(16)] for k in range(89)]


def decode_sample(data):
    """The 16-bit values of a .sample file."""
    if len(data) < 5:
        raise MusicError('not a .sample file')
    v, k = struct.unpack_from('<hB', data)
    k, out = min(k, 88), array.array('h')
    for byte in data[4:]:
        for code in (byte & 15, byte >> 4):
            v = min(32767, max(-32767, v + BY[k][code]))
            k = AFTER[k][code]
            out.append(v)
    return out


def _encode(pcm, v, k):
    codes, wrong = [], 0
    for want in pcm:
        by, best = BY[k], None
        d = want - v
        for code in (range(8) if d >= 0 else range(8, 16)):
            miss = abs(d - by[code])
            if best is None or miss < best:
                best, use = miss, code
        v = min(32767, max(-32767, v + by[use]))
        k = AFTER[k][use]
        codes.append(use)
        wrong += (want - v) ** 2
    return codes, wrong


def encode_sample(pcm):
    """A .sample file from 16-bit values.  Their number has to be even."""
    if not len(pcm) or len(pcm) % 2:
        raise MusicError('the number of values has to be even')
    first = min(32767, max(-32767, pcm[0]))
    begin = min(range(0, 89, 4), key=lambda k: _encode(pcm[:64], first, k)[1])
    codes, _ = _encode(pcm, first, begin)
    return struct.pack('<hBB', first, begin, 0) + bytes(a | b << 4 for a, b in zip(codes[::2], codes[1::2]))


class Sample:
    """One instrument.  loop: the value where it goes on after the last one, or -1."""

    def __init__(self, pcm, rate, loop=-1, name=''):
        self.pcm, self.rate, self.loop, self.name = pcm, rate, loop, name

    def checksum(self):
        data = array.array('h', self.pcm)
        if sys.byteorder == 'big':
            data.byteswap()
        return zlib.crc32(data.tobytes(), zlib.crc32(struct.pack('<ii', self.rate, self.loop)))


# ---- .music -----------------------------------------------------------------

FLAGS = (0x04, 0x84, 0x08, 0x80, 0x25, 0x34, 0x61, 0x70, 0x07, 0x69, 0xc0, 0x40, 0x0c, 0x0f)


def read_music(data):
    """The patterns: lists of rows, and each row is {channel: Cell}."""
    try:
        count, = struct.unpack_from('<I', data)
        starts = struct.unpack_from('<%dI' % count, data, 4)
        return [_read_pattern(data, at) for at in starts]
    except (struct.error, IndexError):
        raise MusicError('not a .music file, or it is damaged') from None


def _read_pattern(data, at):
    rows, last, again = [], [[0] * 5 for _ in range(16)], [0] * 16
    count, at = data[at], at + 1
    for _ in range(count):
        row = {}
        while data[at]:
            ch, code = (data[at] & 15) - 1, data[at] >> 4
            at += 1
            if code == 0:
                again[ch] = data[at]
                at += 1
            flags, now = FLAGS[code - 2] if code > 1 else again[ch], last[ch]
            for bit, first, size in ((1, 0, 1), (2, 1, 1), (4, 2, 1), (8, 3, 2)):
                if flags & bit:
                    now[first:first + size] = data[at:at + size]
                    at += size
            note, ins, vol, fx, val = now
            cell = Cell()
            if flags & 0x88:
                cell.fx, cell.val = fx, val
            if flags & 0x11:
                cell.note, cell.ins = note, ins if note != OFF else None
            if flags & 0x44 or (flags & 0x11 and note != OFF and cell.fx != GLIDE):
                cell.vol = vol      # a note always sets the volume, a glide only if it says so
            if 0 <= ch < CHANNELS:
                row[ch] = cell
        at += 1
        rows.append(row)
    return rows


def write_music(patterns):
    parts = [_write_pattern(rows) for rows in patterns]
    at, head = 4 + 4 * len(parts), [len(parts)]
    for p in parts:
        head.append(at)
        at += len(p)
    return struct.pack('<%dI' % len(head), *head) + b''.join(parts)


def _write_pattern(rows):
    if not 1 <= len(rows) <= 255:
        raise MusicError('a pattern has 1 to 255 rows')
    out, last, again, playing = bytearray([len(rows)]), {}, {}, {}
    for row in rows:
        for ch in sorted(row):
            c = row[ch]
            if c.empty():
                continue
            flags, more, was = 0, bytearray(), last.setdefault(ch, {})

            def put(bit, name, value):
                nonlocal flags
                if was.get(name) == value and (name != 'ins' or playing.get(ch) == value):
                    flags |= bit << 4       # the same as the last time in this pattern
                else:
                    flags |= bit
                    more.extend(value if isinstance(value, tuple) else (value,))
                was[name] = value
            if c.note is not None:
                put(1, 'note', c.note)
                if c.note != OFF:
                    put(2, 'ins', c.ins)
                    if c.fx != GLIDE:
                        playing[ch] = c.ins
            if c.vol is not None:
                put(4, 'vol', c.vol)
            if c.fx is not None:
                put(8, 'fx', (c.fx, c.val))
            if flags in FLAGS:
                out.append(FLAGS.index(flags) + 2 << 4 | ch + 1)
            elif again.get(ch) == flags:
                out.append(0x10 | ch + 1)
            else:
                again[ch] = flags
                out += bytes((ch + 1, flags))
            out += more
        out.append(0)
    return bytes(out)


# ---- how the game plays it --------------------------------------------------

def slide(vol, val, ticks, most=64):
    """The volume in each tick of a row with the effect D."""
    up, down, out = val >> 4, val & 15, []
    each = up - down if not up or not down else 0
    first = each if up + down == 15 and each else up if down == 15 else -down if up == 15 else 0
    for t in range(ticks):
        vol = min(most, max(0, vol + (each if t else first)))
        out.append(vol)
    return out


class Channel:
    def __init__(self):
        self.ins, self.pos = None, 0.0      # what sounds, and how far it has got; None: nothing
        self.vol, self.pan, self.pitch, self.target = 0, 64, 1.0, 0.0
        self.by_volume = self.by_pitch = 0  # the last values of the effects, for those that have 0


class Player:
    """Follows a song row by row: which notes still sound, how loud, and how fast time passes."""

    def __init__(self, tempo, speed, instruments):
        self.tempo, self.speed, self.instruments = tempo, speed, instruments
        self.ch, self.seconds = [Channel() for _ in range(CHANNELS)], 0.0

    def copy(self):
        other = Player(self.tempo, self.speed, self.instruments)
        other.ch, other.seconds = [copy.copy(c) for c in self.ch], self.seconds
        return other

    def heard(self):
        """What can be heard now, to compare two songs."""
        return self.tempo, self.speed, [c.ins is not None and (c.ins, round(c.pos), round(c.pitch, 6), c.vol, min(127, c.pan)) for c in self.ch]

    def _note(self, c, cell):
        if cell.vol is not None and cell.note != OFF:
            c.vol = cell.vol
        if cell.note == OFF:
            c.ins = None
        elif cell.note is not None:
            c.pitch, c.pos = 2 ** ((cell.note - 60) / 12), 0.0
            c.ins = cell.ins if cell.ins in self.instruments else None

    def row(self, row):
        for cell in row.values():
            if cell.fx == SPEED and cell.val:
                self.speed = cell.val
            elif cell.fx == TEMPO and cell.val >= 16:
                self.tempo = cell.val
        seconds = 2.5 / self.tempo
        for ch, c in enumerate(self.ch):
            cell = row.get(ch) or Cell()
            volumes, late, by, val = None, 0, 0.0, cell.val
            if cell.fx == VOLUME:
                val = c.by_volume = val or c.by_volume
            elif cell.fx in (DOWN, UP, GLIDE):
                val = c.by_pitch = val or c.by_pitch
            if cell.fx == DELAY:
                late = cell.val or self.speed
            elif cell.fx == GLIDE:
                if c.ins is not None:
                    if cell.note is not None and cell.note != OFF:
                        c.target = 2 ** ((cell.note - 60) / 12)
                    if cell.vol is not None:
                        c.vol = cell.vol
                    by = val / 192 if c.target else 0
            else:
                self._note(c, cell)
                if cell.fx == VOLUME:
                    volumes = slide(c.vol, val, self.speed)
                elif cell.fx == PAN:
                    c.pan = cell.val
                elif cell.fx in (DOWN, UP):
                    by = val / 192
                    if val >= 0xe0:         # one step, in the first tick
                        by = 0
                        step = (val & 15) / (192 if val >= 0xf0 else 768)
                        c.pitch *= 2 ** (step if cell.fx == UP else -step)
            for t in range(self.speed):
                if late and t == late:
                    self._note(c, cell)
                if by and t:
                    if cell.fx == GLIDE:
                        up = c.pitch < c.target
                        c.pitch = (min if up else max)(c.target, c.pitch * 2 ** (by if up else -by))
                    else:
                        c.pitch *= 2 ** (by if cell.fx == UP else -by)
                if cell.fx == RETRIGGER and t and cell.val & 15 and t % (cell.val & 15) == 0:
                    c.pos = 0.0
                if c.ins is None:
                    continue
                s = self.instruments[c.ins]
                c.pos += c.pitch * s.rate * seconds
                if s.loop < 0 and c.pos >= len(s.pcm):
                    c.ins = None
            if volumes:
                c.vol = volumes[-1]
        self.seconds += seconds * self.speed


# ---- Impulse Tracker --------------------------------------------------------

class ItSample:
    pcm = None          # 16-bit values, or None if the place is empty
    name, rate, volume, gain, pan, vibrato = '', 8363, 64, 64, None, False
    loop = sustain = None       # (first, end, there and back)


class ItInstrument:
    name, gain, pan, fadeout, nna, dct, dca, envelope, more = '', 128, None, 0, 0, 0, 0, None, ()
    # keys: note -> (note, number of the sample).  envelope: (nodes, loop, sustain).  more: what is ignored


class ItModule:
    name, speed, tempo, gain, mix, linear, old_effects, own_glide = '', 6, 125, 128, 48, True, False, False
    # own_glide: G has a memory of its own instead of one with E and F
    # patterns: lists of rows, each {channel: (note, instrument, volume column, effect, value)}, None where empty

    def __init__(self):
        self.orders, self.patterns, self.samples, self.instruments = [], [], [], None
        self.pan, self.volume, self.muted = [32] * 64, [64] * 64, [False] * 64


def _text(b):
    return b.split(b'\0')[0].decode('cp437', 'replace').strip()


class _Bits:
    def __init__(self, data):
        self.value, self.left = int.from_bytes(data, 'little'), len(data) * 8

    def get(self, n):
        if n > self.left:
            raise MusicError('a compressed sample is damaged')
        v = self.value & (1 << n) - 1
        self.value >>= n
        self.left -= n
        return v


def _unpack_block(data, count, wide, twice):
    """One block of a compressed sample: differences with a number of bits that changes on the way."""
    top, few, border = (17, 4, 8) if wide else (9, 3, 4)
    half, whole = (1 << top - 2), (1 << top - 1)
    # The whole number is shortened now and then, because shifting a long one is slow
    bits, at, width, d1, d2, out = _Bits(data[:512]), 512, top, 0, 0, []
    while len(out) < count:
        if bits.left < 64 and at < len(data):
            bits.value |= int.from_bytes(data[at:at + 512], 'little') << bits.left
            bits.left += len(data[at:at + 512]) * 8
            at += 512
        v = bits.get(width)
        if width < 7:
            if v == 1 << width - 1:
                v = bits.get(few) + 1
                width = v if v < width else v + 1
                continue
        elif width < top:
            edge = ((1 << top - 1) - 1 >> top - width) - border
            if edge < v <= edge + 2 * border:
                v -= edge
                width = v if v < width else v + 1
                continue
        elif v & whole:
            width = (v & 0xff) + 1
            if width > top:
                raise MusicError('a compressed sample is damaged')
            continue
        if width < top and v & 1 << width - 1:
            v -= 1 << width
        d1 = (d1 + v + half) % whole - half
        d2 = (d2 + d1 + half) % whole - half
        out.append(d2 if twice else d1)
    return out


def _it_pcm(data, at, count, flags, convert):
    wide, stereo, sides = bool(flags & 2), bool(flags & 4), []
    for _ in range(2 if stereo else 1):
        if flags & 8:
            values = []
            while len(values) < count:
                size, = struct.unpack_from('<H', data, at)
                part = min(count - len(values), 0x4000 if wide else 0x8000)
                values += _unpack_block(data[at + 2:at + 2 + size], part, wide, bool(convert & 4))
                at += 2 + size
        else:
            size = count * (2 if wide else 1)
            raw = data[at:at + size]
            if len(raw) < size:
                raise MusicError('a sample is cut off')
            values = struct.unpack('<%d%s' % (count, 'h' if wide else 'b'), raw)
            if not convert & 1:
                turn = 0x8000 if wide else 0x80
                values = [v + turn if v < 0 else v - turn for v in values]
            at += size
        sides.append(values if wide else [v * 256 for v in values])
    return array.array('h', sides[0] if not stereo else [(a + b) // 2 for a, b in zip(*sides)])


def _read_it_sample(data, at):
    s = ItSample()
    if data[at:at + 4] != b'IMPS':
        return s
    s.gain, flags, s.volume = data[at + 17:at + 20]
    s.name, convert, pan = _text(data[at + 20:at + 46]), data[at + 46], data[at + 47]
    count, first, end, s.rate, first2, end2, where = struct.unpack_from('<7I', data, at + 48)
    s.pan, s.vibrato = pan & 127 if pan & 128 else None, bool(data[at + 77])
    if not flags & 1 or not count:
        return s
    if convert == 255:
        raise MusicError('sample "%s" is packed in a way that only ModPlug Tracker had. Save the module again with OpenMPT' % s.name)
    s.pcm = _it_pcm(data, where, count, flags, convert)
    if flags & 16 and first < min(end, count):
        s.loop = first, min(end, count), bool(flags & 64)
    if flags & 32 and first2 < min(end2, count):
        s.sustain = first2, min(end2, count), bool(flags & 128)
    return s


def _read_it_instrument(data, at, old):
    i = ItInstrument()
    if data[at:at + 4] != b'IMPI':
        i.keys = [(n, 0) for n in range(120)]
        return i
    i.name = _text(data[at + 32:at + 58])
    keys = data[at + 64:at + 304]
    i.keys = list(zip(keys[::2], keys[1::2]))
    if old:         # before version 2.00
        flags, first, end, sus1, sus2 = data[at + 17:at + 22]
        i.fadeout, i.nna = struct.unpack_from('<H', data, at + 24)[0] * 2, data[at + 26]
        i.dct = 1 if data[at + 27] else 0
        nodes = [(data[at + 504 + k * 2], data[at + 505 + k * 2]) for k in range(25)]
        nodes = [n for n in nodes if n[0] != 255]
    else:
        i.nna, i.dct, i.dca = data[at + 17:at + 20]
        i.fadeout, _, _, i.gain, pan = struct.unpack_from('<HbBBB', data, at + 20)
        i.pan = None if pan & 128 else pan
        flags, count, first, end, sus1, sus2 = data[at + 304:at + 310]
        nodes = [struct.unpack_from('<bH', data, at + 310 + k * 3) for k in range(min(count, 25))]
        nodes = [(tick, value) for value, tick in nodes]
        i.more = tuple(what for what, on in (('panning envelopes', data[at + 386] & 1), ('pitch envelopes', data[at + 468] & 1),
                                             ('filters', data[at + 58] & 128 and data[at + 58] & 127 < 127)) if on)
    if flags & 1 and nodes:
        def span(on, a, b):
            return (nodes[a][0], nodes[b][0]) if on and a <= b < len(nodes) else None
        i.envelope = nodes, span(flags & 2, first, end), span(flags & 4, sus1, sus2)
    return i


def _read_it_pattern(data, at):
    size, count = struct.unpack_from('<HH', data, at)
    at, rows, last, masks = at + 8, [], {}, {}
    for _ in range(count):
        row = {}
        while data[at]:
            ch, more = data[at] - 1 & 63, data[at] & 128
            at += 1
            if more:
                masks[ch] = data[at]
                at += 1
            mask, was = masks.get(ch, 0), last.setdefault(ch, [None, None, None, (None, 0)])
            now = [None, None, None, (None, 0)]
            for k in range(4):
                if mask & 1 << k:
                    was[k] = (data[at], data[at + 1]) if k == 3 else data[at]
                    at += 2 if k == 3 else 1
                if mask & 17 << k:
                    now[k] = was[k]
            row[ch] = (now[0], now[1], now[2], now[3][0] or None, now[3][1])
        at += 1
        rows.append(row)
    return rows


def read_it(data):
    if data[:4] != b'IMPM':
        raise MusicError('this is no Impulse Tracker module. Open the file in OpenMPT and save it as "Impulse Tracker (.it)"')
    try:
        m = ItModule()
        m.name = _text(data[4:30])
        norders, nins, nsamples, npatterns, _, version, flags, _ = struct.unpack_from('<8H', data, 32)
        m.gain, m.mix, m.speed, m.tempo = data[48:52]
        m.linear, m.old_effects, m.own_glide = bool(flags & 8), bool(flags & 16), bool(flags & 32)
        for ch in range(64):
            pan, m.volume[ch] = data[64 + ch], data[128 + ch]
            m.muted[ch] = bool(pan & 128)
            m.pan[ch] = pan & 127 if pan & 127 <= 64 else 32
        m.orders, at = list(data[192:192 + norders]), 192 + norders
        where = struct.unpack_from('<%dI' % (nins + nsamples + npatterns), data, at)
        if flags & 4:
            m.instruments = [_read_it_instrument(data, w, version < 0x200) for w in where[:nins]]
        m.samples = [_read_it_sample(data, w) for w in where[nins:nins + nsamples]]
        m.patterns = [_read_it_pattern(data, w) if w else [{}] * 64 for w in where[nins + nsamples:]]
        return m
    except (struct.error, IndexError):
        raise MusicError('the module is damaged or cut off') from None


def write_it(m):
    """A module without instruments.  The samples are not compressed."""
    head = b'IMPM' + m.name.encode('cp437', 'replace')[:25].ljust(26, b'\0') + struct.pack(
        '<BB8H', 4, 16, len(m.orders) + 1, 0, len(m.samples), len(m.patterns), 0x0214, 0x0214, 1 | 8, 0)
    head += bytes((m.gain, m.mix, m.speed, m.tempo, 128, 0)) + bytes(10) + bytes(m.pan) + bytes(m.volume)
    head += bytes(m.orders) + b'\xff'
    at = len(head) + 4 * (len(m.samples) + len(m.patterns))
    where, parts, data_at = [], [], at + 80 * len(m.samples)
    patterns = [_write_it_pattern(rows) for rows in m.patterns]
    data_at += sum(map(len, patterns))
    for s in m.samples:
        where.append(at + sum(map(len, parts)))
        raw = array.array('h', s.pcm or ())
        if sys.byteorder == 'big':
            raw.byteswap()
        first, end = s.loop[:2] if s.loop else (0, 0)
        parts.append(b'IMPS' + bytes(13) + bytes((s.gain, (3 if raw else 0) | (16 if s.loop else 0), s.volume)) +
                     s.name.encode('cp437', 'replace')[:25].ljust(26, b'\0') + bytes((1, 32)) +
                     struct.pack('<7I', len(raw), first, end, s.rate, 0, 0, data_at) + bytes(4))
        s.raw = raw.tobytes()
        data_at += len(s.raw)
    for p in patterns:
        where.append(at + sum(map(len, parts)))
        parts.append(p)
    return head + struct.pack('<%dI' % len(where), *where) + b''.join(parts) + b''.join(s.raw for s in m.samples)


def _write_it_pattern(rows):
    out = bytearray()
    for row in rows:
        for ch in sorted(row):
            note, ins, vol, fx, val = row[ch]
            mask = sum(1 << k for k, v in enumerate((note, ins, vol, fx)) if v is not None)
            if not mask:
                continue
            out += bytes((ch + 1 | 128, mask))
            out += bytes(v for v in (note, ins, vol) if v is not None)
            if fx is not None:
                out += bytes((fx, val))
        out.append(0)
    return struct.pack('<HHI', len(out), len(rows), 0) + bytes(out)
