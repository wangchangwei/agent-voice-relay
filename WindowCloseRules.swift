import Foundation

enum WindowCloseRules {
    static func announcement(active: Bool, hasUnsentSentence: Bool,
                             hasOutstandingWork: Bool) -> String? {
        guard active else { return nil }

        var parts = ["通话已结束。要继续请重新打开窗口并点击「开始通话」。"]
        if hasUnsentSentence {
            parts.append("刚才这句还没发出去。")
        }
        if hasOutstandingWork {
            parts.append("还有任务在处理或结果待播。要听到后续结果，请点菜单栏图标并选择「恢复后台播报」，或重新开始通话。")
        }
        return parts.joined(separator: "")
    }
}
