import SwiftUI

struct MainView: View {
    @EnvironmentObject var configStore: ConfigStore
    @EnvironmentObject var listener: ListenerController

    var body: some View {
        TabView {
            ConfigPanel()
                .tabItem { Label("配置", systemImage: "slider.horizontal.3") }
            TemplatePanel()
                .tabItem { Label("通知模板", systemImage: "doc.text") }
            HistoryPanel()
                .tabItem { Label("通知历史", systemImage: "bell.badge") }
            LogPanel()
                .tabItem { Label("运行日志", systemImage: "terminal") }
        }
        .frame(minWidth: 860, minHeight: 620)
        .padding(12)
    }
}

// MARK: - 日期范围筛选栏（通知历史与运行日志共用）

private struct DateFilterBar: View {
    enum Preset: String, CaseIterable, Identifiable {
        case all = "全部", today = "今天", yesterday = "昨天", last7 = "近7天", custom = "自定义"
        var id: String { rawValue }
    }

    @Binding var preset: Preset
    @Binding var from: Date
    @Binding var to: Date
    let onApply: () -> Void

    /// 返回 "YYYY-MM-DD" 起止日期(含首尾), nil 表示不限
    static func range(preset: Preset, from: Date, to: Date) -> (from: String?, to: String?) {
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd"
        let today = Calendar.current.startOfDay(for: Date())
        switch preset {
        case .all: return (nil, nil)
        case .today: return (fmt.string(from: today), fmt.string(from: today))
        case .yesterday:
            let y = Calendar.current.date(byAdding: .day, value: -1, to: today) ?? today
            return (fmt.string(from: y), fmt.string(from: y))
        case .last7:
            let s = Calendar.current.date(byAdding: .day, value: -6, to: today) ?? today
            return (fmt.string(from: s), fmt.string(from: today))
        case .custom:
            let a = min(from, to), b = max(from, to)
            return (fmt.string(from: a), fmt.string(from: b))
        }
    }

