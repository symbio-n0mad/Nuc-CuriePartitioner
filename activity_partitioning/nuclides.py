"""Nuklide aus der gemeinsamen Nukliddatenbank NucDB.

Halbwertszeiten und Zerfallswege kommen aus **NucDB** (Paket ``nucdb``,
Spezifikation 1.1): rund 4500 Nuklide aus NUBASE2020/AME2020 mit
Zerfallsdaten aus ENSDF (ohne DDEP-Werte, die nicht verteilt werden dürfen).
Dieses Modul übersetzt NucDB in die einfache Darstellung, mit der der Rechenkern arbeitet
(:class:`Nuclide`), und kapselt das Lesen und Schreiben
(:class:`NuclideDB`).

Jedes Nuklid ist durch seine Halbwertszeit :math:`T_{1/2}` festgelegt; daraus
folgt die Zerfallskonstante

.. math::

    \\lambda = \\frac{\\ln 2}{T_{1/2}}

**Zerfallswege** verwenden immer den *effektiven* Verzweigungsanteil von
NucDB (``effective_branching``): Teilzweige werden nicht doppelt gezählt, und
Zweige in ein Tochter-Isomer (Mo-99 → Tc-99m 0,878 / Tc-99 0,122) sind
bereits aufgeteilt.

**Eigene Nuklide und Werte** gehen ausschließlich in die gemeinsame
Ergänzungsdatenbank von NucDB (``db.user``, „Overlay“).  Sie gilt für alle
Tools, die NucDB benutzen; die zentrale Datenbank bleibt unverändert.

**Welche Datenbank** geladen wird, bestimmt NucDB (Spezifikation 2): ein
ausdrücklich gewählter Ordner (Einstellung „Nukliddatenbank“, siehe
:func:`configured_database_path`), sonst der gemeinsame NucOffice-Ordner,
sonst die mit dem Paket ``nucdb`` gelieferte Momentaufnahme.

Quellennennung (Pflicht, Daten unter CC BY 4.0): :data:`ATTRIBUTION`.
"""

from __future__ import annotations

import dataclasses
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .i18n import N_, decimal_separator, settings_path, tr
from .units import N_A, TIME_UNITS, UnitError, fmt_number, parse_number

try:
    import nucdb as _nucdb
    from nucdb import (
        PRACTICALLY_STABLE_S, IncompatibleSchemaError, NucDB, NuclideNameError,
        OverlayLockedError, UnknownNuclideError,
    )
    from nucdb import names as nucdb_names
    from nucdb import physics as _nucdb_physics
    from nucdb import units as nucdb_units
except ImportError as _exc:                                   # pragma: no cover
    raise ImportError(
        "Das Paket 'nucdb' (Nukliddatenbank NucDB) fehlt. Installieren mit\n"
        "  pip install -e /pfad/zu/nc-database-editor\n"
        "bzw. nach der Veröffentlichung über die Abhängigkeit in pyproject.toml.") from _exc

#: Älteste unterstützte NucDB-Fassung (Molmassen und Atomgewichte gibt es erst
#: ab 1.4, siehe Abhängigkeit in pyproject.toml).
MIN_NUCDB_VERSION = (1, 4, 0)

#: Überschuss der Summe der Verzweigungsanteile über 1, der noch als Rundung
#: gilt.  Wie in NucDB (ab 1.6 ``BRANCHING_SUM_TOLERANCE``): größere Summen
#: würde NucDB beim Lesen kürzen, gespeichert wäre also nicht, was eingegeben
#: wurde.
BRANCHING_SUM_TOLERANCE = 1e-6

#: Zerfallsart eigener Zerfallswege aus der Änderung (ΔZ, ΔA) von der Mutter
#: zur Tochter (Schreibweise von NUBASE/NucDB; "B+" umfasst EC).
_MODE_BY_DELTA = {
    (1, 0): "B-", (2, 0): "2B-", (-1, 0): "B+", (-2, 0): "2B+", (-2, -4): "A",
    (0, -1): "n", (0, -2): "2n", (-1, -1): "p", (-2, -2): "2p", (1, -1): "B-n",
    (1, -2): "B-2n", (-2, -1): "B+p", (-1, -4): "B-A", (-3, -4): "B+A",
}

#: Zerfallsart für Zweige, deren Art sich nicht aus Z und A ablesen lässt
#: (z. B. ein Zweig, der kurzlebige Zwischenglieder überspringt).
GENERIC_DECAY_MODE = "?"

#: Zweige mit kleinerem effektivem Anteil werden in Ketten weggelassen.
MIN_BRANCHING = 1e-6

#: Nuklide mit kürzerer Halbwertszeit erscheinen nicht in Auswahllisten
#: (direkt eingegeben werden können sie trotzdem).
MIN_HALF_LIFE_S = 1.0

#: Gebräuchliche Labornuklide – Vorauswahl in Listen, solange nichts gesucht wird.
FAVORITES = (
    "H-3", "C-11", "C-14", "F-18", "Na-22", "P-32", "P-33", "S-35", "Cl-36", "Ca-45",
    "Cr-51", "Fe-55", "Fe-59", "Co-57", "Co-60", "Ni-63", "Zn-65", "Ge-68", "Ga-68",
    "Sr-82", "Rb-86", "Sr-90", "Y-90", "Zr-95", "Mo-99", "Tc-99m", "In-111", "Sn-113",
    "I-123", "I-125", "I-131", "Cs-137", "Ba-140", "Lu-177", "W-188", "Re-188", "Tl-201",
    "Pb-210", "Ra-223", "Ra-224", "Ac-225", "Ra-226", "Th-228", "Th-232", "U-235",
    "U-238", "Np-237", "Pu-241", "Am-241",
)

