using System;
using System.Collections;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Pipes;
using System.Reflection;
using System.Security.Principal;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal sealed class AssignEmployee : Form {
    private readonly ComboBox roster = new ComboBox();
    private readonly Label status = new Label();
    private readonly Label workstation = new Label();
    private readonly Button assign = new Button();

    private sealed class Employee {
        internal string Name;
        internal string Email;
        public override string ToString() { return Name + "  ·  " + Email; }
    }

    private static Dictionary<string, object> Request(string action, string email = null) {
        var json = new JavaScriptSerializer { MaxJsonLength = 16 * 1024 * 1024 };
        using (var pipe = new NamedPipeClientStream(".", "OfficePrintLoggerLocalV1", PipeDirection.InOut,
                PipeOptions.None, TokenImpersonationLevel.Identification)) {
            pipe.Connect(3000);
            using (var reader = new BinaryReader(pipe, Encoding.UTF8, true))
            using (var writer = new BinaryWriter(pipe, Encoding.UTF8, true)) {
                var body = Encoding.UTF8.GetBytes(json.Serialize(new { action, email }));
                writer.Write(body.Length);
                writer.Write(body);
                writer.Flush();
                var length = reader.ReadInt32();
                if (length < 0 || length > json.MaxJsonLength) throw new IOException("Unexpected response from Print Logger.");
                var reply = json.Deserialize<Dictionary<string, object>>(Encoding.UTF8.GetString(reader.ReadBytes(length)));
                if (!(bool)reply["ok"]) throw new InvalidOperationException((string)reply["error"]);
                return (Dictionary<string, object>)reply["result"];
            }
        }
    }

    private AssignEmployee() {
        Text = "Print Logger · Assign Employee";
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = false;
        Font = new Font("Segoe UI", 10);
        ClientSize = new Size(495, 237);
        workstation.Text = "Workstation  " + Environment.MachineName;
        workstation.AutoEllipsis = true;
        workstation.SetBounds(24, 23, 447, 24);
        Controls.Add(workstation);
        Controls.Add(new Label { Text = "Active employee", AutoSize = true, Location = new Point(24, 61) });
        roster.SetBounds(24, 88, 447, 30);
        roster.DropDownStyle = ComboBoxStyle.DropDownList;
        roster.AccessibleName = "Active employee";
        status.SetBounds(24, 127, 447, 52);
        assign.SetBounds(351, 186, 120, 32);
        assign.Text = "Assign";
        assign.Enabled = false;
        assign.Click += async (sender, args) => await Save();
        roster.SelectedIndexChanged += (sender, args) => assign.Enabled = roster.Enabled && roster.SelectedItem != null;
        Controls.AddRange(new Control[] { roster, status, assign });
        AcceptButton = assign;
        Shown += async (sender, args) => await LoadRoster();
    }

    private async Task LoadRoster() {
        roster.Enabled = false;
        assign.Enabled = false;
        status.Text = "Loading the employee roster…";
        try {
            var directory = await Task.Run(() => Request("adminDirectory"));
            object device;
            if (directory.TryGetValue("device", out device)) workstation.Text = "Workstation  " + (string)device;
            var assignment = (Dictionary<string, object>)directory["assignment"];
            status.Text = (string)assignment["state"] == "active" ? "Assigned to " + assignment["name"]
                : ((string)assignment["state"] == "inactive" ? "Employee does not exist or is inactive." : "This workstation has no assigned employee.");
            foreach (Dictionary<string, object> row in (IEnumerable)directory["members"]) {
                var employee = new Employee { Name = (string)row["name"], Email = (string)row["email"] };
                roster.Items.Add(employee);
                if (assignment.ContainsKey("email") && employee.Email == (string)assignment["email"])
                    roster.SelectedItem = employee;
            }
            if (roster.Items.Count == 0) status.Text = "There are no active employees in the roster.";
            roster.Enabled = roster.Items.Count > 0;
            assign.Enabled = roster.SelectedItem != null;
        } catch (TimeoutException) {
            status.Text = "The local Print Logger service is unavailable. Install or start it on this workstation.";
        } catch (Exception ex) {
            status.Text = ex.Message;
        }
    }

    private async Task Save() {
        var employee = (Employee)roster.SelectedItem;
        if (employee == null) return;
        roster.Enabled = false;
        assign.Enabled = false;
        status.Text = "Saving the employee assignment…";
        try {
            await Task.Run(() => Request("adminAssign", employee.Email));
            status.Text = "Assigned to " + employee.Name;
        } catch (Exception ex) {
            status.Text = ex.Message;
        } finally {
            roster.Enabled = true;
            assign.Enabled = true;
        }
    }

    [STAThread]
    private static void Main() {
        using (var identity = WindowsIdentity.GetCurrent()) {
            if (!(new WindowsPrincipal(identity)).IsInRole(WindowsBuiltInRole.Administrator)) {
                try {
                    using (Process.Start(new ProcessStartInfo(Assembly.GetExecutingAssembly().Location)
                        { Verb = "runas", UseShellExecute = true })) { }
                } catch (Win32Exception ex) {
                    if (ex.NativeErrorCode != 1223) MessageBox.Show(ex.Message, "Assign Employee");
                }
                return;
            }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new AssignEmployee());
    }
}
