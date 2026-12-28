using System.Windows;

namespace QBBMonitor.Win;

public partial class MainWindow : Window
{
    private App AppInstance => (App)System.Windows.Application.Current;

    public MainWindow()
    {
        InitializeComponent();
        AppInstance.StatusUpdated += OnStatusUpdated;
        OnStatusUpdated(AppInstance.LastStatus);
    }

    private void OnStatusUpdated(BridgeStatus st)
    {
        StatusText.Text = st.listenerRunning
            ? $"监听中 · PID {st.listenerPid}" + (st.flowRunning ? $" · 流程执行中 PID {st.flowPid}" : "")
            : "监听已关闭" + (st.flowRunning ? $" · 流程执行中 PID {st.flowPid}" : "");
    }

    public async Task RefreshStatusAsync() => await AppInstance.RefreshStatusAsync();

    private async void RefreshButton_Click(object sender, RoutedEventArgs e) => await RefreshStatusAsync();

    private void HideButton_Click(object sender, RoutedEventArgs e) => Hide();

    protected override void OnClosing(System.ComponentModel.CancelEventArgs e)
    {
        // 关闭窗口仅隐藏到托盘，需通过托盘菜单「退出」结束进程
        e.Cancel = true;
        Hide();
        AppInstance.StatusUpdated -= OnStatusUpdated;
        base.OnClosing(e);
    }
}
