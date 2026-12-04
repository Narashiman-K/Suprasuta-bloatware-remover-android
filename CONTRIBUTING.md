# Contributing

Thank you for helping improve **Suprasuta-Bloatware-remover**!

## Development Rules

1. **Workspace Isolation:** Keep all binaries, caches, temporary files, and virtual environments inside the repository directory (`.tmp/`, `.android/`, `platform-tools/`, `scrcpy/`).
2. **Modular Architecture:** Keep ADB and business logic inside `src/` modules; do not place raw ADB commands inside `main.py` or `src/wizard_ui.py`.
3. **Safety First:** Never move an `Expert`, `Unsafe`, or core OS package into a removable `categories` list. Always support `dry_run=True` for state-changing actions.
4. **Standard Library Only:** Core functionality must remain runnable with Python's standard library (`tkinter` for UI, `unittest` for tests).

## Running the Test Suite

```bash
python -m unittest discover -s tests -v
```

All tests must pass with zero warnings or protected-package leaks across `profiles/` before submitting a pull request.
