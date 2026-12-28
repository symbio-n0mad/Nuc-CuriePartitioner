"""Wiederverwendbare Bedienelemente der Oberfläche."""

from __future__ import annotations

import math
import tkinter as tk
from datetime import datetime
from tkinter import ttk
from typing import Callable

from .i18n import date_format, tr
from .nuclides import NuclideDB, canonical_name
from .schedule import display_format, parse_timepoint, shift_datetime
from .units import (
    ACTIVITY_UNITS, UnitError, activity_family, best_unit, fmt_number, parse_number,
)

#: Tasten, bei denen die Liste nicht neu gefiltert wird (Navigation im Feld).
_NAVIGATION = {"Up", "Down", "Left", "Right", "Home", "End", "Return", "KP_Enter", "Tab",
               "Escape", "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R"}

#: Pause beim Tippen, nach der ein gültiger Name automatisch übernommen wird (ms).
AUTO_COMMIT_MS = 700


class NuclideCombobox(ttk.Combobox):
    """Auswahlfeld für ein Nuklid aus rund 2700 radioaktiven Nukliden.

    * Ohne Eingabe zeigt die Liste die gebräuchlichen Labornuklide.
    * Beim Tippen wird gefiltert: ``p32`` → P-32, ``Tc`` → alle Tc-Isotope
      (Labornuklide und langlebige zuerst), ``U-23`` → U-230 … U-239.
      Mit ↓ öffnet sich die gefilterte Liste.
    * Mit Enter, beim Verlassen des Felds, bei Auswahl aus der Liste oder nach
      einer kurzen Tipp-Pause wird der Name in die kanonische Form gebracht
      (``32p`` → ``P-32``) und ``on_change`` aufgerufen – aber nur für ein
      Nuklid, das es gibt.

    Args:
        master: Übergeordnetes Widget.
        database: Liefert die aktuelle :class:`NuclideDB` (sie kann nach einem
            Neuladen eine andere sein).
        textvariable: Variable mit dem gewählten Namen.
        on_change: Wird nach einer gültigen Auswahl aufgerufen.
        on_edit: Wird nach jeder Änderung des Texts aufgerufen (Anzeige
            gültig/ungültig).
    """

    def __init__(self, master, database: Callable[[], NuclideDB], textvariable: tk.StringVar,
                 on_change: Callable[[], None] | None = None, width: int = 10,
                 on_edit: Callable[[], None] | None = None, **kwargs) -> None:
        super().__init__(master, textvariable=textvariable, width=width, **kwargs)
        self._database = database
        self._variable = textvariable
        self._on_change = on_change
        self._on_edit = on_edit
        self._committed = textvariable.get()
        self._pending: str | None = None
        self.refresh()
        self.bind("<KeyRelease>", self._filter, add="+")
        self.bind("<Return>", lambda _e: self.commit(), add="+")
        self.bind("<KP_Enter>", lambda _e: self.commit(), add="+")
        self.bind("<FocusOut>", lambda _e: self.commit(), add="+")
        self.bind("<<ComboboxSelected>>", lambda _e: self.commit(), add="+")

    @property
    def committed(self) -> str:
        """Zuletzt übernommenes (gültiges) Nuklid."""
        return self._committed

    def refresh(self) -> None:
        """Füllt die Liste passend zum aktuellen Text neu (z. B. nach Neuladen)."""
        self.configure(values=self._database().search(self._variable.get()))

    def _filter(self, event) -> None:
        if event.keysym in _NAVIGATION:
            return
        self.refresh()
        if self._on_edit is not None:
            self._on_edit()
        if self._pending is not None:
            self.after_cancel(self._pending)
        self._pending = self.after(AUTO_COMMIT_MS, self._auto_commit)

    def _auto_commit(self) -> None:
        self._pending = None
        self.commit()

    def is_valid(self) -> bool:
        """Steht im Feld ein Nuklid der Datenbank (in beliebiger Schreibweise)?"""
        text = self._variable.get()
        return bool(text.strip()) and canonical_name(text) in self._database()

    def commit(self) -> bool:
        """Übernimmt die Eingabe, wenn sie ein bekanntes Nuklid ist.

        Returns:
            ``True``, wenn ein gültiges Nuklid gewählt ist.
        """
        if not self.is_valid():
            return False
        text = self._variable.get()
        name = canonical_name(text)
        if name != text:
            self._variable.set(name)
            self.icursor("end")             # Schreibmarke ans Ende des neuen Texts
        if name != self._committed:
            self._committed = name
            if self._on_change is not None:
                self._on_change()
        if self._on_edit is not None:
            self._on_edit()
        return True


