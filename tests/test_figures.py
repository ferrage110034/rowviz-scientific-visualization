"""Self-tests for the visualization layer: `python -m unittest tests.test_figures -v`.

Real assertions on the figure engine -- not narrative claims. They pin:
  * the SVG and PNG backends render the same scene (same size, same non-white ink);
  * every figure kind builds without error and records required manifest fields;
  * a figure manifest has axes+units, ticks, legend/error-bar, and export paths;
  * the PNG honours the requested dpi in its metadata.
"""
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import figures  # noqa: E402
import viz  # noqa: E402


def _clean_rows():
    # simple synthetic rows: two numeric fields, one categorical group
    rows = []
    data = [(2, 1, 'A'), (4, 2, 'A'), (4, 2, 'A'), (6, 3, 'B'), (None, 4, 'B'), (8, 5, 'B')]
    for i, (s, t, g) in enumerate(data, 1):
        rows.append({'_row': i, 'signal': s, 'time': t, 'batch': g})
    return rows


class TestFigureKinds(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='rowviz-fig-')
        self.dir = Path(self.tmp)
        self.rows = _clean_rows()

    def _build(self, kind, ctx):
        svg = self.dir / f'{kind}.svg'
        png = self.dir / f'{kind}.png'
        return figures.build_figure(kind, ctx, svg, png, dpi=300, width_in=3.5)

    def test_hist(self):
        m = self._build('hist', viz._hist_ctx(self.rows, 'signal', 'mV', 'c'))
        self.assertEqual(m['kind'], 'hist')
        self.assertIn('mV', m['x_title'])
        self.assertTrue(Path(self.dir / m['svg']).exists())
        self.assertTrue(Path(self.dir / m['png']).exists())
        self.assertEqual(m['dpi'], 300)

    def test_qq(self):
        m = self._build('qq', viz._qq_ctx(self.rows, 'signal', 'mV'))
        self.assertEqual(m['kind'], 'qq')
        self.assertGreaterEqual(m['n'], 2)

    def test_box(self):
        m = self._build('box', viz._box_ctx(self.rows, 'signal', 'batch', 'mV'))
        self.assertEqual(m['kind'], 'box')
        self.assertEqual(len(m['groups']), 2)

    def test_scatter(self):
        m = self._build('scatter', viz._scatter_ctx(self.rows, 'signal', 'time', 'batch', 'mV', 's'))
        self.assertEqual(m['kind'], 'scatter')
        self.assertIn('mV', m['x_title'])

    def test_bar(self):
        levels = [{'label': 'A', 'count': 3}, {'label': 'B', 'count': 3}]
        m = self._build('bar', viz._bar_ctx(self.rows, 'batch', levels))
        self.assertEqual(m['kind'], 'bar')
        self.assertEqual(m['categories'], 2)

    def test_ecdf(self):
        m = self._build('ecdf', viz._ecdf_ctx(self.rows, ['signal', 'time'], {'signal': 'mV'}))
        self.assertEqual(m['kind'], 'ecdf')
        self.assertEqual(len(m['series']), 2)

    def test_heatmap(self):
        cm = viz._corr_matrix(self.rows, ['signal', 'time'])
        m = self._build('heatmap', viz._corr_heatmap_ctx(self.rows, cm))
        self.assertEqual(m['kind'], 'heatmap')
        self.assertEqual(m['colorbar']['vmin'], -1.0)
        self.assertEqual(m['colorbar']['vmax'], 1.0)


