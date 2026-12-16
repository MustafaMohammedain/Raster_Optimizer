# -*- coding: utf-8 -*-
"""The one place that decides how a COG is encoded.

``cog.py`` (the writer) and ``inspector.estimate_output`` (the size estimate)
both call these functions, so an estimate always uses exactly the settings the
writer will use. No GDAL import here: everything works on plain values.
"""
from .cog_base import EFFORT_LEVELS, LERC_NAMES, LOSSY
from .compress import resolve_predictor


def effort_level(compress, effort):
    """Compression level for an effort name (None for codecs without a level)."""
    if effort not in ('fast', 'balanced', 'max'):
        effort = 'balanced'
    return EFFORT_LEVELS.get(compress, {}).get(effort)


def cog_predictor(compress, dtype_name, has_color_table=False, nbits=None):
    """TIFF PREDICTOR for the COG writer, or None (lossy, LERC and palette/1-bit have none)."""
    if compress in LOSSY or compress in LERC_NAMES:
        return None
    predictor, _ = resolve_predictor('auto', dtype_name, has_color_table=has_color_table, nbits=nbits)
    return None if predictor == '1' else predictor


def cog_creation_options(compress, predictor=None, level=None, jpeg_quality=75, max_z_error=0.0,
                         blocksize=512, bigtiff='IF_SAFER', threads='ALL_CPUS', sparse_tiles=False,
                         overviews='ignore', resampling='AVERAGE',
                         overview_compress_ok=True, overview_mze_ok=True):
    """Options for ``gdal.GetDriverByName('COG').CreateCopy``.

    ``overviews``: 'none' (no pyramid), 'force' (use the source's own) or
    'ignore' (build them while writing). With 'force', OVERVIEW_COMPRESS is left
    out on purpose: giving it makes GDAL silently discard the existing overviews.
    """
    opts = [
        'COMPRESS={}'.format(compress),
        'BIGTIFF={}'.format(bigtiff),
        'BLOCKSIZE={}'.format(blocksize),
        'NUM_THREADS={}'.format(threads),
    ]
    if predictor:
        opts.append('PREDICTOR={}'.format(predictor))
    if level:
        opts.append('LEVEL={}'.format(level))
    elif compress in LOSSY and jpeg_quality != 75:
        opts.append('QUALITY={}'.format(jpeg_quality))
    if compress in LERC_NAMES:
        opts.append('MAX_Z_ERROR={:g}'.format(max_z_error))
    if sparse_tiles:
        opts.append('SPARSE_OK=TRUE')
    if overviews == 'none':
        opts.append('OVERVIEWS=NONE')
    elif overviews == 'force':
        opts.append('OVERVIEWS=FORCE_USE_EXISTING')
    else:
        opts.append('OVERVIEWS=IGNORE_EXISTING')
        opts.append('OVERVIEW_RESAMPLING={}'.format(resampling))
        # OVERVIEW_COMPRESS is the COG driver's option (GDAL 3.6+); older GDAL
        # lets the overviews inherit COMPRESS.
        if overview_compress_ok:
            opts.append('OVERVIEW_COMPRESS={}'.format(
                compress if (compress in LOSSY or compress in LERC_NAMES) else
                'ZSTD' if compress == 'ZSTD' else 'DEFLATE'))
            if compress in LERC_NAMES and overview_mze_ok:
                opts.append('MAX_Z_ERROR_OVERVIEW={:g}'.format(max_z_error))
    return opts


def tile_encode_options(compress, level=None, predictor=None, jpeg_quality=75, max_z_error=0.0,
                        blocksize=512, band_count=1, alpha_last=False):
    """GTiff options + translate kwargs that encode a sample tile the way the COG writer does.

    Derived from the same settings ``cog_creation_options`` receives (the COG
    driver writes a tiled GTiff with these per-tile settings). Returns
    ``(options, translate_kwargs)``.
    """
    opts = ['COMPRESS={}'.format(compress), 'TILED=YES',
            'BLOCKXSIZE={}'.format(blocksize), 'BLOCKYSIZE={}'.format(blocksize),
            'NUM_THREADS=1']
    kw = {}
    if predictor:
        opts.append('PREDICTOR={}'.format(predictor))
    if compress in ('DEFLATE', 'LERC_DEFLATE') and level:
        opts.append('ZLEVEL={}'.format(level))
    if compress in ('ZSTD', 'LERC_ZSTD') and level:
        opts.append('ZSTD_LEVEL={}'.format(level))
    if compress in LERC_NAMES:
        opts.append('MAX_Z_ERROR={:g}'.format(max_z_error))
    if compress == 'JPEG':
        opts.append('JPEG_QUALITY={}'.format(jpeg_quality))
        if band_count == 3 or (band_count == 4 and alpha_last):
            opts.append('PHOTOMETRIC=YCBCR')
        if band_count == 4 and alpha_last:
            kw = dict(bandList=[1, 2, 3], maskBand=4)
        elif band_count == 4:
            opts.append('PHOTOMETRIC=MINISBLACK')
    elif compress == 'WEBP':
        opts.append('WEBP_LEVEL={}'.format(jpeg_quality))
    return opts, kw
