<div align="center">

<img src="assets/app.svg" width="84" height="84" alt="XingShu Toolbox Logo" />

# XingShu Toolbox (星枢工具箱)

**A lightweight, fully reversible Windows 10/11 gaming & system optimization workbench built with Python and PySide6 (Qt6)**

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%20~%203.13-3776AB.svg)](pyproject.toml)
[![GUI](https://img.shields.io/badge/GUI-PySide6%20%2F%20Qt6-41CD52.svg)](requirements.txt)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6.svg)](#requirements)
[![CI](https://img.shields.io/github/actions/workflow/status/fanxiaoyu868-cmd/XingShu-Toolbox/ci.yml?label=Windows%20CI)](.github/workflows/ci.yml)

[Features](#features) · [Screenshots](#screenshots) · [Quick Start](#quick-start) · [Safety & Rollback](#safety--rollback) · [License](#license) · [中文](README.md)

</div>

---

> [!IMPORTANT]
> **System modification notice**: This toolbox adjusts Windows Registry keys, power plans, system services, and TCP/network stack parameters. Every write follows a strict **snapshot backup before write -> transactional read-back verification -> one-click or per-item rollback** contract. Still, creating a Windows Restore Point before large batches is recommended.

---

## Current Release

Current release: **v1.0.0** (v1.0 milestone, minimalist **3-group, 7-page** workbench architecture; see [CHANGELOG.md](CHANGELOG.md) for details).

No commercial licensing stubs, no background telemetry, zero hidden network calls.

---

## Screenshots

<table>
  <tr>
    <td align="center" width="50%">
      <img src="assets/screenshots/dashboard.png" alt="Dashboard" /><br/>
      <sub><b>Dashboard</b> — hardware summary, ICMP latency tile &amp; one-click gaming mode</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/screenshots/network.png" alt="Network" /><br/>
      <sub><b>Network</b> — DNS backup, low-latency TCP stack, Hosts preview &amp; proxy safety</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="assets/screenshots/tweaks.png" alt="System & Debloat" /><br/>
      <sub><b>System &amp; Debloat</b> — debloat presets, risk-tagged tweaks, startup &amp; services</sub>
    </td>
    <td align="center" width="50%">
      <img src="assets/screenshots/cleanup.png" alt="Cleanup & Space" /><br/>
      <sub><b>Cleanup &amp; Large Files</b> — allowlisted cleanup &amp; junction-safe disk analyzer</sub>
    </td>
  </tr>
</table>

---

## Features

All pages are derived from a single source of truth (`core/framework/registry.py::NAV_LAYOUT`):

| Group | Page | Modules | Capabilities |
|---|---|---|---|
| **Overview** | **Dashboard** | `modules/dashboard` | Hardware/OS summary, NVML live GPU monitor, ICMP latency tile, game-mode orchestration, scene presets, read-only diagnostics &amp; A/B comparison |
| **Hardware** | **GPU & Games** | `modules/dlss`, `modules/gpu`, `modules/color`, `modules/champion` | Steam/Epic/GOG/Battle.net DLSS DLL manager with `.jinbak` rollback, native NvAPI DRS presets, Windows Gamma Ramp color tuning, PSO/shader cache cleanup |
| **Hardware** | **Power & Scheduling** | `modules/power`, `modules/corex`, `modules/sched` | 4 parameterized power plans + 8 curated `.pow` plans, hidden power settings unlock, drift lock, CoreX wizard &amp; jitter probe, process affinity / AMD CCD / priority, MSI mode advisory |
| **Hardware** | **Network** | `modules/network` | One-click game network profile, DNS backup &amp; restore, TCP/AFD/NDIS tuning, Hosts conflict preview, QoS DSCP, read-only port monitor, HypoMux proxy with strict backup |
| **Maintenance** | **System & Debloat** | `modules/tweaks`, `modules/services`, `modules/system`, `modules/privacy`, `modules/desktop`, `modules/peripheral`, `modules/audio`, `modules/tasks` | Safe debloat center (Copilot/Recall/Click To Do/Paint &amp; Notepad AI/WSAIFabricSvc/OneDrive/classic menu), risk-tagged tweaks with **Dry-Run preview modal**, startup &amp; context-menu health, service presets, VBS/Windows Update controls |
| **Maintenance** | **Cleanup & Space** | `modules/cleanup` | Allowlisted cache cleaner, C: drive large-file analyzer with NTFS junction/reparse guards, WinSxS DISM cleanup, anti-cheat cache cleanup |
| **Maintenance** | **Settings & Setup** | `modules/settings`, `modules/health`, `modules/audit`, `modules/scheduler` | WinGet runtime installer, **upgrade preview / selective upgrade / JSON manifest export &amp; import**, themes &amp; accent color, migration profiles, system health probe, audit timeline |

---

## Quick Start

### Requirements

- **OS**: Windows 10 / Windows 11 (64-bit)
- **Python**: **3.11 ~ 3.13** (3.13 recommended)
- **Runtime dependency**: `PySide6>=6.6`

### Run from Source

```bash
git clone https://github.com/fanxiaoyu868-cmd/XingShu-Toolbox.git
cd XingShu-Toolbox

python -m pip install -r requirements.txt
python main.py
```

Cloning into any local folder name works out of the box (package alias bootstrapping is handled automatically in `main.py`, `tests/_env_guard.py`, `tests/run_all.py`, and `build.spec`).

### Read-Only Headless CLI

```bash
python main.py --version
python main.py --doctor --json
python main.py --integrity --json
python main.py --rollback-report --json
python main.py --status --json
```

### Tests & Verification

Unit tests isolate `%APPDATA%` / `%LOCALAPPDATA%` into a temporary sandbox via `tests/_env_guard.py`:

```bash
python -m pip install -r requirements-dev.txt
python tools/gen_integrity.py --check
python tests/run_all.py --quick
```

### Build Windows Executables (PyInstaller)

```bash
python tools/build.py --both --selftest
```

Builds both `onedir` and `onefile` binaries (UPX disabled, `VERSIONINFO` included), updates `SHA256SUMS.txt`, and verifies headless page construction (`built=7 failed=0`).

---

## Safety & Rollback

1. **Transactional backups (`core/framework/write_txn.py`)**: All writes execute as `backup() -> write() -> commit()`. If backup fails, writes are aborted; if read-back fails, changes roll back in reverse order.
2. **Explicit confirmation (`core/ui.py::confirm`)**: High-impact operations check `is_admin()` and require confirmation with risk notes.
3. **Reparse-point guards (`core/fsutil.py`)**: Cleanup and space scanning enforce allowlists and block symlink/junction traversal.
4. **Local-only storage**: Backups, `change_audit.jsonl`, and configs stay locally under `%LOCALAPPDATA%\烬工具箱\`.

See [SECURITY.md](SECURITY.md) for vulnerability reporting guidelines.

---

## License

- Released under the **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)**.
- Third-party notices and acknowledgements: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
