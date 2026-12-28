"""Einmalige Übernahme der früheren eigenen Nukliddatenbank nach NucDB.

Bis Version 1.4 hatte der Aktivitäts-Planer eine eigene JSON-Datenbank.
Die gebaute Fassung speicherte Änderungen in einer Kopie im Benutzerordner
(``~/.config/activity-partitioning/nuclides.json`` bzw.
``%APPDATA%\\activity-partitioning\\nuclides.json``); außerdem konnte man mit
der Umgebungsvariablen ``ACTPART_DB`` eine eigene Datei wählen.

Beim ersten Start mit NucDB werden aus diesen Dateien alle Nuklide, die
**nicht** in NucDB stehen, in die gemeinsame Ergänzungsdatenbank übernommen
(NUCDB-INTEGRATION 3.2, Punkt 4).  Weicht bei einem Nuklid, das NucDB kennt,
die Halbwertszeit deutlich ab, wird das gemeldet (nicht übernommen).  Die alte Datei wird danach in
``nuclides.json.migriert`` umbenannt und bleibt als Sicherung liegen.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

from .i18n import settings_path, tr
from .nuclides import NuclideDB, NuclideDBError, canonical_name
from .units import format_duration

#: Einheiten des alten Formats in Sekunden.  Das alte Format rechnete mit dem
#: julianischen Jahr (365,25 d) – nur für das Lesen alter Dateien.
_LEGACY_SECONDS = {"s": 1.0, "min": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0,
                   "a": 365.25 * 86400.0}

#: Relative Abweichung der Halbwertszeit eines alten Eintrags von NucDB, bis
#: zu der sie als Unterschied der Datenquellen gilt (nicht gemeldet).
HALF_LIFE_TOLERANCE = 1e-3


def legacy_files() -> list[Path]:
    """Alte Nutzerdateien, die (noch) zu übernehmen sind."""
    candidates = [settings_path().with_name("nuclides.json")]
    if os.environ.get("ACTPART_DB"):
        candidates.append(Path(os.environ["ACTPART_DB"]))
    return [p for p in candidates if p.is_file()]


def _read(path: Path) -> list:
    """Einträge einer alten Datei (ungeprüft: jeder Eintrag wird einzeln gelesen).

    Raises:
        OSError, ValueError: wenn die Datei nicht lesbar oder kein Objekt mit
            einer Liste ``nuklide`` ist.
    """
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("nuklide", []), list):
        raise ValueError(tr("kein Objekt mit einer Liste „nuklide“"))
    return list(data.get("nuklide", []))


def _entry_name(entry) -> str:
    """Kanonischer Name eines alten Eintrags (``ValueError``, wenn er fehlt)."""
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) \
            or not entry["name"].strip():
        raise ValueError(tr("Eintrag ohne Namen"))
    return canonical_name(entry["name"])


def _entry_decays(entry: dict) -> list[tuple[str, float]]:
    """Zerfallswege eines alten Eintrags (``TypeError``/``ValueError`` bei Unsinn)."""
    decays = entry.get("zerfaelle") or []
    if not isinstance(decays, list):
        raise ValueError(tr("„zerfaelle“ ist keine Liste"))
    result = []
    for z in decays:
        if not isinstance(z, dict):
            raise ValueError(tr("„zerfaelle“ enthält einen ungültigen Eintrag"))
        if z.get("tochter"):
            result.append((canonical_name(str(z["tochter"])), float(z.get("anteil", 1.0))))
    return result


def _entry_half_life_s(entry: dict) -> float:
    """Halbwertszeit eines alten (nicht stabilen) Eintrags in Sekunden."""
    unit = entry.get("einheit", "d")
    if unit not in _LEGACY_SECONDS:
        raise ValueError(tr("unbekannte Zeiteinheit '{unit}'", unit=unit))
    return float(entry["halbwertszeit"]) * _LEGACY_SECONDS[unit]


def _difference(db: NuclideDB, name: str, entry: dict) -> str | None:
    """Abweichung eines alten Eintrags von dem, was NucDB jetzt liefert (Text), sonst ``None``.

    Verglichen werden stabil/radioaktiv und die Halbwertszeit; Abweichungen
    bis :data:`HALF_LIFE_TOLERANCE` gelten als Unterschied der Datenquellen
    (die alte Datei war eine Kopie der damaligen Datenbank), nicht als
    eigener Wert.
    """
    try:
        current = db.get(name)
    except KeyError:                                   # in NucDB ohne Halbwertszeit
        return tr("{name}: in der früheren Datei vorhanden, in NucDB ohne Halbwertszeit",
                  name=name)
    if entry.get("stabil"):
        return None if current.stable else tr(
            "{name}: in der früheren Datei stabil, in NucDB T½ = {current}", name=name,
            current=_duration(current.half_life_s))
    seconds = _entry_half_life_s(entry)
    if current.stable:
        return tr("{name}: in der früheren Datei T½ = {old}, in NucDB stabil", name=name,
                  old=_duration(seconds))
    if math.isclose(seconds, current.half_life_s, rel_tol=HALF_LIFE_TOLERANCE):
        return None
    return tr("{name}: in der früheren Datei T½ = {old}, in NucDB {current}", name=name,
              old=_duration(seconds), current=_duration(current.half_life_s))


def _duration(seconds: float) -> str:
    return format_duration(seconds, digits=5)


def migrate(db: NuclideDB, files: list[Path] | None = None
            ) -> tuple[list[str], list[str], list[str]]:
    """Übernimmt Nuklide aus alten Dateien, die NucDB nicht kennt.

    Töchter werden vor ihren Müttern angelegt (stabile zuerst); ein Eintrag,
    dessen Töchter fehlen, wird übersprungen und gemeldet.  Unlesbare
    Dateien und Einträge werden gemeldet, nicht übernommen.

    Nuklide, die NucDB schon kennt, werden nicht übernommen.  Weicht der alte
    Wert deutlich ab (vielleicht ein eigener Wert), steht das in den
    Abweichungen – bei Bedarf lässt er sich als eigener Eintrag speichern.

    Nur wenn es keine Probleme gab, werden die Dateien in
    ``….migriert`` umbenannt (sonst wird es beim nächsten Start wieder
    versucht).

    Returns:
        ``(übernommene Namen, Probleme als Text, Abweichungen als Text)``.
    """
    files = legacy_files() if files is None else files
    if not files:
        return [], [], []
    if not db.can_write:
        return [], [tr("Die Ergänzungsdatenbank ist abgeschaltet; {files} bleibt bis zum "
                       "nächsten Start mit Ergänzungsdatenbank liegen.",
                       files=", ".join(str(p) for p in files))], []
    pending: dict[str, dict] = {}
    problems: list[str] = []
    differences: list[str] = []
    for path in files:
        try:
            entries = _read(path)
        except (OSError, ValueError) as exc:
            problems.append(tr("{path} ist nicht lesbar: {error}", path=path, error=exc))
            continue
        for number, entry in enumerate(entries, 1):
            try:
                name = _entry_name(entry)
                if name in pending:
                    continue
                if name in db:
                    # nicht zu übernehmen; ein unlesbarer Wert wird nur gemeldet
                    try:
                        difference = _difference(db, name, entry)
                    except (KeyError, TypeError, ValueError) as exc:
                        difference = tr("{name}: Eintrag in der früheren Datei nicht lesbar "
                                        "({error})", name=name, error=_reason(exc))
                    if difference and difference not in differences:
                        differences.append(difference)
                    continue
                _entry_decays(entry)                       # früh prüfen
                if not entry.get("stabil"):
                    _entry_half_life_s(entry)
            except (KeyError, TypeError, ValueError) as exc:
                label = entry.get("name") if isinstance(entry, dict) and \
                    isinstance(entry.get("name"), str) else f"#{number}"
                problems.append(tr("{path}, Eintrag {entry}: {error}", path=path.name,
                                   entry=label, error=_reason(exc)))
                continue
            pending[name] = entry
    done: list[str] = []
    progress = True
    while pending and progress:
        progress = False
        for name, entry in list(pending.items()):
            decays = _entry_decays(entry)
            if any(d not in db for d, _ in decays):
                continue                                  # erst die Töchter
            try:
                if entry.get("stabil"):
                    db.save_user_nuclide(name, half_life=None, stable=True,
                                         note=entry.get("notiz") or None)
                else:
                    db.save_user_nuclide(name, half_life=_entry_half_life_s(entry),
                                         decays=decays, note=entry.get("notiz") or None)
            except (NuclideDBError, KeyError, TypeError, ValueError) as exc:
                problems.append(f"{name}: {_reason(exc)}")
            else:
                done.append(name)
            del pending[name]
            progress = True
    for name in pending:
        problems.append(tr("{name}: Töchter fehlen in der Nukliddatenbank", name=name))
    if not problems:
        for path in files:
            try:
                path.rename(path.with_name(path.name + ".migriert"))
            except OSError as exc:
                problems.append(tr("{path} lässt sich nicht umbenennen: {error}", path=path,
                                   error=exc))
    return done, problems, differences


def _reason(exc: Exception) -> str:
    """Fehlertext ohne die Anführungszeichen, die ``KeyError`` hinzufügt."""
    if isinstance(exc, KeyError) and exc.args:
        return tr("„{field}“ fehlt", field=exc.args[0])
    return str(exc)


def migration_message(db: NuclideDB) -> str | None:
    """Führt die Übernahme aus, falls nötig, und liefert eine Meldung für den Nutzer."""
    files = legacy_files()
    if not files:
        return None
    done, problems, differences = migrate(db, files)
    lines = []
    if done:
        lines.append(tr("Aus der früheren eigenen Nukliddatenbank wurden in die gemeinsame "
                        "Ergänzungsdatenbank übernommen: {names}", names=", ".join(done)))
    elif not problems:
        lines.append(tr("Die frühere eigene Nukliddatenbank enthielt nur Nuklide, die NucDB "
                        "bereits kennt; sie wird nicht mehr benötigt."))
    if differences:
        lines.append(tr("Abweichende Werte für Nuklide, die NucDB kennt (nicht übernommen; "
                        "eigene Werte bei Bedarf als eigenen Eintrag speichern):")
                     + "\n  " + "\n  ".join(differences))
    if problems:
        lines.append(tr("Nicht übernommen:") + "\n  " + "\n  ".join(problems))
    return "\n".join(lines)
