"""Experimental, advisory-only pytest selection. No third-party dependencies beyond pytest and coverage."""
import argparse
import ast
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent

def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args])

def paths(raw):
    return {os.fsdecode(x) for x in raw.split(b'\0') if x}

def revision(root):
    return git(root, 'rev-parse', 'HEAD').decode().strip()

def changes(root, base):
    # --no-renames deliberately represents moves as deletion + addition.
    return (paths(git(root, 'diff', '--no-renames', '--name-only', '-z', base, '--')) |
            paths(git(root, 'ls-files', '--others', '--exclude-standard', '-z')))

def environment():
    packages = sorted((d.metadata.get('Name', ''), d.version) for d in importlib.metadata.distributions())
    return hashlib.sha256(json.dumps([sys.version, sys.platform, packages], sort_keys=True).encode()).hexdigest()

def run(root, selected=None, trace=False, collect=False):
    if selected == []:
        return {'ids': [], 'failures': [], 'coverage': {}, 'seconds': 0, 'exit': 0}
    with tempfile.TemporaryDirectory() as td:
        report = Path(td) / 'report.json'
        env = dict(os.environ, PYTHONPATH=str(HERE), PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
                   TIA_REPORT=str(report), TIA_TRACE=str(int(trace)), PYTHONDONTWRITEBYTECODE='1')
        # This fixed environment is an explicit experimental test profile, not the user's trusted CI command.
        env.pop('PYTEST_ADDOPTS', None)
        start = time.perf_counter()
        cmd = [sys.executable, '-m', 'pytest', '-p', 'trace_plugin', '-p', 'no:cacheprovider', '-q']
        if collect:
            cmd += ['--collect-only']
        if selected is not None:
            cmd += ['--', *selected]
        p = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, timeout=120)
        result = json.loads(report.read_text()) if report.exists() else {'ids': [], 'failures': [], 'coverage': {}}
        return dict(result, seconds=time.perf_counter()-start, exit=p.returncode,
                    error=p.stdout[-2000:] + p.stderr[-1000:] if p.returncode not in (0, 1) or not report.exists() else '')

