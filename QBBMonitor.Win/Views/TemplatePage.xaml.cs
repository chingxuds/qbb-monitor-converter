using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;

using UserControl = System.Windows.Controls.UserControl;

namespace QBBMonitor.Win.Views;

public partial class TemplatePage : UserControl
{
    private App AppInstance => (App)System.Windows.Application.Current;
    private string _currentEvent = "listener_started";
    private static readonly Regex VarRe = new(@"\{\{\s*([A-Za-z0-9_]+)\s*\}\}", RegexOptions.Compiled);

    private static readonly Dictionary<string, NotificationTemplate> Defaults = new()
    {
        ["listener_started"] = new() { title = "亲宝宝卡监听已启动", body = "轮询间隔：15s\n插入TF卡后将自动执行 拷贝→弹卡→转码→上传" },
        ["card_detected"] = new() { title = "检测到TF卡·开始处理", body = "摄像头：{{camera}}\n卡路径：{{card_path}}" },
        ["copy_done"] = new() { title = "拷贝完成·可安全拔出TF卡", body = "拷贝 {{copy_files}} 个文件，跨度 {{copy_span_days}} 天\n拷贝耗时：{{copy_elapsed}}\n本地副本：{{tmp_dir}}" },
        ["convert_start"] = new() { title = "开始转码", body = "待转换会话：{{convert_sessions}}\n源目录：{{src_dir}}" },
        ["upload_start"] = new() { title = "开始上传NAS", body = "目标：{{nas_target}}\n比对方式：{{compare}}" },
        ["local_cleaned"] = new() { title = "已清理本地副本", body = "NAS 上传成功，已清理 tmp 与 oraginzed" },
        ["completed"] = new() { title = "处理完成", body = "拷贝 {{copy_files}} 个 / 转码 {{converted}} 个 / 上传 {{uploaded}} 个（跳过 {{nas_skipped}}）\n全流程耗时：{{flow_elapsed}}" },
        ["failed"] = new() { title = "处理失败", body = "错误：{{error}}" },
    };

    private static readonly Dictionary<string, string> SampleContext = new()
    {
        ["timestamp"] = "2026-12-27 18:10:56",
        ["camera"] = "亲宝宝摄像头_cd18dd",
        ["card_path"] = "E:\\",
        ["copy_files"] = "123",
        ["copy_sessions"] = "3",
        ["copy_span_days"] = "2",
        ["copy_start"] = "2026-12-26 20:00:00",
        ["copy_end"] = "2026-12-27 18:10:56",
        ["copy_elapsed"] = "30分钟12秒",
        ["tmp_dir"] = "C:\\QBB\\work\\tmp",
        ["convert_sessions"] = "3",
        ["converted"] = "3",
        ["convert_elapsed"] = "56分钟17秒",
        ["output_dir"] = "C:\\QBB\\work\\oraginzed",
        ["src_dir"] = "C:\\QBB\\work\\tmp\\QBB_cam",
        ["nas_total"] = "3",
        ["uploaded"] = "0",
        ["duplicate_upload"] = "0",
        ["nas_skipped"] = "3",
        ["upload_elapsed"] = "25分钟",
        ["flow_elapsed"] = "1小时51分钟29秒",
        ["nas_target"] = "Z:\\Oraginzed\\QinBaoBaoCamera",
        ["compare"] = "mtime+size",
        ["error"] = "",
    };

    public TemplatePage()
    {
        InitializeComponent();
        foreach (var (key, label) in UiMeta.Events)
            EventList.Items.Add(new ListBoxItem { Content = label, Tag = key });
        VarList.ItemsSource = UiMeta.Variables;
        Loaded += (_, _) =>
        {
            EventList.SelectedIndex = 0;
            TplEnabled.IsChecked = AppInstance.Config.templatesEnabled;
            LoadTemplate();
        };
    }

    private void LoadTemplate()
    {
        var tpls = AppInstance.Config.notificationTemplates;
        var def = Defaults.TryGetValue(_currentEvent, out var d) ? d : new NotificationTemplate();
        var tpl = tpls.TryGetValue(_currentEvent, out var t) ? t : def;
        EventTitle.Text = "当前事件：" + UiMeta.EventLabel(_currentEvent);
        TplTitle.Text = tpl.title;
        TplBody.Text = tpl.body;
        UpdatePreview();
    }

    private string Render(string text)
    {
        var ctx = new Dictionary<string, string>(SampleContext)
        {
            ["event"] = _currentEvent,
            ["title"] = TplTitle.Text,
            ["body"] = TplBody.Text,
        };
        return VarRe.Replace(text ?? "", m => ctx.TryGetValue(m.Groups[1].Value, out var v) ? v : "");
    }

    private void UpdatePreview()
    {
        PreviewTitle.Text = Render(TplTitle.Text);
        PreviewBody.Text = Render(TplBody.Text);
    }

    private void EventList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (EventList.SelectedItem is ListBoxItem item && item.Tag is string key)
        {
            _currentEvent = key;
            LoadTemplate();
        }
    }

    private void TplEnabled_Changed(object sender, RoutedEventArgs e)
    {
        AppInstance.Config.templatesEnabled = TplEnabled.IsChecked == true;
        Bridge.SaveConfig(AppInstance.Config);
    }

    private void TplTitle_TextChanged(object sender, TextChangedEventArgs e) => UpdatePreview();

    private void TplBody_TextChanged(object sender, TextChangedEventArgs e) => UpdatePreview();

    private void VarList_MouseDoubleClick(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        if (VarList.SelectedItem is not TemplateVariable v) return;
        var token = "{{" + v.Name + "}}";
        var pos = TplBody.SelectionStart;
        TplBody.Text = TplBody.Text.Insert(pos, token);
        TplBody.SelectionStart = pos + token.Length;
        TplBody.Focus();
    }

    private void Reset_Click(object sender, RoutedEventArgs e)
    {
        var def = Defaults.TryGetValue(_currentEvent, out var d) ? d : new NotificationTemplate();
        TplTitle.Text = def.title;
        TplBody.Text = def.body;
        MessageText.Text = "已恢复默认文案（点「保存此模板」生效）";
    }

    private void Save_Click(object sender, RoutedEventArgs e)
    {
        AppInstance.Config.notificationTemplates[_currentEvent] =
            new NotificationTemplate { title = TplTitle.Text, body = TplBody.Text };
        AppInstance.Config.templatesEnabled = TplEnabled.IsChecked == true;
        Bridge.SaveConfig(AppInstance.Config);
        MessageText.Text = "模板已保存";
    }

    private async void Test_Click(object sender, RoutedEventArgs e)
    {
        await AppInstance.SendTestNotifyAsync();
    }
}
