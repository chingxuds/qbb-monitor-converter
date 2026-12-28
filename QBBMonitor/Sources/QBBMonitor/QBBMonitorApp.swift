import AppKit
import SwiftUI
import Combine

@main
struct QBBMonitorApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    var body: some Scene {
        // LSUIElement 菜单栏应用: Settings 场景不主动显示窗口, 仅用于承载 App 生命周期
        Settings { EmptyView() }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var mainWindow: NSWindow?
    private var cancellables = Set<AnyCancellable>()

    private let configStore = ConfigStore.shared
    private let listener = ListenerController.shared

    func applicationDidFinishLaunching(_ notification: Notification) {
        // 配合 Info.plist 的 LSUIElement=true: 只呈现菜单栏图标, 不显示 Dock 图标与主菜单
        NSLog("QBBMonitor didFinishLaunching")
        NSApp.setActivationPolicy(.accessory)
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        updateMenuBarIcon()
        rebuildMenu()

        listener.$isListening
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in
                self?.updateMenuBarIcon()
                self?.rebuildMenu()
            }
            .store(in: &cancellables)

        listener.refresh()
        // 启动即接管监听: 若当前无监听进程则自动拉起, 菜单栏图标实时反映状态
        if !listener.isListening {
            listener.start()
        }
        // 调试/自动化验证: 传入 --open-main 时直接展开主窗口
        if CommandLine.arguments.contains("--open-main") {
            openMainWindow()
        }

        // 周期性刷新监听状态(让菜单栏图标与菜单文字反映外部进程变化)
        Timer.scheduledTimer(withTimeInterval: 10, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.listener.refresh() }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    private func updateMenuBarIcon() {
        guard let button = statusItem.button else { return }
        button.image = MenuBarIcon.image(listening: listener.isListening)
        button.toolTip = listener.statusMessage
    }

    private func rebuildMenu() {
        let menu = NSMenu()
        let state = NSMenuItem(title: listener.statusMessage, action: nil, keyEquivalent: "")
        state.isEnabled = false
        menu.addItem(state)
        menu.addItem(.separator())

        let toggle = NSMenuItem(title: listener.isListening ? "关闭监听" : "开启监听",
                                action: #selector(toggleListening), keyEquivalent: "")
        toggle.target = self
        menu.addItem(toggle)

        let open = NSMenuItem(title: "打开主界面…", action: #selector(openMainWindow), keyEquivalent: "o")
        open.target = self
        menu.addItem(open)

        menu.addItem(.separator())

        let logs = NSMenuItem(title: "打开日志目录", action: #selector(openLogs), keyEquivalent: "")
        logs.target = self
        menu.addItem(logs)

        let test = NSMenuItem(title: "发送测试通知", action: #selector(sendTestNotice), keyEquivalent: "")
        test.target = self
        menu.addItem(test)

        menu.addItem(.separator())

        let quit = NSMenuItem(title: "退出 QBBMonitor", action: #selector(quitApp), keyEquivalent: "q")
        quit.target = self
        menu.addItem(quit)

        statusItem.menu = menu
    }

    @objc private func toggleListening() {
        listener.toggle()
    }

    @objc private func openMainWindow() {
        if mainWindow == nil {
            let win = NSWindow(
                contentRect: NSRect(x: 0, y: 0, width: 900, height: 660),
                styleMask: [.titled, .closable, .miniaturizable, .resizable],
                backing: .buffered,
                defer: false
            )
            win.title = "QBBMonitor · 亲宝宝视频处理"
            win.center()
            win.isReleasedWhenClosed = false
            win.contentView = NSHostingView(rootView:
                MainView()
                    .environmentObject(configStore)
                    .environmentObject(listener))
            mainWindow = win
        }
        NSApp.activate(ignoringOtherApps: true)
        mainWindow?.makeKeyAndOrderFront(nil)
    }

    @objc private func openLogs() {
        listener.openLogsDir()
    }

    @objc private func sendTestNotice() {
        configStore.sendTestNotification()
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }
}
