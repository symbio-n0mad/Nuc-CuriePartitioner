"""Regressionstests für die Korrekturen an der Oberfläche (gui, gui_widgets, theme,
gui_chains, gui_nuclides).

Die Hilfsfunktionen laufen ohne Display; die Tests mit Fenster werden wie die
übrigen GUI-Tests übersprungen, wenn kein Display erreichbar ist.
"""

import json
import os
from datetime import datetime

import pytest

from activity_partitioning import i18n, theme
from activity_partitioning.gui_widgets import (
    csv_unit, number_text, read_count, span_text, timepoint_text,
)
from activity_partitioning.schedule import parse_timepoint
from activity_partitioning.units import UnitError, parse_duration, parse_number

DAY = 86400.0


# --------------------------------------------------------------------------
# Hilfsfunktionen (ohne Display)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("seconds", [1.125 * DAY, 3 * 3600, 20, 1.5, 0.1 * 3600, -3 * DAY - 7200,
                                     -0.25, 1e6 * 365.25 * DAY, 7 * DAY])
def test_span_text_round_trip(lang, seconds):
    """Zeitspannen werden in jeder Sprache eindeutig und exakt zurückgelesen."""
    i18n.set_language(lang)
    text = span_text(seconds)
    assert parse_duration(text) == pytest.approx(seconds, abs=1e-6, rel=1e-15)
    assert parse_timepoint(text) == pytest.approx(seconds, abs=1e-6, rel=1e-15)


def test_span_text_readable():
    assert span_text(0) == "0"
    assert span_text(1.125 * DAY) == "1 d 3 h"          # früher "1.125 d" (deutsch unlesbar)
    assert span_text(-3 * DAY - 7200) == "-3 d -2 h"
    assert span_text(1.5) == "1,5 s"


def test_timepoint_text_seconds_precision():
    """Mit Referenzdatum bleiben Sekunden erhalten (früher alle auf 12:00 gerundet)."""
    reference = datetime(2026, 11, 10, 12, 0)
    texts = [timepoint_text(t, reference) for t in (0, 20, 40)]
    assert len(set(texts)) == 3
    assert texts[1] == "10.11.2026 12:00:20"
    assert [parse_timepoint(t, reference) for t in texts] == [0, 20, 40]
    assert timepoint_text(7 * DAY, reference) == "17.11.2026 12:00"


def test_timepoint_text_fallbacks():
    reference = datetime(2026, 11, 10, 12, 0)
    # Bruchteile von Sekunden: als Zeitspanne, damit nichts verloren geht
    assert parse_timepoint(timepoint_text(0.5, reference), reference) == pytest.approx(0.5)
    # Datum außerhalb des Kalenders (Jahr > 9999): Zeitspanne statt Absturz
    far = 1e6 * 365.25 * DAY
    text = timepoint_text(far, reference)
    assert parse_timepoint(text, reference) == pytest.approx(far)
    # ohne Referenzdatum immer eine Zeitspanne
    assert timepoint_text(DAY, None) == "1 d"


def test_read_count():
    assert read_count("4", "Anzahl", 500) == 4
    assert read_count("1e2", "Anzahl", 500) == 100
    for bad in ("2,7", "0", "-3", "1e7", "501"):
        with pytest.raises(UnitError, match="ganze Zahl von 1 bis 500"):
            read_count(bad, "Anzahl", 500)


@pytest.mark.parametrize("lang", ["de", "en"])
def test_number_text_round_trip(lang):
    i18n.set_language(lang)
    for value in (1 / 3, 2.0, 1234567.891, 3.7e-12, 0.1 + 0.2):
        assert parse_number(number_text(value)) == pytest.approx(value, rel=1e-14)


def test_csv_unit():
    assert csv_unit("Ci*", 37e6) == "mCi"              # früher Bq
    assert csv_unit("Bq*", 37e6) == "Bq"
    assert csv_unit("kBq", 37e6) == "kBq"


# --------------------------------------------------------------------------
# Farbschema und Einstellungsdatei
# --------------------------------------------------------------------------

def test_kde_dark_without_gsettings(monkeypatch, tmp_path):
    """KDE ohne gsettings: kdeglobals wird trotzdem ausgewertet."""
    config = tmp_path / "kde-config"
    config.mkdir()
    (config / "kdeglobals").write_text("[General]\nColorScheme=BreezeDark\n", encoding="utf-8")
    monkeypatch.setattr(theme.sys, "platform", "linux")
    monkeypatch.delenv("GTK_THEME", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))      # kein gsettings
    assert theme.system_prefers_dark()


