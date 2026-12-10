"""Offline, deterministic seeded changes in three synthetic multi-module projects."""
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import time
import sys
import impact

# Independent scenario oracle: expected behavioural failures and semantically
# affected test IDs are declared by test file prefix. Full-suite actual failures
# and per-node changed-file execution are recorded separately.
PROJECTS = {
 'commerce': {
 'shop/__init__.py':'',
 'shop/money.py':'def round_amount(x): return round(x, 2)\n',
 'shop/tax.py':'from shop.money import round_amount\ndef total(x): return round_amount(x*1.2)\n',
 'shop/order.py':'from shop.tax import total\ndef invoice(x): return total(x)+2\n',
 'shop/stock.py':'def available(n): return n>0\n',
 'shop/shipping.py':'def fee(n): return 2 if n<50 else 0\n',
 'tests/test_money.py':'from shop.money import round_amount\ndef test_round(): assert round_amount(2.345)==2.35\n',
 'tests/test_order.py':'from shop.order import invoice\nimport pytest\n@pytest.mark.parametrize("x,y",[(10,14),(20,26)])\ndef test_invoice(x,y): assert invoice(x)==y\n',
 'tests/test_tax.py':'from shop.tax import total\ndef test_total(): assert total(10)==12\n',
 'tests/test_stock.py':'from shop.stock import available\ndef test_available(): assert available(1)\ndef test_empty(): assert not available(0)\n',
 'tests/test_shipping.py':'from shop.shipping import fee\ndef test_small(): assert fee(10)==2\ndef test_large(): assert fee(50)==0\n',
 'requirements.txt':'pytest\n',
 },
 'service': {
 'svc/__init__.py':'VERSION=1\n',
 'svc/store.py':'def initial(): return {"count": 0}\n',
 'svc/api.py':'from svc import VERSION\ndef increment(state):\n    state["count"]+=VERSION\n    return state["count"]\n',
 'svc/auth.py':'def allowed(role): return role=="admin"\n',
 'svc/format.py':'def render(n): return str(n)\n',
 'tests/conftest.py':'import pytest\nfrom svc.store import initial\n@pytest.fixture\ndef state(): return initial()\n',
 'tests/test_api.py':'from svc.api import increment\ndef test_increment(state): assert increment(state)==1\ndef test_twice(state):\n    increment(state)\n    assert increment(state)==2\n',
 'tests/test_auth.py':'from svc.auth import allowed\ndef test_admin(): assert allowed("admin")\ndef test_guest(): assert not allowed("guest")\n',
 'tests/test_format.py':'from svc.format import render\ndef test_render(): assert render(42)=="42"\n',
 'tests/test_state.py':'def test_initial(state): assert state["count"]==0\n',
 'pytest.ini':'[pytest]\n',
 },
 'plugins': {
 'engine/__init__.py':'',
 'engine/runner.py':'import importlib\ndef execute(kind,x): return importlib.import_module("engine."+kind).process(x)\n',
 'engine/alpha.py':'def process(x): return x+1\n',
 'engine/beta.py':'def process(x): return x*2\n',
 'engine/config.py':'from pathlib import Path\ndef level(): return int(Path("level.txt").read_text())\n',
 'engine/validate.py':'def valid(x): return x>=0\n',
 'level.txt':'3\n',
 'tests/test_engine.py':'from engine.runner import execute\ndef test_alpha(): assert execute("alpha",2)==3\ndef test_beta(): assert execute("beta",2)==4\n',
 'tests/test_config.py':'from engine.config import level\ndef test_level(): assert level()==3\n',
 'tests/test_validate.py':'from engine.validate import valid\ndef test_valid(): assert valid(1)\ndef test_invalid(): assert not valid(-1)\n',
 'tests/test_extra.py':'def test_extra(): assert 1+1==2\n',
 }}
