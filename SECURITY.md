# Security & System Safety Policy

**星枢工具箱 (XingShu Toolbox)** modifies Windows Registry keys, services, power schemes, network stack parameters, and cleanup targets. Safety and reversibility are core design constraints of this project.

## Built-in Safety Architecture

1. **Backup-Before-Write (`WriteTxn`)**: System write operations snapshot previous registry values/states into `%LOCALAPPDATA%\烬工具箱\` prior to modification and verify read-backs cleanly.
2. **Explicit Confirmation (`core.ui.confirm`)**: Destructive or high-risk actions require user confirmation (`danger=True`) and admin elevation checks (`core.admin.is_admin()`).
3. **Allowlist & Reparse-Point Safety (`core.fsutil`)**: Cleanup scanners only inspect explicit allowlisted caches and guard against NTFS junctions / symbolic links (`is_reparse_point`).
4. **No Bundled Third-Party Executables or Telemetry**: The repository contains zero opaque DLL/EXE blobs and sends zero background telemetry.

## Reporting a Vulnerability

If you discover a bug that could cause unintended system damage, privilege escalation outside intended UAC prompts, unsafe deletion, or backup corruption:

1. **Do not** open a public issue with a live exploit against user machines before a fix is ready.
2. Open a [GitHub Security Advisory](../../security/advisories/new) or contact the maintainers privately with:
   - Steps to reproduce cleanly (or affected module path and line range).
   - Windows version, privilege level (Admin vs Standard User), and execution mode (source vs packaged exe).
   - Expected vs actual system/registry state.

## Read-Only Diagnostic Commands

You can audit the application without launching the GUI or modifying any system state:

```bash
python main.py --integrity --json        # Verify core module digests
python main.py --rollback-report --json  # Inspect stored rollback snapshots
python main.py --doctor --json           # Combined read-only health check
```
