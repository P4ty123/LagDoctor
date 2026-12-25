"""Analisi di stabilita' della game mode su Windows vero. Solo ramo di prova."""
import os, shutil, statistics, subprocess, sys, time, traceback
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT); sys.path.insert(0, HERE)
import psutil
import banco as B
from lagdoctor import gamemode as GM, games, paths, schedtask
os.makedirs(paths.DATA_DIR, exist_ok=True)
NAMES = {0x20: "Normale", 0x4000: "INFERIORE AL NORMALE", 0x80: "Alta", 0x8000: "Superiore al normale", 0x40: "Bassa"}
PING = r"C:\Windows\System32\PING.EXE"


_me = psutil.Process(); _me.nice(0x20); GM._io_mem_set(_me.pid, 2, 5)  # riferimento: tutto normale


def desc(p):
    io, mem = GM._io_mem_get(p.pid)
    return "%s, disco %s, memoria %s" % (NAMES.get(p.nice(), hex(p.nice())), io, mem)


def find(name, after):
    for p in psutil.process_iter(["name", "create_time"]):
        if (p.info["name"] or "").lower() == name.lower() and (p.info["create_time"] or 0) >= after - 1:
            return p


def wait(name, after, secs=30):
    t = time.time()
    while time.time() - t < secs:
        p = find(name, after)
        if p:
            return p
        time.sleep(0.2)


def sezione(t, fn):
    print("\n=== " + t, "| questo processo:", desc(_me), flush=True)
    try:
        fn()
    except Exception:
        traceback.print_exc()


