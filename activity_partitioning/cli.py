"""Kommandozeile des Aktivitäts-Planers.

Aufruf (im Projektordner)::

    python -m activity_partitioning <befehl> [optionen]

Befehle:

==============  ==========================================================
``nuklide``     Nukliddatenbank anzeigen
``zerfall``     Aktivität zu einem Zeitpunkt / Zeit bis zu einer Aktivität
``aufteilen``   Vorrat gleichmäßig auf Zeitpunkte verteilen
``reichweite``  Für wie viele Durchläufe reicht der Vorrat?
``plan``        Freier Plan aus festen Entnahmen und Anteilen
``bedarf``      Benötigte Ausgangsaktivität für einen Plan
``kette``       Zerfallskette und Gleichgewicht anzeigen
``toechter``    Töchter einer Zerfallskette zu beliebigen Zeitpunkten
``rueckrechnung``  Aus Messwerten auf Glieder und Zeit schließen
``gui``         Grafische Oberfläche starten
==============  ==========================================================

Ohne Befehl startet die grafische Oberfläche.  ``<befehl> --help`` zeigt alle
Optionen mit Beispielen.
"""

from __future__ import annotations

from .i18n import tr
from .cli_names import HelpFormatter, add, check_target, command

import argparse
import os
import sys
from datetime import datetime

from . import __version__
from .core import (
    PlanError, PlanResult, Request, Stock, max_runs, required_activity, solve_plan,
    time_to_activity,
)
from .chain_report import portion_daughter_lines
from .chains import ChainError, DecayChain, portion_daughters, state_key
from .cli_names import (
    install_argparse_translations, language_first, language_from_argv, normalize_argv, option,
)
from .i18n import set_language
from .cli_chains import register as register_chain_commands
from .migration import legacy_files, migration_message
from .nuclides import NuclideDBError, format_decays, shared_database
from .report import (
    format_table, table_headers, stock_lines, summary_lines, table_rows, write_csv, write_decay_csv,
)
from .schedule import format_timepoint, parse_datetime, parse_timepoint, regular_times
from .units import (
    UnitError, activity_unit, fmt_number, format_activity, format_duration, parse_activity,
    parse_duration, parse_number, parse_molar_mass, parse_specific_activity, parse_volume,
)


# --------------------------------------------------------------------------
# Gemeinsame Optionen
# --------------------------------------------------------------------------

def _stock_options(amount_required: bool = True) -> argparse.ArgumentParser:
    """Optionen, die die Stammlösung beschreiben (für mehrere Befehle gleich)."""
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group(tr("Stammlösung"))
    add(g, "-n", "--nuklid", required=True, help=tr("Nuklid, z. B. P-32 oder S-35"))
    if amount_required:
        add(g, 
            "-m", "--menge", required=True,
            help=tr("vorhandene Menge zum Referenzzeitpunkt: Aktivität ('37 MBq', '1 mCi'), "
                    "Aktivitätskonzentration ('370 kBq/µL'), Stoffmenge ('3 pmol'), Teilchenzahl "
                    "('1e12 Teilchen'), Masse ('1 g', '250 µg') oder Konzentration ('2 nM', "
                    "'1e9 Teilchen/mL', '1 mg/mL')"))
        add(g, "-V", "--volumen",
                       help=tr("Volumen der Stammlösung, z. B. '250 µL' (Pflicht bei Konzentrationsangaben; "
                               "ermöglicht Pipettiervolumina)"))
    else:
        # bedarf: Die Menge ist das Ergebnis; Volumen und Träger beschreiben die
        # Lösung, die bestellt bzw. angesetzt wird.
        add(g, "-V", "--volumen",
                       help=tr("Volumen, in dem die benötigte Aktivität vorliegen soll, z. B. "
                               "'250 µL' (ermöglicht Pipettiervolumina und Konzentration)"))
    add(g, "--spez-aktivitaet", metavar=tr("A_SPEZ"),
                   help=tr("spezifische Aktivität bei geträgertem Material, z. B. '1,85 TBq/mmol' "
                           "oder '10 GBq/mg'. Ohne Angabe: trägerfrei"))
    add(g, "--molmasse", metavar="M",
        help=tr("Molmasse für Massenangaben, z. B. '238,05 g/mol'. Standard: trägerfrei die "
                "Atommasse des Nuklids, geträgert das Atomgewicht des Elements (beides aus "
                "NucDB); für eine Verbindung als Träger hier deren Molmasse angeben"))
    add(g, "-r", "--referenz", metavar=tr("DATUM"),
                   help=tr("Referenz-/Kalibrierzeitpunkt, z. B. '2026-11-10 12:00', '10.11.2026' oder "
                           "'jetzt'. Nötig für Datumsangaben bei Entnahmen"))
    return p


