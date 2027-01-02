"""Regressionstests zu den Korrekturen an nuclides.py, migration.py, selftest.py und __init__.py.

Alle Tests schreiben nur in temporäre Ordner (conftest.py).
"""

import json
import math
import tomllib
from pathlib import Path

import pytest
from nucdb import locate

import activity_partitioning
from activity_partitioning import migration, nuclides, selftest
from activity_partitioning.chains import DecayChain
from activity_partitioning.nuclides import NuclideDB, NuclideDBError, parse_decays

ROOT = Path(__file__).resolve().parent.parent
DAY = 86400.0


@pytest.fixture
def db(tmp_path):
    """NucDB mit eigener, leerer Ergänzungsdatenbank im Temp-Ordner."""
    return NuclideDB(overlay=tmp_path / "overlay")


def _legacy(entries) -> Path:
    path = nuclides.settings_path().with_name("nuclides.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


# --- Zerfallswege mit mehreren Zweigen -------------------------------------

def test_multi_branch_decays_of_central_nuclide_are_stored_as_entered(db):
    db.save_user_nuclide("Mo-99", half_life=None,
                         decays=parse_decays("Tc-99m: 0,8773; Tc-99: 0,1227"))
    assert dict(db.get("Mo-99").decays) == pytest.approx({"Tc-99m": 0.8773, "Tc-99": 0.1227})
    chain = DecayChain(db, "Mo-99")
    assert dict(chain.nuclides["Mo-99"].decays) == pytest.approx(
        {"Tc-99m": 0.8773, "Tc-99": 0.1227})
    assert db.get("Mo-99").note == "B-"                  # Zerfallsart aus Z und A


def test_multi_branch_decays_of_own_nuclide_are_stored_as_entered(db):
    db.save_user_nuclide("Ts-400", half_life="1 h", decays=parse_decays("Pb-208: 0,6; Pb-206: 0,4"))
    assert dict(db.get("Ts-400").decays) == pytest.approx({"Pb-208": 0.6, "Pb-206": 0.4})


def test_branching_sum_above_one_is_rejected_before_writing(db):
    with pytest.raises(NuclideDBError, match="mehr als 1"):
        db.plan_user_entry("P-32", half_life=None, decays=parse_decays("S-32: 0,8; Si-32: 0,8"))
    with pytest.raises(NuclideDBError, match="mehr als 1"):
        db.save_user_nuclide("P-32", half_life=None, decays=parse_decays("S-32: 0,8; Si-32: 0,8"))
    assert db.user_entries() == []
    assert dict(db.get("P-32").decays) == pytest.approx({"S-32": 1.0})


def test_decay_mode_from_z_and_a():
    assert nuclides.decay_mode("Mo-99", "Tc-99m") == "B-"
    assert nuclides.decay_mode("F-18", "O-18") == "B+"
    assert nuclides.decay_mode("Ra-226", "Rn-222") == "A"
    assert nuclides.decay_mode("Tc-99m", "Tc-99") == "IT"
    assert nuclides.decay_mode("Ra-224", "Pb-212") == nuclides.GENERIC_DECAY_MODE


def test_read_back_is_verified_and_rolled_back(db, monkeypatch):
    """Liefert NucDB nach dem Schreiben andere Anteile, wird nichts davon behalten."""
    # NucDB liest seit 1.8 alle eigenen Zweige richtig; die Abweichung wird deshalb vorgetäuscht.
    monkeypatch.setattr(nuclides, "_same_decays", lambda stored, expected: False)
    before = db.get("Mo-99").decays
    with pytest.raises(NuclideDBError, match="nicht gespeichert"):
        db.save_user_nuclide("Mo-99", half_life=None,
                             decays=parse_decays("Tc-99m: 0,8773; Tc-99: 0,1227"))
    assert db.get("Mo-99").decays == before and not db.has_user_entry("Mo-99")
    with pytest.raises(NuclideDBError, match="nicht gespeichert"):
        db.save_user_nuclide("Ts-400", half_life="1 h",
                             decays=parse_decays("Pb-208: 0,6; Pb-206: 0,4"))
    assert "Ts-400" not in db and db.user_entries() == []


# --- Speichern ohne halbe Einträge -----------------------------------------

def test_invalid_daughter_writes_nothing(db):
    central = db.get("P-32").half_life_s
    for daughter, message in (("Q-32", "kein gültiger Nuklidname"), ("Sn-150", "Tochter Sn-150"),
                              ("P-32", "in sich selbst")):
        with pytest.raises(NuclideDBError, match=message):
            db.save_user_nuclide("P-32", half_life="15 d", decays=parse_decays(daughter))
    with pytest.raises(NuclideDBError, match="kein gültiger Nuklidname"):
        db.save_user_nuclide("P-32", half_life="15 d", decays=parse_decays(": 0,5"))
    with pytest.raises(NuclideDBError, match="zwischen 0 und 1"):
        db.save_user_nuclide("P-32", half_life="15 d", decays=[("S-32", 0.0)])
    assert db.get("P-32").half_life_s == central and db.user_entries() == []


def test_invalid_half_life_and_molar_mass_are_rejected(db):
    with pytest.raises(NuclideDBError, match="positiv"):
        db.save_user_nuclide("P-32", half_life="-1 d")
    with pytest.raises(NuclideDBError, match="Molmasse"):
        db.save_user_nuclide("Ts-400", half_life="1 h", molar_mass=math.nan)
    assert db.user_entries() == []


def test_write_errors_become_nuclide_db_errors(db, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(db.db.user, "add_nuclide", denied)
    with pytest.raises(NuclideDBError, match="lässt sich nicht beschreiben"):
        db.save_user_nuclide("Ts-400", half_life="1 h")
    monkeypatch.undo()
    db.save_user_nuclide("Ts-400", half_life="1 h")
    monkeypatch.setattr(db.db.user, "remove_nuclide", denied)
    with pytest.raises(NuclideDBError, match="lässt sich nicht beschreiben"):
        db.remove_user_entry("Ts-400")


# --- weitere Fälle beim Speichern ------------------------------------------

def test_molar_mass_of_central_stable_nuclide(db):
    assert db.plan_user_entry("Pb-208", half_life=None, stable=True, molar_mass=207.98)
    db.save_user_nuclide("Pb-208", half_life=None, stable=True, molar_mass=207.98)
    assert db.get("Pb-208").stable and db.get("Pb-208").molar_mass == pytest.approx(207.98)
    with pytest.raises(NuclideDBError, match="stabil"):
        db.save_user_nuclide("Pb-208", half_life="1 d")
    with pytest.raises(NuclideDBError, match="stabil"):
        db.save_user_nuclide("P-32", half_life=None, stable=True)


def test_edit_of_duplicate_daughter_branch_is_a_change(db):
    nb = db.get("Nb-91").decays
    assert [d for d, _ in nb].count("Zr-91") == 2
    small = min(f for _, f in nb)
    decays = [("Zr-91", 0.5), ("Zr-91", small)]
    assert db.plan_user_entry("Nb-91", half_life=None, decays=decays)
    db.save_user_nuclide("Nb-91", half_life=None, decays=decays)
    assert sorted(f for _, f in db.get("Nb-91").decays) == pytest.approx(sorted([0.5, small]))
    with pytest.raises(NuclideDBError, match="Keine Änderung"):
        db.save_user_nuclide("Nb-91", half_life=None, decays=list(reversed(decays)))


def test_own_molar_mass_and_note_survive_editing(db):
    db.save_user_nuclide("Ts-400", half_life="1 h", molar_mass=400.123, note="Zertifikat 17")
    own = db.get("Ts-400")
    assert own.molar_mass == pytest.approx(400.123) and own.note == "Zertifikat 17"
    db.save_user_nuclide("Ts-400", half_life="2 h", note="Zertifikat 17")
    own = db.get("Ts-400")
    assert own.half_life_s == pytest.approx(7200) and own.molar_mass == pytest.approx(400.123)
    assert db.molar_mass_for("Ts-400")[0] == pytest.approx(400.123)


# --- NucDB-Fassung ----------------------------------------------------------

def test_version_tuple():
    assert nuclides._version_tuple("1.7.1") == (1, 7, 1)
    assert nuclides._version_tuple("1.4.0.dev3") == (1, 4, 0)
    assert nuclides._version_tuple("2.0rc1") == (2, 0)
    assert nuclides._version_tuple("?") == ()


@pytest.mark.parametrize("version, ok", [("1.3.9", False), ("1.1.0", False), ("", False),
                                         ("1.4.0", True), ("1.10.0", True), ("2.0", True)])
def test_nucdb_minimum_version(monkeypatch, version, ok):
    monkeypatch.setattr(nuclides._nucdb, "__version__", version)
    if ok:
        nuclides.check_nucdb_version()
        assert NuclideDB(overlay=False).get("P-32")
    else:
        with pytest.raises(NuclideDBError, match="zu alt"):
            NuclideDB(overlay=False)


def test_installed_nucdb_is_supported():
    nuclides.check_nucdb_version()


# --- Programmversion --------------------------------------------------------

def test_version_matches_pyproject():
    with open(ROOT / "pyproject.toml", "rb") as fh:
        version = tomllib.load(fh)["project"]["version"]
    assert activity_partitioning.__version__ == version


# --- Selbsttest ---------------------------------------------------------------

def test_selftest_opens_packaged_database_not_setting(tmp_path):
    nuclides.set_database_path(tmp_path / "gibt-es-nicht")
    with pytest.raises(NuclideDBError):
        NuclideDB(overlay=False)                       # die Einstellung zählt hier
    db = selftest.packaged_database()
    assert db.path.resolve() == Path(locate.PACKAGE_DATA).resolve()
    assert not db.can_write


def test_selftest_prints_skip(capsys):
    def skipped():
        raise selftest.Skipped("kein Bildschirm")
    assert selftest._check("Fenster", skipped)
    assert "skip    Fenster: kein Bildschirm" in capsys.readouterr().out


def test_selftest_window_without_display_is_skip(monkeypatch, capsys):
    import sys
    if sys.platform == "win32":
        pytest.skip("Windows hat immer einen Bildschirm")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert selftest.main() == 0
    out = capsys.readouterr().out
    assert "skip    Fenster" in out and "ok      Fenster" not in out
    assert str(Path(locate.PACKAGE_DATA)) in out


def test_tests_never_see_nucoffice_database(tmp_path):
    assert all(str(p).startswith(str(tmp_path)) for p in locate.nucoffice_candidates())
    assert Path(locate.find_database()).resolve() == Path(locate.PACKAGE_DATA).resolve()


# --- Übernahme alter Dateien -------------------------------------------------

@pytest.mark.parametrize("content", [
    [{"name": "Pb-250"}],                                   # kein Objekt
    {"nuklide": {"name": "Pb-250"}},                        # keine Liste
])
def test_migration_of_malformed_file_reports_problem(db, content):
    legacy = _legacy(content)
    message = migration.migration_message(db)
    assert "nicht lesbar" in message and legacy.exists()


def test_migration_of_malformed_entries_reports_problem(db):
    legacy = _legacy({"nuklide": [
        {"name": "Pb-250", "halbwertszeit": None, "einheit": "a"},
        {"name": "Pb-251", "halbwertszeit": 2.0, "zerfaelle": [{"tochter": "Pb-206",
                                                                 "anteil": None}]},
        {"name": "Pb-252", "halbwertszeit": 2.0, "einheit": "Jahre"},
        {"name": "Pb-253"},
        "Unsinn",
        {"name": "Au-250", "stabil": True},
    ]})
    done, problems, _differences = migration.migrate(db)
    assert done == ["Au-250"]
    text = "\n".join(problems)
    for name in ("Pb-250", "Pb-251", "Pb-252", "Pb-253", "#5"):
        assert name in text
    assert legacy.exists()                                   # beim nächsten Start wieder


def test_migration_with_disabled_overlay_says_so():
    legacy = _legacy({"nuklide": [{"name": "Ts-500", "halbwertszeit": 1.0, "einheit": "d"}]})
    message = migration.migration_message(NuclideDB(overlay=False))
    assert "abgeschaltet" in message and "nicht mehr benötigt" not in message
    assert legacy.exists()


def test_migration_reports_own_values_of_known_nuclides(db):
    legacy = _legacy({"nuklide": [
        {"name": "P-32", "halbwertszeit": 14.0, "einheit": "d"},        # eigener Wert
        {"name": "P-33", "halbwertszeit": 25.37, "einheit": "d"},       # Datenquelle
        {"name": "Pb-206", "halbwertszeit": 1.0, "einheit": "a"},       # in NucDB stabil
    ]})
    message = migration.migration_message(db)
    assert "P-32" in message and "Pb-206" in message and "P-33" not in message
    assert "nicht mehr benötigt" in message
    assert not legacy.exists()                                 # nichts zu übernehmen
    assert db.user_entries() == []


def test_migration_keeps_multiple_branches(db):
    _legacy({"nuklide": [
        {"name": "Pb-250", "halbwertszeit": 2.0, "einheit": "a",
         "zerfaelle": [{"tochter": "Pb-206", "anteil": 0.6}, {"tochter": "Pb-208", "anteil": 0.4}]},
    ]})
    done, problems, _ = migration.migrate(db)
    assert done == ["Pb-250"] and not problems
    assert dict(db.get("Pb-250").decays) == pytest.approx({"Pb-206": 0.6, "Pb-208": 0.4})
