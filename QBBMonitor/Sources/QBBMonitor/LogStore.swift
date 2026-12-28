import Foundation

/// 日志级别。识别时兼容大小写与多种常见拼写变体；不含任何层级信息的行归入 .none。
enum LogLevel: String, CaseIterable, Identifiable {
    case info = "Info", warn = "Warn", error = "Error", debug = "Debug", none = "None"
    var id: String { rawValue }

    private static let aliases: [LogLevel: Set<String>] = [
        .info: ["info", "infos", "information", "informational", "notice"],
        .warn: ["warn", "warns", "warning", "warnings", "warnning", "warnnings",
                "waring", "wraning", "warnig"],
        .error: ["error", "errors", "err", "eror", "fatal", "critical", "crit", "exception"],
        .debug: ["debug", "debugs", "dbg", "debugging", "trace", "verbose"],
    ]

    private static func match(_ token: String) -> LogLevel? {
        let t = token.lowercased()
        for level in [LogLevel.error, .warn, .debug, .info] {
            if aliases[level]?.contains(t) == true { return level }
        }
        return nil
    }

    /// 从日志行识别级别, 未发现任何层级标记时返回 .none
    static func of(_ line: String) -> LogLevel {
        // 1) 方括号标记优先, 如 [INFO] / [Warnning] / [ERROR]
        var searchFrom = line.startIndex
        while let open = line[searchFrom...].firstIndex(of: "["),
              let close = line[open...].firstIndex(of: "]") {
            if let lvl = match(String(line[line.index(after: open)..<close])) { return lvl }
            searchFrom = line.index(after: close)
        }
        // 2) 时间戳之后的首个级别词, 如 "INFO: ..." / "WARNING - ..."
        let body = dropTimestamp(line)
        let tokens = body.split(whereSeparator: { !$0.isLetter })
        if let first = tokens.first, let lvl = match(String(first)) { return lvl }
        // 3) 全行回退匹配 (兼容正文或其他格式的层级写法)
        for t in tokens {
            if let lvl = match(String(t)) { return lvl }
        }
        return .none
    }

    /// 去掉行首 "YYYY-MM-DD HH:MM:SS[,mmm] " 时间戳
    private static func dropTimestamp(_ line: String) -> String {
        let chars = Array(line)
        guard chars.count >= 19, chars[4] == "-", chars[7] == "-", chars[10] == " ",
              chars[13] == ":", chars[16] == ":" else { return line }
        var i = 19
        while i < chars.count && (chars[i].isNumber || chars[i] == "," || chars[i] == ".") { i += 1 }
        while i < chars.count && chars[i] == " " { i += 1 }
        return String(chars[i...])
    }
}

struct LogFile: Identifiable {
    let path: String
    let name: String
    let size: Int64
    let mtime: Date
    var id: String { path }
}

enum LogStore {
    static let pageSize = 150

    /// 列出按月归档日志 + 项目根目录的 stdout/stderr 日志。
    /// 只扫顶层与一层子目录(YYYY/YYYY-MM.log), 不做全树递归, 避免目录大时卡顿。
    static func list(logsDir: String, projectRoot: String) -> [LogFile] {
        var result: [LogFile] = []
        let fm = FileManager.default
        if let top = try? fm.contentsOfDirectory(atPath: logsDir) {
            for name in top {
                let path = (logsDir as NSString).appendingPathComponent(name)
                if name.hasSuffix(".log") {
                    result.append(makeLogFile(path, name: name))
                    continue
                }
                var isDir: ObjCBool = false
                guard fm.fileExists(atPath: path, isDirectory: &isDir), isDir.boolValue else { continue }
                if let sub = try? fm.contentsOfDirectory(atPath: path) {
                    for child in sub where child.hasSuffix(".log") {
                        let childPath = (path as NSString).appendingPathComponent(child)
                        result.append(makeLogFile(childPath, name: "\(name)/\(child)"))
                    }
                }
            }
        }
        for name in ["listener.out.log", "watcher.out.log", "watcher.err.log",
                     "listener.launchd.out.log", "listener.launchd.err.log"] {
            let path = (projectRoot as NSString).appendingPathComponent(name)
            if fm.fileExists(atPath: path) {
                result.append(makeLogFile(path, name: name))
            }
        }
        return result.sorted { $0.mtime > $1.mtime }
    }

