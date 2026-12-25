import os as _os, sys as _sys  # collaudo simulato: stabilita' della game mode (difetti trovati e corretti nella 5.25.40)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_sys.path.insert(0, _os.path.abspath(_os.path.join(_HERE, "..", "..")))
_sys.path.insert(0, _os.path.join(_HERE, "mock"))
import json, os, tempfile, time
os.environ["LAGDOCTOR_DATA"] = tempfile.mkdtemp()
from lagdoctor import gamemode as G
import psutil


class P:
    def __init__(s, pid, name, prio=0x20, ppid=1, age=100.0, io=(2, 5)):
        s.pid, s._n, s._p, s._pp, s.ct, s.io = pid, name, prio, ppid, time.time() - age, io
        s.info = {"pid": pid, "name": name}
    def name(s): return s._n
    def exe(s): return "/x/" + s._n
    def create_time(s): return s.ct
    def cmdline(s): return []
    def username(s): return "io"
    def ppid(s): return s._pp
    def nice(s, v=None):
        if v is None: return s._p
        s._p = v


PR = {}
psutil.process_iter = lambda *a, **k: iter(list(PR.values()))
psutil.pid_exists = lambda pid: pid in PR
psutil.pids = lambda: list(PR)
_real = psutil.Process
def _proc(pid=None):
    if pid is None: return type("Me", (), {"username": lambda s: "io"})()
    if pid in PR: return PR[pid]
    raise psutil.NoSuchProcess(pid)
psutil.Process = _proc
G._io_mem_get = lambda pid: PR[pid].io if pid in PR else (None, None)
def _set(pid, io=None, mem=None):
    a = PR[pid].io; PR[pid].io = (a[0] if io is None else io, a[1] if mem is None else mem); return True
G._io_mem_set = _set
G._set_gpu_priority = lambda *a: True
G._run = lambda *a, **k: (0, "")
RISP = {}
def ps(c, timeout=120):
    for k, v in RISP.items():
        if k in c: return 0, v
    return 0, "FINE"
G._ps = ps
gioco = dict(id="m:x", name="Gioco", source="manuale", dir="", match="name", exe_names=["gioco.exe"], on=True, priority="high")

# 1. gioco aggiunto (o spento) mentre e' gia' aperto
c = G.load_config(); c["enabled"] = True; G.save_config(c)
w = G.Watcher(); w._reload(); g = PR[500] = P(500, "gioco.exe")
assert w._match(g, w.cfg["games"]) is None
time.sleep(0.02); c["games"] = [gioco]; G.save_config(c); w._reload()
assert w._match(g, w.cfg["games"]) and w._quick_check() is True
print("1. gioco aggiunto mentre e' aperto: riconosciuto subito")

# 2. impostazioni occupate: un attimo -> riprova; a lungo -> tiene quelle che ha (non si spegne)
vero = open; blocchi = [0]
def occupato(path, *a, **k):
    if str(path) == G.CONFIG and blocchi[0] > 0:
        blocchi[0] -= 1; raise PermissionError(13, "in uso")
    return vero(path, *a, **k)
G.open = occupato
blocchi[0] = 5; assert G.load_config()["enabled"] is True
blocchi[0] = 10**6; w.cfg_mtime = None; w._reload(); assert w.cfg["enabled"] is True and w.cfg["games"]
try: G.load_config(); raise SystemExit("doveva dare errore")
except OSError: pass
blocchi[0] = 0; del G.open
vero(G.CONFIG + ".x", "w").close()
print("2. impostazioni occupate: riprova, e se non riesce tiene quelle che ha")

# 3. file di stato occupato proprio all'attivazione: la partita parte completa lo stesso
fatto = []
w = G.Watcher(); w._reload(); e = w.engine
e.activate_slow = lambda o: fatto.append("lenta")
e._qos_add = lambda n: None
sv = G._save
def salva(path, data):
    if path == G.STATUS: raise PermissionError(13, "in uso")
    return sv(path, data)
G._save = salva; w.tick(); w.tick(); G._save = sv
assert fatto == ["lenta"] and e.active and g._p == 0x80
print("3. file di stato occupato: attivazione completa")