def _series_options() -> argparse.ArgumentParser:
    """Optionen für regelmäßige Zeitpunkte."""
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group(tr("Regelmäßige Zeitpunkte"))
    add(g, "--start",
                   help=tr("erster Zeitpunkt: Zeitspanne nach Referenz ('3 d') oder Datum (Standard: 0 = "
                           "Referenzzeitpunkt)"))
    add(g, "--intervall", help=tr("Abstand der Zeitpunkte, z. B. '7 d' oder '12 h'"))
    add(g, "--anzahl", type=int, help=tr("Anzahl der Zeitpunkte"))
    return p


def _output_options() -> argparse.ArgumentParser:
    """Optionen für Ausgabe und Diagramm."""
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group(tr("Ausgabe"))
    add(g, "-e", "--einheit", default="Bq*",
                   help=tr("Aktivitätseinheit der Ausgabe: feste Einheit (kBq, µCi ...) oder 'Bq*' / "
                           "'Ci*' für automatisches Präfix (Standard: Bq*)"))
    add(g, "--plot", metavar=tr("DATEI"),
                   help=tr("Diagramm speichern (.png, .pdf, .svg)"))
    add(g, "--zeigen", action="store_true", help=tr("Diagramm in einem Fenster anzeigen"))
    add(g, "--log", action="store_true", help=tr("logarithmische Aktivitätsachse"))
    add(g, "--csv", metavar=tr("DATEI"), help=tr("Ergebnistabelle als CSV speichern"))
    add(g, "--erzwingen", action="store_true",
        help=tr("vorhandene Dateien (--csv, --plot) überschreiben"))
    return p


def _daughter_options() -> argparse.ArgumentParser:
    """Option, die Töchter des aufgeteilten Nuklids je Portion auszuweisen."""
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group(tr("Töchter (nur für Nuklide mit hinterlegter Zerfallskette)"))
    add(g, "--toechter", type=state_key, metavar=tr("ZUSTAND"),
                   help=tr("Töchter je Portion ausweisen; ZUSTAND der Töchter zum Referenzzeitpunkt: "
                           "'nur-mutter' oder 'gleichgewicht'"))
    return p


def _reference(args) -> datetime | None:
    return parse_datetime(args.referenz) if args.referenz else None


def _molar_mass(args, carrier_free: bool) -> tuple[float | None, str]:
    """Molmasse für Massenangaben: ``--molmasse`` oder Voreinstellung aus NucDB."""
    if getattr(args, "molmasse", None):
        return parse_molar_mass(args.molmasse), tr("eigene Angabe")
    return shared_database().molar_mass_for(args.nuklid, carrier_free)


def _stock(args) -> Stock:
    """Baut die Stammlösung aus den Kommandozeilenoptionen.

    Die Herkunft der Molmasse steht danach in ``args.molar_mass_note``.
    """
    nuclide = shared_database().get(args.nuklid)
    carrier_free = not args.spez_aktivitaet
    molar_mass, args.molar_mass_note = _molar_mass(args, carrier_free)
    return Stock.from_quantity(
        nuclide,
        args.menge,
        volume=parse_volume(args.volumen) if args.volumen else None,
        specific_activity=(parse_specific_activity(args.spez_aktivitaet, molar_mass)
                           if args.spez_aktivitaet else None),
        reference=_reference(args),
        molar_mass=molar_mass,
    )


