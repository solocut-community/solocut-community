"""Schnelle Tests (Sekunden): Module laden, KI-Schnittstelle, Projektregeln. Laufen in jedem PR."""
import importlib, os, re, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'dashboard')]

KERN = ['clipper', 'reel', 'kamera', 'ki', 'lernen', 'lexikon', 'zeit_pruefung', 'zeitwaechter', 'kontext_korrektur', 'platforms']


class Module(unittest.TestCase):
    def test_kernmodule_laden(self):
        for m in KERN:
            with self.subTest(modul=m):
                importlib.import_module(m)

    def test_fabrik_und_server_laden(self):
        try:
            import numpy, faster_whisper  # noqa: F401
        except ImportError:
            self.skipTest('Abhängigkeiten nicht installiert (start-dev einmal ausführen)')
        importlib.import_module('fabrik'); importlib.import_module('server')


class StartWieImEchtbetrieb(unittest.TestCase):
    def test_server_laedt_ohne_vorbereiteten_pfad(self):
        """Wie scripts/start-dev: server.py aus dashboard/ starten, ohne dass tools/ im Pfad liegt."""
        import subprocess
        r = subprocess.run([sys.executable, '-c', 'import runpy,sys; sys.argv=["server.py"]; import importlib.util as u; '
                            's=u.spec_from_file_location("server","server.py"); m=u.module_from_spec(s); s.loader.exec_module(m)'],
                           cwd=ROOT / 'dashboard', capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])


class KiSchnittstelle(unittest.TestCase):
    def setUp(self):
        import ki; self.ki = ki; self.alt = os.environ.get('SOLOCUT_KI')

    def tearDown(self):
        if self.alt is None: os.environ.pop('SOLOCUT_KI', None)
        else: os.environ['SOLOCUT_KI'] = self.alt

    def test_aus_meldet_klar(self):
        os.environ['SOLOCUT_KI'] = 'aus'
        with self.assertRaises(RuntimeError): self.ki.befehl()
        self.assertFalse(self.ki.erreichbar())

    def test_anbieter_befehle(self):
        for a in ('claude', 'codex', 'gemini', 'ollama'):
            os.environ['SOLOCUT_KI'] = a
            try:
                cmd = self.ki.befehl(system='x')
            except RuntimeError as e:
                self.assertIn('nicht gefunden', str(e)); continue
            self.assertTrue(cmd and isinstance(cmd, list))

    def test_json_aus_text(self):
        orig = self.ki.text_antwort
        try:
            self.ki.text_antwort = lambda *a, **k: 'Hier: {"momente": [1, 2]} fertig'
            self.assertEqual(self.ki.json_antwort('egal'), {'momente': [1, 2]})
        finally:
            self.ki.text_antwort = orig


class Projektregeln(unittest.TestCase):
    """Schützt die Regeln aus AGENTS.md automatisch."""
    def code_dateien(self):
        for p in list((ROOT / 'tools').glob('*.py')) + list((ROOT / 'dashboard').glob('*.py')) + list((ROOT / 'scripts').glob('*.py')):
            yield p, p.read_text(encoding='utf-8', errors='ignore')

    def test_keine_festen_benutzerpfade(self):
        for p, t in self.code_dateien():
            self.assertIsNone(re.search(r'[A-Z]:\\\\Users\\\\[A-Za-z]', t), f'fester Benutzerpfad in {p.name}')

    def test_keine_geheimnisse(self):
        muster = re.compile(r'(sk-ant-[A-Za-z0-9]{10,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|\d{8,10}:[A-Za-z0-9_-]{30,})')
        for p, t in self.code_dateien():
            self.assertIsNone(muster.search(t), f'möglicher Schlüssel in {p.name}')

    def test_ki_nur_ueber_ki_py(self):
        for p, t in self.code_dateien():
            if p.name == 'ki.py': continue
            self.assertNotIn('claude.exe', t, f'direkter Claude-Aufruf in {p.name}, bitte tools/ki.py nutzen')


if __name__ == '__main__':
    unittest.main()
