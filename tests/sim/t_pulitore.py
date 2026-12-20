import os as _os, sys as _sys  # collaudo simulato: Pulitore, stima di WinSxS dall'uscita di DISM (inglese e italiano)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_sys.path.insert(0, _os.path.abspath(_os.path.join(_HERE, "..", "..")))
from lagdoctor import cleaner as C  # noqa: E402
EN = """Component Store (WinSxS) information:
Windows Explorer Reported Size of Component Store : 6.36 GB
Actual Size of Component Store : 6.27 GB
    Shared with Windows : 3.51 GB
    Backups and Disabled Features : 2.75 GB
    Cache and Temporary Data :  0 bytes
Date of Last Cleanup : 2026-12-14 01:18:34
Number of Reclaimable Packages : 2
Component Store Cleanup Recommended : Yes
The operation completed successfully."""
IT = """Dimensioni dell'archivio componenti riportate da Esplora risorse : 9,81 GB
Dimensioni effettive dell'archivio componenti : 9,52 GB
    Condiviso con Windows : 5,12 GB
    Backup e funzionalita' disabilitate : 4,03 GB
    Cache e dati temporanei : 372,51 MB
Data dell'ultima pulizia : 2026-11-02 10:11:12
Numero di pacchetti recuperabili : 3
Pulizia archivio componenti consigliata : Si"""
assert abs(C.parse_analyze(EN) - 2.75 * 2**30) < 2**20
assert abs(C.parse_analyze(IT) - (4.03 * 2**30 + 372.51 * 2**20)) < 2**20
assert abs(C.parse_analyze(IT.replace("recuperabili : 3", "recuperabili : 0")) - 372.51 * 2**20) < 2**20
assert C.parse_analyze("Errore: 740") is None
print("WinSxS: stima letta in inglese e in italiano, 0 pacchetti = solo cache, uscita illeggibile = nessuna stima")
