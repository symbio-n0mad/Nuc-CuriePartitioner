"""Regressionstests für die Korrekturen an Zerfallsketten (Gruppe "chains").

Gleiche Halbwertszeiten (exakte entartete Bateman-Lösung), Gleichgewichte bei
gleichen Halbwertszeiten, Ketten ohne radioaktive Töchter, Datumsüberlauf in
der Rückrechnung, Prüfung der Messunsicherheit, CSV-Einheit und das Erkennen
numerisch negativer Ergebnisse.
"""

import math
from datetime import datetime
from decimal import Decimal

import pytest

from activity_partitioning.chain_report import (
    csv_unit, forward_tables, inverse_lines, write_forward_csv,
)
from activity_partitioning.chains import (
    ChainError, ChainSolution, DecayChain, InverseResult, AgeEstimate, age_from_initial,
    age_from_ratio, build_initial, initial_equilibrium, members_in_equilibrium,
)
from activity_partitioning.cli import main as cli
from activity_partitioning.nuclides import Nuclide, NuclideDB
from activity_partitioning.report import csv_format

DAY = 86400.0
YEAR = 365.2422 * DAY


class DictSource:
    """Kleine Datenquelle aus einem Dict (künstliche Ketten)."""

    def __init__(self, *nuclides):
        self.data = {n.name: n for n in nuclides}

    def __contains__(self, name):
        return name in self.data

    def get(self, name):
        if name not in self.data:
            raise KeyError(name)
        return self.data[name]


def _n(name, half_life_d, *decays):
    return Nuclide(name, half_life_d, "d", decays=tuple(decays))


@pytest.fixture(scope="module")
def db():
    return NuclideDB(overlay=False)


@pytest.fixture
def equal_five():
    """A → B → C → D → E → F (stabil), alle T½ = 1 d."""
    return DictSource(_n("Aa-1", 1, ("Bb-1", 1)), _n("Bb-1", 1, ("Cc-1", 1)),
                      _n("Cc-1", 1, ("Dd-1", 1)), _n("Dd-1", 1, ("Ee-1", 1)),
                      _n("Ee-1", 1, ("Ff-1", 1)), Nuclide.stable_nuclide("Ff-1"))


def test_many_equal_half_lives_are_exact(equal_five):
    # exakt: N_k(t) = N0 (λt)^(k-1)/(k-1)! e^(-λt)  (Poisson-Form)
    chain = DecayChain(equal_five, "Aa-1")
    solution = chain.solve({"Aa-1": 1.0})
    lam = math.log(2) / DAY
    for t in (0.0, 0.3 * DAY, 3 * DAY, 40 * DAY):
        x = lam * t
        for k, name in enumerate(["Aa-1", "Bb-1", "Cc-1", "Dd-1", "Ee-1"]):
            expected = x ** k / math.factorial(k) * math.exp(-x)
            assert solution.atoms(name, t) == pytest.approx(expected, rel=1e-12, abs=1e-300), (name, t)
        # Erhaltung der Teilchenzahl
        assert sum(solution.atoms(n, t) for n in chain.members) == pytest.approx(1.0, rel=1e-12)
    # früher: D = 0,1 und E = 2e38 bei t = 3 d
    assert solution.atoms("Dd-1", 3 * DAY) == pytest.approx(0.18732636674377, rel=1e-12)
    assert solution.atoms("Ee-1", 3 * DAY) == pytest.approx(0.09738355721474, rel=1e-12)


def test_equal_half_lives_with_branches_match_matrix_exponential():
    mp = pytest.importorskip("mpmath")
    mp.mp.dps = 50
    source = DictSource(
        _n("Aa-1", 2, ("Bb-1", 0.3), ("Cc-1", 0.7)), _n("Bb-1", 2, ("Dd-1", 1)),
        _n("Cc-1", 0.5, ("Dd-1", 1)), _n("Dd-1", 2, ("Ee-1", 0.5), ("Gg-1", 0.5)),
        _n("Ee-1", 0.5, ("Ff-1", 1)), _n("Gg-1", 7, ("Ff-1", 1)), Nuclide.stable_nuclide("Ff-1"))
    chain = DecayChain(source, "Aa-1")
    initial = {"Aa-1": 1e6, "Cc-1": 3e5, "Ee-1": 1e4}
    solution = chain.solve(initial)
    names = chain.members
    index = {n: i for i, n in enumerate(names)}
    a = mp.zeros(len(names), len(names))
    for name in names:
        nuclide = chain.nuclides[name]
        if nuclide.stable:
            continue
        lam = mp.log(2) / mp.mpf(repr(nuclide.half_life_s))
        a[index[name], index[name]] -= lam
        for daughter, fraction in nuclide.decays:
            a[index[daughter], index[name]] += mp.mpf(repr(fraction)) * lam
    x0 = mp.matrix([mp.mpf(initial.get(n, 0.0)) for n in names])
    for t in (0.01 * DAY, DAY, 5 * DAY, 60 * DAY):
        x = mp.expm(a * t) * x0
        for name in names:
            assert solution.atoms(name, t) == pytest.approx(float(x[index[name]]), rel=1e-12), name


