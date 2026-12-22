using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class OfficeSetup {
    private const string DeploymentPattern = @"\Ahttps://script\.google\.com/macros/s/[A-Za-z0-9_-]+/exec\z";
    private const string PrivateInstallerName = "PrintLogger-Private-Office-Setup.exe";

    private static void WriteResource(string name, string destination) {
        using (var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream(name)) {
            if (resource == null) throw new InvalidOperationException("The office setup package is incomplete.");
            using (var output = File.Create(destination)) resource.CopyTo(output);
        }
    }

    internal static string CreatePrivateInstaller(string url, string destination) {
        if (!Regex.IsMatch(url, DeploymentPattern))
            throw new ArgumentException("Enter the Apps Script deployment URL ending in /exec.");
        destination = Path.GetFullPath(destination);
        if (!String.Equals(Path.GetExtension(destination), ".exe", StringComparison.OrdinalIgnoreCase) ||
            String.Equals(destination, Assembly.GetExecutingAssembly().Location, StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("Choose a separate .exe file for your private office installer.");

        var stage = Path.Combine(Path.GetTempPath(), "PrintLoggerOfficeBuilder-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        try {
            var assembly = Assembly.GetExecutingAssembly();
            using (var resource = assembly.GetManifestResourceStream("employee.zip"))
            using (var archive = new ZipArchive(resource, ZipArchiveMode.Read))
                archive.ExtractToDirectory(stage);

            var script = Path.Combine(stage, "New-EmployeeInstaller.ps1");
            WriteResource("New-EmployeeInstaller.ps1", script);
            WriteResource("EmployeeSetup.cs", Path.Combine(stage, "EmployeeSetup.cs"));
            var start = new ProcessStartInfo {
                FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File \"" + script +
                    "\" -PackageFolder \"" + stage + "\" -OfficeUrl \"" + url +
                    "\" -OutFile \"" + destination + "\"",
                WorkingDirectory = stage,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            // Windows PowerShell must initialize its own trusted module directories.
            start.EnvironmentVariables.Remove("PSModulePath");
            using (var process = Process.Start(start)) {
                var output = process.StandardOutput.ReadToEndAsync();
                var error = process.StandardError.ReadToEndAsync();
                process.WaitForExit();
                if (process.ExitCode != 0 || !File.Exists(destination))
                    throw new InvalidOperationException("The private installer could not be created. " + error.Result.Trim());
                var match = Regex.Match(output.Result, @"(?m)^Apps Script property PRINT_LOG_SETUP_CODE_HASH = ([0-9a-f]{64})\s*$");
                if (!match.Success) throw new InvalidOperationException("Setup did not return the enrollment hash.");
                return match.Groups[1].Value;
            }
        } finally {
            Directory.Delete(stage, true);
        }
    }

    [STAThread]
    private static void Main() {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var form = new Form {
            Text = "Print Logger • Office Setup",
            ClientSize = new Size(580, 390),
            StartPosition = FormStartPosition.CenterScreen,
            FormBorderStyle = FormBorderStyle.FixedDialog,
            MaximizeBox = false
        }) {
            var title = new Label {
                Text = "Create your private office installer",
                Font = new Font("Segoe UI", 16, FontStyle.Bold), AutoSize = true,
                Location = new Point(24, 22)
            };
            var description = new Label {
                Text = "Enter the URL from your own Apps Script web app. Setup will generate a unique enrollment code on this PC.",
                Location = new Point(26, 59), Size = new Size(528, 48)
            };
            var urlLabel = new Label { Text = "Apps Script deployment URL (/exec)", AutoSize = true, Location = new Point(26, 112) };
            var url = new TextBox { Location = new Point(26, 136), Width = 528, AccessibleName = "Apps Script deployment URL" };
            var create = new Button { Text = "Create private installer…", Location = new Point(26, 171), Size = new Size(205, 35) };
            var hashLabel = new Label { Text = "PRINT_LOG_SETUP_CODE_HASH", AutoSize = true, Location = new Point(26, 222) };
            var hash = new TextBox { Location = new Point(26, 246), Width = 448, ReadOnly = true, AccessibleName = "Enrollment setup code hash" };
            var copy = new Button { Text = "Copy", Location = new Point(482, 244), Size = new Size(72, 27), Enabled = false };
            var status = new Label {
                Text = "After creating the installer, add the hash to Apps Script → Project Settings → Script properties. Share the generated installer only with your own staff.",
                Location = new Point(26, 286), Size = new Size(528, 78)
            };
            copy.Click += (sender, args) => Clipboard.SetText(hash.Text);
            create.Click += async (sender, args) => {
                var deployment = url.Text.Trim();
                if (!Regex.IsMatch(deployment, DeploymentPattern)) {
                    MessageBox.Show(form, "Enter your Apps Script web app URL ending in /exec.", form.Text);
                    return;
                }
                using (var dialog = new SaveFileDialog { FileName = PrivateInstallerName, Filter = "Windows installer (*.exe)|*.exe", DefaultExt = "exe" }) {
                    if (dialog.ShowDialog(form) != DialogResult.OK) return;
                    var destination = dialog.FileName;
                    create.Enabled = false;
                    url.Enabled = false;
                    copy.Enabled = false;
                    hash.Clear();
                    status.Text = "Creating the office installer…";
                    try {
                        hash.Text = await Task.Run(() => CreatePrivateInstaller(deployment, destination));
                        copy.Enabled = true;
                        status.Text = "Installer created. Add the hash above to your Apps Script script properties, then use the private installer on your own workstations.";
                    } catch (Exception ex) {
                        status.Text = "Setup could not create the private installer. Check the details and try again.";
                        MessageBox.Show(form, ex.Message, form.Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
                    } finally {
                        create.Enabled = true;
                        url.Enabled = true;
                    }
                }
            };
            form.FormClosing += (sender, args) => { if (!create.Enabled) args.Cancel = true; };
            form.Controls.AddRange(new Control[] { title, description, urlLabel, url, create, hashLabel, hash, copy, status });
            Application.Run(form);
        }
    }
}
