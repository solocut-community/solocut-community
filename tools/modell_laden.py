# -*- coding: utf-8 -*-
"""Lädt ein ASR-Modell von Hugging Face (nur seriöse Repos, Lizenz im Log). Aufruf: python tools/modell_laden.py <repo> [muster...]"""
import sys
from huggingface_hub import list_repo_files, snapshot_download

repo, muster = sys.argv[1], sys.argv[2:]
fs = list_repo_files(repo)
print("Dateien:", fs, flush=True)
if muster:
    fs = [f for f in fs if any(m in f for m in muster) or not f.endswith((".onnx", ".onnx.data", ".onnx_data", ".data"))]
print("lade:", fs, flush=True)
print("FERTIG", snapshot_download(repo, allow_patterns=fs), flush=True)