# 4. programmi aperti durante la partita da programmi abbassati (Windows fa ereditare la priorita')
e.j["bg"].clear(); e.bg_seen.clear()
nav = PR[600] = P(600, "app.exe"); w.tick()
assert nav._p == 0x4000 and nav.io == (1, 2)
scheda = PR[601] = P(601, "app2.exe", 0x4000, 600, 0, (1, 2))       # figlio
nipote = PR[590] = P(590, "app3.exe", 0x4000, 601, -0.5, (1, 2))    # figlio del figlio, pid piu' piccolo
orfano = PR[603] = P(603, "app4.exe", 0x4000, 9999, 0, (1, 2))      # il padre si e' gia' chiuso
suo = PR[604] = P(604, "app5.exe", 0x4000, 1000, 0, (2, 5)); PR[1000] = P(1000, "discord.exe")  # scelta sua
voce = PR[605] = P(605, "discord.exe", 0x4000, 600, 0, (1, 2))      # chat vocale: mai rallentata
w.tick()
assert voce._p == 0x20 and voce.io == (2, 5), "chat vocale nata abbassata"
ultimo = PR[606] = P(606, "app6.exe", 0x4000, 600, 0, (1, 2))       # aperto dopo l'ultimo controllo
nav2 = PR[607] = P(607, "app7.exe"); w.tick(); nav2._p = 0x80        # cambiato da te durante la partita
del PR[500]; e.deactivate("prova")
for p in (nav, scheda, nipote, orfano, ultimo):
    assert p._p == 0x20 and p.io == (2, 5), (p._n, hex(p._p), p.io)
assert suo._p == 0x4000 and nav2._p == 0x80
print("4. programmi aperti durante la partita: tornano normali anche loro, le scelte tue e loro restano")

# 5. gioco aperto da un launcher abbassato: disco e memoria normali, e dopo non torna 'Inferiore al normale'
g = PR[500] = P(500, "gioco.exe", 0x4000, 600, 60, (1, 2)); w.tick()
assert g._p == 0x80 and g.io == (2, 5), (g._p, g.io)
e.deactivate("prova"); assert g._p == 0x20
print("5. gioco aperto da un programma abbassato: priorita' piena")

# 6. manutenzione: comando interrotto a meta' -> tutto annotato; riaccensione fallita -> si riprova finche' torna
T0, T1 = G.MAINT_TASKS[0], G.MAINT_TASKS[8]
e = G.Engine(); e.j = {"bg": {}, "services": [], "qos": [], "since": time.time()}
e.kill_maintenance = lambda: []
RISP.update({"'ON:'": "ON:%s\nON:%s\nFINE" % (T0, T1), "Disable-ScheduledTask": "DIS:" + T0})  # manca FINE
e._pause_maintenance(); assert e.j["maint_tasks"] == [T0, T1]
assert json.load(open(G.JOURNAL))["maint_tasks"] == [T0, T1]
RISP["Enable-ScheduledTask"] = "NO:%s\nFINE" % T1
e.deactivate("prova"); assert json.load(open(G.PENDING))["tasks"] == [T1]
RISP["Enable-ScheduledTask"] = "FINE"; assert G.restore_pending() and not os.path.exists(G.PENDING)
RISP["'ON:'"] = "timed out"
e.j = {"bg": {}, "services": [], "qos": []}; e._pause_maintenance(); assert not e.j.get("maint_tasks")
print("6. manutenzione: niente resta spento, nemmeno se un comando si blocca")

# 7. servizi: annotati prima di fermarli, compresi quelli che dipendono da loro
G._running_services = lambda n: ["WSearch", "wuauserv"]
RISP["Stop-Service"] = "DEP:WMPNetworkSvc\nSTOP:WSearch"  # interrotto
e._stop_services(["WSearch", "wuauserv", "BITS"])
assert e.j["services"] == ["WSearch", "wuauserv"] and e.j["services_dep"] == ["WMPNetworkSvc"]
assert "WerSvc" not in G.SERVICES["stop_services"]
print("7. servizi: annotati prima, anche i dipendenti; la segnalazione dei crash resta accesa")

# 8. Esplora risorse: subito a fine partita, con calma se il gioco si sta solo riavviando
w = G.Watcher(); now = time.time(); w.last_seen = now
w.engine.j = {"since": now - 20}; assert w._shell_grace() == G.SHELL_GRACE_START
w.engine.j = {"since": now - 600}; assert w._shell_grace() == G.SHELL_GRACE
w.engine.j = None
# 9. game mode che non parte con Windows: ripristino preparato, e tolto a fine partita
fatti = []
G.schedtask.create = lambda *a, **k: fatti.append((a[0], k)) or True
G._run = lambda a, timeout=60: (fatti.append(" ".join(a)), (0, ""))[1]
e = G.Engine(); e.j = {"bg": {}, "services": [], "qos": [], "since": now}; e.arm_rescue(); e.arm_rescue()
assert [f for f in fatti if isinstance(f, tuple)] == [(G.RESCUE_TASK, {"logon": True, "highest": True})]
e.deactivate("prova"); assert any("/Delete" in f and G.RESCUE_TASK in f for f in fatti if isinstance(f, str))
# 10. durante un aggiornamento la game mode non riparte da sola
open(G.STOP_FLAG, "w").close(); w = G.Watcher(); w.tick = lambda: (_ for _ in ()).throw(SystemExit("partita!")); w.run()
print("8-10. Esplora risorse, ripristino dopo un blocco del PC, aggiornamenti: ok")
print("TUTTO OK")
