# -*- coding: utf-8 -*-
"""Tell that a JPEG tile is the same as a known blank one from its size, its start and its end.

A large ortho can hold 700,000 blank tiles of 16 to 50 KB, stored in full. Reading them all to compare them took 49
minutes over a network. The few bytes at both ends are enough, for this reason:

- In a blank tile every block after the first ones has the two shortest codes there are: "same brightness as the block
  before" and "nothing else in this block". Any other content takes more bits.
- A tile of the same size can therefore only have a few bits more, hidden in the last byte, which is filled up with ones.
- Then its last code would lie where the blank tile has those ones. No JPEG code consists of ones only, so the end differs.

So: same size, same start (headers, tables, first blocks) and same end means the same bytes. ``ends`` checks that a blank
tile is of that kind, and returns None when it is not; then the tiles have to be compared in full."""
import struct


def _segments(data):
    """(marker, content, position after it) of the segments up to and including the start of scan."""
    at = 2
    while at + 4 <= len(data):
        if data[at] != 0xFF:
            raise ValueError('not a marker')
        marker, size = data[at + 1], struct.unpack_from('>H', data, at + 2)[0]
        yield marker, data[at + 4:at + 2 + size], at + 2 + size
        if marker == 0xDA:
            return
        at += 2 + size


def _code_lengths(content, tables):
    """Add the Huffman tables of one DHT segment to ``tables``: {(class, id): {symbol: bits}}."""
    at = 0
    while at < len(content):
        counts, symbols, bits = content[at + 1:at + 17], at + 17, {}
        for length, n in enumerate(counts, 1):
            for symbol in content[symbols:symbols + n]:
                bits[symbol] = length
            symbols += n
        tables[(content[at] >> 4, content[at] & 15)] = bits
        at = symbols


def ends(blank, shared=b''):
    """(bytes at the start, bytes at the end) that identify the tile ``blank`` among tiles of the same size, or None.
    ``shared``: the tables that all tiles of the file have in common (the JPEGTables tag)."""
    try:
        tables, frame, scan, start = {}, None, None, 0
        if blank[:2] != b'\xff\xd8' or blank[-2:] != b'\xff\xd9':
            return None
        for data in (shared, blank):
            if data:
                for marker, content, after in _segments(data[:-2] if data is shared else data):
                    if marker == 0xC4:
                        _code_lengths(content, tables)
                    elif marker in (0xC0, 0xC1):                        # sequential, Huffman
                        frame = content
                    elif 0xC2 <= marker <= 0xCF and marker != 0xC8 or marker == 0xDD:
                        return None                                     # progressive, arithmetic, restart markers
                    elif marker == 0xDA:
                        scan, start = content, after
        height, width, parts = struct.unpack_from('>xHHB', frame)
        if scan is None or scan[0] != parts:
            return None                                                 # one scan per colour
        shape = {frame[6 + 3 * i]: (frame[7 + 3 * i] >> 4, frame[7 + 3 * i] & 15) for i in range(parts)}
        across, down = (max(s[i] for s in shape.values()) for i in (0, 1))
        units = -(-width // (8 * across)) * -(-height // (8 * down))
        if parts == 1:
            shape, units = {next(iter(shape)): (1, 1)}, -(-width // 8) * -(-height // 8)
        least = 0                                                       # bits of one unit without content
        for i in range(parts):
            which, ids = scan[1 + 2 * i], scan[2 + 2 * i]
            same, nothing = tables[(0, ids >> 4)], tables[(1, ids & 15)]
            # a step in brightness takes as many bits more as its size; a block with values in it needs its end as well,
            # or at least four codes when they reach its last place
            if any(bits + symbol <= same[0] for symbol, bits in same.items() if symbol):
                return None
            others = [bits for symbol, bits in nothing.items() if symbol]
            if others and nothing[0] >= 3 * min(others) + 2:
                return None
            least += shape[which][0] * shape[which][1] * (same[0] + nothing[0])
        coded = blank[start:-2]
        if b'\xff' in coded[64:-1]:
            return None                                                 # stuffed bytes would upset the count
        # the first unit sets the brightness, with at most 27 bits a block; all others must be at the minimum
        extra = len(coded) * 8 - units * least
        blocks = sum(a * b for a, b in shape.values())
        if units < 256 or not 0 <= extra <= blocks * 27 + 7 + 8 * coded.count(b'\xff\x00'):
            return None
        head = start + blocks * 8 + 64
        # exactly how many bits the first unit takes is not known here, so "all others at the minimum" is checked on the
        # bytes: they repeat with the length of a unit
        body = coded[blocks * 8 + 64:-8]
        period = least if least % 8 == 0 else least * 8                 # in bits; whole bytes after it
        period //= 8
        if len(body) < 4 * period or body[period:] != body[:-period]:
            return None
        rest = bytes(body[-period:][i % period] for i in range(8))      # how it goes on to the end, then ones to fill up
        if coded[-8:-1] != rest[:-1] or coded[-1] not in {rest[-1] | (1 << p) - 1 for p in range(8)}:
            return None
        return (head, 16) if len(blank) > 2 * (head + 16) else None
    except (IndexError, KeyError, TypeError, StopIteration, ValueError, struct.error):
        return None
