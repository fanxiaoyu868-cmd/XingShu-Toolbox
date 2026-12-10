# Third-Party Notices & Open-Source Attributions

**星枢工具箱 (XingShu Toolbox)** is licensed under the **GNU General Public License v3.0 (GPL-3.0)**.
This document acknowledges third-party libraries, runtime interfaces, and open-source design inspirations used cleanly across the project.

## 1. Runtime & Build Dependencies

| Component | License | Usage |
|---|---|---|
| **PySide6 / Qt 6** | LGPL-3.0 / GPL-3.0 | Desktop GUI framework (`requirements.txt`). |
| **PyInstaller** | GPL-2.0 (with bootloader exception) | Standalone `onedir` / `onefile` Windows packaging (`build.spec`). |
| **Python Standard Library** | PSF License | Core runtime, `ctypes` Win32/registry bindings, JSON persistence, `unittest`. |
| **pywin32** *(dev/build optional)* | PSF License | Windows `.lnk` shortcut sync helper (`tools/sync_shortcut.py`). |

## 2. System & Driver Dynamic Interfaces

Loaded strictly at runtime from the host operating system or vendor drivers (no proprietary vendor SDK binaries are redistributed inside this repository):

- **NVIDIA NVML (`nvml.dll`)** & **NvAPI (`nvapi64.dll`)**: Read-only GPU telemetry and optional driver profile tuning (`modules/gpu/`).
- **Windows Native APIs**: `gdi32.dll` (`SetDeviceGammaRamp`), `powrprof.dll`, `iphlpapi.dll` (`IcmpSendEcho`), `advapi32.dll`, `kernel32.dll`.
- **WinGet (`winget.exe`)**: Official Microsoft Windows Package Manager CLI invoked cleanly via subprocess (`modules/settings/winget_apps.py`).

## 3. Clean-Room Architectural & Feature Inspirations

Several system optimization concepts, registry safety patterns, and UI workflows were researched and re-implemented cleanly from scratch after studying community open-source Windows utilities:

- **MoBaiTool** *(GPL-3.0)* — Clean-room inspiration for power policy drift protection, working-set memory tuning, and VBS toggle guards.
- **WindowsUpdateManager** *(MIT)* — Clean-room inspiration for structured Windows Update pause policy transactions.
- **dlss-swapper** *(MIT)* — Inspiration for multi-store PC game library detection and reversible DLSS DLL replacement workflow.
- **ZyperWinOptimize** — Inspiration for Windows service presets and kernel memory pool tuning concepts.
- **WizTree / WinDirStat** — UX inspiration for fast C: drive large-folder/large-file breakdown views.
- **MSI Utility v3 / Process Lasso** — UX inspiration for device MSI interrupt mode advisory and CPU affinity/CCD topology scheduling.