def _warn_unused(name: str) -> None:
    """Hinweis auf eine Option, die ohne Serie (``--intervall/--anzahl``) wirkungslos ist."""
    print(tr("Hinweis: {option} wird ohne {interval}/{count} nicht verwendet.", option=option(name),
             interval=option("--intervall"), count=option("--anzahl")), file=sys.stderr)


def _series(args, reference) -> list[float]:
    """Regelmäßige Zeitpunkte aus ``--start/--intervall/--anzahl`` (leer, wenn nicht benutzt)."""
    if args.anzahl is None and args.intervall is None:
        if args.start is not None:
            _warn_unused("--start")
        return []
    if args.anzahl is None:
        raise UnitError(tr("Für eine Serie wird --anzahl benötigt."))
    if args.anzahl > 1 and args.intervall is None:
        raise UnitError(tr("Für eine Serie mit mehreren Zeitpunkten wird --intervall benötigt."))
    start = parse_timepoint(args.start or "0", reference)
    interval = parse_duration(args.intervall) if args.intervall else 0.0
    return regular_times(start, interval, args.anzahl)


def _split_pair(text: str) -> tuple[str, str | None]:
    """Trennt ``"ZEIT=WERT"``; der Wert ist optional."""
    left, sep, right = text.partition("=")
    return left.strip(), (right.strip() if sep else None)


def _plot_target(path: str) -> str:
    """Prüft das Dateiformat für ``--plot``; ohne Endung wird ``.png`` angehängt.

    So prüft ``--erzwingen`` die Datei, die wirklich geschrieben wird, und ein
    unbekanntes Format fällt vor jeder Ausgabe auf.

    Raises:
        UnitError: bei einem Format, das matplotlib nicht schreiben kann.
        PlanError: wenn matplotlib fehlt.
    """
    try:
        from matplotlib.backend_bases import FigureCanvasBase
    except ImportError:
        raise PlanError(tr("Für Diagramme wird matplotlib benötigt (pip install matplotlib).")) from None
    ext = os.path.splitext(path)[1]
    if not ext:
        return path + ".png"
    formats = FigureCanvasBase.get_supported_filetypes()
    if ext[1:].lower() not in formats:
        raise UnitError(tr("Das Diagrammformat '{ext}' wird nicht unterstützt (möglich: {formats}).",
                           ext=ext, formats=", ".join(sorted(formats))))
    return path


def _emit(result: PlanResult, args) -> None:
    """Gibt Stammlösung, Tabelle und Zusammenfassung aus; schreibt Plot/CSV."""
    unit = args.einheit
    daughter_data = None
    check_target(args.csv, args.erzwingen)
    check_target(args.plot, args.erzwingen)
    if getattr(args, "toechter", None):      # vor jeder Ausgabe, damit Fehler zuerst kommen
        chain = DecayChain(shared_database(), result.stock.nuclide.name)
        daughter_data = portion_daughters(result, chain, args.toechter)
    print("\n".join(stock_lines(result.stock, unit, getattr(args, "molar_mass_note", ""))))
    print()
    if result.withdrawals:
        print(format_table(table_headers(), table_rows(result, unit)))
        print()
    print("\n".join(summary_lines(result, unit)))
    if daughter_data is not None:
        print()
        print("\n".join(portion_daughter_lines(daughter_data, result.stock.reference, unit)))
    if args.csv:
        write_csv(result, args.csv, unit if not unit.endswith("*") else "Bq")
        print(tr("\nCSV gespeichert: {csv}", csv=args.csv))
    if args.plot or args.zeigen:
        _plot(result, args)


