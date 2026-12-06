"""Mitgelieferte Schrift Anton: Dateien, Pfad-Escaping, libass/drawtext finden sie ohne Systemschrift."""
import shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / 'tools')]

import schrift as S  # noqa: E402


class Schrift(unittest.TestCase):
    def test_dateien_da(self):
        self.assertTrue(S.ANTON.is_file())
        self.assertEqual(S.ANTON.read_bytes()[:4], b'\x00\x01\x00\x00')  # TrueType
        self.assertIn('SIL OPEN FONT LICENSE', (S.FONTS_DIR / 'OFL.txt').read_text(encoding='utf-8'))

    def test_ffmpeg_pfad(self):
        self.assertEqual(S.ffmpeg_pfad(r'C:\a b\x.ttf'), 'C\\:/a b/x.ttf')
        self.assertEqual(S.ffmpeg_pfad('/home/x/y.ttf'), '/home/x/y.ttf')

    def test_keine_systemschrift_mehr(self):
        for f in ('reel.py', 'fabrik.py', 'stil.py'):
            src = (ROOT / 'tools' / f).read_text(encoding='utf-8')
            with self.subTest(datei=f):
                self.assertNotIn('Windows/Fonts', src)
                self.assertNotIn(',Impact,', src)

    def test_render_nutzt_anton(self):
        try:
            import clipper as C
            ff = C.FFMPEG
        except Exception:
            ff = shutil.which('ffmpeg')
        if not ff or not (Path(ff).is_file() or shutil.which(ff)):
            self.skipTest('ffmpeg fehlt')
        with tempfile.TemporaryDirectory() as d:
            ass = Path(d) / 't.ass'
            ass.write_text(
                '[Script Info]\nScriptType: v4.00+\nPlayResX: 360\nPlayResY: 640\n\n[V4+ Styles]\n'
                'Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, MarginV\n'
                f'Style: Cap,{S.NAME},60,&H00FFFFFF,&H00000000,&H64000000,0,1,4,2,5,0\n\n'
                '[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
                'Dialogue: 0,0:00:00.00,0:00:01.00,Cap,,0,0,0,,ÄRGER ÜBER GRÖSSE\n', encoding='utf-8-sig')
            vf = (f"ass='{S.ffmpeg_pfad(ass)}':{S.fontsdir()},"
                  f"drawtext={S.fontfile()}:text='TEST':x=4:y=4:fontsize=30:fontcolor=yellow")
            r = subprocess.run([ff, '-hide_banner', '-loglevel', 'verbose', '-f', 'lavfi', '-i', 'testsrc=s=360x640:d=1',
                                '-vf', vf, '-frames:v', '1', '-f', 'null', '-'],
                               capture_output=True, text=True, encoding='utf-8', errors='replace')
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            self.assertIn('-> Anton-Regular', r.stderr)  # libass hat Anton ausgewählt, keinen Ersatz


if __name__ == '__main__':
    unittest.main()
