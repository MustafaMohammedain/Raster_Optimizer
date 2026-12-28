# -*- coding: utf-8 -*-
"""Small helpers of the COG engine: capability checks, temp files, progress, formatting. Part of COGConverter (see cog.py).

Runs inside the GDAL engine subprocess; ``gdal`` is injected by ``rasteropt.worker``."""
import os
import tempfile
import time

from . import cog_parts, image_clip, leftovers, parts_size, pyramid, verify
from .cog_base import COGError, LOSSY
from .common import TEMP_MARKERS, drive_kind, file_size_bytes

gdal = None             # injected by rasteropt.worker inside the engine subprocess


class HelperMixin:

    @staticmethod
    def _zstd_available():
        """True if the GDAL build supports ZSTD compression for GTiff/COG."""
        drv = gdal.GetDriverByName('GTiff')
        if drv is None:
            return False
        opt_list = drv.GetMetadataItem('DMD_CREATIONOPTIONLIST') or ''
        return 'ZSTD' in opt_list

    @staticmethod
    def _cog_option_supported(name):
        """True if the COG driver lists `name` as a creation option."""
        drv = gdal.GetDriverByName('COG')
        opt_list = (drv.GetMetadataItem('DMD_CREATIONOPTIONLIST') or '') if drv else ''
        return "name='{}'".format(name) in opt_list

    @staticmethod
    def _auto_levels(width, height, blocksize):
        """
        Full-pyramid overview levels: halve until the largest dimension of
        the smallest overview fits within one tile.
        Example: 78209x109348 @512 -> [2, 4, 8, 16, 32, 64, 128, 256]
        """
        levels = []
        factor = 2
        while max(width, height) // factor > blocksize:
            levels.append(factor)
            factor *= 2
        return levels or [2]

    @staticmethod
    def _remove_tmp_output(tmp_out):
        """Remove a temporary COG and the staging files GDAL writes next to it."""
        for side in ('', '.ovr.tmp', '.msk.ovr.tmp', '.aux.xml', '.msk', '.ovr'):
            p = tmp_out + side
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    @staticmethod
    def _remove_all(paths, feedback):
        for p in paths:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError as exc:
                    if feedback is not None:
                        feedback.pushInfo('  Note: could not remove {}: {}'.format(
                            os.path.basename(p), exc))

    @staticmethod
    def _stage(feedback, text, step=None, steps=None):
        """``step`` of ``steps``: only for large rasters, whose steps are known and take long."""
        set_stage = getattr(feedback, 'setStage', None)
        if set_stage:
            set_stage(text)
        set_step = getattr(feedback, 'set_step', None)
        if set_step and steps:
            set_step(step, steps)

    def _write_progress(self, output_path, feedback):
        """
        Progress callback for the COG write that also reports the stage.
        GDAL gives one percentage for the whole write; the stage is read from
        the temporary files its COG driver leaves next to the output:
          <out>.msk.ovr.tmp  -> transparency-mask overviews (RGBA input)
          <out>.ovr.tmp      -> image overviews
          <out> (rewritten)  -> final COG: full-resolution tiles + overviews
        """
        t_start = time.time()
        msk, ovr = output_path + '.msk.ovr.tmp', output_path + '.ovr.tmp'
        last = [0.0]

        def written():
            try:
                return os.path.getmtime(output_path) >= t_start - 1
            except OSError:
                return False

        def cb(complete, message, data):
            now = time.time()
            if now - last[0] > 0.4:
                last[0] = now
                self._stage(feedback,
                            'Writing COG' if written() else
                            'Building overviews' if os.path.exists(ovr) else
                            'Building mask overviews' if os.path.exists(msk) else
                            'Preparing COG write')
            return self._progress_cb(complete, message, feedback)
        return cb

    def _work_folder(self, output_folder, need_mb, feedback):
        """Where the temporary rasters of one file go: the folder set by the user, else a local one when the output is
        on a network drive and there is room for ``need_mb``, else next to the output."""
        chosen = (self._cfg.get('temp_folder') or '').strip()
        if not chosen and drive_kind(output_folder) != 'network':
            return output_folder
        folder = os.path.normpath(chosen) if chosen else os.path.join(tempfile.gettempdir(), 'raster_optimizer')
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            if chosen:
                raise COGError('The temporary folder cannot be used: {}'.format(exc))
            return output_folder
        self._remove_leftovers(folder)
        if chosen:
            feedback.pushInfo('  Temporary : {}'.format(folder))
            return folder
        free = self._free_disk_mb(folder)
        if drive_kind(folder) == 'network' or free is None or free < need_mb + 5120:
            feedback.pushInfo('  Temporary : next to the output, on the network drive ({:.0f} MB free on the local drive, up to {:.0f} MB '
                              'may be needed)'.format(free or 0, need_mb))
            return output_folder
        feedback.pushInfo('  Temporary : {} (the output is on a network drive)'.format(folder))
        return folder

    @staticmethod
    def _remove_leftovers(folder, days=2):
        """Delete temporary rasters that a run ended by force left in a folder of temporary files."""
        try:
            for name in os.listdir(folder):
                path = os.path.join(folder, name)
                if any(name.startswith(m) for m in TEMP_MARKERS if m.startswith('~')) and time.time() - os.path.getmtime(path) > days * 86400:
                    os.remove(path)
        except OSError:
            pass

    def _check_space(self, src_ds, parts, options, compress, blocksize, sparse, input_path, work_folder, output_folder, feedback):
        """Measure what a very large image will take before its long steps start, and stop when it cannot fit. Returns the
        folder for the temporary files: ``work_folder``, or one on another local drive when that one is too full."""
        n = src_ds.RasterCount
        cutter = image_clip.Cutter(src_ds, None, image_clip.heights(src_ds))
        try:
            got = parts_size.measure(cutter, [(r, False) for r in parts['rects']], (src_ds.RasterXSize, src_ds.RasterYSize), 1024, blocksize,
                                     options, compress == 'JPEG', [src_ds.GetRasterBand(i + 1).GetColorInterpretation() for i in range(n)],
                                     sparse=sparse, zstd=self._zstd_available())
        except Exception as exc:
            feedback.pushInfo('  Space     : not measured ({})'.format(exc))
            return work_folder
        finally:
            cutter.close()
        gb = lambda n: '{:.1f} GB'.format(n / 1024.0 ** 3) if n >= 1024 ** 3 else '{:.0f} MB'.format(n / 1024.0 ** 2)
        free = self._free_disk_mb(output_folder)
        drive = lambda path: os.path.normcase(os.path.splitdrive(os.path.abspath(path))[0])
        same = drive(work_folder) == drive(output_folder)
        feedback.pushInfo('  Space     : the output takes about {} ({} of it empty tiles), its overviews need about {} for a while{}'.format(
            gb(got['bytes']), gb(got['empty_bytes']), gb(got['temp_bytes']), '' if free is None else '; {} free'.format(gb(free * 1048576.0))))
        room = lambda folder: (self._free_disk_mb(folder) or 0) * 1048576.0
        if same and free is not None and room(output_folder) < (got['bytes'] + got['temp_bytes']) * 1.15:
            # the overviews can wait on another drive of this PC: where the original is, or where Windows keeps such files
            others = [f for f in (os.path.join(tempfile.gettempdir(), 'raster_optimizer'), os.path.dirname(os.path.abspath(input_path)))
                      if drive(f) != drive(output_folder) and drive_kind(f) != 'network']
            for folder in others:
                try:
                    os.makedirs(folder, exist_ok=True)
                except OSError:
                    continue
                if room(folder) >= got['temp_bytes'] * 1.15 + (5 << 30) and room(output_folder) >= got['bytes'] * 1.02:
                    feedback.pushInfo('  Temporary : {} ({} is too full for them)'.format(folder, output_folder))
                    work_folder, same = folder, False
                    break
        for folder, need in ([(output_folder, got['bytes'] + got['temp_bytes'])] if same else
                             [(output_folder, got['bytes']), (work_folder, got['temp_bytes'])]):
            free = self._free_disk_mb(folder)
            if free is None:
                continue
            if free * 1048576.0 < need * 0.85:
                raise COGError('Not enough free space in {}: about {} needed, {} free.{}'.format(
                    folder, gb(need), gb(free * 1048576.0),
                    '' if sparse or got['empty_bytes'] < need * 0.2 else ' {} of that is for empty tiles: turn on "Sparse empty tiles" '
                    'to leave them out, if only GDAL-based programs such as QGIS will read the file.'.format(gb(got['empty_bytes']))))
            if free * 1048576.0 < need * 1.15:
                feedback.pushInfo('  WARNING: this may not fit: about {} needed in {}, {} free'.format(gb(need), folder, gb(free * 1048576.0)))
        # The finished tiles can wait in the temporary folder, so that the source is read once (cog_parts.Ready). Not
        # through the network, and not where the source is on the same drive and writing and reading them takes longer.
        if os.environ.get('RASTEROPT_COG_PARTS', '1') == '0' or blocksize > 2 * pyramid.WINDOW or drive_kind(work_folder) == 'network' or (
                drive(work_folder) == drive(input_path) and compress not in LOSSY
                and 2 * got['ready_bytes'] > file_size_bytes(input_path)):
            return work_folder
        free, need = self._free_disk_mb(work_folder), got['temp_bytes'] + (got['bytes'] if same else 0) + got['ready_bytes']
        parts['once'] = free is not None and free * 1048576.0 >= need * 1.15
        feedback.pushInfo('  Reading   : ' + (
            'once, the finished tiles (about {}) wait in the temporary folder'.format(gb(got['ready_bytes'])) if parts['once'] else
            'twice, for the overviews and for the full size ({} of free space would make it once)'.format(gb(need * 1.15))))
        return work_folder

    def _write_parts(self, path, parts, options, sparse, feedback):
        """Write the COG with cog_parts.py. False when the COG driver has to do it."""
        if os.environ.get('RASTEROPT_COG_PARTS', '1') == '0':
            feedback.pushInfo('  Tiles     : written by GDAL (RASTEROPT_COG_PARTS=0)')
            return False
        steps = getattr(self._tl, 'steps', None)
        self._stage(feedback, 'Writing COG', steps and steps - 1, steps)
        self._progress_cb(0, '', feedback)
        try:
            facts = cog_parts.write(path, options=options, sparse=sparse, cancelled=feedback.isCanceled,
                                    progress=lambda part: self._progress_cb(part, '', feedback), **parts['written'])
        except verify.NoDataChanged:
            raise
        except Exception as exc:
            feedback.pushInfo('  Tiles     : written by GDAL ({})'.format(exc))
            self._remove_all([path], None)
            return False
        finally:
            if parts['written'].get('ready'):
                parts['written']['ready'].remove()
        if facts:
            feedback.pushInfo('  Tiles     : {:,} with image, {:,} empty ones {}'.format(
                facts['encoded'], facts['empty'], 'left out' if sparse else
                'copied ({:,.0f} MB in all)'.format(facts['empty'] * facts['blank'] / 1048576.0)))
            if facts['again']:
                feedback.pushInfo('  Reading   : {:,} of {:,} squares read again'.format(facts['again'], facts['squares']))
        return True

    def _own_pyramid(self, src_ds, parts, compress, blocksize, resampling, thread_val, output_folder, cleanup, feedback, options, exact=False):
        """Build the overviews with pyramid.py. Returns the dataset to write, or None to let the COG driver do it."""
        threads = 1 if str(thread_val) == '1' else os.cpu_count() or 1
        threads = max(1, min(threads, 64, int((getattr(self, '_avail_mb', None) or 4096) // 400)))
        fd, prefix = tempfile.mkstemp(prefix='~cog_clip_', suffix='_level', dir=output_folder)
        os.close(fd)
        os.remove(prefix)
        w, h, n = src_ds.RasterXSize, src_ds.RasterYSize, src_ds.RasterCount
        sizes = pyramid.level_sizes(w, h, blocksize)
        files = ['{}{}.tif'.format(prefix, i + 1) for i in range(len(sizes))]
        self._tl.tmps += files + [prefix + '.tiles']
        leftovers.note(*files, prefix + '.tiles')
        cleanup += files + [prefix + '.tiles']
        dtype, ready, nodata = src_ds.GetRasterBand(1).DataType, None, image_clip.heights(src_ds)
        try:
            xml = src_ds.GetMetadata('xml:VRT')[0]
            if parts.get('once'):
                ready = cog_parts.Ready(prefix + '.tiles', xml, n, gdal.GetDataTypeName(dtype), compress == 'JPEG', parts['rects'],
                                        blocksize, options, nodata, exact)
            made = pyramid.build(xml, w, h, n, dtype, parts['rects'], blocksize, resampling, prefix, threads=threads,
                                 zstd=self._zstd_available(), on_off=compress == 'JPEG',
                                 cancelled=lambda: feedback.isCanceled() or bool(ready and ready.moved),
                                 progress=lambda part: self._progress_cb(part, '', feedback), seen=ready and ready.take,
                                 nodata=nodata)
            if ready and ready.moved:
                raise ready.moved
            if made is None:
                raise COGError('Cancelled by user while building overviews.')
            view, _helpers = pyramid.attach(xml, made, sizes, n, gdal.GetDataTypeName(dtype), compress == 'JPEG',
                                            '/vsimem/' + os.path.basename(prefix))
            out = gdal.Open(view)
            parts['written'] = dict(xml=xml, files=made, bands=n, dtype_name=gdal.GetDataTypeName(dtype),
                                    as_mask=compress == 'JPEG', rects=parts['rects'], blocksize=blocksize, threads=threads, ready=ready,
                                    nodata=nodata, exact=exact)
        except (COGError, verify.NoDataChanged):
            raise
        except Exception as exc:
            feedback.pushInfo('  Pyramid   : left to GDAL ({})'.format(exc))
            return None
        finally:
            if ready:
                ready.done()
        if ready and ready.problem:
            feedback.pushInfo('  Reading   : the finished tiles could not be kept ({}), so the source is read again'.format(ready.problem))
        feedback.pushInfo('  Pyramid   : {} levels, only where there is image, {} windows at a time, {:.0f} MB temporary{}'.format(
            len(made), threads, sum(self._file_mb(f) for f in made),
            ' and {:.0f} MB of finished tiles'.format(ready.end / 1048576.0) if ready and not ready.problem else ''))
        return out

    @staticmethod
    def _progress_cb(complete, message, feedback):
        """
        GDAL progress -> GUI progress bar.
        Returns 0 (abort the GDAL operation) when the user has cancelled.
        """
        if feedback is not None:
            feedback.setProgress(int(complete * 100))
            set_part = getattr(feedback, 'set_part', None)
            if set_part:
                set_part(complete)
            if feedback.isCanceled():
                return 0
        return 1

    @staticmethod
    def _file_mb(path):
        return file_size_bytes(path) / (1024.0 * 1024.0)

    def _step_done(self, feedback, label, secs):
        """Log how long one step of a file took, right when it ends."""
        feedback.pushInfo('  {:<10}: {} took {}'.format('Time', label, self._fmt_time(secs)))

    @staticmethod
    def _fmt_time(secs):
        if secs >= 3600:
            return '{}h {}m {:.0f}s'.format(
                int(secs // 3600), int((secs % 3600) // 60), secs % 60)
        if secs >= 60:
            return '{}m {:.1f}s'.format(int(secs // 60), secs % 60)
        return '{:.2f}s'.format(secs)

    @staticmethod
    def _dtype_name(code):
        return {
            0: 'Unknown',   1: 'Byte/uint8',  2: 'UInt16',
            3: 'Int16',     4: 'UInt32',       5: 'Int32',
            6: 'Float32',   7: 'Float64',      8: 'CInt16',
            9: 'CInt32',   10: 'CFloat32',    11: 'CFloat64',
            12: 'UInt64',  13: 'Int64',       14: 'Int8',
        }.get(code, 'Unknown')