#: Quellennennung für „Über …“, Hilfe und Kommandozeile (Pflicht, Wortlaut NUCDB-INTEGRATION 1.4).
ATTRIBUTION = N_("Nukliddaten: NucDB, nach ENSDF (IAEA LiveChart of Nuclides), NUBASE2020, AME2020 und "
                 "ENDF/B-VIII.1 (NNDC).")


class NuclideDBError(ValueError):
    """Die Nukliddatenbank lässt sich nicht öffnen oder nicht beschreiben."""


def _version_tuple(text: str) -> tuple[int, ...]:
    """``"1.7.1"`` → ``(1, 7, 1)``; Zusätze wie ``.dev1`` oder ``rc1`` zählen nicht."""
    numbers = []
    for part in str(text).split("."):
        match = re.match(r"\d+", part)
        if not match:
            break
        numbers.append(int(match.group()))
    return tuple(numbers)


def nucdb_version() -> str:
    """Fassung des geladenen Pakets ``nucdb`` (``"?"``, wenn unbekannt)."""
    return str(getattr(_nucdb, "__version__", "") or "?")


def check_nucdb_version() -> None:
    """Prüft, ob das geladene NucDB neu genug ist (:data:`MIN_NUCDB_VERSION`).

    Neuere Fassungen werden ohne Meldung angenommen.

    Raises:
        NuclideDBError: wenn NucDB älter oder seine Fassung nicht lesbar ist.
    """
    version = _version_tuple(nucdb_version())
    if not version or version < MIN_NUCDB_VERSION:
        raise NuclideDBError(tr(
            "NucDB {version} ist zu alt: der Aktivitäts-Planer braucht mindestens NucDB "
            "{minimum} (Molmassen und Atomgewichte).", version=nucdb_version(),
            minimum=".".join(map(str, MIN_NUCDB_VERSION))))


@dataclass(frozen=True)
class Nuclide:
    """Ein Nuklid (radioaktiv oder stabil), so wie der Rechenkern es braucht.

    Attributes:
        name: Kanonischer Name, z. B. ``"P-32"``, ``"Tc-99m"``.
        half_life: Zahlenwert der Halbwertszeit in der Einheit ``unit``;
            ``math.inf`` kennzeichnet ein stabiles Nuklid.
        unit: Zeiteinheit der Halbwertszeit (``s``, ``min``, ``h``, ``d``, ``a``;
            Jahr = 365,2422 d wie in NucDB).
        note: Zerfallsarten bzw. Freitext.
        decays: Zerfallswege als Paare ``(Tochter, effektiver Anteil)``.
        user: ``True`` für einen eigenen Eintrag aus der Ergänzungsdatenbank.
        source: Quelle der Halbwertszeit (z. B. ``"NUBASE2020"``).
        molar_mass: Molmasse des reinen Nuklids in g/mol (aus der Atommasse
            in NucDB, AME2020 bzw. NUBASE2020); ``None``, wenn unbekannt
            (meist bei eigenen Nukliden).
        molar_mass_source: Quelle der Molmasse (z. B. ``"AME2020"``).
    """

    name: str
    half_life: float
    unit: str = "d"
    note: str = ""
    decays: tuple[tuple[str, float], ...] = ()
    user: bool = False
    source: str = ""
    molar_mass: float | None = None
    molar_mass_source: str = ""

    def __post_init__(self) -> None:
        if not self.half_life > 0:
            raise ValueError(tr("Halbwertszeit von {name} muss positiv sein.", name=self.name))
        if self.unit not in TIME_UNITS:
            raise UnitError(tr("Unbekannte Zeiteinheit '{unit}' bei {name}.", unit=self.unit,
                               name=self.name))
        if self.stable and self.decays:
            raise ValueError(tr("{name} ist stabil und kann keine Zerfallswege haben.",
                                name=self.name))
        total = 0.0
        for daughter, fraction in self.decays:
            if not 0 < fraction <= 1:
                raise ValueError(tr("Verzweigungsanteil {name} → {daughter} muss zwischen 0 und 1 "
                                    "liegen.", name=self.name, daughter=daughter))
            total += fraction
        if total > 1 + 1e-3:
            raise ValueError(tr("Die Verzweigungsanteile von {name} ergeben mehr als 1.",
                                name=self.name))
        if self.molar_mass is not None and not self.molar_mass > 0:
            raise ValueError(tr("Die Molmasse von {name} muss positiv sein.", name=self.name))

    @property
    def stable(self) -> bool:
        """``True`` für stabile Nuklide (unendliche Halbwertszeit)."""
        return math.isinf(self.half_life)

    @property
    def half_life_s(self) -> float:
        """Halbwertszeit :math:`T_{1/2}` in Sekunden (``inf`` für stabile Nuklide)."""
        return self.half_life * TIME_UNITS[self.unit]

    @property
    def decay_constant(self) -> float:
        """Zerfallskonstante :math:`\\lambda = \\ln 2 / T_{1/2}` in 1/s (0 für stabile Nuklide)."""
        return 0.0 if self.stable else math.log(2.0) / self.half_life_s

    @property
    def max_specific_activity(self) -> float:
        """Spezifische Aktivität des trägerfreien Nuklids in Bq/mol.

        .. math:: a_\\mathrm{max} = \\lambda \\, N_\\mathrm{A}
        """
        return self.decay_constant * N_A

    @property
    def mass_number(self) -> int | None:
        """Massenzahl A aus dem Namen (``"Tc-99m"`` → 99), ``None``, wenn nicht lesbar."""
        match = re.search(r"-(\d+)", self.name)
        return int(match.group(1)) if match else None

    @classmethod
    def stable_nuclide(cls, name: str, note: str = "", user: bool = False,
                       molar_mass: float | None = None,
                       molar_mass_source: str = "") -> "Nuclide":
        """Erzeugt ein stabiles Nuklid (Endprodukt einer Zerfallskette)."""
        return cls(name, math.inf, "a", note, (), user, "", molar_mass, molar_mass_source)

    @classmethod
    def from_decay_constant(cls, name: str, lam_per_s: float, note: str = "") -> "Nuclide":
        """Erzeugt ein Nuklid aus einer Zerfallskonstante in 1/s."""
        return cls(name, math.log(2.0) / lam_per_s, "s", note)


