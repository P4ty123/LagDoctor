"""Pulitore: libera spazio sul disco togliendo file che Windows e i programmi ricreano da soli.

Ispirato all'elenco di Cleanmgr+ (Builtbybel), rifatto da zero e reso piu' prudente:
  - si cancellano solo FILE dentro cartelle precise (mai una cartella "radice": disco, profilo, Windows, Programmi),
    solo con i nomi/estensioni previsti, e le sottocartelle rimaste vuote;
  - non si seguono collegamenti/giunzioni verso altre cartelle;
  - i file in uso vengono saltati (niente programmi chiusi a forza);
  - file temporanei e log solo se vecchi (i programmi appena installati possono averne ancora bisogno);
  - tolto dall'originale: cartella Download, copie shadow (cancellerebbero i punti di ripristino, anche i backup di
    LagDoctor), cache dell'installer di Windows, cartelle intere di log e catroot2.
Le voci che possono dare fastidio (cache degli shader, cronologia dei browser, log degli eventi...) sono spente
all'inizio e spiegano cosa succede."""
import fnmatch
import glob
import json
import os
import re
import stat
import subprocess
import time

import psutil

from . import paths

STATE_FILE = os.path.join(paths.DATA_DIR, "pulitore.json")
CREATE_NO_WINDOW = 0x08000000
DAY = 86400


def _env(p):
    return os.path.normpath(os.path.expandvars(p))


def T(path, pats=("*",), rec=True, age=0):
    """Bersaglio: i file che corrispondono a pats dentro path (path puo' avere * per piu' profili)."""
    return {"path": path, "pats": tuple(pats), "rec": rec, "age": age}


