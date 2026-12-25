# -*- coding: utf-8 -*-
"""Write a COG of a large image that is mostly empty, on all processor cores.

GDAL's COG driver passes every tile through one core, about 1.6 ms each. A corridor of 438,439 x 1,539,317 px has 3.4
million tiles, 97 % of them empty: more than an hour, on any number of cores. Here GDAL still encodes every tile that
holds image, but several blocks of tiles at a time, each into a small COG in memory. The empty tile is encoded once.
This module then puts the tiles together:

    header and tags   from a small COG that GDAL writes with the same options (the template)
    tiles             the bytes GDAL encoded, in the order and with the markers of its COG driver

So the file is the one the COG driver writes, byte for byte (tests/test_image_parts.py compares them). Whatever does
not fit raises NotPossible, and the COG driver writes the file instead.

Runs inside the GDAL engine subprocess; ``gdal`` is injected by ``rasteropt.worker``."""
import os
import struct
import threading
import uuid
import xml.etree.ElementTree as ET
from array import array
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from . import pyramid, verify
from .image_clip import out_of_memory, own_core

gdal = None             # injected by rasteropt.worker inside the engine subprocess

SIDE = pyramid.WINDOW   # px: one task encodes a square of this size
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
WIDTH, HEIGHT, OFFSETS, COUNTS, SUBFILE = 256, 257, 324, 325, 254
OVERVIEW, MASK = 1, 4   # bits of the subfile tag


class NotPossible(Exception):
    """The COG driver has to write this file; the message says why."""


# ── reading what GDAL wrote ───────────────────────────────────────────────────
def _read(path):
    fh = gdal.VSIFOpenL(path, 'rb')
    if fh is None:
        raise NotPossible('a part cannot be read back')
    try:
        gdal.VSIFSeekL(fh, 0, 2)
        size = gdal.VSIFTellL(fh)
        gdal.VSIFSeekL(fh, 0, 0)
        return bytes(gdal.VSIFReadL(1, size, fh))
    finally:
        gdal.VSIFCloseL(fh)


def _directories(data):
    """The image directories of a BigTIFF in ``data``: [(offset, {tag: (entry offset, type, count, value offset)})]."""
    if data[:4] != b'II\x2b\x00':
        raise NotPossible('not a little-endian BigTIFF')
    out, at = [], struct.unpack_from('<Q', data, 8)[0]
    while at:
        n, tags = struct.unpack_from('<Q', data, at)[0], {}
        for i in range(n):
            entry = at + 8 + 20 * i
            tag, kind, count = struct.unpack_from('<HHQ', data, entry)
            far = SIZES[kind] * count > 8
            tags[tag] = (entry, kind, count, struct.unpack_from('<Q', data, entry + 12)[0] if far else entry + 12)
        out.append((at, tags))
        at = struct.unpack_from('<Q', data, at + 8 + 20 * n)[0]
    return out


def _numbers(data, tag):
    _entry, kind, count, at = tag
    return struct.unpack_from('<{}{}'.format(count, {3: 'H', 4: 'I', 16: 'Q'}[kind]), data, at)


def _role(data, tags):
    return _numbers(data, tags[SUBFILE])[0] if SUBFILE in tags else 0


def _tiles(data):
    """Tiles of a small COG without overviews, each with its markers, and with its mask tile when there is one."""
    layers = []
    for _at, tags in _directories(data):
        layers.append(list(zip(_numbers(data, tags[OFFSETS]), _numbers(data, tags[COUNTS]))))
    out = []
    for places in zip(*layers):
        piece, spots, at = [], [], 0
        for offset, size in places:
            if not offset or struct.unpack_from('<I', data, offset - 4)[0] != size:
                raise NotPossible('the tiles do not have the markers of a COG')
            piece.append(data[offset - 4:offset + size + 4])
            spots += [at + 4, size]
            at += size + 8
        out.append((b''.join(piece), spots))
    return out


