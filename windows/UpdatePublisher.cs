using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Management.Automation;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class Publisher
{
    internal static Uri Https(string value)
    {
        Uri uri;
        if (!Uri.TryCreate(value.Trim(), UriKind.Absolute, out uri) || uri.Scheme != "https" ||
            uri.UserInfo.Length != 0 || uri.Fragment.Length != 0 || uri.Host.Length == 0)
            throw new ArgumentException("Enter a direct HTTPS URL without embedded credentials or a fragment.");
        return uri;
    }

    internal static Dictionary<string, object> Manifest(string file, Uri download)
    {
        using (var reader = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("New-ReleaseCandidate.ps1")))
        using (var ps = PowerShell.Create())
        {
            ps.AddScript(reader.ReadToEnd()).AddParameter("Installer", file).AddParameter("PackageUrl", download);
            var result = ps.Invoke();
            if (ps.HadErrors) throw new InvalidDataException(ps.Streams.Error[0].ToString());
            return new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(result.Single().ToString());
        }
    }

    internal static string[] DeviceIds(string input)
    {
        var ids = Regex.Split(input.Trim().ToUpperInvariant(), @"[\s,;]+").Distinct().ToArray();
        if (ids.Any(id => !Regex.IsMatch(id, @"\A[A-Z0-9][A-Z0-9-]{0,62}\z")))
            throw new ArgumentException("Choose at least one workstation or enter its exact ID.");
        return ids;
    }

    internal static Uri Deployment(string value)
    {
        var uri = Https(value);
        if (uri.Host != "script.google.com" || !uri.IsDefaultPort || uri.Query.Length != 0 ||
            !Regex.IsMatch(uri.AbsolutePath, @"^/(?:a/[\w.-]+/)?macros/s/[\w-]+/exec$"))
            throw new ArgumentException("Enter the existing Google Apps Script web app URL ending in /exec.");
        return uri;
    }

    static HttpWebRequest Request(Uri uri, string method)
    {
        var request = (HttpWebRequest)WebRequest.Create(uri);
        request.Method = method;
        request.Timeout = 300000;
        request.ReadWriteTimeout = 120000;
        request.UserAgent = "PrintLogger-Update-Publisher/1";
        return request;
    }

    internal static Dictionary<string, object> Call(Uri deployment, string key, object payload)
    {
        if (key.Length < 32) throw new ArgumentException("Enter PRINT_LOG_PUBLISHER_KEY from Script properties.");
        var json = new JavaScriptSerializer();
        string data = Convert.ToBase64String(Encoding.UTF8.GetBytes(json.Serialize(payload)));
        string time = ((long)(DateTime.UtcNow - new DateTime(1970,1,1)).TotalSeconds).ToString(System.Globalization.CultureInfo.InvariantCulture);
        string signature;
        using (var hmac = new HMACSHA256(Encoding.UTF8.GetBytes(key)))
            signature = Hex(hmac.ComputeHash(Encoding.UTF8.GetBytes("publisher.v1." + time + "." + data)));
        byte[] body = Encoding.UTF8.GetBytes(json.Serialize(new {scope="publisher", time, data, signature}));
        if (body.Length > 65536) throw new ArgumentException("This selection exceeds the server request limit.");
        var req = Request(deployment, "POST");
        req.ContentType = "application/json; charset=utf-8";
        req.ContentLength = body.Length;
        using (var writer = req.GetRequestStream()) writer.Write(body, 0, body.Length);
        using (var response = req.GetResponse())
        using (var reader = new StreamReader(response.GetResponseStream()))
        {
            var reply = json.Deserialize<Dictionary<string, object>>(reader.ReadToEnd());
            if (reply == null || !reply.ContainsKey("ok") || !object.Equals(reply["ok"], true))
                throw new InvalidOperationException(reply != null && reply.ContainsKey("message") ? Convert.ToString(reply["message"]) :
                    "The web app rejected the request. Check the deployment version and publisher key.");
            return reply;
        }
    }

    static string Hex(byte[] bytes) { return BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant(); }

    internal static string Inbox(string host)
    {
        if (!Regex.IsMatch(host, @"\A[A-Za-z0-9][A-Za-z0-9-]{0,62}\z"))
            throw new ArgumentException("Enter a Windows computer name for each selected workstation.");
        return @"\\" + host + @"\PrintLoggerInbox";
    }

    internal static void CopyVerified(string source, string folder, string device, string digest)
    {
        string marker = Path.Combine(folder, "workstation.txt");
        if (new FileInfo(marker).Length>256 || !String.Equals(File.ReadAllText(marker).Trim(),device,StringComparison.Ordinal))
            throw new InvalidDataException("Inbox workstation ID does not match the selection.");
        string target = Path.Combine(folder,Path.GetFileName(source));
        if (File.Exists(target)) throw new IOException("A file with this name already exists.");
        string staged = Path.Combine(folder,Guid.NewGuid().ToString("N")+".partial");
        bool created=false;
        try {
            using (var input=File.OpenRead(source))
            using (var output=new FileStream(staged,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
                created=true;
                input.CopyTo(output);
                output.Flush(true);
            }
            using (var saved=File.OpenRead(staged))
            using (var sha=SHA256.Create())
                if (Hex(sha.ComputeHash(saved))!=digest) throw new InvalidDataException("File verification failed.");
            File.Move(staged,target);
            created=false;
        } finally {
            if (created) File.Delete(staged);
        }
    }

    internal static void Verify(Uri download, long size, string digest)
    {
        using (var response = Request(download, "GET").GetResponse())
        using (var stream = response.GetResponseStream())
        using (var hash = SHA256.Create())
        {
            if (response.ResponseUri.Scheme != "https" || (response.ContentLength >= 0 && response.ContentLength != size))
                throw new InvalidDataException("The download link must return the exact selected file over HTTPS.");
            var buffer = new byte[81920];
            long total = 0;
            int read;
            while ((read = stream.Read(buffer, 0, buffer.Length)) != 0)
            {
                total += read;
                if (total > size) throw new InvalidDataException("The download is larger than the selected file.");
                hash.TransformBlock(buffer, 0, read, buffer, 0);
            }
            hash.TransformFinalBlock(buffer, 0, 0);
            if (total != size || Hex(hash.Hash) != digest)
                throw new InvalidDataException("The download differs from the selected file. Check the direct download link.");
        }
    }

    internal static void Put(Uri upload, string file)
    {
        var req = Request(upload, "PUT");
        req.AllowAutoRedirect = false;
        req.AllowWriteStreamBuffering = false;
        req.ContentType = "application/octet-stream";
        using (var input = File.OpenRead(file))
        {
            req.ContentLength = input.Length;
            using (var output = req.GetRequestStream()) input.CopyTo(output);
        }
        using (var response = (HttpWebResponse)req.GetResponse())
            if ((int)response.StatusCode / 100 != 2) throw new IOException("The storage host did not confirm the upload.");
    }

    internal static string GitHubArguments(Uri download, string file)
    {
        var match = Regex.Match(download.AbsolutePath, @"^/([\w.-]+/[\w.-]+)/releases/download/([A-Za-z0-9_][\w.+-]*)/([^/]+)$");
        if (download.Host != "github.com" || !download.IsDefaultPort || !match.Success ||
            Uri.UnescapeDataString(match.Groups[3].Value) != Path.GetFileName(file) || file.Contains("#"))
            throw new ArgumentException("Use a GitHub release asset link ending in the exact selected filename and a simple version tag.");
        return "release upload " + match.Groups[2].Value + " --repo github.com/" + match.Groups[1].Value + " -- \"" + file + "\"";
    }

    internal static void UploadGitHub(string arguments)
    {
        var gh = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';').Select(s => s.Trim().Trim('"'))
            .Where(s => Path.IsPathRooted(s)).Select(s => Path.Combine(s, "gh.exe")).FirstOrDefault(File.Exists);
        if (gh == null) throw new FileNotFoundException("Install GitHub CLI and sign in with gh auth login to upload a release asset.");
        var info = new ProcessStartInfo(gh, arguments) {UseShellExecute=false, CreateNoWindow=true, RedirectStandardError=true};
        info.EnvironmentVariables["GH_PROMPT_DISABLED"] = "1";
        using (var process = Process.Start(info))
        {
            var error = process.StandardError.ReadToEnd();
            process.WaitForExit();
            if (process.ExitCode != 0) throw new IOException("GitHub upload failed. " + error.Trim());
        }
    }
}

