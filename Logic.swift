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

enum RelayTaskConfirmation {
    static let transcriptLimit = 40

    static func text(agent: String, transcript: String, followUp: Bool) -> String {
        let recognized = transcript.trimmingCharacters(in: .whitespacesAndNewlines)
        let excerpt = recognized.count > transcriptLimit
            ? String(recognized.prefix(transcriptLimit)) + "等"
            : recognized
        let handoff = followUp ? "接着问 \(agent)" : "交给 \(agent) 了"
        let needsPeriod = excerpt.unicodeScalars.last.map {
            !CharacterSet.punctuationCharacters.contains($0)
        } ?? true
        return "\(handoff)，听到的是：\(excerpt)\(needsPeriod ? "。" : "")"
    }
}

enum VoiceApproval {
    enum Reply: Equatable {
        case accept, decline, noPending, windowOnly, alreadyAnswered, clarify, multiple, waitingReminder
    }

    enum PendingInputRoute: Equatable {
        case remind, namedOtherAgent, statusQuery
    }

    static let waitingReminder = "这次批准还在等，请说批准或不批准。"
    static let namedAgentReminder = "刚才那次批准还在等。"

    static func confirmation(_ text: String, pendingRoute: PendingInputRoute?) -> String {
        guard pendingRoute == .namedOtherAgent else { return text }
        return text + " " + namedAgentReminder
    }

    static let accept = ["批准", "同意", "可以", "我批准", "我同意", "批准吧", "同意吧", "可以吧"]
    static let decline = ["不批准", "拒绝", "别运行", "不要运行", "不同意", "我拒绝", "我不同意"]
    static let everydayAccept = ["好", "好的", "好吧", "好呀", "好嘞", "行", "行吧", "行啊",
                                 "没问题", "嗯"]
    static let everydayDecline = ["不要", "不要了", "不行", "不用", "不用了", "算了", "别", "别了"]

    private static func spoken(_ text: String) -> String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
            .components(separatedBy: .whitespacesAndNewlines).joined()
    }

    static func decision(_ text: String) -> String? {
        let raw = text.trimmingCharacters(in: .whitespacesAndNewlines)
        // A question is not an explicit decision, even when it contains 批准.
        if raw.contains("？") || raw.contains("?") || raw.hasSuffix("吗") || raw.hasSuffix("呢") {
            return nil
        }
        let words = spoken(raw)
        if accept.contains(words) { return "accept" }
        if decline.contains(words) { return "decline" }
        return nil
    }

    /// Everyday yes/no such as 好的/行/不要 only matter while an approval waits.
    static func everyday(_ text: String) -> Bool {
        let words = spoken(text)
        return everydayAccept.contains(words) || everydayDecline.contains(words)
    }

    static func ambiguous(_ text: String) -> Bool {
        let compact = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .components(separatedBy: .whitespacesAndNewlines).joined()
        guard compact.count <= 14 else { return false }
        guard ["吗", "呢", "还是", "要不要", "该不该", "是否", "？", "?"].contains(where: compact.contains) else {
            return false
        }
        var rest = compact
        for word in ["要不要", "该不该", "是否", "还是", "别运行", "运行", "批准", "同意",
                     "拒绝", "可以", "吗", "呢", "？", "?"] {
            rest = rest.replacingOccurrences(of: word, with: "")
        }
        rest = rest.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
        return rest.count <= 3
    }

    static func answerable(_ kind: String?) -> Bool {
        kind == "command" || kind == "fileChange"
    }

    static func pendingInputRoute(waitingAgents: [String], explicitAgent: String?,
                                  hasNamedTask: Bool, fresh: Bool,
                                  statusQuery: Bool) -> PendingInputRoute? {
        guard !waitingAgents.isEmpty else { return nil }
        if !fresh, statusQuery { return .statusQuery }
        if !fresh, hasNamedTask, let explicitAgent,
           !waitingAgents.contains(explicitAgent) {
            return .namedOtherAgent
        }
        return .remind
    }

    /// Preserve approval meanings while keeping other pending speech out of Agents.
    /// Status queries and separately named other-Agent tasks pass to the caller.
    static func reply(_ text: String, waiting: Int, answerable: Int, answered: Bool,
                      pendingRoute: PendingInputRoute? = nil) -> Reply? {
        if ambiguous(text), waiting > 0 { return .clarify }
        if let decision = decision(text) {
            guard waiting > 0 else { return .noPending }
            guard answerable > 0 else { return .windowOnly }
            guard answerable == 1 else { return .multiple }
            guard !answered else { return .alreadyAnswered }
            return decision == "accept" ? .accept : .decline
        }
        guard waiting > 0 else { return nil }
        if everyday(text) {
            guard answerable > 0 else { return .windowOnly }
            return answered ? .alreadyAnswered : .clarify
        }
        if pendingRoute == .statusQuery { return nil }
        guard pendingRoute != .namedOtherAgent else { return nil }
        return .waitingReminder
    }
}