def _plot(result: PlanResult, args) -> None:
    """Speichert und/oder zeigt das Diagramm."""
    try:
        from .plotting import plot_plan
    except ImportError:
        raise PlanError(tr("Für Diagramme wird matplotlib benötigt (pip install matplotlib).")) from None
    if args.zeigen:
        import matplotlib.pyplot as plt
        fig = plot_plan(result, fig=plt.figure(figsize=(9.5, 5.6)), unit=args.einheit, log=args.log)
        if args.plot:
            fig.savefig(args.plot, dpi=150)
            print(tr("Diagramm gespeichert: {plot}", plot=args.plot))
        plt.show()
    else:
        fig = plot_plan(result, unit=args.einheit, log=args.log)
        fig.savefig(args.plot, dpi=150)
        print(tr("Diagramm gespeichert: {plot}", plot=args.plot))


# --------------------------------------------------------------------------
# Befehle
# --------------------------------------------------------------------------

def cmd_nuklide(args) -> int:
    """Zeigt Nuklide aus NucDB: Labornuklide, Suchtreffer oder alle."""
    db = shared_database()
    print("\n".join(db.describe()))
    print()
    if args.alle:
        names = db.names()
    elif args.suche:
        names = db.search(args.suche, limit=10_000)
    else:
        names = db.favorites()
    rows = []
    for name in names:
        n = db.get(name)
        rows.append((n.name, format_duration(n.half_life_s, n.unit, 6), n.source,
                     f"{n.decay_constant:.4e}", format_decays(n.decays),
                     tr("eigener Eintrag") if n.user else ""))
    if rows:
        print(format_table((tr("Nuklid"), "T½", tr("Quelle"), "λ / s⁻¹", tr("Töchter"), ""), rows))
    else:
        print(tr("Keine Treffer."))
    if not args.alle and not args.suche:
        print(tr("\nGezeigt: gebräuchliche Labornuklide. Weitere mit --suche TEXT "
                 "(z. B. 'Tc', 'U-23'), alle {count} mit --alle.", count=len(db.names())))
    return 0


def cmd_zerfall(args) -> int:
    """Zerfallsrechner."""
    stock = _stock(args)
    unit = args.einheit
    half = stock.nuclide.half_life_s
    check_target(args.csv, args.erzwingen)
    check_target(args.plot, args.erzwingen)
    # Eingaben zuerst prüfen, damit Fehler vor jeder Ausgabe kommen
    nach = [(text, parse_timepoint(text, stock.reference)) for text in args.nach or []]
    bis = [(text, time_to_activity(stock.activity, parse_activity(text), stock.lam))
           for text in args.bis or []]
    points: list[tuple[str, float]] = []          # für --csv: (Bezeichnung, Zeit)
    print("\n".join(stock_lines(stock, unit, args.molar_mass_note)))
    print()
    if not nach and not bis:
        # Ohne Angabe: Übersicht über die ersten zehn Halbwertszeiten.
        points = [(f"{k} T½", k * half) for k in range(0, 11)]
        rows = [(label, format_timepoint(t, stock.reference),
                 format_activity(stock.activity_at(t), unit),
                 f"{fmt_number(100 * 0.5 ** k, 3)} %") for k, (label, t) in enumerate(points)]
        print(format_table((tr("Halbwertszeiten"), tr("Zeitpunkt"), tr("Aktivität"), tr("Anteil an A₀")),
                           rows))
    for text, t in nach:
        points.append((text, t))
        percent = fmt_number(100 * stock.activity_at(t) / stock.activity)
        print(tr("Aktivität bei {timepoint} ({text}): {activity}  ({percent} % von A₀)", timepoint=format_timepoint(t, stock.reference), text=text, activity=format_activity(stock.activity_at(t), unit), percent=percent))
    for text, t in bis:
        points.append((text, t))
        if t < 0:
            # Zielaktivität über A₀: der Zeitpunkt liegt vor der Referenz
            when = tr(" – das war am {timepoint}", timepoint=format_timepoint(t, stock.reference)) if stock.reference else ""
            print(tr("{text} lagen {duration} ({value} T½) vor dem Referenzzeitpunkt vor{when}.", text=text, duration=format_duration(-t), value=fmt_number(-t / half), when=when))
            continue
        when = tr(" – das ist am {timepoint}", timepoint=format_timepoint(t, stock.reference)) if stock.reference else ""
        print(tr("{text} werden nach {duration} ({value} T½) erreicht{when}.", text=text, duration=format_duration(t), value=fmt_number(t / half), when=when))
    if args.csv:
        write_decay_csv(stock, points, args.csv, unit if not unit.endswith("*") else "Bq")
        print(tr("\nCSV gespeichert: {csv}", csv=args.csv))
    if args.plot or args.zeigen:
        _plot(PlanResult(stock, ()), args)
    return 0


