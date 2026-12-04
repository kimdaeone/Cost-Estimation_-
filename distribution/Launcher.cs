using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class Launcher
{
    private static readonly Uri Feed = new Uri(ReleaseSource.Url);
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    private static readonly Regex Tag = new Regex(@"^v1\.0\.(0|[1-9][0-9]{0,9})$");
    private const string Archive = "takeoff-windows.zip";
    private const string Checksum = "takeoff-windows.sha256";
    private static string home;
    private static Form progress;
    private static Label status;

    public sealed class Asset { public string name { get; set; } public string browser_download_url { get; set; } }
    public sealed class Release {
        public string tag_name { get; set; }
        public bool prerelease { get; set; }
        public bool draft { get; set; }
        public Asset[] assets { get; set; }
    }
    public sealed class State {
        public string version { get; set; }
        public string previous { get; set; }
        public string failedStart { get; set; }
    }
    public sealed class Running { public string version { get; set; } public int pid { get; set; } }

    private static string Child(string root, string name) { return Path.Combine(root, name); }
    private static void Log(string note) {
        if (home != null) File.AppendAllText(Child(home, "launcher.log"), DateTimeOffset.Now.ToString("o") + " " + note + Environment.NewLine);
    }
    private static void ShowStatus(string text) {
        if (status != null) { status.Text = text; progress.Refresh(); }
        Log(text);
    }
    private static long Build(string tag) {
        var match = Tag.Match(tag ?? "");
        if (!match.Success) throw new InvalidDataException("릴리스 버전 형식이 올바르지 않습니다.");
        return long.Parse(match.Groups[1].Value);
    }
    private static string VersionDir(string tag) {
        Build(tag);
        return Child(Child(home, "versions"), tag);
    }
    private static void ValidatePackage(string dir, string tag) {
        var marker = File.ReadAllText(Child(dir, "version.txt")).Trim();
        if ((marker != tag && marker != tag.Substring(1)) || !File.Exists(Child(dir, "TakeoffApp.exe")))
            throw new InvalidDataException("배포 파일의 버전 또는 적산 실행 파일을 확인하세요.");
    }
    private static string AssetUrl(Release release, string name) {
        var asset = (release.assets ?? new Asset[0]).Single(a => a.name == name);
        var url = new Uri(asset.browser_download_url);
        if (Feed.IsLoopback) {
            if (url.GetLeftPart(UriPartial.Authority) != Feed.GetLeftPart(UriPartial.Authority))
                throw new InvalidDataException("시험 배포 주소를 확인하세요.");
        } else {
            var repository = string.Join("/", Feed.AbsolutePath.Split('/').Skip(2).Take(2));
            var expected = "https://github.com/" + repository + "/releases/download/" + release.tag_name + "/" + name;
            if (!String.Equals(url.AbsoluteUri, expected, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("등록한 GitHub 저장소의 릴리스 파일을 찾을 수 없습니다.");
        }
        return url.AbsoluteUri;
    }
    private static string Download(string url, Stream output, long limit) {
        var request = (HttpWebRequest)WebRequest.Create(url);
        request.UserAgent = "Takeoff-Windows-Updater";
        request.Timeout = 10000;
        request.ReadWriteTimeout = 30000;
        using (var response = (HttpWebResponse)request.GetResponse())
        using (var input = response.GetResponseStream())
        using (var hash = SHA256.Create()) {
            if (!Feed.IsLoopback && response.ResponseUri.Scheme != Uri.UriSchemeHttps)
                throw new InvalidDataException("HTTPS 배포 주소가 필요합니다.");
            var buffer = new byte[128 * 1024];
            long size = 0;
            int count;
            while ((count = input.Read(buffer, 0, buffer.Length)) > 0) {
                size += count;
                if (size > limit) throw new InvalidDataException("배포 파일의 크기를 확인하세요.");
                hash.TransformBlock(buffer, 0, count, buffer, 0);
                output.Write(buffer, 0, count);
                if (progress != null) Application.DoEvents();
            }
            hash.TransformFinalBlock(new byte[0], 0, 0);
            return BitConverter.ToString(hash.Hash).Replace("-", "").ToLowerInvariant();
        }
    }
    private static string FetchText(string url, long limit) {
        using (var output = new MemoryStream()) {
            Download(url, output, limit);
            return Encoding.UTF8.GetString(output.ToArray()).TrimStart('\uFEFF').Trim();
        }
    }
    private static void Extract(string file, string destination) {
        long size = 0;
        using (var zip = ZipFile.OpenRead(file)) {
            if (zip.Entries.Count > 20000) throw new InvalidDataException("배포 파일 개수를 확인하세요.");
            foreach (var entry in zip.Entries) {
                var raw = entry.FullName.Replace('\\', '/');
                var parts = raw.TrimEnd('/').Split('/');
                if (parts.Any(s => s.Length == 0 || s == "." || s == ".." || s.EndsWith(".") || s.EndsWith(" ") ||
                        s.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 ||
                        Regex.IsMatch(s, @"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)", RegexOptions.IgnoreCase)))
                    throw new InvalidDataException("배포 파일 안의 경로가 올바르지 않습니다.");
                var path = Path.GetFullPath(Child(destination, String.Join("/", parts)));
                if (!path.StartsWith(destination + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("배포 파일 안의 경로를 확인하세요.");
                if (raw.EndsWith("/")) { Directory.CreateDirectory(path); continue; }
                checked { size += entry.Length; }
                if (size > 2L * 1024 * 1024 * 1024) throw new InvalidDataException("배포 파일의 압축 해제 크기를 확인하세요.");
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                using (var input = entry.Open())
                using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write)) input.CopyTo(output);
            }
        }
    }
    private static void Probe(string dir) {
        using (var app = Process.Start(new ProcessStartInfo(Child(dir, "TakeoffApp.exe"), "--probe") {
            WorkingDirectory = dir, UseShellExecute = false, CreateNoWindow = true
        })) {
            if (!app.WaitForExit(120000)) { app.Kill(); app.WaitForExit(); throw new TimeoutException("새 엔진 응답 시간 초과"); }
            if (app.ExitCode != 0) throw new InvalidDataException("새 엔진의 실행 검사가 실패했습니다.");
        }
    }
    private static State ReadState() {
        var file = Child(home, "current.json");
        if (!File.Exists(file)) return new State();
        var state = Json.Deserialize<State>(File.ReadAllText(file));
        if (state == null || state.version == null) throw new InvalidDataException("설치 기록을 읽을 수 없습니다.");
        try { ValidatePackage(VersionDir(state.version), state.version); }
        catch (Exception) {
            if (state.previous == null) throw;
            ValidatePackage(VersionDir(state.previous), state.previous);
            state = new State { version = state.previous };
            Save(state);
        }
        return state;
    }
    private static void Save(State state) {
        var file = Child(home, "current.json");
        var pending = file + ".new";
        File.WriteAllText(pending, Json.Serialize(state), new UTF8Encoding(false));
        if (File.Exists(file)) File.Replace(pending, file, null);
        else File.Move(pending, file);
    }
    private static void RemoveOwned(string root, string path) {
        var full = Path.GetFullPath(path);
        if (!String.Equals(Path.GetDirectoryName(full), Path.GetFullPath(root), StringComparison.OrdinalIgnoreCase))
            throw new IOException("설치 폴더 범위를 벗어났습니다.");
        if (Directory.Exists(full) && (File.GetAttributes(full) & FileAttributes.ReparsePoint) == 0)
            Directory.Delete(full, true);
    }
    private static void Install(Release release, State state) {
        var tag = release.tag_name;
        var versions = Directory.CreateDirectory(Child(home, "versions")).FullName;
        var stage = Directory.CreateDirectory(Child(versions, ".stage-" + Guid.NewGuid().ToString("N"))).FullName;
        try {
            var archive = Child(stage, Archive);
            var expected = FetchText(AssetUrl(release, Checksum), 2048).Split((char[])null, StringSplitOptions.RemoveEmptyEntries).First();
            if (!Regex.IsMatch(expected, "^[a-fA-F0-9]{64}$")) throw new InvalidDataException("배포 파일 확인값을 읽을 수 없습니다.");
            ShowStatus("도면 적산 " + tag + " 다운로드 중");
            using (var output = File.Create(archive)) {
                var actual = Download(AssetUrl(release, Archive), output, 512L * 1024 * 1024);
                if (!String.Equals(expected, actual, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("배포 파일의 SHA-256 확인값이 일치하지 않습니다.");
            }
            ShowStatus("새 적산 엔진을 검사하고 있습니다.");
            var package = Directory.CreateDirectory(Child(stage, "app")).FullName;
            Extract(archive, package);
            ValidatePackage(package, tag);
            var target = VersionDir(tag);
            // A probe runs in its final path, before it can become the current edition.
            if (Directory.Exists(target)) RemoveOwned(versions, target);
            Directory.Move(package, target);
            try { Probe(target); }
            catch { RemoveOwned(versions, target); throw; }
            var next = new State { version = tag, previous = state.version };
            Save(next);
            state.previous = next.previous;
            state.version = next.version;
            foreach (var dir in Directory.GetDirectories(versions)) {
                var name = Path.GetFileName(dir);
                if (Tag.IsMatch(name) && name != state.version && name != state.previous) {
                    try { RemoveOwned(versions, dir); } catch (IOException ex) { Log(ex.Message); }
                }
            }
        } finally { RemoveOwned(versions, stage); }
    }
    private static bool AppActive() {
        var file = Child(Child(home, "projects"), ".active.lock");
        if (!File.Exists(file)) return false;
        try {
            using (var stream = new FileStream(file, FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite)) {
                stream.Lock(0, 1); stream.Unlock(0, 1);
            }
            return false;
        } catch (IOException) { return true; }
    }
    private static void Check(State state) {
        if (state.version != null && AppActive()) { Log("실행 중인 작업을 유지합니다. 종료 후 다음 시작 때 업데이트합니다."); return; }
        try {
            ShowStatus("도면 적산 업데이트 확인 중");
            var release = Json.Deserialize<Release>(FetchText(Feed.AbsoluteUri, 2 * 1024 * 1024));
            if (release == null || release.draft || release.prerelease) throw new InvalidDataException("정식 릴리스를 확인하세요.");
            var number = Build(release.tag_name);
            if (release.tag_name != state.failedStart && (state.version == null || number > Build(state.version)))
                Install(release, state);
        } catch (Exception ex) {
            if (state.version == null) throw;
            Log("기존 버전 " + state.version + " 사용. " + ex.Message);
        }
    }
    private static void ShellShortcut(string target) {
        var menu = Child(Environment.GetEnvironmentVariable("APPDATA"), @"Microsoft\Windows\Start Menu\Programs");
        Directory.CreateDirectory(menu);
        var link = Child(menu, "도면 적산.lnk");
        if (File.Exists(link)) return;
        var type = Type.GetTypeFromProgID("WScript.Shell", true);
        var shell = Activator.CreateInstance(type);
        var shortcut = type.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[]{link});
        var shortcutType = shortcut.GetType();
        shortcutType.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[]{target});
        shortcutType.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
    }
    private static void InstallBootstrap(bool shortcut) {
        var original = Assembly.GetExecutingAssembly().Location;
        var target = Child(home, "TakeoffLauncher.exe");
        if (!String.Equals(original, target, StringComparison.OrdinalIgnoreCase) && !File.Exists(target))
            File.Copy(original, target);
        if (shortcut) ShellShortcut(target);
    }
    // Windows command-line quoting preserves paths and literal quotes in forwarded values.
    private static string Quote(string value) {
        return "\"" + Regex.Replace(value, @"(\\*)""", m => new string('\\', m.Groups[1].Length * 2 + 1) + "\"")
            .TrimEnd('\\') + new string('\\', 2 * (value.Length - value.TrimEnd('\\').Length)) + "\"";
    }
    private static bool Ready(string file, int pid, string version) {
        if (!File.Exists(file)) return false;
        try {
            var info = Json.Deserialize<Running>(File.ReadAllText(file));
            return info != null && info.pid == pid && (info.version == version || "v" + info.version == version);
        } catch (IOException) { return false; }
        catch (ArgumentException) { return false; }
    }
    private static void StartEdition(string version, string data, List<string> forwarded) {
        var dir = VersionDir(version);
        var command = new List<string> {"--data-dir", data};
        command.AddRange(forwarded);
        bool alreadyOpen = AppActive();
        using (var child = Process.Start(new ProcessStartInfo(Child(dir, "TakeoffApp.exe"),
                String.Join(" ", command.Select(Quote))) {
            WorkingDirectory = dir, UseShellExecute = false, CreateNoWindow = true
        })) {
            if (alreadyOpen) return; // The second invocation opens the existing browser page.
            var timer = Stopwatch.StartNew();
            while (!child.WaitForExit(100)) {
                if (Ready(Child(data, ".active.json"), child.Id, version)) return;
                if (progress != null) Application.DoEvents();
                if (timer.Elapsed < TimeSpan.FromSeconds(30)) continue;
                child.Kill(); child.WaitForExit();
                throw new TimeoutException("적산 화면 시작 시간 초과");
            }
            if (child.ExitCode == 0 && AppActive()) return;
            throw new IOException("적산 화면을 시작할 수 없습니다. 종료 코드 " + child.ExitCode);
        }
    }
    private static void OpenVerified(State state, List<string> forwarded) {
        var data = Directory.CreateDirectory(Child(home, "projects")).FullName;
        ShowStatus("도면 적산 " + state.version + " 여는 중");
        try { StartEdition(state.version, data, forwarded); }
        catch (Exception error) {
            if (state.previous == null || AppActive()) throw;
            Log("이전 버전으로 시작 재시도. " + error.Message);
            StartEdition(state.previous, data, forwarded);
            var fallback = new State { version = state.previous, failedStart = state.version };
            Save(fallback);
            state.version = fallback.version;
            state.previous = null;
        }
    }
    private static int Run(string[] args) {
        bool custom = false, checkOnly = false;
        var forwarded = new List<string>();
        home = Child(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "Takeoff");
        for (int i = 0; i < args.Length; ++i) {
            if (args[i] == "--home" && i + 1 < args.Length) { home = Path.GetFullPath(args[++i]); custom = true; }
            else if (args[i] == "--check-only") checkOnly = true;
            else if (args[i] == "--") { forwarded.AddRange(args.Skip(i + 1)); break; }
            else throw new ArgumentException("알 수 없는 실행 옵션입니다.");
        }
        Directory.CreateDirectory(home);
        if (!custom && !checkOnly) {
            progress = new Form {Text="도면 적산", Width=390, Height=104, StartPosition=FormStartPosition.CenterScreen,
                                 ControlBox=false, FormBorderStyle=FormBorderStyle.FixedDialog};
            status = new Label {Left=16, Top=18, AutoSize=true, Text="도면 적산을 여는 중입니다."};
            progress.Controls.Add(status); progress.Show(); progress.Refresh();
        }
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        // Mutex name depends on the canonical install folder, so isolated test installs never contend.
        string key;
        using (var sha = SHA256.Create())
            key = BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(Path.GetFullPath(home).ToUpperInvariant()))).Replace("-", "");
        using (var mutex = new Mutex(false, @"Local\TakeoffUpdater-" + key)) {
            bool acquired = false;
            try {
                try { acquired = mutex.WaitOne(TimeSpan.FromMinutes(3)); } catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) throw new IOException("다른 업데이트가 진행 중입니다.");
                var state = ReadState();
                Check(state);
                InstallBootstrap(!custom);
                if (!checkOnly) OpenVerified(state, forwarded);
                Log("사용 버전 " + state.version);
                return 0;
            } finally { if (acquired) mutex.ReleaseMutex(); }
        }
    }
    [STAThread]
    private static int Main(string[] args) {
        try { return Run(args); }
        catch (Exception ex) {
            try { Log(ex.ToString()); } catch (Exception) { }
            if (!args.Contains("--home") && !args.Contains("--check-only"))
                MessageBox.Show(ex.Message, "도면 적산", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        } finally { if (progress != null) progress.Dispose(); }
    }
}