internal sealed class PublisherForm : Form
{
    readonly TextBox file = new TextBox {ReadOnly=true}, link = new TextBox(), upload = new TextBox {UseSystemPasswordChar=true};
    readonly TextBox endpoint = new TextBox(), key = new TextBox {UseSystemPasswordChar=true}, ids = new TextBox();
    readonly ComboBox host = new ComboBox {DropDownStyle=ComboBoxStyle.DropDownList};
    readonly ComboBox operation = new ComboBox {DropDownStyle=ComboBoxStyle.DropDownList};
    readonly RadioButton selected = new RadioButton {Text="Specific devices", Checked=true, AutoSize=true};
    readonly RadioButton fleet = new RadioButton {Text="All computers", AutoSize=true};
    readonly Button choose = new Button {Text="Choose devices…", AutoSize=true};
    readonly Button send = new Button {Text="Review delivery…", AutoSize=true}, uploadOnly = new Button {Text="Upload file only…", AutoSize=true};
    readonly Label status = new Label {Text="Ready", AutoEllipsis=true, Dock=DockStyle.Fill, TextAlign=ContentAlignment.MiddleLeft};
    readonly TableLayoutPanel fields = new TableLayoutPanel {Dock=DockStyle.Fill, AutoSize=true, ColumnCount=3, Padding=new Padding(16)};
    bool busy;
    string pendingFingerprint, pendingDeliveryId;

