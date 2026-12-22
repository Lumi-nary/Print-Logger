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

Choose the file you need from [v1.2.10 release assets](https://github.com/Lumi-nary/Print-Logger/releases/tag/v1.2.10).

| Task | Download | What to do |
| --- | --- | --- |
| Set up an office | `PrintLogger-Office-Setup.exe` | Create a private installer using the steps below. |
| Update or repair an enrolled PC | `PrintLogger-Employee-Setup.exe` | Choose **Update / repair** or **Repair** to keep the current printers. |
| Change the assigned employee | `PrintLogger-Assign-Employee.exe` | Select the employee and click **Assign**. |
| Remove Print Logger from a PC | `Uninstall.exe` | Follow the removal prompts. |

> **Security notice for v1.2.10**
>
> VirusTotal flagged earlier unsigned local builds of setup (15/70 engines) and uninstall (8/70). These may be heuristic false positives. An independent Windows rebuild matched the original managed code and app bytecode. Local Microsoft Defender scans of rebuilt files found no threats. These checks do not prove safety. Fresh VirusTotal reports for the release files were unavailable at publication. If your antivirus flags a file, stop and ask IT to review it.

### Set up the office once

**Google Sheets** → **Apps Script** → **Office Setup** → **Private installer** → **Each new PC**

1. Create a Google spreadsheet with a `Print Log` tab. Open **Extensions → Apps Script**, paste [Code.gs](google-sheets/Code.gs), save and run `setupEmployeeDirectory`.
2. Open the separate employee directory linked in the execution log. In **Employees**, enter each employee’s name and work Gmail address and set **Active** to `TRUE`.
3. In Apps Script, choose **Deploy → New deployment → Web app**. Run as the owner, allow **Anyone** and copy the web app URL ending in `/exec`.
4. Open `PrintLogger-Office-Setup.exe`, paste the URL and click **Create private installer…**. Save `PrintLogger-Private-Office-Setup.exe`.
5. Click **Copy** beside the hash. In Apps Script → **Project Settings → Script properties**, add `PRINT_LOG_SETUP_CODE_HASH`, paste the hash as its value and save.

The public generator contains no office credentials. **Keep the generated installer private.** It contains your office URL and enrollment code. Keep signing keys, workbook IDs and deployment settings private too.

### Enroll each new PC

1. Install the Windows printer drivers. Run `PrintLogger-Private-Office-Setup.exe` as an administrator, check the printers to log and click **Install**.
2. When **Assign Employee** opens, choose the active employee and click **Assign**.
3. Print one test page through the **Print Logger -** queue. Complete the form and confirm the entry appears in **Print Log** and the page prints.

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
