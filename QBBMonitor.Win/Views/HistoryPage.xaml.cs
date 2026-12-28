using System.IO;
using System.Diagnostics;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

using UserControl = System.Windows.Controls.UserControl;

namespace QBBMonitor.Win.Views;

public partial class HistoryPage : UserControl
{
    private App AppInstance => (App)System.Windows.Application.Current;
    private const int PageSize = 50;
    private int _offset;
    private int _total;
    private bool _loading;
    private readonly List<NoticeRecord> _items = new();
    private readonly DispatcherTimer _searchTimer;

    public HistoryPage()
    {
        InitializeComponent();
        _searchTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(300) };
        _searchTimer.Tick += async (_, _) => { _searchTimer.Stop(); await ReloadAsync(); };
        Loaded += async (_, _) => await ReloadAsync();
    }

    private (string from, string to) DateRange()
    {
        var preset = (DatePreset.SelectedItem as ComboBoxItem)?.Content as string ?? "全部";
        var today = DateTime.Today;
        switch (preset)
        {
            case "今天": return (today.ToString("yyyy-MM-dd"), today.ToString("yyyy-MM-dd"));
            case "昨天":
                var y = today.AddDays(-1).ToString("yyyy-MM-dd");
                return (y, y);
            case "近7天": return (today.AddDays(-6).ToString("yyyy-MM-dd"), today.ToString("yyyy-MM-dd"));
            case "自定义":
                return (FromDate.SelectedDate?.ToString("yyyy-MM-dd"),
                        ToDate.SelectedDate?.ToString("yyyy-MM-dd"));
            default: return (null, null);
        }
    }

    private async Task ReloadAsync()
    {
        if (_loading) return;
        _loading = true;
        try
        {
            _offset = 0;
            _items.Clear();
            HistoryList.Items.Clear();
            var (fd, td) = DateRange();
            var ft = TimeEnabled.IsChecked == true ? FromTime.Text.Trim() : null;
            var tt = TimeEnabled.IsChecked == true ? ToTime.Text.Trim() : null;
            var page = await Bridge.HistoryAsync(AppInstance.Config.projectRoot,
                0, PageSize, QueryBox.Text.Trim(), fd, td, ft, tt);
            _total = page.total;
            _offset = page.items.Count;
            foreach (var r in page.items) { _items.Add(r); HistoryList.Items.Add(r); }
            if (HistoryList.Items.Count > 0) HistoryList.SelectedIndex = 0;
            else ShowDetail(null);
            UpdateInfo();
        }
        catch (Exception ex) { InfoText.Text = "加载失败: " + ex.Message; }
        finally { _loading = false; }
    }

    private async Task LoadMoreAsync()
    {
        if (_loading || _offset >= _total) return;
        _loading = true;
        try
        {
            var (fd, td) = DateRange();
            var ft = TimeEnabled.IsChecked == true ? FromTime.Text.Trim() : null;
            var tt = TimeEnabled.IsChecked == true ? ToTime.Text.Trim() : null;
            var page = await Bridge.HistoryAsync(AppInstance.Config.projectRoot,
                _offset, PageSize, QueryBox.Text.Trim(), fd, td, ft, tt);
            _offset += page.items.Count;
            foreach (var r in page.items) { _items.Add(r); HistoryList.Items.Add(r); }
            UpdateInfo();
        }
        catch (Exception ex) { InfoText.Text = "加载失败: " + ex.Message; }
        finally { _loading = false; }
    }

    private void UpdateInfo()
    {
        var path = !string.IsNullOrEmpty(AppInstance.LastStatus.notifyHistoryPath)
            ? AppInstance.LastStatus.notifyHistoryPath
            : Path.Combine(AppInstance.Config.logsDir, "notify_history.jsonl");
        InfoText.Text = $"记录文件：{path}（已显示 {HistoryList.Items.Count} / {_total} 条，每页 {PageSize} 条按需加载；含未送达通知）";
    }

    private void ShowDetail(NoticeRecord rec)
    {
        if (rec == null)
        {
            DetailTitle.Text = "";
            DetailMeta.Text = "";
            DetailBody.Text = "在左侧选择一条通知查看完整内容";
            return;
        }
        DetailTitle.Text = rec.title;
        DetailMeta.Text = $"{rec.time} · {rec.EventLabel} · {(rec.sent ? "已送达" : "发送失败")}";
        DetailBody.Text = rec.body;
    }

    private void HistoryList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        ShowDetail(HistoryList.SelectedItem as NoticeRecord);
    }

    private async void Refresh_Click(object sender, RoutedEventArgs e) => await ReloadAsync();

    private async void LoadMore_Click(object sender, RoutedEventArgs e) => await LoadMoreAsync();

    private void HistoryList_ScrollChanged(object sender, ScrollChangedEventArgs e)
    {
        if (e.ExtentHeight > e.ViewportHeight &&
            e.VerticalOffset + e.ViewportHeight >= e.ExtentHeight - 32)
            _ = LoadMoreAsync();
    }

    private void QueryBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        _searchTimer.Stop();
        _searchTimer.Start();
    }

    private void DatePreset_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        var preset = (DatePreset.SelectedItem as ComboBoxItem)?.Content as string ?? "全部";
        var custom = preset == "自定义";
        FromDate.Visibility = custom ? Visibility.Visible : Visibility.Collapsed;
        ToDate.Visibility = custom ? Visibility.Visible : Visibility.Collapsed;
        DateSep.Visibility = custom ? Visibility.Visible : Visibility.Collapsed;
        if (IsLoaded) _ = ReloadAsync();
    }

    private void TimeEnabled_Changed(object sender, RoutedEventArgs e)
    {
        var on = TimeEnabled.IsChecked == true;
        FromTime.IsEnabled = on;
        ToTime.IsEnabled = on;
        if (IsLoaded) _ = ReloadAsync();
    }

    private async void FromDate_SelectedDateChanged(object sender, SelectionChangedEventArgs e)
    {
        if (IsLoaded) await ReloadAsync();
    }

    private void OpenFile_Click(object sender, RoutedEventArgs e)
    {
        var path = !string.IsNullOrEmpty(AppInstance.LastStatus.notifyHistoryPath)
            ? AppInstance.LastStatus.notifyHistoryPath
            : Path.Combine(AppInstance.Config.logsDir, "notify_history.jsonl");
        try
        {
            if (File.Exists(path)) Process.Start(new ProcessStartInfo { FileName = path, UseShellExecute = true });
            else System.Windows.MessageBox.Show("历史文件尚未生成", "QBBMonitor");
        }
        catch (Exception ex) { System.Windows.MessageBox.Show(ex.Message, "QBBMonitor"); }
    }
}
