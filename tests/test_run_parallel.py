import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_parallel  # noqa: E402


class RunParallelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tests_dir = Path(self.temp.name)

    def write_module(self, name, body):
        path = self.tests_dir / name
        path.write_text(body, encoding='utf-8')
        return path

    def run_main(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = run_parallel.main(argv, tests_dir=self.tests_dir, cwd=self.tests_dir)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_counts_parses_ok_skips_failures_errors_and_empty(self):
        self.assertEqual(run_parallel.counts('Ran 12 tests in 0.1s\n\nOK\n'), (12, 0, 0, 0))
        self.assertEqual(run_parallel.counts('Ran 7 tests in 0.1s\n\nOK (skipped=3)\n'), (7, 3, 0, 0))
        self.assertEqual(
            run_parallel.counts('Ran 9 tests in 0.2s\n\nFAILED (failures=2, errors=1, skipped=4)\n'),
            (9, 4, 2, 1),
        )
        self.assertEqual(run_parallel.counts('Ran 1 test in 0.01s\n\nFAILED (errors=1)\n'), (1, 0, 0, 1))
        self.assertEqual(run_parallel.counts('no summary line at all'), (0, 0, 0, 0))

    def test_heavy_modules_schedule_ahead_of_larger_non_heavy_modules(self):
        self.write_module('test_big_static.py', '#' * 5000 + '\n')
        self.write_module('test_measurement.py', '# small file\n')
        self.write_module('test_sources.py', '#' * 200 + '\n')
        self.write_module('test_tiny.py', '# x\n')
        names = [p.name for p in run_parallel.discover_modules(self.tests_dir)]
        self.assertEqual(names, ['test_sources.py', 'test_measurement.py', 'test_big_static.py', 'test_tiny.py'])

    def test_invalid_jobs_and_timeout_exit_two(self):
        for bad in (['-j', '0'], ['-j', '-2'], ['--timeout', '0']):
            with self.subTest(bad=bad):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                    run_parallel.main(bad, tests_dir=self.tests_dir, cwd=self.tests_dir)
                self.assertEqual(caught.exception.code, 2)

    def test_passing_modules_and_pattern_filter(self):
        self.write_module(
            'test_alpha.py',
            'import unittest\nclass A(unittest.TestCase):\n'
            '    def test_ok(self): self.assertTrue(True)\n'
            '    @unittest.skip("s")\n    def test_skip(self): pass\n',
        )
        self.write_module(
            'test_beta.py',
            'import unittest\nclass B(unittest.TestCase):\n    def test_ok(self): self.assertEqual(1, 1)\n',
        )
        code, stdout, _ = self.run_main(['-j', '2'])
        self.assertEqual(code, 0, stdout)
        self.assertIn('Ran 3 tests in', stdout)
        self.assertIn('skipped 1: OK', stdout)

        code, stdout, _ = self.run_main(['-j', '1', '-p', 'test_beta.py'])
        self.assertEqual(code, 0, stdout)
        self.assertIn('Ran 1 tests in', stdout)

    def test_failing_and_zero_test_modules_return_nonzero(self):
        self.write_module(
            'test_fail.py',
            'import unittest\nclass F(unittest.TestCase):\n'
            '    def test_bad(self): self.assertEqual(1, 2)\n'
            '    def test_err(self): raise RuntimeError("boom")\n',
        )
        self.write_module('test_empty.py', 'x = 1\n')
        code, stdout, _ = self.run_main(['-j', '2'])
        self.assertEqual(code, 1)
        self.assertIn('==== test_fail.py FAILED ====', stdout)
        self.assertIn('==== test_empty.py FAILED ====', stdout)
        self.assertIn('failures 1, errors 1', stdout)

    def test_per_module_timeout_reports_timeout_and_fails(self):
        self.write_module(
            'test_hang.py',
            'import time, unittest\nclass H(unittest.TestCase):\n    def test_slow(self): time.sleep(5)\n',
        )
        code, stdout, _ = self.run_main(['-j', '1', '--timeout', '0.4'])
        self.assertEqual(code, 1)
        self.assertIn('==== test_hang.py TIMEOUT ====', stdout)
        self.assertIn('test_hang.py (TIMEOUT)', stdout)

    def test_no_matching_modules_fails(self):
        code, _, stderr = self.run_main(['-p', 'test_missing_*.py'])
        self.assertEqual(code, 1)
        self.assertIn('No test modules matched', stderr)


if __name__ == '__main__':
    unittest.main()