def canonical_name(name: str) -> str:
    """Kanonischer Name nach NucDB (``p32``, ``32P``, ``P 32`` → ``P-32``).

    Unlesbare Eingaben werden unverändert (ohne Leerzeichen am Rand)
    zurückgegeben; die Datenbank meldet dann „unbekannt“.
    """
    try:
        return nucdb_names.normalize(name)
    except (NuclideNameError, ValueError):
        return str(name).strip()


def parse_decays(text: str) -> tuple[tuple[str, float], ...]:
    """Liest Zerfallswege aus Text, z. B. ``"Tc-99m: 0,8773; Tc-99: 0,1227"``.

    Ohne Anteil (``"Y-90"``) wird 1 angenommen; Prozentangaben (``"87,73 %"``)
    sind erlaubt.
    """
    decays = []
    for part in re.split(r"[;\n]", text):
        if not part.strip():
            continue
        daughter, sep, fraction = part.partition(":")
        value = 1.0
        if sep and fraction.strip():
            fraction = fraction.strip()
            value = parse_number(fraction.rstrip("% ")) / (100.0 if fraction.endswith("%") else 1.0)
            value = float(f"{value:.12g}")          # Rundungsreste der Prozent-Umrechnung
        decays.append((canonical_name(daughter), value))
    return tuple(decays)


def _same_decays(a, b, rel_tol: float = 1e-5) -> bool:
    """Gleiche Zerfallswege (Reihenfolge egal, Anteile mit Toleranz wegen Rundung)?

    Verglichen werden die Zweige als Ganzes, nicht je Tochter: NucDB kennt
    mehrere Zweige zur selben Tochter (Nb-91 → Zr-91 über EC und β⁺).
    """
    left = sorted((str(d), float(f)) for d, f in a)
    right = sorted((str(d), float(f)) for d, f in b)
    return len(left) == len(right) and all(
        dl == dr and math.isclose(fl, fr, rel_tol=rel_tol, abs_tol=1e-9)
        for (dl, fl), (dr, fr) in zip(left, right))


def decay_mode(parent: str, daughter: str) -> str:
    """Zerfallsart eines eigenen Zweigs, abgeleitet aus Z und A von Mutter und Tochter.

    NucDB braucht für jeden Zweig eine Zerfallsart: Zweige ohne Art hält es
    für Teilzweige voneinander und zieht ihre Anteile ab.  Beispiele:
    Mo-99 → Tc-99m ``"B-"``, Ra-226 → Rn-222 ``"A"``, Tc-99m → Tc-99 ``"IT"``;
    sonst :data:`GENERIC_DECAY_MODE`.
    """
    p, d = nucdb_names.parse(parent), nucdb_names.parse(daughter)
    delta = (d.z - p.z, d.a - p.a)
    if delta == (0, 0):
        return "IT"
    return _MODE_BY_DELTA.get(delta, GENERIC_DECAY_MODE)


def format_decays(decays: tuple[tuple[str, float], ...]) -> str:
    """Gegenstück zu :func:`parse_decays`."""
    sep = decimal_separator()
    return "; ".join(d if f == 1 else f"{d}: {f:.6g}".replace(".", sep) for d, f in decays)


# --------------------------------------------------------------------------
# Einstellung "Nukliddatenbank"
# --------------------------------------------------------------------------

def _settings() -> dict:
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_settings(data: dict) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)


def configured_database_path() -> Path | None:
    """Gewählter Datenbankordner aus den Einstellungen (``None`` = automatisch)."""
    value = _settings().get("nucdb_path")
    return Path(value) if value else None


def set_database_path(path: str | Path | None) -> None:
    """Speichert die Einstellung „Nukliddatenbank“ (``None`` = automatisch)."""
    data = _settings()
    if path:
        data["nucdb_path"] = str(Path(path))
    else:
        data.pop("nucdb_path", None)
    _write_settings(data)


def open_nucdb(path: str | Path | None = None, *, overlay=True, use_setting: bool = True) -> NucDB:
    """Öffnet NucDB mit verständlicher Fehlermeldung.

    Args:
        path: Datenbankordner; ``None`` = Einstellung bzw. automatischer
            Fundort (Spezifikation 2).
        overlay: wie bei ``NucDB`` (``False`` = ohne Ergänzungsdatenbank,
            oder ein eigener Ordner, z. B. in Tests).
        use_setting: ``False`` = die Einstellung übergehen (Rückfall, wenn
            der eingestellte Ordner nicht geht).

    Raises:
        NuclideDBError: wenn die Datenbank fehlt oder nicht kompatibel ist
            oder NucDB zu alt ist (:func:`check_nucdb_version`).
    """
    check_nucdb_version()
    target = path if path is not None else (configured_database_path() if use_setting else None)
    try:
        return NucDB(target, overlay=overlay)
    except IncompatibleSchemaError as exc:
        raise NuclideDBError(tr("Die Nukliddatenbank ist mit diesem Programm nicht kompatibel: "
                                "{error}", error=exc)) from None
    except (OSError, ValueError) as exc:
        raise NuclideDBError(tr("Die Nukliddatenbank {path} lässt sich nicht öffnen: {error}",
                                path=target or "", error=exc)) from None


