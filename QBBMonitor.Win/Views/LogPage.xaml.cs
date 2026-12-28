using System.Diagnostics;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

using UserControl = System.Windows.Controls.UserControl;

namespace QBBMonitor.Win.Views;

public partial class LogPage : UserControl
{
    private App AppInstance => (App)System.Windows.Application.Current;
    private const int PageSize = 150;
    private readonly List<string> _lines = new();
    private int _offset;
    private bool _hasMore;
    private bool _loading;
    private readonly DispatcherTimer _queryTimer;
    private readonly DispatcherTimer _timeTimer;

    public LogPage()
    {
        InitializeComponent();
        _queryTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(300) };
        _queryTimer.Tick += async (_, _) => { _queryTimer.Stop(); await ReloadAsync(); };
        _timeTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(300) };
        _timeTimer.Tick += async (_, _) => { _timeTimer.Stop(); await ReloadAsync(); };
        Loaded += async (_, _) => await LoadFilesAsync();
    }

    private async Task LoadFilesAsync()
    {
        try
        {
            var files = await Bridge.LogFilesAsync(AppInstance.Config.projectRoot);
            FileList.Items.Clear();
            foreach (var f in files) FileList.Items.Add(f);
            if (files.Count > 0 && FileList.SelectedIndex < 0)
                FileList.SelectedIndex = 0;
            UpdateInfo();
        }
        catch (Exception ex) { InfoText.Text = "列出日志失败: " + ex.Message; }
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

    private List<string> SelectedLevels()
    {
        var list = new List<string>();
        if (LevelInfo.IsChecked == true) list.Add("Info");
        if (LevelWarn.IsChecked == true) list.Add("Warn");
        if (LevelError.IsChecked == true) list.Add("Error");
        if (LevelDebug.IsChecked == true) list.Add("Debug");
        if (LevelNone.IsChecked == true) list.Add("None");
        return list;
    }

    private string CurrentPath => (FileList.SelectedItem as LogFileInfo)?.path;

    private async Task ReloadAsync()
    {
        if (string.IsNullOrEmpty(CurrentPath)) return;
        _offset = 0;
        _hasMore = false;
        _lines.Clear();
        LogLines.Items.Clear();
        await LoadPageAsync();
    }

    private async Task LoadPageAsync()
    {
        if (_loading || string.IsNullOrEmpty(CurrentPath)) return;
        _loading = true;
        try
        {
            var (fd, td) = DateRange();
            var useTime = TimeEnabled.IsChecked == true;
            var page = await Bridge.LogsAsync(AppInstance.Config.projectRoot, CurrentPath,
                _offset, PageSize, QueryBox.Text.Trim(), fd, td,
                useTime ? FromTime.Text.Trim() : null,
                useTime ? ToTime.Text.Trim() : null,
                SelectedLevels());
            foreach (var line in page.lines) { _lines.Add(line); LogLines.Items.Add(line); }
            _offset += page.lines.Count;
            _hasMore = page.hasMore;
            UpdateInfo();
        }
        catch (Exception ex) { InfoText.Text = "读取日志失败: " + ex.Message; }
        finally { _loading = false; }
    }

    private void UpdateInfo()
    {
        var filters = new List<string>();
        if (DateRange().from != null || DateRange().to != null) filters.Add("日期筛选中");
        if (TimeEnabled.IsChecked == true) filters.Add("时间筛选中");
        if (SelectedLevels().Count < 5) filters.Add("级别筛选中");
        var tail = _hasMore ? "向下滚动自动加载更早" : "已到最早日志";
        InfoText.Text = $"已加载 {_lines.Count} 行 · {tail}" +
                        (filters.Count > 0 ? " · " + string.Join(" / ", filters) : "") +
                        "（最新在最上方；无日期行归 None）";
        if (string.IsNullOrEmpty(CurrentPath))
        {
            EmptyHint.Text = "请在左侧选择日志文件查看内容（默认不读取日志；切换标签不会卡顿）";
            EmptyHint.Visibility = Visibility.Visible;
        }
        else if (_lines.Count == 0)
        {
            EmptyHint.Text = "当前筛选条件下无日志行";
            EmptyHint.Visibility = Visibility.Visible;
        }
        else
        {
            EmptyHint.Visibility = Visibility.Collapsed;
        }
    }

    private async void FileList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        await ReloadAsync();
    }

    private void LogLines_ScrollChanged(object sender, ScrollChangedEventArgs e)
    {
        if (_hasMore && !_loading && e.ExtentHeight > e.ViewportHeight &&
            e.VerticalOffset + e.ViewportHeight >= e.ExtentHeight - 40)
            _ = LoadPageAsync();
    }

    private void Top_Click(object sender, RoutedEventArgs e)
    {
        if (LogLines.Items.Count > 0)
            LogLines.ScrollIntoView(LogLines.Items[0]);
    }

    private async void Refresh_Click(object sender, RoutedEventArgs e)
    {
        await LoadFilesAsync();
        await ReloadAsync();
    }

    private void OpenLogsDir_Click(object sender, RoutedEventArgs e) => AppInstance.OpenLogsDir();

    private void Filter_Changed(object sender, RoutedEventArgs e)
    {
        if (IsLoaded) _ = ReloadAsync();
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

    private async void DateOrTime_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (IsLoaded) await ReloadAsync();
    }

    private void DateOrTime_TextChanged(object sender, TextChangedEventArgs e)
    {
        if (!IsLoaded) return;
        _timeTimer.Stop();
        _timeTimer.Start();
    }

    private void QueryBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        if (!IsLoaded) return;
        _queryTimer.Stop();
        _queryTimer.Start();
    }
}
