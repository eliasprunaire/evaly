from pathlib import Path
import unittest
from unittest.mock import patch

from tools import release


class ReleaseTests(unittest.TestCase):
    def test_conventional_commit_precedence_and_zero_major_policy(self):
        self.assertEqual('patch', release.classify('fix(web): corriger la vue'))
        self.assertEqual('minor', release.classify('feat: ajouter la comparaison'))
        self.assertIsNone(release.classify('feat(ci): modifier le pipeline'))
        # Un refactor ou une optimisation fusionnés partent en production comme un correctif
        self.assertEqual('patch', release.classify('refactor(privacy): retirer un code mort'))
        self.assertEqual('patch', release.classify('perf: accélérer la page'))
        self.assertIsNone(release.classify('chore: ranger le dépôt'))
        self.assertEqual('breaking', release.classify('fix!: retirer une option'))
        self.assertEqual('breaking', release.classify('fix: changer le contrat', 'BREAKING CHANGE: option retiree'))
        self.assertEqual('0.2.0', release.bump('0.1.9', 'breaking'))
        self.assertEqual('0.10.0', release.bump('0.9.9', 'breaking'))
        self.assertEqual('0.2.0-alpha.1', release.with_pre_release('0.2.0', 'alpha.1'))

    def test_tagless_version_is_monotonic_and_idempotent_without_tags(self):
        import subprocess
        import tempfile

        def git_in(repo: Path, *args: str) -> str:
            return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / 'repo'
            repo.mkdir()
            git_in(repo, 'init', '-b', 'main')
            git_in(repo, 'config', 'user.email', 'test@example.com')
            git_in(repo, 'config', 'user.name', 'Test User')
            (repo / 'benchmark').mkdir()
            (repo / 'benchmark' / '__init__.py').write_text("VERSION = '0.44.12'\n", encoding='utf-8')
            git_in(repo, 'add', '.')
            git_in(repo, 'commit', '-m', 'chore: anchor baseline')
            anchor_sha = git_in(repo, 'rev-parse', 'HEAD')

            (repo / 'a.txt').write_text('1\n', encoding='utf-8')
            git_in(repo, 'add', 'a.txt')
            git_in(repo, 'commit', '-m', 'fix(web): corriger un détail')
            fix_sha = git_in(repo, 'rev-parse', 'HEAD')

            (repo / 'README.md').write_text('doc\n', encoding='utf-8')
            git_in(repo, 'add', 'README.md')
            git_in(repo, 'commit', '-m', 'docs: ajouter une note')
            docs_sha = git_in(repo, 'rev-parse', 'HEAD')

            (repo / 'b.txt').write_text('2\n', encoding='utf-8')
            git_in(repo, 'add', 'b.txt')
            git_in(repo, 'commit', '-m', 'feat(api): nouvelle option')
            feat_sha = git_in(repo, 'rev-parse', 'HEAD')

            with patch.object(release, 'VERSION_ANCHOR_SHA', anchor_sha), \
                 patch.object(release, 'VERSION_ANCHOR', '0.44.12'):
                d1 = release.decision(repo, fix_sha, base=anchor_sha, pre_release='alpha.1')
                d1_repeat = release.decision(repo, fix_sha, base=anchor_sha, pre_release='alpha.1')
                d_docs = release.decision(repo, docs_sha, base=fix_sha)
                d2 = release.decision(repo, feat_sha, base=docs_sha, pre_release='alpha.1')

            self.assertEqual('0.44.13-alpha.1', d1['version'])
            self.assertEqual(d1, d1_repeat)
            self.assertIsNone(d_docs['version'])
            self.assertEqual('0.45.0-alpha.1', d2['version'])
            self.assertEqual('', git_in(repo, 'tag'))

    def test_explicit_bootstrap_can_create_first_alpha_without_product_commit(self):
        with patch.object(release, 'git', side_effect=['a' * 40, 'b' * 40, 'b' * 40]), \
             patch.object(release, '_is_ancestor', return_value=False), \
             patch.object(release, 'source_version', return_value='0.1.0'), \
             patch.object(release, 'messages', return_value=[]), \
             patch.object(release, 'next_level', return_value=None):
            decision = release.decision(
                Path('.'), 'HEAD', pre_release='alpha.1',
                bootstrap_pre_release=True)
        self.assertEqual('0.2.0-alpha.1', decision['version'])
        self.assertEqual('minor', decision['level'])

    def test_non_product_commits_do_not_release(self):
        self.assertIsNone(release.next_level([('docs: mettre a jour le runbook', '')]))
        self.assertIsNone(release.next_level([('feat(ci): construire le runtime', '')]))
        self.assertEqual('minor', release.next_level([
            ('fix: corriger un bug', ''), ('feat: ajouter une option', ''),
        ]))

    def test_release_workflow_is_serialized_tagless_and_disabled_until_activation(self):
        import tomllib

        workflow = Path('.github/workflows/release.yml').read_text(encoding='utf-8')
        ci_workflow = Path('.github/workflows/ci.yml').read_text(encoding='utf-8')
        wf_cfg = tomllib.loads(Path('.agents/workflow.toml').read_text(encoding='utf-8'))

        self.assertEqual(2, wf_cfg['tier'])
        self.assertEqual([], wf_cfg['direct_paths'])
        self.assertIn('concurrency:', ci_workflow)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", ci_workflow)

        self.assertIn("vars.BENCHMARK_RELEASE_ENABLED == 'true'", workflow)
        self.assertIn('group: benchmark-release-main', workflow)
        self.assertNotIn('contents: write', workflow)
        self.assertNotIn('gh release create', workflow)
        self.assertNotIn('refs/tags', workflow)
        self.assertIn('needs: prepare', workflow)
        self.assertIn('--version "$VERSION"', workflow)
        self.assertIn('--pre-release "$pre_release"', workflow)
        self.assertIn('--bootstrap-pre-release', workflow)
        self.assertIn('SHA256SUMS', workflow)
        self.assertIn('actions/upload-artifact@', workflow)
        self.assertIn('actions/download-artifact@', workflow)
        self.assertIn('BENCHMARK_DEPLOY_ENABLED', workflow)
        self.assertIn('runs-on: [bench-deploy]', workflow)
        self.assertNotIn('runs-on: [self-hosted,', workflow)
        self.assertIn('StrictHostKeyChecking=yes', workflow)
        self.assertIn('benchmark-delivery@10.10.0.33', workflow)
        self.assertIn('benchmark-release identity', workflow)
        self.assertNotIn('useradmin@10.10.0.33', workflow)
        self.assertIn('main_sha="$(git rev-parse origin/main^{commit})"', workflow)
        self.assertNotIn('cp "$receipt" "$RUNNER_TEMP/build-receipt.json"', workflow)

    def test_env_example_matches_the_variables_read_by_the_code(self):
        import os
        import re
        from benchmark import service
        text = Path('.env.example').read_text()
        # Blocs séparés par une ligne vide : (commentaire, noms affectés)
        blocks = []
        for block in text.split('\n\n'):
            lines = block.strip().splitlines()
            comment = ' '.join(line.lstrip('# ') for line in lines if line.startswith('#'))
            names = [line.split('=', 1)[0] for line in lines if not line.startswith('#') and '=' in line]
            blocks.append((comment, names))
        def block(name):
            return next(comment for comment, names in blocks if name in names)
        # Aucune valeur de clé, aucun chemin Vault
        self.assertEqual([], [line for line in text.splitlines() if not line.startswith('#') and '=' in line and line.split('=', 1)[1]])
        self.assertNotIn('secret/', text)
        self.assertRegex(block('TYPESAFE_API_KEY'), r'vault_env injecte JEV_API_KEY.*le runtime ne lit pas ce nom')
        grok = next(names for _, names in blocks if 'GROK_API_KEY' in names)
        self.assertEqual(['GROK_API_KEY', 'MINIMAX_API_KEY', 'MISTRAL_API_KEY'], grok)
        self.assertRegex(block('GROK_API_KEY'), r'[Ii]njectés par benchmark\.vault_env.*non lus par le runtime')
        self.assertEqual(['MIMO_API_KEY'], next(names for _, names in blocks if 'MIMO_API_KEY' in names))
        self.assertRegex(block('MIMO_API_KEY'), r'[Nn]i injecté par benchmark\.vault_env ni lu par le runtime')
        # Variables d'exploitation citées en commentaire : une valeur vide copiée dans .env bloquerait l'exécuteur
        for name in ('BENCHMARK_PRIVACY_JOURNAL', 'BENCHMARK_EXECUTOR_WORKERS', 'VAULT_BIN', 'BENCHMARK_ENV_FILE'):
            with self.subTest(name=name):
                self.assertRegex(text, r'(?m)^# ' + name + '=$')
                self.assertNotRegex(text, r'(?m)^' + name + '=')
        with patch.dict(os.environ, {'BENCHMARK_EXECUTOR_WORKERS': ''}), self.assertRaises(ValueError):
            service.executor_workers()
        for name, default in (('BENCHMARK_PRIVACY_JOURNAL', 'privacy-revocations/revocations.jsonl'),
                              ('BENCHMARK_EXECUTOR_WORKERS', '64'), ('VAULT_BIN', 'vault'), ('BENCHMARK_ENV_FILE', './.env')):
            with self.subTest(default=name):
                comment = re.search(r'(?m)^# (?!' + name + '=)(.*)\n# ' + name + '=$', text)
                self.assertIsNotNone(comment)
                self.assertIn(default, comment.group(1))


    def test_release_tool_avoids_git_tags(self):
        source = Path('tools/release.py').read_text(encoding='utf-8')
        self.assertNotIn("'tag'", source)
        self.assertNotIn('refs/tags', source)
        self.assertIn('VERSION_ANCHOR_SHA', source)


if __name__ == '__main__':
    unittest.main()
