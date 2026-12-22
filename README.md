# Print Logger

A Windows application for recording office print jobs in Google Sheets. It holds each job until the employee completes a print log, then sends the document to the printer after the log is saved.

![Print Logger holds the document locally until Google Sheets confirms the employee’s log entry, then releases it to the selected printer.](assets/print-workflow.svg)

## Features

- Captures print jobs and pre-fills detected page count, copies, paper size, and color.
- Assigns each workstation to an employee and records job status in a shared Google Sheet.
- Keeps documents on the local workstation and retries interrupted submissions.
- Provides administrator tools for installation, printer maintenance, and workstation updates.
- Includes optional Sharp tally reconciliation and panel utilities.

## Employee form

![Actual Print Logger employee form in demo mode, with fictional employee and document details](assets/employee-form-demo.png)

## Printer compatibility

| Printer | Status |
| --- | --- |
| Epson L1250 / L6390 | Verified working |
| Sharp MX-M356NV | Verified working |
| HP and other printers | Unsupported / unverified |

Support for additional printer models and drivers is a goal for future development. Contributions and hardware compatibility reports are welcome.

## Windows installation

[Visual installation guide](docs/installation.md) · [Download v1.2.10](https://github.com/Lumi-nary/Print-Logger/releases/tag/v1.2.10)

Use **Office Setup** to create a private installer for new PCs. Use **Employee Setup** to update or repair an enrolled PC. The guide also covers employee assignment and removal.

> **Security notice** Earlier unsigned builds triggered antivirus detections. These may be false positives. The independent rebuild and local scans do not prove safety. If a file is flagged, stop and ask IT to review it. [Read the scan details](docs/installation.md).

Optional Sharp reconciliation requires the remaining Sharp Apps Script files and a private `COPY_SCAN_SOURCE_ID` Script property for the copy/scan form response spreadsheet. Set the Windows user environment variable `PRINTLOGGER_SHARP_HOST` for the hardware utilities.

## Build from source and run the demo

Requires Windows, 64-bit Python 3.13, PowerShell, and the appropriate Windows printer drivers.

From the project root, build the application and run the simulated demo:

```powershell
.\Build.ps1
.\.venv\Scripts\python.exe print_logger.py --demo
```

The build outputs the Windows application, installer, and ZIP under `dist/`. The demo does not require a printer or Google Sheets connection.

To build the credential-free Office Setup generator, run this in PowerShell 7 after building the application, substituting the release folder's build identifier:

```powershell
.\windows\Build-OfficeSetup.ps1 -ReleaseDirectory '.\dist\releases\<build>' -OutputDirectory '.\dist'
```

## Project structure

| Path | Purpose |
| --- | --- |
| `printlogger/` | Print broker, employee application, and printer integrations |
| `google-sheets/` | Apps Script backend and reconciliation |
| `windows/` | Windows installer, maintenance scripts, and update publisher |
| `utilities/` | Optional Sharp hardware tools |
| `tests/` | Regression and package tests |

## Development

Run the regression suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node tests/sheets.test.cjs
```

Printer-specific behavior should be tested on actual hardware before reporting a new printer as supported.

## License

Licensed under the [Apache License 2.0](LICENSE). Originally created by [Lumi-nary](https://github.com/Lumi-nary). See [NOTICE](NOTICE) for attribution.
