"""Zeitpunkte: Eingabe als Datum/Uhrzeit oder Zeitspanne, regelmäßige Serien.

Der Rechenkern kennt nur Sekunden relativ zum Referenzzeitpunkt.  Dieses
Modul übersetzt Benutzereingaben dorthin und wieder zurück:

* **relative Angaben** – ``"0"``, ``"14 d"``, ``"1 d 12 h"``, ``"-3 d"``
* **absolute Angaben** – ``"2026-11-24"``, ``"2026-11-24 09:30"``,
  ``"24.11.2026"``, ``"24.11.2026 09:30"`` (benötigen ein Referenzdatum)

Kalenderzeitpunkte sind lokale Uhrzeiten (ohne Zeitzonenangabe).  Für den
Zerfall zählt die tatsächlich verstrichene Zeit: Zwischen zwei Uhrzeiten über
eine Sommer-/Winterzeitumstellung liegt eine Stunde weniger bzw. mehr, als die
Uhr anzeigt (:func:`elapsed_seconds`, :func:`shift_datetime`).  Maßgeblich ist
die Zeitzone des Rechners.
"""

from __future__ import annotations

from .i18n import date_format, tr

from datetime import datetime, timedelta

from .units import UnitError, format_duration, looks_like_duration, parse_duration, parse_number

#: Akzeptierte Datumsformate (ISO und deutsch, jeweils mit optionaler Uhrzeit).
DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d",
    "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y",
    "%d.%m.%y %H:%M", "%d.%m.%y",
)

def _aware(moment: datetime) -> datetime | None:
    """Lokale Uhrzeit -> Zeitpunkt mit Zeitzone (``None``, wenn das System ihn nicht kennt)."""
    try:
        return moment.astimezone()
    except (OverflowError, ValueError, OSError):    # z. B. Windows vor 1970
        return None


def elapsed_seconds(start: datetime, end: datetime) -> float:
    """Tatsächlich verstrichene Sekunden zwischen zwei lokalen Uhrzeiten.

    Berücksichtigt Sommer-/Winterzeit der lokalen Zeitzone: vom 28.03.2026
    12:00 bis 29.03.2026 12:00 vergehen in Deutschland 23 h.  Kann das System
    einen der Zeitpunkte keiner Zeitzone zuordnen, wird die Uhrzeitdifferenz
    genommen.
    """
    a, b = _aware(start), _aware(end)
    if a is None or b is None:
        return (end - start).total_seconds()
    return (b - a).total_seconds()


def shift_datetime(reference: datetime, seconds: float) -> datetime | None:
    """Lokale Uhrzeit, die ``seconds`` Sekunden echter Zeit nach ``reference`` liegt.

    Gegenstück zu :func:`elapsed_seconds` (mit Sommer-/Winterzeit).

    Returns:
        Den Zeitpunkt als lokale Uhrzeit ohne Zeitzone oder ``None``, wenn er
        außerhalb des darstellbaren Bereichs (Jahr 1 bis 9999) liegt.
    """
    try:
        delta = timedelta(seconds=seconds)
        naive = reference + delta
    except (OverflowError, ValueError):
        return None
    aware = _aware(reference)
    if aware is None:
        return naive
    try:
        return (aware + delta).astimezone().replace(tzinfo=None)
    except (OverflowError, ValueError, OSError):
        return naive


#: Ausgabeformat für Kalenderzeitpunkte.
def display_format() -> str:
    """Ausgabeformat für Kalenderzeitpunkte in der aktuellen Sprache (siehe :func:`~activity_partitioning.i18n.date_format`)."""
    return date_format()


def parse_datetime(text: str) -> datetime:
    """Liest ein Datum mit optionaler Uhrzeit (ISO- oder deutsche Schreibweise).

    ``"jetzt"``/``"now"`` liefert die aktuelle Zeit (auf Minuten gerundet),
    ``"heute"``/``"today"`` den heutigen Tag um 00:00 Uhr.
    """
    text = " ".join(str(text).split())
    if text.lower() in ("jetzt", "now"):
        return datetime.now().replace(second=0, microsecond=0)
    if text.lower() in ("heute", "today"):
        return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    for fmt in DATETIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise UnitError(
        tr("'{text}' ist kein gültiges Datum (erwartet z. B. '2026-11-24 09:30' oder "
           "'24.11.2026').", text=text)
    )


def parse_timepoint(text: str, reference: datetime | None = None) -> float:
    """Wandelt eine Zeitangabe in Sekunden relativ zum Referenzzeitpunkt um.

    Args:
        text: Zeitspanne (``"14 d"``), ``"0"`` oder Datum (``"24.11.2026 09:30"``).
        reference: Referenzdatum; Pflicht für absolute Datumsangaben.

    Raises:
        UnitError: wenn die Angabe nicht lesbar ist oder ein Datum ohne
            Referenzdatum angegeben wurde.
    """
    text = str(text).strip()
    if not text:
        raise UnitError(tr("Es fehlt eine Zeitangabe."))
    try:
        if parse_number(text) == 0:
            return 0.0
    except UnitError:
        pass
    try:
        return parse_duration(text)
    except UnitError as exc:
        duration_error = exc
    try:
        moment = parse_datetime(text)
    except UnitError:
        if looks_like_duration(text):
            # z. B. "1.500 d" oder "5 Foo": die genauere Meldung der Zeitspanne zeigen
            raise duration_error from None
        raise UnitError(
            tr("'{text}' ist weder eine Zeitspanne (z. B. '14 d') noch ein Datum (z. B. "
               "'24.11.2026 09:30').", text=text)
        ) from None
    if reference is None:
        raise UnitError(
            tr("Für die Datumsangabe '{text}' wird ein Referenzdatum der Stammlösung benötigt.", text=text)
        )
    return elapsed_seconds(reference, moment)


def regular_times(start: float, interval: float, count: int) -> list[float]:
    """Regelmäßige Zeitpunkte :math:`t_k = t_\\mathrm{Start} + k\\,\\Delta t`, ``k = 0 ... count-1``."""
    if count < 1:
        raise UnitError(tr("Die Anzahl der Zeitpunkte muss mindestens 1 sein."))
    if count > 1 and not interval > 0:
        raise UnitError(tr("Das Intervall muss größer als null sein."))
    return [start + k * interval for k in range(count)]


def format_timepoint(t: float, reference: datetime | None = None) -> str:
    """Stellt einen Zeitpunkt dar: als Datum (mit Referenz) oder als ``"+14 d"``.

    Liegt das Datum außerhalb der Jahre 1 bis 9999 (z. B. viele
    Halbwertszeiten eines langlebigen Nuklids), wird die relative Zeit gezeigt.
    """
    if reference is not None:
        moment = shift_datetime(reference, t)
        if moment is not None:
            return moment.strftime(display_format())
    return format_offset(t)


def format_offset(t: float) -> str:
    """Stellt eine relative Zeit mit Vorzeichen dar, z. B. ``"+14 d"``."""
    if t == 0:
        return "0"
    return ("+" if t > 0 else "−") + format_duration(abs(t))
