"""Solo le prove di Windows sulla stabilita' della game mode (ramo di prova)."""
import os, sys, tempfile
H = os.path.dirname(os.path.abspath(__file__)); R = os.path.abspath(os.path.join(H, "..", ".."))
sys.path.insert(0, R); sys.path.insert(0, os.path.join(R, "tests", "windows"))
from lagdoctor import paths; os.makedirs(paths.DATA_DIR, exist_ok=True)
sys.argv = [sys.argv[0], tempfile.mkdtemp()]
import collaudo_windows as C
for f in (C.f_gm_attivita, C.f_gm_figli, C.f_gm_esplora, C.f_manutenzione, C.f_attivita_batteria): f()
log = os.path.join(paths.DATA_DIR, "gamemode.log")
print("\n--- registro\n" + open(log, encoding="utf-8").read()[-3000:] if os.path.exists(log) else "")
sys.exit(1 if C.FALLITI else 0)
