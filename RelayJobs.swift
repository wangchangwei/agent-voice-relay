import Foundation

struct JobRecord: Decodable {
    let id: String
    let agent: String
    let session: String
    let state: String
    let time: Double
    let answer: String
    let error: String
    var approvalID: String? = nil
    var approvalKind: String? = nil
    var approvalCommand: String? = nil
    var approvalReason: String? = nil
}

enum DeliveryRules {
    static func isPending(_ state: String) -> Bool {
        state == "done" || state == "failed" || state == "waiting"
    }

    /// A turn can be announced once for waiting and again for its terminal
    /// state.  Terminal keys stay equal to the job id, so records spoken by
    /// older versions are still treated as heard.
    static func eventKey(_ job: JobRecord) -> String {
        job.state == "waiting" ? job.id + ":waiting:" + (job.approvalID ?? "") : job.id
    }

    static func next(_ jobs: [JobRecord], heard: Set<String>) -> JobRecord? {
        jobs.first { isPending($0.state) && !heard.contains(eventKey($0)) }
    }
}

struct SpokenAnnouncement: Equatable {
    let state: String
    let eventKey: String
    let text: String
}

enum AnnouncementHistory {
    /// Match completed announcements to SpokenJobs event order. A turn's
    /// waiting and terminal records have different event keys.
    static func latest(spokenKeys: [String], log: String) -> SpokenAnnouncement? {
        var completed: [String:SpokenAnnouncement] = [:]
        for line in log.split(whereSeparator: \.isNewline) {
            let fields = line.split(separator: "\t", maxSplits: 4,
                                    omittingEmptySubsequences: false)
            guard fields.count == 5, fields[1] == "done" else { continue }
            let eventKey = String(fields[3])
            completed[eventKey] = SpokenAnnouncement(state:String(fields[2]),
                                                       eventKey:eventKey,
                                                       text:String(fields[4]))
        }
        for eventKey in spokenKeys.reversed() {
            if let announcement = completed[eventKey] { return announcement }
        }
        return nil
    }
}

@MainActor final class RelayJobs {
    private let dir=Bundle.main.bundleURL.deletingLastPathComponent()
    private let defaults=UserDefaults.standard
    static let demoRequested = CommandLine.arguments.contains("--offline-demo")
    static let demoAllowed = Bundle.main.bundleIdentifier?.hasSuffix(".beta") == true
    let offlineDemo = RelayJobs.demoRequested && RelayJobs.demoAllowed
    private func key(_ name: String) -> String { offlineDemo ? "OfflineDemo." + name : name }
    private var ids: [String] { get { defaults.stringArray(forKey:key("KnownJobs")) ?? [] } set { defaults.set(newValue,forKey:key("KnownJobs")) } }
    private var workers=[String:Process]()
    private var ended=[String:Double]()
    private var folder: String { offlineDemo ? "jobs-demo" : "jobs" }
    var focus: String? { get { defaults.string(forKey:key("FocusAgent")) } set { defaults.set(newValue,forKey:key("FocusAgent")) } }
    private var felt=[String:(agent:String, time:Double)]()
    static let names=["codex":"Codex","claude":"Claude","hermes":"Hermes"]
    static func display(_ agent:String)->String { names[agent] ?? agent }
    static func selectedAgent(_ phrase:String, defaultAgent:String?) -> String {
        if let explicit=named(phrase) { return explicit }
        if let defaultAgent, names[defaultAgent] != nil { return defaultAgent }
        return "codex"
    }
    static func named(_ phrase:String)->String? {
        let s=phrase.lowercased().trimmingCharacters(in:.whitespacesAndNewlines.union(.punctuationCharacters))
        for (agent,aliases) in [("codex",["codex","科德克斯"]),("claude",["claude","克劳德"]),("hermes",["hermes","赫尔墨斯","爱马仕"])] {
            for name in aliases {
                if ["","让","请","请让","叫","交给","发给","用","换","帮我让","转给","调用"].contains(where:{ s.hasPrefix($0+name) || (!$0.isEmpty && s.hasPrefix($0+" "+name)) }) {return agent}
            }
        }
        return nil
    }
    /// Jobs can be started outside a call (the whole point of standby), so
    /// discover valid records on disk instead of trusting only this app's list.
    private func discover() -> [String] {
        let path=dir.appendingPathComponent(folder).path
        let names=(try? FileManager.default.contentsOfDirectory(atPath:path)) ?? []
        var current=ids
        for name in names where name.hasSuffix(".json") && !name.hasPrefix(".") {
            let id=String(name.dropLast(5))
            if id.range(of:"^[A-Fa-f0-9-]{36}$",options:.regularExpression) != nil,
               !current.contains(id) { current.append(id) }
        }
        if current != ids { ids=current }
        return current
    }

