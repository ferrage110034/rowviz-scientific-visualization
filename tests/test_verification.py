"""Self-tests for the verification upgrades: significance brackets, pairwise
post-hoc p-values, and element-level reconciliation against the source rows.

Run with `python -m unittest tests.test_verification -v`.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import inference  # noqa: E402
import reconcile  # noqa: E402
import figures  # noqa: E402


def _rows():
    # three groups with clearly different means so pairwise tests are significant
    rows = []
    rid = 1
    for g, base in (('A', 1.0), ('B', 5.0), ('C', 9.0)):
        for k in range(12):
            rows.append({'_row': rid, 'value': base + k * 0.1, 'grp': g})
            rid += 1
    return rows


class SignificanceTests(unittest.TestCase):
    def test_stars_thresholds(self):
        self.assertEqual(figures.sig_stars(0.0005), '***')
        self.assertEqual(figures.sig_stars(0.005), '**')
        self.assertEqual(figures.sig_stars(0.03), '*')
        self.assertEqual(figures.sig_stars(0.5), 'n.s.')

    def test_pairwise_tests_holm(self):
        rows = _rows()
        pairs = inference.pairwise_tests(rows, 'value', 'grp', correction='holm')
        self.assertEqual(len(pairs), 3)  # 3 choose 2
        for p in pairs:
            self.assertIn('a', p)
            self.assertIn('b', p)
            self.assertIsNotNone(p['p_value'])
            # Holm-adjusted p is never smaller than the raw p
            self.assertGreaterEqual(p['p_value'], p['p_raw'] - 1e-12)
        # separated groups -> all significant
        self.assertTrue(all(p['p_value'] < 0.05 for p in pairs))

    def test_pairwise_no_invention_on_single_group(self):
        rows = [{' _row': i, 'value': 1.0, 'grp': 'A'} for i in range(3)]
        rows = [{'_row': i, 'value': 1.0, 'grp': 'A'} for i in range(3)]
        self.assertEqual(inference.pairwise_tests(rows, 'value', 'grp'), [])

    def test_manifest_box_significance_consistent(self):
        """A box figure must carry significance brackets only from real p-values."""
        rows = _rows()
        ctx = {'field': 'value', 'unit': '', 'by': 'grp',
               'groups': [{'label': g, 'values': [r['value'] for r in rows if r['grp'] == g]}
                          for g in ('A', 'B', 'C')],
               'significance': [{'a': 'A', 'b': 'B', 'p': 1e-9},
                                {'a': 'B', 'b': 'C', 'p': 0.2}],
               'caption': 'value by grp'}
        with tempfile.TemporaryDirectory() as td:
            m = figures.build_figure('box', ctx, Path(td) / 'a.svg', Path(td) / 'a.png',
                                     dpi=120, width_in=3.5)
        sig = m.get('significance')
        self.assertEqual(len(sig), 2)
        self.assertEqual(sig[0]['stars'], '***')
        self.assertEqual(sig[1]['stars'], 'n.s.')


class ReconcileTests(unittest.TestCase):
    def test_reconcile_passes_on_consistent_manifest(self):
        rows = _rows()
        ctx = {'field': 'value', 'unit': '', 'by': 'grp',
               'groups': [{'label': g, 'values': [r['value'] for r in rows if r['grp'] == g]}
                          for g in ('A', 'B', 'C')],
               'significance': [],
               'caption': 'value by grp'}
        with tempfile.TemporaryDirectory() as td:
            m = figures.build_figure('box', ctx, Path(td) / 'a.svg', Path(td) / 'a.png',
                                     dpi=120, width_in=3.5)
        checks = reconcile.reconcile_figure(m, ctx, rows)
        summary = reconcile.summarize(checks)
        self.assertTrue(summary['ok'], [c for c in checks if not c['ok']])

    def test_reconcile_detects_tampered_n(self):
        rows = _rows()
        ctx = {'field': 'value', 'unit': '', 'by': 'grp',
               'groups': [{'label': g, 'values': [r['value'] for r in rows if r['grp'] == g]}
                          for g in ('A', 'B', 'C')],
               'significance': [], 'caption': 'x'}
        with tempfile.TemporaryDirectory() as td:
            m = figures.build_figure('box', ctx, Path(td) / 'a.svg', Path(td) / 'a.png',
                                     dpi=120, width_in=3.5)
        # tamper: claim a wrong n on the first group
        m['groups'][0]['n'] = 999
        checks = reconcile.reconcile_figure(m, ctx, rows)
        # quartiles should still pass (they are recomputed from rows, not n);
        # but the declared n check must catch the lie
        n_checks = [c for c in checks if c['element'] == 'sample_size']
        self.assertTrue(all(not c['ok'] for c in n_checks))

    def test_reconcile_detects_wrong_quartile(self):
        rows = _rows()
        ctx = {'field': 'value', 'unit': '', 'by': 'grp',
               'groups': [{'label': g, 'values': [r['value'] for r in rows if r['grp'] == g]}
                          for g in ('A', 'B', 'C')],
               'significance': [], 'caption': 'x'}
        with tempfile.TemporaryDirectory() as td:
            m = figures.build_figure('box', ctx, Path(td) / 'a.svg', Path(td) / 'a.png',
                                     dpi=120, width_in=3.5)
        m['groups'][0]['med'] = -999.0
        checks = reconcile.reconcile_figure(m, ctx, rows)
        q = [c for c in checks if c['element'] == 'box_quartiles']
        self.assertTrue(q and not q[0]['ok'])


class ReadabilityTests(unittest.TestCase):
    def test_first_six_palette_is_grayscale_and_cvd_safe(self):
        """The six colours most figures use must clear both measured floors."""
        r = figures.palette_readability(figures.CATEGORICAL[:6])
        self.assertTrue(r['grayscale_ok'], r)
        self.assertTrue(r['cvd_ok'], r)
        self.assertGreaterEqual(r['grayscale_min'], r['grayscale_floor'])
        self.assertGreaterEqual(r['cvd_min'], r['cvd_floor'])

    def test_readability_detects_bad_pair(self):
        """Two near-identical colours must fail the measured check, not be waved through."""
        r = figures.palette_readability(['#0072B2', '#0072B3'])
        self.assertFalse(r['grayscale_ok'] and r['cvd_ok'])


class FailureHonestyTests(unittest.TestCase):
    """A bad input must yield an honest failed result, never a silent crash."""

    def _run(self, csv_text):
        import os
        import subprocess
        from pathlib import Path
        sys.path.insert(0, str(ROOT))
        tmp = Path(tempfile.mkdtemp(prefix='rv-fail-'))
        inp = tmp / 'in'; inp.mkdir()
        (inp / 'data.csv').write_text(csv_text, encoding='utf-8')
        (inp / 'case.json').write_text(
            json.dumps({'case_id': 'edge', 'data': 'data.csv', 'group': 'g',
                        'output_contract': {'required_fields': ['case_id', 'status',
                                                               'figures', 'uncertainty']}}),
            encoding='utf-8')
        out = tmp / 'out'
        r = subprocess.run([sys.executable, 'run_case.py', '--case',
                            str(inp / 'case.json'), '--out', str(out)],
                           cwd=str(ROOT), capture_output=True, text=True,
                           encoding='utf-8', errors='replace')
        res = {}
        if (out / 'result.json').exists():
            res = json.loads((out / 'result.json').read_text(encoding='utf-8'))
        return r.returncode, res

    def test_empty_file_is_honest_failure(self):
        rc, res = self._run('a,b,g\n')
        self.assertEqual(rc, 2)
        self.assertEqual(res.get('status'), 'failed')
        self.assertTrue(res.get('uncertainty'))
        self.assertTrue(res.get('contract_coverage', {}).get('all_present'))  # fields present, values honest

    def test_no_numeric_column_is_honest_failure(self):
        rc, res = self._run('x,y\nfoo,bar\nbaz,qux\n')
        self.assertEqual(rc, 2)
        self.assertEqual(res.get('status'), 'failed')


if __name__ == '__main__':
    unittest.main()