class NuclidePicker(ttk.Frame):
    """Nuklid wählen: Eingabefeld mit Liste, Prüfzeichen und Knopf „Auswählen …“.

    Drei gleichwertige Wege, ein Nuklid für die Rechnung festzulegen:

    1. Namen eintippen (``P-32``, ``32p``, ``Tc-99m``) – er wird nach einer
       kurzen Pause, mit Enter oder beim Verlassen des Felds übernommen;
    2. mit ↓ die (beim Tippen gefilterte) Liste öffnen und anklicken;
    3. „Auswählen …“ öffnet die durchsuchbare Nuklidliste mit Halbwertszeit,
       Zerfallsart und Molmasse; „Übernehmen“ oder Doppelklick setzt das Nuklid.

    Rechts daneben zeigt ein Zeichen, ob der Text ein bekanntes Nuklid ist
    (✓) oder nicht (✗, mit Hinweis).

    Args:
        master: Übergeordnetes Widget.
        app: Hauptfenster (liefert ``db`` und den Auswahldialog).
        variable: Variable mit dem Namen des Nuklids.
        on_change: Wird nach jeder gültigen neuen Auswahl aufgerufen.
        purpose: Wofür das Nuklid gewählt wird (Titel des Auswahldialogs).
    """

    def __init__(self, master, app, variable: tk.StringVar,
                 on_change: Callable[[], None] | None = None, purpose: str = "",
                 width: int = 10) -> None:
        super().__init__(master)
        self.app = app
        self.variable = variable
        self.purpose = purpose
        self.combo = NuclideCombobox(self, lambda: app.db, variable, on_change=on_change,
                                     width=width, on_edit=self.update_mark)
        self.combo.pack(side="left")
        self.mark = ttk.Label(self, width=2, anchor="center")
        self.mark.pack(side="left", padx=(2, 0))
        self.button = ttk.Button(self, text=tr("Auswählen …"), command=self.browse)
        self.button.pack(side="left", padx=(4, 0))
        self.hint = ttk.Label(self, style="Muted.TLabel")
        self.hint.pack(side="left", padx=(6, 0))
        self.update_mark()

    def update_mark(self) -> None:
        """Zeigt ✓ bzw. ✗ samt Hinweis zum aktuellen Text."""
        text = self.variable.get().strip()
        if not text:
            self.mark.configure(text="", style="TLabel")
            self.hint.configure(text="", style="Muted.TLabel")
        elif self.combo.is_valid():
            self.mark.configure(text="✓", style="Ok.TLabel")
            self.hint.configure(text="", style="Muted.TLabel")
        else:
            self.mark.configure(text="✗", style="Warn.TLabel")
            self.hint.configure(text=tr("unbekannt"), style="Warn.TLabel")

    def refresh(self) -> None:
        """Liste neu füllen (nach Änderungen an der Datenbank)."""
        self.combo.refresh()
        self.update_mark()

    def commit(self) -> bool:
        """Übernimmt den Text, wenn er ein bekanntes Nuklid ist."""
        ok = self.combo.commit()
        self.update_mark()
        return ok

    def set(self, name: str) -> None:
        """Setzt ein Nuklid (z. B. aus dem Auswahldialog) und übernimmt es."""
        self.variable.set(name)
        self.combo.refresh()
        self.commit()

    def lookup(self) -> str:
        """Kanonischer Name des Nuklids im Feld, **ohne** den Text zu verändern.

        Für Vorschauen, die bei jedem Tastendruck laufen: Das Feld wird hier
        nicht umgeschrieben (das geschieht erst nach einer Tipp-Pause, mit
        Enter oder beim Verlassen des Felds), sonst würde z. B. „t“ beim
        Eintippen von „Tc-99m“ sofort zu „H-3“.

        Raises:
            KeyError: mit verständlicher Meldung, wenn der Text kein bekanntes
                Nuklid ist.
        """
        text = self.variable.get().strip()
        if not text:
            raise KeyError(tr("Bitte ein Nuklid wählen: Namen eintippen (z. B. P-32) oder "
                              "„Auswählen …“."))
        if not self.combo.is_valid():
            raise KeyError(tr("„{text}“ ist kein Nuklid der Datenbank. Bitte den Namen prüfen "
                              "(z. B. P-32, 32p, Tc-99m), aus der Liste (↓) oder über "
                              "„Auswählen …“ wählen.", text=text))
        return canonical_name(text)

    def require(self) -> str:
        """Kanonischer Name des gewählten Nuklids – für Berechnungen.

        Übernimmt den Text dabei (kanonische Schreibweise im Feld).

        Raises:
            KeyError: mit verständlicher Meldung, wenn der Text kein bekanntes
                Nuklid ist.
        """
        try:
            name = self.lookup()
        except KeyError:
            self.update_mark()
            raise
        self.commit()
        return name

    def browse(self) -> None:
        """Öffnet die durchsuchbare Nuklidliste zum Auswählen."""
        from .gui_nuclides import NuclideDialog
        NuclideDialog(self.app, pick=self.set, purpose=self.purpose,
                      initial=self.variable.get())