# profili dei browser basati su Chromium
CHROMIUM = [("Chrome", r"%LOCALAPPDATA%\Google\Chrome\User Data", "chrome.exe"),
            ("Edge", r"%LOCALAPPDATA%\Microsoft\Edge\User Data", "msedge.exe"),
            ("Brave", r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data", "brave.exe"),
            ("Vivaldi", r"%LOCALAPPDATA%\Vivaldi\User Data", "vivaldi.exe")]
OPERA = [("Opera", "Opera Stable"), ("Opera GX", "Opera GX Stable")]
PROFILES = ("Default", "Profile *", "Guest Profile")
CR_CACHE = ("Cache", "Code Cache", "GPUCache", "Media Cache", r"Service Worker\CacheStorage",
            r"Service Worker\ScriptCache", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache")
CR_ROOT_CACHE = ("ShaderCache", "GrShaderCache", "GraphiteDawnCache")


def _chromium_cache():
    out = []
    for _, root, _ in CHROMIUM:
        out += [T(root + "\\" + p + "\\" + c) for p in PROFILES for c in CR_CACHE]
        out += [T(root + "\\" + c) for c in CR_ROOT_CACHE]
    for _, d in OPERA:
        out += [T(r"%LOCALAPPDATA%\Opera Software" + "\\" + d + "\\" + c) for c in ("Cache", "Code Cache", "GPUCache")]
        out += [T(r"%APPDATA%\Opera Software" + "\\" + d + "\\" + c) for c in ("GPUCache", "ShaderCache", "Code Cache")]
    return out


def _firefox_cache():
    out = []
    for base in (r"%LOCALAPPDATA%\Mozilla\Firefox\Profiles", r"%LOCALAPPDATA%\Waterfox\Profiles",
                 r"%LOCALAPPDATA%\LibreWolf\Profiles"):
        out += [T(base + "\\*\\" + c) for c in ("cache2", "startupCache", "thumbnails", "jumpListCache")]
    return out


def _browser_history():
    out = []
    for _, root, _ in CHROMIUM:
        for p in PROFILES:
            out.append(T(root + "\\" + p, ("History", "History-journal", "Visited Links", "Top Sites",
                                           "Top Sites-journal", "Shortcuts", "Shortcuts-journal"), rec=False))
            out.append(T(root + "\\" + p + "\\Network", ("Cookies", "Cookies-journal"), rec=False))
    for base in (r"%APPDATA%\Mozilla\Firefox\Profiles", r"%APPDATA%\Waterfox\Profiles"):
        out.append(T(base + "\\*", ("cookies.sqlite", "cookies.sqlite-wal", "formhistory.sqlite"), rec=False))
    return out


def _steam_libraries():
    """Cartelle delle librerie di Steam (steamapps)."""
    try:
        from . import games as G
        base = None
        if G.winreg is not None:
            base = (G._reg(G.winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath") or
                    G._reg(G.winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"))
        if not base:
            return []
        libs = [os.path.normpath(base)]
        vdf = os.path.join(base, "steamapps", "libraryfolders.vdf")
        if os.path.isfile(vdf):
            with open(vdf, encoding="utf-8", errors="replace") as f:
                libs += [os.path.normpath(p.replace("\\\\", "\\")) for p in G._vdf_values(f.read(), "path")]
        seen, out = set(), []
        for l in libs:
            k = os.path.normcase(l)
            if k not in seen and os.path.isdir(os.path.join(l, "steamapps")):
                seen.add(k)
                out.append(os.path.join(l, "steamapps"))
        return out
    except Exception:
        return []


def _steam_base():
    libs = _steam_libraries()
    return os.path.dirname(libs[0]) if libs else None


# ---------------------------------------------------------------------------------------------- le voci
# group, id, nome, frase breve, spiegazione, avviso (o ""), accesa all'inizio, bersagli/azione, processi
GROUPS = [
    ("windows", "Windows", "#38bdf8"),
    ("browser", "Browser", "#f97316"),
    ("giochi", "Giochi e app", "#a78bfa"),
    ("personali", "Personali e privacy", "#2ee59d"),
    ("extra", "Pulizie profonde", "#ffb547"),
]

ITEMS = [
    # ------------------------------------------------------------------ Windows
    dict(g="windows", id="temp_user", name="File temporanei", on=True,
         short="I file che i programmi lasciano nella cartella Temp.",
         what="Programmi e installazioni creano file temporanei e spesso non li cancellano. Vengono tolti solo quelli "
              "piu' vecchi di un giorno: un'installazione appena fatta che chiede il riavvio puo' averne ancora bisogno.",
         t=[T(r"%TEMP%", age=DAY)]),
    dict(g="windows", id="temp_win", name="File temporanei di Windows", on=True, admin=True,
         short="La cartella Temp di Windows (Windows\\Temp).",
         what="Come i file temporanei, ma quelli di Windows e dei servizi. Solo quelli piu' vecchi di un giorno.",
         t=[T(r"%WINDIR%\Temp", age=DAY)]),
    dict(g="windows", id="wu_download", name="File scaricati da Windows Update", on=True, admin=True, special="wu",
         short="Aggiornamenti gia' installati che restano sul disco.",
         what="Windows scarica gli aggiornamenti in SoftwareDistribution\\Download e spesso li lascia li' anche dopo "
              "averli installati. Il servizio Windows Update viene fermato per qualche secondo durante la pulizia e "
              "poi riavviato. Non tocca gli aggiornamenti gia' installati.",
         t=[T(r"%WINDIR%\SoftwareDistribution\Download")]),
    dict(g="windows", id="delivery", name="Cache di Ottimizzazione recapito", on=True, admin=True, special="do",
         short="Copie degli aggiornamenti tenute per condividerle con altri PC.",
         what="Ottimizzazione recapito tiene una copia di aggiornamenti e app per passarli ad altri PC. Si svuota con "
              "il comando ufficiale di Windows (Delete-DeliveryOptimizationCache).",
         t=[T(r"%WINDIR%\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache"),
            T(r"%WINDIR%\SoftwareDistribution\DeliveryOptimization")]),
    dict(g="windows", id="thumbs", name="Miniature", on=True,
         short="Anteprime di foto e video: Windows le ricrea quando servono.",
         what="Windows salva le anteprime di foto, video e documenti per mostrarle subito nelle cartelle. Vengono "
              "ricreate da sole alla prossima apertura della cartella. Quelle in uso da Esplora risorse restano.",
         t=[T(r"%LOCALAPPDATA%\Microsoft\Windows\Explorer", ("thumbcache_*.db",), rec=False)]),
    dict(g="windows", id="wer", name="Segnalazioni errori di Windows", on=True,
         short="Rapporti dei programmi andati in crash, gia' inviati o in coda.",
         what="Quando un programma si chiude con un errore Windows prepara un rapporto per Microsoft. Quelli vecchi "
              "restano sul disco. Non servono per usare il PC.",
         t=[T(r"%PROGRAMDATA%\Microsoft\Windows\WER\ReportArchive"), T(r"%PROGRAMDATA%\Microsoft\Windows\WER\ReportQueue"),
            T(r"%PROGRAMDATA%\Microsoft\Windows\WER\Temp"), T(r"%LOCALAPPDATA%\Microsoft\Windows\WER\ReportArchive"),
            T(r"%LOCALAPPDATA%\Microsoft\Windows\WER\ReportQueue")]),
    dict(g="windows", id="logs", name="Log di Windows vecchi", on=True, admin=True,
         short="File di registro di installazioni e servizi piu' vecchi di una settimana.",
         what="Solo file di log (.log, .etl, .old) e gli archivi dei log di sistema (CbsPersist), piu' vecchi di 7 "
              "giorni. I log recenti restano: servono a Fix PC per leggere i risultati di SFC e DISM.",
         t=[T(r"%WINDIR%\Logs", ("*.log", "*.etl", "*.old", "CbsPersist_*.cab", "CbsPersist_*.log"), age=7 * DAY),
            T(r"%WINDIR%\Panther", ("*.log", "*.etl"), age=7 * DAY),
            T(r"%WINDIR%\debug", ("*.log",), age=7 * DAY),
            T(r"%WINDIR%\security\logs", ("*.log", "*.old"), age=7 * DAY),
            T(r"%PROGRAMDATA%\USOShared\Logs", ("*.etl", "*.log"), age=7 * DAY),
            T(r"%WINDIR%\System32\LogFiles\setupcln", ("*.log", "*.etl"), age=7 * DAY),
            T(r"%LOCALAPPDATA%\Microsoft\Windows\WebCache", ("*.log",), rec=False, age=7 * DAY)]),
    dict(g="windows", id="inetcache", name="File Internet temporanei", on=True,
         short="La vecchia cache web di Windows usata da alcuni programmi.",
         what="Cache delle pagine web dei componenti di Windows (Internet Explorer e programmi che lo usano dentro). "
              "Viene ricreata quando serve.",
         t=[T(r"%LOCALAPPDATA%\Microsoft\Windows\INetCache"), T(r"%WINDIR%\Downloaded Program Files")]),
    dict(g="windows", id="rdp", name="Cache di Desktop remoto", on=True,
         short="Immagini salvate dalle connessioni a Desktop remoto.",
         what="Desktop remoto salva pezzi di schermo per andare piu' veloce. Vengono ricreati alla prossima connessione.",
         t=[T(r"%LOCALAPPDATA%\Microsoft\Terminal Server Client\Cache")]),
    dict(g="personali", id="recycle", name="Cestino", on=False, special="recycle",
         short="Svuota il Cestino di tutti i dischi.",
         what="I file nel Cestino occupano ancora spazio finche' non lo svuoti.",
         warn="Controlla prima che nel Cestino non ci sia niente che ti serve: dopo non si recupera."),
    dict(g="extra", id="dumps", name="File dei crash (dump)", on=False,
         short="Le copie della memoria salvate quando Windows o un programma va in crash.",
         what="MEMORY.DMP, Minidump e CrashDumps: possono occupare diversi GB.",
         warn="Servono a capire perche' il PC o un gioco va in crash: tienili se stai cercando la causa di un crash.",
         t=[T(r"%WINDIR%", ("MEMORY.DMP",), rec=False), T(r"%WINDIR%\Minidump", ("*.dmp",)),
            T(r"%LOCALAPPDATA%\CrashDumps", ("*.dmp",))], admin=True),
    dict(g="windows", id="sidebar", name="Cache dei gadget di Windows", on=True,
         short="Cache dei vecchi gadget del desktop (Windows 7).",
         what="Sui PC aggiornati da Windows 7 puo' essere rimasta la cache dei gadget del desktop. Non serve piu'.",
         t=[T(r"%LOCALAPPDATA%\Microsoft\Windows Sidebar\Cache")]),
    dict(g="personali", id="downloads", name="Cartella Download", on=False,
         short="Tutti i file nella tua cartella Download.",
         what="Cancella tutto quello che hai scaricato: installer, documenti, archivi, immagini.",
         warn="Sono file tuoi: dopo non si recuperano. Accendila solo se hai controllato che non ti serve niente.",
         t=[T(r"%USERPROFILE%\Downloads")]),
    dict(g="extra", id="iconcache", name="Cache delle icone", on=False, special="icons",
         short="Le icone salvate da Windows: vengono ricostruite.",
         what="Utile se alcune icone sono sbagliate o bianche. Windows le ricrea alla prossima apertura delle cartelle.",
         warn="Per qualche secondo le icone del desktop e della barra possono sparire e ricaricarsi.",
         t=[T(r"%LOCALAPPDATA%", ("IconCache.db",), rec=False),
            T(r"%LOCALAPPDATA%\Microsoft\Windows\Explorer", ("iconcache_*.db",), rec=False)]),
    dict(g="extra", id="fontcache", name="Cache dei caratteri", on=False, admin=True, special="fonts",
         short="L'elenco dei caratteri salvato da Windows: viene ricostruito.",
         what="Utile se alcuni caratteri si vedono male o con simboli strani. Il servizio della cache viene fermato e "
              "riavviato.",
         warn="I programmi aperti possono mostrare i caratteri sbagliati finche' non li riapri (meglio riavviare il PC).",
         t=[T(r"%WINDIR%\ServiceProfiles\LocalService\AppData\Local\FontCache", ("*.dat",), rec=False),
            T(r"%WINDIR%\System32", ("FNTCACHE.DAT",), rec=False)]),
    dict(g="personali", id="muicache", name="Elenco dei programmi aperti (MUICache)", on=False, special="mui",
         short="Il registro dove Windows ricorda i nomi dei programmi avviati.",
         what="Windows ricorda nome e percorso di ogni programma che hai aperto. Non occupa spazio: e' solo privacy.",
         warn="Windows ricostruisce l'elenco da solo: non libera spazio."),
    dict(g="personali", id="clipboard", name="Appunti", on=False, special="clip",
         short="Quello che hai copiato (testo, immagini, file).",
         what="Svuota gli appunti e la loro cronologia (Win+V).",
         warn="Perdi quello che avevi copiato e non hai ancora incollato."),
    dict(g="extra", id="defender", name="File secondari di Windows Defender", on=False, admin=True,
         short="Cronologia delle scansioni e file di supporto di Defender.",
         what="Defender conserva la cronologia delle scansioni e file di supporto. La protezione e le definizioni dei "
              "virus non vengono toccate. Alcuni file sono protetti da Defender stesso e vengono saltati.",
         warn="Si perde la cronologia delle scansioni e delle minacce trovate in passato.",
         t=[T(r"%PROGRAMDATA%\Microsoft\Windows Defender\Network Inspection System\Support", ("*.log",)),
            T(r"%PROGRAMDATA%\Microsoft\Windows Defender\Scans\History\CacheManager"),
            T(r"%PROGRAMDATA%\Microsoft\Windows Defender\Scans\History\ReportLatency\Latency"),
            T(r"%PROGRAMDATA%\Microsoft\Windows Defender\Scans\History\Service", ("*.log",)),
            T(r"%PROGRAMDATA%\Microsoft\Windows Defender\Scans\MetaStore"),
            T(r"%PROGRAMDATA%\Microsoft\Windows Defender\Support"),
            T(r"%PROGRAMDATA%\Microsoft\Windows Defender\Scans\History\Results\Quick"),
            T(r"%PROGRAMDATA%\Microsoft\Windows Defender\Scans\History\Results\Resource")]),

    # ------------------------------------------------------------------ browser
    dict(g="browser", id="br_chromium", name="Cache di Chrome, Edge, Brave, Vivaldi e Opera", on=True,
         short="Pagine e immagini salvate per aprire piu' in fretta i siti.",
         what="Solo la cache: password, preferiti, cronologia, accessi ai siti ed estensioni restano. Se il browser "
              "e' aperto, i file che sta usando vengono saltati: chiudilo per pulire tutto.",
         t=_chromium_cache(), procs=[c[2] for c in CHROMIUM] + ["opera.exe"]),
    dict(g="browser", id="br_firefox", name="Cache di Firefox, Waterfox e LibreWolf", on=True,
         short="La cache dei browser basati su Firefox.",
         what="Solo la cache: password, preferiti, cronologia e accessi ai siti restano.",
         t=_firefox_cache(), procs=["firefox.exe", "waterfox.exe", "librewolf.exe"]),
    dict(g="browser", id="br_history", name="Cronologia e cookie dei browser", on=False,
         short="Siti visitati e cookie di tutti i browser.",
         what="Cancella la cronologia dei siti visitati e i cookie. I preferiti e le password salvate restano. "
              "Il browser deve essere chiuso.",
         warn="Togliendo i cookie vieni disconnesso da tutti i siti (email, social, negozi): dovrai rifare l'accesso.",
         t=_browser_history(), procs=[c[2] for c in CHROMIUM] + ["opera.exe", "firefox.exe", "waterfox.exe"]),

    # ------------------------------------------------------------------ giochi e programmi
    dict(g="giochi", id="steam_web", name="Cache e log di Steam", on=True, special="steam_web",
         short="Cache delle pagine del negozio, log e rapporti di crash di Steam.",
         what="Steam salva le pagine del negozio e della libreria, i log e i rapporti di crash. Vengono ricreati da "
              "soli. Non tocca giochi, salvataggi ne' impostazioni."),
    dict(g="giochi", id="steam_dl", name="Download di Steam interrotti", on=True, special="steam_dl",
         short="Pezzi di download e aggiornamenti rimasti a meta'.",
         what="Le cartelle 'downloading' e 'temp' delle librerie di Steam. Se Steam e' aperto la voce viene saltata, "
              "per non interrompere un download in corso."),
    dict(g="giochi", id="epic", name="Cache e log di Epic Games", on=True,
         short="Cache delle pagine e log del launcher Epic.",
         what="Il launcher Epic salva le pagine del negozio e i log. Vengono ricreati da soli.",
         t=[T(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache"), T(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache_*"),
            T(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\Logs")], procs=["epicgameslauncher.exe"]),
    dict(g="giochi", id="discord", name="Cache di Discord", on=True,
         short="Immagini e file salvati da Discord.",
         what="Immagini, video e file che Discord salva mentre lo usi. Chat e impostazioni restano. Se Discord e' "
              "aperto alcuni file vengono saltati.",
         t=[T("%APPDATA%\\" + d + "\\" + c) for d in ("discord", "discordptb", "discordcanary")
            for c in ("Cache", "Code Cache", "GPUCache")], procs=["discord.exe", "discordptb.exe", "discordcanary.exe"]),
    dict(g="giochi", id="drv_setup", name="File di installazione dei driver video", on=True, admin=True,
         short="I file estratti dagli installer di NVIDIA e AMD (C:\\NVIDIA, C:\\AMD).",
         what="Quando installi un driver NVIDIA o AMD, l'installer si scompatta in C:\\NVIDIA o C:\\AMD e lascia li' "
              "centinaia di MB. Il driver installato non li usa.",
         t=[T(r"%SYSTEMDRIVE%\NVIDIA"), T(r"%SYSTEMDRIVE%\AMD")]),
    dict(g="giochi", id="shader", name="Cache degli shader", on=False, special="shader",
         short="Shader dei giochi gia' compilati da DirectX, NVIDIA, AMD, Intel e Steam.",
         what="Utile solo se un gioco ha problemi grafici o scatti strani dopo un aggiornamento del driver: la cache "
              "viene ricostruita da zero.",
         warn="Alla prossima partita i giochi devono ricompilare gli shader: piu' scatti e caricamenti lunghi le prime "
              "volte. Non serve a guadagnare FPS.",
         t=[T(r"%LOCALAPPDATA%\D3DSCache"), T(r"%LOCALAPPDATA%\NVIDIA\DXCache"), T(r"%LOCALAPPDATA%\NVIDIA\GLCache"),
            T(r"%PROGRAMDATA%\NVIDIA Corporation\NV_Cache"), T(r"%LOCALAPPDATA%\AMD\DxCache"),
            T(r"%LOCALAPPDATA%\AMD\DxcCache"), T(r"%LOCALAPPDATA%\AMD\GLCache"), T(r"%LOCALAPPDATA%\AMD\VkCache"),
            T(r"%LOCALAPPDATA%\Intel\ShaderCache")]),

    # ------------------------------------------------------------------ pulizie profonde
    dict(g="extra", id="winsxs", name="Componenti di Windows superati (WinSxS)", on=False, admin=True, special="winsxs",
         short="Le versioni vecchie dei file di Windows sostituite dagli aggiornamenti.",
         what="Usa il comando ufficiale DISM /StartComponentCleanup: toglie le versioni superate dei componenti di "
              "Windows. Gli aggiornamenti recenti si possono ancora disinstallare. Puo' liberare qualche GB.",
         warn="E' lenta: da 5 a 20 minuti. Lo spazio liberato si vede solo alla fine."),
    dict(g="extra", id="winold", name="Installazione precedente di Windows (Windows.old)", on=False, admin=True,
         special="winold",
         short="La copia della versione di Windows di prima dell'ultimo grande aggiornamento.",
         what="Dopo un aggiornamento importante Windows tiene la versione precedente in C:\\Windows.old, spesso "
              "15-30 GB. Viene tolta con la Pulizia disco di Windows.",
         warn="Dopo non potrai piu' tornare alla versione precedente di Windows."),
    dict(g="extra", id="eventlogs", name="Registri eventi di Windows", on=False, admin=True, special="eventlogs",
         short="Svuota il Visualizzatore eventi (applicazioni, sistema, sicurezza...).",
         what="Windows registra errori e avvisi di programmi e driver. Di solito occupano poco (fino a qualche "
              "centinaio di MB).",
         warn="Si perde la storia di errori e crash: serve per capire problemi come un gioco che si chiude da solo.",
         t=[T(r"%WINDIR%\System32\winevt\Logs", ("*.evtx",), rec=False)]),
    dict(g="extra", id="logs_all", name="Tutti i log di Windows (anche recenti)", on=False, admin=True,
         short="Svuota del tutto le cartelle dei log di Windows, compresi DISM, Windows Update e catroot2.",
         what="Come 'Log di Windows vecchi', ma senza il limite di 7 giorni e anche nelle cartelle Logs, DISM e nei log "
              "di catroot2. I file in uso vengono saltati.",
         warn="Fix PC non potra' piu' leggere i risultati di SFC e DISM gia' fatti, e si perdono le informazioni per "
              "capire un problema di Windows Update.",
         t=[T(r"%WINDIR%\Logs"), T(r"%WINDIR%\DISM", ("*.log",)), T(r"%WINDIR%\Panther", ("*.log", "*.etl", "*.txt")),
            T(r"%WINDIR%\System32\catroot2", ("*.log", "*.chk", "*.jrs", "*.txt"), rec=False),
            T(r"%WINDIR%\System32\LogFiles\WMI", ("*.etl", "*.log")), T(r"%WINDIR%\System32\LogFiles\Scm"),
            T(r"%WINDIR%", ("*.log",), rec=False), T(r"%PROGRAMDATA%\USOShared\Logs"),
            T(r"%WINDIR%\System32\SleepStudy", ("*.etl",))]),
    dict(g="extra", id="installer", name="Cache dell'installer di Windows", on=False, admin=True,
         short="Copie dei pacchetti di installazione (Windows\\Installer\\$PatchCache$).",
         what="Windows tiene una copia dei file dei programmi installati con Windows Installer, per ripararli o "
              "aggiornarli senza il disco di installazione.",
         warn="Alcuni programmi (es. Office, Visual Studio) potrebbero chiedere il file di installazione originale per "
              "ripararsi, aggiornarsi o disinstallarsi.",
         t=[T(r"%WINDIR%\Installer\$PatchCache$\Managed")]),
    dict(g="extra", id="shadow", name="Copie shadow e punti di ripristino", on=False, admin=True, special="shadow",
         short="Tutte le copie shadow dei dischi scelti, compresi i punti di ripristino.",
         what="Le copie shadow servono ai punti di ripristino e alle 'Versioni precedenti' dei file. Possono occupare "
              "decine di GB.",
         warn="Si cancellano TUTTI i punti di ripristino, compresi i backup di LagDoctor: non potrai piu' riportare "
              "Windows a com'era prima delle modifiche."),
]
BY_ID = {i["id"]: i for i in ITEMS}

# cartelle che non si svuotano MAI per intero (protezione contro percorsi sbagliati o variabili vuote)
NEVER = [r"%SYSTEMDRIVE%\\", r"%WINDIR%", r"%WINDIR%\System32", r"%PROGRAMFILES%", r"%PROGRAMFILES(X86)%",
         r"%PROGRAMDATA%", r"%USERPROFILE%", r"%APPDATA%", r"%LOCALAPPDATA%", r"%USERPROFILE%\Desktop",
         r"%USERPROFILE%\Documents", r"%USERPROFILE%\Downloads", r"%USERPROFILE%\Pictures", r"%USERPROFILE%\Videos",
         r"%USERPROFILE%\Music", r"%PUBLIC%"]


def _never():
    return {os.path.normcase(_env(p)).rstrip("\\/") for p in NEVER}


def _safe_root(d, item):
    """Una cartella da svuotare per intero ("*") deve essere profonda e non una di quelle protette."""
    n = os.path.normcase(os.path.abspath(d)).rstrip("\\/")
    if "%" in n or not os.path.isabs(n):
        return False  # variabile d'ambiente non espansa
    depth = len([x for x in re.split(r"[\\/]+", n) if x])
    if item.get("id") == "downloads" and n == os.path.normcase(_env(r"%USERPROFILE%\Downloads")).rstrip("\\/"):
        return True  # la cartella Download si svuota solo con la sua voce (spenta all'inizio, con avviso)
    if n in _never():
        # Windows: solo file precisi (MEMORY.DMP, non ricorsivo)
        return all(p != "*" for t in (item.get("t") or []) for p in t["pats"]) and depth >= 1
    return depth >= 2


def _is_link(entry):
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT (giunzioni)
    except OSError:
        return True


DRIVES = None  # dischi scelti (es. ["C:", "D:"]); None = tutti


def _drive_ok(path):
    if DRIVES is None:
        return True
    dr = os.path.splitdrive(path)[0].upper()
    return not dr or dr in DRIVES


def _roots(t):
    p = _env(t["path"])
    return [d for d in (glob.glob(p) if any(c in p for c in "*?") else [p]) if os.path.isdir(d) and _drive_ok(d)]


def _walk(t, now):
    """(percorso, byte) dei file da togliere per un bersaglio."""
    for root in _roots(t):
        stack = [root]
        while stack:
            d = stack.pop()
            try:
                it = list(os.scandir(d))
            except OSError:
                continue
            for e in it:
                if _is_link(e):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        if t["rec"]:
                            stack.append(e.path)
                        continue
                    if not any(fnmatch.fnmatch(e.name.lower(), p.lower()) for p in t["pats"]):
                        continue
                    st = e.stat(follow_symlinks=False)
                    if t["age"] and now - st.st_mtime < t["age"]:
                        continue
                    yield e.path, st.st_size
                except OSError:
                    continue


def _prune(t):
    """Toglie le sottocartelle rimaste vuote (mai la cartella del bersaglio)."""
    if not t["rec"]:
        return
    for root in _roots(t):
        for d, subs, files in os.walk(root, topdown=False):
            if os.path.normcase(d) == os.path.normcase(root):
                continue
            try:
                if os.path.islink(d) or (getattr(os.lstat(d), "st_file_attributes", 0) & 0x400):
                    continue
                os.rmdir(d)  # solo se vuota
            except OSError:
                pass


def _targets(item):
    s = item.get("special")
    if s == "steam_web":
        base = _steam_base()
        if not base:
            return []
        return [T(os.path.join(base, "htmlcache")), T(os.path.join(base, "logs")), T(os.path.join(base, "dumps")),
                T(os.path.join(base, "appcache", "httpcache")),
                T(r"%LOCALAPPDATA%\Steam\htmlcache")]
    if s == "steam_dl":
        return [T(os.path.join(l, "downloading")) for l in _steam_libraries()] + \
               [T(os.path.join(l, "temp")) for l in _steam_libraries()]
    if s == "shader":
        return list(item["t"]) + [T(os.path.join(l, "shadercache")) for l in _steam_libraries()]
    if s == "winold":
        return [T(r"%SYSTEMDRIVE%\Windows.old")]
    return list(item.get("t") or [])


def _running(names):
    names = {n.lower() for n in names or []}
    if not names:
        return []
    found = set()
    for p in psutil.process_iter(["name"]):
        n = (p.info["name"] or "").lower()
        if n in names:
            found.add(n)
    return sorted(found)


def _ps(cmd, timeout=600):
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], timeout)


def _run(args, timeout=600):
    try:
        r = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout,
                           creationflags=CREATE_NO_WINDOW)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:
        return 1, str(e)


# ---------------------------------------------------------------------------------------------- dimensioni
NOSPACE = ("mui", "clip")  # voci che non liberano spazio (solo privacy)


def _sel_drives():
    if DRIVES is not None:
        return list(DRIVES)
    return [d["drive"] for d in drives()]


def _recycle_size(drive=None):
    try:
        import ctypes

        class Q(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]
        q = Q()
        q.cbSize = ctypes.sizeof(Q)
        if ctypes.windll.shell32.SHQueryRecycleBinW(drive + "\\" if drive else None, ctypes.byref(q)) == 0:
            return q.i64Size, q.i64NumItems
    except Exception:
        pass
    return 0, 0


def _shadow_usage():
    """{"C:": byte usati dalle copie shadow}"""
    code, out = _ps("Get-CimInstance Win32_ShadowStorage -ErrorAction SilentlyContinue | ForEach-Object { "
                    "$id = $_.Volume.DeviceID; $v = Get-CimInstance Win32_Volume | Where-Object { $_.DeviceID -eq $id }; "
                    "'' + $v.DriveLetter + '|' + $_.UsedSpace }", 120)
    res = {}
    for l in out.splitlines():
        m = re.match(r"\s*([A-Za-z]:)\|(\d+)", l)
        if m:
            res[m.group(1).upper()] = res.get(m.group(1).upper(), 0) + int(m.group(2))
    return res


def measure(item, now=None):
    """{"bytes", "files", "found"}: quanto si libera con questa voce (bytes None = non calcolabile)."""
    now = now or time.time()
    s = item.get("special")
    if s == "recycle":
        b = n = 0
        for d in _sel_drives():
            x, y = _recycle_size(d)
            b, n = b + x, n + y
        return {"bytes": b, "files": n, "found": True}
    if s == "winsxs":
        if not _drive_ok(_env("%SYSTEMDRIVE%") + "\\"):
            return {"bytes": None, "files": 0, "found": False}
        return {"bytes": winsxs_estimate(), "files": 0, "found": True}
    if s in NOSPACE:
        return {"bytes": None, "files": 0, "found": True, "nospace": True}
    if s == "shadow":
        use = _shadow_usage()
        b = sum(v for k, v in use.items() if k in _sel_drives())
        return {"bytes": b, "files": 0, "found": b > 0}
    total = files = 0
    tg = _targets(item)
    for t in tg:
        for _, size in _walk(t, now):
            total += size
            files += 1
    return {"bytes": total, "files": files, "found": any(_roots(t) for t in tg)}


_UNITS = {"byte": 1, "bytes": 1, "kb": 2**10, "mb": 2**20, "gb": 2**30, "tb": 2**40}


def parse_analyze(out):
    """Uscita di 'DISM /AnalyzeComponentStore' (in qualunque lingua: l'ordine delle righe e' sempre lo stesso) ->
    byte recuperabili: "copie di backup e funzionalita' disattivate" + "cache e dati temporanei". Se Windows dice
    che non ci sono pacchetti da recuperare, resta solo la cache. None se l'uscita non e' leggibile."""
    sizes, ints = [], []
    for line in (out or "").splitlines():
        if ":" not in line:
            continue
        val = line.split(":", 1)[1].strip()
        m = re.fullmatch(r"([\d.,]+)\s*(bytes?|KB|MB|GB|TB)", val, re.I)
        if m:
            sizes.append(float(m.group(1).replace(",", ".")) * _UNITS[m.group(2).lower()])
        elif re.fullmatch(r"\d+", val):
            ints.append(int(val))
    if len(sizes) < 5:
        return None
    rec = sizes[3] + sizes[4]
    if ints and ints[-1] == 0:
        rec = sizes[4]
    return int(rec)


# Stima chiesta alla Pulizia disco di Windows (cleanmgr): ogni sua voce e' un componente COM ("gestore") registrato in
# VolumeCaches. Gli si chiede quanto spazio libererebbe (GetSpaceUsed), esattamente come fa la Pulizia disco.
VC_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches"
VC_CS = r"""
using System; using System.Runtime.InteropServices; using Microsoft.Win32;
[ComImport, Guid("6E793361-73C6-11D0-8469-00AA00442901"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IEmptyVolumeCacheCallBack {
  [PreserveSig] int ScanProgress(ulong used, uint flags, [MarshalAs(UnmanagedType.LPWStr)] string status);
  [PreserveSig] int PurgeProgress(ulong freed, ulong toFree, uint flags, [MarshalAs(UnmanagedType.LPWStr)] string status);
}
[ComImport, Guid("02B7E3BA-4DB3-11D2-B2D9-00C04F8EEC8C"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IEmptyVolumeCache2 {
  [PreserveSig] int Initialize(IntPtr hk, [MarshalAs(UnmanagedType.LPWStr)] string vol, out IntPtr name, out IntPtr desc, out uint flags);
  [PreserveSig] int GetSpaceUsed(out ulong used, IEmptyVolumeCacheCallBack cb);
  [PreserveSig] int Purge(ulong toFree, IEmptyVolumeCacheCallBack cb);
  [PreserveSig] int ShowProperties(IntPtr hwnd);
  [PreserveSig] int Deactivate(out uint flags);
  [PreserveSig] int InitializeEx(IntPtr hk, [MarshalAs(UnmanagedType.LPWStr)] string vol, [MarshalAs(UnmanagedType.LPWStr)] string key,
    out IntPtr name, out IntPtr desc, out IntPtr btn, out uint flags);
}
[ComImport, Guid("8FCE5227-04DA-11D1-A004-00805F8ABE06"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IEmptyVolumeCache {
  [PreserveSig] int Initialize(IntPtr hk, [MarshalAs(UnmanagedType.LPWStr)] string vol, out IntPtr name, out IntPtr desc, out uint flags);
  [PreserveSig] int GetSpaceUsed(out ulong used, IEmptyVolumeCacheCallBack cb);
  [PreserveSig] int Purge(ulong toFree, IEmptyVolumeCacheCallBack cb);
  [PreserveSig] int ShowProperties(IntPtr hwnd);
  [PreserveSig] int Deactivate(out uint flags);
}
[ComVisible(true), ClassInterface(ClassInterfaceType.None)]
public class LdCb : IEmptyVolumeCacheCallBack {
  public int ScanProgress(ulong used, uint flags, string status) { return 0; }
  public int PurgeProgress(ulong freed, ulong toFree, uint flags, string status) { return 0; }
}
public static class LdVc {
  public static string Space(string handler, string vol) {
    RegistryKey k = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\" + handler);
    if (k == null) return "ASSENTE";
    string clsid = k.GetValue("") as string;
    if (string.IsNullOrEmpty(clsid)) return "ASSENTE";
    object o = Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid(clsid)));
    IntPtr n, d, b; uint f, f2; ulong used; int hr;
    IEmptyVolumeCache2 c2 = o as IEmptyVolumeCache2;
    if (c2 != null) {
      hr = c2.InitializeEx(k.Handle.DangerousGetHandle(), vol, handler, out n, out d, out b, out f);
      if (hr < 0) return "ERRORE init2 " + hr.ToString("X");
      if (hr == 1) return "0";  // S_FALSE: niente da pulire
      hr = c2.GetSpaceUsed(out used, new LdCb());
      c2.Deactivate(out f2);
    } else {
      IEmptyVolumeCache c = (IEmptyVolumeCache)o;
      hr = c.Initialize(k.Handle.DangerousGetHandle(), vol, out n, out d, out f);
      if (hr < 0) return "ERRORE init " + hr.ToString("X");
      if (hr == 1) return "0";
      hr = c.GetSpaceUsed(out used, new LdCb());
      c.Deactivate(out f2);
    }
    if (hr < 0) return "ERRORE spazio " + hr.ToString("X");
    return used.ToString();
  }
}
"""


def diskcleanup_space(handlers, volume=None, timeout=600):
    """{gestore: byte} secondo la Pulizia disco di Windows (None dove non disponibile)."""
    import tempfile
    vol = (volume or _env("%SYSTEMDRIVE%")).rstrip("\\") + "\\"
    lines = ["$ErrorActionPreference='Stop'", "Add-Type -TypeDefinition @'", VC_CS, "'@"]
    for h in handlers:
        lines.append("try { '%s|' + [LdVc]::Space('%s', '%s') } catch { '%s|ERRORE ' + $_.Exception.Message }"
                     % (h, h.replace("'", "''"), vol, h))
    path = os.path.join(tempfile.gettempdir(), "lagdoctor_pulizia_disco.ps1")
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write("\r\n".join(lines))
    try:
        code, out = _run(["powershell", "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass",
                          "-File", path], timeout)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    res = {h: None for h in handlers}
    for l in out.splitlines():
        h, _, v = l.strip().partition("|")
        if h in res and v.strip().isdigit():
            res[h] = int(v.strip())
    res["_out"] = out[-600:]
    return res


def winsxs_estimate(max_age=6 * 3600):
    """Stima dello spazio che libera la pulizia di WinSxS: quella della Pulizia disco di Windows ("Pulizia di Windows
    Update"), la stessa che mostrano cleanmgr e Cleanmgr+. Ci mette qualche decina di secondi: tenuta per qualche ora.
    Se la Pulizia disco non risponde, nessuna stima (la voce resta "lenta") invece di un numero gonfiato."""
    d = load()
    w = d.get("winsxs") or {}
    if w.get("bytes") is not None and w.get("src") == "cleanmgr" and time.time() - w.get("t", 0) < max_age:
        return w["bytes"]
    b = diskcleanup_space(["Update Cleanup"]).get("Update Cleanup")
    if b is not None:
        d = load()
        d["winsxs"] = {"t": time.time(), "bytes": b, "src": "cleanmgr"}
        save(d)
    return b


# ---------------------------------------------------------------------------------------------- pulizia
def _delete_files(item, now):
    freed = done = locked = 0
    for t in _targets(item):
        for root in _roots(t):
            if "*" in t["pats"] and not _safe_root(root, item):
                raise RuntimeError("cartella protetta: " + root)
        for path, size in list(_walk(t, now)):
            try:
                try:
                    os.chmod(path, stat.S_IWRITE)  # file in sola lettura
                except OSError:
                    pass
                os.remove(path)
                freed += size
                done += 1
            except OSError:
                locked += 1
        _prune(t)
    return freed, done, locked


def _svc_state(name):
    code, out = _run(["sc", "query", name], 30)
    m = re.search(r"STATE\s*:\s*\d+\s+(\w+)", out)
    return m.group(1).upper() if m else None


def _svc(action, name, wait=30):
    """Ferma ("stop") o avvia ("start") un servizio e aspetta che lo sia davvero (sc risponde subito, il servizio
    ci mette qualche secondo). "stop" restituisce True solo se il servizio era acceso: e' quello da riavviare."""
    if action == "stop" and _svc_state(name) != "RUNNING":
        return False
    _run(["sc", action, name], 60)
    want = "STOPPED" if action == "stop" else "RUNNING"
    t0 = time.time()
    while time.time() - t0 < wait:
        st = _svc_state(name)
        if st == want or st is None:
            break
        time.sleep(0.5)
    return True


def _res(freed=0, files=0, locked=0, note=""):
    return {"freed": freed, "files": files, "locked": locked, "note": note}


def clean(item):
    """Pulisce una voce. {"freed", "files", "locked", "note"}"""
    now = time.time()
    s = item.get("special")
    run = _running(item.get("procs"))
    if s == "steam_dl" and _running(["steam.exe"]):
        return _res(note="saltata: Steam e' aperto (potrebbe star scaricando)")
    if s == "recycle":
        import ctypes
        freed = n = 0
        for d in _sel_drives():
            b, k = _recycle_size(d)
            if not k:
                continue
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, d + "\\", 0x7)  # niente conferma, avanzamento ne' suono
            b2, _ = _recycle_size(d)
            freed, n = freed + max(0, b - b2), n + k
        return _res(freed, n)
    if s == "winsxs":
        before = _free()
        code, out = _run(["dism", "/Online", "/Cleanup-Image", "/StartComponentCleanup", "/NoRestart"], 3600)
        d = load()
        d.pop("winsxs", None)  # la stima va rifatta
        save(d)
        return _res(max(0, _free() - before), note="" if code == 0 else "DISM ha risposto con il codice %d" % code)
    if s == "eventlogs":
        before = measure(item, now)["bytes"] or 0
        _ps("wevtutil el | ForEach-Object { wevtutil cl \"$_\" 2>$null }", 300)
        after = measure(item, now)["bytes"] or 0
        return _res(max(0, before - after))
    if s == "winold":
        if not os.path.isdir(_env(r"%SYSTEMDRIVE%\Windows.old")):
            return _res(note="niente da togliere")
        before = _free()
        key = r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches\Previous Installations"
        _run(["reg", "add", key, "/v", "StateFlags0077", "/t", "REG_DWORD", "/d", "2", "/f"], 30)
        _run(["cleanmgr", "/sagerun:77"], 3600)
        _run(["reg", "delete", key, "/v", "StateFlags0077", "/f"], 30)
        return _res(max(0, _free() - before))
    if s == "wu":
        stopped = [n for n in ("wuauserv", "bits") if _svc("stop", n)]
        try:
            freed, done, locked = _delete_files(item, now)
        finally:
            for n in stopped:
                _svc("start", n)
        return _res(freed, done, locked)
    if s == "do":
        before = measure(item, now)["bytes"] or 0
        _ps("Delete-DeliveryOptimizationCache -Force -ErrorAction SilentlyContinue", 300)
        freed, done, locked = _delete_files(item, now)  # quello che resta (versioni vecchie di Windows)
        after = measure(item, now)["bytes"] or 0
        return _res(max(freed, before - after), done)
    if s == "fonts":
        stopped = [n for n in ("FontCache", "FontCache3.0.0.0") if _svc("stop", n)]
        try:
            freed, done, locked = _delete_files(item, now)
        finally:
            for n in stopped:
                _svc("start", n)
        return _res(freed, done, locked, "riavvia il PC per ricostruire del tutto la cache" if done else "")
    if s == "icons":
        freed, done, locked = _delete_files(item, now)
        _run([_env(r"%WINDIR%\System32\ie4uinit.exe"), "-show"], 60)
        return _res(freed, done, locked, "alcune icone verranno ricostruite al prossimo riavvio" if locked else "")
    if s == "mui":
        n = 0
        for k in (r"HKCU\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\MuiCache",
                  r"HKCU\Software\Microsoft\Windows\ShellNoRoam\MUICache"):
            n += _run(["reg", "delete", k, "/f"], 30)[0] == 0
        return _res(note="elenco svuotato" if n else "gia' vuoto")
    if s == "clip":
        code, out = _ps("Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.Clipboard]::Clear(); "
                        "try { $null = [Windows.ApplicationModel.DataTransfer.Clipboard, Windows.ApplicationModel.DataTransfer, "
                        "ContentType=WindowsRuntime]; [Windows.ApplicationModel.DataTransfer.Clipboard]::ClearHistory() "
                        "| Out-Null } catch {}; 'OK'", 60)
        return _res(note="appunti svuotati" if "OK" in out else "non riuscita")
    if s == "shadow":
        before = _shadow_usage()
        bad = []
        for d in _sel_drives():
            if before.get(d) is None:
                continue
            code, out = _run(["vssadmin", "delete", "shadows", "/for=" + d, "/all", "/quiet"], 600)
            if code != 0 and "no items" not in out.lower() and "nessun" not in out.lower():
                bad.append(d)
        after = _shadow_usage()
        freed = sum(max(0, v - after.get(k, 0)) for k, v in before.items() if k in _sel_drives())
        try:
            from . import backups
            backups.forget_cache()
        except Exception:
            pass
        return _res(freed, note=("non riuscita su " + ", ".join(bad)) if bad else "")
    freed, done, locked = _delete_files(item, now)
    note = ""
    if locked and run:
        note = "%s aperto: %d file in uso saltati (chiudilo per pulire tutto)" % (", ".join(run), locked)
    elif locked:
        note = "%d file in uso saltati" % locked
    return _res(freed, done, locked, note)


def _free():
    try:
        return psutil.disk_usage(_env("%SYSTEMDRIVE%") + "\\").free
    except Exception:
        return 0


# ---------------------------------------------------------------------------------------------- stato e interfaccia
def load():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save(d):
    try:
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


def enabled(d=None):
    d = d if d is not None else load()
    on = d.get("on") or {}
    return {i["id"]: bool(on.get(i["id"], i["on"])) for i in ITEMS}


def set_on(iid, value):
    d = load()
    d.setdefault("on", {})[iid] = bool(value)
    save(d)


def drives():
    """Dischi fissi del PC: [{"drive": "C:", "total", "used", "free", "system"}]"""
    sysd = (_env("%SYSTEMDRIVE%") or "C:").upper()
    out, seen = [], set()
    try:
        parts = psutil.disk_partitions(all=False)
    except Exception:
        parts = []
    for p in parts:
        dr = os.path.splitdrive(p.mountpoint)[0].upper()
        if not dr or dr in seen or "cdrom" in (p.opts or "") or not p.fstype or "removable" in (p.opts or ""):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except Exception:
            continue
        seen.add(dr)
        out.append({"drive": dr, "total": u.total, "used": u.used, "free": u.free, "system": dr == sysd})
    out.sort(key=lambda d: (not d["system"], d["drive"]))
    return out


def chosen(d=None, all_drives=None):
    """Dischi scelti dall'utente (di base quello di Windows)."""
    d = d if d is not None else load()
    all_drives = all_drives if all_drives is not None else drives()
    have = [x["drive"] for x in all_drives]
    sel = [x for x in (d.get("drives") or []) if x in have]
    return sel or [x["drive"] for x in all_drives if x["system"]][:1] or have[:1]


def set_drives(lst):
    d = load()
    d["drives"] = [str(x).upper() for x in lst if re.fullmatch(r"[A-Za-z]:", str(x))]
    d.pop("scan", None)  # le dimensioni cambiano con i dischi
    save(d)


def catalog():
    d = load()
    on = enabled(d)
    dl = drives()
    sel = chosen(d, dl)
    for x in dl:
        x["on"] = x["drive"] in sel
    return {"groups": [{"id": g, "name": n, "color": c} for g, n, c in GROUPS],
            "items": [{"id": i["id"], "group": i["g"], "name": i["name"], "short": i["short"], "what": i["what"],
                       "warn": i.get("warn", ""), "default": i["on"], "on": on[i["id"]], "admin": bool(i.get("admin")),
                       "slow": i.get("special") == "winsxs"} for i in ITEMS],
            "scan": d.get("scan"), "last": d.get("last"), "drives": dl}


def _with_drives(fn):
    global DRIVES
    DRIVES = chosen() or None
    try:
        return fn()
    finally:
        DRIVES = None


def scan(job=None):
    def go():
        now = time.time()
        res = {}
        for i in ITEMS:
            if job:
                job.msg("Calcolo: " + i["name"] + (" (puo' richiedere un minuto)" if i.get("special") == "winsxs" else ""))
                job.live = {"id": i["id"]}
            try:
                res[i["id"]] = measure(i, now)
            except Exception as e:
                res[i["id"]] = {"bytes": 0, "files": 0, "found": False, "error": str(e)}
        d = load()
        d["scan"] = {"time": now, "items": res, "drives": list(DRIVES or [])}
        save(d)
        return d["scan"]
    return _with_drives(go)


def run(ids, job=None):
    def go():
        out, total = {}, 0
        for iid in ids:
            item = BY_ID.get(iid)
            if not item:
                continue
            if job:
                job.msg("Pulisco: " + item["name"])
                job.live = {"id": iid}
            try:
                r = clean(item)
            except Exception as e:
                r = _res(note="errore: %s" % e)
            out[iid] = r
            total += r["freed"] or 0
        d = load()
        d["last"] = {"time": time.time(), "freed": total, "items": out}
        d.pop("scan", None)  # le dimensioni sono cambiate: si rianalizza
        save(d)
        return d["last"]
    return _with_drives(go)
