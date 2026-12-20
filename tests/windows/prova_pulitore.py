"""Prova del Pulitore su un Windows vero (macchina di GitHub, usa e getta): mette file di prova in ogni cartella che
il Pulitore conosce, accende TUTTE le voci, analizza, pulisce e controlla che:
  - i file di prova siano stati tolti;
  - i file da non toccare siano ancora li' (documenti, file temporanei recenti, file dietro un collegamento);
  - i servizi fermati durante la pulizia siano tornati com'erano."""
import os
import subprocess
import sys
import time
import traceback

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)
from lagdoctor import cleaner as C  # noqa: E402

OLD = time.time() - 30 * 86400
# --sicure (collaudo normale): solo le voci accese all'inizio, niente Cestino, copie shadow, registri eventi...
SICURE = "--sicure" in sys.argv
ITEMS = [i for i in C.ITEMS if i["on"]] if SICURE else C.ITEMS
FAIL = []


def sh(cmd, timeout=600):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, errors="replace", timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def ps(cmd, timeout=600):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, errors="replace",
                       timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def touch(path, old=True, size=4096):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * size)
    if old:
        os.utime(path, (OLD, OLD))
    return path


def svc_state(n):
    code, out = sh("sc query %s" % n)
    return "RUNNING" if "RUNNING" in out else "STOPPED" if "STOPPED" in out else out[-60:]


# ------------------------------------------------------------------ Steam finto
STEAM = r"C:\SteamProva"
os.makedirs(os.path.join(STEAM, "steamapps"), exist_ok=True)
with open(os.path.join(STEAM, "steamapps", "libraryfolders.vdf"), "w") as f:
    f.write('"libraryfolders"\n{\n "0"\n {\n  "path"  "C:\\\\SteamProva"\n }\n}\n')
sh(r'reg add "HKCU\Software\Valve\Steam" /v SteamPath /t REG_SZ /d "C:\SteamProva" /f')

# ------------------------------------------------------------------ file di prova in ogni cartella
seeded = {}
for item in ITEMS:
    files = []
    for t in C._targets(item):
        p = C._env(t["path"]).replace("*", "prova")
        if "Windows.old" in p or item["id"] == "eventlogs":
            continue  # Windows.old: non c'e'; registri eventi: si svuotano con wevtutil, non cancellando file
        pat = t["pats"][0]
        name = "prova_pulitore.tmp" if pat == "*" else pat.replace("*", "prova")
        try:
            files.append(touch(os.path.join(p, "sottocartella" if t["rec"] else "", name)))
        except OSError as e:
            print("   (non riesco a creare il file di prova in %s: %s)" % (p, e))
    seeded[item["id"]] = files

if not SICURE:
  # Cestino: un file mandato nel Cestino
  cestino = touch(os.path.join(os.environ["USERPROFILE"], "per_cestino.txt"), size=200000)
  ps("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile('%s', "
     "'OnlyErrorDialogs', 'SendToRecycleBin')" % cestino)
  # copia shadow
  print("copia shadow:", sh("vssadmin create shadow /for=C:", 300)[1][-200:])
  ps("Set-Clipboard -Value 'prova appunti'")

# file da NON toccare
fuori = touch(r"C:\ProvaFuori\importante.txt", size=1000)
sh(r'mklink /J "%s\collegamento_prova" "C:\ProvaFuori"' % os.environ["TEMP"])
sentinels = [
    touch(os.path.join(os.environ["USERPROFILE"], "Documents", "sentinella.txt")),
    touch(os.path.join(os.environ["TEMP"], "recente.tmp"), old=False),  # temporaneo recente: deve restare
    touch(os.path.join(os.environ["LOCALAPPDATA"], "sentinella_local.txt")),
    touch(os.path.join(os.environ["USERPROFILE"], "Desktop", "sentinella.txt")),
    fuori,
]