# (name, project, file replacements/deletions, expected affected node prefixes,
# expected failure node prefixes). Empty expected failure = non-regression.
CASES = [
 ('isolated','commerce',{'shop/stock.py':'def available(n): return n>=0\n'},['tests/test_stock.py'],['tests/test_stock.py::test_empty']),
 ('shared_money','commerce',{'shop/money.py':'def round_amount(x): return round(x, 2)+1\n'},['tests/test_money.py','tests/test_order.py','tests/test_tax.py'],['tests/test_money.py','tests/test_order.py','tests/test_tax.py']),
 ('transitive','commerce',{'shop/tax.py':'from shop.money import round_amount\ndef total(x): return round_amount(x*1.3)\n'},['tests/test_order.py','tests/test_tax.py'],['tests/test_order.py','tests/test_tax.py']),
 ('multi_component','commerce',{'shop/stock.py':'def available(n): return False\n','shop/shipping.py':'def fee(n): return 1\n'},['tests/test_stock.py','tests/test_shipping.py'],['tests/test_stock.py::test_available','tests/test_shipping.py']),
 ('benign_function','commerce',{'shop/shipping.py':'def fee(n): return 0 if n>=50 else 2\n'},['tests/test_shipping.py'],[]),
 ('new_module','commerce',{'shop/discount.py':'def discount(x): return x/2\n'},[],[]),
 ('new_test','commerce',{'tests/test_new.py':'def test_new(): assert False\n'},['tests/test_new.py'],['tests/test_new.py']),
 ('dependency_manifest','commerce',{'requirements.txt':'pytest\ncoverage\n'},[],[]),
 ('fixture','service',{'tests/conftest.py':'import pytest\n@pytest.fixture\ndef state(): return {"count": 1}\n'},['tests/test_api.py','tests/test_state.py'],['tests/test_api.py','tests/test_state.py']),
 ('fixture_dependency','service',{'svc/store.py':'def initial(): return {"count": 1}\n'},['tests/test_api.py','tests/test_state.py'],['tests/test_api.py','tests/test_state.py']),
 ('package_init','service',{'svc/__init__.py':'VERSION=2\n'},['tests/test_api.py','tests/test_auth.py','tests/test_format.py','tests/test_state.py'],['tests/test_api.py']),
 ('config','service',{'pytest.ini':'[pytest]\naddopts = --strict-markers\n'},[],[]),
 ('test_change','service',{'tests/test_format.py':'from svc.format import render\ndef test_render(): assert render(42)=="43"\n'},['tests/test_format.py'],['tests/test_format.py']),
 ('new_fixture_scope','service',{'tests/conftest.py':'import pytest\nfrom svc.store import initial\n@pytest.fixture(scope="session")\ndef state(): return initial()\n'},['tests/test_api.py','tests/test_state.py'],None),
 ('rename','service',{'svc/format.py':None,'svc/output.py':'def render(n): return str(n)\n','tests/test_format.py':'from svc.output import render\ndef test_render(): assert render(42)=="42"\n'},['tests/test_format.py'],[]),
 ('delete_test','service',{'tests/test_state.py':None},[],[]),
 ('dynamic_import','plugins',{'engine/alpha.py':'def process(x): return x-1\n'},['tests/test_engine.py::test_alpha'],['tests/test_engine.py::test_alpha']),
 ('dynamic_beta','plugins',{'engine/beta.py':'def process(x): return x*3\n'},['tests/test_engine.py::test_beta'],['tests/test_engine.py::test_beta']),
 ('data_file','plugins',{'level.txt':'4\n'},['tests/test_config.py'],['tests/test_config.py']),
 ('new_dynamic_module','plugins',{'engine/gamma.py':'def process(x): return 0\n','engine/runner.py':'import importlib\ndef execute(kind,x): return importlib.import_module("engine.gamma").process(x)\n'},['tests/test_engine.py'],['tests/test_engine.py']),
 ('delete_module','plugins',{'engine/alpha.py':None},['tests/test_engine.py::test_alpha'],['tests/test_engine.py::test_alpha']),
 ('dynamic_isolated','plugins',{'engine/validate.py':'def valid(x): return x>1\n'},['tests/test_validate.py'],['tests/test_validate.py::test_valid']),
 ('new_import','commerce',{'shop/order.py':'from shop.tax import total\nfrom shop.shipping import fee\ndef invoice(x): return total(x)+fee(x)+1\n'},['tests/test_order.py'],['tests/test_order.py']),
 ('delete_source_import','service',{'svc/format.py':None},['tests/test_format.py'],None),
]

def write(root, edits):
    for p,s in edits.items():
        path=root/p
        if s is None: path.unlink()
        else: path.parent.mkdir(parents=True,exist_ok=True); path.write_text(s)