def graph(root, files):
    modules = {p[:-3].replace('/', '.').removesuffix('.__init__'): p for p in files if p.endswith('.py')}
    edges = {}; uncertain = []
    for name, path in modules.items():
        tree = ast.parse((root/path).read_bytes(), filename=path)
        deps = set()
        # Package initializers are implicit dependencies.
        def add(name):
            parts = name.split('.')
            for i in range(1, len(parts)+1):
                if (p := modules.get('.'.join(parts[:i]))):
                    deps.add(p)
        add(name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names: add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                package = name if path.endswith('/__init__.py') else name.rpartition('.')[0]
                parts = package.split('.') if package else []
                if node.level:
                    if node.level > len(parts):
                        uncertain.append(path); continue
                    prefix = '.'.join(parts[:len(parts)-node.level+1])
                    target = '.'.join(x for x in (prefix, node.module) if x)
                else:
                    target = node.module or ''
                add(target)
                for alias in node.names: add(target+'.'+alias.name)
            elif isinstance(node, ast.Name) and node.id in {'__import__','importlib','eval','exec','getattr','globals','locals','open','pytest_plugins'}:
                uncertain.append(path)
            elif isinstance(node, ast.Attribute) and node.attr in {'import_module','read_text','read_bytes','entry_points','environ','getenv','open'}:
                uncertain.append(path)
        edges[path] = sorted(deps-{path})
    return edges, sorted(set(uncertain))

def closure(edges, start):
    seen = set(); todo = [start]
    while todo:
        x = todo.pop()
        if x not in seen:
            seen.add(x); todo.extend(edges.get(x, []))
    return seen

def index(root):
    start = time.perf_counter(); base = revision(root)
    if changes(root, base): raise ValueError('index requires clean tracked/untracked checkout')
    files = sorted(paths(git(root, 'ls-files', '-z')))
    edges, uncertain = graph(root, files)
    result = run(root, trace=True)
    if result['exit'] != 0 or not result['ids']: raise ValueError('index requires successful full suite')
    if revision(root) != base or changes(root, base): raise ValueError('checkout changed during indexing')
    return dict(schema=1, base=base, environment=environment(), files=files, ids=result['ids'],
                edges=edges, uncertain=uncertain, coverage=result['coverage'],
                index_seconds=time.perf_counter()-start, trace_seconds=result['seconds'])

def select(root, base, data, mode='hybrid', approved=False):
    start=time.perf_counter(); changed=set(); ids=[]
    def output(reason=None, selected=None):
        return dict(schema=1, mode='full' if reason else mode, advisory_only=True,
                    reason=reason, changed=sorted(changed), tests=None if reason else sorted(selected),
                    reasons={} if reason else selected, discovered=ids,
                    seconds=time.perf_counter()-start)
    try:
        changed=changes(root, base)
        if not data or data['schema'] != 1 or data['base'] != git(root,'rev-parse',base).decode().strip(): return output('missing_or_stale_metadata')
        if data['environment'] != environment(): return output('environment_changed')
        collected=run(root, collect=True); ids=collected['ids']
        if collected['exit'] != 0 or not ids: return output('collection_failed')
        if mode=='hybrid':
            if not approved: return output('closed_world_not_approved')
            if set(ids)!=set(data['ids']): return output('inventory_changed')
            if not changed: return output('no_change_evidence')
            if any(p not in data['files'] or not (root/p).is_file() or not p.endswith('.py') or p in {n.split('::',1)[0] for n in ids} or p.startswith('tests/') or Path(p).name in {'conftest.py','__init__.py'} for p in changed): return output('structural_or_global_change')
            if data['uncertain']: return output('baseline_dynamic_or_external_dependency')
            edges, uncertain=graph(root, data['files'])
            if uncertain: return output('current_dynamic_or_external_dependency')
            if edges!=data['edges']: return output('dependency_graph_changed')
            if any(closure(edges,p)&changed for p in edges if Path(p).name=='conftest.py'): return output('fixture_dependency_changed')
            if any(not data['coverage'].get(p) for p in changed): return output('unobserved_change')
        else:
            edges,_=graph(root,[p for p in data['files'] if (root/p).is_file()])
        selected={}
        for node in ids:
            reasons=[]; test_file=node.split('::',1)[0]
            if mode in ('coverage','hybrid'):
                reasons += ['coverage:'+p for p in sorted(changed) if node in data['coverage'].get(p,[])]
            if mode in ('static','hybrid'):
                impacted=(closure(edges,test_file)|closure(data['edges'],test_file)) & changed
                reasons += ['import:'+p for p in sorted(impacted)]
            if reasons: selected[node]=reasons
        if mode=='coverage' and any(p not in data['coverage'] and not p.endswith('__init__.py') for p in changed): return output('legacy_missing_path_fallback')
        if mode=='hybrid' and not selected: return output('empty_selection')
        return output(selected=selected)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, SyntaxError, subprocess.SubprocessError):
        return output('invalid_or_unavailable_evidence')

def main():
    p=argparse.ArgumentParser(); p.add_argument('action', choices=['index','select','run']); p.add_argument('--root',type=Path,default=Path.cwd()); p.add_argument('--metadata',type=Path,required=True); p.add_argument('--base'); p.add_argument('--approve-closed-world',action='store_true'); args=p.parse_args(); root=args.root.resolve()
    if args.action=='index':
        data=index(root); args.metadata.write_text(json.dumps(data,sort_keys=True)); print(json.dumps({'base':data['base'],'index_seconds':data['index_seconds'],'bytes':args.metadata.stat().st_size})); return 0
    try: data=json.loads(args.metadata.read_text())
    except (OSError,ValueError): data=None
    plan=select(root,args.base or (data or {}).get('base','HEAD'),data,approved=args.approve_closed_world)
    if args.action=='run':
        result=run(root,plan['tests']); print(json.dumps(dict(plan=plan,result=result),sort_keys=True)); return result['exit']
    print(json.dumps(plan,sort_keys=True)); return 0

if __name__=='__main__': raise SystemExit(main())
