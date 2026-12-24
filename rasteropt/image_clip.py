# -*- coding: utf-8 -*-
"""Clip an image with transparency without copying it, and leave its empty tiles out.

A warp writes the whole clipped image to a temporary file first, inside, outside and all: 30 minutes for a
153,218 x 173,095 px orthomosaic, and about 19 hours for a 748-gigapixel one. Only the pixels next to the clip
line need new values. So the image is cut into windows, and a virtual raster (VRT) puts them together:

    inside the polygons    read straight from the source
    outside                in no source at all, so transparent and never read
    on the clip line       rewritten into a small, sparse temporary file

The same goes for tiles that are fully transparent in the source, with or without a clip: a long corridor in one
orthomosaic can be 95 % empty. ``Filled`` finds them from the tile sizes in the file, without decoding.

The same pixels stay as with a warp on the source's own grid: a pixel is kept when its centre is inside.

Runs inside the GDAL engine subprocess; ``gdal`` is injected by ``rasteropt.worker``."""
import os
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

gdal = None             # injected by rasteropt.worker inside the engine subprocess

WINDOW = 1024           # px: windows on the clip line are this size
ROOT = 64               # the search starts with squares of ROOT x WINDOW px and splits the ones that are crossed


def several(work, items, threads, cancelled=lambda: False):
    """Results of ``work(item)`` as they get ready, ``threads`` at a time. Few are held in memory; after a cancel no
    new ones start."""
    items, running = iter(items), set()
    with ThreadPoolExecutor(threads) as pool:
        while True:
            while len(running) < threads * 2 and not cancelled():
                item = next(items, None)
                if item is None:
                    break
                running.add(pool.submit(work, item))
            if not running:
                return
            finished, running = wait(running, return_when=FIRST_COMPLETED)
            for job in finished:
                yield job.result()


class NotPossible(Exception):
    """This raster or these polygons need the warp; the message says why."""


def alpha_kind(ds):
    """Where the transparency comes from: 'band' (an alpha band), 'mask' (an internal mask) or 'solid' (none yet)."""
    if ds.GetRasterBand(ds.RasterCount).GetColorInterpretation() == gdal.GCI_AlphaBand:
        return 'band'
    flags = ds.GetRasterBand(1).GetMaskFlags()
    return 'mask' if flags & gdal.GMF_PER_DATASET and not flags & gdal.GMF_NODATA else 'solid'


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
    its bytes are the same as those of a tile that was decoded and is transparent all over."""

    def __init__(self, ds, cancelled=lambda: False):
        self.found = False
        b1 = ds.GetRasterBand(1)
        self.bx, self.by = b1.GetBlockSize()
        self.nx, self.ny = -(-ds.RasterXSize // self.bx), -(-ds.RasterYSize // self.by)
        kind, path = alpha_kind(ds), ds.GetDescription()
        if (kind != 'band' or ds.GetDriver().ShortName != 'GTiff' or not os.path.isfile(path)
                or ds.GetMetadataItem('INTERLEAVE', 'IMAGE_STRUCTURE') != 'PIXEL' or self.nx * self.ny < 16):
            return
        sizes, flags = {}, []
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
        alpha = ds.GetRasterBand(ds.RasterCount)
        offset = lambda x, y: int(b1.GetMetadataItem('BLOCK_OFFSET_{}_{}'.format(x, y), 'TIFF'))
        # blank tiles all have the same few sizes; a size that few tiles share is not worth a look
        for size, tiles in sorted(sizes.items(), key=lambda kv: -len(kv[1]))[:4]:
            if len(tiles) < max(16, self.nx * self.ny // 200):
                break
            x, y = tiles[0]
            w, h = min(self.bx, ds.RasterXSize - x * self.bx), min(self.by, ds.RasterYSize - y * self.by)
            if any(alpha.ReadRaster(x * self.bx, y * self.by, w, h, buf_type=gdal.GDT_Byte)):
                continue
            blank = self._bytes(path, [offset(x, y)], size)[0]
            jobs = [tiles[i:i + 512] for i in range(0, len(tiles), 512)]
            with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
                spots = [[offset(*t) for t in job] for job in jobs]
                for job, same in zip(jobs, pool.map(lambda at: [b == blank for b in self._bytes(path, at, size)], spots)):
                    for (x, y), equal in zip(job, same):
                        if equal:
                            flags[y][x] = 0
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


def _source_name(ds):
    """A name the VRT can read ``ds`` by: its own file, or a copy of an in-memory view."""
    name = ds.GetDescription()
    if name and os.path.exists(name):
        return name
    name = '/vsimem/ro_image_{}.vrt'.format(uuid.uuid4().hex)
    if gdal.GetDriverByName('VRT').CreateCopy(name, ds) is None:
        raise NotPossible('the image cannot be read as a virtual raster')
    return name


def _add_sources(band, name, number, shape, rects, origin, crop, solid=False):
    """Put one source per rectangle into the XML of a VRT band. ``origin``: where the file's first pixel lies,
    ``crop``: where the VRT's first pixel lies, both in pixels of the source image."""
    w, h, dtype, bx, by = shape
    for x0, y0, x1, y1 in rects:
        src = ET.SubElement(band, 'ComplexSource' if solid else 'SimpleSource')
        ET.SubElement(src, 'SourceFilename', relativeToVRT='0').text = name
        ET.SubElement(src, 'SourceBand').text = str(number)
        ET.SubElement(src, 'SourceProperties', RasterXSize=str(w), RasterYSize=str(h), DataType=dtype,
                      BlockXSize=str(bx), BlockYSize=str(by))
        size = dict(xSize=str(x1 - x0), ySize=str(y1 - y0))
        ET.SubElement(src, 'SrcRect', xOff=str(x0 - origin[0]), yOff=str(y0 - origin[1]), **size)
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


