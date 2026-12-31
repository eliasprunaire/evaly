"""Calculer la prochaine version produit depuis les commits Conventional Commits sans tags Git."""
import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path


SEMVER_IDENTIFIER = r'(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)'
SEMVER = re.compile(
    rf'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
    rf'(?:-{SEMVER_IDENTIFIER}(?:\.{SEMVER_IDENTIFIER})*)?'
    rf'(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$')
PRE_RELEASE = re.compile(rf'^{SEMVER_IDENTIFIER}(?:\.{SEMVER_IDENTIFIER})*$')
COMMIT = re.compile(r'^(?P<kind>[a-z]+)(?:\((?P<scope>[^)]*)\))?(?P<breaking>!)?:\s')
RECEIPT_DESCRIPTION = re.compile(
    rf'^Evaly\s+(?P<version>(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)'
    rf'(?:-{SEMVER_IDENTIFIER}(?:\.{SEMVER_IDENTIFIER})*)?'
    rf'(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)(?:\s+\([0-9a-f]{{12}}\))?$')
# Ancre historique correspondant au dernier jalon taggé v0.44.12-alpha ; aucun nouveau tag n'est lu ni créé.
VERSION_ANCHOR_SHA = '8916fd524fe4491058c436025c143a737e7cf876'
VERSION_ANCHOR = '0.44.12'

# Les chemins ne suffisent pas. Seules les transitions vérifiées de J1 sont exemptées.
J1_REFERENCE = Path(__file__).with_name('release-j1.json')
J1_COMPANIONS = frozenset({
    'tests/test_parcours_complet.py', 'tests/test_web_access.py',
    'tests/test_web_boundary.py', 'tests/test_runtime_bundle.py',
    'tests/test_release.py', 'tests/privacy_browser.test.cjs',
    'pyrightconfig.json', '.github/workflows/ci.yml', '.github/workflows/release.yml',
    '.agents/workflow.toml', 'tools/release.py', 'docs/release.md',
})


def git(repo, *arguments):
    return subprocess.check_output(['git', '-C', str(repo), *arguments], text=True).strip()


