# -*- coding: utf-8 -*-
"""Mitgelieferte Untertitel-Schrift (Anton, SIL OFL 1.1) für alle Plattformen.

Systemschriften wie Impact oder Arial fehlen unter macOS/Linux und dürfen nicht ins Repo.
Darum zeigen libass (fontsdir) und drawtext (fontfile) auf assets/fonts.
"""
import pathlib

FONTS_DIR = pathlib.Path(__file__).resolve().parents[1] / "assets" / "fonts"
ANTON = FONTS_DIR / "Anton-Regular.ttf"
NAME = "Anton"  # Fontname in den ASS-Styles


def ffmpeg_pfad(p):
    """Pfad für eine ffmpeg-Filteroption in einfachen Anführungszeichen.

    Windows: Backslash -> Schrägstrich, Laufwerks-Doppelpunkt escapen (C\\:/...).
    """
    return str(p).replace("\\", "/").replace(":", "\\:").replace("'", "'\\''")


def fontsdir():
    """Option für den ass-/subtitles-Filter, damit libass Anton ohne Installation findet."""
    return f"fontsdir='{ffmpeg_pfad(FONTS_DIR)}'"


def fontfile():
    """Option für drawtext."""
    return f"fontfile='{ffmpeg_pfad(ANTON)}'"