def clip(src, path, layer, where, window, tmp_path, zstd=True, free_mb=None, cancelled=lambda: False,
         progress=lambda part: None, filled=None, threads=None):
    """Clip ``src`` to the polygons. ``window`` is the crop (x0, y0, x1, y1) in pixels, ``path`` a vector file in the
    raster's CRS, or None to only leave out the empty tiles. Returns (dataset, facts); ``tmp_path`` then holds the
    windows on the clip line. Raises NotPossible when the warp has to do it. After a cancel the dataset is None."""
    why = blocker(src)
    if why:
        raise NotPossible(why)
    started = time.time()
    step = max(256, int(os.environ.get('RASTEROPT_MASK_WIN') or WINDOW)) // 256 * 256
    gt, wkt = src.GetGeoTransform(), src.GetProjection()
    whole = _union(path, layer, where) if path else None
    grid = _Grid(gt, whole, window, step, filled)
    grid.run(cancelled)
    if cancelled():
        return None, None

    kind = alpha_kind(src)
    n_color = src.RasterCount - (kind == 'band')
    n_out = n_color + 1
    b1 = src.GetRasterBand(1)
    dtype, bps = b1.DataType, max(1, gdal.GetDataTypeSize(b1.DataType) // 8)
    x0, y0, x1, y1 = window
    line_px = sum((c - a) * (d - b) for a, b, c, d in grid.crossed)
    if whole is not None and free_mb is not None and line_px * n_out * bps / 1048576.0 > free_mb - 1024:
        raise NotPossible('not enough free space for the windows on the clip line')

    # ── the windows on the clip line, in a sparse file on the same window grid ──
    ox, oy = x0 // step * step, y0 // step * step
    tw, th = (x1 - ox + step - 1) // step * step, (y1 - oy + step - 1) // step * step
    tmp = None
    name, threads = _source_name(src), max(1, threads or os.cpu_count() or 1)
    mem = gdal.GetDriverByName('MEM')
    if whole is not None:
        tmp = gdal.GetDriverByName('GTiff').Create(
            tmp_path, tw, th, n_out, dtype,
            ['TILED=YES', 'BLOCKXSIZE=256', 'BLOCKYSIZE=256', 'SPARSE_OK=TRUE', 'BIGTIFF=IF_SAFER',
             'NUM_THREADS={}'.format(threads)] + (['COMPRESS=ZSTD', 'ZSTD_LEVEL=1'] if zstd else ['COMPRESS=LZW']))
    colors = list(range(1, n_color + 1))
    local, opened, lock = threading.local(), [], threading.Lock()

    def cut(spot):
        ds = getattr(local, 'ds', None)
        if ds is None:                                                  # one handle and one set of polygons per thread
            with lock:
                ds, local.polygons = gdal.Open(name), _vector_of(whole, wkt)
                opened.append((ds, local.polygons))
            local.ds = ds
        (a, b, c, d), band = spot, ds.GetRasterBand(1)
        w, h = c - a, d - b
        m = mem.Create('', w, h, n_out, dtype)
        m.SetGeoTransform((gt[0] + a * gt[1], gt[1], 0.0, gt[3] + b * gt[5], 0.0, gt[5]))
        m.SetProjection(wkt)
        m.WriteRaster(0, 0, w, h, ds.ReadRaster(a, b, w, h, band_list=colors), band_list=colors)
        if kind == 'solid':
            m.GetRasterBand(n_out).Fill(255)
        else:
            alpha = ds.GetRasterBand(n_out) if kind == 'band' else band.GetMaskBand()
            m.GetRasterBand(n_out).WriteRaster(0, 0, w, h, alpha.ReadRaster(a, b, w, h))
        if gdal.Rasterize(m, local.polygons, options=gdal.RasterizeOptions(
                burnValues=[0] * n_out, bands=list(range(1, n_out + 1)), inverse=True, layers=['clip'])) is None:
            raise RuntimeError('cutting along the clip line returned nothing')
        return a, b, w, h, m.ReadRaster()

    for done, (a, b, w, h, data) in enumerate(several(cut, grid.crossed, threads, cancelled), 1):
        if not cancelled():
            tmp.WriteRaster(a - ox, b - oy, w, h, data)
        progress(done / float(len(grid.crossed)))
    opened.clear()
    local = None
    if cancelled():
        tmp = None
        return None, None
    if tmp is not None:
        tmp.FlushCache()
    tmp = None

    # ── the virtual raster that puts the parts together ──
    base = gdal.Translate('', src, options=gdal.TranslateOptions(format='VRT', srcWin=[x0, y0, x1 - x0, y1 - y0]))
    root = ET.fromstring(base.GetMetadata('xml:VRT')[0])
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
    if kind != 'band':
        bands.append(ET.SubElement(root, 'VRTRasterBand', dataType=type_name, band=str(n_out)))
        ET.SubElement(bands[-1], 'ColorInterp').text = 'Alpha'
    packed = src.GetMetadataItem('COMPRESSION', 'IMAGE_STRUCTURE')
    if packed:                                                          # tells the COG step that reading takes decoding
        meta = root.find("Metadata[@domain='IMAGE_STRUCTURE']")
        meta = ET.SubElement(root, 'Metadata', domain='IMAGE_STRUCTURE') if meta is None else meta
        ET.SubElement(meta, 'MDI', key='COMPRESSION').text = packed
    full = (src.RasterXSize, src.RasterYSize, type_name) + tuple(b1.GetBlockSize())
    inside, line = merge(grid.inside, step), merge(grid.crossed, step)
    for i, el in enumerate(bands, 1):
        alpha = i == n_out and kind != 'band'
        _add_sources(el, name, ('mask,1' if kind == 'mask' else 1) if alpha else i, full, inside, (0, 0), (x0, y0),
                     solid=alpha and kind == 'solid')
        _add_sources(el, tmp_path, i, (tw, th, type_name, 256, 256), line, (ox, oy), (x0, y0))
    out = gdal.Open(ET.tostring(root, encoding='unicode'))
    if out is None:
        raise RuntimeError('the clipped image cannot be opened')
    return out, dict(line=line_px, inside=grid.inside_px, outside=grid.outside_px, empty=grid.empty_px,
                     total=(x1 - x0) * (y1 - y0), windows=len(grid.crossed), seconds=time.time() - started,
                     rects=[(a - x0, b - y0, c - x0, d - y0) for a, b, c, d in inside + line])
