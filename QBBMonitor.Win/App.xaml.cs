using System.IO;
using System.Diagnostics;
using System.Drawing;
using System.Windows;
using System.Windows.Controls;
using WinForms = System.Windows.Forms;

namespace QBBMonitor.Win;

public partial class App : System.Windows.Application
{
    private Mutex _singleInstance;
    private WinForms.NotifyIcon _tray;
    private WinForms.Timer _clickTimer;
    private WinForms.ToolStripMenuItem _toggleItem;
    private MainWindow _main;
    private Icon _currentIcon;

    public AppConfig Config { get; private set; } = new();
    public bool IsListening { get; private set; }
    public BridgeStatus LastStatus { get; private set; } = new();
    public event Action<BridgeStatus> StatusUpdated;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        _singleInstance = new Mutex(false, "Local\\QBBMonitor.Win.SingleInstance", out var createdNew);
        if (!createdNew)
        {
            System.Windows.MessageBox.Show("QBBMonitor 已在运行，请查看任务栏托盘图标。", "QBBMonitor");
            Shutdown();
            return;
        }

        Config = Bridge.LoadConfig();
        BuildTray();
        _ = RefreshStatusAsync();
    }

    private void BuildTray()
    {
        _tray = new WinForms.NotifyIcon
        {
            Text = "QBBMonitor · 亲宝宝视频处理",
            Visible = true,
        };
        UpdateTrayIcon(false);

        _toggleItem = new WinForms.ToolStripMenuItem("开启监听", null, async (_, _) => await ToggleListeningAsync());
        var menu = new WinForms.ContextMenuStrip();
        menu.Items.Add(_toggleItem);
        menu.Items.Add("打开主界面", null, (_, _) => OpenMain());
        menu.Items.Add("打开日志目录", null, (_, _) => OpenLogsDir());
        menu.Items.Add("发送测试通知", null, async (_, _) => await SendTestNotifyAsync());
        menu.Items.Add(new WinForms.ToolStripSeparator());
        menu.Items.Add("退出", null, (_, _) => ExitApp());
        _tray.ContextMenuStrip = menu;

        _clickTimer = new WinForms.Timer { Interval = 220 };
        _clickTimer.Tick += async (_, _) =>
        {
            _clickTimer.Stop();
            await ToggleListeningAsync();
        };
        _tray.MouseClick += (_, ev) =>
        {
            if (ev.Button != WinForms.MouseButtons.Left) return;
            _clickTimer.Stop();
            _clickTimer.Start();
        };
        _tray.DoubleClick += (_, _) =>
        {
            _clickTimer.Stop();
            OpenMain();
        };
    }

    public void UpdateTrayIcon(bool listening)
    {
        IsListening = listening;
        var old = _currentIcon;
        var next = TrayIcon.Create(listening);
        _currentIcon = next;
        _tray.Icon = next;
        old?.Dispose();
        _tray.Text = listening ? "QBBMonitor · 监听中（单击关闭 / 双击打开）"
                               : "QBBMonitor · 监听已关闭（单击开启 / 双击打开）";
        if (_toggleItem != null) _toggleItem.Text = listening ? "关闭监听" : "开启监听";
    }

    public async Task RefreshStatusAsync()
    {
        try
        {
            var st = await Bridge.StatusAsync(Config.projectRoot);
            LastStatus = st;
            UpdateTrayIcon(st.listenerRunning);
            StatusUpdated?.Invoke(st);
            if (!string.IsNullOrEmpty(st.projectRoot) && st.projectRoot != Config.projectRoot)
            {
                Config.projectRoot = st.projectRoot;
                Bridge.SaveConfig(Config);
            }
        }
        catch (Exception ex)
        {
            _tray.Text = "QBBMonitor · 桥接异常: " + ex.Message;
        }
    }

    public async Task ToggleListeningAsync()
    {
        try
        {
            var st = await Bridge.StatusAsync(Config.projectRoot);
            if (st.listenerRunning)
                await Bridge.ListenerStopAsync(Config.projectRoot);
            else
                await Bridge.ListenerStartAsync(Config.projectRoot);
            await RefreshStatusAsync();
        }
        catch (Exception ex)
        {
            System.Windows.MessageBox.Show($"切换监听失败: {ex.Message}", "QBBMonitor");
        }
    }

    public async Task SendTestNotifyAsync()
    {
        try
        {
            var r = await Bridge.TestNotifyAsync(Config.projectRoot);
            System.Windows.MessageBox.Show(r.sent ? "测试通知已发送" : "测试通知已记录，但 Bark 未送达（请检查网络与密钥）",
                                           "QBBMonitor");
        }
        catch (Exception ex)
        {
            System.Windows.MessageBox.Show($"发送测试通知失败: {ex.Message}", "QBBMonitor");
        }
    }

    public void OpenMain()
    {
        if (_main == null || !_main.IsLoaded)
            _main = new MainWindow();
        _main.Show();
        _main.Activate();
        _ = _main.RefreshStatusAsync();
    }

    public void OpenLogsDir()
    {
        var dir = !string.IsNullOrWhiteSpace(Config.logsDir) && Directory.Exists(Config.logsDir)
            ? Config.logsDir
            : Config.projectRoot;
        try
        {
            Process.Start(new ProcessStartInfo { FileName = dir, UseShellExecute = true });
        }
        catch (Exception ex)
        {
            System.Windows.MessageBox.Show($"打开日志目录失败: {ex.Message}", "QBBMonitor");
        }
    }

    public void ExitApp()
    {
        _clickTimer?.Dispose();
        _tray?.Dispose();
        _currentIcon?.Dispose();
        _singleInstance?.ReleaseMutex();
        _singleInstance?.Dispose();
        Shutdown();
    }

    protected override void OnExit(ExitEventArgs e)
    {
        _tray?.Dispose();
        _currentIcon?.Dispose();
        base.OnExit(e);
    }
}