def cmd_aufteilen(args) -> int:
    """Gleichmäßige Aufteilung auf Zeitpunkte."""
    stock = _stock(args)
    times = _series(args, stock.reference)
    times += [parse_timepoint(t, stock.reference) for t in args.zeiten or []]
    if not times:
        raise UnitError(tr("Bitte Zeitpunkte angeben: --zeiten ... oder --intervall/--anzahl."))
    reserve = parse_activity(args.reserve) if args.reserve else 0.0
    result = solve_plan(stock, [Request.share(t) for t in times], reserve)
    _emit(result, args)
    return 0 if result.feasible else 1      # Exit-Code 1: Vorrat reicht nicht


def cmd_reichweite(args) -> int:
    """Reichweite bei regelmäßigem Bedarf."""
    stock = _stock(args)
    if not args.intervall:
        raise UnitError(tr("Für die Reichweite wird --intervall benötigt."))
    result = max_runs(
        stock,
        [parse_activity(a) for a in args.je],
        start=parse_timepoint(args.start, stock.reference),
        interval=parse_duration(args.intervall),
        reserve=parse_activity(args.reserve) if args.reserve else 0.0,
        limit=args.max,
    )
    _emit(result, args)
    if result.capped:
        print(tr("\n=> Eingeplant sind {n_served} Durchläufe (Obergrenze erreicht) – der Vorrat "
                 "reicht für weitere.", n_served=result.n_served))
    else:
        print(tr("\n=> Der Vorrat reicht für {n_served} Durchlauf/Durchläufe.", n_served=result.n_served))
    return 0 if result.feasible else 1      # Exit-Code 1: nicht einmal der erste Durchlauf


def _requests(args, reference) -> list[Request]:
    """Sammelt feste Entnahmen und Anteile aus den Optionen von ``plan``/``bedarf``."""
    requests: list[Request] = []
    for item in getattr(args, "entnahme", None) or []:
        time_text, value = _split_pair(item)
        if not value:
            raise UnitError(tr("--entnahme '{item}': erwartet wird ZEIT=AKTIVITÄT, z. B. '7 d=100 kBq'.", item=item))
        requests.append(Request.fixed(parse_timepoint(time_text, reference), parse_activity(value)))
    for item in getattr(args, "anteil", None) or []:
        time_text, value = _split_pair(item)
        if value == "":
            raise UnitError(tr("--anteil '{item}': nach '=' fehlt das Gewicht (z. B. '21 d=2').",
                               item=item))
        weight = parse_number(value) if value is not None else 1.0
        requests.append(Request.share(parse_timepoint(time_text, reference), weight))
    series = _series(args, reference)
    je = getattr(args, "je", None)
    if je and not series:
        _warn_unused("--je")
    if series:
        if je:
            activity = parse_activity(je)
            requests += [Request.fixed(t, activity) for t in series]
        elif hasattr(args, "anteil"):
            requests += [Request.share(t) for t in series]
        else:
            raise UnitError(tr("Für eine Serie wird --je AKTIVITÄT benötigt."))
    if not requests:
        raise UnitError(tr("Es sind keine Entnahmen angegeben."))
    return requests


