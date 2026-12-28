"""The interface in a real browser: what a person sees must be what gets written.

Starts the app's own server, opens it in headless Chromium, clicks through the workspaces and reads the
written files back with GDAL. Needs a GDAL environment (found as the app finds it) and Playwright:

    pip install playwright
    playwright install chromium
    pytest tests/browser

Skipped when either is missing. RASTEROPT_SCREENSHOTS=folder also saves a picture of each step.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
from rasteropt import common, engine  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

READ = r"""
import json, sys
from osgeo import gdal
gdal.UseExceptions()
out = {}
for p in sys.argv[1:]:
    ds = gdal.Open(p)
    b, ims = ds.GetRasterBand(1), ds.GetMetadata('IMAGE_STRUCTURE')
    out[p] = dict(codec=ims.get('COMPRESSION', 'NONE').replace('YCbCr ', ''), layout=ims.get('LAYOUT'), nodata=b.GetNoDataValue(),
                  max_error=float(ims.get('MAX_Z_ERROR') or 0), block=b.GetBlockSize(), overviews=b.GetOverviewCount(),
                  mask=bool(b.GetMaskFlags() & gdal.GMF_PER_DATASET))
print(json.dumps(out))
"""


# What lies on something else, is cut off, or sticks out of its button in the window as it is now.
LAYOUT_FAULTS = r"""() => {
  const seen = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; };
  const shown = (r, e) => {                                // the part that its scroll boxes leave visible
    const b = { l: Math.max(0, r.left), t: Math.max(0, r.top), r: Math.min(innerWidth, r.right), b: Math.min(innerHeight, r.bottom) };
    for (let p = e; p; p = p.parentElement) if (getComputedStyle(p).overflowX !== 'visible') {
      const q = p.getBoundingClientRect();
      b.l = Math.max(b.l, q.left); b.t = Math.max(b.t, q.top); b.r = Math.min(b.r, q.right); b.b = Math.min(b.b, q.bottom);
    }
    return b;
  };
  const onTop = (b, e) => document.elementsFromPoint((b.l + b.r) / 2, (b.t + b.b) / 2).includes(e);
  const items = [], faults = [], texts = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) {
    const n = texts.currentNode, e = n.parentElement, name = n.textContent.trim().slice(0, 40);
    if (!name || /SCRIPT|STYLE|OPTION/.test(e.tagName) || !seen(e)) continue;
    const range = document.createRange(); range.selectNodeContents(n);
    const r = range.getBoundingClientRect(), b = shown(r, e), button = e.closest('button')?.getBoundingClientRect();
    if (b.r - b.l < 2 || b.b - b.t < 3 || !onTop(b, e)) continue;
    items.push([name, b, e]);
    if (button && (r.left < button.left - 1 || r.right > button.right + 1)) faults.push(name + ' is wider than its button');
  }
  for (const e of document.querySelectorAll('.qrow .codec')) if (seen(e)) items.push(['plan ' + e.textContent, shown(e.getBoundingClientRect(), e), e]);
  for (const e of document.querySelectorAll('button')) {
    if (!seen(e)) continue;
    const r = e.getBoundingClientRect(), b = shown(r, e), name = e.getAttribute('aria-label') || e.textContent.trim();
    if (!e.closest('.recipe') && b.b > b.t && b.r - b.l < r.width - 2) faults.push(name + ' is cut off');
    const icon = e.querySelector('svg');
    if (!icon || !seen(icon)) continue;
    const i = shown(icon.getBoundingClientRect(), icon);
    if (i.r - i.l > 3 && onTop(i, e)) items.push(['icon of ' + name, i, icon]);
  }
  items.forEach(([n1, a, e1], i) => items.slice(i + 1).forEach(([n2, b, e2]) => {
    if (e1 !== e2 && Math.min(a.r, b.r) - Math.max(a.l, b.l) > 2 && Math.min(a.b, b.b) - Math.max(a.t, b.t) > 3) faults.push(n1 + ' lies on ' + n2);
  }));
  if (document.documentElement.scrollWidth > innerWidth) faults.push('the page is wider than the window');
  return [...new Set(faults)];
}"""


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class TestInterface(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eng = engine.find_best_engine()
        if not cls.eng or not cls.eng["info"].get("cog_lerc_deflate"):
            raise unittest.SkipTest("no GDAL with LERC")
        cls.tmp = tempfile.mkdtemp(prefix="ro_browser_")
        subprocess.run([cls.eng["python"], str(Path(__file__).parent / "make_rasters.py"), cls.tmp], check=True,
                       env=cls.eng.get("env"), timeout=300)
        home = os.path.join(cls.tmp, "home")                 # settings and logs of this test only
        os.makedirs(home)
        env = dict(os.environ, HOME=home, APPDATA=home, XDG_CONFIG_HOME=home)
        cls.app = subprocess.Popen([sys.executable, "-u", "-m", "rasteropt", "--no-browser", "--port", "0"], cwd=ROOT, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        cls.addClassCleanup(cls._stop)
        url = None
        for line in cls.app.stdout:
            found = re.search(r"http://127\S+t=\S+", line)
            if found:
                url = found.group(0)
                break
        if not url:
            raise AssertionError("the app did not start")
        cls.play = sync_playwright().start()
        cls.addClassCleanup(cls.play.stop)
        try:
            cls.browser = cls.play.chromium.launch()
        except Exception as exc:
            raise unittest.SkipTest("Chromium is not installed: {}".format(str(exc).splitlines()[0]))
        cls.addClassCleanup(cls.browser.close)
        cls.url = url

    @classmethod
    def _stop(cls):
        cls.app.terminate()
        cls.app.wait(20)
        cls.app.stdout.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.page = self.browser.new_page(viewport=dict(width=1400, height=950))
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.goto(self.url)
        self.page.wait_for_function("S.engine && S.queueRestored", timeout=120000)
        # a new page brings back the rasters of the last run: let that happen before the list is cleared
        self.js("""async () => { await pollOnce(); for (let i = 0; i < 40 && S.job && !S.files.length; i++) await new Promise(r => setTimeout(r, 50)); }""")
        self.js("""() => { S.files = []; S.fileOwn = {}; S.form = { ...DEFAULT_FORM }; switchMode('cog');
                           syncFormToDom(); renderQueue(); }""")

    def tearDown(self):
        shots = os.environ.get("RASTEROPT_SCREENSHOTS")
        if shots:
            os.makedirs(shots, exist_ok=True)
            self.page.screenshot(path=os.path.join(shots, self.id().rpartition(".")[2] + ".png"))
        self.assertEqual(self.errors, [], "errors in the page")

    # ── helpers ───────────────────────────────────────────────────────────────
    def js(self, code, arg=None):
        return self.page.evaluate(code, arg)

    def add(self, *names):
        paths = [os.path.join(self.tmp, n + ".tif") for n in names]
        self.js("p => addPaths(p)", paths)
        self.page.wait_for_function("n => S.files.filter(x => S.finfo[fkey(x.path)]).length >= n", arg=len(names), timeout=120000)

    def plan(self):
        """{raster: codec shown in the Output plan column}"""
        return self.js("""() => Object.fromEntries([...document.querySelectorAll('#fileList .qrow')].map(r =>
            [r.querySelector('.q-plan .codec')?.closest('.qrow').textContent.match(/([\\w]+)\\.tif/)[1],
             r.querySelector('.q-plan .codec').textContent]))""")

    def run_batch(self):
        """Press the run button, wait for the end. Returns ({raster: status}, {raster: what the file holds})."""
        out = tempfile.mkdtemp(dir=self.tmp)
        self.js("o => { S.form.output_folder = o; S.form.if_exists = 'overwrite'; syncFormToDom(); renderRunState(); }", out)
        before = self.js("() => S.job?.log_file || S.job?.started || ''")
        self.page.click("#btnRun")
        self.page.wait_for_function(
            "p => S.job && (S.job.log_file || S.job.started || '') !== p && !jobActive() && !S.runPlan.length",
            arg=before, timeout=180000)
        self.page.wait_for_function("() => S.job.results.length >= Object.keys(S.runForms).length && !jobActive()", timeout=180000)    # every group
        time.sleep(0.3)
        rows = self.js("() => S.job.results")
        self.js("() => setWsTab('setup')")
        done = {r["name"][:-4]: r for r in rows}
        paths = [r["output"] for r in rows if r["status"] == "OK"]
        res = subprocess.run([self.eng["python"], "-c", READ, *paths], capture_output=True, text=True, env=self.eng.get("env"), timeout=300)
        self.assertEqual(res.returncode, 0, res.stderr)
        read = json.loads(res.stdout)
        return {n: r["status"] for n, r in done.items()}, {n: read[r["output"]] for n, r in done.items() if r["status"] == "OK"}

    @staticmethod
    def label(codec):
        return {"LERC_DEFLATE": "LERC+DEFLATE", "WEBP": "WebP"}.get(codec, codec)

    # ── tests ─────────────────────────────────────────────────────────────────
    def test_auto_route_writes_the_codec_it_shows(self):
        names = ("rgb", "rgba", "rgb_nir", "dem_m", "dem_ft", "classes", "mask")
        self.add(*names)
        for quality, rgb, dem in (("lossless", "ZSTD", "ZSTD"), ("lossy", "JPEG", "LERC_DEFLATE")):
            with self.subTest(quality=quality):
                self.js("q => { S.form.auto_route = true; S.form.quality_mode = q; syncFormToDom(); renderQueue(); }", quality)
                shown = self.plan()
                status, files = self.run_batch()
                self.assertEqual(set(status.values()), {"OK"}, status)
                want = dict(rgb=rgb, rgba=rgb, rgb_nir="ZSTD", dem_m=dem, dem_ft=dem, classes="DEFLATE", mask="DEFLATE")
                self.assertEqual({n: f["codec"] for n, f in files.items()}, want)
                self.assertEqual(shown, {n: self.label(c) for n, c in want.items()})
                if quality == "lossy":
                    self.assertAlmostEqual(files["dem_m"]["max_error"], 0.01)
                    self.assertAlmostEqual(files["dem_ft"]["max_error"], 0.01 / 0.3048, places=6)
                    self.assertIn("1 cm", self.page.text_content("#autoDemRule"))

    def test_presets_write_what_their_tile_says(self):
        for mode in ("cog", "compress"):
            for preset, raster in (("ortho", "rgb"), ("dem", "dem_m"), ("dem_lossy", "dem_m"), ("thematic", "classes"),
                                   ("archive", "rgb")):
                with self.subTest(mode=mode, preset=preset):
                    self.js("m => { S.files = []; switchMode(m); renderQueue(); }", mode)
                    self.add(raster)
                    self.js("p => { applyPreset(p); syncFormToDom(); renderQueue(); }", preset)
                    self.assertEqual(self.js("() => activePreset()"), preset)
                    want = self.js("([p, m]) => PRESETS[p][m]", [preset, mode])
                    status, files = self.run_batch()
                    self.assertEqual(status[raster], "OK")
                    got = files[raster]
                    self.assertEqual(got["codec"], want["compression"])
                    self.assertEqual(got["layout"], "COG" if mode == "cog" else None)
                    if mode == "cog":
                        self.assertEqual(got["block"], [want["blocksize"]] * 2)
                        self.assertGreater(got["overviews"], 0)
                    if preset == "dem_lossy":
                        self.assertAlmostEqual(got["max_error"], 0.01)

    def test_a_codec_that_cannot_hold_a_raster_is_blocked(self):
        self.add("dem_m", "mask", "rgb")
        for mode in ("cog", "compress"):
            for codec, blocked in (("JPEG", {"dem_m", "mask"}), ("LERC_DEFLATE", {"mask"})):
                with self.subTest(mode=mode, codec=codec):
                    self.js("""([m, c]) => { switchMode(m); Object.assign(S.form, { auto_route: false, type_chosen: true, compression: c,
                               quality_mode: 'lossy', max_z_error: 1, max_z_error_unit: 'cm' }); syncFormToDom(); renderQueue(); }""", [mode, codec])
                    status, files = self.run_batch()
                    self.assertEqual({n for n in ("dem_m", "mask", "rgb") if status.get(n) != "OK"}, blocked, status)
                    self.assertTrue(all(f["codec"] == codec for f in files.values()))

    def test_max_error_in_cm_or_in_the_rasters_units(self):
        self.add("dem_ft")
        self.page.click('#segQual button[data-v="lossy"]')
        self.js("() => { const d = $('#f_max_z_error').closest('details'); if (d) d.open = true; }")
        self.assertEqual(self.js("() => [S.form.compression, S.form.max_z_error, S.form.max_z_error_unit]"), ["LERC_DEFLATE", 1, "cm"])
        self.assertIn("0.0328 ft", self.page.text_content("#mzeWhisper"))
        _status, files = self.run_batch()
        self.assertAlmostEqual(files["dem_ft"]["max_error"], 0.01 / 0.3048, places=6)
        self.page.select_option("#f_max_z_error_unit", "file")
        self.assertEqual(self.js("() => S.form.max_z_error"), 0.01)
        _status, files = self.run_batch()
        self.assertAlmostEqual(files["dem_ft"]["max_error"], 0.01)

    def test_exact_nodata_edges(self):
        self.add("rgb_nodata")
        self.js("() => { applyPreset('ortho'); syncFormToDom(); renderQueue(); const d = $('#rowNodataMask').closest('details'); if (d) d.open = true; }")
        self.assertIn("NoData edges", self.page.text_content("#fileList"))
        self.assertTrue(self.page.is_visible("#rowNodataMask"))
        _status, files = self.run_batch()
        self.assertEqual((files["rgb_nodata"]["nodata"], files["rgb_nodata"]["mask"]), (0, False))
        self.page.click("#rowNodataMask .switch")
        self.assertNotIn("NoData edges", self.page.text_content("#fileList"))
        _status, files = self.run_batch()
        self.assertEqual((files["rgb_nodata"]["nodata"], files["rgb_nodata"]["mask"]), (None, True))

    def test_one_raster_with_its_own_settings(self):
        self.add("rgb", "dem_m")
        self.js("() => { S.form.auto_route = true; S.form.quality_mode = 'lossless'; syncFormToDom(); renderQueue(); }")
        self.js("""() => { editRaster(fkey(S.files.find(f => /rgb/.test(f.path)).path));
                   Object.assign(S.form, { auto_route: false, type_chosen: true, compression: 'WEBP', quality_mode: 'lossy' });
                   storeOwn(); editRaster(null); syncFormToDom(); renderQueue(); }""")
        self.assertEqual(self.plan(), dict(rgb="WebP", dem_m="ZSTD"))
        status, _files = self.run_batch()
        self.assertEqual(set(status.values()), {"OK"})

    def report(self):
        """The HTML report: ({raster: compression in the table}, {label of the profile: value})."""
        return self.js("""() => { const d = new DOMParser().parseFromString(buildAuditReportHtml(), 'text/html');
            const head = [...d.querySelectorAll('th')].map(x => x.textContent), at = head.indexOf('Compression');
            return [Object.fromEntries([...d.querySelectorAll('tbody tr')].map(r => [r.querySelector('b').textContent.replace('.tif', ''), r.cells[at].textContent])),
                    Object.fromEntries([...d.querySelectorAll('.kv div, .kpi')].map(x => [x.querySelector('span').textContent, x.querySelector('b').textContent]))]; }""")

    def test_the_report_tells_what_was_written(self):
        # an ortho and a DEM with settings of their own: two groups, one after the other. The report showed the settings of the last.
        self.add("rgb", "dem_m")
        self.js("""() => { Object.assign(S.form, { auto_route: false, type_chosen: true, compression: 'JPEG', quality_mode: 'lossy', jpeg_quality: 82 });
                   editRaster(fkey(S.files.find(f => /dem_m/.test(f.path)).path));
                   Object.assign(S.form, { compression: 'LERC_DEFLATE', max_z_error: 0.05, max_z_error_unit: '' });
                   storeOwn(); editRaster(null); syncFormToDom(); renderQueue(); }""")
        status, files = self.run_batch()
        self.assertEqual(set(status.values()), {"OK"})
        self.assertEqual({n: f["codec"] for n, f in files.items()}, dict(rgb="JPEG", dem_m="LERC_DEFLATE"))
        wanted = dict(rgb="JPEG quality 82", dem_m="LERC+DEFLATE, max error 0.05")
        table, profile = self.report()
        self.assertEqual(table, wanted)
        self.assertEqual(set(profile["Compression"].split(" / ")), set(wanted.values()))
        self.assertEqual(profile["Files Processed"], "2 / 2")
        self.assertEqual(profile["Tiling & Block Size"], "512 × 512 px")
        secs = self.js("() => [S.job.elapsed, S.job.results.reduce((n, r) => n + r.elapsed, 0)]")
        self.assertGreaterEqual(secs[0], secs[1] * 0.99)        # both groups count, not only the last
        # other settings on the screen afterwards, and the page opened again
        self.js("() => { Object.assign(S.form, { compression: 'ZSTD', blocksize: 256 }); syncFormToDom(); }")
        self.assertEqual(self.report()[0], wanted)
        self.page.reload()
        self.page.wait_for_function("S.engine && S.job && S.job.results.length === 2", timeout=120000)
        table, profile = self.report()
        self.assertEqual(table, wanted)
        self.assertEqual(profile["Tiling & Block Size"], "512 × 512 px")

    def test_the_batch_bar_counts_every_group(self):
        # one raster of the first group is written, the only one of the second is at 11 %: it said 100 %
        self.js("""() => { clearTimeout(_pollTimer); window.pollOnce = () => {}; const done = { input: 'a.tif', name: 'a.tif', mode: 'cog', status: 'OK' };
                   S.chainResults = [done]; S.runPlan = [];
                   S.job = { state: 'running', mode: 'cog', kind: 'batch', file_name: 'b', pct: 11, results: [done], file_count: 1, elapsed: 5 };
                   renderJob(); }""")
        shown = "() => [$('#progPct').textContent, $('#stepPct').textContent, $('#progFileNo').textContent, $('.rsum-title b').textContent]"
        self.assertEqual(self.js(shown), ["56%", "11%", "File 2 of 2 · ", "Running (1/2)"])
        self.js("() => { S.runPlan = [{ form: {}, files: ['c.tif', 'd.tif'], folders: [] }]; renderJob(); }")
        self.assertEqual(self.js(shown), ["28%", "11%", "File 2 of 4 · ", "Running (1/4)"])
        self.js("() => { S.runPlan = []; S.chainResults = []; savePlan(); }")

    def test_estimate_is_close_to_the_output(self):
        self.add("rgb", "dem_m")
        self.js("() => { S.form.auto_route = true; S.form.quality_mode = 'lossy'; markDryRunStale(); syncFormToDom(); renderQueue(); }")
        self.page.wait_for_function("() => S.dryRun && !S.dryBusy && !S.dryStale", timeout=120000)
        total = self.js("() => S.dryRun.total_est_bytes")
        self.run_batch()
        written = self.js("() => S.job.results.reduce((a, r) => a + r.final_bytes, 0)")
        self.assertLess(abs(total / written - 1), 0.15)

    def test_every_control_has_a_name(self):
        """Screen readers announce a control by its name; ids must be unique for labels to work."""
        self.add("rgb", "dem_m")
        for view in ("optimize", "compress", "inspect", "advisor"):
            self.js("v => setView(v)", view)
            with self.subTest(view=view):
                self.assertEqual(self.js("""() => {
                    const text = e => (e.getAttribute('aria-label') || e.title || e.textContent || '').trim();
                    const named = e => text(e) || (e.getAttribute('aria-labelledby') || '').split(' ').some(i => i && text(document.getElementById(i) || e))
                        || [...(e.labels || [])].some(text) || e.placeholder;
                    return [...document.querySelectorAll('button, input, select, textarea, a[href], [role=button]')]
                        .filter(e => e.offsetParent && !named(e)).map(e => e.outerHTML.slice(0, 120));
                }"""), [])
        self.assertEqual(self.js("""() => { const ids = [...document.querySelectorAll('[id]')].map(e => e.id);
                                          return ids.filter((v, i) => ids.indexOf(v) !== i); }"""), [])

    def test_clip_layer_is_read_once_gdal_is_found(self):
        # a saved clip is loaded at start, before the check of GDAL ends: its error must not stay on screen
        clip = os.path.join(self.tmp, "clip.geojson")
        ring = [[56.0, 22.0], [56.1, 22.0], [56.1, 22.1], [56.0, 22.0]]
        with open(clip, "w", encoding="utf-8") as fh:
            json.dump(dict(type="FeatureCollection", features=[dict(type="Feature", properties={}, geometry=dict(
                type="Polygon", coordinates=[ring]))]), fh)
        found = []
        missing = json.dumps(dict(error="No GDAL engine selected. Open the GDAL engine window."))
        self.page.route("**/api/vector*", lambda r: r.continue_() if found else r.fulfill(
            status=400, content_type="application/json", body=missing))
        for checked in (False, True):          # still being checked; none found, then one is picked
            with self.subTest(checked=checked):
                found.clear()
                self.js("""async ([p, checked]) => { clearTimeout(_pollTimer); S.engine = null; S.engineChecked = checked;
                               S.form.clip_enabled = true; S.form.clip_path = p; await loadVectorInfo(p); }""", [clip, checked])
                text = self.js("() => $('#clipMeta').textContent")
                self.assertEqual("No GDAL engine" in text, checked, text)
                found.append(True)
                self.js("() => pollOnce()")
                self.page.wait_for_function("() => $('#clipMeta').textContent.startsWith('1 feature')", timeout=30000)

    def test_a_new_clip_does_not_mark_the_running_raster(self):
        # rgb runs without a clip; then a clip far away from it is chosen for the next raster
        clip = os.path.join(self.tmp, "far.geojson")
        with open(clip, "w", encoding="utf-8") as fh:
            json.dump(dict(type="FeatureCollection", features=[dict(type="Feature", properties={}, geometry=dict(
                type="Polygon", coordinates=[[[10.0, 50.0], [10.1, 50.0], [10.1, 50.1], [10.0, 50.0]]]))]), fh)
        self.add("rgb", "rgba")
        paths = self.js("() => S.files.map(x => x.path)")
        marked = """() => Object.fromEntries([...document.querySelectorAll('#fileList .qrow')].map(r =>
            [r.querySelector('.fc-name').textContent, r.classList.contains('oob')]))"""
        # the state of a batch that is writing rgb; polling is stopped so that it stays
        self.js("""([run, clip]) => { clearTimeout(_pollTimer); window.pollOnce = () => {};
                       S.job = { state: 'running', mode: 'cog', kind: 'batch', file_name: 'rgb', pct: 4, results: [], file_count: 1, file_idx: 1 };
                       S.runForms = { [fkey(run)]: { ...S.form } }; S.runSet = new Set([fkey(run)]);
                       S.form.clip_enabled = true; S.form.clip_path = clip; return loadVectorInfo(clip); }""", [paths[0], clip])
        self.page.wait_for_function("() => S.clipCheck?.summary && !S.clipBusy", timeout=60000)
        self.assertEqual(self.js(marked), {"rgb.tif": False, "rgba.tif": True})
        self.assertEqual(self.js("() => S.clipCheck.summary.total"), 1)
        self.js("() => removeOutOfBounds()")                 # takes the next raster out, never the running one
        self.assertEqual(self.js("() => S.files.map(x => x.path)"), paths[:1])
        # written, and a raster of a later batch: shown as done, not as an error
        self.js("""p => { S.job = { ...S.job, state: 'done', results: [{ input: p, mode: 'cog', status: 'OK', verified: true, reduction_pct: 40 }] };
                       S.runForms = {}; return runClipCheck(); }""", paths[0])
        self.assertEqual(self.js("() => S.clipCheck.summary.outside"), 1)
        self.assertEqual(self.js(marked), {"rgb.tif": False})
        self.assertIn("Checked, 40% smaller", self.js("() => document.querySelector('#fileList .fc-st').textContent"))

    def test_nothing_overlaps_at_any_window_size(self):
        self.add("dem_m")
        # a long name in a deep folder, being clipped, with a second raster waiting; polling is stopped so that it stays
        self.js("""() => { clearTimeout(_pollTimer); window.pollOnce = () => {};
            const f = S.files[0], info = S.finfo[fkey(f.path)], dir = 'N:\\\\SURVEYS WITH A LONG NAME\\\\2026\\\\DELIVERABLES\\\\';
            f.path = dir + 'SITE-NORTH-A BLOCK 02_DSM.tif'; f.name = 'SITE-NORTH-A BLOCK 02_DSM.tif'; S.finfo[fkey(f.path)] = info;
            Object.assign(S.form, { mode: 'cog', auto_route: false, compression: 'LERC_DEFLATE', quality_mode: 'lossy', max_z_error: 10, max_z_error_unit: 'cm' });
            window.show = {
              ready() { S.job = null; S.runSet = new Set(); S.runForms = {}; setWsTab('setup'); },
              running() { S.runSet = new Set([fkey(f.path)]); S.runForms = { [fkey(f.path)]: { ...S.form } }; setWsTab('setup');
                S.job = { state: 'running', mode: 'cog', kind: 'batch', file_name: f.name, stage: 'Clipping to polygons', pct: 37, results: [], file_count: 1, elapsed: 4050 }; },
              step() { this.running(); Object.assign(S.job, { stage: 'Looking for empty tiles', step: 1, steps: 5, left: 7900 }); },
              several() { this.step(); Object.assign(S.job, { stage: 'Building overviews', step: 3, file_count: 12 }); },
              queued() { this.step(); S.files.push({ path: dir + 'SITE-NORTH-A BLOCK 03_DSM.tif', name: 'SITE-NORTH-A BLOCK 03_DSM.tif' }); },
              results() { S.files.length = 1; const one = (name, status) => ({ name, input: dir + name, output: dir + name, mode: 'cog', status, verified: status === 'OK',
                  original_bytes: 32305000000, final_bytes: 241690000, reduction_pct: 99.3, elapsed: 1898 });
                S.job = { ...S.job, state: 'done', file_count: 2, results: [one('SITE-NORTH-A BLOCK 01_DSM.tif', 'OK'), one('SITE-NORTH-A BLOCK 03_DSM.tif', 'ERROR: Not enough free space')] }; } };
            syncFormToDom(); }""")
        for state in ("ready", "running", "step", "several", "queued", "results"):
            self.js("s => { show[s](); renderJob(); renderQueue(); if (s === 'results') setWsTab('results'); }", state)
            for size in ((1920, 1040), (1400, 950), (1366, 768), (1300, 950), (1100, 950), (1001, 900), (958, 980), (761, 700), (700, 800), (600, 800), (480, 800), (380, 700)):
                with self.subTest(state=state, size=size):
                    self.page.set_viewport_size(dict(width=size[0], height=size[1]))
                    self.page.wait_for_timeout(200)
                    self.assertEqual(self.js(LAYOUT_FAULTS), [])

    def test_time_left_in_a_step(self):
        self.add("dem_m")
        look = """more => { clearTimeout(_pollTimer); window.pollOnce = () => {};
            S.job = { state: 'running', mode: 'cog', kind: 'batch', file_name: 'a.tif', stage: 'Building overviews', pct: 40, results: [], file_count: 1, elapsed: 90, ...more };
            renderJob(); const left = $('#leftTxt'); return [$('#progFileNo').textContent + $('#stageTxt').textContent, left.hidden ? null : left.textContent]; }"""
        step = dict(step=3, steps=5)
        for more, line, left in (
                (dict(), "File 1 of 1 · Building overviews", None),
                (dict(step, left=None), "Step 3 of 5 · Building overviews", None),
                (dict(step, left=20), "Step 3 of 5 · Building overviews", "Less than a minute left in this step"),
                (dict(step, left=700), "Step 3 of 5 · Building overviews", "About 12 min left in this step"),
                (dict(step, left=2300), "Step 3 of 5 · Building overviews", "About 40 min left in this step"),
                (dict(step, left=7900), "Step 3 of 5 · Building overviews", "About 2 h 10 min left in this step"),
                (dict(step, left=700, file_count=2), "File 1 of 2 · Step 3 of 5 · Building overviews", "About 12 min left in this step"),
                (dict(step, left=700, state="cancelling"), "Step 3 of 5 · Building overviews", None),
                (dict(step=0, steps=0, left=None), "File 1 of 1 · Building overviews", None)):
            with self.subTest(more):
                self.assertEqual(self.js(look, more), [line, left])

    def test_numbers_typed_key_by_key(self):
        self.add("dem_m")
        self.page.click('#segQual button[data-v="lossy"]')
        self.js("""() => { Object.assign(S.form, { pixel_size_enabled: true, pixel_size: 2 }); syncFormToDom(); }""")
        show = "id => { $(id).closest('details').open = true; }"                # one section at a time is open
        for field, key in (("#f_max_z_error", "max_z_error"), ("#f_pixel_size", "pixel_size")):
            self.js(show, field)
            for first in (["Control+a"], ["Control+a", "Backspace"], ["End", "Shift+Home"]):
                for text, number in (("5", 5), ("0.5", .5), ("0.05", .05), ("1.05", 1.05), ("0.10", .1), (".5", .5), ("0,5", .5), ("10", 10)):
                    with self.subTest(field=field, first=first, text=text):
                        self.page.click(field)
                        for name in first:
                            self.page.keyboard.press(name)
                        for char in text:
                            self.page.keyboard.type(char)
                        self.assertEqual(self.js("([f, k]) => [S.form[k], S.form.quality_mode, S.form.compression, document.activeElement === $(f)]", [field, key]),
                                         [number, "lossy", "LERC_DEFLATE", True])
        self.js(show, "#f_max_z_error")
        # nothing in it, or 0: lossy is not turned into lossless behind the back, the run waits
        self.js("() => { S.form.output_folder = 'x'; S.form.pixel_size_enabled = false; syncFormToDom(); }")
        for text in ("", "0"):
            self.page.fill("#f_max_z_error", text)
            self.assertEqual(self.js("() => [S.form.quality_mode, runChecks().blocker, $('#f_max_z_error').offsetParent !== null]"),
                             ["lossy", "Enter a LERC max error above 0", True])
        self.page.fill("#f_max_z_error", "0.10")
        self.page.press("#f_max_z_error", "Tab")
        self.assertEqual(self.js("() => [$('#f_max_z_error').value, runChecks().blocker]"), ["0.1", None])

    def batch(self, files, own=(), during=None, **form):
        """Run copies of the test rasters: ``files`` {"folder/name": raster}, ``own`` {file: codec} for settings of their own.
        Returns (folder, {file: (status, output, codec)}); the originals are checked."""
        base = tempfile.mkdtemp(dir=self.tmp)
        paths = {}
        for name, raster in files.items():
            paths[name] = os.path.join(base, *name.split("/"))
            os.makedirs(os.path.dirname(paths[name]), exist_ok=True)
            shutil.copy(os.path.join(self.tmp, raster + ".tif"), paths[name])
        before = {name: Path(path).read_bytes() for name, path in paths.items()}
        folders = [os.path.join(base, f) for f in form.pop("folders", ())]
        out = os.path.join(base, form.pop("out", "out"))
        os.makedirs(out, exist_ok=True)
        listed = folders + [paths[n] for n in form.pop("listed", files)]
        self.js("""([list, own, form]) => { Object.assign(S.form, { type_chosen: true, compression: 'DEFLATE', files_at_once: '1' }, form);
                S.fileOwn = Object.fromEntries(own.map(([p, c]) => [fkey(p), { compression: c }])); syncFormToDom(); return addPaths(list); }""",
                [listed, [[paths[n], c] for n, c in dict(own).items()], dict(form, output_folder=out)])
        self.page.wait_for_function("() => S.files.every(x => x.isdir ? x.count != null && x.list : S.finfo[fkey(x.path)])", timeout=60000)
        self.js("""() => { window.seen = []; const draw = renderJob;
                renderJob = () => { draw(); if (jobActive()) seen.push([document.querySelectorAll('#fileList .qrow.active').length, runTotal(S.job)]); }; startBatch(); }""")
        self.page.wait_for_function("() => jobActive()", timeout=30000)
        if during:
            self.js(during, base)
        self.page.wait_for_function("""() => { const idle = !jobActive() && !S.runPlan.length && !S.starting; window.since = idle ? window.since || Date.now() : 0;
                                             return window.since && Date.now() - window.since > 1500; }""", timeout=180000)
        self.assertEqual([n for n, path in paths.items() if Path(path).read_bytes() != before[n]], [], "an original was changed")
        rows = self.js("() => S.job.results.map(r => [r.input, r.status, r.output, r.compression])")
        return base, {os.path.relpath(a, base).replace(os.sep, "/"): (st, os.path.relpath(o, base).replace(os.sep, "/"), c) for a, st, o, c in rows}

    def test_same_name_in_groups_with_other_settings(self):
        for mode in ("overwrite", "skip", "rename"):
            with self.subTest(mode):
                self.setUp()
                _base, rows = self.batch({"A/ortho.tif": "rgb", "B/ortho.tif": "rgba"}, {"B/ortho.tif": "LZW"}, if_exists=mode)
                self.assertEqual(rows, {"A/ortho.tif": ("OK", "out/ortho_COG.tif", "DEFLATE"), "B/ortho.tif": ("OK", "out/ortho_COG_2.tif", "LZW")})

    def test_an_original_of_another_group_is_never_the_output(self):
        base, rows = self.batch({"A/x.tif": "rgb", "B/x.tif": "rgba"}, {"B/x.tif": "LZW"}, if_exists="overwrite", output_suffix="", out="B")
        self.assertEqual(rows["A/x.tif"], ("OK", "B/x_2.tif", "DEFLATE"))
        self.assertIn("would overwrite the source", rows["B/x.tif"][0])

    def test_groups_keep_their_settings_and_outlive_a_failure(self):
        _base, rows = self.batch({"A/a.tif": "rgb", "A/b.tif": "rgb", "A/c.tif": "rgb"}, {"A/a.tif": "LZW"},
                                 "() => { S.form.compression = 'JPEG'; syncFormToDom(); }")
        self.assertEqual({n: r[2] for n, r in rows.items()}, {"A/a.tif": "LZW", "A/b.tif": "DEFLATE", "A/c.tif": "DEFLATE"})
        self.setUp()
        self.js("""() => { const api0 = api; window.broken = false;
                api = async (url, body) => { if (url === '/api/run' && !broken) { broken = true; body.cfg.input_files = body.cfg.input_files.map(p => p + 'x'); } return api0(url, body); }; }""")
        _base, rows = self.batch({"A/a.tif": "rgb", "A/b.tif": "rgb"}, {"A/a.tif": "LZW"})
        self.assertEqual(rows["A/b.tif"][0], "OK")                              # its group ran though the first one failed
        self.assertEqual(self.js("() => S.job.state"), "partial")

    def test_a_folder_and_its_raster_with_own_settings(self):
        files = {"A/a.tif": "rgb", "A/b.tif": "rgb", "A/sub/a.tif": "rgb"}
        for out, suffix in (("out", "_COG"), ("A", "")):                        # also with the outputs in the folder that is read
            with self.subTest(out=out):
                self.setUp()
                _base, rows = self.batch(files, {"A/a.tif": "LZW"}, folders=["A"], listed=["A/a.tif"], recursive=True, out=out, output_suffix=suffix)
                self.assertEqual(set(rows), set(files))
                self.assertEqual(max(total for _rows, total in self.js("() => seen")), 3)
                if out == "out":
                    self.assertEqual(rows["A/a.tif"][2], "LZW")
                    self.assertEqual(sorted(r[1] for r in rows.values()), ["out/a_COG.tif", "out/a_COG_2.tif", "out/b_COG.tif"])

    def test_same_names_and_files_added_during_the_run(self):
        base, rows = self.batch({"A/x.tif": "rgb", "B/x.tif": "rgb", "C/x.tif": "rgb"}, listed=["A/x.tif", "B/x.tif"], if_exists="overwrite",
                                during="async base => { await addPaths([base + '/C/x.tif']); S.queueNext = true; }")
        self.assertEqual({n: r[:2] for n, r in rows.items()},                   # the results of the first batch stay listed
                         {"A/x.tif": ("OK", "out/x_COG.tif"), "B/x.tif": ("OK", "out/x_COG_2.tif"), "C/x.tif": ("OK", "out/x_COG_3.tif")})
        self.assertLessEqual(max(active for active, _total in self.js("() => seen")), 1)

    def test_cancel_ends_every_group_and_what_was_added(self):
        base, rows = self.batch({"A/a.tif": "rgb", "A/b.tif": "rgb", "A/c.tif": "rgb"}, {"A/a.tif": "LZW"}, listed=["A/a.tif", "A/b.tif"],
                                during="""async base => { await addPaths([base + '/A/c.tif']); S.queueNext = true; startBatch();
                                    (await (async () => { for (;;) { const b = [...document.querySelectorAll('dialog[open] button')].find(x => x.textContent.trim() === 'Cancel batch');
                                        if (b || !jobActive()) return b; await new Promise(r => setTimeout(r, 20)); } })())?.click(); }""")
        self.assertFalse({"A/b.tif", "A/c.tif"} & set(rows))
        self.assertFalse({"b_COG.tif", "c_COG.tif"} & set(os.listdir(os.path.join(base, "out"))))

    def test_a_warning_gives_way_to_the_result(self):
        self.add("rgb_nodata")
        self.page.click('#segQual button[data-v="lossy"]')
        self.assertIn("NoData edges", self.page.text_content("#fileList .fc-st"))
        self.run_batch()
        self.assertRegex(self.page.text_content("#fileList .fc-st"), r"Checked, \d+% (smaller|larger)")

    def test_the_run_button_works_from_the_keyboard(self):
        self.add("rgb")
        self.js("() => { applyPreset('ortho'); syncFormToDom(); renderQueue(); }")
        self.js("o => { S.form.output_folder = o; syncFormToDom(); renderRunState(); }", tempfile.mkdtemp(dir=self.tmp))
        before = self.js("() => S.job?.log_file || S.job?.started || ''")        # the batch of an earlier test
        self.page.focus("#btnRun")
        self.page.keyboard.press("Enter")
        self.page.wait_for_function("p => S.job && (S.job.log_file || S.job.started || '') !== p && !jobActive() && S.job.results.length === 1",
                                    arg=before, timeout=120000)
        self.assertEqual(self.js("() => S.job.results[0].status"), "OK")

    def test_the_interface_knows_every_engine_setting(self):
        """A saved preset must hold every setting that changes the output of a raster."""
        missing = self.js("""() => PER_FILE_KEYS.filter(k => !(k in DEFAULT_FORM))""")
        self.assertEqual(missing, [])
        self.assertEqual(tuple(self.js("() => [...LERC_DTYPES]")), common.LERC_DTYPES)


if __name__ == "__main__":
    unittest.main()
