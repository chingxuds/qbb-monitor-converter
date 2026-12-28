using System.IO;
using System.Text.Json.Serialization;

namespace QBBMonitor.Win;

public sealed class NotificationTemplate
{
    public string title { get; set; } = "";
    public string body { get; set; } = "";
}

/// <summary>与 macOS ConfigStore.swift / qbb_app_bridge.py export-config 字段一致。</summary>
public sealed class AppConfig
{
    public string projectRoot { get; set; } =
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                     "Documents", "Code", "qbb-video-convert");
    public string cardMarker { get; set; } = "DCIM/CHAN0";
    public string workDir { get; set; } = "";
    public string logsDir { get; set; } = "";
    public string dstRoot { get; set; } = "";
    public string tmpDir { get; set; } = "";
    public string nasMount { get; set; } = "Z:\\";
    public string nasShare { get; set; } = "MonitorVideo";
    public string nasTargetSubdir { get; set; } = "Oraginzed/QinBaoBaoCamera";
    public List<string> nasHosts { get; set; } = new();
    public string barkBase { get; set; } = "https://bark.cxsdiy.top";
    public List<string> barkKeys { get; set; } = new();
    public string barkGroup { get; set; } = "亲宝宝视频处理";
    public string uploadCompare { get; set; } = "mtime+size";
    public bool templatesEnabled { get; set; } = true;
    public Dictionary<string, NotificationTemplate> notificationTemplates { get; set; } = new();
}

public sealed class BridgeStatus
{
    public string platform { get; set; } = "";
    public bool listenerRunning { get; set; }
    public int listenerPid { get; set; }
    public bool flowRunning { get; set; }
    public int flowPid { get; set; }
    public string appConfigPath { get; set; } = "";
    public bool appConfigExists { get; set; }
    public string logsDir { get; set; } = "";
    public string notifyHistoryPath { get; set; } = "";
    public int notifyHistoryCount { get; set; }
    public string projectRoot { get; set; } = "";
}

public sealed class NoticeRecord
{
    public string time { get; set; } = "";
    public string @event { get; set; } = "";
    public string title { get; set; } = "";
    public string body { get; set; } = "";
    public bool sent { get; set; }
    public int seq { get; set; }
    public string id { get; set; } = "";
    [JsonIgnore]
    public string EventLabel => UiMeta.EventLabel(@event);
}

public sealed class HistoryPage
{
    public List<NoticeRecord> items { get; set; } = new();
    public int total { get; set; }
}

public sealed class LogFileInfo
{
    public string path { get; set; } = "";
    public string name { get; set; } = "";
    public long size { get; set; }
    public string mtime { get; set; } = "";
}

public sealed class LogPage
{
    public List<string> lines { get; set; } = new();
    public bool hasMore { get; set; }
    public string path { get; set; } = "";
}

public sealed class SimpleResult
{
    public bool ok { get; set; }
    public bool sent { get; set; }
    public bool started { get; set; }
    public bool stopped { get; set; }
    public bool alreadyRunning { get; set; }
    public int pid { get; set; }
    public string path { get; set; } = "";
}

public sealed class TemplateVariable
{
    public string Name { get; set; } = "";
    public string Desc { get; set; } = "";
}

public static class UiMeta
{
    public static readonly (string Key, string Label)[] Events =
    {
        ("listener_started", "监听已启动"),
        ("card_detected", "检测到 TF 卡"),
        ("copy_done", "拷贝完成·可拔出"),
        ("convert_start", "开始转码"),
        ("upload_start", "开始上传 NAS"),
        ("local_cleaned", "已清理本地副本"),
        ("completed", "处理完成（总结）"),
        ("failed", "处理失败"),
    };

    public static readonly TemplateVariable[] Variables =
    {
        new() { Name = "title", Desc = "默认通知标题" },
        new() { Name = "body", Desc = "默认通知正文" },
        new() { Name = "timestamp", Desc = "发送时间 YYYY-MM-DD HH:MM:SS" },
        new() { Name = "event", Desc = "通知事件名" },
        new() { Name = "camera", Desc = "摄像头标识" },
        new() { Name = "card_path", Desc = "TF 卡挂载路径" },
        new() { Name = "copy_files", Desc = "从 SD 卡拷贝的 .media 文件数" },
        new() { Name = "copy_sessions", Desc = "从 SD 卡拷贝的会话数" },
        new() { Name = "copy_span_days", Desc = "录像跨度天数" },
        new() { Name = "copy_start", Desc = "最早录像时间" },
        new() { Name = "copy_end", Desc = "最晚录像时间" },
        new() { Name = "copy_elapsed", Desc = "拷贝耗时" },
        new() { Name = "tmp_dir", Desc = "本地临时工作副本目录" },
        new() { Name = "convert_sessions", Desc = "待转换会话数" },
        new() { Name = "converted", Desc = "本次转码输出 mp4 数" },
        new() { Name = "convert_elapsed", Desc = "转码耗时" },
        new() { Name = "output_dir", Desc = "本地转码输出目录" },
        new() { Name = "src_dir", Desc = "转码源目录" },
        new() { Name = "nas_total", Desc = "上传本地 mp4 总数" },
        new() { Name = "uploaded", Desc = "实际上传/覆盖数" },
        new() { Name = "duplicate_upload", Desc = "重复上传数" },
        new() { Name = "nas_skipped", Desc = "与 NAS 一致无需重传数" },
        new() { Name = "upload_elapsed", Desc = "上传耗时" },
        new() { Name = "flow_elapsed", Desc = "全流程耗时" },
        new() { Name = "nas_target", Desc = "NAS 目标目录" },
        new() { Name = "compare", Desc = "上传比对方式" },
        new() { Name = "error", Desc = "错误信息（无错误为空）" },
    };

    public static string EventLabel(string key)
    {
        foreach (var (k, label) in Events)
            if (k == key) return label;
        return key;
    }
}
