"""Fixed runner used inside the existing sandbox. Reports actual test results.

This is not a hostile-test attestation service. Test code can influence its own
interpreter. Exit status, input identities and report consistency are also checked.
"""
RUNNER = r'''
import json, os, sys, unittest
kind, path, pattern = sys.argv[1:4]
if kind == 'pytest': import pytest
sys.path.insert(0, os.getcwd())
counts = {'run':0,'failed':0,'errors':0,'skipped':0,'expected_failures':0}
if kind == 'unittest':
    suite = unittest.defaultTestLoader.discover(path, pattern=pattern)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    counts.update(run=result.testsRun, failed=len(result.failures)+len(result.unexpectedSuccesses),
                  errors=len(result.errors), skipped=len(result.skipped), expected_failures=len(result.expectedFailures))
    code = 0 if result.wasSuccessful() else 1
else:
    class Reports:
        def pytest_runtest_logreport(self, report):
            if report.when == 'call':
                counts['run'] += 1
                if report.failed: counts['failed'] += 1
                if report.skipped: counts['skipped'] += 1
            elif report.failed: counts['errors'] += 1
            elif report.skipped and report.when == 'setup':
                counts['run'] += 1; counts['skipped'] += 1
        def pytest_collectreport(self, report):
            if report.failed: counts['errors'] += 1
    code = int(pytest.main([path, '-q', '-p', 'no:cacheprovider'], plugins=[Reports()]))
if counts['run'] == 0 and code == 0: code = 5
print('MIST_TEST_REPORT_V1:' + json.dumps(counts), flush=True)
sys.exit(code)
'''
