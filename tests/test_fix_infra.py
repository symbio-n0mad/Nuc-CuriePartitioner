"""Regressionstests zu Bau, Paketierung und CI (Prüfbericht "infra")."""

import re
import subprocess
import sys
import tomllib
import urllib.error
from pathlib import Path

import pytest

from test_build import load_script

ROOT = Path(__file__).resolve().parent.parent


def pyproject():
    with open(ROOT / "pyproject.toml", "rb") as fh:
        return tomllib.load(fh)


@pytest.fixture
def build():
    return load_script(ROOT / "build.py", "_actpart_build")


@pytest.fixture
def start():
    return load_script(ROOT / "packaging" / "start.py", "_actpart_start")


@pytest.fixture
def docs_tool():
    return load_script(ROOT / "tools" / "build_docs.py", "_actpart_build_docs")


# --- Datenstand -----------------------------------------------------------------------

def test_pinned_nucdb_version():
    """Viele Referenzwerte (Halbwertszeiten, Quellen, Aktivitäten) in test_core,
    test_interfaces und test_mass gelten nur für die festgelegte NucDB-Version.
    Schlagen dort Werte fehl, zuerst hier schauen."""
    import nucdb
    pins = [re.search(r"@v(\d[\w.]*)$", dep) for dep in pyproject()["project"]["dependencies"]
            if dep.startswith("nucdb")]
    assert len(pins) == 1 and pins[0], "nucdb ohne Release-Tag in pyproject.toml"
    pinned = pins[0].group(1)
    assert nucdb.__version__ == pinned, (
        f"Geladen ist nucdb {nucdb.__version__} ({Path(nucdb.__file__).parent}), festgelegt "
        f"ist v{pinned} (pyproject.toml). Die Referenzwerte der Tests passen nur zu v{pinned}: "
        f"pip install -e . (oder PYTHONPATH auf eine v{pinned}-Kopie setzen).")


# --- #3 Version ------------------------------------------------------------------------

def test_version_check_in_build_workflow():
    """Ein Tag, der nicht zur Version in pyproject.toml passt, bricht den Build ab."""
    workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    assert "needs: version" in workflow
    script = workflow.split("shell: python")[1].split("run: |")[1].split("\n\n")[0]
    code = "\n".join(line[10:] for line in script.splitlines() if line.strip())
    version = pyproject()["project"]["version"]

    def run(ref):
        return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                              text=True, env={"GITHUB_REF": ref, "PATH": ""})
    assert run(f"refs/tags/v{version}").returncode == 0
    assert run("refs/heads/main").returncode == 0           # von Hand gestartet
    wrong = run("refs/tags/v0.0.1")
    assert wrong.returncode == 1 and "v0.0.1" in wrong.stderr


def test_installed_version_must_match(build, monkeypatch):
    monkeypatch.setattr(build.importlib.metadata, "version", lambda name: "0.0.1")
    with pytest.raises(SystemExit) as exc:
        build.check_installed_version()
    assert exc.value.code == 1
    monkeypatch.setattr(build.importlib.metadata, "version", lambda name: build.version())
    build.check_installed_version()


def test_self_test_checks_version(build, capsys):
    good = f"Selbsttest Aktivitäts-Planer {build.version()} (Python 3.12.1)\n"
    build.check_self_test(0, good)
    with pytest.raises(SystemExit):
        build.check_self_test(0, "Selbsttest Aktivitäts-Planer 0.0.1 (Python 3.12.1)\n")
    with pytest.raises(SystemExit):
        build.check_self_test(1, good)
    build.check_self_test(0, "", check_version=False)        # ActivityPlanner.exe
    assert "Version" in capsys.readouterr().err


def test_self_test_runs_command_and_captures_output(build, capsys):
    code, output = build.run_self_test(
        [sys.executable, "-c", "import sys; print('Selbsttest', sys.argv[1:])"])
    assert code == 0 and "['--selftest']" in output
    assert "['--selftest']" in capsys.readouterr().out       # wird weiter angezeigt


# --- #4 ActivityPlanner.exe ohne Konsole ------------------------------------------------

def test_gui_exe_with_arguments_shows_hint(start):
    argv = ["ActivityPlanner.exe", "split", "-n", "P-32"]
    assert start.without_console(argv, frozen=True, stdout=None)
    assert not start.without_console(argv, frozen=True, stdout=sys.stdout)   # actpart-cli.exe
    assert not start.without_console(argv, frozen=False, stdout=None)        # aus dem Quellcode
    assert not start.without_console(["ActivityPlanner.exe"], frozen=True, stdout=None)  # GUI
    for selftest in (["--selftest"], ["--selbsttest"]):
        assert not start.without_console(["x", *selftest], frozen=True, stdout=None)


def test_console_hint_language(start, monkeypatch):
    monkeypatch.setenv("ACTPART_LANG", "de")
    assert start.hint_language(["x", "split"]) == "de"
    assert start.hint_language(["x", "--lang", "en", "split"]) == "en"
    assert start.hint_language(["x", "--sprache=en", "split"]) == "en"
    assert start.hint_language(["x", "--lang", "fr"]) == "de"
    assert start.hint_language(["x", "--lang"]) == "de"
    for title, text in start.CONSOLE_HINT.values():
        assert "actpart-cli.exe {arguments}" in text and title