def _is_ancestor(repo, ancestor, descendant):
    return subprocess.run(
        ['git', '-C', str(repo), 'merge-base', '--is-ancestor', ancestor, descendant],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode == 0


def classify(subject, body=''):
    match = COMMIT.match(subject)
    if match is None:
        return None
    if match['scope'] == 'ci':
        return None
    if match['breaking'] or re.search(r'^BREAKING CHANGE:', body, re.MULTILINE):
        return 'breaking'
    # refactor et perf changent le code livré : sans version, ils resteraient fusionnés hors production
    return {'feat': 'minor', 'fix': 'patch', 'refactor': 'patch', 'perf': 'patch'}.get(match['kind'])


def bump(version, level):
    core = version.split('+', 1)[0].split('-', 1)[0]
    major, minor, patch = (int(part) for part in core.split('.'))
    if level == 'breaking':
        return f'{major + 1}.0.0' if major else f'0.{minor + 1}.0'
    if level == 'minor':
        return f'{major}.{minor + 1}.0'
    if level == 'patch':
        return f'{major}.{minor}.{patch + 1}'
    raise ValueError('Niveau SemVer inconnu')


def with_pre_release(version, suffix):
    if not suffix:
        return version
    if PRE_RELEASE.fullmatch(suffix) is None:
        raise ValueError('Suffixe de préversion invalide')
    return f'{version}-{suffix}'


def next_level(messages_list):
    levels = {classify(subject, body) for subject, body in messages_list}
    if 'breaking' in levels:
        return 'breaking'
    if 'minor' in levels:
        return 'minor'
    if 'patch' in levels:
        return 'patch'
    return None


def _personal(changes):
    """Exclure les fichiers privés et les seules adaptations partagées vérifiées de J1."""
    shared = {path: raw for path, raw in changes.items() if not path.startswith('evaly_personal/')}
    if not shared:
        return bool(changes)
    has_private = len(shared) < len(changes)
    reference = shared.pop('tools/release-j1.json', None)
    if not shared or shared.keys() - J1_COMPANIONS or not (has_private or reference):
        return False

    # Lire la référence du calculateur, pas celle que pourrait proposer --repo.
    data = J1_REFERENCE.read_bytes()
    approved = json.loads(data)
    if (not isinstance(approved, dict) or set(approved) != {'initial', 'correction', 'combined'}
            or not all(isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', v) for v in approved.values())):
        raise ValueError('Référence de publication J1 invalide')
    # Les modes et les deux objets de chaque chemin font partie de la preuve.
    records = ''.join(f'{shared[path]}\0{path}\0' for path in sorted(shared))
    digest = hashlib.sha256(records.encode('ascii')).hexdigest()
    if reference is None:
        return digest == approved['initial']
    # La référence ne peut pas contenir sa propre empreinte. Seul son ajout exact
    # est admis dans la correction du filtre ou dans le regroupement complet.
    blob = subprocess.check_output(['git', 'hash-object', '--stdin'], input=data).decode('ascii').strip()
    if reference != f':000000 100644 {"0" * 40} {blob} A':
        return False
    return digest == approved['correction'] or (has_private and digest == approved['combined'])


def _changes(fields):
    """Lire les paires en-tête brut et chemin de git --raw -z, sans détection de renommage."""
    changes = {}
    for raw in fields:
        if not raw:
            return changes
        # Le premier en-tête suit le message du commit après un saut de ligne.
        header = raw.removeprefix('\n')
        path = next(fields, None)
        if not header.startswith(':') or not path or path in changes:
            raise ValueError('Changement Git invalide')
        changes[path] = header
    raise ValueError('Liste de changements Git incomplète')


def _commits(repo, base, head, *, reverse=False):
    """Un seul parcours Git. Un chemin ne peut pas contenir NUL ni être vide."""
    args = ['git', '-C', str(repo), 'log', '--no-merges', '--no-show-signature',
            '--no-notes', '--no-renames', '--raw', '--no-abbrev', '-z', '--format=%x00%s%x00%b']
    if reverse:
        args.append('--reverse')
    raw = subprocess.check_output([*args, f'{base}..{head}', '--'])
    fields = iter(raw.decode('utf-8', 'surrogateescape').split('\0'))
    if next(fields) != '':
        raise ValueError('Début du journal Git invalide')
    while (subject := next(fields, None)) is not None:
        body = next(fields, None)
        if body is None:
            raise ValueError('Message Git incomplet')
        yield subject, body, _changes(fields)


def messages(repo, base, head, *, reverse=False):
    return [(subject, body) for subject, body, changes in _commits(repo, base, head, reverse=reverse)
            if subject and not _personal(changes)]


def _personal_event(repo, before, head):
    if (re.fullmatch(r'[0-9a-f]{40}', before) is None or before == head
            or not _is_ancestor(repo, before, head)):
        raise ValueError('Impossible de délimiter l’envoi sur main')
    # La résolution d’une fusion peut à elle seule modifier le produit. À l’inverse,
    # deux commits publics peuvent se compenser et laisser les mêmes arbres.
    raw = subprocess.check_output(['git', '-C', str(repo), 'diff', '--raw', '--no-abbrev', '--no-renames',
                                   '--no-ext-diff', '-z', before, head, '--'])
    fields = iter(raw.decode('utf-8', 'surrogateescape').split('\0'))
    changes = _changes(fields)
    if next(fields, None) is not None:
        raise ValueError('Différence Git invalide')
    if changes and not _personal(changes):
        return False
    return all(_personal(delta) for _, _, delta in _commits(repo, before, head))


def source_version(repo, head):
    raw = subprocess.check_output(
        ['git', '-C', str(repo), 'show', f'{head}:benchmark/__init__.py'], text=True)
    match = re.search(r"^VERSION = '([^']+)'$", raw, re.MULTILINE)
    if match is None or SEMVER.fullmatch(match[1]) is None:
        raise ValueError('Version source absente ou invalide')
    return match[1]


def receipt_version(description):
    match = RECEIPT_DESCRIPTION.fullmatch(description.strip())
    if match is None:
        raise ValueError('Description de reçu evaly/release-receipt invalide')
    return match['version']


def _core_version(version):
    if SEMVER.fullmatch(version) is None:
        raise ValueError('Version SemVer invalide')
    return version.split('+', 1)[0].split('-', 1)[0]


def _core_key(version):
    return tuple(int(part) for part in _core_version(version).split('.'))


def _semver_key(version):
    core = _core_key(version)
    _, _, pre = version.split('+', 1)[0].partition('-')
    if not pre:
        return core, ((2, ''),)
    return core, tuple((0, int(item)) if item.isdigit() else (1, item) for item in pre.split('.'))


def _fold_version(start_version, commit_messages):
    current = _core_version(start_version)
    for subject, body in commit_messages:
        commit_level = classify(subject, body)
        if commit_level is not None:
            current = bump(current, commit_level)
    return current


def decision(repo, head, base=None, pre_release=None, bootstrap_pre_release=False, base_version=None,
             *, event_base=None):
    repo = Path(repo).resolve()
    if bootstrap_pre_release and not pre_release:
        raise ValueError('L’amorçage de préversion exige un suffixe explicite')
    head = git(repo, 'rev-parse', head + '^{commit}')
    base_commit = base or git(repo, 'rev-parse', head + '^')
    base_commit = git(repo, 'rev-parse', base_commit + '^{commit}')
    if event_base is not None and _personal_event(repo, event_base, head):
        return {'base': base_commit, 'head': head, 'level': None, 'version': None}
    base_messages = messages(repo, base_commit, head, reverse=True)
    level = next_level(base_messages)
    if level is None and bootstrap_pre_release:
        level = 'minor'
    if level is None:
        return {'base': base_commit, 'head': head, 'level': None, 'version': None}
    if _is_ancestor(repo, VERSION_ANCHOR_SHA, head):
        current = _fold_version(VERSION_ANCHOR, messages(repo, VERSION_ANCHOR_SHA, head, reverse=True))
        if current == VERSION_ANCHOR:
            current = bump(current, level)
    else:
        current = bump(source_version(repo, head), level)
    if base_version:
        floor = _fold_version(base_version, base_messages)
        if _core_key(floor) > _core_key(current):
            current = floor
        if _semver_key(with_pre_release(current, pre_release)) <= _semver_key(base_version):
            current = bump(current, level)
    version = with_pre_release(current, pre_release)
    return {'base': base_commit, 'head': head, 'level': level, 'version': version}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--head', required=True)
    parser.add_argument('--base')
    parser.add_argument('--event-base', help='SHA précédant cet envoi sur main, distinct du dernier reçu')
    parser.add_argument('--pre-release', default='')
    parser.add_argument('--bootstrap-pre-release', action='store_true')
    parser.add_argument('--base-version', default='')
    args = parser.parse_args()
    print(json.dumps(decision(
        args.repo, args.head, args.base, args.pre_release,
        args.bootstrap_pre_release, args.base_version or None, event_base=args.event_base), sort_keys=True))


if __name__ == '__main__':
    main()