def avviati_da_attivita():
    ref = subprocess.Popen([PING, "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL)
    time.sleep(1); print("programma avviato normalmente      :", desc(psutil.Process(ref.pid))); ref.kill(); time.sleep(1)
    t = time.time(); GM.launch_as_user(PING, "-n 60 127.0.0.1", fast=True)
    p = wait("PING.EXE", t)
    print("avviato come fa LagDoctor (attivita'):", desc(p) if p else "non partito", "- dopo %.1f s" % (time.time() - t))
    if p: p.kill()
    nome = "LagDoctorProvaDemone"
    subprocess.run(["schtasks", "/Create", "/TN", nome, "/TR", '"%s" -n 60 127.0.0.1' % PING, "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"], capture_output=True)
    schedtask.fix(nome); t = time.time(); subprocess.run(["schtasks", "/Run", "/TN", nome], capture_output=True)
    p = wait("PING.EXE", t)
    print("programma invisibile (all'accensione):", desc(p) if p else "non partito")
    if p: p.kill()
    subprocess.run(["schtasks", "/Delete", "/TN", nome, "/F"], capture_output=True)


def esplora():
    p = next((p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "explorer.exe"), None)
    print("Esplora risorse prima:", desc(p) if p else "non aperto")
    e = GM.Engine(); e.j = {"bg": {}, "services": [], "qos": [], "restart": [], "games": ["prova"], "since": time.time()}
    if not p:
        subprocess.Popen([r"C:\Windows\explorer.exe"]); time.sleep(5)
    e._close_processes({"close_shell": True}); time.sleep(3)
    t = time.time(); e.restore_shell(); p = wait("explorer.exe", t, 40)
    print("Esplora risorse riaperto da LagDoctor dopo %.1f s:" % (time.time() - t), desc(p) if p else "non riaperto")
    if p:
        time.sleep(4); print("   dopo altri 4 s:", desc(p) if p.is_running() else "sostituito")
    if p:  # un programma aperto con doppio clic, cioe' avviato da Esplora risorse
        bat = r"C:\Temp\Stab\apri.bat"; os.makedirs(os.path.dirname(bat), exist_ok=True)
        open(bat, "w").write("@%s -n 40 127.0.0.1 >nul\r\n" % PING)
        t = time.time(); subprocess.Popen([r"C:\Windows\explorer.exe", bat]); c = wait("PING.EXE", t, 30)
        if c:
            anc = [x.name() for x in c.parents()]
            print("programma aperto da quell'Esplora risorse:", desc(c), "| avviato da:", " < ".join(anc[:3])); c.kill()
        else: print("programma aperto da Esplora risorse: non partito")
    e.deactivate("prova")


def figli():
    exe = r"C:\Temp\Stab\BrowserSim.exe"; os.makedirs(os.path.dirname(exe), exist_ok=True)
    shutil.copy(r"C:\Windows\System32\cmd.exe", exe)
    t0 = time.time()
    par = subprocess.Popen('"%s" /c "%s -n 12 127.0.0.1 >nul & %s -n 90 127.0.0.1 >nul"' % (exe, PING, PING))
    time.sleep(2); pp = psutil.Process(par.pid)
    print("programma prima della partita:", desc(pp))
    e = GM.Engine(); e.j = {"bg": {}, "services": [], "qos": [], "restart": [], "games": ["prova"], "since": time.time()}
    e.lower_background(dict(GM.DEFAULT_OPTS)); print("durante la partita           :", desc(pp))
    time.sleep(16); e.lower_background(dict(GM.DEFAULT_OPTS))
    ch = wait("PING.EXE", t0 + 10); print("finestra/scheda aperta durante:", desc(ch) if ch else "?", "| annotata nel diario:", bool(ch) and str(ch.pid) in e.j["bg"])
    e.deactivate("prova")
    print("dopo la partita, programma   :", desc(pp)); print("dopo la partita, scheda nuova:", desc(ch) if ch else "?")
    par.kill(); ch and ch.kill()


def dipendenti():
    svc = GM.SERVICES["stop_services"] + GM.SERVICES["stop_updates"]
    print(GM._ps("foreach($n in @(%s)){ $s=Get-Service $n -EA SilentlyContinue; if($s){ $n+' '+$s.Status+' '+$s.StartType+' dipendenti: '+(($s.DependentServices|%%{$_.Name+'='+$_.Status}) -join ',') } }"
                 % ",".join("'%s'" % n for n in svc))[1])


def priorita():
    B.compile_exe(os.path.join(HERE, "FakeGame.cs"), B.GAME_ON)
    dist = r"C:\Temp\Disturbo\BrowserSim2.exe"; B.compile_exe(os.path.join(HERE, "Disturbo.cs"), dist)
    voce = r"C:\Temp\Voce\discord_sim.exe"; B.compile_exe(os.path.join(HERE, "Musica.cs"), voce)  # "discord": mai abbassato
    c = GM.load_config(); c["enabled"] = True; g = dict(games.manual(B.GAME_ON), on=True, priority="high", anticheat=False)
    c["games"] = [g]; GM.save_config(c)
    d = subprocess.Popen(paths.gui_cmd("--gamemode"), cwd=ROOT); time.sleep(8)
    dp = [subprocess.Popen([dist]) for _ in range(os.cpu_count())]
    res = {}
    try:
        for i, pr in enumerate(["high", "above", "normal", "normal", "above", "high"]):
            c = GM.load_config(); c["games"][0]["priority"] = pr; GM.save_config(c); time.sleep(6)
            f = os.path.join(B.OUT, "voce_%d.txt" % i); m = subprocess.Popen([voce, f])
            r = B.run_game(B.GAME_ON, "p_" + pr, i, True); n, gl, w = open(f).read().split(); m.kill()
            r["ritardi"] = 100.0 * int(gl) / max(1, int(n)); r["pezzi"] = int(n); r["peggio"] = float(w); res.setdefault(pr, []).append(r)
            print("%-7s %6.1f FPS, 1%% low %6.1f, 0,1%% low %6.1f, peggior frame %5.1f ms | voce: %d pezzi, %.0f%% in ritardo, peggiore %.0f ms (%s)"
                  % (pr, r["fps"], r["low1"], r["low01"], r["max_ms"], int(n), r["ritardi"], float(w), r["note"]), flush=True)
    finally:
        for p in dp: p.kill()
        c = GM.load_config(); c["enabled"] = False; GM.save_config(c); time.sleep(10); d.kill()
    for pr, L in res.items():
        m = lambda k: statistics.mean(x[k] for x in L)
        print("MEDIA %-7s %.1f FPS, 1%% low %.1f, 0,1%% low %.1f | voce %.0f pezzi, %.0f%% in ritardo, peggiore %.0f ms" % (pr, m("fps"), m("low1"), m("low01"), m("pezzi"), m("ritardi"), m("peggio")))


sezione("1. Priorita' di cio' che parte dall'Utilita' di pianificazione", avviati_da_attivita)
sezione("2. Esplora risorse chiuso e riaperto", esplora)
sezione("3. Programmi aperti durante la partita", figli)
sezione("4. Servizi e servizi dipendenti", dipendenti)
sezione("5. Priorita' del gioco e chat vocale", priorita)
