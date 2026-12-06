"""Austauschbare KI für SoloCut Community: jede/r nutzt die eigene KI.

Auswahl (erste Fundstelle gewinnt):
1. Umgebungsvariable SOLOCUT_KI  (claude | codex | gemini | ollama | aus)
2. config/ki.json  {"anbieter": "claude", "ollama_modell": "qwen2.5:14b"}
3. Standard: claude

Alle Anbieter bekommen denselben Prompt über die Kommandozeile und müssen ein JSON-Objekt zurückgeben.
"aus" heißt: keine KI. Funktionen, die eine KI brauchen, melden dann einen klaren Fehler statt still zu scheitern.
"""
import json, os, re, shutil, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_KONF = ROOT / 'config' / 'ki.json'
CLAUDE = Path(os.environ.get('USERPROFILE', str(Path.home()))) / '.local' / 'bin' / ('claude.exe' if os.name == 'nt' else 'claude')
_FENSTERLOS = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def einstellungen():
    k = {}
    if _KONF.exists():
        try: k = json.loads(_KONF.read_text(encoding='utf-8'))
        except Exception: k = {}
    k['anbieter'] = (os.environ.get('SOLOCUT_KI') or k.get('anbieter') or 'claude').lower()
    return k


def _programm(name, fest=None):
    if fest and Path(fest).exists(): return str(fest)
    p = shutil.which(name)
    if not p: raise RuntimeError(f'KI "{name}" nicht gefunden. Installieren oder in config/ki.json einen anderen Anbieter wählen.')
    return p


def befehl(system=None, claude_zusatz=None):
    """Kommandozeile des gewählten Anbieters. Der Prompt kommt über stdin."""
    k = einstellungen(); a = k['anbieter']
    if a == 'claude':
        cmd = [_programm('claude', CLAUDE), '-p', '--output-format', 'json']
        return cmd + (['--system-prompt', system] if system else []) + list(claude_zusatz or [])
    if a == 'codex':
        return [_programm('codex'), 'exec', '-']
    if a == 'gemini':
        return [_programm('gemini'), '-p', '']
    if a == 'ollama':
        return [_programm('ollama'), 'run', k.get('ollama_modell', 'qwen2.5:14b')]
    raise RuntimeError('Keine KI eingestellt (SOLOCUT_KI=aus). Diese Funktion braucht eine KI.')


def text_antwort(prompt, timeout=1200, cwd=None, system=None, claude_zusatz=None):
    k = einstellungen()
    if k['anbieter'] in ('codex', 'gemini', 'ollama') and system:
        prompt = system + '\n\n' + prompt
    p = subprocess.run(befehl(system, claude_zusatz), input=prompt, capture_output=True, text=True, cwd=cwd, encoding='utf-8',
                       errors='replace', timeout=timeout, creationflags=_FENSTERLOS)
    if p.returncode != 0:
        raise RuntimeError(f'KI-Fehler ({k["anbieter"]}): ' + (p.stderr or p.stdout)[-1500:])
    if k['anbieter'] == 'claude':
        try: return json.loads(p.stdout).get('result', '') or ''
        except json.JSONDecodeError: return p.stdout
    return p.stdout


def json_antwort(prompt, timeout=1200, cwd=None, system=None, claude_zusatz=None):
    res = text_antwort(prompt, timeout=timeout, cwd=cwd, system=system, claude_zusatz=claude_zusatz)
    m = re.search(r'\{.*\}', res, re.S)
    if not m:
        raise RuntimeError('Keine JSON-Antwort von der KI:\n' + res[-1500:])
    return json.loads(m.group(0))


def erreichbar():
    """Kurzer Test, ob die KI antwortet (False z. B. bei leerem Kontingent)."""
    try:
        return 'ok' in text_antwort('Antworte nur mit: ok', timeout=180).lower()
    except Exception:
        return False


def streamer_wissen(name):
    """Streamer-spezifisches Wissen aus config/streamer/<name>.md (leer, wenn nicht vorhanden)."""
    if not name: return ''
    f = ROOT / 'config' / 'streamer' / f'{name.lower()}.md'
    return f.read_text(encoding='utf-8') if f.exists() else ''
