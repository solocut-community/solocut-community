"""SoloCut Community – ein Werkzeug für alle Routine-Schritte der Gruppe.

  python scripts/werkzeug.py start          Umgebung einrichten (einmalig) und Dashboard starten
  python scripts/werkzeug.py update         neuesten Stand von main holen
  python scripts/werkzeug.py feature NAME   neuen Branch feature/NAME anlegen (--fix: fix/NAME)
  python scripts/werkzeug.py tests [--voll] Tests ausführen (--voll: inkl. echtem Schnitt-Test)
  python scripts/werkzeug.py gruppe         Was haben die anderen gemacht? (Branches, letzte Änderungen, neu auf main)
  python scripts/werkzeug.py sync           eigenen Stand teilen: main holen, in den eigenen Branch übernehmen, Branch hochladen
  python scripts/werkzeug.py beobachten     alle 15 Min. sync + Meldung, wenn auf main etwas Neues ist

Braucht: Git und Python 3.12. Für Pull Requests optional die GitHub-CLI „gh“.
Pusht NIE auf main. main ändert sich nur über Pull Requests.
"""
import datetime, json, os, platform, shutil, subprocess, sys, time, venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / '.venv'
SYNC_MARKE = ROOT / '.git' / 'solocut-letzter-sync'
GESCHUETZT = ('main', 'master')


# ------------------------------------------------------------------ Hilfen
def git(*a, pruefen=True, leise=False):
    if not shutil.which('git'):
        sys.exit('Git fehlt. Installieren: https://git-scm.com/downloads (Windows: „Git for Windows“), dann neu starten.')
    p = subprocess.run(['git', *a], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if pruefen and p.returncode != 0:
        sys.exit(f'git {" ".join(a)} fehlgeschlagen:\n{p.stderr.strip() or p.stdout.strip()}')
    if not leise and p.stdout.strip() and a[0] not in ('rev-parse', 'for-each-ref', 'log', 'status', 'rev-list', 'config', 'diff'):
        print(p.stdout.strip())
    return p.stdout.strip()


def branch():
    return git('rev-parse', '--abbrev-ref', 'HEAD')


def sauber():
    return git('status', '--porcelain') == ''


def hat_remote():
    return 'origin' in git('remote', leise=True).split()


def py_im_venv():
    return VENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def melden(titel, text):
    """Kurze Desktop-Meldung (Windows-Toast / macOS / Linux notify-send), sonst nur Konsole."""
    print(f'\n*** {titel}: {text}\n')
    try:
        if os.name == 'nt':
            ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
                  "$t=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
                  f"$x=$t.GetElementsByTagName('text');$x.Item(0).AppendChild($t.CreateTextNode('{titel}'))>$null;"
                  f"$x.Item(1).AppendChild($t.CreateTextNode('{text.replace(chr(39), '')}'))>$null;"
                  "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('SoloCut').Show([Windows.UI.Notifications.ToastNotification]::new($t))")
            subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, timeout=20)
        elif platform.system() == 'Darwin':
            subprocess.run(['osascript', '-e', f'display notification "{text}" with title "{titel}"'], capture_output=True, timeout=20)
        elif shutil.which('notify-send'):
            subprocess.run(['notify-send', titel, text], capture_output=True, timeout=20)
    except Exception:
        pass


# ------------------------------------------------------------------ Befehle
def start():
    if not py_im_venv().exists():
        print('Richte die Python-Umgebung .venv ein (einmalig, dauert einige Minuten) …')
        venv.create(VENV, with_pip=True)
        subprocess.run([str(py_im_venv()), '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.txt')], check=True)
    if not shutil.which('ffmpeg'):
        print('WARNUNG: ffmpeg fehlt. Installieren: https://ffmpeg.org/download.html (Windows: „winget install Gyan.FFmpeg“).')
    for beispiel in (ROOT / 'config').glob('*.beispiel.json'):
        ziel = beispiel.with_name(beispiel.name.replace('.beispiel', ''))
        if not ziel.exists():
            shutil.copy(beispiel, ziel); print(f'angelegt: config/{ziel.name} (bitte anpassen)')
    port = os.environ.get('SOLOCUT_PORT', '8777')
    print(f'Starte das Dashboard: http://127.0.0.1:{port}')
    subprocess.run([str(py_im_venv()), str(ROOT / 'dashboard' / 'server.py')], cwd=ROOT / 'dashboard')


def update():
    if not sauber():
        sys.exit('Du hast ungespeicherte Änderungen. Erst committen (git add -A && git commit -m "…") oder „git stash“.')
    eigener = branch()
    git('fetch', '--prune', 'origin')
    git('switch', 'main'); git('pull', '--ff-only', 'origin', 'main')
    if eigener not in GESCHUETZT:
        git('switch', eigener)
        print(f'main ist aktuell. Du bist wieder auf {eigener}. Mit „sync“ übernimmst du main in deinen Branch.')
    if py_im_venv().exists():
        subprocess.run([str(py_im_venv()), '-m', 'pip', 'install', '-q', '-r', str(ROOT / 'requirements.txt')])
    print('Update fertig.')


def feature(name, fix=False):
    name = ''.join(c if c.isalnum() or c in '-_' else '-' for c in name.lower()).strip('-')
    if not name: sys.exit('Bitte einen kurzen Namen angeben, z. B.: feature untertitel-farben')
    if hat_remote(): update()
    else: git('switch', 'main')
    b = f'{"fix" if fix else "feature"}/{name}'
    git('switch', '-c', b)
    print(f'Neuer Branch {b}. Arbeite hier, dann „tests“, dann „sync“ und einen Pull Request öffnen.')