# ── the pieces ────────────────────────────────────────────────────────────────
class _Encoder:
    """Has GDAL encode squares of one image, full size or a level, with the alpha band last, or of a DEM with ``nodata``.
    ``exact``: decode each square again and raise verify.NoDataChanged when lossy LERC moved a NoData pixel."""

    def __init__(self, bands, dtype, as_mask, colors, options, nodata=None, exact=False):
        self.bands, self.dtype, self.as_mask, self.colors, self.nodata = bands, dtype, as_mask, colors, nodata
        self.exact = exact and nodata is not None
        self.options = [o for o in options if o.split('=')[0] not in ('OVERVIEWS', 'BIGTIFF', 'NUM_THREADS', 'SPARSE_OK')]
        self.options += ['OVERVIEWS=NONE', 'BIGTIFF=YES', 'NUM_THREADS=1']
        self.local, self.opened, self.lock = threading.local(), [], threading.Lock()

    def close(self):
        self.opened.clear()
        self.local = threading.local()

    def _open(self, name):
        if getattr(self.local, 'name', None) != name:
            self.local.name, self.local.ds = name, gdal.Open(name)
            with self.lock:                                             # closed together, not in the threads
                self.opened.append(self.local.ds)
        return self.local.ds

    def square(self, name, x, y, w, h):
        return self.encode(self._open(name) if name is not None else None, x, y, w, h)

    def encode(self, ds, x, y, w, h, into=None):
        """A small COG with a window of ``ds`` (None: empty), shrunk to ``into`` = (width, height) when given."""
        shown, (across, down) = self.bands - 1 if self.as_mask else self.bands, into or (w, h)
        shrink = dict(buf_xsize=across, buf_ysize=down, resample_alg=gdal.GRIORA_Average) if into else {}
        mem = gdal.GetDriverByName('MEM').Create('', across, down, shown, self.dtype)
        for i in range(shown):
            mem.GetRasterBand(i + 1).SetColorInterpretation(self.colors[i])
        if self.nodata is not None:
            mem.GetRasterBand(1).SetNoDataValue(self.nodata)
            if ds is None:
                mem.GetRasterBand(1).Fill(self.nodata)
        if ds is not None:
            mem.WriteRaster(0, 0, across, down, ds.ReadRaster(x, y, w, h, band_list=list(range(1, shown + 1)), **shrink))
        if self.as_mask:
            mem.CreateMaskBand(gdal.GMF_PER_DATASET)
            if ds is not None:
                mem.GetRasterBand(1).GetMaskBand().WriteRaster(
                    0, 0, across, down, ds.GetRasterBand(self.bands).ReadRaster(x, y, w, h, **shrink))
        path = '/vsimem/ro_square_{}.tif'.format(uuid.uuid4().hex)
        try:
            if gdal.GetDriverByName('COG').CreateCopy(path, mem, options=self.options) is None:
                raise NotPossible('GDAL could not encode a part')
            if self.exact:
                self._compare(mem, path)
            return _read(path)
        finally:
            gdal.Unlink(path)


    def _compare(self, mem, path):
        import numpy as np
        kind = pyramid.NUMPY[self.dtype]
        nodata = np.array([self.nodata]).astype(kind)[0]                # as stored: 9999.1 is 9999.0996 in the pixels
        before, after = (np.frombuffer(ds.ReadRaster(), kind) == nodata for ds in (mem, gdal.Open(path)))
        if not np.array_equal(before, after):
            raise verify.NoDataChanged('NoData pixels no longer hold {:g}'.format(self.nodata))


