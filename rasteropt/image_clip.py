# -*- coding: utf-8 -*-
"""Clip an image with transparency, or a large DEM, without copying it, and leave its empty tiles out.

A warp writes the whole clipped image to a temporary file first, inside, outside and all: 30 minutes for a
153,218 x 173,095 px orthomosaic, and about 19 hours for a 748-gigapixel one. Only the pixels next to the clip
line need new values. So the image is cut into windows, and a virtual raster (VRT) puts them together:

    inside the polygons    read straight from the source
    outside                in no source at all, so transparent and never read
    on the clip line       rewritten into a small, sparse temporary file

The same goes for tiles that are fully transparent in the source, with or without a clip: a long corridor in one
orthomosaic can be 95 % empty. ``Filled`` finds them from the tile sizes in the file, without decoding.

The same pixels stay as with a warp on the source's own grid: a pixel is kept when its centre is inside.

A DEM (``heights``) goes the same way with its NoData value in the place of transparency: outside the polygons the
virtual raster has no source, which reads as NoData.

Runs inside the GDAL engine subprocess; ``gdal`` is injected by ``rasteropt.worker``."""
import os
import struct
import threading
import time
import uuid
import xml.etree.ElementTree as ET  # nosec B405 - parses only VRT text that GDAL or this module wrote
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import jpeg_blank, verify

gdal = None             # injected by rasteropt.worker inside the engine subprocess

WINDOW = 1024           # px: windows on the clip line are this size
ROOT = 64               # the search starts with squares of ROOT x WINDOW px and splits the ones that are crossed
FLAT = 64               # with more parts than this, each such square becomes a virtual raster of its own
HEIGHTS = (2, 3, 4, 5, 6, 7, 15)        # UInt16, Int16, UInt32, Int32, Float32, Float64, Float16


def own_core():
    """For the threads of a pool: GDAL then decodes a raster in the thread that reads it, not on all cores for each."""
    if hasattr(gdal, 'SetThreadLocalConfigOption'):
        gdal.SetThreadLocalConfigOption('GDAL_NUM_THREADS', '1')


def out_of_memory(exc):
    """True for Python's own error and for what GDAL says: "cannot allocate 68161536 bytes", "bad allocation"."""
    text = str(exc).lower()
    short = isinstance(exc, MemoryError) or 'out of memory' in text or 'allocat' in text
    if short:
        exc.__traceback__ = exc.__context__ = None                      # they keep the rasters of the failed attempt in memory
    return short


class Pool(ThreadPoolExecutor):
    """Threads that decode with one core each. They start when they are needed; when the memory for another one is
    missing by then ("can't start new thread"), those that run do its work."""
    def __init__(self, threads):
        super().__init__(threads, initializer=own_core)

    def _adjust_thread_count(self):
        try:
            super()._adjust_thread_count()
        except (RuntimeError, MemoryError):
            if not self._threads:
                raise


