"""Calculer la prochaine version produit depuis les commits Conventional Commits sans tags Git."""
import argparse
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


def messages(repo, base, head, *, reverse=False):
    args = ['git', '-C', str(repo), 'log', '--no-merges']
    if reverse:
        args.append('--reverse')
    args.extend(['--format=%s%x00%b%x1e', f'{base}..{head}'])
    raw = subprocess.check_output(args, text=True)
    result = []
    for entry in raw.split('\x1e'):
        fields = entry.strip('\r\n').split('\x00', 1)
        if len(fields) == 2 and fields[0]:
            result.append((fields[0], fields[1]))
    return result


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


def decision(repo, head, base=None, pre_release=None, bootstrap_pre_release=False, base_version=None):
    repo = Path(repo).resolve()
    if bootstrap_pre_release and not pre_release:
        raise ValueError('L’amorçage de préversion exige un suffixe explicite')
    head = git(repo, 'rev-parse', head + '^{commit}')
    base_commit = base or git(repo, 'rev-parse', head + '^')
    base_commit = git(repo, 'rev-parse', base_commit + '^{commit}')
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
    parser.add_argument('--pre-release', default='')
    parser.add_argument('--bootstrap-pre-release', action='store_true')
    parser.add_argument('--base-version', default='')
    args = parser.parse_args()
    print(json.dumps(decision(
        args.repo, args.head, args.base, args.pre_release,
        args.bootstrap_pre_release, args.base_version or None), sort_keys=True))


if __name__ == '__main__':
    main()
