# Engineering viability experiment

**Decision:** Do not rewrite or expand the existing selector. Prefer evaluating maintained pytest tools on a genuinely slow real suite. Retain a thin validation-policy/reporting layer only if measured savings justify ownership. This is an advisory experiment, not a trusted acceptance gate.

## Reproduce

Requires Git, Python 3.9+ and an environment containing pytest and coverage. Measured Python 3.13.5, pytest 9.0.2, coverage 7.13.3, Linux. No network or inference needed for the experiment.

    cd research/viability
    python -m pytest -q test_impact.py
    python benchmark.py > results.json

13 tests passed. 24 scenarios completed. The benchmark uses disposable Git repositories and does not reset the checkout from which it is launched. The generated JSON contains per-scenario full-suite failure IDs, changed-file execution, declared affected sets, selection reasons, measured timings and storage/refresh costs.

## CLI

Store metadata outside the target checkout. Index a clean passing baseline:

    python impact.py index --root /path/to/repo --metadata /tmp/tia-index.json
    python impact.py select --root /path/to/repo --metadata /tmp/tia-index.json
    python impact.py select --root /path/to/repo --metadata /tmp/tia-index.json --approve-closed-world
    python impact.py run --root /path/to/repo --metadata /tmp/tia-index.json --approve-closed-world

`tests: null` means full experimental suite. `reason` explains fallback; otherwise `reasons` maps selected node IDs to coverage and import evidence. The fixed experimental pytest profile disables plugin autoload, removes PYTEST_ADDOPTS and sets PYTHONPATH to the experiment directory. It is NOT the target project's normal trusted acceptance command. Collection executes repository code. Do not use closed-world approval on arbitrary projects. No downstream repository changes.

## Source assessment

Baseline 51e85c3fd6c3c35800b1b3e86f9c210964d667cf. Original implementation untouched.

- Launcher exits zero on changelist failure or empty selection. Partial coverage update replaces path associations; failed executions can update coverage. Preserve immutable successful baseline evidence instead.
- Git generator reverses diff direction, uses only a_path, forces Windows separators, does not enforce ancestry, and ignores uncommitted changes.
- Selection ignores missing package initializers and treats empty coverage as sufficient; no inventory reconciliation or explicit config/fixture invalidation.
- Coverage instrumentation uses test_function context rather than pytest node IDs; collection/global fixtures not reliably attributed. String subprocess commands fail on POSIX; report exit status not enforced; class UUID and mutable parser map are shared.
- Storage uses ctime not commit identity; writes non-atomically, swallows errors, scans recursively, and has no concurrency isolation. Scalability unmeasured.
- Discovery ignores return status and does not use the same arguments as execution.
- CI and TestRepository example use Windows, Python 3.9, older actions, unpinned external checkout and broad cache restore; both selective and full execution do not establish time savings. Requirements pin old packages and include unused tooling/AWS dependencies. No CVE audit performed.
- Existing conceptual separation of Git, evidence, selection, execution and storage is worth preserving, not necessarily their implementation. Existing unit tests cover basic policies, not end-to-end equivalence. Direct clone and legacy dependency resolution unavailable; original end-to-end execution not performed.

## Results

| Approach | Selected / 161 | Recall / 43 | Precision | Missed failures | Fallbacks | Total seconds |
|---|---:|---:|---:|---:|---:|---:|
| Coverage approximation | 86 | 37 | 43.0% | 2 | 8 | 60.15 |
| Static | 34 | 29 | 85.3% | 12 | 1 | 48.40 |
| Guarded hybrid | 136 | 43 | 31.6% | 0 | 19 | 61.50 |
| Full | 161 | 43 | 26.7% | 0 | n/a | 28.34 |

32 failing node instances across 17 scenarios, one collection-error scenario; no approach missed the collection error. Hybrid narrowed only five scenarios. Package initialization produced both coverage misses; static missed shared fixtures, dynamic imports, data dependencies, and more. Initial indexing combined 4.39s; metadata 2462/1924/1967 bytes; six passing-change rebuilds combined 9.30s. Hybrid is 2.17x slower than full execution before index/refresh. No incremental maintenance optimization claimed.

Oracle: union of independently declared impacted prefixes, actual full-run failures and changed-file execution from a separate full trace. Collection errors compared separately. Precision is relative to the reference, not a complete semantic oracle. Coverage baseline reproduces key legacy selection behavior with improved tracing, not an execution of the original application. Static and coverage baselines share collection/environment/graph overhead; not optimized independent implementations. Three small synthetic projects only, 20 baseline tests total. Dependency case edits manifest, does not install actual new dependency; rename modeled by delete/add plus import rewrite. Single-run timing, not a production-sized corpus.

## Alternatives and portability

- pytest-testmon: https://www.testmon.org/ (dynamic dependencies and coverage; strongest mature candidate).
- pytest-impacted: https://pypi.org/project/pytest-impacted/ (static graph, configuration and fixtures).
- pytest-selective: https://pytest-selective.readthedocs.io/ (Git-aware graph and explanations).
- pytest-picked: https://pypi.org/project/pytest-picked/ (changed test files only, insufficient).
- Ekstazi/STARTS: established JVM regression-test selection.

Documentation only; none of the third-party candidates were executed. Do not infer comparative accuracy or runtime. Coverage requires traced full runs; static is easier to maintain but misses dynamic/indirect dependencies; hybrid introduces both evidence sources and policy complexity. Native language-specific tools are preferable to a universal graph until measured demand justifies adapters.

## Limits and next decision

Metadata is revision/profile-associated, not authenticated or atomic; environment fingerprint does not capture editable package content or all inputs. Reflection, indirect file reads, ignored files, custom roots, external plugins, order-dependent fixtures, symlinks, concurrent edits and subprocess dependencies are not fully modeled. No soundness guarantee for arbitrary Python. Windows and actual production suite unverified.

1. Only if there is a materially slow suite: replay real historical passing and failing changes including dependency updates, plugins and fixture configurations. Compare maintained selectors directly against the full baseline, cold and warm time, missed failures, storage and refresh cost; measure repeat variability, not time-based soak.
2. Adopt smallest existing selector if no known regressions are missed under declared assumptions and net savings are meaningful. Otherwise retire project. Do not implement Rust or other languages.
3. If justified, keep a thin JSON policy adapter and integrate fast advisory inner-loop validation. Cache only matching baseline/profile; report node IDs and reasons; avoid redundant identical runs. Always run independently trusted mandatory acceptance checks before PR integration. No downstream changes.

Acceptance: 24 scenarios, full-suite comparison, JSON results, fallback tests, measured indexing and rebuild, independent CLI, zero known hybrid misses all achieved in the restricted corpus. Production-representative benchmark, legacy end-to-end execution, actual third-party measurements and Windows validation not achieved. Recommendation remains provisional for large suites.