def several(work, items, threads, cancelled=lambda: False):
    """Results of ``work(item)`` as they get ready, ``threads`` at a time. Few are held in memory; after a cancel no
    new ones start. An item that finds no memory is done again on its own when the others are through, and from then on
    half as many run at once: another program may have taken the memory that was free at the start."""
    items, running, again, most = iter(items), {}, [], threads
    with Pool(threads) as pool:
        while True:
            while len(running) < (most * 2 if most == threads else most) and not again and not cancelled():
                item = next(items, None)
                if item is None:
                    break
                running[pool.submit(work, item)] = item
            if not running:
                if not again or cancelled():
                    return
                yield pool.submit(work, again.pop()).result()           # alone; when that fails too, it is an error
                continue
            finished, _others = wait(running, return_when=FIRST_COMPLETED)
            for job in finished:
                item, exc = running.pop(job), job.exception()
                if exc is None:
                    yield job.result()
                elif out_of_memory(exc):
                    again.append(item)
                    most = max(1, min(most, len(running) + 1) // 2)
                else:
                    raise exc


class NotPossible(Exception):
    """This raster or these polygons need the warp; the message says why."""


def alpha_kind(ds):
    """Where the transparency comes from: 'band' (an alpha band), 'mask' (an internal mask) or 'solid' (none yet)."""
    if ds.GetRasterBand(ds.RasterCount).GetColorInterpretation() == gdal.GCI_AlphaBand:
        return 'band'
    flags = ds.GetRasterBand(1).GetMaskFlags()
    return 'mask' if flags & gdal.GMF_PER_DATASET and not flags & gdal.GMF_NODATA else 'solid'


def empty_pixel(nodata, dtype):
    """The bytes of a NoData pixel."""
    one = gdal.GetDriverByName('MEM').Create('', 1, 1, 1, dtype)
    one.GetRasterBand(1).Fill(nodata)
    return bytes(one.ReadRaster())


def heights(ds, nodata=None):
    """The NoData value of a DEM that can be read in parts: one band, no palette, no mask beside the NoData value. Else
    None. ``nodata``: the value to use when the DEM has none yet."""
    band = ds.GetRasterBand(1)
    if ds.RasterCount != 1 or band.DataType not in HEIGHTS or band.GetColorTable() is not None:
        return None
    own, flags = band.GetNoDataValue(), band.GetMaskFlags()
    if flags != (gdal.GMF_ALL_VALID if own is None else gdal.GMF_NODATA):
        return None
    value = nodata if own is None else own
    if value is not None and band.DataType in (2, 3, 4, 5):             # -99999 does not exist in a 16-bit raster
        one = gdal.GetDriverByName('MEM').Create('', 1, 1, 1, band.DataType)
        one.GetRasterBand(1).Fill(value)
        if struct.unpack('d', one.ReadRaster(buf_type=gdal.GDT_Float64))[0] != value:
            return None
    return value


def blocker(ds):
    """Why the image itself needs the warp, or None."""
    bands = [ds.GetRasterBand(i) for i in range(1, ds.RasterCount + 1)]
    if any(b.GetNoDataValue() is not None for b in bands):
        return 'the image has a NoData value'            # the warp makes those pixels transparent
    if len({b.DataType for b in bands}) > 1:
        return 'the bands have different data types'
    if alpha_kind(ds) != 'band' and bands[0].DataType != gdal.GDT_Byte:
        return 'a transparency band is added to a raster that is not 8-bit'
    return None


def _union(path, layer, where):
    """All clip polygons as one valid geometry, in the raster's CRS already."""
    from osgeo import ogr
    vds = gdal.OpenEx(path, gdal.OF_VECTOR)
    lyr = vds.GetLayerByName(layer) if vds is not None else None
    if lyr is None:
        raise NotPossible('the clip layer cannot be read')
    if where:
        lyr.SetAttributeFilter(where)
    whole = None
    for feat in lyr:
        g = feat.GetGeometryRef()
        if g is None or g.IsEmpty() or ogr.GT_Flatten(g.GetGeometryType()) not in (3, 6, 7, 10, 12, 15):
            continue
        g = g.GetLinearGeometry()
        g.FlattenTo2D()
        if not g.IsValid():
            raise NotPossible('a clip polygon crosses itself')
        whole = g if whole is None else whole.Union(g)
        if whole is None:
            raise NotPossible('the clip polygons cannot be combined')
    if whole is None or whole.IsEmpty():
        raise NotPossible('the clip layer holds no polygon')
    return whole


class Filled:
    """Which tiles of a tiled GeoTIFF hold image. A tile counts as empty when it is missing from the file, or when
    its bytes are the same as those of a tile that was decoded and is transparent, or NoData, all over."""

    STRETCH = 16 << 20      # bytes read at once; tiles that lie closer than GAP are read together
    GAP = 256 << 10

    def __init__(self, ds, cancelled=lambda: False, progress=lambda part: None):
        self.found, started = False, time.time()
        b1 = ds.GetRasterBand(1)
        self.bx, self.by = b1.GetBlockSize()
        self.nx, self.ny = -(-ds.RasterXSize // self.bx), -(-ds.RasterYSize // self.by)
        nodata, path = heights(ds), ds.GetDescription()
        if (nodata is None and (alpha_kind(ds) != 'band' or ds.GetMetadataItem('INTERLEAVE', 'IMAGE_STRUCTURE') != 'PIXEL')
                or ds.GetDriver().ShortName != 'GTiff' or not os.path.isfile(path) or self.nx * self.ny < 16):
            return
        sizes, flags, seen, self.read = {}, [], 0, 0
        for y in range(self.ny):
            row = bytearray(self.nx)
            for x in range(self.nx):
                size = b1.GetMetadataItem('BLOCK_SIZE_{}_{}'.format(x, y), 'TIFF')
                if size and size != '0':                                # None: a tile left out of the file
                    row[x] = 1
                    sizes.setdefault(int(size), []).append((x, y))
            flags.append(row)
            if cancelled():
                return
        shown = ds.GetRasterBand(ds.RasterCount)                        # the band that tells
        kind = gdal.GDT_Byte if nodata is None else shown.DataType
        nothing = b'\0' if nodata is None else empty_pixel(nodata, kind)
        offset = lambda x, y: int(b1.GetMetadataItem('BLOCK_OFFSET_{}_{}'.format(x, y), 'TIFF'))
        # blank tiles all have the same few sizes; a size that few tiles share is not worth a look
        for size, tiles in sorted(sizes.items(), key=lambda kv: -len(kv[1]))[:4]:
            if len(tiles) < max(16, self.nx * self.ny // 200):
                break
            for x, y in tiles[::max(1, len(tiles) // 5)]:               # one with image can have the same size
                w, h = min(self.bx, ds.RasterXSize - x * self.bx), min(self.by, ds.RasterYSize - y * self.by)
                if shown.ReadRaster(x * self.bx, y * self.by, w, h, buf_type=kind) == nothing * (w * h):
                    break
            else:
                continue
            blank = self._bytes(path, [offset(x, y)], size)[0]
            before, spots = seen, sorted((offset(*t), t) for t in tiles)
            tables = b1.GetMetadataItem('JPEGTABLES', 'TIFF') if ds.GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE') else None
            ends = jpeg_blank.ends(blank, bytes.fromhex(tables or ''))
            for (x, y), equal in self._equal(path, spots, blank, ends, cancelled, lambda n: progress((before + n) / float(self.nx * self.ny))):
                if equal:
                    flags[y][x] = 0
            seen += len(tiles)
            if cancelled():
                return
        # running totals, so that any rectangle is counted with four look-ups
        self.sums = [[0] * (self.nx + 1)]
        for row in flags:
            line, total = [0], 0
            for above, flag in zip(self.sums[-1][1:], row):
                total += flag
                line.append(above + total)
            self.sums.append(line)
        self.found = True
        self.share = self.sums[-1][-1] / float(self.nx * self.ny)
        self.seconds = time.time() - started

    def _equal(self, path, spots, blank, ends, cancelled, progress):
        """(tile, True when it has the same bytes as ``blank``) for ``spots`` (offset, tile), in the order of the file.
        By their two ends when ``ends`` allows it (jpeg_blank.py), else, or when that is faster on this drive, in full."""
        size, done = len(blank), 0
        in_full = (lambda part: self._stretches(part, size), lambda job: self._compare(path, job, blank), min(4, os.cpu_count() or 1))
        two_ends = (lambda part: [part[i:i + 256] for i in range(0, len(part), 256)], lambda job: self._compare_ends(path, job, blank, ends), 32)

        def run(way, part):
            nonlocal done
            jobs, work, threads = way
            started, out = time.time(), []
            for found, same, amount in several(work, jobs(part), threads, cancelled):
                out += [(tile, equal) for (_at, tile), equal in zip(found, same)]
                self.read += amount
                done += len(found)
                progress(done)
            return out, (time.time() - started) / max(1, len(part))

        if ends is None:
            return run(in_full, spots)[0]
        out, way = [], two_ends
        if len(spots) > 20000 and size > 4096:                          # long enough to try both
            (a, slow_ends), (b, slow_full) = run(two_ends, spots[:4096]), run(in_full, spots[4096:4608])
            out, spots, way = a + b, spots[4608:], two_ends if slow_ends <= slow_full else in_full
        out += run(way, spots)[0]
        # the rule is proven for the tables in the file; 64 tiles in full are a cheap look at whether that holds
        blanks = [tile for tile, equal in out if equal]
        place = {tile: at for at, tile in spots}
        for tile in blanks[::max(1, len(blanks) // 64)]:
            if tile in place and not cancelled() and self._bytes(path, [place[tile]], size)[0] != blank:
                return run(in_full, spots)[0]
        return out

    @staticmethod
    def _compare_ends(path, spots, blank, ends):
        head, tail = blank[:ends[0]], blank[-ends[1]:]
        size, same, amount, held, first = len(blank), [], 0, b'', 0
        with open(path, 'rb', buffering=0) as fh:                       # the end of a tile and the start of the next: one read
            for i, (at, _tile) in enumerate(spots):
                if not (first <= at and at + len(head) <= first + len(held)):
                    fh.seek(at)
                    first, held = at, fh.read(len(head))
                    amount += len(held)
                equal, end = held[at - first:at - first + len(head)] == head, at + size - len(tail)
                if equal:
                    following = spots[i + 1][0] if i + 1 < len(spots) else 0
                    stop = following + len(head) if end < following <= at + size + 4096 else at + size
                    fh.seek(end)
                    first, held = end, fh.read(stop - end)
                    amount += len(held)
                    equal = held[:len(tail)] == tail
                same.append(equal)
        return spots, same, amount

    @classmethod
    def _stretches(cls, spots, size):
        """``spots`` (offset, tile), sorted, in groups that one read covers."""
        group = []
        for spot in spots:
            if group and (spot[0] - group[-1][0] > size + cls.GAP or spot[0] + size - group[0][0] > cls.STRETCH):
                yield group
                group = []
            group.append(spot)
        if group:
            yield group

    @staticmethod
    def _compare(path, spots, blank):
        first = spots[0][0]
        with open(path, 'rb') as fh:
            fh.seek(first)
            data = fh.read(spots[-1][0] + len(blank) - first)
        return spots, [data.startswith(blank, at - first) for at, _tile in spots], len(data)

    @staticmethod
    def _bytes(path, offsets, size):
        with open(path, 'rb') as fh:
            out = []
            for at in offsets:
                fh.seek(at)
                out.append(fh.read(size))
        return out

    def count(self, x0, y0, x1, y1):
        """(tiles with image, all tiles) that the rectangle touches."""
        a, b, c, d = x0 // self.bx, y0 // self.by, -(-x1 // self.bx), -(-y1 // self.by)
        s = self.sums
        return s[d][c] - s[b][c] - s[d][a] + s[b][a], (c - a) * (d - b)


class _Grid:
    """Sorts the windows of a raster into inside, outside and crossed by the clip line. ``whole`` None: no clip."""

    def __init__(self, gt, whole, window, step, filled=None):
        from osgeo import ogr
        self.filled = filled if filled is not None and filled.found else None
        self.empty_px = 0
        self.ogr, self.gt, self.step = ogr, gt, step
        self.x0, self.y0, self.x1, self.y1 = window
        prepare = getattr(whole, 'CreatePreparedGeometry', None)       # GDAL 3.3+, much faster for many windows
        self.whole, self.test = whole, (prepare() if prepare else None) or whole       # keep both alive
        self.inside, self.crossed, self.outside_px, self.inside_px = [], [], 0, 0

    def _rect(self, x0, y0, x1, y1):
        gt = self.gt
        xa, xb, ya, yb = gt[0] + x0 * gt[1], gt[0] + x1 * gt[1], gt[3] + y0 * gt[5], gt[3] + y1 * gt[5]
        ring = self.ogr.Geometry(self.ogr.wkbLinearRing)
        for x, y in ((xa, ya), (xb, ya), (xb, yb), (xa, yb), (xa, ya)):
            ring.AddPoint_2D(x, y)
        rect = self.ogr.Geometry(self.ogr.wkbPolygon)
        rect.AddGeometry(ring)
        return rect

    def visit(self, x, y, size):
        x0, y0, x1, y1 = max(x, self.x0), max(y, self.y0), min(x + size, self.x1), min(y + size, self.y1)
        if x1 <= x0 or y1 <= y0:
            return
        some, tiles = self.filled.count(x0, y0, x1, y1) if self.filled else (1, 1)
        if not some:
            self.empty_px += (x1 - x0) * (y1 - y0)
            return
        contained = self.whole is None or self.test.Contains(self._rect(x0, y0, x1, y1))
        if contained and some < tiles and size > self.step:             # partly empty: look closer
            self._split(x, y, size)
        elif contained:                                                 # the full pixel area: no centre on the line
            self.inside.append((x0, y0, x1, y1))
            self.inside_px += (x1 - x0) * (y1 - y0)
        elif not self._touches_centres(x0, y0, x1, y1):
            self.outside_px += (x1 - x0) * (y1 - y0)
        elif size <= self.step:
            self.crossed.append((x0, y0, x1, y1))
        else:
            self._split(x, y, size)

    def _split(self, x, y, size):
        half = size // 2
        for yy in (y, y + half):
            for xx in (x, x + half):
                self.visit(xx, yy, half)

    def _touches_centres(self, x0, y0, x1, y1):
        if x1 - x0 == 1 or y1 - y0 == 1:                                # one pixel wide: a line, not a polygon
            return self.test.Intersects(self._rect(x0, y0, x1, y1))
        return self.test.Intersects(self._rect(x0 + .5, y0 + .5, x1 - .5, y1 - .5))

    def run(self, cancelled):
        root = self.step * ROOT
        for y in range(self.y0 // root * root, self.y1, root):
            for x in range(self.x0 // root * root, self.x1, root):
                if cancelled():
                    return
                self.visit(x, y, root)


def merge(rects, step):
    """Join windows into as few rectangles as possible: along each row first, then down equal rows."""
    rows = {}
    for x0, y0, x1, y1 in rects:
        y = y0
        while y < y1:                                                   # a large window covers several rows
            end = min(y1, (y // step + 1) * step)
            rows.setdefault((y, end), []).append((x0, x1))
            y = end
    out, active = [], {}
    for (y, end), spans in sorted(rows.items()):
        joined = []
        for a, b in sorted(spans):
            if joined and joined[-1][1] == a:
                joined[-1][1] = b
            else:
                joined.append([a, b])
        now = {}
        for a, b in joined:
            top = active.pop((a, b), None)
            now[(a, b)] = [top[0], end] if top and top[1] == y else [y, end]
            if top and top[1] != y:
                out.append((a, top[0], b, top[1]))
        out += [(a, t, b, e) for (a, b), (t, e) in active.items()]
        active = now
    return out + [(a, t, b, e) for (a, b), (t, e) in active.items()]


def pack(rects, step, columns):
    """Places for ``rects`` in a file of ``columns`` windows across, on shelves from tall to low. Returns ({rect:
    (dx, dy)}, rows): a rectangle at x, y of the image lies at x + dx, y + dy of the file, on the same block grid."""
    places, x, y, shelf = {}, 0, 0, 0
    span = lambda r: (-(-r[2] // step) - r[0] // step, -(-r[3] // step) - r[1] // step)
    for r in sorted(rects, key=lambda r: (-span(r)[1], r)):
        w, h = span(r)
        if x + w > columns:
            x, y, shelf = 0, y + shelf, 0
        places[r] = ((x - r[0] // step) * step, (y - r[1] // step) * step)
        x, shelf = x + w, max(shelf, h)
    return places, y + shelf


def _source_name(ds):
    """A name the VRT can read ``ds`` by: its own file, or a copy of an in-memory view."""
    name = ds.GetDescription()
    if name and os.path.exists(name):
        return name
    name = '/vsimem/ro_image_{}.vrt'.format(uuid.uuid4().hex)
    if gdal.GetDriverByName('VRT').CreateCopy(name, ds) is None:
        raise NotPossible('the image cannot be read as a virtual raster')
    return name


def _add_sources(band, name, number, shape, rects, crop, moved=None, solid=False):
    """Put one source per rectangle into the XML of a VRT band. ``crop``: where the VRT's first pixel lies in the
    source image, ``moved``: {rect: (dx, dy)} when the file holds it at x + dx, y + dy."""
    w, h, dtype, bx, by = shape
    for x0, y0, x1, y1 in rects:
        dx, dy = moved[(x0, y0, x1, y1)] if moved else (0, 0)
        src = ET.SubElement(band, 'ComplexSource' if solid else 'SimpleSource')
        ET.SubElement(src, 'SourceFilename', relativeToVRT='0').text = name
        ET.SubElement(src, 'SourceBand').text = str(number)
        ET.SubElement(src, 'SourceProperties', RasterXSize=str(w), RasterYSize=str(h), DataType=dtype,
                      BlockXSize=str(bx), BlockYSize=str(by))
        size = dict(xSize=str(x1 - x0), ySize=str(y1 - y0))
        ET.SubElement(src, 'SrcRect', xOff=str(x0 + dx), yOff=str(y0 + dy), **size)
        ET.SubElement(src, 'DstRect', xOff=str(x0 - crop[0]), yOff=str(y0 - crop[1]), **size)
        if solid:                                                       # 255 for every pixel
            ET.SubElement(src, 'ScaleOffset').text = '255'
            ET.SubElement(src, 'ScaleRatio').text = '0'


def _vector_of(geom, wkt):
    """The clip geometry as an in-memory layer, for gdal.Rasterize."""
    from osgeo import ogr, osr
    mem = gdal.GetDriverByName('MEM')                                   # GDAL 3.11+ also keeps vectors in it
    drv = mem if mem.GetMetadataItem('DCAP_VECTOR') else gdal.GetDriverByName('Memory')
    ds = drv.Create('', 0, 0, 0, gdal.GDT_Unknown)
    lyr = ds.CreateLayer('clip', osr.SpatialReference(wkt) if wkt else None, ogr.wkbUnknown)
    feat = ogr.Feature(lyr.GetLayerDefn())
    feat.SetGeometry(geom)
    lyr.CreateFeature(feat)
    return ds


def survey(src, path, layer, where, window, filled=None, cancelled=lambda: False, nodata=None):
    """Sort the windows of ``src`` without reading a pixel. Returns (_Grid, clip geometry or None, window size)."""
    why = blocker(src) if nodata is None else None
    if why:
        raise NotPossible(why)
    step = max(256, int(os.environ.get('RASTEROPT_MASK_WIN') or WINDOW)) // 256 * 256
    whole = _union(path, layer, where) if path else None
    grid = _Grid(src.GetGeoTransform(), whole, window, step, filled)
    grid.run(cancelled)
    return grid, whole, step


class Cutter:
    """Reads windows of an image, transparent outside the polygons, from any number of threads. ``nodata``: of a DEM
    instead (heights()), with that value outside."""

    def __init__(self, src, whole, nodata=None):
        self.name, self.whole, self.gt, self.wkt = _source_name(src), whole, src.GetGeoTransform(), src.GetProjection()
        self.kind, self.dtype = alpha_kind(src) if nodata is None else 'nodata', src.GetRasterBand(1).DataType
        self.nodata, self.bands = nodata, src.RasterCount + (self.kind in ('mask', 'solid'))   # with the alpha band
        self.local, self.opened, self.lock = threading.local(), [], threading.Lock()

    def close(self):
        self.opened.clear()
        self.local = threading.local()

    def read(self, a, b, c, d, cut=True):
        """The window x a to c, y b to d as a dataset in memory, an image with its alpha band last."""
        local = self.local
        ds = getattr(local, 'ds', None)
        if ds is None:                                                  # one handle and one set of polygons per thread
            with self.lock:
                ds, local.polygons = gdal.Open(self.name), _vector_of(self.whole, self.wkt) if self.whole is not None else None
                self.opened.append((ds, local.polygons))
            local.ds = ds
        w, h, n, gt = c - a, d - b, self.bands, self.gt
        colors = list(range(1, n if self.nodata is None else n + 1))
        m = gdal.GetDriverByName('MEM').Create('', w, h, n, self.dtype)
        m.SetGeoTransform((gt[0] + a * gt[1], gt[1], 0.0, gt[3] + b * gt[5], 0.0, gt[5]))
        m.SetProjection(self.wkt)
        m.WriteRaster(0, 0, w, h, ds.ReadRaster(a, b, w, h, band_list=colors), band_list=colors)
        if self.kind == 'nodata':
            m.GetRasterBand(1).SetNoDataValue(self.nodata)
        elif self.kind == 'solid':
            m.GetRasterBand(n).Fill(255)
        else:
            alpha = ds.GetRasterBand(n) if self.kind == 'band' else ds.GetRasterBand(1).GetMaskBand()
            m.GetRasterBand(n).WriteRaster(0, 0, w, h, alpha.ReadRaster(a, b, w, h))
        if cut and gdal.Rasterize(m, local.polygons, options=gdal.RasterizeOptions(
                burnValues=[self.nodata or 0] * n, bands=list(range(1, n + 1)), inverse=True, layers=['clip'])) is None:
            raise RuntimeError('cutting along the clip line returned nothing')
        return m


def clip(src, path, layer, where, window, tmp_path, zstd=True, free_mb=None, cancelled=lambda: False,
         progress=lambda part: None, filled=None, threads=None, nodata=None):
    """Clip ``src`` to the polygons. ``window`` is the crop (x0, y0, x1, y1) in pixels, ``path`` a vector file in the
    raster's CRS, or None to only leave out the empty tiles, ``nodata`` the value outside for a DEM (heights()). Returns
    (dataset, facts); ``tmp_path`` then holds the windows on the clip line. Raises NotPossible when the warp has to do
    it. After a cancel the dataset is None."""
    started = time.time()
    grid, whole, step = survey(src, path, layer, where, window, filled, cancelled, nodata)
    if cancelled():
        return None, None

    kind = alpha_kind(src) if nodata is None else 'nodata'
    n_color = src.RasterCount - (kind == 'band')
    n_out = n_color + (kind != 'nodata')
    b1 = src.GetRasterBand(1)
    dtype, bps = b1.DataType, max(1, gdal.GetDataTypeSize(b1.DataType) // 8)
    x0, y0, x1, y1 = window
    line_px = sum((c - a) * (d - b) for a, b, c, d in grid.crossed)
    if whole is not None and free_mb is not None and line_px * n_out * bps / 1048576.0 > free_mb - 1024:
        raise NotPossible('not enough free space for the windows on the clip line')

    # ── the parts, sorted by the large square they lie in ──
    squares, side = {}, step * ROOT
    for which, windows in enumerate((grid.inside, grid.crossed)):
        for r in windows:
            squares.setdefault((r[0] // side, r[1] // side), ([], []))[which].append(r)
    squares = {at: tuple(merge(part, step) for part in both) for at, both in squares.items()}
    rects = [r for both in squares.values() for part in both for r in part]

    # ── the windows on the clip line, packed into one file; as large as the image, its index alone would take
    #    180 MB for the case above, for every handle ──
    places, rows = pack([r for _inside, line in squares.values() for r in line], step, ROOT)
    tw, th = side, max(1, rows) * step
    spots = [(a, b, min(a + step - a % step, c), min(b + step - b % step, d), dx, dy)
             for (a0, b0, c, d), (dx, dy) in sorted(places.items(), key=lambda kv: (kv[1][1] + kv[0][1], kv[1][0] + kv[0][0]))
             for b in [b0] + list(range((b0 // step + 1) * step, d, step))
             for a in [a0] + list(range((a0 // step + 1) * step, c, step))]
    tmp = None
    threads = max(1, threads or os.cpu_count() or 1)
    if whole is not None:
        tmp = gdal.GetDriverByName('GTiff').Create(
            tmp_path, tw, th, n_out, dtype,
            ['TILED=YES', 'BLOCKXSIZE=256', 'BLOCKYSIZE=256', 'SPARSE_OK=TRUE', 'BIGTIFF=IF_SAFER',
             'NUM_THREADS={}'.format(threads)] + (['COMPRESS=ZSTD', 'ZSTD_LEVEL=1'] if zstd else ['COMPRESS=LZW']))
        if nodata is not None:
            tmp.GetRasterBand(1).SetNoDataValue(nodata)
    cutter = Cutter(src, whole, nodata) if whole is not None else None

    def cut(spot):
        a, b, c, d, dx, dy = spot
        return a + dx, b + dy, c - a, d - b, cutter.read(a, b, c, d).ReadRaster()

    for done, (a, b, w, h, data) in enumerate(several(cut, spots, threads, cancelled), 1):
        if not cancelled():
            tmp.WriteRaster(a, b, w, h, data)
        progress(done / float(len(spots)))
    if cutter:
        cutter.close()
    if cancelled():
        tmp = None
        return None, None
    if tmp is not None:
        tmp.FlushCache()
    tmp = None

    # ── the virtual raster that puts the parts together ──
    base = gdal.Translate('', src, options=gdal.TranslateOptions(format='VRT', srcWin=[x0, y0, x1 - x0, y1 - y0]))
    verify.keep_units(src, base)
    if nodata is not None and b1.GetNoDataValue() is None:
        base.GetRasterBand(1).SetNoDataValue(nodata)
    root = ET.fromstring(base.GetMetadata('xml:VRT')[0])  # nosec B314
    base = None
    for tag in ('MaskBand', 'OverviewList'):
        for el in root.findall(tag):
            root.remove(el)
    bands = root.findall('VRTRasterBand')
    for el in bands:
        for tag in ('SimpleSource', 'ComplexSource', 'AveragedSource', 'KernelFilteredSource', 'MaskBand', 'Overview'):
            for child in el.findall(tag):
                el.remove(child)
    type_name = gdal.GetDataTypeName(dtype)
    if kind in ('mask', 'solid'):
        bands.append(ET.SubElement(root, 'VRTRasterBand', dataType=type_name, band=str(n_out)))
        ET.SubElement(bands[-1], 'ColorInterp').text = 'Alpha'
    packed = src.GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE')
    if packed:                                                          # tells the COG step that reading takes decoding
        meta = root.find("Metadata[@domain='IMAGE_STRUCTURE']")
        meta = ET.SubElement(root, 'Metadata', domain='IMAGE_STRUCTURE') if meta is None else meta
        ET.SubElement(meta, 'MDI', key='COMPRESSION').text = packed
    name = cutter.name if cutter else _source_name(src)
    full = (src.RasterXSize, src.RasterYSize, type_name) + tuple(b1.GetBlockSize())

    def fill(into, corner, inside, line):
        for i, el in enumerate(into, 1):
            alpha = i == n_out and kind in ('mask', 'solid')
            _add_sources(el, name, ('mask,1' if kind == 'mask' else 1) if alpha else i, full, inside, corner,
                         solid=alpha and kind == 'solid')
            _add_sources(el, tmp_path, i, (tw, th, type_name, 256, 256), line, corner, places)

    if len(rects) <= FLAT or len(squares) == 1:
        for both in squares.values():
            fill(bands, (x0, y0), *both)
    else:
        # GDAL goes through every part of a virtual raster for each tile it reads, also for an empty one: with 5,000
        # parts that is 12 ms a tile, or hours for the millions of empty tiles of a corridor. So: rasters of rasters.
        group = uuid.uuid4().hex
        for (i, j), both in squares.items():
            a, b = max(x0, i * side), max(y0, j * side)
            c, d = min(x1, (i + 1) * side), min(y1, (j + 1) * side)
            part = ET.Element('VRTDataset', rasterXSize=str(c - a), rasterYSize=str(d - b))
            into = [ET.SubElement(part, 'VRTRasterBand', dataType=type_name, band=str(k)) for k in range(1, n_out + 1)]
            if nodata is not None:                                      # between the sources
                ET.SubElement(into[0], 'NoDataValue').text = bands[0].findtext('NoDataValue')
            fill(into, (a, b), *both)
            part_name = '/vsimem/ro_part_{}_{}_{}.vrt'.format(group, i, j)
            gdal.FileFromMemBuffer(part_name, ET.tostring(part))
            for k, el in enumerate(bands, 1):
                _add_sources(el, part_name, k, (c - a, d - b, type_name, 128, 128), [(a, b, c, d)], (x0, y0),
                             {(a, b, c, d): (-a, -b)})
    out = gdal.Open(ET.tostring(root, encoding='unicode'))
    if out is None:
        raise RuntimeError('the clipped image cannot be opened')
    return out, dict(line=line_px, inside=grid.inside_px, outside=grid.outside_px, empty=grid.empty_px,
                     total=(x1 - x0) * (y1 - y0), windows=len(grid.crossed), seconds=time.time() - started,
                     rects=[(a - x0, b - y0, c - x0, d - y0) for a, b, c, d in rects])