@MainActor enum RelayAnnounce {
    static let standbyFollowUpHint = "现在不能直接追问，要接着问请先开始通话。"

    /// Explicit failure text: never reduce a failed job to the bare word 失败.
    static func failure(_ job: JobRecord) -> String {
        let name = RelayJobs.display(job.agent)
        let reason = job.error.trimmingCharacters(in: .whitespacesAndNewlines)
        return "\(name) 这次没有完成。" + (reason.isEmpty ? "没有收到具体原因，请查看屏幕上的任务记录。" : reason)
    }

    /// In a call the user may answer by voice; standby only explains the window.
    static func approval(_ job: JobRecord, inCall: Bool = false) -> String {
        let name = RelayJobs.display(job.agent)
        let reason = (job.approvalReason ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let what: String
        switch job.approvalKind {
        case "command":
            let command = (job.approvalCommand ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            what = command.isEmpty ? "想运行一条命令" : "想运行命令：\(String(command.prefix(120)))"
        case "fileChange": what = "想修改文件"
        case "permissions": what = "想申请额外权限"
        default: what = reason.isEmpty ? "需要你确认一件事" : String(reason.prefix(120))
        }
        let next: String
        if ApprovalWindowRules.canAnswer(job.approvalKind) {
            next = inCall ? "你可以只说批准，或者不批准。" : "这时不能用嘴批准，请到窗口里处理。"
        } else {
            next = ApprovalWindowRules.guidance(for:job.approvalKind)
        }
        return "\(name) 在等你批准，它\(what)。我没有替你批准，也没有执行任何命令。" + next
    }

    static func approved(_ kind: String?) -> String {
        kind == "fileChange" ? "已批准，文件修改已交给 Codex。" : "已批准，命令已交给 Codex。"
    }
    static let declined = "已拒绝，不会执行。"
    static let noPendingApproval = "现在没有等待中的批准。"
    static let approvalWindowOnly = "这类请求不能用语音转接回答。当前没有此类请求的答复入口，请在支持该请求的 Codex 客户端中处理；没有相应界面时，等待超时会失败，不会自动批准。"
    static let approvalAlreadyAnswered = "这次批准已经回答过了，没有重复提交。"
    static let approvalMultiple = "现在有多个批准请求，请在窗口里分别处理。"
    static let approvalWriteFailed = "没有把批准交出去，请到窗口里处理。"
}

enum StandbyRules {
    /// Standby is for a launch without a call.  An explicit hangup stays silent
    /// until the next call (the existing backfill rule).
    static func canStop(active: Bool, speaking: Bool) -> Bool {
        !active && speaking
    }

    static func shouldMarkSpoken(spoken: Bool, userStopped: Bool) -> Bool {
        spoken && !userStopped
    }

    static func shouldPromptFollowUp(active: Bool, held: Bool, state: String,
                                     spoken: Bool, userStopped: Bool) -> Bool {
        !active && !held && (state == "done" || state == "failed") &&
            shouldMarkSpoken(spoken:spoken, userStopped:userStopped)
    }

    static func lastReadAfterAnnouncement(candidate: JobRecord?, previous: JobRecord?,
                                          spoken: Bool, userStopped: Bool) -> JobRecord? {
        guard shouldMarkSpoken(spoken:spoken, userStopped:userStopped),
              candidate?.state == "done" else { return previous }
        return candidate
    }

    static func shouldAnnounce(active: Bool, held: Bool, pending: Bool, speaking: Bool,
                               userStopped: Bool = false) -> Bool {
        !active && !held && !userStopped && pending && !speaking
    }

    static func summary(active: Bool, held: Bool, running: Int, pending: Bool,
                        userStopped: Bool = false) -> String {
        if active { return "通话中" }
        if held { return pending ? "已挂断 · 结果等重新通话后补播" : "已挂断 · 不后台播报" }
        if userStopped { return "已停止播报，重新开始通话后会补播一次" }
        if running > 0 { return "值守中 · \(running) 个任务在跑" }
        return pending ? "值守中 · 有结果待播" : "值守中"
    }
}

struct StandbyStopLatch {
    private(set) var isStopped = false

    mutating func markStopped() { isStopped = true }
    mutating func beginCall() { isStopped = false }
}

enum CallLanguage {
    private static let statusPhrases = ["进度","查进度","当前进度","做到哪了","做到哪儿了",
                                        "查到哪了","查到哪儿了","做完了吗","完成了吗","做完了没",
                                        "结果出来了吗","怎么样了","有什么结果","结果","说一下结果","再念一遍"]

    static func incomplete(_ text: String) -> Bool {
        let spoken = text.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
        if spoken.isEmpty { return true }
        // ASR may insert terminal punctuation during an ordinary thinking pause.
        let connectors = ["然后", "还有", "因为", "比如", "以及", "但是", "如果", "就是说", "这个", "那个",
                          "接下来", "要不", "顺便", "另外", "的话", "里面的", "里的", "的", "改成", "等一下", "等我想想"]
        let fillers = ["嗯", "呃", "那个", "就是", "我想", "帮我", "你帮我", "请帮我", "帮我把",
                       "让codex", "让claude", "让hermes", "接着刚才", "继续刚才", "补充刚才", "追问一下"]
        let compact = spoken.lowercased().components(separatedBy:.whitespacesAndNewlines).joined()
        if compact.withCString({ relay_complete_de_turn($0) }) != 0 { return false }
        return fillers.contains(compact) || connectors.contains { spoken.hasSuffix($0) }
    }

    static func control(_ text: String) -> String {
        text.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
    }

    static func followUp(_ text: String) -> Bool {
        let spoken = text.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
        return ["接着刚才", "继续刚才", "补充刚才", "追问一下"].contains { spoken.hasPrefix($0) }
    }

    static func routedAgent(explicit: String?, followUp: Bool,
                            lastReadAgent: String?) -> String? {
        explicit ?? (followUp ? lastReadAgent : nil)
    }

    static func hasNamedAgentTask(_ text: String, agent: String?) -> Bool {
        guard let agent else { return false }
        let aliases: [String]
        switch agent {
        case "codex": aliases = ["codex", "科德克斯"]
        case "claude": aliases = ["claude", "克劳德"]
        case "hermes": aliases = ["hermes", "赫尔墨斯", "爱马仕"]
        default: return false
        }
        let spoken = text.lowercased()
            .components(separatedBy:.whitespacesAndNewlines.union(.punctuationCharacters)).joined()
        let prefixes = ["帮我让", "请让", "让", "请", "叫", "交给", "发给", "用", "换", "转给", "调用", ""]
        for prefix in prefixes {
            for alias in aliases {
                let lead = prefix + alias
                guard spoken.hasPrefix(lead) else { continue }
                return spoken.dropFirst(lead.count).isEmpty == false
            }
        }
        return false
    }

    static func statusPhrase(_ text: String, includeAgentDirective: Bool = false) -> Bool {
        let norm = text.lowercased()
            .components(separatedBy:.whitespacesAndNewlines.union(.punctuationCharacters)).joined()
        let ordinary = norm.replacingOccurrences(
            of:"^(请问|问一下|问问)?(codex|claude|hermes|科德克斯|克劳德|赫尔墨斯)?(的)?",
            with:"", options:.regularExpression)
        if statusPhrases.contains(ordinary) { return true }
        guard includeAgentDirective else { return false }
        let directed = norm.replacingOccurrences(
            of:"^(请问|问一下|问问)?(帮我让|请让|让|叫|交给|发给|用|换|转给|调用)?(codex|claude|hermes|科德克斯|克劳德|赫尔墨斯)?(的)?",
            with:"", options:.regularExpression)
        return statusPhrases.contains(directed)
    }
}


// A recognizer result replaces the current segment; only a new recognizer
// starts a new segment. Neither event commits anything to an Agent.
struct CallDraft {
    private var prefix = ""
    private(set) var segment = ""
    var text: String {
        if prefix.isEmpty { return segment }
        if segment.isEmpty { return prefix }
        let left = prefix.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
        return left.isEmpty ? segment : left + "，" + segment
    }
    mutating func update(_ snapshot: String) { segment = snapshot }
    mutating func nextSegment() {
        prefix = text
        segment = ""
    }
}