def matching(ids,prefixes):
    return {n for n in ids if any(n==p or n.startswith(p+'::') or n.startswith(p+'[') for p in prefixes)}

def setup(root, files):
    write(root,files); impact.git(root,'init','-q'); impact.git(root,'add','.'); impact.git(root,'-c','user.name=Benchmark','-c','user.email=benchmark@example.invalid','commit','-qm','baseline')

def main():
    reports=[]; indexes={}; started=time.perf_counter()
    for project,files in PROJECTS.items():
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); setup(root,files)
            baseline=impact.run(root); assert baseline['exit']==0,baseline
            data=impact.index(root); base=data['base']
            indexes[project]={'tests':len(data['ids']),'index_seconds':data['index_seconds'],'trace_seconds':data['trace_seconds'],'baseline_seconds':baseline['seconds'],'metadata_bytes':len(json.dumps(data).encode())}
            for name,p,edits,affected,failures in CASES:
                if p!=project: continue
                impact.git(root,'reset','--hard',base); impact.git(root,'clean','-fdx'); write(root,edits)
                full=impact.run(root); trace=impact.run(root,trace=True)
                assert full['exit']==trace['exit'] and full['failures']==trace['failures'],(name,full,trace)
                ids=set(full['ids']); actual=set(full['failures']); expected=matching(ids,affected)
                if failures is not None: assert actual==matching(ids,failures),(name,actual,matching(ids,failures))
                reached={n for f in edits for n in trace['coverage'].get(f,[])}
                ref=expected|actual|reached; row=dict(name=name,project=p,full=full,reference=sorted(ref),declared=sorted(expected),changed_file_execution=sorted(reached),approaches={})
                for mode in ('coverage','static','hybrid','full'):
                    plan=impact.select(root,base,data,mode,approved=True) if mode!='full' else {'tests':None,'seconds':0,'reason':'reference'}
                    selected=set(ids if plan['tests'] is None else plan['tests']); result=full if mode=='full' else impact.run(root,plan['tests']);
                    row['approaches'][mode]=dict(selected=sorted(selected),fallback=plan['reason'],selection_seconds=plan['seconds'],execution_seconds=result['seconds'],exit=result['exit'],missed_affected=sorted(ref-selected),missed_failures=sorted(actual-set(result['failures'])),missed_error=full['exit'] not in (0,1) and result['exit']!=full['exit'],recall=len(ref&selected)/len(ref) if ref else None,precision=len(ref&selected)/len(selected) if selected and ref else None)
                # A metadata refresh is a new successful full trace + graph rebuild, never a partial update.
                # Only clean, passing revisions can establish a new baseline. Failure scenarios reuse baseline.
                if full['exit']==0:
                    impact.git(root,'add','-A'); impact.git(root,'-c','user.name=Benchmark','-c','user.email=benchmark@example.invalid','commit','-qm','change')
                    updated=impact.index(root); row['refresh_seconds']=updated['index_seconds']; row['refresh_bytes']=len(json.dumps(updated).encode())
                reports.append(row); print(name, file=sys.stderr,flush=True)
    summary={}
    for mode in ('coverage','static','hybrid','full'):
        rows=[r['approaches'][mode] for r in reports]; full_time=sum(r['full']['seconds'] for r in reports); exec_time=sum(r['execution_seconds'] for r in rows); select_time=sum(r['selection_seconds'] for r in rows)
        summary[mode]=dict(scenarios=len(rows),fallbacks=sum(r['fallback'] is not None for r in rows),missed_affected=sum(len(r['missed_affected']) for r in rows),missed_failures=sum(len(r['missed_failures']) for r in rows),missed_errors=sum(r['missed_error'] for r in rows),selected=sum(len(r['selected']) for r in rows),reference_tests=sum(len(r['full']['ids']) for r in reports),selection_seconds=select_time,execution_seconds=exec_time,full_seconds=full_time,net_savings_seconds=full_time-exec_time-select_time)
    print(json.dumps(dict(schema=1,python=platform.python_version(),platform=platform.platform(),indexes=indexes,summary=summary,scenarios=reports,wall_seconds=time.perf_counter()-started),indent=2))

if __name__=='__main__': main()