    internal PublisherForm()
    {
        Text = "Print Logger Update Publisher";
        Font = new Font("Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Font;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(760, 548);
        MinimumSize = new Size(660, 575);
        fields.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        fields.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        fields.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
        Controls.Add(fields);
        var browse = new Button {Text="Browse…", AutoSize=true};
        browse.Click += delegate {
            using (var dialog = new OpenFileDialog {Filter="All files (*.*)|*.*|Windows executable (*.exe)|*.exe"})
                if (dialog.ShowDialog(this)==DialogResult.OK) file.Text=dialog.FileName;
        };
        AddRow("File", file, browse);
        operation.Items.AddRange(new object[] {"Update Print Logger", "Run an EXE installer", "Send a file", "Save file automatically", "Direct copy to selected PCs (Windows LAN)"});
        operation.SelectedIndex=0;
        AddRow("Action", operation);
        host.Items.AddRange(new object[] {"Use an existing download", "Upload to storage (HTTPS PUT)", "Upload to a GitHub release"});
        AddRow("File hosting", host);
        AddRow("Direct download URL", link);
        AddRow("Storage PUT URL", upload);
        AddRow("Apps Script web app", endpoint);
        AddRow("Publisher key", key);
        var scope = new FlowLayoutPanel {AutoSize=true, WrapContents=false};
        scope.Controls.Add(selected); scope.Controls.Add(fleet);
        AddRow("Recipients", scope);
        AddRow("Workstation IDs", ids, choose);
        var actions = new FlowLayoutPanel {AutoSize=true, FlowDirection=FlowDirection.RightToLeft};
        actions.Controls.Add(send); actions.Controls.Add(uploadOnly);
        AddRow("", actions);
        int row = fields.RowCount++;
        fields.Controls.Add(status, 0, row); fields.SetColumnSpan(status, 3);
        host.SelectedIndexChanged += delegate { upload.Enabled=host.SelectedIndex==1; uploadOnly.Enabled=host.SelectedIndex!=0; };
        host.SelectedIndex=0;
        operation.SelectedIndexChanged += delegate {
            bool direct=operation.SelectedIndex==4;
            if (direct) { selected.Checked=true; host.SelectedIndex=0; }
            host.Enabled=link.Enabled=fleet.Enabled=!direct;
            send.Text=direct ? "Review direct copy…" : "Review delivery…";
        };
        fleet.CheckedChanged += delegate { ids.Enabled=choose.Enabled=!fleet.Checked; };
        choose.Click += async delegate { await Run(ChooseDevices); };
        send.Click += async delegate { await Run(() => Review(true)); };
        uploadOnly.Click += async delegate { await Run(() => Review(false)); };
        FormClosing += delegate(object sender, FormClosingEventArgs e) { if (busy) e.Cancel=true; };
    }

    void AddRow(string label, Control input, Control button=null)
    {
        int row=fields.RowCount++;
        fields.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        fields.Controls.Add(new Label {Text=label, AutoSize=true, Anchor=AnchorStyles.Left}, 0, row);
        input.Anchor=AnchorStyles.Left | AnchorStyles.Right;
        input.Margin=new Padding(4,6,4,6);
        fields.Controls.Add(input, 1, row);
        if (button==null) fields.SetColumnSpan(input,2); else fields.Controls.Add(button,2,row);
    }

    async Task Run(Func<Task> action)
    {
        if (busy) return;
        busy=true;
        fields.Enabled=false;
        try { await action(); }
        catch (Exception ex) {
            status.Text="Action stopped. See the message for details.";
            MessageBox.Show(this, ex.GetBaseException().Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }
        finally { fields.Enabled=true; busy=false; }
    }

    async Task ChooseDevices()
    {
        var url=Publisher.Deployment(endpoint.Text);
        string secret=key.Text.Trim();
        status.Text="Loading workstations…";
        var result=await Task.Run(() => Publisher.Call(url, secret, new {action="listDevices"}));
        var known=((IEnumerable)result["devices"]).Cast<string>();
        var current=string.IsNullOrWhiteSpace(ids.Text) ? new string[0] : Publisher.DeviceIds(ids.Text);
        var rows=new Dictionary<string,Dictionary<string,object>>();
        if (result.ContainsKey("inventory"))
            foreach (Dictionary<string,object> row in (IEnumerable)result["inventory"])
                rows[(string)row["device"]]=row;
        using (var dialog=new Form {Text="Device inventory • Last connection in local time", Size=new Size(980,520), StartPosition=FormStartPosition.CenterParent})
        {
            var list=new ListView {Dock=DockStyle.Fill, CheckBoxes=true, View=View.Details, FullRowSelect=true};
            list.Columns.Add("Workstation",190);
            list.Columns.Add("Version",85);
            list.Columns.Add("Build",165);
            list.Columns.Add("Last connection",165);
            list.Columns.Add("Latest file delivery",340);
            var versions=new List<string>();
            foreach (string id in known.Union(current).OrderBy(s=>s)) {
                Dictionary<string,object> row;
                if (!rows.TryGetValue(id,out row)) row=new Dictionary<string,object>();
                string version=row.ContainsKey("version") ? (string)row["version"] : "";
                if (String.IsNullOrEmpty(version)) version="Unknown";
                versions.Add(version);
                string seen=row.ContainsKey("lastSeen") ? DateTimeOffset.Parse((string)row["lastSeen"]).LocalDateTime.ToString("yyyy-MM-dd HH:mm:ss") : "No report";
                string delivery="—";
                if (row.ContainsKey("delivery")) {
                    var d=(Dictionary<string,object>)row["delivery"];
                    delivery=d["method"]+" / "+d["status"]+" · "+d["name"];
                }
                list.Items.Add(new ListViewItem(new[]{id,version,row.ContainsKey("build") ? (string)row["build"] : "—",seen,delivery}) {Checked=current.Contains(id)});
            }
            var counts=new Label {Dock=DockStyle.Top,Height=34,TextAlign=ContentAlignment.MiddleLeft,
                Text= result.ContainsKey("inventory") ? String.Join("     ",versions.GroupBy(v=>v).Select(g=>g.Key+"  ("+g.Count()+")")) : "Deploy the updated Apps Script to enable inventory."};
            var ok=new Button {Text="Use selection", Dock=DockStyle.Bottom, Height=36, DialogResult=DialogResult.OK};
            dialog.Controls.Add(list); dialog.Controls.Add(counts); dialog.Controls.Add(ok);
            if (dialog.ShowDialog(this)==DialogResult.OK) ids.Text=string.Join(", ",list.CheckedItems.Cast<ListViewItem>().Select(i=>i.Text));
        }
        status.Text="Ready";
    }

    async Task DirectCopy(string path, Uri deployment, string secret, string[] devices)
    {
        if (secret.Length<32) throw new ArgumentException("Enter the Apps Script publisher key.");
        var targets=new Dictionary<string,string>();
        using (var dialog=new Form {Text="Direct copy • Confirm trusted Windows computer names",Size=new Size(640,420),StartPosition=FormStartPosition.CenterParent}) {
            var grid=new DataGridView {Dock=DockStyle.Fill,AllowUserToAddRows=false,AllowUserToDeleteRows=false,
                AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.Fill,RowHeadersVisible=false};
            grid.Columns.Add("device","Print Logger ID");
            grid.Columns[0].ReadOnly=true;
            grid.Columns.Add("host","Windows computer name");
            foreach (string device in devices) grid.Rows.Add(device,device);
            var ok=new Button {Text="Review destinations",Dock=DockStyle.Bottom,Height=36,DialogResult=DialogResult.OK};
            dialog.Controls.Add(grid); dialog.Controls.Add(ok);
            if (dialog.ShowDialog(this)!=DialogResult.OK) { status.Text="Cancelled."; return; }
            grid.EndEdit();
            foreach (DataGridViewRow row in grid.Rows)
                targets.Add((string)row.Cells[0].Value,Publisher.Inbox(Convert.ToString(row.Cells[1].Value).Trim()));
        }
        if (targets.Values.Distinct(StringComparer.OrdinalIgnoreCase).Count()!=devices.Length)
            throw new ArgumentException("Choose a different computer for each workstation.");
        string name=Path.GetFileName(path);
        string summary="Copy "+name+" directly over Windows file sharing?\n\n"+
            String.Join("\n",targets.Select(t=>t.Key+" → "+t.Value))+
            "\n\nOnly confirm trusted office computers. Existing files will be skipped. File names and results are recorded in inventory.";
        if (MessageBox.Show(this,summary,Text,MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)
        { status.Text="Cancelled."; return; }
        var results=new List<string>();
        int verified=0;
        using (var input=File.OpenRead(path)) {
            status.Text="Reading file…";
            string digest=await Task.Run(()=> { using (var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant(); });
            foreach (var target in targets) {
                string device=target.Key, id=Guid.NewGuid().ToString("N");
                status.Text="Copying to "+device+"…";
                Func<string,Task> report=state=>Task.Run(()=> {
                    var reply=Publisher.Call(deployment,secret,new {action="directStatus",device,id,name,status=state});
                    if (!Object.Equals(reply["id"],id) || !Object.Equals(reply["device"],device) || !Object.Equals(reply["status"],state))
                        throw new InvalidDataException("Transfer status was not confirmed.");
                });
                try { await report("Copying"); }
                catch (Exception ex) { results.Add(device+" — skipped, "+ex.GetBaseException().Message); continue; }
                string outcome="Verified", detail="Verified";
                try {
                    await Task.Run(()=>Publisher.CopyVerified(path,target.Value,device,digest));
                    verified++;
                } catch (Exception ex) { outcome="Failed"; detail="Failed — "+ex.GetBaseException().Message; }
                try { await report(outcome); }
                catch (Exception ex) { detail+=" (inventory update failed — "+ex.GetBaseException().Message+")"; }
                results.Add(device+" — "+detail);
            }
        }
        status.Text="Verified "+verified+" of "+devices.Length+" direct copies.";
        MessageBox.Show(this,String.Join("\n",results),status.Text);
    }

    async Task Review(bool publish)
    {
        string path=file.Text, secret=key.Text.Trim();
        if (!File.Exists(path)) throw new FileNotFoundException("Select a local file first.");
        if (operation.SelectedIndex==4) {
            if (!publish || fleet.Checked) throw new ArgumentException("Select specific workstations for direct copy.");
            await DirectCopy(path,Publisher.Deployment(endpoint.Text),secret,Publisher.DeviceIds(ids.Text));
            return;
        }
        var download=Publisher.Https(link.Text);
        int mode=host.SelectedIndex;
        Uri put=mode==1 ? Publisher.Https(upload.Text) : null;
        string ghArgs=mode==2 ? Publisher.GitHubArguments(download,path) : null;
        Uri deployment=publish ? Publisher.Deployment(endpoint.Text) : null;
        if (publish && secret.Length<32) throw new ArgumentException("Enter the Apps Script publisher key.");
        bool all=publish && fleet.Checked;
        var devices=publish && !all ? Publisher.DeviceIds(ids.Text) : new string[0];
        string audience=all ? "ALL COMPUTERS" : string.Join(", ",devices);
        bool printLogger=publish && operation.SelectedIndex==0;
        bool installer=publish && operation.SelectedIndex==1;
        bool autoSave=publish && operation.SelectedIndex==3;
        if (installer && !string.Equals(Path.GetExtension(path),".exe",StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("Select a Windows .exe installer.");
        string name=Path.GetFileName(path);
        // Keep the bytes stable from manifest generation through upload and approval.
        using (var input=File.OpenRead(path))
        {
            status.Text="Reading file…";
            Dictionary<string,object> release=null;
            if (printLogger)
                release=await Task.Run(()=>Publisher.Manifest(path,download));
            string digest;
            if (release!=null) digest=(string)release["sha256"];
            else digest=await Task.Run(()=> { using (var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant(); });
            if (installer && input.Length==0) throw new InvalidDataException("The selected installer is empty.");
            string summary=name+"\nDownload: "+download.GetLeftPart(UriPartial.Path);
            if (mode==1) summary+="\nUpload to: "+put.GetLeftPart(UriPartial.Path);
            if (printLogger) summary+="\nBuild: "+release["version"];
            if (publish) summary+="\nRecipients: "+audience;
            string prompt="Upload this file only?";
            if (publish) prompt=printLogger ? "Offer this Print Logger update?" :
                installer ? "Offer this installer for the recipient to run?" :
                autoSave ? "Save this file automatically on the selected recipients?" : "Offer this file for download?";
            if (MessageBox.Show(this,summary+"\n\n"+prompt,Text,MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)
            { status.Text="Cancelled."; return; }
            if (mode!=0) {
                status.Text="Uploading "+name+"…";
                await Task.Run(()=> { if (mode==1) Publisher.Put(put,path); else Publisher.UploadGitHub(ghArgs); });
            }
            status.Text="Verifying the direct download…";
            await Task.Run(()=>Publisher.Verify(download,input.Length,digest));
            if (!publish) { status.Text="Uploaded and verified."; return; }
            status.Text="Publishing the verified file…";
            string scope=all ? "fleet" : "devices";
            object payload;
            string confirmationField, confirmationValue;
            if (printLogger) {
                payload=new {action="publish",scope,devices,release};
                confirmationField="version";
                confirmationValue=(string)release["version"];
            } else {
                string kind=installer ? "installer" : "file";
                string action=autoSave ? "deliverAutoSave" : "deliver";
                string url=download.AbsoluteUri;
                long size=input.Length;
                string fingerprint=new JavaScriptSerializer().Serialize(new {endpoint=deployment.AbsoluteUri,action,kind,name,url,size,digest,scope,devices});
                if (pendingFingerprint!=fingerprint) {
                    pendingFingerprint=fingerprint;
                    pendingDeliveryId=Guid.NewGuid().ToString("N");
                }
                string id=pendingDeliveryId;
                payload=new {action,scope,devices,delivery=new {id,kind,name,url,size,sha256=digest}};
                confirmationField="id";
                confirmationValue=id;
            }
            var reply=await Task.Run(()=>Publisher.Call(deployment,secret,payload));
            if (!reply.ContainsKey(confirmationField) || !object.Equals(reply[confirmationField],confirmationValue) ||
                !reply.ContainsKey("scope") || !object.Equals(reply["scope"],scope) ||
                !reply.ContainsKey("devices") || !(reply["devices"] is IList) ||
                !((IList)reply["devices"]).Cast<object>().SequenceEqual(devices))
                throw new InvalidDataException("The server did not confirm the selected file and recipients. Check approvals before retrying.");
            if (!printLogger) pendingFingerprint=pendingDeliveryId=null;
            status.Text="Offered "+(printLogger ? confirmationValue : name)+" to "+audience+".";
            selected.Checked=true;
        }
    }

    [STAThread]
    static void Main()
    {
        ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new PublisherForm());
    }
}
