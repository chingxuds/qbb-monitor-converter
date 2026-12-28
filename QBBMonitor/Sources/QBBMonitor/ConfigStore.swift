import Foundation
import SwiftUI

struct NotificationTemplate: Codable, Equatable {
    var title: String
    var body: String
}

/// 与 qbb_app_bridge.py / qbb_pipeline.py 中的配置键、模板变量一一对应。
struct AppConfig: Codable, Equatable {
    var projectRoot: String = "/Users/ching/Documents/Code/qbb-video-convert"
    var cardMarker: String = "DCIM/CHAN0"
    var workDir: String = "/Users/ching/Documents/Code/qbb-video-convert/work"
    var logsDir: String = "/Users/ching/Documents/Code/qbb-video-convert/logs"
    var dstRoot: String = "/Users/ching/Documents/Code/qbb-video-convert/work/oraginzed"
    var tmpDir: String = "/Users/ching/Documents/Code/qbb-video-convert/work/tmp"
    var nasMount: String = "/Users/ching/Documents/Code/qbb-video-convert/work/mnt/MonitorVideo"
    var nasShare: String = "MonitorVideo"
    var nasTargetSubdir: String = "Oraginzed/QinBaoBaoCamera"
    var nasHosts: [String] = ["cxs_DS920Plus", "cxs_DS920Plus.local", "10.10.10.70"]
    var barkBase: String = "https://bark.cxsdiy.top"
    var barkKeys: [String] = []
    var barkGroup: String = "亲宝宝视频处理"
    var uploadCompare: String = "mtime+size"
    var templatesEnabled: Bool = true
    var notificationTemplates: [String: NotificationTemplate] = [:]
}

struct TemplateVariable: Identifiable {
    let name: String
    let desc: String
    var id: String { name }
}

enum Bridge {
    /// 解析可用的 Python 3.11+ 解释器(支持 tomllib)。
    /// 从 Finder 启动时系统 PATH 仅 /usr/bin, /usr/bin/python3 是 3.9.6 无法解析 config.toml,
    /// 因此优先沿用 LaunchAgent plist 中的解释器, 再探测常见路径, 不依赖 PATH (2026-12-27)。
    static func pythonExecutable() -> String {
        var candidates: [String] = []
        let plist = NSHomeDirectory() + "/Library/LaunchAgents/com.qbb.listener.plist"
        if let text = try? String(contentsOfFile: plist, encoding: .utf8),
           let range = text.range(of: "<key>ProgramArguments</key>") {
            for s in text[range.upperBound...].components(separatedBy: "<string>").dropFirst() {
                let exe = s.components(separatedBy: "</string>").first ?? ""
                if exe.contains("python3") { candidates.append(exe) }
            }
        }
        candidates += ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        for exe in candidates where FileManager.default.isExecutableFile(atPath: exe) {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: exe)
            p.arguments = ["-c", "import sys, tomllib; sys.exit(0 if sys.version_info >= (3,11) else 1)"]
            try? p.run()
            p.waitUntilExit()
            if p.terminationStatus == 0 { return exe }
        }
        return "/usr/bin/env"
    }

    /// 同步执行 qbb_app_bridge.py 的指定子命令, 返回 (标准输出, 退出码)。
    @discardableResult
    static func run(_ command: String, projectRoot: String) -> (String, Int32) {
        let script = (projectRoot as NSString).appendingPathComponent("qbb_app_bridge.py")
        guard FileManager.default.fileExists(atPath: script) else {
            return ("", -1)
        }
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonExecutable())
        proc.arguments = [script, command]
        let out = Pipe()
        let err = Pipe()
        proc.standardOutput = out
        proc.standardError = err
        do {
            try proc.run()
        } catch {
            return ("", -1)
        }
        let data = out.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        return (String(decoding: data, as: UTF8.self), proc.terminationStatus)
    }
}

@MainActor
final class ConfigStore: ObservableObject {
    static let shared = ConfigStore()

    @Published var config: AppConfig = AppConfig()
    @Published var saveMessage: String = ""

