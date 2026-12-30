// Clippy's setup program. With the payload inside it installs; without it, it is the uninstaller.
// For yourself only: no administrator rights, nothing outside his folder but shortcuts, the entry in
// Windows' list of apps, and his add-on in Claude Code.
//   /silent  /dir=<folder>  /nodesktop  /nostart  /nolist (no shortcuts or list entry)  /all (uninstall: your things too)
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

static class Program
{
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\ClippyForClaudeCode";
    const string Uninstaller = "Uninstall Clippy.exe";
    static readonly string[] Folders = { "python", "art", "sheets", "mod", "installer", "screenshots", "link", "search", "update-download", "__pycache__" };
    static readonly string[] Yours = { "clippy.json", "ideas.json" };
    static readonly string[] YourFolders = { "notes", "icons" };

    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern bool EnumWindows(Each each, IntPtr l);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    delegate bool Each(IntPtr h, IntPtr l);

    static Stream Inside(string name) { return Assembly.GetExecutingAssembly().GetManifestResourceStream(name); }
    static string Version { get { return Assembly.GetExecutingAssembly().GetName().Version.ToString(3); } }
    static string Desktop { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Clippy.lnk"); } }
    static string StartMenu { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Clippy.lnk"); } }

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool installing = Inside("payload") != null;
        string dir = args.Where(a => a.StartsWith("/dir=")).Select(a => a.Substring(5)).FirstOrDefault();
        if (dir == null) dir = installing ? Before() ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Clippy")
                                          : Path.GetDirectoryName(Application.ExecutablePath);
        if (!args.Contains("/silent"))
        {
            Application.Run(new Window(installing, dir));
            return 0;
        }
        try
        {
            if (installing) dir = Own(dir);
            if (installing) Install(dir, !args.Contains("/nodesktop"), !args.Contains("/nolist"), Console.WriteLine);
            else Remove(dir, args.Contains("/all"), Console.WriteLine);
            if (installing && !args.Contains("/nostart")) Start(dir);
            return 0;
        }
        catch (Exception e) { Console.WriteLine(e.Message); return 1; }
    }

    static string Before()
    {
        using (var key = Registry.CurrentUser.OpenSubKey(Key))
        {
            var there = key == null ? null : key.GetValue("InstallLocation") as string;
            return there != null && File.Exists(Path.Combine(there, "clippy.pyw")) ? there : null;
        }
    }

    /// A folder of his own: never loose among other files.
    public static string Own(string dir)
    {
        dir = Path.GetFullPath(dir);
        bool his = File.Exists(Path.Combine(dir, "clippy.pyw"));
        return his || !Directory.Exists(dir) || !Directory.EnumerateFileSystemEntries(dir).Any() ? dir : Path.Combine(dir, "Clippy");
    }

    /// There is only ever one Clippy, so any running one has to go first.
    static void Close()
    {
        var found = new HashSet<uint>();
        EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            var title = new StringBuilder(64);
            uint pid;
            if (GetWindowText(h, title, 64) > 0 && title.ToString() == "Clippy" && GetWindowThreadProcessId(h, out pid) != 0) found.Add(pid);
            return true;
        }, IntPtr.Zero);
        foreach (var pid in found)
            try
            {
                using (var process = Process.GetProcessById((int)pid))
                    if (process.ProcessName.ToLowerInvariant() == "pythonw") { process.Kill(); process.WaitForExit(5000); }
            }
            catch (Exception) { }  // already gone
    }

    public static string Install(string dir, bool desktop, bool list, Action<string> say)
    {
        dir = Own(dir);
        if (Directory.Exists(Path.Combine(dir, ".git"))) throw new Exception("That folder is a working copy of Clippy's code. Choose another one.");
        say("Closing Clippy if he's open...");
        Close();
        say("Copying Clippy...");
        Directory.CreateDirectory(dir);
        string root = Path.GetFullPath(dir).TrimEnd('\\') + "\\";
        var old = Path.Combine(dir, "python");
        if (Directory.Exists(old)) Directory.Delete(old, true);
        using (var zip = new ZipArchive(Inside("payload"), ZipArchiveMode.Read))
            foreach (var entry in zip.Entries)
            {
                var to = Path.GetFullPath(Path.Combine(dir, entry.FullName));
                if (!to.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new Exception("The setup file is damaged. Download it again.");
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                entry.ExtractToFile(to, true);
            }
        using (var from = Inside("uninstaller"))
        using (var to = File.Create(Path.Combine(dir, Uninstaller))) from.CopyTo(to);
        if (list)
        {
            Shortcut(StartMenu, dir);
            if (desktop) Shortcut(Desktop, dir);
            using (var key = Registry.CurrentUser.CreateSubKey(Key))
            {
                key.SetValue("DisplayName", "Clippy for Claude Code");
                key.SetValue("DisplayVersion", Version);
                key.SetValue("DisplayIcon", Path.Combine(dir, "icon.ico"));
                key.SetValue("Publisher", "flamethrower451 (unofficial fan project)");
                key.SetValue("InstallLocation", dir);
                key.SetValue("UninstallString", "\"" + Path.Combine(dir, Uninstaller) + "\"");
                key.SetValue("URLInfoAbout", "https://github.com/flamethrower451/clippy-for-claude-code");
                key.SetValue("EstimatedSize", (int)(Directory.EnumerateFiles(dir, "*", SearchOption.AllDirectories).Sum(f => new FileInfo(f).Length) / 1024), RegistryValueKind.DWord);
                key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }
        say("Connecting him to Claude Code...");
        var said = Python(dir, "setup.py --no-start");
        say(said);
        return said;
    }

    static string Python(string dir, string arguments)
    {
        var info = new ProcessStartInfo(Path.Combine(dir, @"python\python.exe"), "-B " + arguments)
        {
            WorkingDirectory = dir, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        using (var process = Process.Start(info))
        {
            var problems = new StringBuilder();
            process.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) problems.AppendLine(e.Data); };
            process.BeginErrorReadLine();
            var said = process.StandardOutput.ReadToEnd();
            process.WaitForExit();
            if (process.ExitCode != 0) throw new Exception("Clippy was copied, but setting him up didn't finish:\n\n" + said + problems);
            return said.Trim();
        }
    }

    public static void Start(string dir)
    {
        Process.Start(new ProcessStartInfo(Path.Combine(dir, @"python\pythonw.exe"), "-B clippy.pyw") { WorkingDirectory = dir, UseShellExecute = false });
    }

    static void Shortcut(string file, string dir)
    {
        var type = Type.GetTypeFromProgID("WScript.Shell");
        var shell = Activator.CreateInstance(type);
        var link = type.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { file });
        Action<string, object> set = (name, value) => link.GetType().InvokeMember(name, BindingFlags.SetProperty, null, link, new[] { value });
        set("TargetPath", Path.Combine(dir, @"python\pythonw.exe"));
        set("Arguments", "-B clippy.pyw");
        set("WorkingDirectory", dir);
        set("IconLocation", Path.Combine(dir, "icon.ico"));
        set("Description", "Clippy for Claude Code");
        link.GetType().InvokeMember("Save", BindingFlags.InvokeMethod, null, link, null);
    }

    /// Only takes out a shortcut that opens this copy.
    static void DropShortcut(string file, string dir)
    {
        if (!File.Exists(file)) return;
        var type = Type.GetTypeFromProgID("WScript.Shell");
        var link = type.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, Activator.CreateInstance(type), new object[] { file });
        var opens = (string)link.GetType().InvokeMember("WorkingDirectory", BindingFlags.GetProperty, null, link, null);
        if (string.Equals(opens.TrimEnd('\\'), dir.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase)) File.Delete(file);
    }

    /// Takes out what the setup put in. Folders Claude worked in ("chats", "projects") are never touched.
    public static void Remove(string dir, bool all, Action<string> say)
    {
        dir = Path.GetFullPath(dir);
        if (!File.Exists(Path.Combine(dir, "clippy.pyw")) || !Directory.Exists(Path.Combine(dir, "python")) || Directory.Exists(Path.Combine(dir, ".git")))
            throw new Exception("There is no installed Clippy in " + dir);
        say("Closing Clippy...");
        Close();
        say("Disconnecting him from Claude Code...");
        try { Python(dir, "setup.py --remove"); } catch (Exception e) { say(e.Message); }
        say("Removing his files...");
        foreach (var name in Folders.Concat(all ? YourFolders : new string[0]))
            if (Directory.Exists(Path.Combine(dir, name))) Directory.Delete(Path.Combine(dir, name), true);
        var own = Application.ExecutablePath;
        foreach (var file in Directory.GetFiles(dir))
            if (!string.Equals(file, own, StringComparison.OrdinalIgnoreCase) && (all || !Yours.Contains(Path.GetFileName(file).ToLowerInvariant()))) File.Delete(file);
        DropShortcut(Desktop, dir);
        DropShortcut(StartMenu, dir);
        var listed = Before(Key);
        if (listed != null && string.Equals(listed.TrimEnd('\\'), dir.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase)) Registry.CurrentUser.DeleteSubKey(Key, false);
        foreach (var name in new[] { "chats", "projects" })  // only when there is nothing in them
            if (Directory.Exists(Path.Combine(dir, name)) && !Directory.EnumerateFileSystemEntries(Path.Combine(dir, name)).Any()) Directory.Delete(Path.Combine(dir, name));
        if (string.Equals(Path.GetDirectoryName(own), dir, StringComparison.OrdinalIgnoreCase))  // this program itself, once it has closed
            Process.Start(new ProcessStartInfo("cmd.exe", "/c ping -n 4 127.0.0.1 >nul & del \"" + own + "\" & rmdir \"" + dir + "\"")
                { CreateNoWindow = true, UseShellExecute = false, WorkingDirectory = Path.GetTempPath() });
    }

    static string Before(string name)
    {
        using (var key = Registry.CurrentUser.OpenSubKey(name)) return key == null ? null : key.GetValue("InstallLocation") as string;
    }

    class Window : Form
    {
        readonly bool installing;
        string dir;
        readonly Label words, where;
        readonly CheckBox tick;
        readonly Button go, change;
        readonly ProgressBar bar;
        bool finished, busy;

        public Window(bool installing, string dir)
        {
            this.installing = installing;
            this.dir = dir;
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = new Font("Segoe UI", 9.75f);
            Text = installing ? "Clippy Setup" : "Remove Clippy";
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.White;
            ClientSize = new Size(520, 300);
            var picture = new PictureBox { SizeMode = PictureBoxSizeMode.Zoom, Bounds = new Rectangle(20, 24, 96, 96), Image = new Icon(Icon.ExtractAssociatedIcon(Application.ExecutablePath), 256, 256).ToBitmap() };
            using (var stream = Inside("picture")) if (stream != null) picture.Image = new Bitmap(Image.FromStream(stream));
            var title = new Label { Text = installing ? "Clippy for Claude Code" : "Remove Clippy?", Font = new Font("Segoe UI Semibold", 15f), Bounds = new Rectangle(132, 20, 370, 34) };
            words = new Label { Bounds = new Rectangle(134, 60, 366, 112), Text = installing
                ? "It looks like you're trying to install Clippy!\n\nEverything he needs is included. He goes in a folder of his own, just for you, and gets connected to Claude Code if you have it."
                : "He'll say goodbye and be taken out of Claude Code. Your chats with Claude are not touched." };
            tick = new CheckBox { Bounds = new Rectangle(136, 176, 366, 24), Text = installing ? "Put a shortcut on the desktop" : "Also delete my ideas, notes and settings", Checked = installing };
            where = new Label { Bounds = new Rectangle(20, 212, 392, 22), AutoEllipsis = true, ForeColor = Color.DimGray, Text = (installing ? "Goes in: " : "In: ") + dir };
            change = new Button { Text = "Change...", Bounds = new Rectangle(418, 207, 84, 28), Visible = installing };
            bar = new ProgressBar { Bounds = new Rectangle(20, 257, 370, 20), Style = ProgressBarStyle.Marquee, Visible = false };
            go = new Button { Text = installing ? "Install" : "Remove", Bounds = new Rectangle(402, 250, 100, 34) };
            Controls.AddRange(new Control[] { picture, title, words, tick, where, change, bar, go });
            AcceptButton = go;
            change.Click += delegate
            {
                using (var pick = new FolderBrowserDialog { Description = "Where should Clippy live?" })
                    if (pick.ShowDialog(this) == DialogResult.OK) { this.dir = Own(pick.SelectedPath); where.Text = "Goes in: " + this.dir; }
            };
            go.Click += delegate { if (finished) Close(); else Work(); };
            FormClosing += delegate(object s, FormClosingEventArgs e) { if (busy) e.Cancel = true; };
        }

        void Work()
        {
            busy = true;
            go.Enabled = change.Enabled = tick.Enabled = false;
            bar.Visible = true;
            bool ticked = tick.Checked;
            Action<string> say = text => BeginInvoke((Action)(() => { if (busy) words.Text = text; }));
            var worker = new Thread(delegate()
            {
                string done = null, problem = null;
                try
                {
                    if (installing)
                    {
                        dir = Own(dir);
                        done = Install(dir, ticked, true, say);
                        Start(dir);
                    }
                    else Remove(dir, ticked, say);
                }
                catch (Exception e) { problem = e.Message; }
                BeginInvoke((Action)(() => Done(done, problem)));
            });
            worker.SetApartmentState(ApartmentState.STA);
            worker.Start();
        }

        void Done(string said, string problem)
        {
            busy = false;
            bar.Visible = false;
            go.Enabled = true;
            if (problem != null)
            {
                words.Text = "That didn't work. You can try again.";
                change.Enabled = tick.Enabled = true;
                MessageBox.Show(this, problem, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            finished = true;
            go.Text = "Close";
            tick.Visible = change.Visible = where.Visible = false;
            words.Height = LogicalToDeviceUnits(170);
            words.Text = installing
                ? "He's on your desktop. Click him for your chats, drag him anywhere, and right-click him for Settings.\n\nIf Claude is open, close it and open it again so he can keep up with it."
                  + (said.Contains("NOTE:") ? "\n\n" + said.Substring(said.IndexOf("NOTE:") + 5).Trim() : "")
                : "Clippy is gone. Thanks for having him!" + (tick.Checked ? "" : "\n\nYour ideas, notes and settings are still in\n" + dir);
        }
    }
}