# --------------------------------------------------------------------------
# Hilfsfunktionen für Eingabefelder (ohne Tk, daher auch ohne Display testbar)
# --------------------------------------------------------------------------

def read_count(text: str, what: str, maximum: int) -> int:
    """Liest eine Anzahl: ganze Zahl von 1 bis ``maximum``.

    Args:
        text: Eingabe (``"4"``, ``"1e2"``).
        what: Bezeichnung des Felds für die Fehlermeldung (bereits übersetzt).
        maximum: Größter zulässiger Wert.

    Raises:
        UnitError: bei keiner, keiner ganzen oder einer zu kleinen/großen Zahl
            (statt stillschweigend abzuschneiden).
    """
    value = parse_number(text)
    if not (math.isfinite(value) and value == int(value) and 1 <= value <= maximum):
        raise UnitError(tr("„{what}“ muss eine ganze Zahl von 1 bis {max} sein.",
                           what=what, max=maximum))
    return int(value)


def number_text(value: float) -> str:
    """Zahl als Eingabetext in der aktuellen Sprache – ohne Genauigkeitsverlust.

    15 signifikante Stellen, Dezimalzeichen der Sprache, keine
    Tausendertrennzeichen; :func:`~activity_partitioning.units.parse_number`
    liest den Text in jeder Sprache eindeutig zurück.
    """
    return fmt_number(value, 15)


def span_text(seconds: float) -> str:
    """Zeitspanne als Eingabetext, z. B. ``"1 d 3 h"`` oder ``"-2 d -6 h"``.

    Ganzzahlige Tage, Stunden und Minuten, dazu Sekunden (auf 1 µs gerundet)
    im Dezimalzeichen der Sprache.  :func:`~activity_partitioning.units.parse_duration`
    liest den Text zurück; er ist eindeutig (kein „1.125 d“, das im
    Deutschen als Tausendergruppierung gälte).  Bei negativen Spannen trägt
    jeder Teil das Vorzeichen, weil die Teile einzeln addiert werden.
    """
    if not math.isfinite(seconds):
        raise UnitError(tr("Die Zeitspanne ist zu groß."))
    micro = round(abs(seconds) * 1_000_000)
    if micro == 0:
        return "0"
    sign = "-" if seconds < 0 else ""
    days, micro = divmod(micro, 86_400_000_000)
    hours, micro = divmod(micro, 3_600_000_000)
    minutes, micro = divmod(micro, 60_000_000)
    parts = [f"{sign}{value} {unit}" for value, unit in
             ((days, "d"), (hours, "h"), (minutes, "min")) if value]
    if micro:
        parts.append(f"{sign}{fmt_number(micro / 1_000_000, 12)} s")
    return " ".join(parts)


def timepoint_text(t: float, reference: datetime | None) -> str:
    """Zeitpunkt als Eingabetext für eine Planzeile – so, dass er genau ``t`` ergibt.

    Mit Referenzdatum wird ein Kalenderdatum gespeichert (bleibt gültig, wenn
    das Referenzdatum später geändert wird), mit Sekunden, wenn nötig.  Lässt
    sich ``t`` so nicht exakt ausdrücken (Bruchteile von Sekunden, Datum
    außerhalb des Kalenders, doppelte Stunde bei der Zeitumstellung), wird
    eine Zeitspanne gespeichert.  Ohne Referenzdatum immer eine Zeitspanne.
    """
    if reference is not None and abs(t - round(t)) < 1e-6:
        moment = shift_datetime(reference, t)
        if moment is not None and 1 <= moment.year <= 9999:
            fmt = display_format() if moment.second == 0 else date_format(seconds=True)
            text = moment.strftime(fmt)
            try:
                if abs(parse_timepoint(text, reference) - t) < 1e-3:
                    return text
            except (UnitError, OverflowError, ValueError):
                pass
    return span_text(t)


def csv_unit(unit: str, activity: float) -> str:
    """Feste Aktivitätseinheit für den CSV-Export zur angezeigten Einheit.

    Eine CSV-Spalte braucht eine einzige Einheit: ``"Bq*"`` wird zu Bq,
    ``"Ci*"`` zur passenden Ci-Einheit für ``activity`` (z. B. mCi), feste
    Einheiten bleiben.
    """
    if unit in ACTIVITY_UNITS:
        return unit
    if unit == "Ci*":
        return best_unit(activity, activity_family("Ci"), ACTIVITY_UNITS)
    return "Bq"
