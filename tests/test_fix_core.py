"""Regressionstests für die Korrekturen in Rechenkern, Einheiten, Zeitpunkten, Bericht,
Kommandozeile und Diagrammen (Gruppe "core")."""

import csv
import math
import time
from datetime import datetime

import pytest

from activity_partitioning import core, i18n
from activity_partitioning.cli import main as cli
from activity_partitioning.cli_names import language_first
from activity_partitioning.core import (
    PlanError, Request, Stock, max_runs, required_activity, solve_plan,
)
from activity_partitioning.nuclides import shared_database
from activity_partitioning.report import summary_lines, table_rows
from activity_partitioning.schedule import (
    elapsed_seconds, format_offset, format_timepoint, parse_timepoint, shift_datetime,
)
from activity_partitioning.units import (
    UnitError, activity_unit, parse_duration, parse_number, parse_quantity, parse_volume,
)

DAY = 86400.0
HOUR = 3600.0


def nuclide(name):
    return shared_database().get(name)


@pytest.fixture
def berlin(monkeypatch):
    """Lokale Zeitzone Europe/Berlin (mit Sommerzeit) für die Dauer eines Tests."""
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset fehlt (Windows)")
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


# --------------------------------------------------------------------------
# Einheiten
# --------------------------------------------------------------------------

def test_millibecquerel_is_its_own_unit():
    # mBq ist Millibecquerel (1e-3 Bq), nicht MBq – früher um 10⁹ verwechselt
    assert parse_quantity("10 mBq").value == pytest.approx(0.01)
    assert parse_quantity("10 MBq").value == pytest.approx(1e7)


@pytest.mark.parametrize("text", ["1 mbq", "1 MCi", "1 PCi", "1 Mmol", "1 Mg", "1 MM",
                                  "1 m"])
def test_prefix_case_is_not_guessed(text):
    with pytest.raises(UnitError, match="Präfix"):
        parse_quantity(text)


def test_prefix_case_error_names_known_unit():
    with pytest.raises(UnitError, match="mCi"):
        parse_quantity("1 MCi")
    with pytest.raises(UnitError):
        parse_volume("2 ML")


@pytest.mark.parametrize("text, value", [
    ("10 kbq", 1e4), ("1 GBQ", 1e9), ("1 tbq", 1e12), ("1 MBq", 1e6), ("2 mm", 2e-3),
    ("1 Mol", 1.0), ("1 uCi", 3.7e4),
])
def test_unambiguous_case_variants_still_work(text, value):
    assert parse_quantity(text).value == pytest.approx(value)


def test_one_letter_aliases_are_case_sensitive():
    with pytest.raises(UnitError):
        parse_duration("5 M")          # nicht Minute
    with pytest.raises(UnitError):
        parse_duration("5 T")          # nicht Tag
    assert parse_duration("5 m") == 300
    assert parse_duration("3 Tage") == 3 * DAY
    assert parse_duration("2 Std") == 2 * HOUR


@pytest.mark.parametrize("text", ["nan", "inf", "-inf", "1_000", "1e999", "infinity"])
def test_parse_number_rejects_non_numbers(text):
    with pytest.raises(UnitError):
        parse_number(text)


def test_unicode_minus_round_trip():
    assert parse_number("−2,5") == -2.5
    assert parse_duration("−3 d") == -3 * DAY
    shown = format_offset(-3 * DAY)
    assert shown.startswith("−")
    assert parse_timepoint(shown) == -3 * DAY


def test_activity_unit_validation():
    assert activity_unit("kbq") == "kBq"
    assert activity_unit("ci*") == "Ci*"
    with pytest.raises(UnitError, match="Aktivitätseinheit"):
        activity_unit("xyz")


# --------------------------------------------------------------------------
# Zeitpunkte
# --------------------------------------------------------------------------

def test_daylight_saving_time_is_real_elapsed_time(berlin):
    ref = datetime(2026, 3, 28, 12, 0)
    assert parse_timepoint("29.03.2026 12:00", ref) == 23 * HOUR
    assert parse_timepoint("30.03.2026 12:00", ref) == 47 * HOUR
    assert elapsed_seconds(datetime(2026, 10, 24, 12), datetime(2026, 10, 25, 12)) == 25 * HOUR
    assert shift_datetime(ref, 23 * HOUR) == datetime(2026, 3, 29, 12, 0)
    assert format_timepoint(23 * HOUR, ref) == "29.03.2026 12:00"


def test_dates_out_of_range_fall_back_to_offsets():
    ref = datetime(2026, 1, 1)
    assert shift_datetime(ref, 1e13) is None
    assert shift_datetime(datetime(1, 1, 1), -10) is None
    assert format_timepoint(1e13, ref) == format_offset(1e13)
    assert format_timepoint(-1e12, ref) == format_offset(-1e12)