def test_save_mode_keeps_other_settings(tmp_path):
    path = i18n.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"language": "en", "database": "/x"}), encoding="utf-8")
    theme.save_mode("dark")
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "language": "en", "database": "/x", "theme": "dark"}
    assert [p.name for p in path.parent.iterdir()] == [path.name]   # keine Reste


@pytest.mark.parametrize("content", ["{kaputt", "[1, 2]", '"text"'])
def test_save_mode_does_not_clobber_damaged_file(content):
    path = i18n.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    with pytest.raises(OSError, match="nicht überschrieben"):
        theme.save_mode("dark")
    assert path.read_text(encoding="utf-8") == content


# --------------------------------------------------------------------------
# Oberfläche (mit Display)
# --------------------------------------------------------------------------

@pytest.fixture
def app():
    tk = pytest.importorskip("tkinter")
    if not os.environ.get("DISPLAY") and os.name != "nt":
        pytest.skip("kein Display vorhanden")
    from activity_partitioning.gui import App
    try:
        window = App(quiet=True)
    except tk.TclError:
        pytest.skip("Display nicht erreichbar")
    window.withdraw()
    yield window
    window.destroy()


def test_nuclide_field_not_rewritten_while_typing(app):
    """„t“ (Tritium-Kürzel) darf beim Tippen von Tc-99m nicht zu „H-3“ werden."""
    for text in ("t", "tc", "tc9", "tc99", "tc99m"):
        app.v_nuclide.set(text)
        assert app.v_nuclide.get() == text
    assert "6,0" in app.v_nuclide_info.get()             # Vorschau: T½ von Tc-99m (6,0 h)
    app.compute_plan()                                    # Rechnen übernimmt den Namen
    assert app.v_nuclide.get() == "Tc-99m"
    assert app.result.stock.nuclide.name == "Tc-99m"


def test_series_without_reference_german(app):
    app.v_reference.set("")
    app.plan_clear()
    app.v_ser_start.set("1 d")
    app.v_ser_interval.set("3 h")
    app.v_ser_count.set("3")
    app.plan_add_series()
    assert [r["time"] for r in app.plan_rows] == ["1 d", "1 d 3 h", "1 d 6 h"]
    requests = app.read_requests(None)
    assert [r.time for r in requests] == [DAY, DAY + 3 * 3600, DAY + 6 * 3600]


def test_series_with_reference_keeps_seconds(app):
    app.v_reference.set("10.11.2026 12:00")
    app.plan_clear()
    app.v_ser_start.set("0")
    app.v_ser_interval.set("20 s")
    app.v_ser_count.set("3")
    app.plan_add_series()
    reference = app.read_reference()
    assert [r.time for r in app.read_requests(reference)] == [0, 20, 40]


def test_series_count_validated(app):
    app.plan_clear()
    for bad in ("2,7", "0", "1e7"):
        app.v_ser_count.set(bad)
        app.plan_add_series()
        assert app.plan_rows == [] and "ganze Zahl" in app.status.get()


def test_empty_fixed_value_is_an_error(app):
    app.plan_clear()
    app.v_row_kind.set("Feste Aktivität")
    app.v_row_value.set("")
    app.plan_add()
    assert app.plan_rows == [] and "Aktivität" in app.status.get()
    app.v_row_kind.set("Anteil (Gewicht)")               # Anteil: leer = Gewicht 1
    app.plan_add()
    assert app.plan_rows[0]["value"] == "1"


def _fixed_plan(app):
    app.plan_clear()
    app.v_row_kind.set("Feste Aktivität")
    app.v_row_unit.set("MBq")
    for time in ("0", "7 d"):
        app.v_row_time.set(time)
        app.v_row_value.set("1")
        app.plan_add()


def test_required_keeps_stock_form(app):
    """Bedarfsrechnung: Volumen, Träger, spez. Aktivität und Molmasse bleiben erhalten."""
    _fixed_plan(app)
    app.v_volume.set("100")
    app.v_volume_unit.set("µL")
    app.v_carrier_free.set(False)
    app._toggle_carrier()
    app.v_spec.set("10")
    app.v_spec_unit.set("GBq/mmol")
    app.v_molar.set("142")
    app.compute_required()
    stock = app.result.stock
    assert stock.volume == pytest.approx(1e-4)
    assert stock.specific_activity == pytest.approx(10e9 / 1e-3)
    assert stock.molar_mass == 142
    assert app.result.withdrawals[0].volume is not None
    summary = app.txt_summary.get("1.0", "end")
    assert "geträgert" in summary and "eigene Angabe" in summary


