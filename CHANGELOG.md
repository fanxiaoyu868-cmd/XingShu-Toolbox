# Changelog

All notable releases and engineering milestones of **星枢工具箱 (XingShu Toolbox)** are documented here.

## [Unreleased]

## [1.0.0] - 2026-12-24 (XingShu Toolbox v1.0 Open-Source Release)

### Added
- **Delta Force Compliance Readiness & Defender Exclusion Manager** (`modules/champion/df_readiness.py`, `modules/champion/panel.py`): 10-item read-only readiness probe (PSO cache, DX/NV shader caches, Game Mode, HAGS, MPO, timer resolution, EcoQoS, ACE/SGuard priority, overlay/recorder process check, PCI MSI summary) with strict anti-cheat compliance (no `.ini` or memory edits), plus safe Defender game-folder exclusion management with read-back verification.
- **Per-Core CPU Load & Parked Indicator Bar Chart** (`modules/sched/core_load.py`, `modules/sched/core_load_widget.py`, `modules/sched/panel.py`): CPUSetSetter-inspired native `QPainter` per-logical-core utilization monitor powered by `NtQuerySystemInformation(SystemProcessorPerformanceInformation)` with zero external dependencies.
- **Expanded Declarative Metadata** (`core/tweaks_meta.json`): Grew from 14 to 26 high-impact gaming/system entries with Dry-Run preview impact notes, conservative UEFI/HPET advice, and rollback plans.
- **WinGet Upgrade & Manifest Backup** (`modules/settings/winget_apps.py`, `modules/settings/ui_winget.py`): Read-only `winget upgrade` preview parser (English/Chinese headers), selective batch silent upgrade, and JSON manifest `export` / `import` with schema validation.
- **Win11 AI & Debloat Additions** (`modules/privacy/engine.py`, `modules/tweaks/ui/tab_debloat.py`): Added reversible toggles for Paint AI (`DisableImageCreator` / `DisableCocreator` / `DisableGenerativeFill`), Notepad AI (`DisableAIFeatures`), and `WSAIFabricSvc`, plus `desk_end_task` surfaced in the Debloat workbench.
- **Tweak Dry-Run Preview Modal** (`core/tweaks_meta.py`, `core/tweak_panel.py`): Added `预览` dialog on every `TweakCard`.
- **Automated Release Workflow & English README**: Added `.github/workflows/release.yml` (tag-driven dual build + `SHA256SUMS.txt` + `gh release`), added `README.en.md`, and upgraded `.github/workflows/ci.yml` actions (`checkout@v6`, `setup-python@v6`, `upload-artifact@v7`).

### Fixed & Polished
- Stripped 47 raw `**...**` Markdown leaks rendered verbatim inside plain-text Qt labels/dialogs across 26 files.
- Added `atexit` sandbox cleanup in `tests/_env_guard.py` (cutting leftover `%TEMP%` test directories from 1,024 to near zero).
- Polished Dashboard (4-step onboarding copy, balanced 5:4:4 Bento row, 5×2 quick-tools grid, removed false-active primary buttons, health empty-state hint), Cleanup (replaced `"Clean"` text placeholder, auto-hidden idle status line), and Tweaks (consolidated duplicate filter combo into chip bar).
- Removed unused `assets/icons/utilities.svg` and updated legacy `JinToolbox/1.0` User-Agent to `XingShu-Toolbox/1.0`.

## [2.2.0] - 2026-12-10 (Open-Source Milestone & UX Workbench Overhaul)

### Highlights & Architecture
- **Minimalist 3-Group 7-Page Navigation**: Consolidated legacy fragmented pages into 3 cohesive groups (`总览`, `硬件加速`, `系统维护`) with workbench tabs and automatic migration of legacy user favorites.
- **Open-Source Release Preparation**:
  - Adopted **GNU GPL-3.0** (`LICENSE`) and added `THIRD_PARTY_NOTICES.md`, `SECURITY.md`, `CONTRIBUTING.md`, `pyproject.toml`, `requirements-dev.txt`, and GitHub Actions CI + Issue Templates.
  - Removed commercial licensing stubs (`core/license/`) and refactored `core/integrity.py` + `tools/gen_integrity.py` for open-source core module verification.
  - Added transparent package-alias loading (`main.py`, `tests/_env_guard.py`, `tests/run_all.py`, `build.spec`, `tools/build.py`) so cloning into any repository folder name (e.g. `XingShu-Toolbox/`) runs tests and PyInstaller builds out of the box.

### New Features & UI Improvements
- **Visual Polish**: Redesigned 258px sidebar with `#NavBrandCard`, `#NavSearch` (`Ctrl+K`), crisp `1.5px`/`2px` borders, snapped `#Indicator`, `FlowLayout`, animated `ToggleSwitch`, `EmptyStateWidget`, and persistent `_RebootBanner` queue for reboot-pending tweaks.
- **Debloat Center** (`modules/tweaks/ui/tab_debloat.py`): Curated safe presets (`极简性能档` / `纯净日常档`) with search/category filtering and atomic apply/restore.
- **Startup & Context-Menu Manager** (`modules/tweaks/startup.py`): Unified Run keys, Startup folders, Scheduled Tasks, Explorer `ContextMenuHandlers`, and missing-target health hints.
- **C: Drive Large-File Analyzer** (`modules/cleanup/space_tab.py`): Non-blocking tree/file scanner with `EmptyStateWidget` onboarding, junction guards, and Trash/Explorer integration.
- **WinGet Essential Runtimes** (`modules/settings/winget_apps.py`): One-click batch installation for common runtimes (VC++ Redist, .NET, DirectX, 7-Zip, etc.) plus silent-mode detection.
- **CoreX Wizard & Jitter Probe** (`modules/corex/panel.py`): Scenario wizards (`FPS 竞技` / `3A 单机` / `直播录制`) and lightweight frame-jitter probes.

## [2.0.0] - 2026-12-07

- Rebranded to **星枢工具箱 (XingShu Toolbox)**.
- Split 4 monolithic panels into maintainable mixins (`<=350` lines per file) and eliminated 61 silent `except` blocks.
- Added Fluent-inspired collapsible responsive sidebar, tweak search debounce & filtering, Hosts conflict preview, MSI interrupt advisory, and full parameter fallback across 8 curated `.pow` power plans.

## [1.2.x] - Early Evolution Milestones

- **v1.2.52–v1.2.106**: Introduced declarative F1 page registry (`NAV_LAYOUT`), F2 transactional backup/rollback (`WriteTxn`), F6 read-only CLI (`--integrity`, `--doctor`, `--rollback-report`, `--status`), NvAPI DRS native engine (`modules/gpu/nvdrs`), CoreX reserved-domain scheduler, and automated UI geometry / contract gates.
- **v1.2.0–v1.2.51**: Core Windows tweaks, DLSS DLL manager, power plan drift lock, HypoMux proxy/network tuning, multi-GPU monitoring, sandboxed test isolation (`_env_guard.py`).