    var body: some View {
        HStack(spacing: 6) {
            Picker("", selection: $preset) {
                ForEach(Preset.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            .frame(width: 260)
            if preset == .custom {
                DatePicker("从", selection: $from, displayedComponents: [.date])
                    .datePickerStyle(.compact).frame(width: 112)
                Text("至").font(.caption2).foregroundColor(.secondary)
                DatePicker("到", selection: $to, displayedComponents: [.date])
                    .datePickerStyle(.compact).frame(width: 112)
            }
        }
        .onChange(of: preset) { _ in onApply() }
        .onChange(of: from) { _ in if preset == .custom { onApply() } }
        .onChange(of: to) { _ in if preset == .custom { onApply() } }
    }
}

// MARK: - 时间（时:分）筛选栏（与日期筛选独立，默认不启用，右对齐）

private struct TimeFilterBar: View {
    @Binding var enabled: Bool
    @Binding var from: Date
    @Binding var to: Date
    let onApply: () -> Void

    static func timeString(_ date: Date) -> String {
        let fmt = DateFormatter()
        fmt.dateFormat = "HH:mm"
        return fmt.string(from: date)
    }

    var body: some View {
        HStack(spacing: 6) {
            Toggle("时间筛选", isOn: $enabled)
                .toggleStyle(.checkbox)
                .font(.caption)
                .help("独立按小时、分钟筛选（含首尾，支持跨午夜）")
            if enabled {
                DatePicker("从", selection: $from, displayedComponents: [.hourAndMinute])
                    .datePickerStyle(.compact).frame(width: 95)
                Text("至").font(.caption2).foregroundColor(.secondary)
                DatePicker("到", selection: $to, displayedComponents: [.hourAndMinute])
                    .datePickerStyle(.compact).frame(width: 95)
            }
        }
        .onChange(of: enabled) { _ in onApply() }
        .onChange(of: from) { _ in if enabled { onApply() } }
        .onChange(of: to) { _ in if enabled { onApply() } }
    }
}

// MARK: - 日志级别多选筛选栏（默认全部选中）

private struct LevelFilterBar: View {
    @Binding var selected: Set<LogLevel>

    var body: some View {
        HStack(spacing: 4) {
            Text("级别").font(.caption2).foregroundColor(.secondary)
            ForEach(LogLevel.allCases) { level in
                Toggle(level.rawValue, isOn: binding(for: level))
                    .toggleStyle(.checkbox)
                    .font(.caption2)
                    .help("筛选 \(level.rawValue) 级别（无层级信息的日志归属 None）")
            }
        }
    }

    private func binding(for level: LogLevel) -> Binding<Bool> {
        Binding(
            get: { selected.contains(level) },
            set: { on in
                if on { selected.insert(level) } else { selected.remove(level) }
            }
        )
    }
}

private func defaultTime(_ hour: Int, _ minute: Int) -> Date {
    Calendar.current.date(from: DateComponents(year: 2000, month: 1, day: 1,
                                               hour: hour, minute: minute)) ?? Date()
}

// MARK: - 配置页

private struct ConfigPanel: View {
    @EnvironmentObject var configStore: ConfigStore
    @EnvironmentObject var listener: ListenerController

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("监听与参数配置").font(.title2.bold())
                Spacer()
                Button("打开日志目录") { listener.openLogsDir() }
            }

            // 监听控制卡片
            HStack(spacing: 12) {
                Circle()
                    .fill(listener.isListening ? Color.green : Color.gray)
                    .frame(width: 12, height: 12)
                VStack(alignment: .leading, spacing: 2) {
                    Text(listener.statusMessage).font(.headline)
                    Text(listener.lastAction.isEmpty ? "监听开关控制 qbb_listener.py 与 launchd 插卡触发" : listener.lastAction)
                        .font(.caption).foregroundColor(.secondary)
                }
                Spacer()
                Button(listener.isListening ? "关闭监听" : "开启监听") {
                    listener.toggle()
                }
                .buttonStyle(.borderedProminent)
                Button("发送测试通知") { configStore.sendTestNotification() }
            }
            .padding(12)
            .background(RoundedRectangle(cornerRadius: 10).fill(Color(nsColor: .controlBackgroundColor)))

            ScrollView {
                Form {
                    Section("SD 卡与工作目录") {
                        LabeledContent("SD 卡标识") {
                            TextField("DCIM/CHAN0", text: $configStore.config.cardMarker)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("项目根目录") {
                            TextField("", text: $configStore.config.projectRoot)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("工作目录") {
                            TextField("", text: $configStore.config.workDir)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("临时副本目录") {
                            TextField("", text: $configStore.config.tmpDir)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("转码输出目录") {
                            TextField("", text: $configStore.config.dstRoot)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("日志目录") {
                            TextField("", text: $configStore.config.logsDir)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                    }
                    Section("NAS 目录") {
                        LabeledContent("本地挂载点") {
                            TextField("", text: $configStore.config.nasMount)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("共享名") {
                            TextField("", text: $configStore.config.nasShare)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("目标子目录") {
                            TextField("", text: $configStore.config.nasTargetSubdir)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("主机候选（逗号分隔）") {
                            TextField("", text: hostsBinding)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("上传比对方式") {
                            Picker("", selection: $configStore.config.uploadCompare) {
                                Text("mtime+size（推荐）").tag("mtime+size")
                                Text("size").tag("size")
                                Text("checksum").tag("checksum")
                            }
                            .labelsHidden().frame(width: 220)
                        }
                    }
                    Section("Bark 推送") {
                        LabeledContent("服务器地址") {
                            TextField("https://bark.cxsdiy.top", text: $configStore.config.barkBase)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("设备密钥（逗号分隔）") {
                            TextField("", text: keysBinding)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                        LabeledContent("分组名称") {
                            TextField("", text: $configStore.config.barkGroup)
                                .textFieldStyle(.roundedBorder).frame(width: 360)
                        }
                    }
                }
                .formStyle(.grouped)
            }

            HStack {
                Text(configStore.saveMessage).font(.caption).foregroundColor(.secondary)
                Spacer()
                Button("从 config.toml 导入") { configStore.importFromToml() }
                Button("保存配置") {
                    let wasListening = listener.isListening
                    if configStore.save() {
                        if wasListening { listener.restart() }
                        else { listener.refresh() }
                    }
                }
                .buttonStyle(.borderedProminent)
            }
        }
    }

    private var hostsBinding: Binding<String> {
        Binding(get: { configStore.config.nasHosts.joined(separator: ", ") },
                set: { configStore.config.nasHosts = $0.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty } })
    }
    private var keysBinding: Binding<String> {
        Binding(get: { configStore.config.barkKeys.joined(separator: ", ") },
                set: { configStore.config.barkKeys = $0.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty } })
    }
}

// MARK: - 通知模板页

private struct TemplatePanel: View {
    @EnvironmentObject var configStore: ConfigStore
    @State private var selectedEvent: String = "completed"
    @State private var tplTitle: String = ""
    @State private var tplBody: String = ""
    @State private var showVariables: Bool = true

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Bark 通知模板").font(.title2.bold())
                Spacer()
                Toggle("启用自定义模板（未配置的事件沿用内置文案）", isOn: $configStore.config.templatesEnabled)
            }

            HSplitView {
                List(configStore.events, id: \.key, selection: $selectedEvent) { ev in
                    HStack {
                        Text(ev.label)
                        Spacer()
                        if configStore.hasCustomTemplate(for: ev.key) {
                            Image(systemName: "checkmark.circle.fill").foregroundColor(.green)
                        }
                    }
                    .padding(.vertical, 3)
                }
                .frame(minWidth: 190, idealWidth: 210)

                VStack(alignment: .leading, spacing: 8) {
                    HStack {
                        Text("当前事件：\(eventLabel)").font(.headline)
                        Spacer()
                        Button("恢复默认") { restoreDefault() }
                        Button("保存此模板") { saveTemplate() }
                            .buttonStyle(.borderedProminent)
                    }
                    Text("标题")
                        .font(.caption).foregroundColor(.secondary)
                    TextField("通知标题", text: $tplTitle)
                        .textFieldStyle(.roundedBorder)
                    Text("正文（可使用 {{变量名}}）")
                        .font(.caption).foregroundColor(.secondary)
                    TextEditor(text: $tplBody)
                        .font(.system(.body, design: .monospaced))
                        .border(Color.gray.opacity(0.3), width: 1)
                        .frame(minHeight: 170)

                    DisclosureGroup("内置变量速查（点击插入到正文末尾）", isExpanded: $showVariables) {
                        ScrollView {
                            LazyVGrid(columns: [GridItem(.adaptive(minimum: 190))], alignment: .leading, spacing: 4) {
                                ForEach(configStore.variables) { v in
                                    Button {
                                        tplBody += "{{\(v.name)}}"
                                    } label: {
                                        HStack(alignment: .firstTextBaseline, spacing: 4) {
                                            Text("{{\(v.name)}}").font(.system(.caption, design: .monospaced)).bold()
                                            Text(v.desc).font(.caption2).foregroundColor(.secondary).lineLimit(1)
                                        }
                                    }
                                    .buttonStyle(.plain)
                                    .help(v.desc)
                                }
                            }
                        }
                        .frame(height: 110)
                    }

                    Text("效果预览（示例数据）").font(.caption).foregroundColor(.secondary)
                    let preview = configStore.preview(event: selectedEvent,
                                                     template: NotificationTemplate(title: tplTitle, body: tplBody))
                    ScrollView {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(preview.0).font(.headline)
                            Text(preview.1).font(.system(.caption, design: .monospaced))
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(8)
                    .background(RoundedRectangle(cornerRadius: 6).fill(Color(nsColor: .textBackgroundColor)))
                }
                .padding(10)
                .frame(minWidth: 460)
            }

            HStack {
                Text(configStore.saveMessage).font(.caption).foregroundColor(.secondary)
                Spacer()
                Button("测试通知链路") { configStore.sendTestNotification() }
            }
        }
        .onAppear { loadEvent() }
        .onChange(of: selectedEvent) { _ in loadEvent() }
    }

    private var eventLabel: String {
        configStore.events.first { $0.key == selectedEvent }?.label ?? selectedEvent
    }

    private func loadEvent() {
        let t = configStore.template(for: selectedEvent)
        tplTitle = t.title
        tplBody = t.body
    }

    private func saveTemplate() {
        configStore.config.notificationTemplates[selectedEvent] = NotificationTemplate(title: tplTitle, body: tplBody)
        configStore.saveMessage = configStore.save() ? "已保存模板：\(eventLabel)" : "模板保存失败"
    }

    private func restoreDefault() {
        configStore.config.notificationTemplates.removeValue(forKey: selectedEvent)
        configStore.saveMessage = configStore.save() ? "已恢复内置文案：\(eventLabel)" : "恢复失败"
        loadEvent()
    }
}

// MARK: - 通知历史页（分页 + 后台加载 + 可选行预览）

private struct HistoryPanel: View {
    @EnvironmentObject var configStore: ConfigStore
    @State private var items: [NoticeRecord] = []
    @State private var selectedID: String?
    @State private var query: String = ""
    @State private var total: Int = 0
    @State private var isLoading = false
    @State private var loadToken = 0
    @State private var searchTask: DispatchWorkItem?
    @State private var datePreset: DateFilterBar.Preset = .all
    @State private var fromDate: Date = Calendar.current.date(byAdding: .day, value: -6, to: Date()) ?? Date()
    @State private var toDate: Date = Date()
    @State private var timeEnabled = false
    @State private var fromTime: Date = defaultTime(0, 0)
    @State private var toTime: Date = defaultTime(23, 59)

    private var dateRange: (from: String?, to: String?) {
        DateFilterBar.range(preset: datePreset, from: fromDate, to: toDate)
    }

    private var timeRange: (from: String?, to: String?) {
        guard timeEnabled else { return (nil, nil) }
        return (TimeFilterBar.timeString(fromTime), TimeFilterBar.timeString(toTime))
    }

    private var selectedRecord: NoticeRecord? {
        items.first { $0.id == selectedID }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("历史通知内容").font(.title2.bold())
                Spacer()
                TextField("搜索通知…", text: $query)
                    .textFieldStyle(.roundedBorder).frame(width: 240)
                    .onChange(of: query) { _ in scheduleSearch() }
                Button("刷新") { reload() }
                Button("打开历史文件") {
                    let p = (configStore.config.logsDir as NSString).appendingPathComponent("notify_history.jsonl")
                    NSWorkspace.shared.open(URL(fileURLWithPath: p))
                }
            }
            Text("记录文件：\(configStore.config.logsDir)/notify_history.jsonl（每条 Bark 通知均落盘，含未送达状态；每页 \(HistoryStore.pageSize) 条按需加载）")
                .font(.caption).foregroundColor(.secondary)
            HStack(spacing: 8) {
                DateFilterBar(preset: $datePreset, from: $fromDate, to: $toDate) { reload() }
                Spacer(minLength: 8)
                TimeFilterBar(enabled: $timeEnabled, from: $fromTime, to: $toTime) { reload() }
            }

            HSplitView {
                VStack(spacing: 0) {
                    List(items, selection: $selectedID) { rec in
                        VStack(alignment: .leading, spacing: 2) {
                            HStack {
                                Text(rec.time).font(.caption2).foregroundColor(.secondary)
                                Text(HistoryStore.eventLabel(rec.event)).font(.caption2).bold()
                                Spacer()
                                if !rec.sent {
                                    Image(systemName: "exclamationmark.triangle.fill").foregroundColor(.orange)
                                }
                            }
                            Text(rec.title).font(.subheadline.bold()).lineLimit(1)
                            Text(rec.body.replacingOccurrences(of: "\n", with: " "))
                                .font(.caption).foregroundColor(.secondary).lineLimit(1)
                        }
                        .padding(.vertical, 2)
                        .tag(rec.id)
                    }
                    .frame(minWidth: 320, idealWidth: 400)

                    HStack {
                        Text("已显示 \(items.count) / \(total) 条")
                            .font(.caption).foregroundColor(.secondary)
                        Spacer()
                        if isLoading { ProgressView().controlSize(.small) }
                        Button("加载更多") { loadMore() }
                            .disabled(isLoading || items.count >= total)
                    }
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .background(Color(nsColor: .controlBackgroundColor))
                }

                VStack(alignment: .leading, spacing: 8) {
                    if let rec = selectedRecord {
                        Text(rec.title).font(.headline)
                        Text("\(rec.time) · \(HistoryStore.eventLabel(rec.event)) · \(rec.sent ? "已送达" : "发送失败")")
                            .font(.caption).foregroundColor(.secondary)
                        ScrollView {
                            Text(rec.body)
                                .font(.system(.body, design: .monospaced))
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .textSelection(.enabled)
                        }
                    } else {
                        Text("在左侧选择一条通知查看完整内容")
                            .foregroundColor(.secondary)
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }
                .padding(12)
                .frame(minWidth: 360)
            }
        }
        .onAppear { reload() }
    }

    private func reload() {
        searchTask?.cancel()
        loadToken += 1
        let token = loadToken
        let dir = configStore.config.logsDir
        let q = query
        let range = dateRange
        let trange = timeRange
        isLoading = true
        DispatchQueue.global(qos: .userInitiated).async {
            let result = HistoryStore.loadPage(logsDir: dir, offset: 0,
                                               limit: HistoryStore.pageSize, query: q,
                                               fromDate: range.from, toDate: range.to,
                                               fromTime: trange.from, toTime: trange.to)
            DispatchQueue.main.async {
                guard token == self.loadToken else { return }
                self.items = result.items
                self.total = result.total
                self.isLoading = false
                if self.selectedID == nil || !result.items.contains(where: { $0.id == self.selectedID }) {
                    self.selectedID = result.items.first?.id
                }
            }
        }
    }

    private func loadMore() {
        loadToken += 1
        let token = loadToken
        let dir = configStore.config.logsDir
        let q = query
        let range = dateRange
        let trange = timeRange
        let offset = items.count
        isLoading = true
        DispatchQueue.global(qos: .userInitiated).async {
            let result = HistoryStore.loadPage(logsDir: dir, offset: offset,
                                               limit: HistoryStore.pageSize, query: q,
                                               fromDate: range.from, toDate: range.to,
                                               fromTime: trange.from, toTime: trange.to)
            DispatchQueue.main.async {
                guard token == self.loadToken else { return }
                self.items.append(contentsOf: result.items)
                self.total = result.total
                self.isLoading = false
            }
        }
    }

    private func scheduleSearch() {
        searchTask?.cancel()
        let task = DispatchWorkItem { self.reload() }
        searchTask = task
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.25, execute: task)
    }
}

// MARK: - 运行日志页（倒序展示 + 滚动到底自动加载更早日志）

private struct LogPanel: View {
    @EnvironmentObject var configStore: ConfigStore
    @EnvironmentObject var listener: ListenerController
    @State private var files: [LogFile] = []
    @State private var selectedPath: String?
    @State private var lines: [String] = []          // 最新在最前
    @State private var hasMore = false
    @State private var filter: String = ""
    @State private var isLoading = false
    @State private var scrollToTop = false
    @State private var listToken = 0
    @State private var contentToken = 0
    @State private var datePreset: DateFilterBar.Preset = .all
    @State private var fromDate: Date = Calendar.current.date(byAdding: .day, value: -6, to: Date()) ?? Date()
    @State private var toDate: Date = Date()
    @State private var timeEnabled = false
    @State private var fromTime: Date = defaultTime(0, 0)
    @State private var toTime: Date = defaultTime(23, 59)
    @State private var selectedLevels: Set<LogLevel> = Set(LogLevel.allCases)

    private var dateRange: (from: String?, to: String?) {
        DateFilterBar.range(preset: datePreset, from: fromDate, to: toDate)
    }

    private var timeRange: (from: String?, to: String?) {
        guard timeEnabled else { return (nil, nil) }
        return (TimeFilterBar.timeString(fromTime), TimeFilterBar.timeString(toTime))
    }

    private var displayedLines: [String] {
        let q = filter.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return lines }
        return lines.filter { $0.localizedCaseInsensitiveContains(q) }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text("程序运行日志").font(.title2.bold())
                Spacer(minLength: 4)
                LevelFilterBar(selected: $selectedLevels)
                TextField("过滤当前已加载行…", text: $filter)
                    .textFieldStyle(.roundedBorder).frame(width: 180)
                Button("刷新") { loadPage(offset: 0) }
                    .disabled(selectedPath == nil)
                Button("打开日志目录") { listener.openLogsDir() }
            }
            HStack(spacing: 8) {
                DateFilterBar(preset: $datePreset, from: $fromDate, to: $toDate) {
                    lines = []
                    hasMore = false
                    if selectedPath != nil { loadPage(offset: 0) }
                }
                Spacer(minLength: 8)
                TimeFilterBar(enabled: $timeEnabled, from: $fromTime, to: $toTime) {
                    lines = []
                    hasMore = false
                    if selectedPath != nil { loadPage(offset: 0) }
                }
            }
            HSplitView {
                List(files, selection: $selectedPath) { f in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(f.name).font(.subheadline).lineLimit(1)
                        Text("\(LogStore.sizeText(f.size)) · \(f.mtime, formatter: dateFormatter)")
                            .font(.caption2).foregroundColor(.secondary)
                    }
                    .padding(.vertical, 2)
                }
                .frame(minWidth: 220, idealWidth: 250)

                VStack(alignment: .leading, spacing: 6) {
                    if let path = selectedPath {
                        HStack {
                            Text(path).font(.caption).foregroundColor(.secondary).lineLimit(1)
                            Spacer()
                            Text("已加载 \(lines.count) 行\(hasMore ? " · 向下滚动自动加载更早" : " · 已到最早日志")\(datePreset == .all ? "" : " · 日期筛选中")\(timeEnabled ? " · 时间筛选中" : "")\(selectedLevels.count == LogLevel.allCases.count ? "" : " · 级别筛选中")")
                                .font(.caption2).foregroundColor(.secondary)
                        }
                        GeometryReader { outer in
                            ScrollViewReader { proxy in
                                ScrollView {
                                    Color.clear.frame(height: 0).id("logTop")
                                    LazyVStack(alignment: .leading, spacing: 1) {
                                        ForEach(Array(displayedLines.enumerated()), id: \.offset) { _, line in
                                            Text(line.isEmpty ? " " : line)
                                                .font(.system(.caption2, design: .monospaced))
                                                .frame(maxWidth: .infinity, alignment: .leading)
                                                .textSelection(.enabled)
                                        }
                                    }
                                    .padding(.bottom, 4)
                                    // 底部哨兵: 滚动接近底部即自动加载更早日志
                                    GeometryReader { bottom in
                                        Color.clear.frame(height: 1)
                                            .onChange(of: bottom.frame(in: .named("logScroll")).maxY) { maxY in
                                                if maxY <= outer.size.height + 120 {
                                                    loadMoreIfNeeded()
                                                }
                                            }
                                    }
                                    .frame(height: 1)
                                }
                                .coordinateSpace(name: "logScroll")
                                .overlay(alignment: .top) {
                                    if isLoading {
                                        ProgressView().controlSize(.small).padding(8)
                                            .background(RoundedRectangle(cornerRadius: 6)
                                                .fill(Color(nsColor: .controlBackgroundColor)))
                                    }
                                }
                                .onChange(of: scrollToTop) { go in
                                    if go {
                                        withAnimation(.easeOut(duration: 0.15)) {
                                            proxy.scrollTo("logTop", anchor: .top)
                                        }
                                        scrollToTop = false
                                    }
                                }
                            }
                        }
                        .frame(minHeight: 160)
                        HStack {
                            Button("回到最新") { scrollToTop = true }
                            Spacer()
                            Text("最新日志在最上方；向下滚动自动加载更早内容（日期/时间筛选仅显示带时间戳的行，无层级归属 None）")
                                .font(.caption2).foregroundColor(.secondary)
                        }
                    } else {
                        VStack(spacing: 8) {
                            Image(systemName: "doc.text.magnifyingglass")
                                .font(.largeTitle).foregroundColor(.secondary)
                            Text("请在左侧选择日志文件查看内容").font(.headline)
                            Text("切换标签页默认不读取日志；选中后倒序显示，可滚动自动加载并按日期、时间筛选。")
                                .font(.caption).foregroundColor(.secondary)
                                .multilineTextAlignment(.center)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                }
                .padding(10)
                .frame(minWidth: 500)
            }
        }
        .onAppear { loadFileList() }
        .onChange(of: selectedPath) { _ in
            lines = []
            hasMore = false
            scrollToTop = true
            if selectedPath != nil { loadPage(offset: 0) }
        }
        .onChange(of: selectedLevels) { _ in
            lines = []
            hasMore = false
            scrollToTop = true
            if selectedPath != nil { loadPage(offset: 0) }
        }
    }

    private var dateFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd HH:mm"
        return f
    }()

    /// 仅列出日志文件元数据, 不读取内容, 也不自动选中任何文件
    private func loadFileList() {
        listToken += 1
        let token = listToken
        let dir = configStore.config.logsDir
        let root = configStore.config.projectRoot
        DispatchQueue.global(qos: .userInitiated).async {
            let list = LogStore.list(logsDir: dir, projectRoot: root)
            DispatchQueue.main.async {
                guard token == self.listToken else { return }
                self.files = list
                if let p = self.selectedPath, !list.contains(where: { $0.path == p }) {
                    self.selectedPath = nil
                }
            }
        }
    }

    private func loadMoreIfNeeded() {
        guard hasMore, !isLoading, selectedPath != nil else { return }
        loadPage(offset: lines.count)
    }

    private func loadPage(offset: Int) {
        guard let path = selectedPath else { return }
        contentToken += 1
        let token = contentToken
        let range = dateRange
        let trange = timeRange
        let levels = selectedLevels
        isLoading = true
        DispatchQueue.global(qos: .userInitiated).async {
            let result = LogStore.readPage(path, offset: offset, limit: LogStore.pageSize,
                                           fromDate: range.from, toDate: range.to,
                                           fromTime: trange.from, toTime: trange.to,
                                           levels: levels)
            DispatchQueue.main.async {
                guard token == self.contentToken else { return }
                if offset == 0 {
                    self.lines = result.lines
                    self.scrollToTop = true
                } else {
                    self.lines.append(contentsOf: result.lines)
                }
                self.hasMore = result.hasMore
                self.isLoading = false
                // 首屏末尾不足时自动补一页, 保证滚动触发区可见
                if self.hasMore && self.lines.count < 80 {
                    self.loadMoreIfNeeded()
                }
            }
        }
    }
}
