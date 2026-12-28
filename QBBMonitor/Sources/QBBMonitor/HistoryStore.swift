import Foundation

struct NoticeRecord: Codable, Identifiable, Hashable {
    var time: String
    var event: String
    var title: String
    var body: String
    var sent: Bool
    /// 解析顺序号, 保证 id 唯一且稳定 (用于 List selection 绑定)
    var seq: Int = 0

    var id: String { "\(seq)_\(time)_\(event)" }

    enum CodingKeys: String, CodingKey {
        case time, event, title, body, sent
    }
}

/// 独立的"小时:分钟"时间窗口匹配, 与日期筛选互不干扰。
/// 起止均为 "HH:mm" (含首尾); 若 from > to 则视为跨午夜时段 (如 22:00 -> 06:00)。
enum TimeWindow {
    static func contains(_ hm: String, from: String?, to: String?) -> Bool {
        guard from != nil || to != nil else { return true }
        guard hm.count == 5 else { return false }
        if let f = from, let t = to, f > t {
            return hm >= f || hm <= t
        }
        if let f = from, hm < f { return false }
        if let t = to, hm > t { return false }
        return true
    }
}

enum HistoryStore {
    static let pageSize = 50

    /// 分页读取 <logs_dir>/notify_history.jsonl, 最新记录在前。
    /// - Parameters:
    ///   - offset: 从最新一条开始跳过的条数
    ///   - limit: 本页最多返回条数
    ///   - query: 非空时按标题/正文/事件名过滤(先过滤再分页)
    ///   - fromDate / toDate: "YYYY-MM-DD" 日期范围(按记录 time 前缀比较, 含首尾)
    ///   - fromTime / toTime: "HH:mm" 时间范围(独立筛选, 含首尾, 支持跨午夜)
    /// - Returns: (本页记录, 过滤后总数)
    static func loadPage(logsDir: String, offset: Int = 0,
                         limit: Int = pageSize, query: String = "",
                         fromDate: String? = nil, toDate: String? = nil,
                         fromTime: String? = nil, toTime: String? = nil) -> (items: [NoticeRecord], total: Int) {
        let path = (logsDir as NSString).appendingPathComponent("notify_history.jsonl")
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)) else { return ([], 0) }
        let text = String(decoding: data, as: UTF8.self)
        let decoder = JSONDecoder()
        var items: [NoticeRecord] = []
        var seq = 0
        for line in text.split(separator: "\n", omittingEmptySubsequences: false) {
            guard !line.isEmpty, let lineData = line.data(using: String.Encoding.utf8),
                  var rec = try? decoder.decode(NoticeRecord.self, from: lineData) else { continue }
            rec.seq = seq
            seq += 1
            items.append(rec)
        }
        items.reverse()   // 最新在前
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        items = items.filter { rec in
            let day = String(rec.time.prefix(10))
            if let from = fromDate, day < from { return false }
            if let to = toDate, day > to { return false }
            if fromTime != nil || toTime != nil {
                let hm = String(rec.time.dropFirst(11).prefix(5))
                if !TimeWindow.contains(hm, from: fromTime, to: toTime) { return false }
            }
            guard !q.isEmpty else { return true }
            return rec.title.localizedCaseInsensitiveContains(q) ||
                   rec.body.localizedCaseInsensitiveContains(q) ||
                   rec.event.localizedCaseInsensitiveContains(q) ||
                   rec.time.localizedCaseInsensitiveContains(q)
        }
        let total = items.count
        let start = max(0, min(offset, total))
        let end = min(start + max(1, limit), total)
        return (Array(items[start..<end]), total)
    }

    static func eventLabel(_ key: String) -> String {
        switch key {
        case "listener_started": return "监听已启动"
        case "card_detected": return "检测到 TF 卡"
        case "copy_done": return "拷贝完成"
        case "convert_start": return "开始转码"
        case "upload_start": return "开始上传"
        case "local_cleaned": return "已清理本地副本"
        case "completed": return "处理完成"
        case "failed": return "处理失败"
        default: return key
        }
    }
}
