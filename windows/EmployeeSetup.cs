using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.AccessControl;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class EmployeeSetup {
    private const string Product = "Office Print Logger";
    internal const int OnlineUpdateProtocol = 1;
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";

    internal static void ExtractPackage(string root) {
        var assembly = Assembly.GetExecutingAssembly();
        using (var stream = assembly.GetManifestResourceStream("employee.zip"))
        using (var zip = new ZipArchive(stream, ZipArchiveMode.Read))
            zip.ExtractToDirectory(root);
    }

    private static string CreatePrivateProfileDirectory(string stage) {
        var path = Path.Combine(stage, "Profile");
        var acl = new DirectorySecurity();
        acl.SetSecurityDescriptorSddlForm("D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)");
        Directory.CreateDirectory(path, acl);
        return path;
    }

    private static string InstallMachine(out bool applied, string update = null) {
        applied = false;
        var programFiles = Path.GetFullPath(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles));
        var stage = Path.Combine(programFiles, "Print Logger Setup " + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        try {
            ExtractPackage(stage);
            if (update != null && (File.ReadAllText(Path.Combine(stage, "release.txt")).Trim() != update ||
                !File.Exists(Path.Combine(programFiles, Product, "client.json"))))
                return "The update does not match the approved release or an existing installation.";
            var start = new ProcessStartInfo {
                FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-STA -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + Path.Combine(stage, "Install.ps1") + "\"" + (update == null ? " -InteractiveSetup" : ""),
                CreateNoWindow = true,
                UseShellExecute = false,
                WorkingDirectory = stage,
                RedirectStandardError = true
            };
            var assembly = Assembly.GetExecutingAssembly();
            if (update != null && (Array.IndexOf(assembly.GetManifestResourceNames(), "office-setup.json") >= 0 ||
                Array.IndexOf(assembly.GetManifestResourceNames(), "workstation.json") >= 0))
                return "Use the credential-free employee update package.";
            bool configured;
            using (var profile = assembly.GetManifestResourceStream("workstation.json")) {
                configured = profile != null;
                if (configured) {
                    var deviceResource = assembly.GetManifestResourceStream("workstation-name.txt");
                    string device;
                    using (var reader = new StreamReader(deviceResource))
                        device = reader.ReadToEnd();
                    if (!String.Equals(device, Environment.MachineName, StringComparison.OrdinalIgnoreCase))
                        return "This installer was prepared for " + device + ". Ask IT for the setup EXE for " + Environment.MachineName + ".";
                    var path = CreatePrivateProfileDirectory(stage);
                    using (var output = File.Create(Path.Combine(path, device + ".printlogger.json")))
                        profile.CopyTo(output);
                    start.Arguments += " -ProfileDirectory \"" + path + "\"";
                }
            }
            using (var office = assembly.GetManifestResourceStream("office-setup.json")) {
                if (office != null) {
                    var path = Path.Combine(CreatePrivateProfileDirectory(stage), "office-setup.json");
                    using (var output = File.Create(path))
                        office.CopyTo(output);
                    start.Arguments += " -OfficeSetupFile \"" + path + "\"";
                    var data = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
                    configured = !File.Exists(Path.Combine(data, Product, "client.json"));
                }
            }
            using (var process = Process.Start(start)) {
                var error = process.StandardError.ReadToEnd();
                process.WaitForExit();
                if (process.ExitCode == 20) return null;
                if (process.ExitCode != 0)
                    return String.IsNullOrWhiteSpace(error)
                        ? "Windows reported a setup error. Contact IT." : error.Trim().Split('\n')[0].Trim();
            }
            applied = true;
            if (update != null) return null;
            StopEmployeeForms();
            if (configured) {
                var assign = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms),
                    "Print Logger - Assign Employee.lnk");
                using (var assignment = Process.Start(assign)) {
                    if (assignment != null) assignment.WaitForExit();
                }
            }
            return null;
        } finally {
            if (String.Equals(Path.GetDirectoryName(stage), programFiles, StringComparison.OrdinalIgnoreCase))
                Directory.Delete(stage, true);
        }
    }

    private static void StopEmployeeForms() {
        var session = Process.GetCurrentProcess().SessionId;
        var root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), Product) + "\\";
        var legacy = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", Product) + "\\";
        foreach (var process in Process.GetProcessesByName("PrintLogger")) {
            using (process) {
                try {
                    if (process.SessionId != session) continue;
                    var path = process.MainModule.FileName;
                    if (path.StartsWith(root, StringComparison.OrdinalIgnoreCase)
                        || path.StartsWith(legacy, StringComparison.OrdinalIgnoreCase)) {
                        process.Kill();
                        process.WaitForExit(5000);
                    }
                } catch (InvalidOperationException) { }
                  catch (Win32Exception) { }
            }
        }
    }

    private static void StartEmployeeForm() {
        using (var run = Registry.CurrentUser.OpenSubKey(RunKey, true))
            if (run != null) run.DeleteValue("OfficePrintLogger", false);
        var shortcut = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms), "Print Logger.lnk");
        Process.Start(shortcut);
    }

    [STAThread]
    private static int Main(string[] args) {
        bool unattended = args.Length == 2 && args[0] == "--apply-update";
        try {
            if (unattended || (args.Length == 1 && args[0] == "--machine-install")) {
                using (var machineLock = new Mutex(false, @"Global\OfficePrintLogger.MachineSetup")) {
                    bool acquired;
                    try { acquired = machineLock.WaitOne(0); }
                    catch (AbandonedMutexException) { acquired = true; }
                    if (!acquired) throw new InvalidOperationException("Another administrator is running Print Logger setup.");
                    bool applied;
                    var error = InstallMachine(out applied, unattended ? args[1] : null);
                    if (error == null) return applied ? 0 : 20;
                    if (!unattended) MessageBox.Show(error, "Print Logger setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    else Console.Error.WriteLine(error);
                    return 1;
                }
            }
            using (var mutex = new Mutex(false, @"Local\OfficePrintLogger.EmployeeSetup")) {
                bool acquired;
                try { acquired = mutex.WaitOne(0); }
                catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) return 1;
                using (var setup = Process.Start(new ProcessStartInfo(Assembly.GetExecutingAssembly().Location, "--machine-install") {
                    Verb = "runas",
                    UseShellExecute = true
                })) {
                    setup.WaitForExit();
                    if (setup.ExitCode == 20) return 0;
                    if (setup.ExitCode != 0) return setup.ExitCode;
                }
                StartEmployeeForm();
            }
            return 0;
        } catch (Win32Exception ex) {
            if (!unattended && ex.NativeErrorCode != 1223)
                MessageBox.Show(ex.Message, "Print Logger setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        } catch (Exception ex) {
            if (!unattended) MessageBox.Show(ex.Message, "Print Logger setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            else Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }
}
