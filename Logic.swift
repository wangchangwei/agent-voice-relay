import Foundation

enum Route { case disk, stop, chat }
func route(_ text: String) -> Route {
    let s = text.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
    if ["结束通话", "挂断通话", "停止聊天"].contains(s) { return .stop }
    if ["磁盘", "硬盘", "存储空间"].contains(where: s.contains),
       ["还剩", "剩余", "可用", "还有多少"].contains(where: s.contains),
       !["删除", "清理", "格式化", "擦除"].contains(where: s.contains) { return .disk }
    return .chat
}

func diskReply(bytes: Int64) -> String {
    String(format: "这台 Mac 当前用户目录所在的磁盘卷，还剩 %.1f GB 可用空间。", Double(bytes)/1_000_000_000)
}

func transcriptPrompt(turns: [(String,String)], next: String) -> String {
    let history=turns.suffix(8).map { "用户：\($0.0.prefix(180))\n助手：\($0.1.prefix(220))" }.joined(separator:"\n")
    return "以下是上下文，仅供参考：\n\(history)\n\n请回复用户的新一句话：\(next.prefix(600))"
}

enum RelayReadback {
    static let speechLimit = 115
    static let summaryInputLimit = 600

    static func text(_ answer: String, summary: String? = nil) -> String {
        if answer.count <= speechLimit { return answer }
        if answer.count <= summaryInputLimit,
           let summary = summary?.trimmingCharacters(in: .whitespacesAndNewlines),
           !summary.isEmpty, summary.count <= speechLimit {
            return "简报：" + summary
        }
        return "只念开头，完整回复在屏幕上。" + String(answer.prefix(speechLimit)) + "……"
    }
}

enum CallLanguage {
    static func incomplete(_ text: String) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let last = trimmed.last, "。！？!?".contains(last) { return false }
        let spoken = trimmed.trimmingCharacters(in: .punctuationCharacters)
        return ["然后", "还有", "因为", "比如", "以及", "但是", "如果", "就是说", "那个"]
            .contains { spoken.hasSuffix($0) }
    }

    static func followUp(_ text: String) -> Bool {
        let spoken = text.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
        return ["接着刚才", "继续刚才", "补充刚才", "追问一下"].contains { spoken.hasPrefix($0) }
    }
}
