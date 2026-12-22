# Install Print Logger on Windows

[Open the v1.2.10 downloads](https://github.com/Lumi-nary/Print-Logger/releases/tag/v1.2.10) and expand **Assets**. Choose one file for your task.

| I need to… | Download |
| --- | --- |
| [Set up an office](#set-up-the-office-once) | `PrintLogger-Office-Setup.exe` |
| [Update or repair an enrolled PC](#maintain-an-enrolled-pc) | `PrintLogger-Employee-Setup.exe` |
| [Change the assigned employee](#maintain-an-enrolled-pc) | `PrintLogger-Assign-Employee.exe` |
| [Remove Print Logger](#maintain-an-enrolled-pc) | `Uninstall.exe` |

**Joining an existing office?** Get the private installer from your administrator and skip to [Enroll a new PC](#enroll-a-new-pc).

> **Before running a download**
>
> VirusTotal flagged earlier unsigned local builds of setup (15/70 engines) and uninstall (8/70). These may be heuristic false positives. An independent Windows rebuild matched the original managed code and app bytecode. Local Microsoft Defender scans of rebuilt files found no threats. These checks do not prove safety. Fresh VirusTotal reports were unavailable at release. If a file is flagged, stop and ask IT to review it.

## Set up the office once

![Copy the web app URL from Apps Script to Office Setup. Copy the hash back to Script properties. Use the private installer on each new PC.](../assets/office-enrollment.svg)

### Prepare Google Sheets

1. Create a spreadsheet with a `Print Log` tab. Open **Extensions → Apps Script**. Replace the starter code with the contents of [Code.gs for v1.2.10](https://github.com/Lumi-nary/Print-Logger/blob/v1.2.10/google-sheets/Code.gs) and save.
2. Select `setupEmployeeDirectory`, click **Run** and review the permissions. Open the separate directory linked in the execution log.
3. On its **Employees** tab, fill in **Employee Name**, **Work Gmail** and **Active** (`TRUE`) for each employee. Leave the Windows columns blank.
4. Back in Apps Script, select **Deploy → New deployment → Web app**. Run as the owner, allow **Anyone** and deploy. Copy the web app URL ending in `/exec`.

### Create the private installer

1. Open `PrintLogger-Office-Setup.exe`. Paste the URL and click **Create private installer…**. Save `PrintLogger-Private-Office-Setup.exe`.
2. Click **Copy** next to `PRINT_LOG_SETUP_CODE_HASH`.
3. In Apps Script, go to **Project Settings → Script properties**. Add a property named `PRINT_LOG_SETUP_CODE_HASH`, paste the copied hash into **Value** and save.

**Keep the generated EXE private.** The public Office Setup tool contains no office credentials. The file it creates contains your deployment URL and enrollment code. Use the same private installer across your office. Keep signing keys, workbook IDs and deployment settings private.

## Enroll a new PC

1. Install the Windows driver for a [supported printer](../README.md#printer-compatibility). Run `PrintLogger-Private-Office-Setup.exe` as an administrator.
2. Check the printers to log and click **Install**. Unchecked printers use direct printing.
3. When **Assign Employee** opens, check the workstation name, select **Active employee** and click **Assign**.

### Test one page

Print a one-page document to the queue beginning with **Print Logger -**. Complete the form and click **Submit and print**. Check that a new row appears in **Print Log** and the page prints.

![Demo employee form with fictional details for a test print](../assets/employee-form-demo.png)

## Maintain an enrolled PC

- **Update or repair** — Open Employee Setup. Leave the printer selections unchanged and click **Update / repair** or **Repair**. Use **Check status** to review the installation.
- **Reassign** — Open Assign Employee, verify the workstation, choose the new employee and click **Assign**.
- **Uninstall** — Finish pending jobs first. Run `Uninstall.exe` and choose **Yes** to restore direct printing. If prompted, select your default printer in Windows Settings.