    private static func makeLogFile(_ path: String, name: String) -> LogFile {
        let attrs = try? FileManager.default.attributesOfItem(atPath: path)
        return LogFile(path: path, name: name,
                       size: attrs?[.size] as? Int64 ?? 0,
                       mtime: attrs?[.modificationDate] as? Date ?? .distantPast)
    }

    /// 从文件末尾按 64KB 块向前分页读取, 不整文件加载。
    /// - offset: 从最新一行往前跳过的行数 (0 = 最新一页)
    /// - limit: 本页行数
    /// - fromDate / toDate: "YYYY-MM-DD" 日期范围(按行首时间戳过滤, 含首尾)
    /// - fromTime / toTime: "HH:mm" 时间范围(独立筛选, 含首尾, 支持跨午夜)
    /// - levels: 选中的日志级别; nil 或全选时不做级别过滤
    /// - Returns: (按时间倒序的行数组, 最新在最前; 是否还有更早内容)
    static func readPage(_ path: String, offset: Int = 0, limit: Int = pageSize,
                         fromDate: String? = nil, toDate: String? = nil,
                         fromTime: String? = nil, toTime: String? = nil,
                         levels: Set<LogLevel>? = nil) -> (lines: [String], hasMore: Bool) {
        let activeLevels = levels ?? Set(LogLevel.allCases)
        let needsFilter = fromDate != nil || toDate != nil || fromTime != nil || toTime != nil ||
                          activeLevels.count != LogLevel.allCases.count
        if !needsFilter {
            return readPageAll(path, offset: offset, limit: limit)
        }
        return readPageFiltered(path, offset: offset, limit: limit,
                                fromDate: fromDate, toDate: toDate,
                                fromTime: fromTime, toTime: toTime, levels: activeLevels)
    }

    /// 无日期筛选: 从文件尾按块读取足够行数即停
    private static func readPageAll(_ path: String, offset: Int, limit: Int) -> (lines: [String], hasMore: Bool) {
        guard let fh = FileHandle(forReadingAtPath: path) else { return ([], false) }
        defer { try? fh.close() }
        let size = (try? fh.seekToEnd()) ?? 0
        guard size > 0 else { return ([], false) }

        let pageSize = max(1, limit)
        let skip = max(0, offset)
        let target = skip + pageSize + 1   // 多取一行用于判断 hasMore
        let chunk: UInt64 = 65_536
        var chunks: [Data] = []
        var end = size
        var newlineCount = 0

        while end > 0 {
            let start = end > chunk ? end - chunk : 0
            _ = try? fh.seek(toOffset: start)
            guard let part = try? fh.read(upToCount: Int(end - start)) else { break }
            newlineCount += part.reduce(0) { $0 + ($1 == 0x0A ? 1 : 0) }
            chunks.append(part)
            end = start
            if newlineCount >= target { break }
        }
        var data = Data()
        for part in chunks.reversed() { data.append(part) }

        var allLines: [String] = []
        var cursor = data.startIndex
        while cursor < data.endIndex, let nl = data[cursor...].firstIndex(of: 0x0A) {
            allLines.append(String(decoding: data[cursor..<nl], as: UTF8.self))
            cursor = data.index(after: nl)
        }
        if cursor < data.endIndex {
            allLines.append(String(decoding: data[cursor...], as: UTF8.self))
        }

        let recent = Array(allLines.suffix(target))
        let hasMore = recent.count > skip + pageSize
        let window = hasMore ? Array(recent.dropFirst()) : recent
        let pageEnd = max(0, window.count - skip)
        let pageStart = max(0, pageEnd - pageSize)
        return (Array(window[pageStart..<pageEnd].reversed()), hasMore)
    }

    private enum LineMatch { case keep, skip, beforeFrom }