def tests(voll=False):
    py = str(py_im_venv()) if py_im_venv().exists() else sys.executable
    env = dict(os.environ, SOLOCUT_TEST_VOLL='1' if voll else '')
    r = subprocess.run([py, '-m', 'unittest', 'discover', '-s', 'tests', '-v'], cwd=ROOT, env=env)
    print('\nTESTS ' + ('BESTANDEN' if r.returncode == 0 else 'FEHLGESCHLAGEN – bitte nicht mergen'))
    sys.exit(r.returncode)


def gruppe():
    if not hat_remote(): sys.exit('Noch kein GitHub-Repo verbunden (siehe docs/GITHUB-EINRICHTEN.md).')
    git('fetch', '--prune', 'origin', leise=True)
    seit = SYNC_MARKE.read_text().strip() if SYNC_MARKE.exists() else None
    print('=== Neu auf main' + (f' seit deinem letzten Sync ({seit})' if seit else ' (letzte 10)') + ' ===')
    args = ['log', 'origin/main', '--date=format:%d.%m. %H:%M', '--pretty=format:  %ad  %an: %s']
    print(git(*(args + ([f'--since={seit}'] if seit else ['-10'])), leise=True) or '  (nichts Neues)')
    print('\n=== Woran die anderen gerade arbeiten (Branches auf GitHub) ===')
    zeilen = git('for-each-ref', '--sort=-committerdate', 'refs/remotes/origin',
                 '--format=%(refname:short)|%(committerdate:format:%d.%m. %H:%M)|%(authorname)|%(subject)', leise=True)
    for z in zeilen.splitlines():
        ref, datum, wer, was = (z.split('|', 3) + ['', '', ''])[:4]
        if ref in ('origin/HEAD', 'origin/main', 'origin'): continue
        vor, zurueck = git('rev-list', '--left-right', '--count', f'{ref}...origin/main', leise=True).split()
        print(f'  {ref.replace("origin/", ""):32} {datum}  {wer:16} {was[:60]}  (+{vor} Commits, {zurueck} hinter main)')
    if shutil.which('gh'):
        print('\n=== Offene Pull Requests ===')
        subprocess.run(['gh', 'pr', 'list', '--limit', '20'], cwd=ROOT)
    print('\nTipp: Die Übersicht gibt es auch als Seite: docs/gruppe/index.html (über GitHub Pages für alle sichtbar).')


def sync(still=False):
    if not hat_remote(): sys.exit('Noch kein GitHub-Repo verbunden (siehe docs/GITHUB-EINRICHTEN.md).')
    b = branch()
    if b in GESCHUETZT:
        sys.exit('Du bist auf main. Für eigene Arbeit zuerst: python scripts/werkzeug.py feature <name>')
    if not sauber():
        git('add', '-A'); git('commit', '-m', f'Zwischenstand {datetime.datetime.now():%d.%m. %H:%M} (automatisch)')
    git('fetch', '--prune', 'origin', leise=True)
    alt = git('rev-parse', 'origin/main', leise=True)
    r = subprocess.run(['git', 'merge', '--no-edit', 'origin/main'], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode != 0:
        subprocess.run(['git', 'merge', '--abort'], cwd=ROOT, capture_output=True)
        melden('SoloCut: Konflikt', f'main passt nicht automatisch zu {b}. Bitte manuell zusammenführen (siehe CONTRIBUTING.md).')
        sys.exit(1)
    git('push', '-u', 'origin', b, leise=still)
    SYNC_MARKE.write_text(datetime.datetime.now().isoformat(timespec='minutes'))
    if not still: print(f'Geteilt: {b} ist auf GitHub, alle sehen deinen Stand. main ({alt[:7]}) ist übernommen.')
    return alt


def beobachten(minuten=15):
    print(f'Beobachte alle {minuten} Min. (Strg+C beendet). Dein Branch wird geteilt, neue main-Stände werden gemeldet.')
    letzter = None
    while True:
        try:
            git('fetch', '--prune', 'origin', leise=True)
            neu = git('rev-parse', 'origin/main', leise=True)
            if letzter and neu != letzter:
                was = git('log', f'{letzter}..{neu}', '--pretty=format:%an: %s', leise=True).splitlines()
                melden('SoloCut: neu auf main', f'{len(was)} Änderung(en), z. B. {was[0][:80] if was else ""}')
            letzter = neu
            if branch() not in GESCHUETZT: sync(still=True)
        except SystemExit as e:
            print('Hinweis:', e)
        time.sleep(minuten * 60)


def main():
    a = sys.argv[1:]
    if not a or a[0] in ('-h', '--help', 'hilfe'): print(__doc__); return
    befehl = a[0]
    if befehl == 'start': start()
    elif befehl == 'update': update()
    elif befehl == 'feature': feature(' '.join(x for x in a[1:] if x != '--fix'), fix='--fix' in a)
    elif befehl == 'tests': tests('--voll' in a)
    elif befehl == 'gruppe': gruppe()
    elif befehl == 'sync': sync()
    elif befehl == 'beobachten': beobachten(int(a[1]) if len(a) > 1 and a[1].isdigit() else 15)
    else: print(__doc__); sys.exit(f'Unbekannter Befehl: {befehl}')


if __name__ == '__main__':
    main()
