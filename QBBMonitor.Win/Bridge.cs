using System.IO;
using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace QBBMonitor.Win;

/// <summary>调用 qbb_app_bridge.py 的统一桥接。所有筛选/分页逻辑在 Python 侧。</summary>
public static class Bridge
{
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNameCaseInsensitive = true,
        WriteIndented = true,
    };

    public static string ConfigPath =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                     "QBBMonitor", "config.json");

    public static string ScriptPath(string projectRoot) =>
        Path.Combine(projectRoot, "qbb_app_bridge.py");

    public static bool CheckPython(string exe, string prefix)
    {
        try
        {
            var psi = new ProcessStartInfo(exe)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = true,
                RedirectStandardOutput = true,
            };
            if (!string.IsNullOrEmpty(prefix)) psi.ArgumentList.Add(prefix);
            psi.ArgumentList.Add("-c");
            psi.ArgumentList.Add("import sys, tomllib; sys.exit(0 if sys.version_info >= (3,11) else 1)");
            using var p = Process.Start(psi);
            if (p == null) return false;
            if (!p.WaitForExit(5000)) { p.Kill(true); return false; }
            return p.ExitCode == 0;
        }
        catch { return false; }
    }

    public static (string Exe, string Prefix) ResolvePython(string projectRoot)
    {
        var venv = Path.Combine(projectRoot, ".venv", "Scripts", "python.exe");
        if (File.Exists(venv) && CheckPython(venv, "")) return (venv, "");
        if (CheckPython("py", "-3")) return ("py", "-3");
        if (CheckPython("python", "")) return ("python", "");
        return ("py", "-3");
    }

    public static async Task<string> RunRawAsync(string projectRoot, params string[] args)
    {
        var script = ScriptPath(projectRoot);
        if (!File.Exists(script))
            throw new FileNotFoundException($"未找到桥接脚本: {script}", script);
        var (exe, prefix) = ResolvePython(projectRoot);
        var psi = new ProcessStartInfo(exe)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            WorkingDirectory = projectRoot,
        };
        if (!string.IsNullOrEmpty(prefix)) psi.ArgumentList.Add(prefix);
        psi.ArgumentList.Add(script);
        foreach (var a in args) psi.ArgumentList.Add(a);

        using var p = Process.Start(psi) ?? throw new InvalidOperationException("无法启动 Python 解释器");
        using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(180));
        var outTask = p.StandardOutput.ReadToEndAsync();
        var errTask = p.StandardError.ReadToEndAsync();
        try
        {
            await p.WaitForExitAsync(cts.Token);
        }
        catch (OperationCanceledException)
        {
            p.Kill(true);
            throw new TimeoutException("桥接命令超时");
        }
        var stdout = await outTask;
        var stderr = await errTask;
        if (p.ExitCode != 0)
            throw new InvalidOperationException($"桥接命令失败({string.Join(' ', args)}): {stderr.Trim()}");
        return stdout;
    }

    public static async Task<T> RunJsonAsync<T>(string projectRoot, params string[] args) where T : class
    {
        var text = await RunRawAsync(projectRoot, args);
        return JsonSerializer.Deserialize<T>(text, JsonOpts)
               ?? throw new InvalidOperationException("桥接返回空 JSON");
    }

    public static AppConfig LoadConfig()
    {
        try
        {
            var dir = Path.GetDirectoryName(ConfigPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            if (File.Exists(ConfigPath))
            {
                var text = File.ReadAllText(ConfigPath, Encoding.UTF8);
                return JsonSerializer.Deserialize<AppConfig>(text, JsonOpts) ?? new AppConfig();
            }
        }
        catch { /* 损坏时降级为默认配置 */ }
        return new AppConfig();
    }

    public static void SaveConfig(AppConfig cfg)
    {
        var dir = Path.GetDirectoryName(ConfigPath);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        File.WriteAllText(ConfigPath, JsonSerializer.Serialize(cfg, JsonOpts), new UTF8Encoding(false));
    }

    public static async Task<BridgeStatus> StatusAsync(string root) =>
        await RunJsonAsync<BridgeStatus>(root, "status");

    public static async Task<Dictionary<string, string>> VariablesAsync(string root) =>
        await RunJsonAsync<Dictionary<string, string>>(root, "variables");

    public static async Task<SimpleResult> TestNotifyAsync(string root) =>
        await RunJsonAsync<SimpleResult>(root, "test-notify");

    public static async Task<AppConfig> ExportConfigAsync(string root) =>
        await RunJsonAsync<AppConfig>(root, "export-config");

    public static async Task<SimpleResult> ListenerStartAsync(string root) =>
        await RunJsonAsync<SimpleResult>(root, "listener-start");

    public static async Task<SimpleResult> ListenerStopAsync(string root) =>
        await RunJsonAsync<SimpleResult>(root, "listener-stop");

    public static async Task<HistoryPage> HistoryAsync(string root, int offset, int limit,
        string query, string fromDate, string toDate, string fromTime, string toTime)
    {
        var args = new List<string> { "history", "--offset", offset.ToString(), "--limit", limit.ToString() };
        if (!string.IsNullOrWhiteSpace(query)) { args.Add("--query"); args.Add(query); }
        if (!string.IsNullOrWhiteSpace(fromDate)) { args.Add("--from-date"); args.Add(fromDate); }
        if (!string.IsNullOrWhiteSpace(toDate)) { args.Add("--to-date"); args.Add(toDate); }
        if (!string.IsNullOrWhiteSpace(fromTime)) { args.Add("--from-time"); args.Add(fromTime); }
        if (!string.IsNullOrWhiteSpace(toTime)) { args.Add("--to-time"); args.Add(toTime); }
        return await RunJsonAsync<HistoryPage>(root, args.ToArray());
    }

    public static async Task<List<LogFileInfo>> LogFilesAsync(string root) =>
        await RunJsonAsync<List<LogFileInfo>>(root, "log-files");

    public static async Task<LogPage> LogsAsync(string root, string path, int offset, int limit,
        string query, string fromDate, string toDate, string fromTime, string toTime,
        IEnumerable<string> levels)
    {
        var args = new List<string> { "logs", "--offset", offset.ToString(), "--limit", limit.ToString() };
        if (!string.IsNullOrWhiteSpace(path)) { args.Add("--path"); args.Add(path); }
        if (!string.IsNullOrWhiteSpace(query)) { args.Add("--query"); args.Add(query); }
        if (!string.IsNullOrWhiteSpace(fromDate)) { args.Add("--from-date"); args.Add(fromDate); }
        if (!string.IsNullOrWhiteSpace(toDate)) { args.Add("--to-date"); args.Add(toDate); }
        if (!string.IsNullOrWhiteSpace(fromTime)) { args.Add("--from-time"); args.Add(fromTime); }
        if (!string.IsNullOrWhiteSpace(toTime)) { args.Add("--to-time"); args.Add(toTime); }
        var lvls = levels?.Where(x => !string.IsNullOrWhiteSpace(x)).ToArray();
        if (lvls != null && lvls.Length > 0 && lvls.Length < 5)
        {
            args.Add("--levels");
            args.Add(string.Join(",", lvls));
        }
        return await RunJsonAsync<LogPage>(root, args.ToArray());
    }
}