def test_molar_mass_origin_belongs_to_result(app):
    app.v_molar.set("")
    app.compute_plan()
    app.v_molar.set("100")                               # Formular ändern, nicht rechnen
    app.v_log.set(True)
    app.refresh_output()
    summary = app.txt_summary.get("1.0", "end")
    assert "eigene Angabe" not in summary and "AME2020" in summary


def test_runs_to_plan(app):
    app.compute_plan()                                   # kein Reichweiten-Ergebnis
    rows = list(app.plan_rows)
    app.runs_to_plan()
    assert app.plan_rows == rows and "Reichweite" in app.status.get()

    app.v_run_value.set("2")
    app.v_run_unit.set("MBq")
    app.v_run_reserve.set("500")
    app.v_run_reserve_unit.set("kBq")
    app.compute_runs()
    served = app.result.n_served
    assert served >= 2
    app.runs_to_plan()
    assert len(app.plan_rows) == served
    assert all(r["unit"] == "MBq" and r["value"] == "2" for r in app.plan_rows)
    assert app.v_reserve.get() == "500" and app.v_reserve_unit.get() == "kBq"
    app.compute_plan()
    assert app.result.feasible

    app.v_run_value.set("1000")                          # reicht für keinen Durchlauf
    app.v_run_unit.set("GBq")
    app.compute_runs()
    rows = list(app.plan_rows)
    app.runs_to_plan()
    assert app.plan_rows == rows


def test_runs_limit_validated(app):
    for bad in ("0", "-3", "2,5"):
        app.v_run_max.set(bad)
        app.result = None
        app.compute_runs()
        assert app.result is None and "Höchstens" in app.status.get()


def test_decay_errors_clear_old_result(app):
    app.v_dec_time.set("14 d")
    app.compute_decay_at()
    assert app.v_dec_result.get()
    app.v_dec_time.set("-1e9 a")                         # exp-Überlauf
    app.compute_decay_at()
    assert app.v_dec_result.get() == "" and "darstellbar" in app.status.get()
    # weit in der Zukunft mit Referenzdatum: kein Absturz bei der Datumsausgabe
    app.v_dec_target.set("1e-300")
    app.v_dec_target_unit.set("Bq")
    app.compute_decay_until()
    assert "Bq" in app.v_dec_result.get()


def test_csv_export_ci(app, tmp_path, monkeypatch):
    target = tmp_path / "plan.csv"
    monkeypatch.setattr("activity_partitioning.gui.filedialog.asksaveasfilename",
                        lambda **_kw: str(target))
    app.compute_plan()
    app.v_unit.set("Ci*")
    app.export_csv()
    header = target.read_text(encoding="utf-8-sig").splitlines()[0]
    assert "mCi" in header


# --------------------------------------------------------------------------
# Ketten-Seite
# --------------------------------------------------------------------------

def test_chain_result_not_changed_by_molar_mass_field(app):
    panel = app.chain_panel
    panel.v_head.set("U-238")
    panel.load_chain()
    panel.v_amount.set("1")
    panel.v_amount_unit.set("g")
    panel.v_molar.set("U-238=238,05")
    panel.v_fw_closed.set(True)
    panel.v_times.set("1 a")
    panel.compute_forward()
    solution = panel.last["solution"]
    panel.v_molar.set("U-238=300")
    panel.compute_inverse()                              # scheitert (Annahmen nicht bestätigt)
    assert panel.last["solution"] is solution
    assert solution.chain.molar_mass("U-238") == 238.05
    panel.v_unit.set("MBq")
    panel.refresh_output()
    text = panel.txt_result.get("1.0", "end")
    assert "238,05 g/mol" in text and "300 g/mol" not in text


def test_chain_head_uncertainty_checked(app):
    panel = app.chain_panel
    panel.v_head.set("Mo-99")
    panel.load_chain()
    panel.v_task.set("verhaeltnis")
    panel._task_changed()
    panel.v_inv_closed.set(True)
    panel.v_inv_second.set(True)
    panel.v_member.set("Tc-99m")
    panel.v_head_value.set("100")
    for bad in ("200", "-5"):
        panel.v_head_unc.set(bad)
        panel.compute_inverse()
        assert "Unsicherheit" in app.status.get()


def test_chain_result_cleared_on_new_chain(app):
    panel = app.chain_panel
    panel.v_head.set("Mo-99")
    panel.load_chain()
    panel.v_fw_closed.set(True)
    panel.v_times.set("1 d")
    panel.compute_forward()
    assert panel.last is not None
    panel.v_head.set("Sr-90")
    panel.load_chain()
    assert panel.last is None
    assert panel.txt_result.get("1.0", "end").strip() == ""


