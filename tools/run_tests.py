"""Paralléliser l'exécution des tests unittest découverts sans réduire leur compte."""
import argparse
import concurrent.futures
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
RAN_RE = re.compile(r'^Ran (\d+) tests? in [\d.]+s$', re.MULTILINE)
STATUS_RE = re.compile(r'^(OK|FAILED)(?:\s*\(([^)]*)\))?$')
SKIPPED_RE = re.compile(r'\bskipped=(\d+)\b')
# Ce module lance des rafales de 50 visiteurs et des délais socket de 0,2 s / 2 s sensibles à la contention CPU
SERIAL_MODULES = frozenset({'tests/test_service_processes.py'})


def _default_workers() -> int:
    return max(1, min(os.cpu_count() or 2, 8))


def _iter_cases(suite: unittest.TestSuite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_cases(item)
        else:
            yield item


def _sort_modules(tasks: list[tuple[str, str, int, int]]) -> list[tuple[str, str, int, int]]:
    return sorted(tasks, key=lambda item: (item[3], item[2], item[1]), reverse=True)


def _partition_modules(
    tasks: list[tuple[str, str, int, int]],
) -> tuple[list[tuple[str, str, int, int]], list[tuple[str, str, int, int]]]:
    parallel = []
    serial = []
    for task in tasks:
        if f'{task[0]}/{task[1]}' in SERIAL_MODULES:
            serial.append(task)
        else:
            parallel.append(task)
    return parallel, serial


def _execute_plan(parallel_tasks, serial_tasks, workers: int, runner) -> list:
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(runner, task) for task in parallel_tasks]
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())
    for task in serial_tasks:
        results.append(runner(task))
    return results


def _collect_modules(suite: unittest.TestSuite, root: Path = ROOT) -> tuple[list[tuple[str, str, int, int]], int]:
    """Recense chaque module découvert avec son chemin relatif, son effectif et sa taille."""
    counts: dict[str, int] = {}
    for case in _iter_cases(suite):
        if type(case).__module__ == 'unittest.loader':
            exc = getattr(case, '_exception', None)
            detail = f' ({exc})' if exc is not None else ''
            raise RuntimeError(f'Erreur de découverte unittest : {case.id()}{detail}')
        module_name = case.__class__.__module__
        counts[module_name] = counts.get(module_name, 0) + 1

    discovered = suite.countTestCases()
    if not counts or sum(counts.values()) != discovered:
        raise RuntimeError(f'Compte de découverte incohérent : {sum(counts.values())} != {discovered}')

    tasks: list[tuple[str, str, int, int]] = []
    resolved_root = root.resolve()
    for module_name, expected in counts.items():
        module = sys.modules.get(module_name)
        mod_file = getattr(module, '__file__', None)
        if not mod_file:
            raise RuntimeError(f'Fichier source introuvable pour le module {module_name}')
        path = Path(mod_file).resolve()
        try:
            rel = path.relative_to(resolved_root)
        except ValueError as exc:
            raise RuntimeError(f'Module hors dépôt {module_name} : {path}') from exc
        tasks.append((rel.parent.as_posix(), rel.name, expected, path.stat().st_size))
    return _sort_modules(tasks), discovered


def _parse_summary(stderr_text: str) -> tuple[int, int] | None:
    """Extrait (ran, skipped) du dernier résumé unittest dans stderr."""
    ran_matches = list(RAN_RE.finditer(stderr_text))
    if not ran_matches:
        return None
    last_ran = ran_matches[-1]
    tail = [line.strip() for line in stderr_text[last_ran.end():].splitlines() if line.strip()]
    if not tail:
        return None
    status_match = STATUS_RE.match(tail[0])
    if status_match is None:
        return None
    details = status_match.group(2) or ''
    skip_match = SKIPPED_RE.search(details)
    skipped = int(skip_match.group(1)) if skip_match else 0
    return int(last_ran.group(1)), skipped


def _validate_result(returncode: int, summary: tuple[int, int] | None, expected_count: int) -> str | None:
    if returncode != 0:
        return f'code retour {returncode}'
    if summary is None:
        return 'résumé unittest introuvable'
    ran, skipped = summary
    if skipped == 0 and ran != expected_count:
        return f'compte divergent : {ran} exécutés != {expected_count} attendus'
    if skipped > 0 and ran > expected_count:
        return f'compte divergent : {ran} exécutés > {expected_count} attendus'
    return None


def _run_module(
    task: tuple[str, str, int, int],
    root: Path,
) -> tuple[str, str, int, float, int, int, str | None, str, str]:
    start_sub, pattern, expected, _size = task
    started = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, '-m', 'unittest', 'discover', '-s', start_sub, '-p', pattern],
        cwd=root,
        capture_output=True,
        text=True,
    )
    elapsed = time.perf_counter() - started
    summary = _parse_summary(proc.stderr)
    error = _validate_result(proc.returncode, summary, expected)
    ran, skipped = summary if summary is not None else (0, 0)
    return start_sub, pattern, proc.returncode, elapsed, ran, skipped, error, proc.stdout, proc.stderr