# ------------------------------------------------------------------ analisi
d = C.load()
d["on"] = {i["id"]: i in ITEMS for i in C.ITEMS}
d["drives"] = [x["drive"] for x in C.drives()]
C.save(d)
print("dischi:", d["drives"])
svcs = {n: svc_state(n) for n in ("wuauserv", "bits", "FontCache")}
print("servizi prima:", svcs)
t0 = time.time()
sc = C.scan()
print("\nANALISI (%.0f s)" % (time.time() - t0))
for i in ITEMS:
    m = sc["items"][i["id"]]
    print("  %-14s %-8s %s" % (i["id"], "trovata" if m.get("found") else "assente",
                               "privacy" if m.get("nospace") else ("%.1f MB" % (m["bytes"] / 2**20) if m["bytes"] is not None else "-")),
          ("ERRORE " + m["error"]) if m.get("error") else "")
    if m.get("error"):
        FAIL.append("analisi %s: %s" % (i["id"], m["error"]))
    if seeded.get(i["id"]) and not m.get("found"):
        FAIL.append("analisi %s: i file di prova non sono stati trovati" % i["id"])

# ------------------------------------------------------------------ pulizia di tutto
t0 = time.time()
try:
    res = C.run([i["id"] for i in ITEMS])
except Exception:
    traceback.print_exc()
    FAIL.append("pulizia: eccezione")
    res = {"items": {}, "freed": 0}
print("\nPULIZIA (%.0f s), liberati %.1f MB" % (time.time() - t0, (res.get("freed") or 0) / 2**20))
for i in ITEMS:
    r = res["items"].get(i["id"], {})
    left = [f for f in seeded.get(i["id"], []) if os.path.exists(f)]
    print("  %-14s liberati %8.1f MB  file %5s  saltati %3s  %s%s" % (
        i["id"], (r.get("freed") or 0) / 2**20, r.get("files"), r.get("locked"), r.get("note") or "",
        ("  RIMASTI: " + "; ".join(left)) if left else ""))
    if (r.get("note") or "").startswith("errore"):
        FAIL.append("pulizia %s: %s" % (i["id"], r["note"]))
    # file rimasti: accettabili solo se il programma li dichiara in uso (saltati)
    if left and not r.get("locked") and i["id"] not in ("defender",):
        FAIL.append("pulizia %s: file di prova rimasti (%s)" % (i["id"], ", ".join(left)))

# ------------------------------------------------------------------ controlli
for s in sentinels:
    if not os.path.exists(s):
        FAIL.append("CANCELLATO UN FILE DA NON TOCCARE: " + s)
print("\nfile da non toccare:", "tutti presenti" if all(os.path.exists(s) for s in sentinels) else "MANCANTI")
after = {n: svc_state(n) for n in svcs}
print("servizi dopo:", after)
for n in svcs:
    if svcs[n] == "RUNNING" and after[n] != "RUNNING":
        # BITS e Windows Update sono "ad avvio a richiesta": si spengono da soli quando non hanno lavoro. Conta che
        # il Pulitore li abbia riaccesi: se ora sono fermi ma si possono avviare, e' stato Windows a spegnerli.
        code, out = sh("sc start %s" % n)
        time.sleep(3)
        if svc_state(n) != "RUNNING":
            FAIL.append("servizio %s non riavviato (e non riparte: %s)" % (n, out[-120:]))
        else:
            print("   %s si era spento da solo (avvio a richiesta): riparte normalmente" % n)
if not SICURE:
    code, out = sh("vssadmin list shadows /for=C:")
    print("copie shadow dopo:", "nessuna" if "No items" in out or "Nessun" in out else out[-200:])
    b, n = C._recycle_size("C:")
    print("Cestino dopo: %d file" % n)
    if n:
        FAIL.append("Cestino non svuotato")

print("\n" + ("PROVA RIUSCITA" if not FAIL else "PROBLEMI:\n  " + "\n  ".join(FAIL)))
sys.exit(1 if FAIL else 0)
