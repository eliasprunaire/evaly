"""Paralléliser l'exécution des tests unittest découverts sans réduire leur compte."""
import argparse
import concurrent.futures
from dataclasses import dataclass
import math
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
DEFAULT_CHUNK_SIZE = 25


@dataclass(frozen=True)
class TestUnit:
    label: str
    start_sub: str
    pattern: str
    test_ids: tuple[str, ...] | None
    expected: int
    weight: int
    serial: bool


def _default_workers() -> int:
    return max(1, min(os.cpu_count() or 2, 8))


def _iter_cases(suite: unittest.TestSuite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_cases(item)
        else:
            yield item


def _sort_units(tasks: list[TestUnit]) -> list[TestUnit]:
    return sorted(tasks, key=lambda item: (-item.weight, -item.expected, item.label))


def _partition_units(tasks: list[TestUnit]) -> tuple[list[TestUnit], list[TestUnit]]:
    parallel = [task for task in tasks if not task.serial]
    serial = [task for task in tasks if task.serial]
    return parallel, serial


def _parse_shard(raw: str) -> tuple[int, int]:
    match = re.fullmatch(r'(\d+)/(\d+)', raw)
    if match is None:
        raise ValueError(f'Format de shard invalide : {raw} (attendu INDEX/TOTAL)')
    index, total = int(match.group(1)), int(match.group(2))
    if total < 1 or index < 1 or index > total:
        raise ValueError(f'Shard hors bornes : {raw} (attendu 1 <= INDEX <= TOTAL)')
    return index, total


def _select_shard(tasks: list[TestUnit], shard_index: int, shard_total: int) -> list[TestUnit]:
    """Répartir les unités parallèles selon LPT (poids total, nombre de tests, index)."""
    if shard_total < 1 or shard_index < 1 or shard_index > shard_total:
        raise ValueError(f'Shard hors bornes : {shard_index}/{shard_total}')
    buckets: list[list[TestUnit]] = [[] for _ in range(shard_total)]
    loads: list[list[int]] = [[0, 0] for _ in range(shard_total)]
    for task in _sort_units(tasks):
        target = min(range(shard_total), key=lambda idx: (loads[idx][0], loads[idx][1], idx))
        buckets[target].append(task)
        loads[target][0] += task.weight
        loads[target][1] += task.expected
    return buckets[shard_index - 1]


def _filter_excluded(units: list[TestUnit], excluded: set[str]) -> list[TestUnit]:
    if not excluded:
        return units
    return [unit for unit in units if f'{unit.start_sub}/{unit.pattern}' not in excluded]


def _check_total_outcome(
    total_ran: int,
    expected_total: int,
    total_skipped: int,
    fail_on_skip: bool,
) -> str | None:
    if fail_on_skip and total_skipped > 0:
        return f'tests ignorés interdits : {total_skipped} ignorés'
    if total_skipped == 0 and total_ran != expected_total:
        return f'compte total divergent : {total_ran} exécutés != {expected_total} attendus'
    return None


def _execute_plan(parallel_tasks: list[TestUnit], serial_tasks: list[TestUnit], workers: int, runner) -> list:
    results = []
    if parallel_tasks:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(runner, task) for task in parallel_tasks]
            for future in concurrent.futures.as_completed(futures):
                results.append(future.result())
    for task in serial_tasks:
        results.append(runner(task))
    return results


def _has_class_fixture(cls: type) -> bool:
    return (
        cls.setUpClass.__func__ is not unittest.TestCase.setUpClass.__func__
        or cls.tearDownClass.__func__ is not unittest.TestCase.tearDownClass.__func__
    )


def _split_ids_round_robin(test_ids: list[str], chunk_size: int) -> list[tuple[str, ...]]:
    num_chunks = math.ceil(len(test_ids) / chunk_size)
    chunks: list[list[str]] = [[] for _ in range(num_chunks)]
    for idx, test_id in enumerate(test_ids):
        chunks[idx % num_chunks].append(test_id)
    return [tuple(chunk) for chunk in chunks]


