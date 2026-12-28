import Foundation
import SwiftUI

@MainActor
final class ListenerController: ObservableObject {
    static let shared = ListenerController()

    @Published var isListening = false
    @Published var pid: Int = 0
    @Published var flowRunning = false
    @Published var flowPid: Int = 0
    @Published var statusMessage = "正在检测…"
    @Published var lastAction = ""

    private let listenerLabel = "com.qbb.listener"
    private let watcherLabel = "com.qbb.watcher"

    private var uid: String { String(getuid()) }
    private var listenerPlist: String {
        NSHomeDirectory() + "/Library/LaunchAgents/com.qbb.listener.plist"
    }
    private var watcherPlist: String {
        NSHomeDirectory() + "/Library/LaunchAgents/com.qbb.watcher.plist"
    }

    func refresh() {
        let root = ConfigStore.shared.config.projectRoot
        let (out, code) = Bridge.run("status", projectRoot: root)
        if code == 0, let data = out.data(using: .utf8),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            pid = obj["listenerPid"] as? Int ?? 0
            flowPid = obj["flowPid"] as? Int ?? 0
            isListening = (obj["listenerRunning"] as? Bool) ?? (pid > 0)
            flowRunning = (obj["flowRunning"] as? Bool) ?? (flowPid > 0)
        } else {
            // 回退: 直接核验 listener 锁文件里的 PID
            pid = Self.pidFromLock(root + "/.qbb_listener.lock")
            isListening = pid > 0
        }
        if flowRunning {
            statusMessage = "监听已\(isListening ? "开启" : "关闭") · 正在处理插卡任务 (PID \(flowPid))"
        } else {
            statusMessage = isListening ? "监听运行中 (PID \(pid))" : "监听已关闭"
        }
    }

    private static func pidFromLock(_ path: String) -> Int {
        guard let text = try? String(contentsOfFile: path, encoding: .ascii),
              let p = Int(text.trimmingCharacters(in: .whitespacesAndNewlines)), p > 0 else { return 0 }
        if kill(pid_t(p), 0) == 0 { return p }
        return 0
    }

    /// 复用 Bridge 的 Python 3.11+ 解释器探测(不依赖 PATH)。
    private func pythonExecutable(_ root: String) -> String {
        Bridge.pythonExecutable()
    }

    @discardableResult
    private func run(_ launchPath: String, _ args: [String]) -> (Int32, String, String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: launchPath)
        p.arguments = args
        let out = Pipe(), err = Pipe()
        p.standardOutput = out; p.standardError = err
        do { try p.run() } catch { return (-1, "", error.localizedDescription) }
        let o = String(decoding: out.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        let e = String(decoding: err.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        p.waitUntilExit()
        return (p.terminationStatus, o, e)
    }

    func start() {
        refresh()
        if isListening {
            lastAction = "监听已在运行中，无需重复启动"
            return
        }
        launchListener()
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            self.refresh()
        }
    }

    /// 保存配置后重启常驻监听, 使其重新加载 config.toml + App JSON 覆盖项
    func restart() {
        let root = ConfigStore.shared.config.projectRoot
        let p = Self.pidFromLock(root + "/.qbb_listener.lock")
        if p > 0 { _ = run("/bin/kill", ["-TERM", String(p)]) }
        let _ = run("/bin/launchctl", ["bootout", "gui/\(uid)/\(listenerLabel)"])
        Thread.sleep(forTimeInterval: 0.8)
        launchListener()
        lastAction = "已重启监听以加载最新配置"
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            self.refresh()
        }
    }

    private func launchListener() {
        let root = ConfigStore.shared.config.projectRoot
        guard FileManager.default.isExecutableFile(atPath: root + "/qbb_listener.py") else {
            lastAction = "启动失败：未找到 \(root)/qbb_listener.py，请检查项目根目录"
            return
        }
        // 1) 优先交给 launchd 托管(崩溃自动重启)
        var startedViaLaunchd = false
        if FileManager.default.fileExists(atPath: listenerPlist) {
            let _ = run("/bin/launchctl", ["enable", "gui/\(uid)/\(listenerLabel)"])
            let r = run("/bin/launchctl", ["bootstrap", "gui/\(uid)", listenerPlist])
            startedViaLaunchd = r.0 == 0
        }
        // 2) 若 launchd 不可用(如当前会话 bootstrap 返回 EIO), 直接后台启动监听进程
        if !startedViaLaunchd {
            let py = pythonExecutable(root)
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: py)
            proc.arguments = ["-u", root + "/qbb_listener.py"]
            proc.currentDirectoryURL = URL(fileURLWithPath: root)
            let logPath = root + "/listener.out.log"
            if !FileManager.default.fileExists(atPath: logPath) {
                FileManager.default.createFile(atPath: logPath, contents: nil)
            }
            if let fh = FileHandle(forWritingAtPath: logPath) {
                fh.seekToEndOfFile()
                proc.standardOutput = fh
                proc.standardError = fh
            }
            do {
                try proc.run()
                lastAction = "已启动监听进程 (PID \(proc.processIdentifier))"
            } catch {
                lastAction = "启动失败：\(error.localizedDescription)"
            }
        } else {
            lastAction = "已通过 launchd 启动监听服务"
        }
    }

    func stop() {
        let root = ConfigStore.shared.config.projectRoot
        // 1) 终止当前 listener 进程
        let p = Self.pidFromLock(root + "/.qbb_listener.lock")
        if p > 0 {
            _ = run("/bin/kill", ["-TERM", String(p)])
        }
        // 2) 卸载 launchd 托管的 listener 与插卡 watcher, 并禁用 StartOnMount 自动拉起
        let _ = run("/bin/launchctl", ["bootout", "gui/\(uid)/\(listenerLabel)"])
        let _ = run("/bin/launchctl", ["disable", "gui/\(uid)/\(watcherLabel)"])
        let _ = run("/bin/launchctl", ["bootout", "gui/\(uid)/\(watcherLabel)"])
        lastAction = "已关闭监听并禁用插卡自动触发"
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 800_000_000)
            self.refresh()
        }
    }

    func toggle() {
        if isListening { stop() } else { start() }
    }

    func openLogsDir() {
        let path = ConfigStore.shared.config.logsDir
        NSWorkspace.shared.open(URL(fileURLWithPath: path))
    }
}