def _self_check() -> None:
    assert _parse_summary('Ran 5 tests in 0.123s\n\nOK\n') == (5, 0)
    assert _parse_summary('Ran 1 test in 0.010s\n\nOK (skipped=1)\n') == (1, 1)
    assert _parse_summary('s\nRan 0 tests in 0.000s\n\nOK (skipped=2)\n') == (0, 2)
    assert _parse_summary(
        'Ran 2 tests in 0.001s\n\nOK\n\nRan 9 tests in 0.500s\n\nOK (skipped=1)\n'
    ) == (9, 1)
    assert _parse_summary('stdout bruit sans résumé\n') is None
    assert _parse_summary('Ran 3 tests in 0.002s\n') is None

    assert _validate_result(0, (5, 0), 5) is None
    assert _validate_result(0, (4, 0), 5) is not None
    assert _validate_result(0, (0, 1), 21) is None
    assert _validate_result(0, (22, 1), 21) is not None
    assert _validate_result(1, (5, 0), 5) is not None

    failed_suite = unittest.TestLoader().loadTestsFromName('unittest_inexistant_self_check')
    try:
        _collect_modules(failed_suite)
    except RuntimeError:
        pass
    else:
        raise AssertionError('Échec attendu pour _FailedTest')

    ordered = _sort_modules([
        ('tests', 'a.py', 5, 100),
        ('tests', 'c.py', 2, 300),
        ('tests', 'b.py', 8, 300),
    ])
    assert [item[1] for item in ordered] == ['b.py', 'c.py', 'a.py']

    parallel, serial = _partition_modules([
        ('tests', 'test_a.py', 10, 500),
        ('tests', 'test_service_processes.py', 32, 400),
        ('tests', 'test_b.py', 5, 200),
    ])
    assert parallel == [('tests', 'test_a.py', 10, 500), ('tests', 'test_b.py', 5, 200)]
    assert serial == [('tests', 'test_service_processes.py', 32, 400)]

    lock = threading.Lock()
    active = 0
    parallel_done = 0
    seen = []

    def fake_runner(task):
        nonlocal active, parallel_done
        is_serial = task[1] == 'test_service_processes.py'
        with lock:
            active += 1
            seen.append((task[1], active, parallel_done))
            if is_serial:
                assert parallel_done == 2, f'tâches parallèles inachevées : {parallel_done}'
                assert active == 1, f'concurrence inattendue en phase séquentielle : {active}'
        if not is_serial:
            time.sleep(0.02)
        with lock:
            active -= 1
            if not is_serial:
                parallel_done += 1
        return task[1]

    outcomes = _execute_plan(parallel, serial, 2, fake_runner)
    assert len(outcomes) == len(parallel) + len(serial) == 3
    assert set(outcomes) == {'test_a.py', 'test_b.py', 'test_service_processes.py'}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Exécuter les modules unittest découverts en parallèle.')
    parser.add_argument('--workers', type=int, default=None, help='Nombre maximal de sous-processus parallèles.')
    parser.add_argument('--self-check', action='store_true', help='Exécuter les auto-vérifications du lanceur.')
    args = parser.parse_args(argv)

    if args.self_check:
        _self_check()
        print('self-check ok')
        return 0

    workers = args.workers if args.workers is not None else _default_workers()
    if workers < 1:
        parser.error('--workers doit être >= 1')

    root_str = str(ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    started = time.perf_counter()
    try:
        suite = unittest.TestLoader().discover(str(ROOT / 'tests'))
        tasks, discovered = _collect_modules(suite, ROOT)
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1

    parallel_tasks, serial_tasks = _partition_modules(tasks)
    results = _execute_plan(
        parallel_tasks,
        serial_tasks,
        workers,
        lambda task: _run_module(task, ROOT),
    )

    elapsed = time.perf_counter() - started
    total_ran = sum(item[4] for item in results)
    total_skipped = sum(item[5] for item in results)
    failed = [item for item in results if item[6] is not None]

    for start_sub, pattern, returncode, duration, _ran, _skipped, error, stdout, stderr in failed:
        print(f'=== FAIL {start_sub}/{pattern} ({error}, rc={returncode}, {duration:.2f}s) ===', file=sys.stderr)
        if stdout:
            sys.stderr.write(stdout if stdout.endswith('\n') else stdout + '\n')
        if stderr:
            sys.stderr.write(stderr if stderr.endswith('\n') else stderr + '\n')

    print('-' * 70, file=sys.stderr)
    print(
        f'Ran {total_ran} tests across {len(tasks)} modules in {elapsed:.3f}s '
        f'(discovered={discovered}, workers={workers}, serial={len(serial_tasks)}, skipped={total_skipped})',
        file=sys.stderr,
    )
    if failed:
        print(f'FAILED (modules={len(failed)})', file=sys.stderr)
        return 1
    suffix = f' (skipped={total_skipped})' if total_skipped else ''
    print(f'OK{suffix}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