    func records() -> [JobRecord] {
        let now=Date().timeIntervalSince1970
        return discover().compactMap { id in
            let file=dir.appendingPathComponent("\(folder)/\(id).json")
            if let data=try? Data(contentsOf:file), let rec=try? JSONDecoder().decode(JobRecord.self,from:data) {
                if rec.state == "running" || rec.state == "waiting" {
                    if let end=ended[id], now-end>5 {
                        return JobRecord(id:id,agent:rec.agent,session:rec.session,state:"failed",time:rec.time,answer:"",error:"本机转接进程已退出，没有收到完成事件。")
                    }
                    if now-rec.time>310 {
                        let reason=rec.state == "waiting"
                            ? "等待批准超时；没有自动批准，也没有执行命令。"
                            : "等待超时，未收到完成事件。"
                        return JobRecord(id:id,agent:rec.agent,session:rec.session,state:"failed",time:rec.time,answer:"",error:reason)
                    }
                }
                return rec
            }
            if let pending=felt[id] {
                return JobRecord(id:id,agent:pending.agent,session:"",state:(now-pending.time<12 ? "running":"failed"),time:pending.time,answer:"",error:"本机转接进程没有启动。")
            }
            return nil
        }.sorted {$0.time < $1.time}
    }
    func latest(_ agent:String)->JobRecord? { records().last {$0.agent==agent} }
    func pendingReport(in jobs: [JobRecord])->JobRecord? {
        let seen=Set(defaults.stringArray(forKey:key("SpokenJobs")) ?? [])
        return DeliveryRules.next(jobs, heard:seen)
    }
    func markSpoken(_ eventKey:String) {
        var seen=defaults.stringArray(forKey:key("SpokenJobs")) ?? []
        if !seen.contains(eventKey) { seen.append(eventKey); defaults.set(seen,forKey:key("SpokenJobs")) }
    }
    func lastSpokenAnnouncement() -> SpokenAnnouncement? {
        let spoken = defaults.stringArray(forKey:key("SpokenJobs")) ?? []
        let file = dir.appendingPathComponent("announce.log")
        guard let log = try? String(contentsOf:file, encoding:.utf8) else { return nil }
        return AnnouncementHistory.latest(spokenKeys:spoken, log:log)
    }
    /// Local-only evidence that a result was actually handed to the speaker.
    func logAnnouncement(_ eventKey:String, state:String, phase:String, text:String) {
        let stamp=ISO8601DateFormatter().string(from:Date())
        let line="\(stamp)\t\(phase)\t\(state)\t\(eventKey)\t\(text.replacingOccurrences(of:"\n",with:" "))\n"
        let file=dir.appendingPathComponent("announce.log")
        if !FileManager.default.fileExists(atPath:file.path) {
            FileManager.default.createFile(atPath:file.path,contents:nil)
        }
        guard let handle=try? FileHandle(forWritingTo:file) else { return }
        defer { try? handle.close() }
        _=try? handle.seekToEnd()
        try? handle.write(contentsOf:Data(line.utf8))
    }
    func launch(_ agent:String, _ speech:String, fresh:Bool, resuming session: String? = nil) throws {
        if latest(agent)?.state=="running" { throw NSError(domain:"Relay",code:1) }
        let prev=fresh ? "" : (session ?? records().last {$0.agent==agent && !$0.session.isEmpty}?.session ?? "")
        let id=UUID().uuidString
        let p=Process()
        let input=Pipe()
        p.executableURL=URL(fileURLWithPath:"/opt/homebrew/bin/python3")
        let brokerPath=dir.appendingPathComponent("broker.py").path
        p.arguments = [brokerPath] + (offlineDemo ? ["--offline-demo"] : []) + [id,agent,prev]
        p.standardInput=input
        p.standardOutput=FileHandle.nullDevice
        p.standardError=FileHandle.nullDevice
        try p.run()
        var current=ids
        current.append(id)
        ids=current
        felt[id]=(agent,Date().timeIntervalSince1970)
        focus=agent
        workers[id]=p
        p.terminationHandler = { [weak self] _ in Task { @MainActor [weak self] in
            self?.workers[id]=nil
            self?.ended[id]=Date().timeIntervalSince1970
        } }
        let brief="转接首版：在独立试验目录中工作，不访问私人文件，不修改文件、不推送、不部署。若目标项目未选中，说明需要用户指定。请直接完成以下用户请求中允许的部分。\n"
        try input.fileHandleForWriting.write(contentsOf:Data((brief+speech).utf8))
        try input.fileHandleForWriting.close()
    }

    /// Hand one explicit voice decision to the broker for this exact approval
    /// request id. The broker is the only process that writes the JSON-RPC
    /// response; the app never talks to the app-server directly.
    func answerApproval(jobID: String, approvalID: String, decision: String) throws {
        guard jobID.range(of:"^[A-Fa-f0-9-]{36}$", options:.regularExpression) != nil,
              approvalID.range(of:"^[A-Za-z0-9-]{1,64}$", options:.regularExpression) != nil,
              decision == "accept" || decision == "decline" else {
            throw NSError(domain:"Relay", code:2)
        }
        let fm=FileManager.default
        let root=dir.appendingPathComponent("approvals", isDirectory:true)
        try fm.createDirectory(at:root, withIntermediateDirectories:true,
                               attributes:[.posixPermissions:NSNumber(value:0o700)])
        try? fm.setAttributes([.posixPermissions:NSNumber(value:0o700)], ofItemAtPath:root.path)
        let folder=root.appendingPathComponent(jobID, isDirectory:true)
        try fm.createDirectory(at:folder, withIntermediateDirectories:true,
                               attributes:[.posixPermissions:NSNumber(value:0o700)])
        try? fm.setAttributes([.posixPermissions:NSNumber(value:0o700)], ofItemAtPath:folder.path)
        let data=try JSONSerialization.data(withJSONObject:["approvalID":approvalID,
                                                            "decision":decision])
        let path=folder.appendingPathComponent("decision.json")
        try data.write(to:path, options:.atomic)
        try? fm.setAttributes([.posixPermissions:NSNumber(value:0o600)], ofItemAtPath:path.path)
    }
}
