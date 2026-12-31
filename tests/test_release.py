import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import tomllib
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

    @staticmethod
    def _git(repo: Path, *args: str) -> str:
        return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()

    @classmethod
    def _commit_file(cls, repo: Path, relative_path: str, content: str, message: str) -> str:
        target = repo / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')
        cls._git(repo, 'add', relative_path)
        cls._git(repo, 'commit', '-m', message)
        return cls._git(repo, 'rev-parse', 'HEAD')

    @classmethod
    def _init_release_repo(cls, root: Path) -> tuple[Path, str]:
        repo = root / 'repo'
        repo.mkdir()
        cls._git(repo, 'init', '-b', 'main')
        cls._git(repo, 'config', 'user.email', 'test@example.com')
        cls._git(repo, 'config', 'user.name', 'Test User')
        anchor_sha = cls._commit_file(
            repo, 'benchmark/__init__.py', "VERSION = '0.44.12'\n", 'chore: anchor baseline')
        return repo, anchor_sha

    def test_tagless_version_is_monotonic_and_idempotent_without_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, anchor_sha = self._init_release_repo(Path(tmp))
            fix_sha = self._commit_file(repo, 'a.txt', '1\n', 'fix(web): corriger un détail')
            docs_sha = self._commit_file(repo, 'README.md', 'doc\n', 'docs: ajouter une note')
            feat_sha = self._commit_file(repo, 'b.txt', '2\n', 'feat(api): nouvelle option')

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
            self.assertEqual('', self._git(repo, 'tag'))

    def test_undelivered_fix_remains_eligible_across_following_docs_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, anchor_sha = self._init_release_repo(Path(tmp))
            self._commit_file(repo, 'a.txt', '1\n', 'fix(web): corriger un détail')
            docs_sha = self._commit_file(repo, 'README.md', 'doc 1\n', 'docs: ajouter une note')
            docs2_sha = self._commit_file(repo, 'README.md', 'doc 2\n', 'docs: préciser le guide')

            with patch.object(release, 'VERSION_ANCHOR_SHA', anchor_sha), \
                 patch.object(release, 'VERSION_ANCHOR', '0.44.12'):
                pending = release.decision(repo, docs_sha, base=anchor_sha, pre_release='alpha.1')
                after_receipt = release.decision(repo, docs2_sha, base=docs_sha)
                same_sha = release.decision(repo, docs_sha, base=docs_sha)
                bootstrapped = release.decision(
                    repo, docs_sha, base=docs_sha, pre_release='alpha.2', bootstrap_pre_release=True)

            self.assertEqual('patch', pending['level'])
            self.assertEqual('0.44.13-alpha.1', pending['version'])
            self.assertIsNone(after_receipt['version'])
            self.assertIsNone(same_sha['version'])
            self.assertEqual('0.44.13-alpha.2', bootstrapped['version'])

    def test_bootstrap_prerelease_floor_is_preserved_for_subsequent_commits(self):
        self.assertEqual('0.45.0-alpha.1', release.receipt_version('Evaly 0.45.0-alpha.1 (0123456789ab)'))
        self.assertEqual('0.45.0', release.receipt_version('Evaly 0.45.0'))
        with self.assertRaises(ValueError):
            release.receipt_version('invalid status')

        with tempfile.TemporaryDirectory() as tmp:
            repo, anchor_sha = self._init_release_repo(Path(tmp))
            docs1_sha = self._commit_file(repo, 'README.md', 'doc 1\n', 'docs: amorcer les notes')
            docs2_sha = self._commit_file(repo, 'README.md', 'doc 2\n', 'docs: completer les notes')
            fix1_sha = self._commit_file(repo, 'a.txt', '1\n', 'fix(web): corriger un détail')
            feat1_sha = self._commit_file(repo, 'b.txt', '2\n', 'feat(api): nouvelle option')

            with patch.object(release, 'VERSION_ANCHOR_SHA', anchor_sha), \
                 patch.object(release, 'VERSION_ANCHOR', '0.44.12'):
                boot = release.decision(
                    repo, docs1_sha, base=anchor_sha, pre_release='alpha.1', bootstrap_pre_release=True)
                docs_only = release.decision(
                    repo, docs2_sha, base=docs1_sha, base_version=boot['version'])
                after_fix = release.decision(
                    repo, fix1_sha, base=docs1_sha, pre_release='alpha.1', base_version=boot['version'])
                after_feat = release.decision(
                    repo, feat1_sha, base=fix1_sha, pre_release='alpha.1', base_version=after_fix['version'])
                reboot_alpha2 = release.decision(
                    repo, docs1_sha, base=docs1_sha, pre_release='alpha.2',
                    bootstrap_pre_release=True, base_version=boot['version'])
                reboot_same_alpha = release.decision(
                    repo, docs1_sha, base=docs1_sha, pre_release='alpha.1',
                    bootstrap_pre_release=True, base_version=boot['version'])
                reboot_from_stable = release.decision(
                    repo, docs1_sha, base=docs1_sha, pre_release='alpha.1',
                    bootstrap_pre_release=True, base_version='0.45.0')
                downgrade_alpha = release.decision(
                    repo, docs1_sha, base=docs1_sha, pre_release='alpha.1',
                    bootstrap_pre_release=True, base_version='0.45.0-alpha.2')
                downgrade_numeric = release.decision(
                    repo, docs1_sha, base=docs1_sha, pre_release='alpha.2',
                    bootstrap_pre_release=True, base_version='0.45.0-alpha.10')
                upgrade_numeric = release.decision(
                    repo, docs1_sha, base=docs1_sha, pre_release='alpha.10',
                    bootstrap_pre_release=True, base_version='0.45.0-alpha.2')
                downgrade_beta = release.decision(
                    repo, docs1_sha, base=docs1_sha, pre_release='alpha.9',
                    bootstrap_pre_release=True, base_version='0.45.0-beta.1')

            self.assertEqual('0.45.0-alpha.1', boot['version'])
            self.assertIsNone(docs_only['version'])
            self.assertEqual('0.45.1-alpha.1', after_fix['version'])
            self.assertEqual('0.46.0-alpha.1', after_feat['version'])
            self.assertEqual('0.45.0-alpha.2', reboot_alpha2['version'])
            self.assertEqual('0.46.0-alpha.1', reboot_same_alpha['version'])
            self.assertEqual('0.46.0-alpha.1', reboot_from_stable['version'])
            self.assertEqual('0.46.0-alpha.1', downgrade_alpha['version'])
            self.assertEqual('0.46.0-alpha.2', downgrade_numeric['version'])
            self.assertEqual('0.45.0-alpha.10', upgrade_numeric['version'])
            self.assertEqual('0.46.0-alpha.9', downgrade_beta['version'])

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
        workflow = Path('.github/workflows/release.yml').read_text(encoding='utf-8')
        ci_workflow = Path('.github/workflows/ci.yml').read_text(encoding='utf-8')
        wf_cfg = tomllib.loads(Path('.agents/workflow.toml').read_text(encoding='utf-8'))
        contributing = Path('CONTRIBUTING.md').read_text(encoding='utf-8')
        release_doc = Path('docs/release.md').read_text(encoding='utf-8')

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
        self.assertIn('statuses: read', workflow)
        self.assertIn('statuses: write', workflow)
        self.assertIn('record-receipt:', workflow)
        self.assertIn('evaly/release-receipt', workflow)
        self.assertIn("needs.prepare.result == 'success'", workflow)
        self.assertIn('artifact_sha256: ${{ steps.build.outputs.artifact_sha256 }}', workflow)
        self.assertIn('VERSION_ANCHOR_SHA', workflow)
        self.assertNotIn('création ou reprise sûre du tag', contributing)
        self.assertIn('evaly/release-receipt', contributing)
        self.assertIn('evaly/release-receipt', release_doc)
        self.assertIn('receipt_version', workflow)
        self.assertIn('--base-version', workflow)
        self.assertIn('if [ "$GITHUB_EVENT_NAME" = "push" ]', workflow)
        self.assertIn('--event-base "$BEFORE_SHA"', workflow)
        self.assertIn('"${event_args[@]}"', workflow)
        self.assertIn('--event-base', release_doc)
        self.assertIn(
            "if: ${{ needs.prepare.result == 'success' && needs.prepare.outputs.eligible == 'true' && needs.deploy.result == 'success' }}",
            workflow,
        )
        self.assertNotIn("needs.deploy.result == 'skipped'", workflow)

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


    def test_j1_prive_et_regroupement_sans_version_avec_et_sans_ancre(self):
        companions = (
            'tests/test_parcours_complet.py', 'tests/test_web_access.py',
            'tests/test_web_boundary.py', 'tests/test_runtime_bundle.py',
            'tests/test_release.py', 'tests/privacy_browser.test.cjs',
            'pyrightconfig.json', '.github/workflows/ci.yml', '.github/workflows/release.yml',
            '.agents/workflow.toml', 'tools/release.py', 'docs/release.md',
        )
        with tempfile.TemporaryDirectory() as tmp:
            repo, base = self._init_release_repo(Path(tmp))
            self.assertEqual(set(companions), release.J1_COMPANIONS)
            for path in companions:
                (repo / path).parent.mkdir(parents=True, exist_ok=True)
                (repo / path).write_text('accompagnement\n')
            self._git(repo, 'add', *companions)
            first = self._commit_file(repo, 'evaly_personal/rapport.py', '1\n', 'feat: tout J1')
            # Les douze noms, même réunis, ne font pas approuver un contenu inconnu.
            self.assertEqual('minor', release.decision(repo, first, base=base)['level'])
            # Figer les trois transitions de cette fixture hors du dépôt examiné.
            for path in ('tools/release.py', 'tests/test_release.py', 'docs/release.md'):
                (repo / path).write_text('correction du filtre\n')
                self._git(repo, 'add', path)
            corrected_tree = self._git(repo, 'write-tree')

            def fingerprint(start, end):
                raw = subprocess.check_output([
                    'git', '-C', str(repo), 'diff', '--raw', '--no-abbrev', '--no-renames',
                    '-z', start, end, '--', *companions])
                return hashlib.sha256(raw).hexdigest()

            reference = Path(tmp) / 'reference.json'
            fingerprints = {'initial': fingerprint(base, first),
                            'correction': fingerprint(first, corrected_tree),
                            'combined': fingerprint(base, corrected_tree)}
            reference.write_text(json.dumps(fingerprints))
            self.enterContext(patch.object(release, 'J1_REFERENCE', reference))
            self.assertIsNone(release.decision(repo, first, base=base)['version'])
            marker = 'tools/release-j1.json'
            (repo / marker).write_bytes(reference.read_bytes())
            self._git(repo, 'add', marker)
            combined = self._git(repo, 'write-tree')

            def grouped(parent, tree=combined):
                return self._git(repo, 'commit-tree', tree, '-p', parent, '-m', 'fix: regroupement')

            correction, squash = grouped(first), grouped(base)
            for start, head in ((first, correction), (base, correction), (base, squash)):
                self.assertIsNone(release.decision(repo, head, base=start, event_base=start)['version'])
            # Une référence endommagée ne doit pas provoquer la publication de J1.
            with self.subTest(reference='invalide'):
                reference.write_text(json.dumps(dict(fingerprints, initial='invalide')))
                with self.assertRaises(ValueError):
                    release.decision(repo, first, base=base)
            reference.write_text(json.dumps(fingerprints))
            # Mêmes chemins, une seule différence de contenu ou de mode. La référence
            # proposée dans la plage ne peut pas se substituer à celle du calculateur.
            for path in (*companions, marker):
                with self.subTest(fichier=path):
                    self._git(repo, 'read-tree', combined)
                    (repo / path).write_text('correction publique\n')
                    self._git(repo, 'add', path)
                    altered = grouped(base, self._git(repo, 'write-tree'))
                    self.assertEqual('patch', release.decision(repo, altered, base=base, event_base=base)['level'])
            self._git(repo, 'read-tree', combined)
            script = 'tools/release.py'
            blob = self._git(repo, 'rev-parse', combined + ':' + script)
            self._git(repo, 'update-index', '--cacheinfo', '100755', blob, script)
            mode = grouped(base, self._git(repo, 'write-tree'))
            self.assertEqual('patch', release.decision(repo, mode, base=base)['level'])
            # Même destination mais état de départ différent sur un chemin partagé.
            self._git(repo, 'read-tree', base)
            old_blob = self._git(repo, 'rev-parse', first + ':' + script)
            self._git(repo, 'update-index', '--add', '--cacheinfo', '100644', old_blob, script)
            different = grouped(base, self._git(repo, 'write-tree'))
            self.assertEqual('patch', release.decision(repo, grouped(different), base=different)['level'])
            self._git(repo, 'read-tree', first)
            for index, message in enumerate(('fix: préciser', 'feat!: changement',
                                             'refactor(personal): extraire', 'perf: accélérer',
                                             'feat: modifier\n\nBREAKING CHANGE: rupture')):
                last = self._commit_file(repo, 'evaly_personal/ligne\nprivée', str(index), message)
                self.assertIsNone(release.decision(repo, last, base=base, event_base=base)['version'])
            self._git(repo, 'rm', '--cached', 'evaly_personal/rapport.py')
            self._git(repo, 'commit', '-m', 'fix: retrait du fichier privé')
            last = self._git(repo, 'rev-parse', 'HEAD')
            self.assertIsNone(release.decision(repo, last, base=base)['version'])
            public = self._commit_file(repo, 'benchmark/main.py', '1', 'fix(personal): produit')
            self.assertEqual('0.44.13', release.decision(repo, public, base=base, event_base=base)['version'])
            with patch.object(release, 'VERSION_ANCHOR_SHA', base):
                self.assertEqual('0.44.13', release.decision(repo, public, base=last)['version'])
                self.assertEqual('0.60.1', release.decision(
                    repo, public, base=base, base_version='0.60.0', event_base=base)['version'])
                manual = release.decision(repo, last, base=base, pre_release='alpha.1', bootstrap_pre_release=True)
                self.assertEqual('0.45.0-alpha.1', manual['version'])
            companion = self._commit_file(repo, 'tools/release.py', 'seul', 'fix: outil seul')
            self.assertEqual('patch', release.decision(repo, companion, base=public)['level'])
            (repo / 'evaly_personal/a').write_text('privé')
            self._git(repo, 'add', 'evaly_personal/a')
            mixed = self._commit_file(repo, 'benchmark_web/site.py', '2', 'feat(personal): mixte')
            self.assertEqual('minor', release.decision(repo, mixed, base=companion, event_base=companion)['level'])
            (repo / 'evaly_personal/a').write_text('privé modifié')
            self._git(repo, 'add', 'evaly_personal/a')
            other = self._commit_file(repo, 'tests/hors_liste.py', '3', 'feat: hors liste')
            self.assertEqual('minor', release.decision(repo, other, base=mixed)['level'])

    def test_correctif_de_livraison_conserve_avec_ou_sans_regroupement_j1(self):
        for path, before, after in (
            ('tools/release.py', 'return patch + 2', 'return patch + 1'),
            ('.github/workflows/release.yml', 'run: livrer', 'run: livrer --base "$base"'),
        ):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as tmp:
                repo, anchor = self._init_release_repo(Path(tmp))
                base = self._commit_file(repo, path, before, 'chore: état initial')
                private = self._commit_file(repo, 'evaly_personal/rapport.py', '1', 'feat: privé')
                subject = 'fix(release): corriger la livraison publique'
                separate = self._commit_file(repo, path, after, subject)
                tree = self._git(repo, 'rev-parse', separate + '^{tree}')
                mixed = self._git(repo, 'commit-tree', tree, '-p', base, '-m', subject)
                self.assertEqual('0.44.13', release.decision(repo, separate, base=private)['version'])
                # Même point de départ, même arbre final et même correction.
                for head in (separate, mixed):
                    for event in (base, None):
                        with self.subTest(grouped=head == mixed, event=event is not None):
                            result = release.decision(repo, head, base=base, event_base=event)
                            self.assertEqual(('patch', '0.44.13'), (result['level'], result['version']))
                with patch.object(release, 'VERSION_ANCHOR_SHA', anchor):
                    (repo / 'README.md').write_text('précision')
                    self._git(repo, 'add', 'README.md')
                    docs = self._git(repo, 'commit-tree', self._git(repo, 'write-tree'),
                                     '-p', mixed, '-m', 'docs: précision')
                    with self.subTest(calcul='plancher'):
                        self.assertEqual('0.60.1', release.decision(
                            repo, docs, base=base, event_base=mixed, base_version='0.60.0')['version'])
                    # Même après un reçu, le calcul depuis l’ancre doit compter le correctif.
                    (repo / 'benchmark/autre.py').write_text('valeur = 1')
                    self._git(repo, 'add', 'benchmark/autre.py')
                    next_fix = self._git(repo, 'commit-tree', self._git(repo, 'write-tree'),
                                         '-p', docs, '-m', 'fix: autre')
                    with self.subTest(calcul='ancre'):
                        self.assertEqual('0.44.14', release.decision(repo, next_fix, base=mixed)['version'])

    def test_evenement_prive_ne_declenche_pas_le_correctif_public_en_attente(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base = self._init_release_repo(Path(tmp))
            public = self._commit_file(repo, 'a.txt', '1', 'fix: correctif non livré')
            first = self._commit_file(repo, 'evaly_personal/a', '2', 'feat: étude privée')
            private = self._commit_file(repo, 'evaly_personal/a', '3', 'perf: étude privée')
            docs = self._commit_file(repo, 'README.md', 'a', 'docs: exemple')
            with patch.object(release, 'VERSION_ANCHOR_SHA', base):
                for before in (public, first):
                    wait = release.decision(repo, private, base=base, event_base=before)
                    self.assertIsNone(wait['level'])
                    self.assertIsNone(wait['version'])
                self.assertEqual('0.44.13', release.decision(repo, private, base=base, event_base=base)['version'])
                self.assertEqual('0.44.13', release.decision(repo, docs, base=base, event_base=private)['version'])
                self.assertIsNone(release.decision(repo, docs, base=public, event_base=private)['version'])
                for invalid in ('', '0' * 40, '1' * 40, docs, private, 'HEAD^'):
                    with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                        release.decision(repo, private, base=base, event_base=invalid)
            # Une sortie du périmètre puis un retour touchent le produit, même à arbres identiques.
            self._git(repo, 'mv', 'evaly_personal/a', 'benchmark/publique')
            self._git(repo, 'commit', '-m', 'fix(personal): rendre public')
            moved = self._git(repo, 'rev-parse', 'HEAD')
            self._git(repo, 'mv', 'benchmark/publique', 'evaly_personal/a')
            self._git(repo, 'commit', '-m', 'fix(personal): rendre privé')
            back = self._git(repo, 'rev-parse', 'HEAD')
            for before, after in ((docs, moved), (moved, back), (docs, back)):
                self.assertEqual('patch', release.decision(repo, after, base=before, event_base=before)['level'])

    def test_fusion_privee_et_resolution_qui_modifie_le_produit(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, base = self._init_release_repo(Path(tmp))
            pending = self._commit_file(repo, 'benchmark/avant', '1', 'fix: en attente')
            other = self._git(repo, 'commit-tree', self._git(repo, 'rev-parse', base + '^{tree}'),
                              '-p', base, '-m', 'docs: branche annexe')
            # Le parent de la branche privée est la base et sa seule modification est privée.
            self._git(repo, 'read-tree', base)
            (repo / 'evaly_personal').mkdir()
            (repo / 'evaly_personal/rapport').write_text('1')
            self._git(repo, 'add', 'evaly_personal')
            private = self._git(repo, 'commit-tree', self._git(repo, 'write-tree'),
                                '-p', base, '-m', 'feat: privé')
            self._git(repo, 'add', 'benchmark/avant')
            def merge(parent=private):
                return self._git(repo, 'commit-tree', self._git(repo, 'write-tree'),
                                 '-p', pending, '-p', parent, '-m', 'Fusion')
            closed = merge()
            self.assertIsNone(release.decision(repo, closed, base=base, event_base=pending)['version'])
            for path in ('tools/release.py', '.github/workflows/release.yml'):
                with self.subTest(resolution=path):
                    (repo / path).parent.mkdir(parents=True, exist_ok=True)
                    (repo / path).write_text('résolution publique')
                    self._git(repo, 'add', path)
                    self.assertEqual('patch', release.decision(
                        repo, merge(), base=base, event_base=pending)['level'])
                    self._git(repo, 'read-tree', closed)
            (repo / 'benchmark/avant').write_text('résolution publique')
            self._git(repo, 'add', 'benchmark/avant')
            for commit in (merge(), merge(other)):
                self.assertEqual('patch', release.decision(repo, commit, base=base, event_base=pending)['level'])


if __name__ == '__main__':
    unittest.main()
