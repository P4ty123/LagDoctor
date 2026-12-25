"""Impostazioni delle attivita' dell'Utilita' di pianificazione create da LagDoctor.

schtasks /Create usa le impostazioni normali di Windows, che per un programma che deve restare acceso sono sbagliate:
  - "Avvia solo se il computer e' alimentato da rete elettrica": a batteria (portatili) l'attivita' non parte
  - "Arresta se il computer passa all'alimentazione a batteria": staccando il caricatore Windows la chiude
  - "Arresta l'attivita' se e' in esecuzione da piu' di 3 giorni": dopo 72 ore (PC mai riavviato) la chiude
  - priorita' 7: il programma nasce "Inferiore al normale", con disco e memoria a priorita' bassa (qui: 5, normale)
Qui si tolgono questi limiti e, se il programma si chiude con un errore, Windows lo fa ripartire."""
import os
import subprocess

CREATE_NO_WINDOW = 0x08000000

SCRIPT = (
    "$ErrorActionPreference='Stop'; "
    "$t = Get-ScheduledTask -TaskPath '\\' -TaskName '%s'; $s = $t.Settings; "
    "$s.DisallowStartIfOnBatteries = $false; $s.StopIfGoingOnBatteries = $false; $s.ExecutionTimeLimit = 'PT0S'; "
    "$s.Priority = 5; "
    "%s"
    "Set-ScheduledTask -TaskPath '\\' -TaskName '%s' -Settings $s | Out-Null; 'OK'")
RESTART = "$s.RestartCount = 3; $s.RestartInterval = 'PT1M'; "


def fix(name, restart=True):
    """Da chiamare subito dopo schtasks /Create. Restituisce True se le impostazioni sono state cambiate."""
    if os.name != "nt":
        return False
    cmd = SCRIPT % (name.replace("'", "''"), RESTART if restart else "", name.replace("'", "''"))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True,
                           text=True, errors="replace", timeout=60, creationflags=CREATE_NO_WINDOW)
        return r.returncode == 0 and "OK" in r.stdout
    except Exception:
        return False


XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>%(trigger)s</Triggers>
  <Principals><Principal id="Author"><UserId>%(user)s</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>%(level)s</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowStartOnDemand>true</AllowStartOnDemand><Enabled>true</Enabled>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>5</Priority></Settings>
  <Actions Context="Author"><Exec><Command>%(exe)s</Command>%(args)s</Exec></Actions>
</Task>
"""


def create(name, exe, args="", logon=False, highest=False):
    """Crea un'attivita' gia' con le impostazioni giuste (un comando solo, senza PowerShell: molto piu' veloce).
    logon=True: parte al prossimo accesso a Windows; altrimenti solo su richiesta (schtasks /Run)."""
    if os.name != "nt":
        return False
    import tempfile
    from xml.sax.saxutils import escape
    try:
        import psutil
        user = psutil.Process().username()
    except Exception:
        user = "%s\\%s" % (os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", ""))
    xml = XML % {"user": escape(user), "level": "HighestAvailable" if highest else "LeastPrivilege",
                 "exe": escape(exe), "args": "<Arguments>%s</Arguments>" % escape(args) if args else "",
                 "trigger": "<LogonTrigger><Enabled>true</Enabled><UserId>%s</UserId></LogonTrigger>" % escape(user)
                 if logon else ""}
    fd, path = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(xml)
        r = subprocess.run(["schtasks", "/Create", "/TN", name, "/XML", path, "/F"], capture_output=True, text=True,
                           errors="replace", timeout=30, creationflags=CREATE_NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