# --------------------------------------------------------------------------
# Datenbank
# --------------------------------------------------------------------------

class NuclideDB:
    """Zugriff auf NucDB in der Form, die der Rechenkern braucht.

    Eine Instanz pro Programmlauf genügt; die Daten werden beim ersten
    Zugriff geladen und zwischengespeichert.

    Args:
        path: Datenbankordner (``None`` = Einstellung bzw. automatisch).
        overlay: Ergänzungsdatenbank verwenden (``True``), nicht verwenden
            (``False``) oder ein bestimmter Ordner (Tests!).
        nucdb: Bereits geöffnetes ``NucDB``-Objekt (statt ``path``/``overlay``).
    """

    def __init__(self, path: str | Path | None = None, *, overlay=True,
                 nucdb: NucDB | None = None) -> None:
        self.db = nucdb if nucdb is not None else open_nucdb(path, overlay=overlay)
        self._cache: dict[str, Nuclide] = {}
        self._names: list[str] | None = None
        self._half_lives: dict[str, float] = {}

    # --- Auskunft ---------------------------------------------------------

    @property
    def path(self) -> Path:
        """Ordner der geladenen Datenbank."""
        return self.db.location

    @property
    def data_version(self) -> str:
        """Datenstand der geladenen Datenbank, z. B. ``"2026.11.3"``."""
        return str(self.db.data_version or "?")

    @property
    def overlay_path(self) -> Path | None:
        """Ordner der Ergänzungsdatenbank (``None``, wenn abgeschaltet)."""
        return getattr(self.db, "overlay_location", None)

    def describe(self) -> list[str]:
        """Welche Datenbank geladen ist, mit Quellennennung (für „Über …“ und CLI)."""
        lines = [tr("Nukliddatenbank: {path}", path=self.path),
                 tr("Datenstand: {version} (NucDB-Schema {schema})", version=self.data_version,
                    schema=self.db.schema_version)]
        if self.overlay_path is not None:
            lines.append(tr("Eigene Einträge: {path}", path=self.overlay_path))
        lines.append(tr(ATTRIBUTION))
        return lines

    # --- Lesen ------------------------------------------------------------

    def __contains__(self, name: str) -> bool:
        try:
            return self.db.has_nuclide(canonical_name(name))
        except (NuclideNameError, ValueError):
            return False

    def get(self, name: str) -> Nuclide:
        """Nuklid mit Halbwertszeit und Zerfallswegen; Schreibweise tolerant.

        Raises:
            KeyError: wenn das Nuklid nicht in der Datenbank steht oder keine
                Halbwertszeit hat.
        """
        key = canonical_name(name)
        if key in self._cache:
            return self._cache[key]
        try:
            n = self.db.nuclide(key)
        except (UnknownNuclideError, NuclideNameError, ValueError):
            raise KeyError(tr("Nuklid '{name}' ist nicht in der Nukliddatenbank ({path}).",
                              name=name, path=self.path)) from None
        nuclide = self._convert(n)
        self._cache[n.name] = nuclide
        return nuclide

    def _convert(self, n) -> Nuclide:
        """NucDB-Nuklid → :class:`Nuclide` (INTEGRATION 3.2, Punkt 1)."""
        if n.stable:
            molar_mass, molar_mass_source = self._molar_mass(n)
            return Nuclide.stable_nuclide(n.name, user=bool(n.user), molar_mass=molar_mass,
                                          molar_mass_source=molar_mass_source)
        if not n.half_life_s or n.half_life_s <= 0:
            raise KeyError(tr("Für {name} ist keine Halbwertszeit bekannt.", name=n.name))
        unit = nucdb_units.auto_time_unit(n.half_life_s)
        if unit not in TIME_UNITS:                   # z. B. ms, µs
            unit = "s"
        modes = self.db.decay_modes(n.name)
        decays = tuple((m.daughter, float(m.effective_branching)) for m in modes
                       if not m.informational and m.daughter and m.effective_branching)
        if n.user:
            # eigenes Nuklid: die eigene Notiz (die Zerfallsarten sind abgeleitet)
            note = str((getattr(n, "fields", None) or {}).get("note") or "")
        else:
            note = ", ".join(sorted({m.mode for m in modes if m.mode}))
        try:
            source = n.preferred("half_life_s").source or ""
        except (KeyError, AttributeError, TypeError):
            source = ""
        return Nuclide(n.name, n.half_life_s / TIME_UNITS[unit], unit, note, decays,
                       bool(n.user), source, *self._molar_mass(n))

    @staticmethod
    def _molar_mass(n) -> tuple[float | None, str]:
        """Molmasse eines NucDB-Nuklids mit Quelle (NUCDB-INTEGRATION 3.2, Punkt 7)."""
        try:
            value = n.molar_mass()
        except ValueError:
            return None, ""
        if value is None:
            return None, ""
        source = ""
        for quantity in ("mass_u", "mass_excess_kev"):
            preferred = n.preferred(quantity)
            if preferred is not None:
                source = preferred.source or ""
                break
        return float(value), source

    def element_molar_mass(self, symbol: str) -> float | None:
        """Molmasse eines Elements in natürlicher Zusammensetzung (CIAAW) in g/mol.

        ``None`` für Elemente ohne Standardatomgewicht (Tc, Pm, Po … ) und
        bei unbekanntem Symbol.
        """
        try:
            value = self.db.element(symbol).molar_mass()
        except (KeyError, ValueError, AttributeError):
            return None
        return float(value) if value else None

    def molar_mass_for(self, name: str, carrier_free: bool = True) -> tuple[float | None, str]:
        """Voreingestellte Molmasse für Massenangaben, mit Beschreibung der Herkunft.

        * trägerfrei: die Molmasse des Nuklids (Atommasse aus NucDB);
        * geträgert: die Molmasse des Elements in natürlicher Zusammensetzung
          (Standardatomgewicht, CIAAW), falls es eines gibt, sonst die des
          Nuklids.  Für eine Verbindung als Träger (z. B. Na₂HPO₄) muss die
          Molmasse von Hand eingegeben werden.
        * Fehlt die Atommasse (eigene Nuklide), gilt die Massenzahl als
          Näherung (Fehler meist < 0,1 %) – das steht dann in der Beschreibung.

        Returns:
            ``(Molmasse in g/mol, Beschreibung)``; ``(None, "")``, wenn das
            Nuklid unbekannt ist.
        """
        try:
            nuclide = self.get(name)
        except KeyError:
            return None, ""
        if not carrier_free:
            symbol = nuclide.name.split("-")[0]
            element = self.element_molar_mass(symbol)
            if element is not None:
                return element, tr("Element {symbol}, Standardatomgewicht (CIAAW)",
                                   symbol=symbol)
        if nuclide.molar_mass is not None:
            source = f", {nuclide.molar_mass_source}" if nuclide.molar_mass_source else ""
            return nuclide.molar_mass, tr("Atommasse {name} (NucDB{source})",
                                          name=nuclide.name, source=source)
        if nuclide.mass_number:
            return float(nuclide.mass_number), tr("Näherung: Massenzahl von {name}",
                                                  name=nuclide.name)
        return None, ""

    def names(self) -> list[str]:
        """Radioaktive Nuklide mit T½ ≥ :data:`MIN_HALF_LIFE_S`, sortiert nach Z, A, Isomer."""
        if self._names is None:
            self._half_lives = {n.name: n.half_life_s for n in self.db.nuclides(stable=False)
                                if n.half_life_s and n.half_life_s >= MIN_HALF_LIFE_S}
            self._names = list(self._half_lives)
        return list(self._names)

    def chain_heads(self) -> list[str]:
        """Mögliche Mutternuklide einer Kette (alle radioaktiven aus :meth:`names`)."""
        return self.names()

    def favorites(self) -> list[str]:
        """Gebräuchliche Labornuklide (:data:`FAVORITES`), soweit vorhanden."""
        return [n for n in FAVORITES if n in self]

    def search(self, text: str, limit: int = 200) -> list[str]:
        """Nuklide zu einem Suchtext, für Auswahllisten.

        Leerer Text → :meth:`favorites`.  Sonst zuerst ein exakter Treffer
        (``32p`` → ``P-32``), dann alle Namen, die den Text enthalten
        (Element ``Tc`` → alle Tc-Isotope): gebräuchliche Labornuklide zuerst,
        danach nach fallender Halbwertszeit; höchstens ``limit``.
        """
        text = text.strip()
        if not text:
            return self.favorites()
        exact = canonical_name(text)
        needle = text.lower().replace(" ", "")
        symbol_only = needle.isalpha()
        hits = [name for name in self.names()
                if (name.lower().split("-")[0] == needle if symbol_only
                    else needle in name.lower())]
        favorites = set(FAVORITES)
        hits.sort(key=lambda n: (n not in favorites, -self._half_lives.get(n, 0.0)))
        result = ([exact] if exact in self else []) + [n for n in hits if n != exact]
        return result[:limit]

    def all(self, include_stable: bool = False) -> list[Nuclide]:
        """Alle Nuklide aus :meth:`names` (aufwendig – lieber :meth:`search` benutzen)."""
        result = [self.get(n) for n in self.names()]
        if include_stable:
            result += [self.get(n.name) for n in self.db.nuclides(stable=True)]
        return result

    def chain_data(self, head: str):
        """Glieder einer Zerfallskette aus ``db.chain`` (INTEGRATION 3.2, Punkt 2).

        Returns:
            ``(Glieder, {Name: Nuclide}, fehlende Töchter, offene Enden)``;
            die Glieder in Reihenfolge Mutter vor Tochter, die Zerfallswege
            jedes Glieds beschränkt auf die Zweige der Kette
            (effektiver Anteil ≥ :data:`MIN_BRANCHING`).
        """
        root = self.get(head).name
        try:
            chain = self.db.chain(root, min_branching=MIN_BRANCHING, include_unknown=False,
                                  stable_above_s=PRACTICALLY_STABLE_S)
        except (UnknownNuclideError, NuclideNameError, ValueError) as exc:
            raise KeyError(str(exc)) from None
        # Praktisch stabile Nuklide (T½ ≥ 10¹⁵ a, z. B. Bi-209) beenden die
        # Kette wie stabile Endprodukte (NUCDB-INTEGRATION 3.2, Punkt 2).
        practically_stable = set(getattr(chain, "practically_stable", ()) or ())
        members = list(chain.nuclides)
        edges: dict[str, list[tuple[str, float]]] = {m: [] for m in members}
        for edge in chain.edges:
            if edge.informational or not edge.daughter or edge.daughter not in edges:
                continue
            if edge.effective_branching and edge.effective_branching >= MIN_BRANCHING:
                edges[edge.parent].append((edge.daughter, float(edge.effective_branching)))
        nuclides = {}
        for name in members:
            base = self.get(name)
            if name in practically_stable and name != root:
                nuclides[name] = Nuclide.stable_nuclide(
                    name, tr("praktisch stabil (T½ = {duration})",
                             duration=f"{fmt_number(base.half_life_s / TIME_UNITS['a'], 3)} a"),
                    base.user, base.molar_mass, base.molar_mass_source)
                continue
            nuclides[name] = base if base.stable else dataclasses.replace(
                base, decays=tuple(edges[name]))
        return members, nuclides, tuple(chain.unknown), tuple(chain.open_ends)

    # --- Ergänzungsdatenbank (gemeinsam für alle Tools) -----------------

    @property
    def can_write(self) -> bool:
        """``True``, wenn eine Ergänzungsdatenbank zum Schreiben verfügbar ist."""
        return getattr(self.db, "user", None) is not None

    def is_central(self, name: str) -> bool:
        """Steht das Nuklid in der zentralen Datenbank (nicht nur als eigener Eintrag)?"""
        key = canonical_name(name)
        return key in self and not self.db.nuclide(key).user

    def has_user_entry(self, name: str) -> bool:
        """Gibt es zu diesem Nuklid einen eigenen Eintrag (Nuklid, Wert oder Zerfallswege)?"""
        if not self.can_write:
            return False
        key = canonical_name(name)
        return key in self.db.user.nuclide_names() or self._has_own_decays(key)

    def _has_own_decays(self, key: str) -> bool:
        check = getattr(self.db.user, "has_own_decays", None)
        return bool(check and check(key))

    def user_entries(self) -> list[str]:
        """Namen aller eigenen Einträge in der Ergänzungsdatenbank."""
        if not self.can_write:
            return []
        names = set(self.db.user.nuclide_names())
        decays = getattr(self.db.user, "decays", None)
        if decays is not None:
            names |= {str(r.get("parent")) for r in decays() if r.get("parent")}
        return sorted(names, key=nucdb_names.sort_key)

    def plan_user_entry(self, name: str, *, half_life: str | float | None, decays=(),
                        stable: bool = False, note: str | None = None,
                        molar_mass: float | None = None) -> list[str]:
        """Beschreibt, was :meth:`save_user_nuclide` schreiben würde (für die Rückfrage).

        Raises:
            NuclideDBError: bei ungültigen Angaben oder wenn sich nichts ändert.
        """
        changes, _expected = self._user_changes(name, half_life, tuple(decays), stable, note,
                                                molar_mass)
        return [text for text, _ in changes if text]

    @staticmethod
    def _half_life_s(half_life) -> float:
        """Halbwertszeit (Zahl in s oder Text mit Einheit, auch ``1/s``) in Sekunden, geprüft."""
        try:
            seconds = float(half_life) if isinstance(half_life, (int, float)) else \
                nucdb_units.parse_quantity(str(half_life), "half_life").value
        except (nucdb_units.UnitError, ValueError, TypeError) as exc:
            raise NuclideDBError(str(exc)) from None
        if not (math.isfinite(seconds) and seconds > 0):
            raise NuclideDBError(tr("Die Halbwertszeit muss positiv und endlich sein."))
        return seconds

    def _checked_decays(self, key: str, decays) -> tuple[tuple[str, float, str], ...]:
        """Prüft eigene Zerfallswege vollständig, bevor etwas geschrieben wird.

        Returns:
            ``(Tochter, Anteil, Zerfallsart)`` je Zweig, so wie NucDB sie
            braucht (Zerfallsart aus :func:`decay_mode`).
        """
        branches = []
        total = 0.0
        for daughter, fraction in decays:
            child = canonical_name(daughter)
            try:
                nucdb_names.parse(child)
            except (NuclideNameError, ValueError):
                raise NuclideDBError(tr("'{name}' ist kein gültiger Nuklidname (z. B. P-32, "
                                        "Tc-99m).", name=daughter)) from None
            if child == key:
                raise NuclideDBError(tr("{name} kann nicht in sich selbst zerfallen.", name=key))
            if child not in self:
                raise NuclideDBError(tr("Die Tochter {daughter} steht nicht in der "
                                        "Nukliddatenbank – bitte zuerst anlegen (stabile "
                                        "Endprodukte als „stabil“).", daughter=child))
            try:
                value = float(fraction)
            except (TypeError, ValueError):
                value = math.nan
            if not 0 < value <= 1:                     # auch NaN
                raise NuclideDBError(tr("Verzweigungsanteil {name} → {daughter} muss zwischen "
                                        "0 und 1 liegen.", name=key, daughter=child))
            total += value
            branches.append((child, value, decay_mode(key, child)))
        if total > 1 + BRANCHING_SUM_TOLERANCE:
            raise NuclideDBError(tr("Die Verzweigungsanteile von {name} ergeben zusammen {total}, "
                                    "also mehr als 1.", name=key, total=fmt_number(total, 6)))
        return tuple(branches)

    def _user_changes(self, name, half_life, decays, stable, note, molar_mass):
        """Änderungen für die Ergänzungsdatenbank, vollständig geprüft.

        Alles, was sich vorab prüfen lässt (Namen, Töchter, Anteile und ihre
        Summe, Halbwertszeit, Molmasse), wird hier geprüft – geschrieben wird
        erst danach, damit ein Fehler keinen halben Eintrag hinterlässt.

        Returns:
            ``(Änderungen, erwartete Zerfallswege)``: die Änderungen als
            ``(Beschreibung, Aktion)`` (Beschreibung ``None`` = unverändert
            übernommener Wert, nicht erwähnenswert); die erwarteten
            Zerfallswege ``(Tochter, Anteil)`` zum Nachprüfen nach dem
            Schreiben, ``None``, wenn sie sich nicht ändern.
        """
        if not self.can_write:
            raise NuclideDBError(tr("Die Ergänzungsdatenbank ist abgeschaltet."))
        key = canonical_name(name)
        try:
            nucdb_names.parse(key)
        except (NuclideNameError, ValueError):
            raise NuclideDBError(tr("'{name}' ist kein gültiger Nuklidname (z. B. P-32, Tc-99m).",
                                    name=name)) from None
        user = self.db.user
        comment = "ActivityPartitioner"
        if molar_mass is not None:
            molar_mass = float(molar_mass)
            if not (math.isfinite(molar_mass) and molar_mass > 0):
                raise NuclideDBError(tr("Die Molmasse von {name} muss positiv sein.", name=key))
        mass_u = None if molar_mass is None else \
            molar_mass / _nucdb_physics.MOLAR_MASS_CONSTANT_G
        changes = []
        if not self.is_central(key):
            if stable and decays:
                raise NuclideDBError(tr("{name} ist stabil und kann keine Zerfallswege haben.",
                                        name=key))
            if not stable:
                if half_life in (None, ""):
                    raise NuclideDBError(tr("Bitte die Halbwertszeit angeben (oder „stabil“ "
                                            "wählen)."))
                self._half_life_s(half_life)
            branches = () if stable else self._checked_decays(key, decays)
            expected = tuple((d, f) for d, f, _mode in branches)
            text = (tr("eigenes stabiles Nuklid {name}", name=key) if stable else
                    tr("eigenes Nuklid {name}, T½ = {half}, Töchter: {decays}", name=key,
                       half=half_life, decays=format_decays(expected) or "–"))
            changes.append((text, lambda: user.add_nuclide(
                key, half_life=None if stable else half_life, stable=stable,
                decays=list(branches), note=note or None, comment=comment)))
            if mass_u is None and key in user.nuclide_names():
                # add_nuclide ersetzt den ganzen Eintrag: eine schon gespeicherte
                # eigene Molmasse bleibt erhalten, wenn keine neue angegeben ist.
                kept = self.db.nuclide(key).preferred("mass_u")
                if kept is not None and kept.value is not None:
                    changes.append((None, lambda: user.add_value(
                        key, "mass_u", float(kept.value), comment=comment, replace=True)))
            if mass_u is not None:
                changes.append((tr("Molmasse {name}: {value} g/mol", name=key,
                                   value=fmt_number(molar_mass, 8)),
                                lambda: user.add_value(key, "mass_u", mass_u, comment=comment,
                                                       replace=True)))
            return changes, expected
        # Zentrales Nuklid: nur Abweichungen von den geltenden Werten speichern.
        current = self.get(key)
        if stable and not current.stable:
            raise NuclideDBError(tr("{name} steht in der zentralen Datenbank und lässt sich nicht "
                                    "als stabil eintragen.", name=key))
        expected = None
        if current.stable:
            if decays:
                raise NuclideDBError(tr("{name} ist stabil und kann keine Zerfallswege haben.",
                                        name=key))
            if not stable and half_life not in (None, ""):
                raise NuclideDBError(tr("{name} ist in der zentralen Datenbank stabil; eine eigene "
                                        "Halbwertszeit ist nicht möglich.", name=key))
        elif half_life not in (None, ""):
            seconds = self._half_life_s(half_life)
            if not math.isclose(seconds, current.half_life_s, rel_tol=1e-7):
                changes.append((tr("eigene Halbwertszeit {half} für {name} (übersteuert den Wert "
                                   "der zentralen Datenbank)", half=half_life, name=key),
                                lambda: user.add_value(key, "half_life_s", half_life,
                                                       comment=comment, replace=True)))
        # Ohne Töchterangabe bleiben die Zerfallswege, wie sie sind (ein zentrales
        # Nuklid lässt sich nicht stabil machen, s. o.).
        if decays:
            branches = self._checked_decays(key, decays)
            wanted = tuple((d, f) for d, f, _mode in branches)
            if not _same_decays(wanted, current.decays):
                expected = wanted
                changes.append((tr("eigene Zerfallswege für {name}: {decays} (ersetzen alle "
                                   "Zweige der zentralen Datenbank)", name=key,
                                   decays=format_decays(wanted)),
                                lambda: user.set_decays(key, list(branches), comment=comment)))
        if molar_mass is not None and (current.molar_mass is None or not math.isclose(
                molar_mass, current.molar_mass, rel_tol=1e-9)):
            changes.append((tr("Molmasse {name}: {value} g/mol", name=key,
                               value=fmt_number(molar_mass, 8)),
                            lambda: user.add_value(key, "mass_u", mass_u, comment=comment,
                                                   replace=True)))
        if not changes:
            raise NuclideDBError(tr("Keine Änderung gegenüber den geltenden Werten von {name}.",
                                    name=key))
        return changes, expected

    def save_user_nuclide(self, name: str, *, half_life: str | float | None,
                          decays=(), stable: bool = False, note: str | None = None,
                          molar_mass: float | None = None) -> str:
        """Schreibt ein eigenes Nuklid bzw. eigene Werte ins Overlay.

        * Steht das Nuklid in der zentralen Datenbank, werden nur Abweichungen
          von den geltenden Werten gespeichert: eine eigene Halbwertszeit,
          eigene Zerfallswege (ersetzen alle zentralen Zweige) und eine eigene
          Molmasse.
        * Sonst wird ein eigenes Nuklid samt Zerfallswegen (und optional
          Molmasse) angelegt bzw. ersetzt.  Alle Töchter müssen schon in der
          Datenbank stehen.  Ohne neue Molmasse bleibt eine schon gespeicherte
          eigene erhalten.

        Alle Angaben werden geprüft, bevor etwas geschrieben wird.  Die
        Zerfallswege sind *effektive* Anteile (wie :attr:`Nuclide.decays`);
        jeder Zweig bekommt seine Zerfallsart (:func:`decay_mode`).  Nach dem
        Schreiben wird nachgeprüft, dass NucDB genau diese Anteile liefert;
        sonst werden die Zerfallswege zurückgenommen (ein neues eigenes
        Nuklid ganz) und es gibt einen Fehler.

        Args:
            half_life: Halbwertszeit in s oder Text mit Einheit (``"65,94 h"``);
                auch eine Zerfallskonstante ist erlaubt (``"2.9e-6 1/s"``).
            decays: Zerfallswege ``(Tochter, effektiver Anteil)``; Summe
                höchstens 1.
            molar_mass: Molmasse in g/mol (gespeichert als Atommasse ``mass_u``).

        Returns:
            Den kanonischen Namen.

        Raises:
            NuclideDBError: bei abgeschalteter, gesperrter oder nicht
                beschreibbarer Ergänzungsdatenbank, ungültigen Angaben oder
                wenn sich nichts ändert.
        """
        key = canonical_name(name)
        changes, expected = self._user_changes(name, half_life, tuple(decays), stable, note,
                                               molar_mass)
        user = self.db.user
        try:
            had_entry = key in user.nuclide_names()
            old_decays = [dict(r) for r in user.decays(key)]
            for _text, action in changes:
                action()
            self.reload()
            if expected is not None:
                stored = self.get(key).decays
                if not _same_decays(stored, expected):
                    self._restore_decays(key, had_entry, old_decays)
                    raise NuclideDBError(tr(
                        "NucDB liest die Zerfallswege von {name} anders, als sie eingegeben "
                        "wurden ({stored} statt {decays}). Die Zerfallswege wurden deshalb "
                        "nicht gespeichert.", name=key, stored=format_decays(stored) or "–",
                        decays=format_decays(expected) or "–"))
        except OverlayLockedError:
            raise NuclideDBError(tr("Die Ergänzungsdatenbank wird gerade von einem anderen "
                                    "Programm beschrieben – bitte gleich noch einmal "
                                    "versuchen.")) from None
        except NuclideDBError:
            raise
        except OSError as exc:
            raise NuclideDBError(tr("Die Ergänzungsdatenbank {path} lässt sich nicht "
                                    "beschreiben: {error}", path=self.overlay_path,
                                    error=exc)) from None
        except (nucdb_units.UnitError, ValueError) as exc:
            raise NuclideDBError(str(exc)) from None
        finally:
            self.reload()
        return key

    def _restore_decays(self, key: str, had_entry: bool, old_decays: list[dict]) -> None:
        """Nimmt eigene Zerfallswege zurück (nach einer missglückten Nachprüfung)."""
        user = self.db.user
        comment = "ActivityPartitioner"
        self.reload()
        if not had_entry and key in user.nuclide_names() and not self.is_central(key):
            user.remove_nuclide(key, comment=comment)        # neu angelegt: ganz zurück
        elif old_decays:
            user.set_decays(key, [(r.get("daughter"), r.get("branching"), r.get("mode"),
                                   r.get("branching_unc")) for r in old_decays],
                            comment=comment)
        elif user.decays(key):
            user.remove_decays(key, comment=comment)

    def remove_user_entry(self, name: str) -> None:
        """Entfernt den eigenen Eintrag (eigenes Nuklid, eigene Werte und Zerfallswege)."""
        if not self.can_write:
            raise NuclideDBError(tr("Die Ergänzungsdatenbank ist abgeschaltet."))
        key = canonical_name(name)
        if not self.has_user_entry(key):
            raise NuclideDBError(tr("Für {name} gibt es keinen eigenen Eintrag.", name=key))
        try:
            if key in self.db.user.nuclide_names():
                self.db.user.remove_nuclide(key, comment="ActivityPartitioner")
            if self._has_own_decays(key):
                self.db.user.remove_decays(key, comment="ActivityPartitioner")
        except OverlayLockedError:
            raise NuclideDBError(tr("Die Ergänzungsdatenbank wird gerade von einem anderen "
                                    "Programm beschrieben – bitte gleich noch einmal "
                                    "versuchen.")) from None
        except OSError as exc:
            raise NuclideDBError(tr("Die Ergänzungsdatenbank {path} lässt sich nicht "
                                    "beschreiben: {error}", path=self.overlay_path,
                                    error=exc)) from None
        except ValueError as exc:
            raise NuclideDBError(str(exc)) from None
        finally:
            self.reload()

    # --- Neu laden ----------------------------------------------------------

    def reload(self) -> None:
        """Lädt die Datenbank neu und leert die Zwischenspeicher."""
        self.db.reload()
        self._cache.clear()
        self._names = None
        self._half_lives = {}

    def reload_if_changed(self) -> bool:
        """Übernimmt Änderungen anderer Programme am Overlay; ``True``, wenn neu geladen."""
        if self.db.reload_if_changed():
            self._cache.clear()
            self._names = None
            return True
        return False


def is_frozen() -> bool:
    """``True`` in der gebauten Fassung (PyInstaller: .exe bzw. AppImage)."""
    return bool(getattr(sys, "frozen", False))


_shared: NuclideDB | None = None


def shared_database() -> NuclideDB:
    """Die Nukliddatenbank dieses Programmlaufs (einmal geöffnet, dann weitergereicht)."""
    global _shared
    if _shared is None:
        _shared = NuclideDB()
    return _shared


def reset_shared_database() -> None:
    """Vergisst die geöffnete Datenbank (nach einem Wechsel der Einstellung, in Tests)."""
    global _shared
    _shared = None
