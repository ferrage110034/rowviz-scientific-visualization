"""Self-tests for RowLedger: run with `python -m unittest tests.test_core -v`.

These are real assertions on the actual computation code -- not narrative claims.
They pin the numerical core (tail probabilities, descriptive statistics, group
tests, OLS), the cleaning ledger, the SQL cross-check, the no-fabrication rule of
the contract adapter, and the reproducibility guarantee of `verify`.
"""
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import analysis  # noqa: E402
import contract  # noqa: E402
import inference  # noqa: E402


class TestTailProbabilities(unittest.TestCase):
    """Distribution tails must match textbook critical values."""

    def test_t_two_sided_p(self):
        # two-sided p at t=1.96, df=large should be ~0.05
        self.assertAlmostEqual(inference.t_two_sided_p(1.959964, 100000), 0.05, places=3)
        # t=2.228, df=10 -> ~0.05
        self.assertAlmostEqual(inference.t_two_sided_p(2.228139, 10), 0.05, places=3)

    def test_f_upper_tail(self):
        # F(0.05; 2, 10) = 4.1028 -> upper tail ~0.05
        self.assertAlmostEqual(inference.f_upper_tail(4.102821, 2, 10), 0.05, places=3)

    def test_chi2_upper_tail(self):
        # chi2(0.05; 3) = 7.8147 -> upper tail ~0.05
        self.assertAlmostEqual(inference.chi2_upper_tail(7.814728, 3), 0.05, places=3)

    def test_t_critical(self):
        self.assertAlmostEqual(inference.t_critical(10), 2.228139, places=3)


class TestDescriptives(unittest.TestCase):
    def test_basic(self):
        d = analysis.describe([2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0])
        self.assertEqual(d['n'], 8)
        self.assertAlmostEqual(d['mean'], 5.0)
        self.assertAlmostEqual(d['median'], 4.5)
        self.assertAlmostEqual(d['q1'], 4.0)     # linear-interpolation Q1
        self.assertAlmostEqual(d['q3'], 5.5)

    def test_missing_counted(self):
        d = analysis.describe([1.0, None, 3.0])
        self.assertEqual(d['n'], 2)
        self.assertEqual(d['missing'], 1)

    def test_single_value_no_sd(self):
        d = analysis.describe([5.0])
        self.assertEqual(d['n'], 1)
        self.assertIsNone(d['sd'])


class TestGroupTest(unittest.TestCase):
    def _rows(self, pairs):
        return [{'_row': i, 'g': g, 'y': y} for i, (g, y) in enumerate(pairs, 1)]

    def test_welch_matches_hand_calc(self):
        # A: 2,4,6 (mean 4, sd 2) ; B: 8,10 (mean 9) -> diff -5
        rows = self._rows([('A', 2.0), ('A', 4.0), ('A', 6.0), ('B', 8.0), ('B', 10.0)])
        r = inference.group_test(rows, 'y', 'g', 'welch')
        self.assertAlmostEqual(r['mean_difference'], -5.0, places=4)
        self.assertAlmostEqual(r['t_statistic'], -3.2733, places=4)
        # Cohen d = diff / pooled SD; pooled SD = sqrt((2*4 + 1*2)/3)
        self.assertAlmostEqual(r['effect_value'], -5.0 / math.sqrt(10.0 / 3.0), places=4)
        self.assertEqual(r['effect_size'], 'cohen_d')

    def test_anova_eta_squared(self):
        rows = self._rows([('A', 1.0), ('A', 2.0), ('B', 4.0), ('B', 5.0), ('C', 7.0), ('C', 8.0)])
        r = inference.group_test(rows, 'y', 'g', 'anova')
        self.assertEqual(r['df1'], 2)
        self.assertEqual(r['df2'], 3)
        self.assertEqual(r['effect_size'], 'eta_squared')
        self.assertGreater(r['effect_value'], 0.9)


class TestOLS(unittest.TestCase):
    def test_exact_line_recovers_coefficients(self):
        # y = 3 + 2*x exactly -> R^2 = 1, slope 2, intercept 3
        rows = [{'_row': i, 'x': float(i), 'y': 3.0 + 2.0 * i} for i in range(1, 8)]
        m = inference.run_ols(rows, {'y': 'y', 'predictors': ['x']}, ['x', 'y'])
        self.assertAlmostEqual(m['r_squared'], 1.0, places=9)
        self.assertAlmostEqual(m['coefficients'][0]['estimate'], 3.0, places=6)
        self.assertAlmostEqual(m['coefficients'][1]['estimate'], 2.0, places=6)

    def test_singular_design_rejected(self):
        rows = [{'_row': i, 'x': 1.0, 'z': 2.0, 'y': float(i)} for i in range(1, 8)]
        with self.assertRaises(ValueError):
            inference.run_ols(rows, {'y': 'y', 'predictors': ['x', 'z']}, ['x', 'z', 'y'])


class TestPrepare(unittest.TestCase):
    def test_no_silent_dedup(self):
        rows = [{'_row': 1, 'y': 1.0}, {'_row': 2, 'y': 1.0}]
        cfg = {'map': {'y': 'y'}, 'numeric': ['y'], 'dedup': False}
        kept, info = analysis.prepare(rows, cfg)
        self.assertEqual(len(kept), 2)                   # nothing removed
        self.assertEqual(info['duplicates_all'], [[1, 2]])

    def test_dedup_requires_reason(self):
        rows = [{'_row': 1, 'y': 1.0}, {'_row': 2, 'y': 1.0}]
        cfg = {'map': {'y': 'y'}, 'numeric': ['y'], 'dedup': True}
        with self.assertRaises(ValueError):
            analysis.prepare(rows, cfg)


class TestContractAdapter(unittest.TestCase):
    def test_all_present_is_computed(self):
        case = {'case_id': 'c1', 'output_contract': {'required_fields': ['case_id', 'status', 'x']}}
        base = {'case_id': 'c1', 'status': 'success'}
        out = contract.build_result(case, base)
        # 'x' cannot be computed -> must be reported missing, not fabricated
        self.assertEqual(out['x'], None)
        self.assertFalse(out['contract_coverage']['all_present'])
        self.assertIn('x', out['contract_coverage']['missing'])

    def test_mapping_form_and_alias(self):
        case = {'case_id': 'c2', 'output_contract': {'analysis': 'stats object', 'status': 's'}}
        base = {'case_id': 'c2', 'status': 'success', 'statistics': [{'n': 3}]}
        out = contract.build_result(case, base)
        self.assertEqual(out['analysis'], [{'n': 3}])
        self.assertTrue(out['contract_coverage']['all_present'])


class TestEndToEndVerify(unittest.TestCase):
    def test_run_then_verify_detects_and_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'out'
            subprocess.run([sys.executable, 'run.py', 'run',
                            'example/plan_full.json', str(out)],
                           cwd=str(ROOT), check=True, capture_output=True, text=True)
            v = subprocess.run([sys.executable, 'run.py', 'verify', str(out)],
                               cwd=str(ROOT), check=True, capture_output=True, text=True)
            self.assertIn('"status": "success"', v.stdout)
            # tamper the report -> verify must fail
            rpt = out / 'report.md'
            rpt.write_text(rpt.read_text(encoding='utf-8') + '\nTAMPER', encoding='utf-8')
            bad = subprocess.run([sys.executable, 'run.py', 'verify', str(out)],
                                 cwd=str(ROOT), capture_output=True, text=True)
            self.assertNotEqual(bad.returncode, 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