def test_equal_half_life_parent_daughter_has_no_equilibrium():
    source = DictSource(_n("Aa-1", 1, ("Bb-1", 1)), _n("Bb-1", 1, ("Cc-1", 1)),
                        _n("Cc-1", 0.01, ("Dd-1", 1)), Nuclide.stable_nuclide("Dd-1"))
    chain = DecayChain(source, "Aa-1")
    ratios = chain.equilibrium_ratios()
    # früher: Verhältnis ≈ 1e40 statt "kein Gleichgewicht"
    assert ratios["Aa-1"] == 1.0 and ratios["Bb-1"] is None and ratios["Cc-1"] is None
    assert chain.equilibrium_time() is None
    with pytest.raises(ChainError, match="kein Gleichgewicht"):
        initial_equilibrium(chain, "1 MBq")
    with pytest.raises(ChainError, match="kein Gleichgewicht"):
        members_in_equilibrium(chain, "Bb-1", 1.0)
    # A_B/A_A = λ t wächst linear
    solution = chain.solve({"Aa-1": 1.0})
    t = 2 * DAY
    assert (solution.activity("Bb-1", t) / solution.activity("Aa-1", t)
            == pytest.approx(math.log(2) / DAY * t, rel=1e-12))


def test_equal_daughters_behind_longer_parent_keep_equilibrium():
    source = DictSource(_n("Aa-1", 100, ("Bb-1", 1)), _n("Bb-1", 1, ("Cc-1", 1)),
                        _n("Cc-1", 1, ("Dd-1", 1)), Nuclide.stable_nuclide("Dd-1"))
    chain = DecayChain(source, "Aa-1")
    ratios = chain.equilibrium_ratios()
    factor = 100 / 99                                      # λ_B / (λ_B − λ_A)
    assert ratios["Bb-1"] == pytest.approx(factor, rel=1e-12)
    assert ratios["Cc-1"] == pytest.approx(factor ** 2, rel=1e-12)
    solution = chain.solve(build_initial(chain, "1 MBq", "gleichgewicht"))
    for t in (0.0, 3 * DAY, 50 * DAY):
        head = solution.activity("Aa-1", t)
        assert solution.activity("Cc-1", t) / head == pytest.approx(factor ** 2, rel=1e-9)


def test_real_equal_half_lives(db):
    if "Ir-172" not in db or "Re-168" not in db:
        pytest.skip("Ir-172/Re-168 nicht in NucDB")
    chain = DecayChain(db, "Ir-172")
    if chain.nuclides["Ir-172"].half_life_s != chain.nuclides["Re-168"].half_life_s:
        pytest.skip("Halbwertszeiten in dieser NucDB-Version verschieden")
    assert chain.equilibrium_ratios()["Re-168"] is None          # früher 2e38


def test_equilibrium_without_radioactive_daughters(db, capsys):
    chain = DecayChain(db, "H-3")
    result = members_in_equilibrium(chain, "H-3", 1e3)          # früher ValueError aus max()
    assert result.activities == {"H-3": pytest.approx(1e3)}
    assert result.min_age is None
    assert not any("Transientes" in w or "Mindestalter" in w for w in result.warnings)
    assert cli(["rueckrechnung", "-n", "H-3", "--gemessen", "H-3=1 kBq", "--gleichgewicht"]) == 0
    assert "1 kBq" in capsys.readouterr().out


def test_transient_warning_only_from_members_in_equilibrium(db):
    pu = DecayChain(db, "Pu-241")
    result = members_in_equilibrium(pu, "U-237", 1.0)
    # Am-241 (432 a) kommt nie ins Gleichgewicht und darf die Warnung nicht auslösen
    assert not any("Transientes" in w for w in result.warnings)
    mo = members_in_equilibrium(DecayChain(db, "Mo-99"), "Tc-99m", 1.0)
    assert any("Transientes" in w for w in mo.warnings)


def test_inverse_date_before_year_one_does_not_overflow(db, capsys):
    chain = DecayChain(db, "U-238")
    estimate = AgeEstimate(7.5e4 * YEAR, 7e4 * YEAR, 8e4 * YEAR, {"U-238": 1.0}, 1.0)
    result = InverseResult(chain, (estimate,), relative_uncertainty=0.02)
    lines = inverse_lines(result, measured_at=datetime(2026, 1, 1))
    assert any("Zeitpunkt 0 (Abtrennung): vor dem Jahr 1" in line for line in lines)
    # kurze Zeiten weiterhin als Datum
    short = InverseResult(chain, (AgeEstimate(DAY, DAY, DAY, {"U-238": 1.0}, 1.0),))
    lines = inverse_lines(short, measured_at=datetime(2026, 1, 10, 12, 0))
    assert any("Zeitpunkt 0 (Abtrennung): " in line and "2026" in line for line in lines)
    # dokumentiertes Beispiel der Th-230/U-Datierung mit Messzeit
    code = cli(["rueckrechnung", "-n", "U-238", "--gemessen", "Th-230=0,5 Bq", "--mutter", "1 Bq",
                "--abgetrennt", "Th", "--unsicherheit", "2", "--messzeit", "01.01.2026"])
    assert code == 0 and "vor dem Jahr 1" in capsys.readouterr().out