def test_duration_error_is_not_swallowed():
    with pytest.raises(UnitError, match="mehrdeutig"):
        parse_timepoint("1.500 d")
    with pytest.raises(UnitError, match="Zeiteinheit"):
        parse_timepoint("5 Foo")


def test_far_future_rows_do_not_crash():
    stock = Stock(nuclide("U-238"), 1e6, reference=datetime(2026, 1, 1))
    result = max_runs(stock, 1.0, 0.0, 10 * 365.2422 * DAY, limit=1000)
    rows = table_rows(result)
    assert rows[-1][1].startswith("+")          # relative Zeit statt Datum
    assert stock.datetime_of(1e13) is None


# --------------------------------------------------------------------------
# Rechenkern
# --------------------------------------------------------------------------

def test_shares_are_kept_when_fixed_withdrawals_use_everything():
    stock = Stock(nuclide("P-32"), 1e9)
    result = solve_plan(stock, [Request.fixed(0, 2e9), Request.share(DAY), Request.share(2 * DAY)])
    assert len(result.withdrawals) == 3
    shares = [w for w in result.withdrawals if w.is_share]
    assert len(shares) == 2 and all(not w.ok and w.activity == 0 for w in shares)
    assert not result.feasible and result.n_served == 0
    assert any("Gedeckte Entnahmen: 0 von 3" in line for line in summary_lines(result))


def test_zero_shares_keep_their_place_between_fixed_withdrawals():
    stock = Stock(nuclide("P-32"), 1e6)
    result = solve_plan(stock, [Request.fixed(0, 0.6e6), Request.share(DAY),
                                Request.fixed(2 * DAY, 0.6e6)])
    first, share, last = result.withdrawals
    assert first.ok and not share.ok and share.activity == 0 and not last.ok
    assert result.total_withdrawn == pytest.approx(0.6e6)


def test_max_runs_first_run_not_covered():
    stock = Stock(nuclide("P-32"), 1e9)
    result = max_runs(stock, 2e9, 0, 7 * DAY, reserve=1e8)
    assert not result.feasible
    assert result.shortfall_ref == pytest.approx(2e9 + 1e8 - 1e9)
    assert any("ACHTUNG" in line for line in summary_lines(result))


def test_max_runs_capped_by_limit_and_max_runs(monkeypatch):
    stock = Stock(nuclide("P-32"), 10e6)
    assert max_runs(stock, 100e3, 0, 7 * DAY, limit=3).capped
    assert not max_runs(stock, 100e3, 0, 7 * DAY).capped
    assert not max_runs(stock, 6e6, 0, 7 * DAY, limit=1).capped    # 2. Lauf ginge nicht
    monkeypatch.setattr(core, "MAX_RUNS", 5)
    result = max_runs(stock, 1e3, 0, 7 * DAY, limit=200_000)
    assert result.n_served == 5 and result.capped
    for bad in (0, -5):
        with pytest.raises(PlanError):
            max_runs(stock, 1e3, 0, 7 * DAY, limit=bad)


def test_far_past_time_is_a_plan_error():
    stock = Stock(nuclide("F-18"), 1e9)
    with pytest.raises(PlanError, match="vor dem"):
        solve_plan(stock, [Request.fixed(-2000 * nuclide("F-18").half_life_s, 1.0)])


def test_required_activity_rejects_negative_reserve():
    with pytest.raises(PlanError):
        required_activity(nuclide("F-18"), [Request.fixed(0, 1e6)], reserve=-0.5e6)


def test_non_finite_inputs_rejected():
    with pytest.raises(PlanError):
        Request.fixed(math.nan, 1.0)
    with pytest.raises(PlanError):
        Request.share(math.inf)
    with pytest.raises(PlanError):
        Stock(nuclide("P-32"), 1e6, volume=math.inf)


def test_particle_count_with_carrier_is_rejected():
    n = nuclide("P-32")
    with pytest.raises(PlanError, match="Teilchenzahl"):
        Stock.from_quantity(n, "1e12 Teilchen", specific_activity=1e12)
    assert Stock.from_quantity(n, "1e12 Teilchen").activity == pytest.approx(n.decay_constant * 1e12)


def test_reserve_line_refers_to_the_remainder_time():
    stock = Stock(nuclide("F-18"), 1e9)
    result = solve_plan(stock, [Request.share(0), Request.share(3600)], reserve=1e6, reserve_time=0)
    lines = summary_lines(result)
    rest = next(line for line in lines if line.startswith("Rest nach letzter Entnahme"))
    reserve = next(line for line in lines if "Reserve" in line)
    rest_value = rest.rsplit(": ", 1)[1]
    # Die Reserve (1 MBq bei t = 0) ist bis zum Rest-Zeitpunkt zerfallen und gleich dem Rest
    assert f"davon geforderte Reserve: {rest_value} (= 1 MBq bei 0)" == reserve.strip()


