using System.Diagnostics;
using System.Windows;
using System.Windows.Controls;

using UserControl = System.Windows.Controls.UserControl;

namespace QBBMonitor.Win.Views;

public partial class ConfigPage : UserControl
{
    private App AppInstance => (App)System.Windows.Application.Current;

    public ConfigPage()
    {
        InitializeComponent();
        Loaded += (_, _) =>
        {
            FillFromConfig();
            OnStatusUpdated(AppInstance.LastStatus);
            AppInstance.StatusUpdated += OnStatusUpdated;
        };
        Unloaded += (_, _) => AppInstance.StatusUpdated -= OnStatusUpdated;
    }

    private void OnStatusUpdated(BridgeStatus st)
    {
        ListenerHead.Text = st.listenerRunning ? "监听已开启" : "监听已关闭";
        ListenerSub.Text = st.listenerRunning
            ? $"常驻监听运行中 (PID {st.listenerPid})" + (st.flowRunning ? $" · 处理流程中 PID {st.flowPid}" : "")
            : "监听开关控制 Python 常驻监听 qbb_listener.py";
        ToggleButton.Content = st.listenerRunning ? "关闭监听" : "开启监听";
    }

    public void FillFromConfig()
    {
        var c = AppInstance.Config;
        CardMarker.Text = c.cardMarker;
        ProjectRoot.Text = c.projectRoot;
        WorkDir.Text = c.workDir;
        TmpDir.Text = c.tmpDir;
        DstRoot.Text = c.dstRoot;
        LogsDir.Text = c.logsDir;
        NasMount.Text = c.nasMount;
        NasShare.Text = c.nasShare;
        NasTargetSubdir.Text = c.nasTargetSubdir;
        NasHosts.Text = string.Join(", ", c.nasHosts);
        foreach (ComboBoxItem item in UploadCompare.Items)
            if ((string)item.Tag == c.uploadCompare) { UploadCompare.SelectedItem = item; break; }
        BarkBase.Text = c.barkBase;
        BarkKeys.Text = string.Join(", ", c.barkKeys);
        BarkGroup.Text = c.barkGroup;
        ConfigPathText.Text = Bridge.ConfigPath;
    }

    private static List<string> SplitList(string s) =>
        s.Split(new[] { ',', '，' }, StringSplitOptions.RemoveEmptyEntries)
         .Select(x => x.Trim()).Where(x => x.Length > 0).ToList();

    private void CollectToConfig()
    {
        var c = AppInstance.Config;
        c.cardMarker = CardMarker.Text.Trim();
        c.projectRoot = ProjectRoot.Text.Trim();
        c.workDir = WorkDir.Text.Trim();
        c.tmpDir = TmpDir.Text.Trim();
        c.dstRoot = DstRoot.Text.Trim();
        c.logsDir = LogsDir.Text.Trim();
        c.nasMount = NasMount.Text.Trim();
        c.nasShare = NasShare.Text.Trim();
        c.nasTargetSubdir = NasTargetSubdir.Text.Trim();
        c.nasHosts = SplitList(NasHosts.Text);
        c.uploadCompare = (UploadCompare.SelectedItem as ComboBoxItem)?.Tag as string ?? "mtime+size";
        c.barkBase = BarkBase.Text.Trim();
        c.barkKeys = SplitList(BarkKeys.Text);
        c.barkGroup = BarkGroup.Text.Trim();
    }

    private async void Toggle_Click(object sender, RoutedEventArgs e)
    {
        await AppInstance.ToggleListeningAsync();
    }

    private async void Test_Click(object sender, RoutedEventArgs e)
    {
        await AppInstance.SendTestNotifyAsync();
    }

    private void LogsDir_Click(object sender, RoutedEventArgs e) => AppInstance.OpenLogsDir();

    private async void Import_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            CollectToConfig();
            var exported = await Bridge.ExportConfigAsync(AppInstance.Config.projectRoot);
            var c = AppInstance.Config;
            c.cardMarker = exported.cardMarker;
            c.workDir = exported.workDir;
            c.logsDir = exported.logsDir;
            c.dstRoot = exported.dstRoot;
            c.tmpDir = exported.tmpDir;
            c.nasMount = exported.nasMount;
            c.nasShare = exported.nasShare;
            c.nasTargetSubdir = exported.nasTargetSubdir;
            c.nasHosts = exported.nasHosts;
            c.barkBase = exported.barkBase;
            c.barkKeys = exported.barkKeys;
            c.barkGroup = exported.barkGroup;
            c.uploadCompare = exported.uploadCompare;
            Bridge.SaveConfig(c);
            FillFromConfig();
            MessageText.Text = "已从 config.toml 导入";
        }
        catch (Exception ex) { MessageText.Text = "导入失败: " + ex.Message; }
    }

    private async void Save_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            CollectToConfig();
            Bridge.SaveConfig(AppInstance.Config);
            // 保存配置后自动重启监听, 使新配置立即生效
            if (AppInstance.IsListening)
            {
                await Bridge.ListenerStopAsync(AppInstance.Config.projectRoot);
                await Bridge.ListenerStartAsync(AppInstance.Config.projectRoot);
                await AppInstance.RefreshStatusAsync();
            }
            MessageText.Text = "配置已保存" + (AppInstance.IsListening ? "，监听已重启" : "");
        }
        catch (Exception ex) { MessageText.Text = "保存失败: " + ex.Message; }
    }

    private void OpenConfig_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            Process.Start(new ProcessStartInfo { FileName = Bridge.ConfigPath, UseShellExecute = true });
        }
        catch (Exception ex) { MessageText.Text = "打开失败: " + ex.Message; }
    }
}