    /// 配置文件路径: ~/Library/Application Support/QBBMonitor/config.json
    /// 支持环境变量 QBB_APP_CONFIG 覆盖(与 Python qbb_config.py 一致, 便于测试/多环境)。
    static var configURL: URL {
        if let override = ProcessInfo.processInfo.environment["QBB_APP_CONFIG"], !override.isEmpty {
            return URL(fileURLWithPath: override)
        }
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("QBBMonitor", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("config.json")
    }

    /// 通知事件及中文名称(与 Python bark_notify 的 event 参数一致)
    let events: [(key: String, label: String)] = [
        ("listener_started", "监听已启动"),
        ("card_detected", "检测到 TF 卡"),
        ("copy_done", "拷贝完成·可拔出"),
        ("convert_start", "开始转码"),
        ("upload_start", "开始上传 NAS"),
        ("local_cleaned", "已清理本地副本"),
        ("completed", "处理完成（总结）"),
        ("failed", "处理失败"),
    ]

    /// Bark 模板内置变量(示例值用于界面预览)
    let variables: [TemplateVariable] = [
        TemplateVariable(name: "title", desc: "默认通知标题"),
        TemplateVariable(name: "body", desc: "默认通知正文"),
        TemplateVariable(name: "timestamp", desc: "发送时间 YYYY-MM-DD HH:MM:SS"),
        TemplateVariable(name: "event", desc: "通知事件名"),
        TemplateVariable(name: "camera", desc: "摄像头标识"),
        TemplateVariable(name: "card_path", desc: "TF 卡挂载路径"),
        TemplateVariable(name: "copy_files", desc: "从 SD 卡拷贝的 .media 文件数"),
        TemplateVariable(name: "copy_sessions", desc: "从 SD 卡拷贝的会话数"),
        TemplateVariable(name: "copy_span_days", desc: "录像跨度天数"),
        TemplateVariable(name: "copy_start", desc: "最早录像时间 YYYY-MM-DD HH:MM:SS"),
        TemplateVariable(name: "copy_end", desc: "最晚录像时间 YYYY-MM-DD HH:MM:SS"),
        TemplateVariable(name: "copy_elapsed", desc: "拷贝耗时 XX天XX小时XX分钟XX秒"),
        TemplateVariable(name: "tmp_dir", desc: "本地临时工作副本目录"),
        TemplateVariable(name: "convert_sessions", desc: "待转换会话数"),
        TemplateVariable(name: "converted", desc: "本次转码输出 mp4 数"),
        TemplateVariable(name: "convert_elapsed", desc: "转码耗时"),
        TemplateVariable(name: "output_dir", desc: "本地转码输出目录"),
        TemplateVariable(name: "src_dir", desc: "转码源目录"),
        TemplateVariable(name: "nas_total", desc: "上传本地 mp4 总数"),
        TemplateVariable(name: "uploaded", desc: "实际上传/覆盖数"),
        TemplateVariable(name: "duplicate_upload", desc: "重复上传数（与实际传输同值）"),
        TemplateVariable(name: "nas_skipped", desc: "与 NAS 一致无需重传数"),
        TemplateVariable(name: "upload_elapsed", desc: "上传耗时"),
        TemplateVariable(name: "flow_elapsed", desc: "全流程耗时"),
        TemplateVariable(name: "nas_target", desc: "NAS 目标目录"),
        TemplateVariable(name: "compare", desc: "上传比对方式"),
        TemplateVariable(name: "error", desc: "错误信息（无错误为空）"),
    ]

    private let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.outputFormatting = [.prettyPrinted, .sortedKeys]
        return e
    }()

    init() {
        load()
    }

    func load() {
        NSLog("QBBMonitor 配置加载: %@", Self.configURL.path)
        let url = Self.configURL
        if let data = try? Data(contentsOf: url),
           let decoded = try? JSONDecoder().decode(AppConfig.self, from: data) {
            config = decoded
        } else {
            // 首次启动: 从现有 config.toml (经 Python 桥接) 导入当前生效参数
            let (out, code) = Bridge.run("export-config", projectRoot: config.projectRoot)
            if code == 0, let data = out.data(using: .utf8),
               let decoded = try? JSONDecoder().decode(AppConfig.self, from: data) {
                config = decoded
                save()
            }
        }
    }

    @discardableResult
    func save() -> Bool {
        do {
            let data = try encoder.encode(config)
            try data.write(to: Self.configURL, options: .atomic)
            saveMessage = "已保存 \(Self.configURL.path)"
            return true
        } catch {
            saveMessage = "保存失败：\(error.localizedDescription)"
            return false
        }
    }

    /// 从 config.toml 重新导入基础参数(保留已自定义的通知模板)
    func importFromToml() {
        let (out, code) = Bridge.run("export-config", projectRoot: config.projectRoot)
        guard code == 0, let data = out.data(using: .utf8),
              var imported = try? JSONDecoder().decode(AppConfig.self, from: data) else {
            saveMessage = "导入失败：未找到 qbb_app_bridge.py 或 config.toml"
            return
        }
        imported.notificationTemplates = config.notificationTemplates
        imported.templatesEnabled = config.templatesEnabled
        config = imported
        save()
        saveMessage = "已从 config.toml 导入基础参数（模板已保留）"
    }

