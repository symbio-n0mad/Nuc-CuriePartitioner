"""Tests rund um die gebaute Fassung (ohne PyInstaller selbst aufzurufen)."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_script(path: Path, name: str):
    """Lädt ein Skript außerhalb des Pakets (build.py, packaging/start.py …) als Modul."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_selftest_passes(capsys):
    from activity_partitioning.selftest import main
    assert main() == 0
    assert "Selbsttest bestanden" in capsys.readouterr().out


def test_packaging_files_present():
    for name in ("start.py", "make_icon.py", "activity-planner.png", "activity-planner.ico",
                 "activity-planner.svg"):
        assert (ROOT / "packaging" / name).is_file(), name
    assert (ROOT / "activity_partitioning" / "resources" / "icon.png").is_file()
    from PIL import Image
    with Image.open(ROOT / "packaging" / "activity-planner.ico") as ico:
        assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= set(ico.info["sizes"])


def test_build_script_configuration():
    """Die Konfiguration, die build.py wirklich an PyInstaller gibt (nicht nur der Quelltext)."""
    build = load_script(ROOT / "build.py", "_actpart_build")
    assert build.CLI_NAME == "actpart-cli"
    assert "tkinter" not in build.EXCLUDED and "PIL._tkinter_finder" in build.HIDDEN
    package = ROOT / "activity_partitioning"
    assert build.data_folders() == [(str(package / f), f"activity_partitioning/{f}")
                                    for f in ("locales", "resources", "_docs")]

    # Linux: Argumentliste für PyInstaller
    args = build.pyinstaller_arguments("ActivityPlanner-test")
    pairs = set(zip(args, args[1:]))
    assert ("--collect-data", "nucdb") in pairs
    assert ("--copy-metadata", "activity-partitioning") in pairs
    assert ("--collect-submodules", "activity_partitioning") in pairs
    assert ("--name", "ActivityPlanner-test") in pairs
    assert args[0] == str(ROOT / "packaging" / "start.py")
    for module in build.HIDDEN:
        assert ("--hidden-import", module) in pairs
    for source, target in build.data_folders():
        assert ("--add-data", f"{source}{build.os.pathsep}{target}") in pairs
    assert ("--exclude-module", "tkinter") not in pairs

    # Windows: Spec-Datei – gültiges Python, zwei Programme, Daten und Metadaten
    spec = build.windows_spec("ActivityPlanner-test")
    compile(spec, "windows.spec", "exec")
    for needed in ("console=False", "console=True", "name='actpart-cli'",
                   "name='ActivityPlanner'", 'collect_data_files("nucdb")',
                   "copy_metadata('activity-partitioning')", "'PIL._tkinter_finder'",
                   "COLLECT(gui, cli,"):
        assert needed in spec, needed
    for source, target in build.data_folders():
        assert repr((source, target)) in spec
    assert build.version() == load_toml()["project"]["version"]

    start = load_script(ROOT / "packaging" / "start.py", "_actpart_start")
    assert ["--selftest"] in start.SELFTEST and ["--selbsttest"] in start.SELFTEST


def load_toml():
    import tomllib
    with open(ROOT / "pyproject.toml", "rb") as fh:
        return tomllib.load(fh)


def test_license_is_gpl():
    """NUCDB-INTEGRATION 1.8: alle Tools stehen unter der GPL."""
    assert "GNU GENERAL PUBLIC LICENSE" in (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert 'license = "GPL-3.0-or-later"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_no_own_nuclide_data():
    """Keine eigene Nukliddaten-Datei mehr im Paket (NUCDB-INTEGRATION 7)."""
    assert not (ROOT / "activity_partitioning" / "data").exists()