class Ready:
    """The finished tiles of the full size, kept in the file ``path`` until the COG is written.

    The overviews and the full size are made of the same pixels. Read for each of them, a source on a network drive goes
    through the network twice: 62 s instead of 42 s in a test at 30 MB/s. So the squares are encoded from what
    pyramid.build() has just read for the first level, and write() only puts them in place. A square that is not here
    (nothing obliges take() to succeed) is encoded there as before, from the source."""

    def __init__(self, path, xml, bands, dtype_name, as_mask, rects, blocksize, options, nodata=None, exact=False):
        full = gdal.Open(xml)
        self.size = full.RasterXSize, full.RasterYSize
        colors = [full.GetRasterBand(i).GetColorInterpretation() for i in range(1, bands + 1)]
        self.path, self.side, self.problem, self.moved = path, max(SIDE, blocksize), None, None
        self.squares, self.index, self.end = _squares(rects, self.side), {}, 0
        self.encoder = _Encoder(bands, gdal.GetDataTypeByName(dtype_name), as_mask, colors, options, nodata, exact)
        self.fits = xml, as_mask, blocksize, self.encoder.options
        self.lock, self.file = threading.Lock(), open(path, 'wb', buffering=4 << 20)

    def take(self, mem, left, top, window):
        """Encode the squares under a window of the first level; ``mem`` holds their pixels from (left, top) on."""
        per, side = 2 * pyramid.WINDOW // self.side, self.side
        for spot in [(window[0] * per + i, window[1] * per + j) for j in range(per) for i in range(per)]:
            x, y = spot[0] * side, spot[1] * side
            w, h = min(side, self.size[0] - x), min(side, self.size[1] - y)
            if (self.problem or spot not in self.squares or w <= 0 or h <= 0 or x < left or y < top or
                    x + w > left + mem.RasterXSize or y + h > top + mem.RasterYSize):
                continue
            try:
                tiles = _tiles(self.encoder.encode(mem, x - left, y - top, w, h))
                sizes = array('Q', [size for _piece, spots in tiles for size in spots[1::2]])
                with self.lock:
                    if not self.problem:
                        self.file.write(b''.join(piece for piece, _spots in tiles))
                        self.index[spot] = self.end, len(sizes) // len(tiles), sizes
                        self.end += sum(sizes) + 8 * len(sizes)
            except verify.NoDataChanged as exc:
                self.problem = self.moved = exc
            except Exception as exc:                                    # e.g. the drive is full: go on without
                self.problem = str(exc) or type(exc).__name__

    def done(self):
        """No more tiles are coming. No file stays open, so that it can be deleted at any time."""
        self.encoder.close()
        try:
            self.file.close()
        except OSError as exc:
            self.problem = str(exc)
        if self.problem:
            self.index.clear()
            self.remove()

    def open(self):
        self.file = open(self.path, 'rb', buffering=0)

    def get(self, spot):
        """The tiles of a square as _tiles() returned them."""
        start, layers, sizes = self.index[spot]
        with self.lock:
            self.file.seek(start)
            data = self.file.read(sum(sizes) + 8 * len(sizes))
        if len(data) != sum(sizes) + 8 * len(sizes):
            raise OSError('the tiles kept aside cannot be read back')
        out, at = [], 0
        for i in range(0, len(sizes), layers):
            begin, spots = at, []
            for size in sizes[i:i + layers]:
                if struct.unpack_from('<I', data, at)[0] != size:       # each tile starts with its size
                    raise OSError('the tiles kept aside cannot be read back')
                spots += [at - begin + 4, size]
                at += size + 8
            out.append((data[begin:at], spots))
        return out

    def remove(self):
        self.file.close()
        try:
            os.remove(self.path)
        except OSError:
            pass


