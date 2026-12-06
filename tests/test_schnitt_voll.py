"""Voller Schnitt-Test (1–3 Minuten): erzeugt ein Testvideo mit ffmpeg, findet Kandidaten und schneidet einen 9:16-Clip.
Läuft nur mit „run-tests --voll“ (SOLOCUT_TEST_VOLL=1), weil beim ersten Mal das Whisper-Modell „small“ geladen wird."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(os.environ.get('SOLOCUT_TEST_VOLL'), 'nur mit run-tests --voll')
@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg fehlt')
class Schnitt(unittest.TestCase):
    def test_analyse_und_schnitt(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / 'testvideo.mp4'
            # Bild + Ton mit Lautstärke-Spitze (Ton 440 Hz, ab 10 s lauter) – kein urheberrechtlich geschütztes Material
            subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=1280x720:rate=30',
                            '-f', 'lavfi', '-i', "sine=frequency=440:sample_rate=44100,volume='if(gte(t,10),1,0.1)':eval=frame",
                            '-t', '30', '-c:v', 'libx264', '-preset', 'veryfast', '-c:a', 'aac', str(video)], check=True)
            py = sys.executable
            r = subprocess.run([py, 'tools/clipper.py', 'analyse', str(video), '--top', '2', '--laenge', '10'], cwd=ROOT,
                               capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
            self.assertEqual(r.returncode, 0, r.stderr[-1500:])
            out = ROOT / 'output' / 'testvideo'
            self.assertTrue((out / 'kandidaten.json').exists())
            r = subprocess.run([py, 'tools/clipper.py', 'schneide', str(video), '--von', '5', '--bis', '15', '--hook', 'Test'],
                               cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=900)
            self.assertEqual(r.returncode, 0, r.stderr[-1500:])
            clip = next(out.glob('clip_*.mp4'))
            info = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                              'stream=width,height', '-of', 'json', str(clip)], capture_output=True, text=True).stdout)
            s = info['streams'][0]
            self.assertEqual((s['width'], s['height']), (1080, 1920))
            shutil.rmtree(out, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