def cmd_plan(args) -> int:
    """Freier Entnahmeplan."""
    stock = _stock(args)
    reserve = parse_activity(args.reserve) if args.reserve else 0.0
    result = solve_plan(stock, _requests(args, stock.reference), reserve)
    _emit(result, args)
    return 0 if result.feasible else 1      # Exit-Code 1: Vorrat reicht nicht


def cmd_bedarf(args) -> int:
    """Benötigte Ausgangsaktivität."""
    nuclide = shared_database().get(args.nuklid)
    reference = _reference(args)
    requests = _requests(args, reference)
    reserve = parse_activity(args.reserve) if args.reserve else 0.0
    need = required_activity(nuclide, requests, reserve)
    when = f" ({format_timepoint(0, reference)})" if reference else ""
    print(tr("Benötigte Aktivität {name} zum Referenzzeitpunkt{when}: {activity}  (= "
             "{activity2})\n", name=nuclide.name, when=when, activity=format_activity(need, args.einheit), activity2=format_activity(need, 'Ci*')))
    molar_mass, args.molar_mass_note = _molar_mass(args, carrier_free=not args.spez_aktivitaet)
    volume = parse_volume(args.volumen) if args.volumen else None
    stock = Stock(
        nuclide, need, volume=volume,
        specific_activity=(parse_specific_activity(args.spez_aktivitaet, molar_mass)
                           if args.spez_aktivitaet else None),
        reference=reference, molar_mass=molar_mass,
    )
    result = solve_plan(stock, requests, reserve)
    _emit(result, args)
    return 0 if result.feasible else 1