    /// 日期/时间/级别筛选: 从文件尾逐块向前扫描, 只保留符合条件的行;
    /// 一旦遇到早于 fromDate 的行(日志按时间递增)即可提前终止, 不整文件加载。
    private static func readPageFiltered(_ path: String, offset: Int, limit: Int,
                                         fromDate: String?, toDate: String?,
                                         fromTime: String?, toTime: String?,
                                         levels: Set<LogLevel>) -> (lines: [String], hasMore: Bool) {
        guard let fh = FileHandle(forReadingAtPath: path) else { return ([], false) }
        defer { try? fh.close() }
        let size = (try? fh.seekToEnd()) ?? 0
        guard size > 0 else { return ([], false) }

        let pageSize = max(1, limit)
        let skip = max(0, offset)
        let target = skip + pageSize + 1
        let chunk: UInt64 = 65_536
        var pending = Data()
        var end = size
        var matched: [String] = []   // 最新在前
        var exhausted = false

        while end > 0 && matched.count < target && !exhausted {
            let start = end > chunk ? end - chunk : 0
            _ = try? fh.seek(toOffset: start)
            guard let part = try? fh.read(upToCount: Int(end - start)) else { exhausted = true; break }
            pending = part + pending
            end = start
            while let nl = pending.lastIndex(of: 0x0A) {
                let line = String(decoding: pending[(nl + 1)...], as: UTF8.self)
                pending = Data(pending[..<nl])
                switch classify(line, fromDate: fromDate, toDate: toDate,
                                fromTime: fromTime, toTime: toTime, levels: levels) {
                case .keep: matched.append(line)
                case .beforeFrom: exhausted = true
                case .skip: break
                }
                if exhausted || matched.count >= target { break }
            }
            if end == 0 {
                if !pending.isEmpty {
                    let first = String(decoding: pending, as: UTF8.self)
                    if case .keep = classify(first, fromDate: fromDate, toDate: toDate,
                                             fromTime: fromTime, toTime: toTime, levels: levels) {
                        matched.append(first)
                    }
                }
                exhausted = true
            }
        }
        let hasMore = !exhausted || matched.count > skip + pageSize
        let startIdx = max(0, min(skip, matched.count))
        let stopIdx = min(startIdx + pageSize, matched.count)
        return (Array(matched[startIdx..<stopIdx]), hasMore)
    }

    private static func classify(_ line: String, fromDate: String?, toDate: String?,
                                 fromTime: String?, toTime: String?,
                                 levels: Set<LogLevel>) -> LineMatch {
        if !levels.contains(LogLevel.of(line)) { return .skip }
        guard let day = lineDate(line) else {
            // 无日期时间戳的行: 归属其级别(通常 None); 仅在未启用日期/时间筛选时保留
            return (fromDate != nil || toDate != nil || fromTime != nil || toTime != nil) ? .skip : .keep
        }
        if let from = fromDate, day < from { return .beforeFrom }
        if let to = toDate, day > to { return .skip }
        if fromTime != nil || toTime != nil {
            guard let hm = lineTime(line), TimeWindow.contains(hm, from: fromTime, to: toTime) else {
                return .skip
            }
        }
        return .keep
    }

    /// 提取行首 "YYYY-MM-DD" 日期, 非该格式返回 nil
    private static func lineDate(_ line: String) -> String? {
        let chars = Array(line.prefix(10))
        guard chars.count == 10, chars[4] == "-", chars[7] == "-" else { return nil }
        for (i, c) in chars.enumerated() where i != 4 && i != 7 {
            guard c.isASCII && c.isNumber else { return nil }
        }
        return String(chars)
    }

    /// 提取行首 "YYYY-MM-DD HH:mm" 中的 "HH:mm", 非该格式返回 nil
    private static func lineTime(_ line: String) -> String? {
        let chars = Array(line.prefix(16))
        guard chars.count == 16, chars[10] == " ", chars[13] == ":" else { return nil }
        for (i, c) in chars.enumerated() where i != 4 && i != 7 && i != 10 && i != 13 {
            guard c.isASCII && c.isNumber else { return nil }
        }
        return String(chars[11..<16])
    }

    static func sizeText(_ bytes: Int64) -> String {
        if bytes < 1024 { return "\(bytes) B" }
        if bytes < 1024 * 1024 { return String(format: "%.1f KB", Double(bytes) / 1024) }
        return String(format: "%.1f MB", Double(bytes) / (1024 * 1024))
    }
}
