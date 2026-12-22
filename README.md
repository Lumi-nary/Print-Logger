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

## Getting started

Requires Windows, 64-bit Python 3.13, PowerShell, and the appropriate Windows printer drivers.

From the project root, build the application and run the simulated demo:

```powershell
.\Build.ps1
.\.venv\Scripts\python.exe print_logger.py --demo
```

The build outputs the Windows application, installer, and ZIP under `dist/`. The demo does not require a printer or Google Sheets connection.

## Deploy to workstations

1. Create a Google spreadsheet with a `Print Log` tab. Open **Extensions → Apps Script**, add `google-sheets/Code.gs`, and run `setupEmployeeDirectory`.
2. Populate the generated employee directory and deploy the script as a web app running as the owner, with access for **Anyone**. Print Logger authenticates requests with signing keys.
3. From the extracted Windows package, create an office installer with:

   ```powershell
   .\New-EmployeeInstaller.ps1 -OfficeUrl 'YOUR_APPS_SCRIPT_WEB_APP_URL' -OutFile '.\PrintLogger-Office-Setup.exe'
   ```

4. Set the returned `PRINT_LOG_SETUP_CODE_HASH` in Apps Script's Script properties. Run the office installer on each workstation as an administrator, select verified printers, and assign an employee.

Keep the office installer, signing keys, workbook IDs and deployment configuration private. Use the credential-free installer for ordinary application updates.

Optional Sharp reconciliation requires the remaining Sharp Apps Script files and a private `COPY_SCAN_SOURCE_ID` Script property for the copy/scan form response spreadsheet. Set the Windows user environment variable `PRINTLOGGER_SHARP_HOST` for the hardware utilities.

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
