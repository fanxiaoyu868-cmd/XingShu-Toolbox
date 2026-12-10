# Contributing to 星枢工具箱 (XingShu Toolbox)

Thank you for your interest in contributing! Please review the architectural rules below so pull requests stay safe, modular, and verifiable.

## Environment Setup

```bash
git clone https://github.com/fanxiaoyu868-cmd/XingShu-Toolbox.git
cd XingShu-Toolbox
python -m pip install -r requirements-dev.txt
python main.py
```

The entry point (`main.py`), test suite (`tests/run_all.py`), and PyInstaller spec (`build.spec`) automatically support running from any cloned folder name (such as `XingShu-Toolbox/` or `chudong_toolbox/`).

## Architectural Conventions

1. **Navigation & Pages (F1 Registry)**:
   - Navigation groups (`3` groups / `7` pages) live solely in `core/framework/registry.py::NAV_LAYOUT`.
   - Each page declares a lightweight `modules/<id>/manifest.py` (`PageDescriptor`) without importing PySide6 or heavy widgets.
   - Never hardcode navigation literals inside `core/app.py`.
2. **Protected Writes (`WriteTxn`)**:
   - All registry/system writes must go through `core.framework.write_txn.WriteTxn` or transactional rollback helpers, persist original values before writing, and verify read-backs.
   - All user confirmations must use `core.ui.confirm(...)` rather than ad-hoc `QMessageBox.question`.
3. **Subprocess & File Encoding**:
   - External commands must route through `core.subproc` with `encoding=CMD_ENCODING, errors=CMD_ERRORS`.
   - Python files must use **LF** line endings (enforced via `.gitattributes` and `verify_ledger_consistency.py`).
4. **Core Digest Verification**:
   - If you edit protected core modules (`core/admin.py`, `core/paths.py`, `core/result.py`), refresh digests before committing:
     ```bash
     python tools/gen_integrity.py
     ```

## Running Tests & Building

```bash
# Quick unit tests + safe read-only verification gates (never writes real user config)
python tests/run_all.py --quick

# Standard unittest / pytest
python -m unittest discover -s tests -p "test_*.py" -v

# Build standalone executables (Windows) + run headless UI smoke test
python tools/build.py --both --selftest --no-deploy
```

Do **not** run `tests/run_all.py --live` on a daily workstation unless you explicitly intend to test live Windows system/driver roundtrips.

## Pull Request Checklist

- [ ] `python tools/gen_integrity.py --check` exits `0`
- [ ] `python tests/run_all.py --quick` passes with `0` failures
- [ ] New UI pages/tabs pass headless rendering (`tools/walk_pages.py --dead-ok`)
- [ ] High-risk changes include unit tests using `tests/_env_guard` sandbox isolation
