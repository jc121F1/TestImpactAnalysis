"""Record pytest node IDs and file coverage across setup/call/teardown."""
import json
import os
from pathlib import Path
import pytest

ids=[]; failures=set(); cov=None

def pytest_sessionstart(session):
    global cov
    if os.environ.get('TIA_TRACE')=='1':
        import coverage
        cov=coverage.Coverage(data_file=None, config_file=False)
        cov.start()

def pytest_collection_finish(session):
    ids.extend(item.nodeid for item in session.items)

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if cov: cov.switch_context(item.nodeid)
    try: yield
    finally:
        if cov: cov.switch_context('')

def pytest_runtest_logreport(report):
    if report.failed: failures.add(report.nodeid)

def pytest_sessionfinish(session, exitstatus):
    mapping={}; root=Path.cwd()
    if cov:
        cov.stop(); data=cov.get_data()
        for file in data.measured_files():
            try: path=Path(file).resolve().relative_to(root).as_posix()
            except ValueError: continue
            contexts=set(c for values in data.contexts_by_lineno(file).values() for c in values)
            mapping[path]=sorted(contexts & set(ids))
    Path(os.environ['TIA_REPORT']).write_text(json.dumps(dict(ids=sorted(ids), failures=sorted(failures), coverage=mapping)))
