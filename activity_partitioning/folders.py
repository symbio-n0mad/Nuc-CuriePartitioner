"""Der zuletzt benutzte Ordner je Aufgabe (Tabelle speichern, Bild speichern).

Gespeichert wird in der gemeinsamen Einstellungsdatei, damit die Auswahl einen
Neustart übersteht.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .i18n import settings_path


def _read() -> dict:
    """Alle Einstellungen; ``OSError``/``ValueError`` bei einer unlesbaren Datei."""
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("settings.json")
    return data


def start(task: str) -> str:
    """Ordner für den Dialog der Aufgabe ``task``.

    Gibt es den gemerkten Ordner nicht mehr (z. B. USB-Stick abgezogen), ist es
    der nächste vorhandene Elternordner, ohne Eintrag der Benutzerordner.
    """
    try:
        folder = Path(_read()["folders"][task])
    except (OSError, ValueError, KeyError, TypeError):
        return str(Path.home())
    for place in (folder, *folder.parents):
        if place.is_dir() and (place == folder or place != Path(place.anchor)):
            return str(place)
    return str(Path.home())


def remember(task: str, path: str | Path) -> None:
    """Merkt den Ordner der gewählten Datei.

    Eine beschädigte Einstellungsdatei bleibt unangetastet; gelingt das Merken
    nicht, läuft das Programm trotzdem weiter.
    """
    target = settings_path()
    temporary = target.with_name(target.name + ".tmp")
    try:
        data = _read()
        folders = data.get("folders")
        data["folders"] = {**(folders if isinstance(folders, dict) else {}),
                           task: str(Path(path).resolve().parent)}
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, target)
    except (OSError, ValueError):
        return