def _collect_units(
    suite: unittest.TestSuite,
    root: Path = ROOT,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> tuple[list[TestUnit], int]:
    """Recenser chaque module ou lot découvert avec son chemin, son effectif et son poids."""
    module_ids: dict[str, list[str]] = {}
    module_class_fixtures: dict[str, bool] = {}
    for case in _iter_cases(suite):
        if type(case).__module__ == 'unittest.loader':
            exc = getattr(case, '_exception', None)
            detail = f' ({exc})' if exc is not None else ''
            raise RuntimeError(f'Erreur de découverte unittest : {case.id()}{detail}')
        cls = case.__class__
        module_name = cls.__module__
        module_ids.setdefault(module_name, []).append(case.id())
        module_class_fixtures[module_name] = module_class_fixtures.get(module_name, False) or _has_class_fixture(cls)

    discovered = suite.countTestCases()
    total_ids = sum(len(ids) for ids in module_ids.values())
    if not module_ids or total_ids != discovered:
        raise RuntimeError(f'Compte de découverte incohérent : {total_ids} != {discovered}')

    units: list[TestUnit] = []
    resolved_root = root.resolve()
    for module_name, raw_ids in sorted(module_ids.items()):
        module = sys.modules.get(module_name)
        mod_file = getattr(module, '__file__', None)
        if not mod_file:
            raise RuntimeError(f'Fichier source introuvable pour le module {module_name}')
        path = Path(mod_file).resolve()
        try:
            rel = path.relative_to(resolved_root)
        except ValueError as exc:
            raise RuntimeError(f'Module hors dépôt {module_name} : {path}') from exc
        rel_posix = rel.as_posix()
        start_sub = rel.parent.as_posix()
        pattern = rel.name
        file_size = path.stat().st_size
        pkg_prefix = '.'.join((*rel.parent.parts, path.stem))
        # `discover(ROOT / 'tests')` charge sans préfixe `tests.`, mais `python -m unittest` depuis ROOT l'exige
        if module_name == path.stem and rel.parent.parts:
            test_ids = sorted(f'{pkg_prefix}.{test_id.removeprefix(module_name + ".")}' for test_id in raw_ids)
        else:
            test_ids = sorted(raw_ids)
        count = len(test_ids)
        is_serial = rel_posix in SERIAL_MODULES

        if is_serial or module_class_fixtures[module_name] or chunk_size <= 0 or count <= chunk_size:
            units.append(TestUnit(
                label=rel_posix,
                start_sub=start_sub,
                pattern=pattern,
                test_ids=None,
                expected=count,
                weight=file_size,
                serial=is_serial,
            ))
            continue

        chunks = _split_ids_round_robin(test_ids, chunk_size)
        num_chunks = len(chunks)
        for index, chunk in enumerate(chunks, start=1):
            weight = max(1, round(file_size * len(chunk) / count))
            units.append(TestUnit(
                label=f'{rel_posix}#{index}/{num_chunks}',
                start_sub=start_sub,
                pattern=pattern,
                test_ids=chunk,
                expected=len(chunk),
                weight=weight,
                serial=False,
            ))

    units_total = sum(unit.expected for unit in units)
    if units_total != discovered:
        raise RuntimeError(f'Compte des unités incohérent : {units_total} != {discovered}')
    return _sort_units(units), discovered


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


def _run_unit(
    task: TestUnit,
    root: Path,
) -> tuple[str, int, float, int, int, str | None, str, str]:
    if task.test_ids is None:
        cmd = [sys.executable, '-m', 'unittest', 'discover', '-s', task.start_sub, '-p', task.pattern]
    else:
        cmd = [sys.executable, '-m', 'unittest', *task.test_ids]
    started = time.perf_counter()
    proc = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    elapsed = time.perf_counter() - started
    summary = _parse_summary(proc.stderr)
    error = _validate_result(proc.returncode, summary, task.expected)
    ran, skipped = summary if summary is not None else (0, 0)
    return task.label, proc.returncode, elapsed, ran, skipped, error, proc.stdout, proc.stderr


def _self_check() -> None:
    import tempfile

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

    assert _parse_shard('1/4') == (1, 4)
    assert _parse_shard('4/4') == (4, 4)
    for bad in ('0/4', '5/4', '1/0', 'abc', '1/2/3'):
        try:
            _parse_shard(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f'Shard invalide accepté : {bad}')

    failed_suite = unittest.TestLoader().loadTestsFromName('unittest_inexistant_self_check')
    try:
        _collect_units(failed_suite)
    except RuntimeError:
        pass
    else:
        raise AssertionError('Échec attendu pour _FailedTest')

    # Vérifier le découpage round-robin, la préservation des classes à setUpClass et l'exécution de setUpModule
    with tempfile.TemporaryDirectory() as tmp:
        fake_root = Path(tmp).resolve()
        tests_dir = fake_root / 'tests'
        tests_dir.mkdir()
        (tests_dir / 'test_split_ok.py').write_text(
            'import unittest\n'
            'MODULE_RAN = False\n'
            'def setUpModule():\n'
            '    global MODULE_RAN\n'
            '    MODULE_RAN = True\n'
            'class Alpha(unittest.TestCase):\n'
            '    def test_a(self): self.assertTrue(MODULE_RAN)\n'
            '    def test_b(self): self.assertTrue(MODULE_RAN)\n'
            '    def test_c(self): self.assertTrue(MODULE_RAN)\n'
            'class Beta(unittest.TestCase):\n'
            '    def test_d(self): self.assertTrue(MODULE_RAN)\n'
            '    def test_e(self): self.assertTrue(MODULE_RAN)\n',
            encoding='utf-8',
        )
        (tests_dir / 'test_cls_fixture.py').write_text(
            'import unittest\n'
            'class WithFixture(unittest.TestCase):\n'
            '    @classmethod\n'
            '    def setUpClass(cls): pass\n'
            '    def test_1(self): pass\n'
            '    def test_2(self): pass\n'
            '    def test_3(self): pass\n',
            encoding='utf-8',
        )
        saved_path = list(sys.path)
        saved_mods = {name: sys.modules.get(name) for name in ('test_split_ok', 'test_cls_fixture')}
        try:
            sys.path.insert(0, str(tests_dir))
            suite = unittest.TestLoader().discover(str(tests_dir), top_level_dir=str(tests_dir))
            units, count = _collect_units(suite, root=fake_root, chunk_size=2)
            assert count == 8, count
            split_units = [u for u in units if u.pattern == 'test_split_ok.py']
            fixture_units = [u for u in units if u.pattern == 'test_cls_fixture.py']
            assert len(split_units) == 3, split_units
            assert all(u.test_ids is not None for u in split_units)
            # Round-robin mélange Alpha et Beta dans les deux premiers lots
            assert any('Alpha' in tid for tid in split_units[0].test_ids)
            assert any('Beta' in tid for tid in split_units[0].test_ids)
            # Une classe avec setUpClass reste dans un module non découpé
            assert len(fixture_units) == 1 and fixture_units[0].test_ids is None
            # Vérifier que `python -m unittest <id>` lance bien setUpModule depuis fake_root
            proc = subprocess.run(
                [sys.executable, '-m', 'unittest', *split_units[0].test_ids],
                cwd=fake_root,
                capture_output=True,
                text=True,
            )
            assert proc.returncode == 0, proc.stderr
            assert _parse_summary(proc.stderr) == (len(split_units[0].test_ids), 0), proc.stderr
            # Désactiver le découpage avec chunk_size=0
            whole, whole_count = _collect_units(suite, root=fake_root, chunk_size=0)
            assert whole_count == 8 and len(whole) == 2 and all(u.test_ids is None for u in whole)
        finally:
            sys.path[:] = saved_path
            for name, mod in saved_mods.items():
                if mod is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = mod

    fake_units = [
        TestUnit(f'tests/test_{i}.py', 'tests', f'test_{i}.py', None, i + 1, (i + 1) * 100, False)
        for i in range(9)
    ]
    seen_labels: list[str] = []
    for idx in range(1, 5):
        shard = _select_shard(fake_units, idx, 4)
        seen_labels.extend(unit.label for unit in shard)
    assert len(seen_labels) == len(fake_units)
    assert set(seen_labels) == {unit.label for unit in fake_units}

    sample_tasks = [
        TestUnit('tests/test_a.py', 'tests', 'test_a.py', None, 10, 500, False),
        TestUnit('tests/test_service_processes.py', 'tests', 'test_service_processes.py', None, 32, 400, True),
        TestUnit('tests/test_b.py', 'tests', 'test_b.py', None, 5, 200, False),
    ]
    filtered = _filter_excluded(sample_tasks, {'tests/test_b.py'})
    assert [u.label for u in filtered] == ['tests/test_a.py', 'tests/test_service_processes.py']
    assert _check_total_outcome(10, 10, 0, True) is None
    assert _check_total_outcome(9, 10, 1, True) is not None
    assert _check_total_outcome(9, 10, 1, False) is None
    assert _check_total_outcome(9, 10, 0, False) is not None
    parallel, serial = _partition_units(sample_tasks)
    assert [u.label for u in parallel] == ['tests/test_a.py', 'tests/test_b.py']
    assert [u.label for u in serial] == ['tests/test_service_processes.py']

    lock = threading.Lock()
    active = 0
    parallel_done = 0

    def fake_runner(task: TestUnit):
        nonlocal active, parallel_done
        with lock:
            active += 1
            if task.serial:
                assert parallel_done == 2, f'tâches parallèles inachevées : {parallel_done}'
                assert active == 1, f'concurrence inattendue en phase séquentielle : {active}'
        if not task.serial:
            time.sleep(0.02)
        with lock:
            active -= 1
            if not task.serial:
                parallel_done += 1
        return task.label

    outcomes = _execute_plan(parallel, serial, 2, fake_runner)
    assert len(outcomes) == 3
    assert set(outcomes) == {'tests/test_a.py', 'tests/test_b.py', 'tests/test_service_processes.py'}

    # Vérifier le garde de classe sans dépendre d'instances
    class Plain(unittest.TestCase):
        pass

    class CustomTear(unittest.TestCase):
        @classmethod
        def tearDownClass(cls):
            pass

    assert not _has_class_fixture(Plain)
    assert _has_class_fixture(CustomTear)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Exécuter les tests unittest découverts en parallèle.')
    parser.add_argument('--workers', type=int, default=None, help='Nombre maximal de sous-processus parallèles.')
    parser.add_argument(
        '--chunk-size',
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f'Taille cible des lots pour les modules sans fixture de classe (défaut {DEFAULT_CHUNK_SIZE}, 0 désactive).',
    )
    parser.add_argument('--shard', type=str, default=None, help='Sous-ensemble déterministe au format INDEX/TOTAL.')
    parser.add_argument(
        '--serial-mode',
        choices=('all', 'parallel', 'serial'),
        default='all',
        help='Sélectionner toutes les phases, la phase parallèle seule ou la phase séquentielle seule.',
    )
    parser.add_argument(
        '--exclude',
        action='append',
        default=[],
        metavar='CHEMIN',
        help='Exclure un module de test (chemin relatif POSIX, répétable).',
    )
    parser.add_argument(
        '--fail-on-skip',
        action='store_true',
        help='Échouer si au moins un test est ignoré.',
    )
    parser.add_argument('--self-check', action='store_true', help='Exécuter les auto-vérifications du lanceur.')
    args = parser.parse_args(argv)

    if args.self_check:
        _self_check()
        print('self-check ok')
        return 0

    workers = args.workers if args.workers is not None else _default_workers()
    if workers < 1:
        parser.error('--workers doit être >= 1')
    if args.chunk_size < 0:
        parser.error('--chunk-size doit être >= 0')

    shard_spec: tuple[int, int] | None = None
    if args.shard is not None:
        if args.serial_mode != 'parallel':
            parser.error('--shard exige --serial-mode parallel')
        try:
            shard_spec = _parse_shard(args.shard)
        except ValueError as exc:
            parser.error(str(exc))

    root_str = str(ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    started = time.perf_counter()
    try:
        suite = unittest.TestLoader().discover(str(ROOT / 'tests'))
        units, discovered = _collect_units(suite, ROOT, chunk_size=args.chunk_size)
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1

    excluded = {path.strip().replace('\\', '/') for path in args.exclude if path.strip()}
    units = _filter_excluded(units, excluded)
    if not units:
        print('ERROR: aucune unité de test restante après filtrage', file=sys.stderr)
        return 1

    parallel_tasks, serial_tasks = _partition_units(units)
    if args.serial_mode == 'parallel':
        serial_tasks = []
    elif args.serial_mode == 'serial':
        parallel_tasks = []

    if shard_spec is not None:
        parallel_tasks = _select_shard(parallel_tasks, shard_spec[0], shard_spec[1])

    selected_units = parallel_tasks + serial_tasks
    expected_total = sum(unit.expected for unit in selected_units)
    results = _execute_plan(
        parallel_tasks,
        serial_tasks,
        workers,
        lambda task: _run_unit(task, ROOT),
    )

    elapsed = time.perf_counter() - started
    total_ran = sum(item[3] for item in results)
    total_skipped = sum(item[4] for item in results)
    failed = [item for item in results if item[5] is not None]

    for label, returncode, duration, _ran, _skipped, error, stdout, stderr in failed:
        print(f'=== FAIL {label} ({error}, rc={returncode}, {duration:.2f}s) ===', file=sys.stderr)
        if stdout:
            sys.stderr.write(stdout if stdout.endswith('\n') else stdout + '\n')
        if stderr:
            sys.stderr.write(stderr if stderr.endswith('\n') else stderr + '\n')

    if not failed:
        outcome_error = _check_total_outcome(total_ran, expected_total, total_skipped, args.fail_on_skip)
        if outcome_error is not None:
            print(f'ERROR: {outcome_error}', file=sys.stderr)
            return 1

    shard_info = f'shard={shard_spec[0]}/{shard_spec[1]}, ' if shard_spec is not None else ''
    print('-' * 70, file=sys.stderr)
    print(
        f'Ran {total_ran} tests across {len(selected_units)} units in {elapsed:.3f}s '
        f'({shard_info}units={len(selected_units)}, expected={expected_total}, '
        f'discovered={discovered}, workers={workers}, serial={len(serial_tasks)}, skipped={total_skipped})',
        file=sys.stderr,
    )
    if failed:
        print(f'FAILED (units={len(failed)})', file=sys.stderr)
        return 1
    suffix = f' (skipped={total_skipped})' if total_skipped else ''
    print(f'OK{suffix}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