    /// 各事件的建议默认模板; 未写入 notificationTemplates 时 Python 使用内置文案。
    func suggestedTemplate(for event: String) -> NotificationTemplate {
        switch event {
        case "listener_started":
            return NotificationTemplate(title: "监听已启动",
                body: "亲宝宝卡监听已启动（{{timestamp}}）\n插入 TF 卡后将自动执行 拷贝→弹卡→转码→上传")
        case "card_detected":
            return NotificationTemplate(title: "检测到TF卡·开始处理",
                body: "摄像头：{{camera}}\n卡路径：{{card_path}}\n同一时刻仅一个流程执行")
        case "copy_done":
            return NotificationTemplate(title: "拷贝完成·可安全拔出TF卡",
                body: "{{title}}\n· 拷贝：{{copy_files}} 个 .media 文件（{{copy_sessions}} 个会话），跨度 {{copy_span_days}} 天（{{copy_start}} -> {{copy_end}}）\n· 耗时：{{copy_elapsed}}\n本地副本：{{tmp_dir}}")
        case "convert_start":
            return NotificationTemplate(title: "开始处理视频",
                body: "开始转换 {{convert_sessions}} 个会话 → mp4\n输出目录：{{output_dir}}")
        case "upload_start":
            return NotificationTemplate(title: "开始上传NAS",
                body: "NAS 目标：{{nas_target}}\n比对方式：{{compare}}")
        case "local_cleaned":
            return NotificationTemplate(title: "已清理本地副本",
                body: "NAS 上传成功，已清理本地 tmp 与转码成品\n长期副本：{{nas_target}}")
        case "completed":
            return NotificationTemplate(title: "处理完成", body: """
                · SD 卡拷贝：{{copy_files}} 个 .media 文件（{{copy_sessions}} 个会话），跨度 {{copy_span_days}} 天（从 {{copy_start}} -> {{copy_end}}）
                · 转码输出：{{converted}} 个 mp4
                · 上传 NAS：全部 {{nas_total}} 个文件已同步至 NAS（重复上传 {{duplicate_upload}} 个，NAS 已有 {{nas_skipped}} 个一致无需重传）

                ──────────────────────
                摄像头：{{camera}}
                转换耗时：{{convert_elapsed}}
                拷贝耗时：{{copy_elapsed}}
                上传耗时：{{upload_elapsed}}
                全流程耗时：{{flow_elapsed}}
                输出目录：{{output_dir}}
                NAS 目标：{{nas_target}}
                比对方式：{{compare}}
                """)
        case "failed":
            return NotificationTemplate(title: "处理失败",
                body: "摄像头：{{camera}}\n错误：{{error}}\n详见日志目录")
        default:
            return NotificationTemplate(title: "{{title}}", body: "{{body}}")
        }
    }

    func template(for event: String) -> NotificationTemplate {
        config.notificationTemplates[event] ?? suggestedTemplate(for: event)
    }

    func hasCustomTemplate(for event: String) -> Bool {
        config.notificationTemplates[event] != nil
    }

    /// 用示例上下文渲染模板, 供界面预览
    func preview(event: String, template: NotificationTemplate) -> (String, String) {
        let sample: [String: String] = [
            "title": "处理完成", "body": "默认正文", "timestamp": "2026-12-27 20:56:00",
            "event": event, "camera": "亲宝宝摄像头_cd18dd", "card_path": "/Volumes/NO NAME",
            "copy_files": "49600", "copy_sessions": "993", "copy_span_days": "2",
            "copy_start": "2026-12-26 20:00:00", "copy_end": "2026-12-27 18:10:56",
            "copy_elapsed": "30分钟12秒", "tmp_dir": config.tmpDir,
            "convert_sessions": "993", "converted": "993", "convert_elapsed": "56分钟17秒",
            "output_dir": config.dstRoot, "src_dir": config.tmpDir,
            "nas_total": "992", "uploaded": "0", "duplicate_upload": "0",
            "nas_skipped": "992", "upload_elapsed": "25分钟", "flow_elapsed": "1小时51分钟29秒",
            "nas_target": (config.nasMount as NSString).appendingPathComponent(config.nasTargetSubdir),
            "compare": config.uploadCompare, "error": "示例错误",
        ]
        return (render(template.title, sample), render(template.body, sample))
    }

    private func render(_ text: String, _ ctx: [String: String]) -> String {
        var out = text
        for (k, v) in ctx {
            out = out.replacingOccurrences(of: "{{\(k)}}", with: v)
        }
        return out
    }

    func sendTestNotification() {
        let (out, code) = Bridge.run("test-notify", projectRoot: config.projectRoot)
        saveMessage = code == 0 ? "测试通知已发送并写入通知历史" : "测试通知失败：\(out.trimmingCharacters(in: .whitespacesAndNewlines))"
    }
}
