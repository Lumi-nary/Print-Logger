using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing.Printing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class Uninstall {
    private const string Product = "Office Print Logger";
    private const string QueuePrefix = "Print Logger - ";
    private const string UserSettings = @"Software\Office Print Logger";
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";

    [DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool GetDefaultPrinter(StringBuilder name, ref uint length);

    [DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetDefaultPrinter(string name);

    private static string CurrentDefault() {
        uint length = 0;
        GetDefaultPrinter(null, ref length);
        if (length == 0) return null;
        var name = new StringBuilder((int)length);
        return GetDefaultPrinter(name, ref length) ? name.ToString() : null;
    }

    private static bool RestoreUserSettings(string previous) {
        bool restored = true;
        using (var settings = Registry.CurrentUser.OpenSubKey(UserSettings, true)) {
            if (previous != null && previous.StartsWith(QueuePrefix, StringComparison.OrdinalIgnoreCase)) {
                var saved = settings == null ? null : settings.GetValue("PreviousDefaultPrinter") as string;
                var original = previous.Substring(QueuePrefix.Length);
                restored = RestoreDefault(saved) || RestoreDefault(original);
            }
            if (settings != null && restored) settings.DeleteValue("PreviousDefaultPrinter", false);
        }
        using (var run = Registry.CurrentUser.OpenSubKey(RunKey, true))
            if (run != null) run.DeleteValue("OfficePrintLogger", false);
        var profile = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var session = Path.Combine(profile, Product, "cloud-session.url.txt");
        if (File.Exists(session)) File.Delete(session);
        return restored;
    }

    private static bool RestoreDefault(string name) {
        if (String.IsNullOrWhiteSpace(name)) return false;
        foreach (string printer in PrinterSettings.InstalledPrinters)
            if (String.Equals(name, printer, StringComparison.OrdinalIgnoreCase))
                return SetDefaultPrinter(printer);
        return false;
    }

    private static void UninstallMachine() {
        var root = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        var stage = Path.Combine(root, "Print Logger Removal " + Guid.NewGuid().ToString("N"));
        var script = Path.Combine(stage, "Uninstall.ps1");
        Directory.CreateDirectory(stage);
        try {
            using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Uninstall.ps1"))
            using (var file = File.Create(script))
                source.CopyTo(file);
            var start = new ProcessStartInfo {
                FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + script + "\"",
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardError = true
            };
            using (var process = Process.Start(start)) {
                var message = process.StandardError.ReadToEnd();
                process.WaitForExit();
                if (process.ExitCode != 0)
                    throw new InvalidOperationException(String.IsNullOrWhiteSpace(message)
                        ? "Windows could not complete the uninstall." : message.Trim());
            }
        } finally {
            File.Delete(script);
            Directory.Delete(stage);
        }
    }

    [STAThread]
    private static int Main(string[] args) {
        try {
            if (args.Length == 1 && args[0] == "--machine-uninstall") {
                using (var setup = new Mutex(false, @"Global\OfficePrintLogger.MachineSetup")) {
                    bool acquired;
                    try { acquired = setup.WaitOne(0); }
                    catch (AbandonedMutexException) { acquired = true; }
                    if (!acquired) throw new InvalidOperationException("Print Logger setup is in progress. Retry when it finishes.");
                    UninstallMachine();
                }
                return 0;
            }
            using (var mutex = new Mutex(false, @"Local\OfficePrintLogger.EmployeeSetup")) {
                bool acquired;
                try { acquired = mutex.WaitOne(0); }
                catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) throw new InvalidOperationException("Close the other Print Logger setup window first.");
                var answer = MessageBox.Show("Uninstall Print Logger and restore direct printing on this PC?",
                    "Print Logger Uninstall", MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
                if (answer != DialogResult.Yes) return 1;
                var previous = CurrentDefault();
                var start = new ProcessStartInfo(Assembly.GetExecutingAssembly().Location, "--machine-uninstall") {
                    UseShellExecute = true,
                    Verb = "runas"
                };
                using (var process = Process.Start(start)) {
                    process.WaitForExit();
                    if (process.ExitCode != 0) return process.ExitCode;
                }
                var restored = RestoreUserSettings(previous);
                MessageBox.Show(restored ? "Print Logger was removed. Original printer access has been restored."
                    : "Print Logger was removed and original printer access was restored. Select your default printer in Windows Settings.",
                    "Print Logger Uninstall", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            return 0;
        } catch (Win32Exception ex) {
            if (ex.NativeErrorCode != 1223)
                MessageBox.Show(ex.Message, "Print Logger Uninstall", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        } catch (Exception ex) {
            MessageBox.Show(ex.Message, "Print Logger Uninstall", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