def _squares(rects, side):
    """The squares of the full size that ``rects`` touch."""
    return {(x, y) for x0, y0, x1, y1 in rects for y in range(y0 // side, -(-y1 // side))
            for x in range(x0 // side, -(-x1 // side))}


def _in_order(pool, work, items, ahead, cancelled):
    """Results of ``work(item)`` in the order of ``items``, ``ahead`` of them started early. One that finds no memory is
    done again on its own, as in image_clip.several()."""
    items, waiting = iter(items), deque()
    while True:
        while len(waiting) < ahead and not cancelled():
            item = next(items, None)
            if item is None:
                break
            waiting.append((item, pool.submit(work, item)))
        if not waiting:
            return
        item, job = waiting.popleft()
        exc = job.exception()
        if exc is not None and out_of_memory(exc):
            for _item, other in waiting:
                other.exception()                                       # waits for it
            ahead, job = max(1, ahead // 2), pool.submit(work, item)
        yield item, job.result()


def _template(xml, bands, dtype_name, as_mask, blocksize, options, folder):
    """A small COG with the header and tags of the large one."""
    root, side = ET.fromstring(xml), blocksize * 2
    root.set('rasterXSize', str(side))
    root.set('rasterYSize', str(side))
    for band in list(root.iter('VRTRasterBand')):
        for tag in ('SimpleSource', 'ComplexSource'):
            for el in band.findall(tag):
                band.remove(el)
    sizes, files = pyramid.level_sizes(side, side, blocksize), []
    helpers, path = [], folder + '/template.tif'
    try:
        for i, (w, h) in enumerate(sizes):
            files.append('{}/small{}.tif'.format(folder, i))
            gdal.GetDriverByName('GTiff').Create(files[-1], w, h, bands, gdal.GetDataTypeByName(dtype_name))
        small, helpers = pyramid.attach(ET.tostring(root, encoding='unicode'), files, sizes, bands, dtype_name, as_mask,
                                        folder + '/small')
        options = [o for o in options if o.split('=')[0] not in ('BIGTIFF', 'NUM_THREADS', 'SPARSE_OK')]
        if gdal.GetDriverByName('COG').CreateCopy(path, gdal.Open(small), options=options + ['BIGTIFF=YES']) is None:
            raise NotPossible('GDAL could not write the template')
        return _read(path)
    finally:
        for name in files + list(helpers) + [path]:
            gdal.Unlink(name)


class _Layout:
    """Header and directories of the large file, made from those of the template."""

    def __init__(self, data, sizes, blocksize):
        found, dirs = {}, _directories(data)
        for i, (at, tags) in enumerate(dirs):
            found.setdefault(_role(data, tags), (at, tags))
        order = [0] + ([MASK] if MASK in found else [])
        kinds = sorted(set(found) - {OVERVIEW, OVERVIEW | MASK})
        if kinds != sorted(order) or [_role(data, tags) for _at, tags in dirs][:len(order)] != order:
            raise NotPossible('the file has an unusual layout')
        wanted = [(role, 0) for role in order]
        for role in (OVERVIEW, OVERVIEW | MASK):
            if (role in found) != (role == OVERVIEW or MASK in found):
                raise NotPossible('the file has an unusual layout')
            if role in found:
                wanted += [(role, k) for k in range(1, len(sizes))]
        starts = sorted([at for at, _tags in dirs] + [min(t[3] for _at, tags in dirs for k, t in tags.items()
                                                          if k == OFFSETS and t[2] > 1)])
        self.grid = [(-(-w // blocksize), -(-h // blocksize)) for w, h in sizes]
        self.masked, self.head = MASK in found, bytearray(data[:starts[0]])
        blocks, at = [], starts[0]
        for role, k in wanted:
            begin, tags = found[role]
            end = min(s for s in starts if s > begin)
            blocks.append((role, k, at, begin, tags, bytearray(data[begin:end])))
            at += end - begin
        # the tables of tile offsets and sizes follow the directories: for each size the image, then its mask
        self.tables = {}
        for k in range(len(sizes)):
            n = self.grid[k][0] * self.grid[k][1]
            for masked in ((0, MASK) if self.masked else (0,)):
                offsets = at if n > 1 else None
                at += 8 * n if n > 1 else 0
                counts = at if n > 2 else None
                at += 4 * n if n > 2 else 0
                self.tables[(k, masked)] = [n, offsets, counts, None, None]
        self.start = at
        for i, (role, k, new, old, tags, block) in enumerate(blocks):
            for tag, (entry, kind, count, value) in tags.items():
                if tag not in (OFFSETS, COUNTS) and SIZES[kind] * count > 8:
                    struct.pack_into('<Q', block, entry - old + 12, value - old + new)
            for tag, number in ((WIDTH, sizes[k][0]), (HEIGHT, sizes[k][1])):
                struct.pack_into('<HQQ', block, tags[tag][0] - old + 2, 3 if number < 65536 else 4, 1, number)
            table = self.tables[(k, role & MASK)]
            table[3], table[4] = new + tags[OFFSETS][0] - old, new + tags[COUNTS][0] - old
            n, offsets, counts = table[:3]
            struct.pack_into('<HQQ', block, tags[OFFSETS][0] - old + 2, 16, n, offsets or 0)
            struct.pack_into('<HQQ', block, tags[COUNTS][0] - old + 2, 4 if n > 1 else 16, n, counts or 0)
            last = i == len(blocks) - 1
            struct.pack_into('<Q', block, 8 + 20 * len(tags), 0 if last else blocks[i + 1][2])
            self.head += block

    def save(self, fh, k, masked, offsets, counts):
        n, at_offsets, at_counts, in_offsets, in_counts = self.tables[(k, masked)]
        fh.seek(at_offsets if at_offsets is not None else in_offsets + 12)
        fh.write(offsets.astype('<u8').tobytes())
        fh.seek(at_counts if at_counts is not None else in_counts + 12)
        fh.write(counts.astype('<u8' if n == 1 else '<u4').tobytes())


def write(path, xml, files, bands, dtype_name, as_mask, rects, blocksize, options, threads=None, sparse=False,
          cancelled=lambda: False, progress=lambda part: None, ready=None, nodata=None, exact=False):
    """Write the VRT ``xml`` (full size, alpha band last, or a DEM with ``nodata``) with its levels ``files`` to the COG
    ``path``. ``rects``: the parts of it that hold image, ``ready``: its tiles that are already there (Ready), ``exact``:
    as in _Encoder. Returns facts for the log, or None after a cancel."""
    try:
        import numpy as np
    except ImportError:
        raise NotPossible('numpy is missing')
    if SIDE % blocksize and blocksize % SIDE:
        raise NotPossible('tiles of {} px'.format(blocksize))
    if any(o.upper() == 'BIGTIFF=NO' for o in options):
        raise NotPossible('BigTIFF is switched off')
    threads, side = max(1, threads or os.cpu_count() or 1), max(SIDE, blocksize)
    per = side // blocksize                                             # tiles along one side of a square
    full = gdal.Open(xml)
    width, height = full.RasterXSize, full.RasterYSize
    sizes, sources = [(width, height)] + pyramid.level_sizes(width, height, blocksize), [xml] + list(files)
    if len(sizes) != len(sources) or len(sizes) < 2:
        raise NotPossible('the levels do not fit the image')
    colors = [full.GetRasterBand(i).GetColorInterpretation() for i in range(1, bands + 1)]
    full = None

    folder = '/vsimem/ro_cog_{}'.format(uuid.uuid4().hex)
    template = _template(xml, bands, dtype_name, as_mask, blocksize, options, folder)
    layout = _Layout(template, sizes, blocksize)
    encoder = _Encoder(bands, gdal.GetDataTypeByName(dtype_name), as_mask, colors, options, nodata, exact)
    small = encoder.square(None, 0, 0, blocksize, blocksize)
    blank, blank_spots = _tiles(small)[0]
    tables = lambda data: [bytes(data[t[347][3]:t[347][3] + t[347][2]]) for _at, t in _directories(data) if 347 in t]
    if set(tables(template)) != set(tables(small)) or len(blank_spots) != (4 if layout.masked else 2):
        raise NotPossible('the parts do not fit together')              # e.g. other JPEG tables
    if ready and ready.fits != (xml, as_mask, blocksize, encoder.options):
        ready = None
    have = ready.index if ready else {}

    # ── which squares hold image, for every size ──
    squares = [_squares(rects, side)] + [set() for _ in sizes[1:]]
    windows = pyramid._windows(rects, pyramid.WINDOW)
    for k in range(1, len(sizes)):
        ratio = side // pyramid.WINDOW
        squares[k] = {(x // ratio, y // ratio) for x, y in windows
                      if x * pyramid.WINDOW < sizes[k][0] and y * pyramid.WINDOW < sizes[k][1]}
        windows = {(x // 2, y // 2) for x, y in windows}
    total, done, kept, used = sum(len(s) for s in squares), 0, 0, []

    def empties(w, h):
        """Empty tiles of a size, {(on the right edge, on the lower edge): (bytes, places)}. The part of a tile that lies
        outside is 0, which is not empty in a DEM."""
        right, low = w % blocksize or blocksize, h % blocksize or blocksize
        if nodata is None:
            return dict.fromkeys(((0, 0), (0, 1), (1, 0), (1, 1)), (blank, blank_spots))
        return {(i, j): _tiles(encoder.square(None, 0, 0, (blocksize, right)[i], (blocksize, low)[j]))[0] for i in (0, 1) for j in (0, 1)}

    with open(path, 'wb', buffering=8 << 20) as out, ThreadPoolExecutor(threads, initializer=own_core) as pool:
        out.write(layout.head)
        out.write(bytes(layout.start - len(layout.head)))
        at = layout.start
        if have:
            ready.open()
        try:
            for k in reversed(range(len(sizes))):                       # the smallest size comes first
                (w, h), (across, down) = sizes[k], layout.grid[k]
                spots, nothing = np.zeros((down, across, len(blank_spots)), dtype=np.uint64), empties(w, h)
                runs = {key: piece * 256 for key, (piece, _numbers) in nothing.items()}
                left_out = {piece for piece, _numbers in nothing.values()} if sparse else ()

                def fill(row, a, b):
                    """Empty tiles a to b of a row."""
                    nonlocal at
                    if b <= a or sparse:
                        return
                    low, last = int(row == down - 1), min(b, across - 1)
                    for first, end, key in ((a, last, (0, low)), (max(a, last), b, (1, low))):
                        (piece, numbers), n = nothing[key], end - first
                        if n > 0:
                            for i, number in enumerate(numbers):
                                spots[row, first:end, i] = (at + number + np.arange(n, dtype=np.uint64) * len(piece)
                                                            if i % 2 == 0 else number)
                            for _ in range(n // 256):
                                out.write(runs[key])
                            out.write(piece * (n % 256))
                            at += n * len(piece)

                def rows(y, found):
                    """The rows of tiles of one row of squares, in the order of the file."""
                    nonlocal at, kept
                    for r in range(per):
                        row = y * per + r
                        if row >= down:
                            return
                        col = 0
                        for x, tiles, n in found:
                            fill(row, col, x * per)
                            for c in range(n):
                                piece, numbers = tiles[r * n + c]
                                if piece in left_out:
                                    continue
                                out.write(piece)
                                for i, number in enumerate(numbers):
                                    spots[row, x * per + c, i] = at + number if i % 2 == 0 else number
                                at += len(piece)
                                kept += 1
                            col = x * per + n
                        fill(row, col, across)

                def encode(spot, k=k, w=w, h=h):
                    if k == 0 and spot in have:
                        try:
                            tiles = ready.get(spot)
                            used.append(spot)
                            return tiles
                        except (OSError, struct.error):                 # then from the source
                            pass
                    x, y = spot[0] * side, spot[1] * side
                    return _tiles(encoder.square(sources[k], x, y, min(side, w - x), min(side, h - y)))

                line, found = 0, []
                todo = sorted(squares[k], key=lambda s: (s[1], s[0]))
                for (x, y), tiles in _in_order(pool, encode, todo, threads * 3, cancelled):
                    if cancelled():
                        continue
                    while line < y:
                        rows(line, found)
                        line, found = line + 1, []
                    found.append((x, tiles, min(per, across - x * per)))
                    done += 1
                    progress(done / float(max(1, total)))
                if cancelled():
                    return None
                while line * per < down:
                    rows(line, found)
                    line, found = line + 1, []
                here = out.tell()
                for i, masked in enumerate((0, MASK) if layout.masked else (0,)):
                    layout.save(out, k, masked, spots[:, :, 2 * i].ravel(), spots[:, :, 2 * i + 1].ravel())
                out.seek(here)
        finally:
            encoder.close()
            if have:
                ready.file.close()
    tiles = sum(a * b for a, b in layout.grid)
    return dict(tiles=tiles, encoded=kept, blank=len(blank), empty=tiles - kept, squares=len(squares[0]),
                again=len(squares[0]) - len(used) if have else 0)