def test_console_hint_message_box(start, monkeypatch):
    tkinter = pytest.importorskip("tkinter")
    shown = []
    monkeypatch.setattr("tkinter.messagebox.showinfo",
                        lambda title, text, parent=None: shown.append((title, text)))
    monkeypatch.setenv("ACTPART_LANG", "en")
    try:
        code = start.show_console_hint(["ActivityPlanner.exe", "split", "-m", "37 MBq"])
    except tkinter.TclError:
        pytest.skip("Display nicht erreichbar")
    assert code == 2
    assert shown and 'actpart-cli.exe split -m "37 MBq"' in shown[0][1]


def test_windows_build_tests_both_programs():
    source = (ROOT / "build.py").read_text(encoding="utf-8")
    windows = source.split("if WINDOWS:\n        folder = run_pyinstaller_windows")[1]
    windows = windows.split("result = archive")[0]
    assert 'f"{CLI_NAME}.exe"' in windows and 'f"{APP_NAME}.exe"' in windows


# --- #10/#11 Doku-Bau ------------------------------------------------------------------

def test_build_docs_checks_all_doc_packages(build, monkeypatch):
    import builtins
    real_import = builtins.__import__

    def without_furo(name, *args, **kwargs):
        if name == "furo":
            raise ImportError("No module named 'furo'", name="furo")
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", without_furo)
    monkeypatch.setattr(build.subprocess, "run", lambda *a, **k: pytest.fail("gestartet"))
    with pytest.raises(SystemExit):
        build.build_docs()


def test_mathjax_download_error_is_reported(docs_tool, monkeypatch, tmp_path):
    monkeypatch.setattr(docs_tool, "MATHJAX_DIR", tmp_path / "mathjax")
    monkeypatch.setattr(docs_tool, "MATHJAX_MARKER", tmp_path / "mathjax" / "LICENSE.txt")

    def offline(*args, **kwargs):
        raise urllib.error.URLError("Name or service not known")
    monkeypatch.setattr(docs_tool.urllib.request, "urlopen", offline)
    with pytest.raises(SystemExit) as exc:
        docs_tool.fetch_mathjax()
    assert "MathJax ließ sich nicht laden" in str(exc.value.code)
    assert "Name or service not known" in str(exc.value.code)


def test_incomplete_mathjax_is_fetched_again(docs_tool, monkeypatch, tmp_path):
    folder = tmp_path / "mathjax"
    monkeypatch.setattr(docs_tool, "MATHJAX_DIR", folder)
    monkeypatch.setattr(docs_tool, "MATHJAX_MARKER", folder / "LICENSE.txt")
    folder.mkdir()
    (folder / "tex-mml-chtml.js").write_text("// abgebrochen")    # Schriften fehlen
    assert not docs_tool.mathjax_complete()
    calls = []

    def offline(*args, **kwargs):
        calls.append(args)
        raise urllib.error.URLError("offline")
    monkeypatch.setattr(docs_tool.urllib.request, "urlopen", offline)
    with pytest.raises(SystemExit):
        docs_tool.fetch_mathjax()
    assert calls and not folder.exists()               # Reste entfernt, neuer Versuch
    # vollständig: kein Download
    fonts = folder / "output" / "chtml" / "fonts" / "woff-v2"
    fonts.mkdir(parents=True)
    (fonts / "MathJax_Main-Regular.woff").write_bytes(b"x")
    (folder / "tex-mml-chtml.js").write_text("//")
    (folder / "LICENSE.txt").write_text("MathJax")
    calls.clear()
    docs_tool.fetch_mathjax()
    assert not calls


# --- #12 --ohne-doku ohne gebaute Doku -------------------------------------------------

def test_missing_docs_fail_the_build(build, monkeypatch, tmp_path):
    for folder in ("locales", "resources"):
        (tmp_path / folder).mkdir()
    monkeypatch.setattr(build, "PACKAGE", tmp_path)
    with pytest.raises(SystemExit) as exc:
        build.check_data()
    assert exc.value.code == 1
    (tmp_path / "_docs").mkdir()                       # leer: ebenfalls Abbruch
    with pytest.raises(SystemExit):
        build.check_data()
    (tmp_path / "_docs" / "index.html").write_text("<html></html>")
    build.check_data()
    assert [target for _, target in build.data_folders()] == [
        "activity_partitioning/locales", "activity_partitioning/resources",
        "activity_partitioning/_docs"]


def test_main_with_ohne_doku_checks_docs(build, monkeypatch, tmp_path):
    (tmp_path / "locales").mkdir()
    (tmp_path / "resources").mkdir()
    monkeypatch.setattr(build, "PACKAGE", tmp_path)
    monkeypatch.setattr(build, "check_installed_version", lambda: None)
    monkeypatch.setattr(build, "build_docs", lambda: pytest.fail("Doku gebaut"))
    monkeypatch.setattr(build, "run_pyinstaller", lambda program: pytest.fail("gebaut"))
    monkeypatch.setattr(build, "run_pyinstaller_windows",
                        lambda program: pytest.fail("gebaut"))
    monkeypatch.setattr(sys, "argv", ["build.py", "--ordner", "--ohne-doku", "--ohne-test"])
    with pytest.raises(SystemExit) as exc:
        build.main()
    assert exc.value.code == 1


# --- #13/#15 Workflows -----------------------------------------------------------------

def test_release_waits_for_all_builds():
    workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    build_job, release_job = workflow.split("\n  build:\n")[1].split("\n  release:\n")
    assert "action-gh-release" not in build_job
    assert "needs: build" in release_job and "action-gh-release" in release_job
    assert "startsWith(github.ref, 'refs/tags/')" in release_job


def test_tests_run_on_windows_and_lowest_python():
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "windows-latest" in workflow
    lowest = pyproject()["project"]["requires-python"].removeprefix(">=")
    assert f'"{lowest}"' in workflow
