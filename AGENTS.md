# OpenSees Studio — Development Guidelines

## Mandatory MCP Server Parity
- **Always update the MCP server (`mcp_server/server.py`) after every new feature or model/property/design update** before building an installer or pushing to GitHub.
- Any new material template/property, section database/shape, element type, boundary/load option, analysis mode, or design code check added to the GUI or core engine must be exposed or updated in `mcp_server/server.py` (and `OpenSeesStudioMCP.spec` hidden imports if a new module is added).
- Update `tests/test_mcp.py` to cover new or updated MCP tools/parameters and verify both source and frozen (`dist\OpenSeesStudioMCP\OpenSeesStudioMCP.exe`) MCP tests pass.

## Naming & Legal Hygiene
- **Never mention third-party commercial structural software names** (e.g., Midas, Midas Civil, SAP2000, ETABS, STAAD, CSI, etc.) in git commit messages, GitHub release notes, README/documentation, UI text, or code comments. Describe UI patterns and workflows in neutral engineering terms (e.g., "tabbed Section Editor", "two-dialog manager").

## Verification & Release Checklist
- Run `tests/test_solver.py`, `tests/test_gui.py` (with `QT_QPA_PLATFORM=offscreen`), `tests/test_mcp.py`, and `tests/test_analysis_runner.py` before building or pushing.
- Internal model units are always `kN`, `mm`, `tonne`, `s`; UI display unit conversions belong strictly in `app/units.py` and UI boundaries.
- Bump `APP_VERSION` in `app/version.py`, `MyAppVersion` in `packaging/installer.iss`, `README.md`, and regenerate `docs/OpenSeesStudio_Help.html` before building a new release installer via `.\build.ps1`.