def test_uncovered_reserve_is_not_reported_as_part_of_the_rest():
    stock = Stock(nuclide("P-32"), 1e6)
    result = solve_plan(stock, [Request.share(DAY), Request.share(2 * DAY)], reserve=5e6)
    assert any("nicht gedeckt" in line and "Reserve" in line for line in summary_lines(result))
    assert not any("davon geforderte Reserve" in line for line in summary_lines(result))


# --------------------------------------------------------------------------
# Kommandozeile
# --------------------------------------------------------------------------

P32 = ["-n", "P-32", "-m", "1 MBq"]


def test_split_exit_code_when_infeasible(capsys):
    assert cli(["aufteilen", *P32, "--zeiten", "1 d", "2 d", "--reserve", "5 MBq"]) == 1
    assert "Gedeckte Entnahmen: 0 von 2" in capsys.readouterr().out


def test_decay_csv(tmp_path, capsys):
    target = tmp_path / "z.csv"
    assert cli(["zerfall", *P32, "--nach", "1 d", "--bis", "500 kBq", "-e", "kBq",
                "--csv", str(target)]) == 0
    with open(target, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    assert rows[0][3] == "Aktivität / kBq"
    assert rows[1][0] == "1 d" and float(rows[1][3]) == pytest.approx(952.6, rel=1e-3)
    assert float(rows[2][3]) == pytest.approx(500.0)
    assert cli(["zerfall", *P32, "--csv", str(target)]) == 2        # vorhanden, ohne --erzwingen
    assert cli(["zerfall", *P32, "--csv", str(target), "--erzwingen"]) == 0
    with open(target, encoding="utf-8-sig", newline="") as fh:
        assert len(list(csv.reader(fh))) == 12                      # Übersicht 0 ... 10 T½


def test_plot_without_extension_and_overwrite_check(tmp_path, capsys):
    pytest.importorskip("matplotlib")
    base = tmp_path / "plan"
    assert cli(["aufteilen", *P32, "--zeiten", "1 d", "--plot", str(base)]) == 0
    assert (tmp_path / "plan.png").exists() and not base.exists()
    assert str(tmp_path / "plan.png") in capsys.readouterr().out
    assert cli(["aufteilen", *P32, "--zeiten", "1 d", "--plot", str(base)]) == 2
    assert "plan.png" in capsys.readouterr().err


def test_unsupported_plot_format_is_an_input_error(tmp_path, capsys):
    pytest.importorskip("matplotlib")
    assert cli(["aufteilen", *P32, "--zeiten", "1 d", "--plot", str(tmp_path / "x.xyz")]) == 2
    out, err = capsys.readouterr()
    assert "xyz" in err and "Gedeckte" not in out


def test_unexpected_exception_exit_code(monkeypatch, capsys):
    from activity_partitioning import cli as cli_module

    def boom(args):
        raise RuntimeError("kaputt")
    monkeypatch.setattr(cli_module, "cmd_zerfall", boom)
    assert cli(["zerfall", *P32]) == 2
    assert "RuntimeError" in capsys.readouterr().err


def test_unknown_output_unit(capsys):
    assert cli(["zerfall", *P32, "-e", "xyz"]) == 2
    assert "Aktivitätseinheit" in capsys.readouterr().err


def test_target_above_initial_activity(capsys):
    assert cli(["zerfall", *P32, "--bis", "2 MBq", "-r", "2026-01-01"]) == 0
    out = capsys.readouterr().out
    assert "vor dem Referenzzeitpunkt" in out and "-14" not in out


def test_runs_limit(capsys):
    args = ["reichweite", "-n", "P-32", "-m", "10 MBq", "--je", "100 kBq", "--intervall", "7 d"]
    assert cli([*args, "--max", "3"]) == 0
    out = capsys.readouterr().out
    assert "Obergrenze" in out and "reicht für weitere" in out
    assert cli([*args, "--max", "-5"]) == 2
    assert cli(["reichweite", *P32, "--je", "2 MBq", "--intervall", "7 d"]) == 1


def test_language_option_after_command(capsys):
    assert language_first(["aufteilen", "--lang", "en", "-n", "P-32"]) == \
        ["--lang", "en", "aufteilen", "-n", "P-32"]
    assert language_first(["split", "--lang=en", "--", "--lang"]) == ["--lang=en", "split", "--", "--lang"]
    assert cli(["aufteilen", *P32, "--zeiten", "1 d", "--lang", "en"]) == 0
    assert "Covered withdrawals" in capsys.readouterr().out
    i18n.set_language("de")


def test_empty_share_weight_and_ignored_options(capsys):
    assert cli(["plan", *P32, "--anteil", "14 d="]) == 2
    assert "Gewicht" in capsys.readouterr().err
    assert cli(["plan", *P32, "--anteil", "14 d", "--je", "1 kBq"]) == 0
    assert "--je" in capsys.readouterr().err
    assert cli(["aufteilen", *P32, "--zeiten", "1 d", "--start", "3 d"]) == 0
    assert "--start" in capsys.readouterr().err


# --------------------------------------------------------------------------
# Diagramme
# --------------------------------------------------------------------------

def test_plot_ylim_includes_failed_requests():
    pytest.importorskip("matplotlib")
    from activity_partitioning.plotting import plot_plan
    stock = Stock(nuclide("P-32"), 1e6)
    result = solve_plan(stock, [Request.fixed(DAY, 5e6)])
    for log in (False, True):
        ax = plot_plan(result, unit="kBq", log=log).axes[0]
        assert ax.get_ylim()[1] > 5000


def test_plot_far_future_uses_relative_axis():
    pytest.importorskip("matplotlib")
    from activity_partitioning.plotting import plot_plan
    from activity_partitioning.core import PlanResult
    stock = Stock(nuclide("C-14"), 1e6, reference=datetime(2026, 1, 1))
    ax = plot_plan(PlanResult(stock, ())).axes[0]
    assert "Datum" not in ax.get_xlabel()
    near = Stock(nuclide("P-32"), 1e6, reference=datetime(2026, 1, 1))
    assert plot_plan(PlanResult(near, ())).axes[0].get_xlabel() == "Datum"


def test_plot_date_axis_follows_daylight_saving(berlin):
    pytest.importorskip("matplotlib")
    from matplotlib import dates as mdates
    from activity_partitioning.plotting import _time_axis
    ref = datetime(2026, 3, 28, 12, 0)
    to_x, to_t, use_dates = _time_axis(ref, 0.0, 2 * DAY, 3600.0)
    assert use_dates
    assert float(to_x(23 * HOUR)) == pytest.approx(mdates.date2num(datetime(2026, 3, 29, 12)))
    assert float(to_t(mdates.date2num(datetime(2026, 3, 29, 12)))) == pytest.approx(23 * HOUR)


def test_auto_time_end_zero_and_chain_plot():
    pytest.importorskip("matplotlib")
    from activity_partitioning.chains import DecayChain
    from activity_partitioning.plotting import auto_time_end, plot_chain
    assert auto_time_end([0.0]) == 0.0
    chain = DecayChain(shared_database(), "Sr-90")
    solution = chain.solve({"Sr-90": 1e15})
    ax = plot_chain(solution, auto_time_end([0.0]), marks=[0.0]).axes[0]
    low, high = ax.get_xlim()
    assert low == 0 and high > 1          # Standardzeitraum statt einer Achse der Breite 0


def test_plot_inverse_marks_measurement_once():
    pytest.importorskip("matplotlib")
    from activity_partitioning.chains import DecayChain, age_from_initial
    from activity_partitioning.plotting import plot_inverse
    chain = DecayChain(shared_database(), "Mo-99")
    result = age_from_initial(chain, "Tc-99m", 300e6, 1e9)
    assert len(result.solutions) == 2
    fig = plot_inverse(result, "Tc-99m", 300e6, measured_at=datetime(2026, 11, 10, 12))
    diamonds = [line for line in fig.axes[0].lines
                if line.get_marker() == "D" and len(line.get_xdata()) == 1]
    assert len(diamonds) == 1


def test_bedarf_with_volume_gives_pipetting_volumes(capsys):
    # bedarf --volumen: Pipettiervolumina und Konzentration der benötigten Lösung
    assert cli(["--lang", "de", "bedarf", "-n", "P-32", "--intervall", "7 d", "--anzahl", "3",
                "--je", "1 MBq", "-V", "500 µL"]) == 0
    out = capsys.readouterr().out
    assert "Volumen V₀:        500 µL" in out
    assert "µL" in out.split("Status", 1)[1]          # Pipettiervolumen je Entnahme
    assert "Restvolumen" in out


def test_bedarf_with_specific_activity_is_carrier_added(capsys):
    assert cli(["--lang", "de", "bedarf", "-n", "P-32", "--intervall", "7 d", "--anzahl", "2",
                "--je", "1 MBq", "-V", "500 µL", "--spez-aktivitaet", "10 GBq/mmol"]) == 0
    out = capsys.readouterr().out
    assert "geträgert, spez. Aktivität 10 GBq/mmol" in out
    assert "Standardatomgewicht" in out               # Molmasse des Elements, nicht des Nuklids
