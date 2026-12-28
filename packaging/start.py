"""Startpunkt der gebauten Fassung (AppImage bzw. ActivityPlanner.exe / actpart-cli.exe).

Ohne Argumente startet die grafische Oberfläche, mit Argumenten die
Kommandozeile (``ActivityPlanner split -n P-32 ...``).  ``--selftest``
(auch ``--selbsttest``) prüft die gebaute Fassung ohne Fenster.

Unter Windows hat ``ActivityPlanner.exe`` keine Konsole (``sys.stdout`` ist
``None``): Ausgaben und Fehlermeldungen der Kommandozeile gingen dort
spurlos verloren.  Mit Argumenten erscheint deshalb stattdessen ein Hinweis
auf ``actpart-cli.exe``.
"""

import sys

SELFTEST = (["--selftest"], ["--selbsttest"])

#: Hinweis für ActivityPlanner.exe mit Argumenten (Sprache wie die Oberfläche).
#: Nicht über tr(): der Katalog enthält nur Texte aus dem Paket.
CONSOLE_HINT = {
    "de": ("Aktivitäts-Planer – Kommandozeile",
           "ActivityPlanner.exe ist die Fassung für die Oberfläche und kann keine "
           "Ausgaben anzeigen.\n\nFür die Kommandozeile bitte actpart-cli.exe aus "
           "demselben Ordner in cmd oder PowerShell verwenden, z. B.\n\n"
           "    actpart-cli.exe {arguments}"),
    "en": ("Activity Planner – command line",
           "ActivityPlanner.exe is the graphical version and cannot show any output.\n\n"
           "For the command line please use actpart-cli.exe from the same folder in cmd "
           "or PowerShell, e.g.\n\n    actpart-cli.exe {arguments}"),
}


def without_console(argv: list[str], frozen: bool, stdout) -> bool:
    """True, wenn Kommandozeilen-Argumente kämen, die Ausgabe aber nirgends hinginge."""
    return frozen and stdout is None and bool(argv[1:]) and argv[1:] not in SELFTEST


def hint_language(argv: list[str]) -> str:
    """Sprache des Hinweises: --lang/--sprache aus den Argumenten, sonst wie die Oberfläche."""
    from activity_partitioning.i18n import detect_language, normalize
    for index, arg in enumerate(argv[1:], start=1):
        option, _, value = arg.partition("=")
        if option in ("--lang", "--sprache"):
            value = value or (argv[index + 1] if index + 1 < len(argv) else "")
            try:
                return normalize(value)
            except ValueError:
                break                    # ungültige Angabe: die CLI würde sie ablehnen
    return detect_language()


def show_console_hint(argv: list[str]) -> int:
    """Zeigt den Hinweis auf actpart-cli.exe als Meldungsfenster; Rückgabewert 2."""
    import subprocess
    import tkinter
    from tkinter import messagebox

    title, text = CONSOLE_HINT[hint_language(argv)]
    root = tkinter.Tk()
    root.withdraw()
    try:
        messagebox.showinfo(title, text.format(arguments=subprocess.list2cmdline(argv[1:])),
                            parent=root)
    finally:
        root.destroy()
    return 2


if __name__ == "__main__":
    if without_console(sys.argv, bool(getattr(sys, "frozen", False)), sys.stdout):
        sys.exit(show_console_hint(sys.argv))
    if sys.argv[1:] in SELFTEST:
        from activity_partitioning.selftest import main
    else:
        from activity_partitioning.cli import main
    sys.exit(main())