def cmd_gui(args) -> int:
    """Startet die grafische Oberfläche."""
    from .gui import main as gui_main
    from .i18n import get_language
    gui_main(lang=get_language())
    return 0


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """Erzeugt den Kommandozeilen-Parser mit allen Unterbefehlen."""
    fmt = HelpFormatter
    parser = argparse.ArgumentParser(
        prog="actpart",
        description=tr("Aktivitäts-Planer: radioaktive Aktivität auf Portionen und Zeitpunkte "
                       "aufteilen."),
        epilog=tr("Ohne Befehl startet die grafische Oberfläche. Hilfe zu einem Befehl: actpart "
                  "BEFEHL --help"),
        formatter_class=fmt,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    add(parser, "--sprache", metavar="de|en",
        help=tr("Sprache der Ausgabe: de oder en, auch hinter dem Befehl (Standard: "
                "Umgebungsvariable ACTPART_LANG, sonst gespeicherte Einstellung, sonst en)"))
    sub = parser.add_subparsers(dest="befehl", metavar=tr("BEFEHL"))

    stock, series, output = _stock_options(), _series_options(), _output_options()
    daughters = _daughter_options()

    p = sub.add_parser(command("nuklide"), help=tr("Nukliddatenbank anzeigen"))
    add(p, "--suche", metavar=tr("TEXT"),
        help=tr("Nuklide suchen: Name (z. B. 'p32') oder Element ('Tc')"))
    add(p, "--alle", action="store_true",
        help=tr("alle radioaktiven Nuklide mit T½ ≥ 1 s zeigen"))
    p.set_defaults(func=cmd_nuklide)

    p = sub.add_parser(command("zerfall"), parents=[stock, output], formatter_class=fmt,
        help=tr("Aktivität zu einem Zeitpunkt / Zeit bis zu einer Aktivität"),
        epilog=tr("Beispiele:\n  actpart zerfall -n P-32 -m '37 MBq' --nach '14 d' '30 d'\n  "
                  "actpart zerfall -n S-35 -m '1 mCi' -r 2026-11-01 --nach 24.12.2026\n  actpart "
                  "zerfall -n P-32 -m '37 MBq' --bis '1 MBq'"))
    add(p, "--nach", nargs="+", metavar=tr("ZEIT"),
                   help=tr("Zeitpunkt(e): Zeitspanne ('14 d') oder Datum"))
    add(p, "--bis", nargs="+", metavar=tr("AKTIVITÄT"),
                   help=tr("Zielaktivität(en), für die der Zeitpunkt gesucht wird"))
    p.set_defaults(func=cmd_zerfall)

    p = sub.add_parser(command("aufteilen"), parents=[stock, series, output, daughters], formatter_class=fmt,
        help=tr("Vorrat gleichmäßig auf Zeitpunkte verteilen"),
        description=tr("Teilt den Vorrat so auf, dass zu jedem Zeitpunkt dieselbe Aktivität entnommen "
                       "wird (jeweils zum Entnahmezeitpunkt gerechnet)."),
        epilog=tr("Beispiele:\n"
                  "  actpart aufteilen -n P-32 -m '37 MBq' -V '100 µL' --intervall '7 d' --anzahl 4\n"
                  "  actpart aufteilen -n S-35 -m '1 mCi' -r 2026-11-01 \\\n"
                  "      --zeiten 10.11.2026 '24.11.2026 14:00' 15.12.2026 --plot plan.png"))
    add(p, "--zeiten", nargs="+", metavar=tr("ZEIT"),
                   help=tr("frei gewählte Zeitpunkte (Zeitspannen oder Datumsangaben)"))
    add(p, "--reserve", metavar=tr("AKTIVITÄT"),
                   help=tr("Aktivität, die nach der letzten Entnahme übrig bleiben soll"))
    p.set_defaults(func=cmd_aufteilen)

    p = sub.add_parser(command("reichweite"), parents=[stock, output, daughters], formatter_class=fmt,
        help=tr("Für wie viele Durchläufe reicht der Vorrat?"),
        epilog=tr("Beispiele:\n  actpart reichweite -n S-35 -m '5 MBq' --je '100 kBq' --intervall "
                  "'7 d'\n  actpart reichweite -n S-35 -m '5 MBq' --je '100 kBq' '50 kBq' "
                  "--intervall '14 d' --start '3 d'"))
    add(p, "--je", nargs="+", required=True, metavar=tr("AKTIVITÄT"),
                   help=tr("Bedarf je Durchlauf; mehrere Werte werden zyklisch wiederholt"))
    add(p, "--start", default="0", help=tr("erster Durchlauf (Zeitspanne oder Datum; Standard 0)"))
    add(p, "--intervall", required=True, help=tr("Abstand der Durchläufe, z. B. '7 d'"))
    add(p, "--max", type=int, metavar="N", help=tr("höchstens N Durchläufe einplanen"))
    add(p, "--reserve", metavar=tr("AKTIVITÄT"),
                   help=tr("Aktivität, die nach dem letzten Durchlauf übrig bleiben soll"))
    p.set_defaults(func=cmd_reichweite)

    p = sub.add_parser(command("plan"), parents=[stock, series, output, daughters], formatter_class=fmt,
        help=tr("Freier Plan aus festen Entnahmen und Anteilen"),
        description=tr("Feste Entnahmen werden zuerst bedient; was übrig bleibt, wird auf die Anteile "
                       "verteilt (Gewichte beliebig, Standard 1)."),
        epilog=tr("Beispiele:\n"
                  "  actpart plan -n P-32 -m '37 MBq' --entnahme '0=5 MBq' '7 d=5 MBq' "
                  "--anteil '14 d' '21 d=2'\n"
                  "  actpart plan -n S-35 -m '10 MBq' -r 01.11.2026 \\\n"
                  "      --entnahme '10.11.2026 09:00=500 kBq' '24.11.2026=250 kBq'\n"
                  "  actpart plan -n S-35 -m '10 MBq' --intervall '7 d' --anzahl 10 --je '100 kBq'"))
    add(p, "--entnahme", nargs="+", metavar=tr("ZEIT=AKTIVITÄT"),
                   help=tr("feste Entnahme(n), z. B. '7 d=100 kBq' oder '24.11.2026 09:00=2 µCi'"))
    add(p, "--anteil", nargs="+", metavar=tr("ZEIT[=GEWICHT]"),
                   help=tr("Anteils-Entnahme(n), z. B. '14 d' oder '21 d=2'"))
    add(p, "--je", metavar=tr("AKTIVITÄT"),
                   help=tr("feste Aktivität für die Serie aus --intervall/--anzahl (ohne --je werden die "
                           "Serien-Zeitpunkte zu Anteilen)"))
    add(p, "--reserve", metavar=tr("AKTIVITÄT"),
                   help=tr("Aktivität, die nach der letzten Entnahme übrig bleiben soll"))
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser(command("bedarf"), parents=[_stock_options(amount_required=False), series, output, daughters],
        formatter_class=fmt,
        help=tr("Benötigte Ausgangsaktivität für einen Plan (z. B. für die Bestellung)"),
        epilog=tr("Beispiele:\n  actpart bedarf -n P-32 --intervall '7 d' --anzahl 6 --je '1 "
                  "MBq'\n  actpart bedarf -n S-35 -r 01.11.2026 --entnahme '10.11.2026=500 kBq' "
                  "'15.12.2026=500 kBq'"))
    add(p, "--entnahme", nargs="+", metavar=tr("ZEIT=AKTIVITÄT"), help=tr("feste Entnahme(n)"))
    add(p, "--je", metavar=tr("AKTIVITÄT"),
                   help=tr("Aktivität für die Serie aus --intervall/--anzahl"))
    add(p, "--reserve", metavar=tr("AKTIVITÄT"),
                   help=tr("Aktivität, die nach der letzten Entnahme übrig bleiben soll"))
    p.set_defaults(func=cmd_bedarf)

    register_chain_commands(sub, output)

    p = sub.add_parser(command("gui"), help=tr("Grafische Oberfläche starten"))
    p.set_defaults(func=cmd_gui)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Einstiegspunkt der Kommandozeile; gibt den Exit-Code zurück.

    Die Sprache kommt aus ``--lang``/``--sprache``, sonst aus der Umgebung
    (siehe :mod:`activity_partitioning.i18n`).  Befehle und Optionen werden
    in beiden Sprachen verstanden.
    """
    argv = language_first(list(sys.argv[1:] if argv is None else argv))
    lang = language_from_argv(argv)
    try:
        set_language(lang)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    install_argparse_translations()
    parser = build_parser()
    args = parser.parse_args(normalize_argv(argv))
    if legacy_files() and getattr(args, "func", None):
        try:
            message = migration_message(shared_database())
        except NuclideDBError as exc:
            message = str(exc)
        if message:
            print(message + "\n", file=sys.stderr)
    if not getattr(args, "func", None):
        return cmd_gui(args)
    try:
        if getattr(args, "einheit", None) is not None:
            args.einheit = activity_unit(args.einheit)
        if getattr(args, "plot", None):
            args.plot = _plot_target(args.plot)
        return args.func(args)
    except KeyboardInterrupt:       # Strg+C: kurze Meldung, üblicher Exit-Code 128 + SIGINT
        print("\n" + tr("Abgebrochen."), file=sys.stderr)
        return 130
    except (UnitError, PlanError, ChainError, NuclideDBError, KeyError) as exc:
        # KeyError: unbekanntes Nuklid (NuclideDB.get) – die Meldung steht in args[0]
        message = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
        print(tr("Fehler: {message}", message=message), file=sys.stderr)
        return 2
    except OSError as exc:
        print(tr("Fehler: {exc}", exc=exc), file=sys.stderr)
        return 2
    except Exception as exc:        # Programmfehler: Meldung statt Traceback, nie Exit-Code 1
        print(tr("Unerwarteter Fehler ({kind}): {exc}", kind=type(exc).__name__, exc=exc),
              file=sys.stderr)
        if os.environ.get("ACTPART_DEBUG"):
            import traceback
            traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())
