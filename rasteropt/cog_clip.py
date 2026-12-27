# -*- coding: utf-8 -*-
"""Vector clip and one-pass warp for the COG engine. Part of COGConverter (see cog.py).

Runs inside the GDAL engine subprocess; ``gdal`` is injected by ``rasteropt.worker``."""
import os
import tempfile
import time
import uuid

from . import image_clip, leftovers, parts_size, verify
from .cog_base import LOSSY, COGError
from .common import _log

gdal = None             # injected by rasteropt.worker inside the engine subprocess


class ClipMixin:

    # ══════════════════════════════════════════════════════════════════════════
    # Vector clip
    # ══════════════════════════════════════════════════════════════════════════
    POLYGON_TYPES = (3, 6, 7, 10, 12, 15)   # Polygon, MultiPolygon, GeometryCollection,
    #                                         CurvePolygon, MultiSurface, PolyhedralSurface

    def _make_clip(self, src_ds, clip, compress, thread_val, output_folder, feedback,
                   mask_black=False, resample=None):
        """
        Mask (and optionally crop) src_ds with polygons from a vector file,
        optionally resample to a target pixel size, and/or (mask_black, 3-band
        Byte only) make exact (0,0,0) pixels transparent: srcNodata "0 0 0" +
        UNIFIED_SRC_NODATA, so a pixel is masked only when ALL bands are 0,
        written to an added alpha band.  clip may be None.

        Returns (dataset, tmp_path).  The warped pixels are written ONCE to a
        fast-compressed tiled GTiff next to the output.  (Handing the COG
        driver a warped VRT instead is ~2x slower: the driver reads its source
        twice - overviews, then full resolution - so the warp/cutline would be
        evaluated twice, block by block.)  Without resample, the output keeps
        the SOURCE pixel grid (straight copy, no resampling).  The cutline is
        reprojected to the raster CRS by GDAL when they differ.
        """
        resample_alg = resample['alg'] if resample else 'near'
        if clip is None:
            opts, warp_opts = {}, []
            if mask_black:
                opts.update(srcNodata='0 0 0', dstNodata='None', dstAlpha=True)
                warp_opts += ['UNIFIED_SRC_NODATA=YES', 'INIT_DEST=0']
            if resample:
                ps = resample['pixel_size']
                opts.update(xRes=ps, yRes=ps)
                intro = 'Resampling: {:g}x{:g} -> {:g} ({}){}...'.format(
                    resample['src_px'], resample['src_py'], ps, resample['note'],
                    ' + black (0,0,0) mask' if mask_black else '')
                return self._warp_tmp(src_ds, compress, thread_val, output_folder, feedback, opts,
                                      warp_opts, intro, 'Resample', resample_alg=resample_alg)
            gt = src_ds.GetGeoTransform(can_return_null=True)
            if gt is None:
                raise COGError('Black border mask needs a georeferenced raster (no geotransform).')
            if not (gt[2] or gt[4]) and gt[1] > 0 and gt[5] < 0:
                # same pixel grid as the source - a straight copy, no resampling
                opts.update(outputBounds=(gt[0], gt[3] + src_ds.RasterYSize * gt[5],
                                          gt[0] + src_ds.RasterXSize * gt[1], gt[3]),
                            xRes=gt[1], yRes=-gt[5])
            return self._warp_tmp(src_ds, compress, thread_val, output_folder, feedback, opts,
                                  warp_opts,
                                  'Black mask: (0,0,0) -> transparent (alpha band)...', 'Black mask',
                                  resample_alg='near')
        import math
        from osgeo import ogr, osr
        ogr.UseExceptions()

        path = clip['path']
        try:
            vds = ogr.Open(path)
        except Exception as exc:
            raise COGError('Cannot open clip vector: {}  ({})'.format(path, exc))
        if vds is None:
            raise COGError('Cannot open clip vector: {}'.format(path))
        if clip['layer']:
            lyr = vds.GetLayerByName(clip['layer'])
            if lyr is None:
                raise COGError('Layer "{}" not found in {}'.format(
                    clip['layer'], os.path.basename(path)))
        else:
            lyr = vds.GetLayer(0)
        layer_name = lyr.GetName()
        if clip['where']:
            try:
                lyr.SetAttributeFilter(clip['where'])
            except Exception as exc:
                raise COGError('Invalid clip filter "{}": {}'.format(clip['where'], exc))

        r_srs = src_ds.GetSpatialRef()
        v_srs = lyr.GetSpatialRef()
        ct = None
        if r_srs is not None and v_srs is not None and not r_srs.IsSame(v_srs):
            a, b = r_srs.Clone(), v_srs.Clone()
            a.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            b.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            ct = osr.CoordinateTransformation(b, a)
        elif v_srs is None:
            feedback.pushInfo('  WARNING: clip vector has no CRS - assuming the raster CRS')
        elif r_srs is None:
            feedback.pushInfo('  WARNING: raster has no CRS - assuming the vector CRS')

        env, n_poly = None, 0
        for feat in lyr:
            g = feat.GetGeometryRef()
            if g is None or ogr.GT_Flatten(g.GetGeometryType()) not in self.POLYGON_TYPES:
                continue
            g = g.Clone()
            if ct is not None:
                g.Transform(ct)
            e = g.GetEnvelope()                    # minx, maxx, miny, maxy
            env = e if env is None else (min(env[0], e[0]), max(env[1], e[1]),
                                         min(env[2], e[2]), max(env[3], e[3]))
            n_poly += 1
        vds = None
        if not n_poly:
            raise COGError('No polygon features in clip layer "{}"{}'.format(
                layer_name, ' matching the filter' if clip['where'] else ''))

        gt = src_ds.GetGeoTransform()
        w, h = src_ds.RasterXSize, src_ds.RasterYSize
        nb = src_ds.RasterCount
        b1 = src_ds.GetRasterBand(1)
        dtype = b1.DataType
        last_alpha = src_ds.GetRasterBand(nb).GetColorInterpretation() == gdal.GCI_AlphaBand

        warp_opts = ['CUTLINE_ALL_TOUCHED=TRUE'] if clip['all_touched'] else []
        opts = dict(cutlineDSName=path, cutlineLayer=layer_name)
        if clip['where']:
            opts['cutlineWhere'] = clip['where']

        px, py = gt[1], -gt[5]
        out_xres = resample['pixel_size'] if resample else px
        out_yres = resample['pixel_size'] if resample else py
        if not (gt[2] or gt[4]) and px > 0 and py > 0:
            c0 = max(0, int(math.floor((env[0] - gt[0]) / px + 1e-9)))
            c1 = min(w, int(math.ceil((env[1] - gt[0]) / px - 1e-9)))
            r0 = max(0, int(math.floor((gt[3] - env[3]) / py + 1e-9)))
            r1 = min(h, int(math.ceil((gt[3] - env[2]) / py - 1e-9)))
            if c1 <= c0 or r1 <= r0:
                raise COGError('The clip polygons do not overlap this raster.')
            if not clip['crop']:
                c0, c1, r0, r1 = 0, w, 0, h
            if resample and ((c1 - c0) * px < out_xres or (r1 - r0) * py < out_yres):
                raise COGError('Target pixel size ({:g}) is larger than the clipped extent ({:.4g} x {:.4g}).'.format(
                    out_xres, (c1 - c0) * px, (r1 - r0) * py))
            opts.update(outputBounds=(gt[0] + c0 * px, gt[3] - r1 * py,
                                      gt[0] + c1 * px, gt[3] - r0 * py),
                        xRes=out_xres, yRes=out_yres)
        else:
            feedback.pushInfo('  NOTE: rotated geotransform - GDAL chooses the output grid')
            opts['cropToCutline'] = clip['crop']
            if resample:
                opts.update(xRes=out_xres, yRes=out_yres)

        # ── what happens outside the polygons ────────────────────────────────
        mode = clip['mode']
        if mode == 'auto':
            mode = 'alpha' if (last_alpha or (dtype == gdal.GDT_Byte and nb in (3, 4))) else 'nodata'
        if compress in LOSSY:
            if mode == 'nodata' and nb == 3:
                feedback.pushInfo('  NOTE: {} is lossy - using an alpha band instead of NoData'.format(compress))
                mode = 'alpha'
            elif mode == 'alpha' and nb == 1 and compress == 'JPEG':
                feedback.pushInfo('  NOTE: JPEG cannot store gray+alpha - using NoData (lossy edges)')
                mode = 'nodata'
        if mask_black and mode != 'alpha':
            feedback.pushInfo('  NOTE: black border mask needs transparency - using an alpha band instead of NoData')
            mode = 'alpha'
        # What both fast clips need: no new pixel size, no black-border mask, a north-up grid, all-touched off.
        # A clip layer in another CRS is copied into the raster's CRS first.
        why = []
        if resample:
            why.append('a new pixel size is set')
        if mask_black:
            why.append('the black-border mask is on')
        if clip['all_touched']:
            why.append('"all touched" is on')
        if gt[2] or gt[4] or px <= 0 or py <= 0:
            why.append('the raster grid is rotated or not north-up')
        if os.environ.get('RASTEROPT_FAST_CLIP', '1') == '0':
            why.append('RASTEROPT_FAST_CLIP=0')

        def fast(run):
            """Call ``run(path, layer, where)`` with the clip layer in the raster's CRS; None when it did not work."""
            if ct is None:
                return run(path, layer_name, clip['where'])
            t_v = time.time()
            copy = self._vector_in_raster_crs(path, layer_name, clip['where'], r_srs)
            if copy is None:
                why.append('the clip layer could not be copied into the raster CRS')
                return None
            feedback.pushInfo('  Clip CRS  : clip layer copied into the raster CRS ({})'.format(
                self._fmt_time(time.time() - t_v)))
            try:
                return run(copy, 'clip', None)
            finally:
                gdal.Unlink(copy)

        if mode == 'alpha':
            if not why:
                done = fast(lambda *vector: self._clip_image(src_ds, vector, (c0, r0, c1, r1), output_folder, feedback,
                                                             n_poly, layer_name, why, thread_val))
                if done is not None:
                    return done
            feedback.pushInfo('  Clip way  : standard warp, because ' + '; '.join(why))
            opts['dstAlpha'] = True
            if last_alpha:
                opts['srcAlpha'] = True
            if mask_black:
                opts.update(srcNodata='0 0 0', dstNodata='None')
                warp_opts += ['UNIFIED_SRC_NODATA=YES', 'INIT_DEST=0']
            outside = 'transparent (alpha band){}'.format(
                ' + black (0,0,0) border' if mask_black else '')
        else:
            src_nd = b1.GetNoDataValue()
            if clip['nodata']:
                try:
                    nd = float(clip['nodata'])
                except ValueError:
                    raise COGError('Invalid NoData value: {}'.format(clip['nodata']))
            elif src_nd is not None:
                nd = src_nd
            else:
                # signed / float types: -9999 (Int8: -128, its smallest value); unsigned: 0
                nd = -128.0 if dtype == 14 else (-9999.0 if dtype in (3, 5, 6, 7, 13, 15) else 0.0)
            if math.isfinite(nd) and nd == int(nd):     # NaN / inf NoData stay floats
                nd = int(nd)
            opts['dstNodata'] = nd
            outside = 'NoData = {}'.format(nd)
            # Fast path: crop once to an uncompressed tiled temp file, then write NoData outside
            # the polygons in place - no warp. Same grid, same pixels except where a pixel centre
            # lies exactly on the clip line (20 of 214 million in the test below).
            # It also needs the same NoData.
            if not (src_nd is None or src_nd == nd or (src_nd != src_nd and nd != nd)):
                why.append('the output NoData ({}) differs from the source NoData ({})'.format(nd, src_nd))
            crop, size = (c0, r0, c1, r1), (c1 - c0) * (r1 - r0)
            if not why and size >= self._parts_min_px() and parts_size.possible(src_ds, nd):
                slow = []
                done = fast(lambda *vector: self._clip_image(src_ds, vector, crop, output_folder, feedback, n_poly, layer_name,
                                                             slow, thread_val, nodata=nd))
                if done is not None:
                    return done
                feedback.pushInfo('  Clipping  : the whole crop is copied, because ' + '; '.join(slow or why))
            if not why:
                done = fast(lambda *vector: self._crop_and_mask(
                    src_ds, *vector, crop, nd, output_folder, feedback, n_poly, layer_label=layer_name))
                if done is not None:
                    return done
                why = why or ['the fast clip did not finish (see above)']
            feedback.pushInfo('  Clip way  : standard warp, because ' + '; '.join(why))

        res_txt = (', resample -> {:g} ({})'.format(resample['pixel_size'], resample['note'])
                   if resample else '')
        return self._warp_tmp(src_ds, compress, thread_val, output_folder, feedback, opts, warp_opts,
                              'Clipping  : {} polygon(s) from "{}", outside {}{}...'.format(
                                  n_poly, layer_name, outside, res_txt),
                              'Clip', resample_alg=resample_alg)

    def _clip_image(self, src_ds, vector, window, output_folder, feedback, n_poly, layer_label, why, thread_val, nodata=None):
        """Clip an image with transparency, or a DEM with ``nodata``, by rewriting only the clip line (image_clip.py).
        Returns (dataset, tmp_path), or None after adding the reason to ``why``."""
        fd, tmp_path = tempfile.mkstemp(prefix='~cog_clip_', suffix='.tif', dir=output_folder)
        os.close(fd)
        os.remove(tmp_path)
        leftovers.note(tmp_path)
        out = None
        feedback.pushInfo('  Clipping  : {} polygon(s) from "{}", outside {} (fast: only the clip line is rewritten)...'.format(
            n_poly, layer_label, 'transparent' if nodata is None else 'NoData = {}'.format(nodata)))
        crop = (window[2] - window[0]) * (window[3] - window[1])
        self._tl.steps = 5 if getattr(self._tl, 'by_steps', False) and crop >= self._parts_min_px() and self._large_image(src_ds) else None
        try:
            out, facts = image_clip.clip(
                src_ds, *vector, window, tmp_path, zstd=self._zstd_available(), free_mb=self._free_disk_mb(output_folder),
                cancelled=feedback.isCanceled, progress=lambda part: self._progress_cb(part, '', feedback),
                filled=self._empty_tiles(src_ds, feedback, 'Clipping to polygons'),
                threads=1 if str(thread_val) == '1' else os.cpu_count() or 1, nodata=nodata)
        except image_clip.NotPossible as exc:
            why.append(str(exc))
        except Exception as exc:
            why.append('the fast clip failed ({})'.format(exc))
        if out is None:
            self._remove_all([tmp_path], None)
            if feedback.isCanceled():
                raise COGError('Cancelled by user during clip.')
            return None
        share = 100.0 / facts['total']
        feedback.pushInfo('  Clip line : {:,} windows rewritten ({:.1f}% of the pixels, {:.0f} MB temporary), {:.1f}% read from the '
                          'source, {:.1f}% outside or empty and skipped'.format(
                              facts['windows'], facts['line'] * share, self._file_mb(tmp_path), facts['inside'] * share,
                              (facts['outside'] + facts['empty']) * share))
        self._tl.parts = facts
        feedback.pushInfo('  {:<10}: -> {}x{} px, {} bands'.format(
            'Clip', out.RasterXSize, out.RasterYSize, out.RasterCount))
        return out, tmp_path

    # From here on the parts of an image are read one by one and its pyramid is built by pyramid.py; below it GDAL
    # needs seconds either way. RASTEROPT_PARTS_MIN_MP is for tests.
    PARTS_MIN_MP = 500

    def _parts_min_px(self):
        try:
            return float(os.environ.get('RASTEROPT_PARTS_MIN_MP', self.PARTS_MIN_MP)) * 1e6
        except ValueError:
            return self.PARTS_MIN_MP * 1e6

    def _large_image(self, ds):
        """True for an image with an alpha band, or a DEM, that is worth reading in parts."""
        return ds.RasterXSize * ds.RasterYSize >= self._parts_min_px() and parts_size.possible(ds)

    def _empty_tiles(self, src_ds, feedback, stage):
        """Which tiles of the source hold image (image_clip.Filled), with its own line in the log. ``stage``: what
        comes after it."""
        if self._large_image(src_ds) and getattr(self, '_cache_auto', True):
            # sized for whole rows of the image until here; the parts are read window by window
            mb = max(256, 96 * (os.cpu_count() or 1))
            if gdal.GetCacheMax() > mb << 20:
                gdal.SetCacheMax(mb << 20)
                feedback.pushInfo('  GDAL cache : {} MB (the image is read in parts)'.format(mb))
        steps = getattr(self._tl, 'steps', None)
        self._stage(feedback, 'Looking for empty tiles', 1, steps)
        filled = image_clip.Filled(src_ds, feedback.isCanceled, lambda part: self._progress_cb(part, '', feedback))
        self._stage(feedback, stage, 2 if steps == 5 else 1, steps)
        self._progress_cb(0, '', feedback)
        if filled.found:
            feedback.pushInfo('  Empty     : {:.1f}% of the source tiles are empty (found in {}, {:,.0f} MB read)'.format(
                100 * (1 - filled.share), self._fmt_time(filled.seconds), filled.read / 1048576.0))
        return filled

    def _skip_empty(self, src_ds, feedback):
        """Without a clip: the same image without its empty tiles, or None when that does not work here."""
        t0 = time.time()
        self._tl.steps = 4 if getattr(self._tl, 'by_steps', False) else None
        try:
            filled = self._empty_tiles(src_ds, feedback, 'Reading source')
            out, facts = image_clip.clip(src_ds, None, None, None, (0, 0, src_ds.RasterXSize, src_ds.RasterYSize), None,
                                         cancelled=feedback.isCanceled, filled=filled, nodata=image_clip.heights(src_ds))
        except Exception as exc:
            feedback.pushInfo('  Empty     : the image is read as a whole ({})'.format(exc))
            return None
        if out is None:
            raise COGError('Cancelled by user while looking for empty tiles.')
        if filled.found:
            feedback.pushInfo('  Empty     : {:.1f}% of the image is empty and skipped ({})'.format(
                100.0 * facts['empty'] / facts['total'], self._fmt_time(time.time() - t0)))
        self._tl.parts = facts
        return out

    def _warp_tmp(self, src_ds, compress, thread_val, output_folder, feedback,
                  opts, warp_opts, intro, what, resample_alg='near'):
        """One gdal.Warp pass of src_ds to a fast-compressed temporary tiled
        GTiff next to the output.  Without outputBounds the source grid is
        kept as is.  Returns (dataset, tmp_path)."""
        tmp_co = ['TILED=YES', 'BLOCKXSIZE=512', 'BLOCKYSIZE=512', 'BIGTIFF=IF_SAFER',
                  'NUM_THREADS={}'.format(thread_val)]
        tmp_co += (['COMPRESS=ZSTD', 'ZSTD_LEVEL=1'] if self._zstd_available()
                   else ['COMPRESS=LZW'])
        opts = dict(opts, format='GTiff', resampleAlg=resample_alg, creationOptions=tmp_co,
                    warpOptions=list(warp_opts) + ['NUM_THREADS={}'.format(thread_val)],
                    warpMemoryLimit=self._warp_memory_mb(),
                    multithread=(thread_val != '1'),
                    callback=self._progress_cb, callback_data=feedback)
        feedback.pushInfo('  ' + intro)
        fd, tmp_path = tempfile.mkstemp(prefix='~cog_clip_', suffix='.tif', dir=output_folder)
        os.close(fd)
        os.remove(tmp_path)        # let GDAL create it fresh
        leftovers.note(tmp_path)
        retiled, warp_src, vrt = None, src_ds, None
        try:
            retiled = self._retile_for_warp(src_ds, opts, tmp_co, output_folder, feedback)
            if retiled is not None:
                warp_src, vrt = self._on_source_grid(src_ds, retiled)
            out = gdal.Warp(tmp_path, warp_src, options=gdal.WarpOptions(**opts))
        except Exception as exc:
            out = None
            err = exc
        else:
            err = None if out is not None else 'gdal.Warp returned nothing'
        warp_src = None
        if vrt:
            gdal.Unlink(vrt)
        if retiled is not None:
            self._remove_all([retiled], None)
        if err is not None or feedback.isCanceled():
            self._remove_all([tmp_path], None)
            if feedback.isCanceled():
                raise COGError('Cancelled by user during {}.'.format(what.lower()))
            raise COGError('{} failed: {}'.format(what, err))
        feedback.pushInfo('  {:<10}: -> {}x{} px, {} bands'.format(
            what, out.RasterXSize, out.RasterYSize, out.RasterCount))
        return out, tmp_path

    def _warp_memory_mb(self):
        """Warp chunk memory: 10% of the free RAM, 64-1024 MB (RASTEROPT_WARP_MEM_MB for tests)."""
        try:
            return int(os.environ['RASTEROPT_WARP_MEM_MB'])
        except (KeyError, ValueError):
            return int(max(64, min(1024, (getattr(self, '_avail_mb', None) or 2048) * 0.1)))

    # Sources whose blocks span (nearly) the whole width - strips, as many LiDAR and
    # Metashape exports are - are re-tiled first. gdal.Warp works in rectangular chunks
    # and decodes every strip again for each chunk across the raster; above ~1 GB the
    # block cache cannot hold them between chunks. Measured on a 16004 x 16004 Float32
    # LZW raster in 1-row strips, clipped to a polygon with a small cache: warp
    # directly 33.7 s, crop to tiles then warp 14.4 s, identical pixels.
    RETILE_MIN_RAW_MB = 1024
    RETILE_MIN_BLOCK_W = 2048

    def _retile_for_warp(self, src_ds, opts, tmp_co, output_folder, feedback):
        """Copy the part of a strip-organized source the warp needs into a tiled temp
        GTiff, read once from top to bottom. Returns its path, or None when not needed."""
        w, h = src_ds.RasterXSize, src_ds.RasterYSize
        b1 = src_ds.GetRasterBand(1)
        bx, _by = b1.GetBlockSize()
        raw_mb = w * h * src_ds.RasterCount * max(1, gdal.GetDataTypeSize(b1.DataType) // 8) / 1048576.0
        try:                                           # tests and tuning can lower the size limit
            min_mb = float(os.environ.get('RASTEROPT_RETILE_MIN_MB', self.RETILE_MIN_RAW_MB))
        except ValueError:
            min_mb = self.RETILE_MIN_RAW_MB
        if raw_mb < min_mb or bx < min(w, self.RETILE_MIN_BLOCK_W):
            return None
        win = [0, 0, w, h]
        gt = src_ds.GetGeoTransform(can_return_null=True)
        bounds = opts.get('outputBounds')
        if bounds and gt and not (gt[2] or gt[4]) and gt[1] > 0 and gt[5] < 0:
            import math
            pad = 4                                     # neighbours for bilinear / cubic resampling
            c0 = max(0, int(math.floor((bounds[0] - gt[0]) / gt[1])) - pad)
            c1 = min(w, int(math.ceil((bounds[2] - gt[0]) / gt[1])) + pad)
            r0 = max(0, int(math.floor((gt[3] - bounds[3]) / -gt[5])) - pad)
            r1 = min(h, int(math.ceil((gt[3] - bounds[1]) / -gt[5])) + pad)
            if c1 > c0 and r1 > r0:
                win = [c0, r0, c1 - c0, r1 - r0]
        feedback.pushInfo('  Re-tiling : source is stored in {}-px-wide blocks; copying {}x{} px to temporary '
                          'tiles first (much faster clipping)...'.format(bx, win[2], win[3]))
        fd, path = tempfile.mkstemp(prefix='~cog_clip_', suffix='.tif', dir=output_folder)
        os.close(fd)
        os.remove(path)
        leftovers.note(path)
        try:
            with self._threaded_reads():
                ds = gdal.Translate(path, src_ds, options=gdal.TranslateOptions(
                    format='GTiff', srcWin=win, creationOptions=list(tmp_co),
                    callback=self._progress_cb, callback_data=feedback))
            ok = ds is not None
            if ok:
                verify.keep_units(src_ds, ds)
            ds = None
        except Exception:
            ok = False
        if not ok or feedback.isCanceled():
            self._remove_all([path], None)
            if feedback.isCanceled():
                raise COGError('Cancelled by user while re-tiling the source.')
            feedback.pushInfo('  Re-tiling : failed - clipping straight from the source instead')
            return None
        return path

    @staticmethod
    def _on_source_grid(src_ds, retiled):
        """The re-tiled window placed back on the source's exact pixel grid (an in-memory VRT),
        so the warp sees the same origin and the clip line falls on the same pixels."""
        gt = src_ds.GetGeoTransform(can_return_null=True)
        if not gt or gt[2] or gt[4]:
            return gdal.Open(retiled), None
        vrt = '/vsimem/ro_retile_{}_{}.vrt'.format(os.getpid(), id(src_ds))
        w, h = src_ds.RasterXSize, src_ds.RasterYSize
        ds = gdal.BuildVRT(vrt, [retiled], options=gdal.BuildVRTOptions(
            outputBounds=(gt[0], gt[3] + h * gt[5], gt[0] + w * gt[1], gt[3]), xRes=gt[1], yRes=-gt[5]))
        if ds is None:
            return gdal.Open(retiled), None
        verify.keep_units(src_ds, ds)
        return ds, vrt

    @staticmethod
    def _threaded_reads():
        """Decode source blocks on all cores (GDAL_NUM_THREADS) for this thread only."""
        import contextlib

        @contextlib.contextmanager
        def ctx():
            setter = getattr(gdal, 'SetThreadLocalConfigOption', gdal.SetConfigOption)
            setter('GDAL_NUM_THREADS', 'ALL_CPUS')
            try:
                yield
            finally:
                setter('GDAL_NUM_THREADS', None)
        return ctx()

    # Measured on a 16004 x 16004 Float32 LZW strip raster, irregular polygon, 2 cores, warm cache:
    #   re-tile + warp (previous)          16.0 s
    #   crop to uncompressed tiles + mask   4.6 s  (crop 3.7 s, mask 1.0 s)
    # Masking compressed tiles in place took 10.9 s, so the temp file is uncompressed: it needs
    # the window's raw size on disk (12.8 GB for a 57721 x 55342 Float32 DSM) and is skipped
    # when the drive is short of that.
    @staticmethod
    def _mask_outside(out, path, layer, where, nodata):
        """Set every pixel whose centre lies outside the clip polygons to NoData, like
        gdal.Rasterize(inverse=True) over the whole raster, but window by window: windows
        whose pixel centres are all inside are not touched, windows all outside are filled
        without being read, and only windows the clip line crosses are rasterized.
        Returns (crossed, outside, inside) window counts, or None if it fell back to one
        whole-raster rasterize."""
        nb = out.RasterCount
        vds = gdal.OpenEx(path, gdal.OF_VECTOR)
        lyr = vds.GetLayerByName(layer) if vds is not None else None
        ropts = dict(burnValues=[nodata] * nb, bands=list(range(1, nb + 1)), inverse=True, layers=[layer])
        if where:
            ropts['where'] = where
        whole = None
        if lyr is not None:
            if where:
                lyr.SetAttributeFilter(where)
            for feat in lyr:
                g = feat.GetGeometryRef()
                if g is not None:
                    g = g.Clone()
                    whole = g if whole is None else whole.Union(g)
            lyr.ResetReading()
        try:
            win = max(256, int(os.environ.get('RASTEROPT_MASK_WIN', '1024')))
        except ValueError:
            win = 1024
        gt = out.GetGeoTransform()
        wkt = out.GetProjection()
        if whole is None or whole.IsEmpty() or gt[2] or gt[4]:
            if gdal.Rasterize(out, path, options=gdal.RasterizeOptions(**ropts)) is None:
                raise RuntimeError('masking returned nothing')
            return None
        from osgeo import ogr
        w, h = out.RasterXSize, out.RasterYSize
        dtype = out.GetRasterBand(1).DataType
        mem = gdal.GetDriverByName('MEM')
        fills = {}
        crossed = outside = inside = 0
        for y0 in range(0, h, win):
            wh = min(win, h - y0)
            for x0 in range(0, w, win):
                ww = min(win, w - x0)
                # the window's full pixel area: "inside" then means every pixel centre is at least
                # half a pixel from the clip line, so no centre lies on it
                xa, xb = gt[0] + x0 * gt[1], gt[0] + (x0 + ww) * gt[1]
                ya, yb = gt[3] + y0 * gt[5], gt[3] + (y0 + wh) * gt[5]
                ring = ogr.Geometry(ogr.wkbLinearRing)
                for px_, py_ in ((xa, ya), (xb, ya), (xb, yb), (xa, yb), (xa, ya)):
                    ring.AddPoint_2D(px_, py_)
                rect = ogr.Geometry(ogr.wkbPolygon)
                rect.AddGeometry(ring)
                if whole.Contains(rect):
                    inside += 1
                    continue
                # all outside: tested on the pixel centres, so a window that only touches the line counts
                cx = ogr.Geometry(ogr.wkbLinearRing)
                for px_, py_ in ((xa + gt[1] / 2, ya + gt[5] / 2), (xb - gt[1] / 2, ya + gt[5] / 2),
                                 (xb - gt[1] / 2, yb - gt[5] / 2), (xa + gt[1] / 2, yb - gt[5] / 2),
                                 (xa + gt[1] / 2, ya + gt[5] / 2)):
                    cx.AddPoint_2D(px_, py_)
                centres = ogr.Geometry(ogr.wkbPolygon)
                centres.AddGeometry(cx)
                if not whole.Intersects(centres):
                    key = (ww, wh)
                    if key not in fills:
                        f = mem.Create('', ww, wh, nb, dtype)
                        for b in range(1, nb + 1):
                            f.GetRasterBand(b).Fill(nodata)
                        fills = {key: f.ReadRaster()}       # keep one buffer: edge windows differ in size
                    out.WriteRaster(x0, y0, ww, wh, fills[key])
                    outside += 1
                    continue
                m = mem.Create('', ww, wh, nb, dtype)
                m.SetGeoTransform((gt[0] + x0 * gt[1], gt[1], 0.0, gt[3] + y0 * gt[5], 0.0, gt[5]))
                m.SetProjection(wkt)
                m.WriteRaster(0, 0, ww, wh, out.ReadRaster(x0, y0, ww, wh))
                if gdal.Rasterize(m, vds, options=gdal.RasterizeOptions(**ropts)) is None:
                    raise RuntimeError('masking returned nothing')
                out.WriteRaster(x0, y0, ww, wh, m.ReadRaster())
                m = None
                crossed += 1
        return crossed, outside, inside

    @staticmethod
    def _vector_in_raster_crs(path, layer, where, r_srs):
        """Copy the clip polygons into the raster's horizontal CRS, in memory. Returns the
        /vsimem/ path of a GeoPackage with one layer named "clip", or None."""
        srs = r_srs.Clone()
        strip = getattr(srs, 'StripVertical', None)      # GDAL 3.6+; older GDAL keeps the compound CRS
        if strip is not None and srs.IsCompound():
            strip()
        dst = '/vsimem/rasteropt_clip_{}.gpkg'.format(uuid.uuid4().hex)
        opts = dict(format='GPKG', layers=[layer], layerName='clip', dstSRS=srs.ExportToWkt(), reproject=True)
        # A straight edge in one CRS is a curve in another: a 6 km edge from UTM to longitude/latitude is off by
        # 0.3 m in the middle, 20 pixels of a 1.4 cm orthomosaic. Points are added along the edges first.
        try:
            vds = gdal.OpenEx(path, gdal.OF_VECTOR)
            e = vds.GetLayerByName(layer).GetExtent()
            span = max(e[1] - e[0], e[3] - e[2])
            if span > 0:
                opts['segmentizeMaxDist'] = span / 1000.0
            vds = None
        except Exception as exc:
            _log.debug('clip edges kept as they are: %s', exc)
        if where:
            opts['where'] = where
        try:
            out = gdal.VectorTranslate(dst, path, options=gdal.VectorTranslateOptions(**opts))
        except Exception:
            out = None
        if out is None:
            gdal.Unlink(dst)
            return None
        out = None
        return dst

    def _crop_and_mask(self, src_ds, path, layer, where, win, nodata, output_folder, feedback, n_poly,
                       layer_label=None):
        """Clip without a warp: copy the window to an uncompressed tiled temp GTiff, then burn
        NoData outside the polygons in place. Returns (dataset, tmp_path), or None to fall back."""
        c0, r0, c1, r1 = win
        nb = src_ds.RasterCount
        bps = max(1, gdal.GetDataTypeSize(src_ds.GetRasterBand(1).DataType) // 8)
        need_mb = (c1 - c0) * (r1 - r0) * nb * bps / 1048576.0
        # The temporary crop is kept ZSTD-1 compressed (lossless): less disk traffic, and the pyramids can then
        # be built on all threads. Measured on a 4.3 GB DSM: whole run 118 s against 156-159 s uncompressed.
        # RASTEROPT_CLIP_TEMP=raw keeps it uncompressed. The free-space check and the BigTIFF choice still use
        # the uncompressed size, since some data barely compresses.
        packed = (os.environ.get('RASTEROPT_CLIP_TEMP', '').lower() not in ('raw', 'uncompressed', 'none', '0')
                  and self._zstd_available())
        free_mb = self._free_disk_mb(output_folder)
        if free_mb is not None and free_mb < need_mb * 1.15 + 1024:
            feedback.pushInfo('  Clipping  : not enough free space for the fast clip ({:.1f} GB needed, '
                              '{:.1f} GB free) - using the slower one'.format(need_mb / 1024.0, free_mb / 1024.0))
            return None
        msg = ('  Clipping  : {} polygon(s) from "{}", outside NoData = {} (fast: crop {}x{} px, '
               'then mask; ' + ('up to ' if packed else '') + '{:.1f} GB temporary'
               + (', ZSTD-1 compressed' if packed else '') + ')...')
        feedback.pushInfo(msg.format(n_poly, layer_label or layer, nodata, c1 - c0, r1 - r0, need_mb / 1024.0))
        fd, tmp_path = tempfile.mkstemp(prefix='~cog_clip_', suffix='.tif', dir=output_folder)
        os.close(fd)
        os.remove(tmp_path)
        leftovers.note(tmp_path)
        co = ['TILED=YES', 'BLOCKXSIZE=512', 'BLOCKYSIZE=512', 'BIGTIFF=YES' if need_mb > 3500 else 'BIGTIFF=IF_SAFER']
        if packed:
            co += ['COMPRESS=ZSTD', 'ZSTD_LEVEL=1', 'NUM_THREADS=ALL_CPUS']
        err = None
        t_c = time.time()
        try:
            with self._threaded_reads():
                out = gdal.Translate(tmp_path, src_ds, options=gdal.TranslateOptions(
                    format='GTiff', srcWin=[c0, r0, c1 - c0, r1 - r0], creationOptions=co,
                    noData=nodata, callback=self._progress_cb, callback_data=feedback))
            if out is None:
                raise RuntimeError('crop returned nothing')
            verify.keep_units(src_ds, out)
            out = None
            feedback.pushInfo('  Clip crop : {}'.format(self._fmt_time(time.time() - t_c)))
            t_c = time.time()
            if feedback.isCanceled():
                raise RuntimeError('cancelled')
            out = gdal.Open(tmp_path, gdal.GA_Update)
            stats = self._mask_outside(out, path, layer, where, nodata)
            out.FlushCache()
            out = None
            feedback.pushInfo('  Clip mask : {}{}'.format(self._fmt_time(time.time() - t_c), (
                ' ({} of {} windows on the clip line rasterized, {} outside filled, {} inside untouched)'.format(
                    stats[0], sum(stats), stats[1], stats[2]) if stats else '')))
            out = gdal.Open(tmp_path)
        except Exception as exc:
            out = None
            err = exc
        if err is not None or feedback.isCanceled():
            self._remove_all([tmp_path], None)
            if feedback.isCanceled():
                raise COGError('Cancelled by user during clip.')
            feedback.pushInfo('  Clipping  : fast clip failed ({}) - using the slower one'.format(err))
            return None
        feedback.pushInfo('  {:<10}: -> {}x{} px, {} bands'.format(
            'Clip', out.RasterXSize, out.RasterYSize, out.RasterCount))
        return out, tmp_path
