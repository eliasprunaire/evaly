"""La présentation dépend du moteur ; le moteur ne dépend pas de la présentation."""
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from benchmark.acquisition import campaigns
from benchmark import preparation, restitution
from benchmark_web import views
from tests.test_s6_regressions import build
from tests.hermetique.sitecustomize import garder_module as setUpModule  # noqa: F401  réseau local seul, blocage borné

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / 'benchmark'
WEB = ROOT / 'benchmark_web'


class PageContent(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fragments = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        validation_hash = (tag == 'input' and attributes.get('type') == 'hidden'
                           and attributes.get('name') == 'package_sha256')
        self.fragments.append(tag)
        for name, value in attrs:
            self.fragments.append(name)
            if value is not None and not (validation_hash and name == 'value'):
                self.fragments.append(value)

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        self.fragments.append(tag)

    def handle_data(self, data):
        self.fragments.append(data)

    def handle_comment(self, data):
        self.fragments.append(data)


class WebBoundaryTests(unittest.TestCase):
    def assert_no_fingerprint_field(self, value, allowed=()):
        if type(value) is dict:
            for key, item in value.items():
                if key not in allowed:
                    self.assertFalse(key == 'sha256' or key in ('fingerprint', 'digest') or key.endswith('_sha256'), key)
                self.assert_no_fingerprint_field(item, allowed)
        elif type(value) is list:
            for item in value:
                self.assert_no_fingerprint_field(item, allowed)

    def test_engine_never_imports_the_web_package(self):
        for path in ENGINE.rglob('*.py'):
            source = path.read_text()
            self.assertNotRegex(source, r'^\s*(from|import)\s+benchmark_web\b', path.name)

    def test_engine_holds_no_html_markup_for_the_web_journey(self):
        for name in ('preparation.py', 'web_api.py', 'restitution.py', 'publications.py', 'service.py'):
            source = (ENGINE / name).read_text()
            self.assertNotRegex(source, r'<(html|body|main|section|table|form|details)\b', name)

    def test_web_never_opens_storage_or_providers(self):
        for path in WEB.rglob('*.py'):
            source = path.read_text()
            self.assertNotRegex(source, r'\b(sqlite3|Store\(|storage\.Store|urlopen|(?<!’)OPENROUTER|API_KEY)\b', path.name)
            self.assertNotRegex(source, r'from benchmark\.(transports|acquisition|outgoing|judgment)', path.name)
            self.assertNotIn('code_verifier', source, path.name)
            self.assertNotIn('openrouter.ai', source, path.name)

    def test_composition_root_names_the_presentation_explicitly(self):
        runtime = (ENGINE / 'runtime.py').read_text()
        self.assertIn("'--presentation'", runtime)
        self.assertEqual(1, len(re.findall(r"default='benchmark_web\.projection'", runtime)))

    def test_page_views_expose_no_fingerprint_except_validation_binding(self):
        with tempfile.TemporaryDirectory() as temporary:
            data = Path(temporary).resolve() / 'private'
            with patch('socket.socket.connect', side_effect=AssertionError('No network')):
                store, session_id, _, _, _ = build(data)
            with closing(store):
                values = [
                    preparation.view(store, session_id, 'fixture'),
                    campaigns.launch_view(store, session_id, 'fixture', 'comparison'),
                    restitution.comparison(store, session_id, 'fixture', 'comparison'),
                    restitution.detail(store, session_id, 'fixture', 'comparison', 'attempt-error'),
                ]
                self.assert_no_fingerprint_field(values[0], {'package_sha256'})
                for value in values[1:]:
                    self.assert_no_fingerprint_field(value)
                pages = [views.render(value, '').decode() for value in values]
        for page in pages:
            content = PageContent()
            content.feed(page)
            self.assertIsNone(re.search(r'(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])',
                                        '\n'.join(content.fragments), re.IGNORECASE))


class PersonalBoundary(unittest.TestCase):
    def test_un_rapport_deux_projections_sans_identifiant_source(self):
        from evaly_personal.imports import admit, prepare
        from evaly_personal.application import page_for
        from evaly_personal.views import render
        from evaly_personal import verdict, pairs
        from evaly_personal import views as local_views
        examples = ROOT / 'evaly_personal' / 'examples'
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary).resolve() / 'registre'
            data = admit(home, prepare(examples / 'fleet.jsonl', batch='atelier',
                    question=examples / 'question.json', support=examples / 'protocol.txt'))
            with patch.object(verdict, 'decide', side_effect=AssertionError('second calcul')), \
                 patch.object(pairs, 'evaluate', side_effect=AssertionError('autre agrégation')):
                web = page_for(home, data['dossier'], None, 'cibles').decode()
                compact = render(data, compact=True).decode()
            for page in (web, compact):
                for required in ('Preuves insuffisantes', 'Local, non publié', '3/3',
                                 'Référence', 'Variante', 'P01', 'réponse originale', '<details',
                                 'Une seule situation a été répétée', 'Plusieurs fichiers ont changé',
                                 'Au moins une fois', 'À chaque fois', '6 essais ciblés',
                                 'Coût de la variante', 'Écart médian de durée', 'Temps humain mesuré',
                                 'Temps humain de référence', 'Temps humain de la variante',
                                 'Chargement observé', 'Barème historique non vérifié',
                                 'Copie' if page == compact else 'Historique',
                                 data['report']['computed_at'], data['report']['report_sha256']):
                    self.assertIn(required, page)
                self.assertEqual({data['report']['report_sha256']}, set(re.findall(r'[0-9a-f]{64}', page)))
                for marker in ('secret-canari', 'atelier', 'cas-1', 'controle-de-lecture', str(temporary),
                               '<script', 'privacy.js', 'onerror=', 'localStorage', 'indexedDB'):
                    self.assertNotIn(marker, page)
            self.assertNotIn('ci_logs', compact)
            self.assertNotIn('Consulter les journaux', compact)
            self.assertNotRegex(compact, r'(?:src|href)="(?:https?:|/)')
            self.assertIn('Consulter les journaux', web)
            self.assertIn('Code source', web)
            self.assertNotIn('<style', web)
            for name in ('web.py', 'views.py'):
                self.assertNotRegex((ROOT / 'evaly_personal' / name).read_text(),
                                    r'\b(sqlite3|urlopen|API_KEY|openrouter|privacy\.js)\b')
            accepted = admit(home, prepare(examples / 'study.json', original=examples / 'execution.json',
                                          review=examples / 'review.json'))
            for markup in (page_for(home, accepted['dossier']), render(accepted, compact=True)):
                html = markup.decode()
                for part in ('Contrôles indépendants', 'Diagnostic', '0 défaut manqué sur 10',
                             '0 indéterminé', '0 illisible',
                             '9 chargements sur 9', 'Avis limité aux situations vérifiées',
                             'Le déclenchement en usage courant reste à évaluer'):
                    self.assertIn(part, html)
                self.assertEqual(['14'] * 5, re.findall(r'0 faux rejet sur (\d+)', html))
                self.assertEqual({accepted['report']['report_sha256']}, set(re.findall(r'[0-9a-f]{64}', html)))
            self.assertEqual(set(verdict.REASONS), set(local_views.REASONS))
            self.assertEqual(set(verdict.PROOFS), set(local_views.PROOFS))
            self.assertEqual(set(pairs.LOSS_CODES), set(local_views.LOSSES))
            from evaly_personal import store as local_store
            public_pairs = local_store.public_receipt(data)['pairs']
            self.assertEqual(len(data['pairs']), len(public_pairs))
            allowed_cells = {'ok', 'error', 'regression', 'incomplete'}
            for pair in public_pairs:
                self.assertIn(pair['baseline_cell'], allowed_cells)
                self.assertIn(pair['variant_cell'], allowed_cells)
                self.assertNotIn('trace', pair)
                self.assertNotRegex(str(pair), r'[0-9a-f]{64}')


if __name__ == '__main__':
    unittest.main()
