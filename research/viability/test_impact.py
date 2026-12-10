import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import pytest
import impact
from benchmark import PROJECTS, setup, write

@pytest.fixture(scope='module')
def baseline(tmp_path_factory):
    root=tmp_path_factory.mktemp('baseline')
    setup(root,PROJECTS['commerce'])
    return root, impact.index(root)

@pytest.fixture
def checkout(baseline):
    root,data=baseline
    impact.git(root,'reset','--hard',data['base']); impact.git(root,'clean','-fdx')
    yield root,data
    impact.git(root,'reset','--hard',data['base']); impact.git(root,'clean','-fdx')

def test_missing_metadata(checkout):
    root,data=checkout
    assert impact.select(root,data['base'],None)['tests'] is None

def test_invalid_revision(checkout):
    root,data=checkout
    assert impact.select(root,'definitely-not-a-revision',data)['tests'] is None

def test_opt_in(checkout):
    root,data=checkout
    write(root,{'shop/stock.py':'def available(n): return n>=0\n'})
    assert impact.select(root,data['base'],data)['reason']=='closed_world_not_approved'

def test_stale_environment(checkout):
    root,data=checkout
    assert impact.select(root,data['base'],dict(data,environment='wrong'),approved=True)['reason']=='environment_changed'

def test_transitive(checkout):
    root,data=checkout
    write(root,{'shop/money.py':'def round_amount(x): return round(x,2)+1\n'})
    plan=impact.select(root,data['base'],data,approved=True)
    assert plan['tests'] and len(plan['tests'])==4
    assert all(plan['reasons'][n] for n in plan['tests'])
    assert impact.run(root,plan['tests'])['failures']==impact.run(root)['failures']

@pytest.mark.parametrize('edits,reason',[
    ({'tests/test_new.py':'def test_new(): assert False\n'},'inventory_changed'),
    ({'requirements.txt':'pytest\ncoverage\n'},'structural_or_global_change'),
    ({'shop/__init__.py':'X=1\n'},'structural_or_global_change'),
    ({'shop/discount.py':'def discount(x): return x\n'},'structural_or_global_change'),
    ({'shop/stock.py':'def available(n): return eval("n>0")\n'},'current_dynamic_or_external_dependency'),
    ({'shop/stock.py':'from shop.shipping import fee\ndef available(n): return fee(n)>0\n'},'dependency_graph_changed'),
])
def test_uncertainty(checkout,edits,reason):
    root,data=checkout; write(root,edits)
    plan=impact.select(root,data['base'],data,approved=True)
    assert plan['tests'] is None and plan['reason']==reason

def test_untracked_and_staged(checkout):
    root,data=checkout
    write(root,{'shop/new.py':'x=1\n','shop/stock.py':'def available(n): return False\n'})
    impact.git(root,'add','shop/stock.py')
    assert impact.changes(root,data['base'])=={'shop/new.py','shop/stock.py'}

def test_collection_failure(checkout):
    root,data=checkout; write(root,{'shop/stock.py':'def invalid syntax\n'})
    plan=impact.select(root,data['base'],data,approved=True)
    assert plan['tests'] is None and plan['reason']=='collection_failed'