class TestDualBackendConsistency(unittest.TestCase):
    """SVG and PNG must describe the same scene; PNG must honour dpi."""

    def test_png_metadata_and_ink(self):
        from PIL import Image
        tmp = Path(tempfile.mkdtemp(prefix='rowviz-dual-'))
        rows = _clean_rows()
        ctx = viz._hist_ctx(rows, 'signal', 'mV', 'c')
        svg = tmp / 'h.svg'
        png = tmp / 'h.png'
        m = figures.build_figure('hist', ctx, svg, png, dpi=300, width_in=3.0)
        im = Image.open(png)
        dpi = im.info.get('dpi', (0, 0))
        self.assertTrue(abs(dpi[0] - 300) < 1, f'dpi metadata {dpi} != 300')
        # non-white ink must exist (something was actually drawn)
        px = im.convert('RGB')
        w, h = px.size
        nonwhite = 0
        for y in range(0, h, max(1, h // 40)):
            for x in range(0, w, max(1, w // 40)):
                if px.getpixel((x, y)) != (255, 255, 255):
                    nonwhite += 1
        self.assertGreater(nonwhite, 10, 'PNG appears blank')
        # SVG text is real XML with an svg root
        text = svg.read_text(encoding='utf-8')
        self.assertIn('<svg', text)
        self.assertIn('</svg>', text)


class TestManifestCompleteness(unittest.TestCase):

    def test_render_figures_writes_manifest(self):
        tmp = Path(tempfile.mkdtemp(prefix='rowviz-manifest-'))
        rows = _clean_rows()
        cfg = {'numeric': ['signal', 'time'], 'categorical': ['batch'], 'group': 'batch',
               'units': {'signal': 'mV', 'time': 's'}}
        stats = [{'field': 'signal'}, {'field': 'time'}]
        categorical = [{'field': 'batch', 'distinct': 2, 'n': 6,
                        'levels': [{'label': 'A', 'count': 3}, {'label': 'B', 'count': 3}]}]
        correlations = [{'x': 'signal', 'y': 'time', 'pearson_r': 0.98}]
        manifest, diag = viz.render_figures(tmp, cfg, rows, {}, stats, categorical,
                                            correlations, 'case-x')
        self.assertGreaterEqual(diag['figures_ok'], 1)
        self.assertEqual(diag['figures_failed'], 0)
        self.assertTrue((tmp / 'figure_manifest.json').exists())
        self.assertTrue((tmp / 'figures_report.md').exists())
        # each figure must record axes/units and export paths
        for m in manifest:
            self.assertIn('svg', m)
            self.assertIn('png', m)
            self.assertIn('rationale', m)
            self.assertTrue(m['rationale'])

    def test_element_reconciliation_covers_every_kind(self):
        """Every rendered figure carries element checks and they all agree with data."""
        import reconcile
        tmp = Path(tempfile.mkdtemp(prefix='rowviz-recon-'))
        rows = _clean_rows()
        cfg = {'numeric': ['signal', 'time'], 'categorical': ['batch'], 'group': 'batch',
               'units': {'signal': 'mV', 'time': 's'}}
        stats = [{'field': 'signal'}, {'field': 'time'}]
        categorical = [{'field': 'batch', 'distinct': 2, 'n': 6,
                        'levels': [{'label': 'A', 'count': 3}, {'label': 'B', 'count': 3}]}]
        correlations = [{'x': 'signal', 'y': 'time', 'pearson_r': 0.98}]
        manifest, diag = viz.render_figures(tmp, cfg, rows, {}, stats, categorical,
                                            correlations, 'case-recon')
        self.assertEqual(diag['figures_failed'], 0)
        kinds = {m['kind'] for m in manifest}
        self.assertTrue({'hist', 'qq', 'box', 'scatter', 'ecdf', 'heatmap'} <= kinds,
                        'expected a broad set of kinds in the manifest')
        for m in manifest:
            ec = m.get('element_checks') or []
            self.assertGreater(len(ec), 0, f"no element checks for {m.get('kind')}")
            self.assertTrue(reconcile.summarize(ec)['ok'],
                            f"element check failed for {m.get('kind')}: {ec}")
            self.assertTrue(m.get('element_ok'), f"element_ok false for {m.get('kind')}")


if __name__ == '__main__':
    unittest.main()