# --------------------------------------------------------------------------
# Nuklid-Dialog
# --------------------------------------------------------------------------

def test_search_does_not_overwrite_open_form(app):
    from activity_partitioning.gui_nuclides import NuclideDialog
    dialog = NuclideDialog(app, pick=lambda name: None, purpose="Test")
    try:
        dialog.v_show_form.set(True)
        dialog._toggle_form()
        dialog.v_name.set("Xx-300")
        dialog.v_half.set("5 h")
        dialog.v_search.set("Tc")
        dialog.refresh()
        app.update()
        assert dialog.v_name.get() == "Xx-300" and dialog.v_half.get() == "5 h"
    finally:
        dialog.destroy()


def test_note_field_locked_for_central_nuclides(app):
    from activity_partitioning.gui_nuclides import NuclideDialog
    dialog = NuclideDialog(app)
    try:
        dialog.v_name.set("P-32")
        assert str(dialog.e_note.cget("state")) == "disabled"
        dialog.v_name.set("Xx-300")
        assert str(dialog.e_note.cget("state")) == "normal"
    finally:
        dialog.destroy()


# --------------------------------------------------------------------------
# Neuaufbau des Fensters und unerwartete Fehler
# --------------------------------------------------------------------------

@pytest.fixture
def dialogs(app, monkeypatch):
    """Dialoge nicht anzeigen, sondern merken; Rückfragen werden abgelehnt."""
    from activity_partitioning import gui
    shown = []
    monkeypatch.setattr(gui.messagebox, "askokcancel",
                        lambda title, text, **_kw: shown.append(text) and False)
    monkeypatch.setattr(gui.messagebox, "showerror",
                        lambda title, text, **kw: shown.append(text + kw.get("detail", "")))
    monkeypatch.setattr(app, "destroy", lambda: shown.append("zu"))
    yield shown
    monkeypatch.undo()


def test_database_change_asks_when_inputs_would_be_lost(app, dialogs, monkeypatch):
    from activity_partitioning import gui
    chosen = []
    monkeypatch.setattr(gui, "set_database_path", chosen.append)
    app.compute_plan()
    app.compute_decay_at()
    app.quiet = False
    app.v_amount.set("123")
    app.choose_database(automatic=True)
    assert len(dialogs) == 1 and "verloren" in dialogs[0]
    assert not chosen and not app.restart_requested


def test_language_change_asks_only_with_own_inputs(app, dialogs, monkeypatch):
    from activity_partitioning import gui
    monkeypatch.setattr(gui, "save_language", lambda _lang: None)
    app.compute_plan()
    app.quiet = False
    app.chain_panel.v_times.set("1 h")
    app.switch_language("en")
    assert len(dialogs) == 1 and app.restart_language is None and i18n.get_language() == "de"
    app.chain_panel.v_times.set("6 h; 24 h; 3 d")      # wie beim Start: nichts zu verlieren
    app.switch_language("en")
    assert dialogs[1:] == ["zu"] and app.restart_language == "en"


def test_unexpected_error_is_shown(app, dialogs, capsys):
    def fail():
        raise RuntimeError("Absicht")

    app.quiet = False
    app.after(0, fail)
    app.update()
    assert any("Absicht" in text for text in dialogs)
    assert "RuntimeError" in capsys.readouterr().err


def test_folder_per_task_survives_a_restart(tmp_path):
    """Tabelle und Bild merken sich getrennte Ordner; ein fehlender führt zum Elternordner."""
    from pathlib import Path

    from activity_partitioning import folders

    tables, images = tmp_path / "a" / "tabellen", tmp_path / "bilder"
    tables.mkdir(parents=True)
    images.mkdir()
    assert folders.start("table") == str(Path.home())
    i18n.save_language("en")
    folders.remember("table", tables / "plan.csv")
    folders.remember("image", images / "plan.png")
    assert (folders.start("table"), folders.start("image")) == (str(tables), str(images))
    tables.rmdir()
    assert folders.start("table") == str(tmp_path / "a")
    settings = json.loads(i18n.settings_path().read_text(encoding="utf-8"))
    assert settings["language"] == "en"                       # die übrigen Einstellungen bleiben

    i18n.settings_path().write_text("{kaputt", encoding="utf-8")
    folders.remember("table", images / "x.csv")               # beschädigte Datei bleibt unangetastet
    assert i18n.settings_path().read_text(encoding="utf-8") == "{kaputt"
    assert folders.start("table") == str(Path.home())