def test_forward_tables_far_future_dates(db):
    chain = DecayChain(db, "U-238")
    solution = chain.solve({"U-238": 1e20})
    headers, _, _ = forward_tables(solution, [0.0, 1e5 * YEAR], datetime(2026, 1, 1))
    assert headers[1].startswith("01.01.2026") or "2026" in headers[1]
    assert headers[2].startswith("+")                           # relative Zeit statt Überlauf


def test_uncertainty_is_validated(db, capsys):
    base = ["rueckrechnung", "-n", "Mo-99", "--gemessen", "Tc-99m=550 MBq"]
    for value in ("-5", "100", "150"):
        assert cli(base + ["--mutter", "900 MBq", "--unsicherheit", value]) == 2
        assert "Unsicherheit muss zwischen 0 und 100 %" in capsys.readouterr().err
        assert cli(base + ["--gleichgewicht", "--unsicherheit", value]) == 2
        capsys.readouterr()
    assert cli(base + ["--mutter", "900 MBq", "--unsicherheit-mutter", "-1"]) == 2
    capsys.readouterr()
    chain = DecayChain(db, "Mo-99")
    with pytest.raises(ChainError, match="Unsicherheit"):
        age_from_ratio(chain, "Tc-99m", 5.5e8, 9e8, 1.2)        # z. B. 80 % ⊕ 80 %
    with pytest.raises(ChainError, match="Unsicherheit"):
        age_from_initial(chain, "Tc-99m", 5.5e8, 1e9, -0.05)
    with pytest.raises(ChainError, match="Unsicherheit"):
        members_in_equilibrium(chain, "Tc-99m", 5.5e8, float("nan"))


def test_csv_unit_keeps_curie_family(db, tmp_path):
    assert csv_unit("Ci*") == "Ci" and csv_unit("Bq*") == "Bq" and csv_unit(None) == "Bq"
    assert csv_unit("mCi") == "mCi"
    with pytest.raises(ChainError):
        csv_unit("furlong")
    chain = DecayChain(db, "Mo-99")
    solution = chain.solve({"Mo-99": 1e9 / chain.lam("Mo-99")})
    path = tmp_path / "k.csv"
    write_forward_csv(solution, [0.0], str(path), unit="Ci*")
    text = path.read_text(encoding="utf-8-sig")
    assert "A(Mo-99) / Ci" in text
    delimiter, _ = csv_format()
    row = text.splitlines()[1].split(delimiter)
    assert float(row[2].replace(",", ".")) == pytest.approx(1e9 / 3.7e10, rel=1e-5)
    assert cli(["toechter", "-n", "Mo-99", "-m", "1 GBq", "--nach", "6 h", "-e", "Ci*",
                "--csv", str(tmp_path / "c.csv")]) == 0
    assert "/ Ci" in (tmp_path / "c.csv").read_text(encoding="utf-8-sig")


def test_significant_negative_results_raise(db):
    chain = DecayChain(db, "Sr-90")
    good = chain.solve({"Sr-90": 1e15})
    # Rundungsrauschen bei t = 0 (Tochter exakt null) bleibt 0, kein Fehler
    assert good.atoms("Y-90", 0.0) == 0.0
    broken = {k: {j: list(p) for j, p in row.items()} for k, row in good.coeff.items()}
    broken["Y-90"]["Y-90"][0] -= Decimal(10) ** 15             # deutlich negativ bei t = 0
    solution = ChainSolution(chain, broken)
    with pytest.raises(ChainError, match="Numerischer Fehler"):
        solution.atoms("Y-90", 0.0)
    with pytest.raises(ChainError, match="Numerischer Fehler"):
        solution.activity("Y-90", 0.0)
    with pytest.raises(ChainError, match="Numerischer Fehler"):
        solution.curves([0.0], ["Y-90"])


def test_separated_members_are_checked(db):
    chain = DecayChain(db, "Ac-225")
    with pytest.raises(ChainError, match="stabil"):
        build_initial(chain, "1 MBq", "gleichgewicht", separated=("Bi-209",))
    with pytest.raises(ChainError, match="Bezugsgröße"):
        build_initial(chain, "1 MBq", "gleichgewicht", separated=("Ac-225",))
    with pytest.raises(ChainError, match="gehört nicht"):
        build_initial(chain, "1 MBq", "gleichgewicht", separated=("U-238",))
    with pytest.raises(ChainError, match="Gleichgewicht"):
        build_initial(chain, "1 MBq", "nur-mutter", separated=("Bi-213",))
    initial = build_initial(chain, "1 MBq", "gleichgewicht", separated=("Bi-213",))
    assert "Bi-213" not in initial and "Fr-221" in initial
