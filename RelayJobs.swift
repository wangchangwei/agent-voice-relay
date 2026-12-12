import Foundation

struct JobRecord: Decodable {
    let id: String
    let agent: String
    let session: String
    let state: String
    let time: Double
    let answer: String
    let error: String
}

enum DeliveryRules {
    static func canSpeak(callActive: Bool, partial: String, quietSeconds: Double) -> Bool {
        callActive && partial.isEmpty && quietSeconds >= 0.9
    }
    static func next(_ jobs: [JobRecord], heard: Set<String>) -> JobRecord? {
        jobs.first { $0.state != "running" && !heard.contains($0.id) }
    }
}
@MainActor final class RelayJobs {
    private let dir=Bundle.main.bundleURL.deletingLastPathComponent()
    private let defaults=UserDefaults.standard
    private var ids: [String] { get { defaults.stringArray(forKey:"KnownJobs") ?? [] } set { defaults.set(newValue,forKey:"KnownJobs") } }
    private var workers=[String:Process]()
    var focus: String? { get { defaults.string(forKey:"FocusAgent") } set { defaults.set(newValue,forKey:"FocusAgent") } }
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
    func records() -> [JobRecord] {
        let now=Date().timeIntervalSince1970
        return ids.compactMap { id in
            let file=dir.appendingPathComponent("jobs/\(id).json")
            if let data=try? Data(contentsOf:file), let rec=try? JSONDecoder().decode(JobRecord.self,from:data) {
                if rec.state == "running" && now-rec.time>310 {
                    return JobRecord(id:id,agent:rec.agent,session:rec.session,state:"failed",time:rec.time,answer:"",error:"等待超时，未收到完成事件。")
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
    func pendingReport()->JobRecord? {
        let seen=Set(defaults.stringArray(forKey:"SpokenJobs") ?? [])
        return DeliveryRules.next(records(), heard:seen)
    }
    func markSpoken(_ id:String) {
        var seen=defaults.stringArray(forKey:"SpokenJobs") ?? []
        if !seen.contains(id) { seen.append(id); defaults.set(seen,forKey:"SpokenJobs") }
    }
    func launch(_ agent:String, _ speech:String, fresh:Bool) throws {
        if latest(agent)?.state=="running" { throw NSError(domain:"Relay",code:1) }
        let prev=fresh ? "" : (records().last {$0.agent==agent && !$0.session.isEmpty}?.session ?? "")
        let id=UUID().uuidString
        let p=Process()
        let input=Pipe()
        p.executableURL=URL(fileURLWithPath:"/opt/homebrew/bin/python3")
        p.arguments=[dir.appendingPathComponent("broker.py").path,id,agent,prev]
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
        p.terminationHandler = { [weak self] _ in Task { @MainActor [weak self] in self?.workers[id]=nil } }
        let brief="转接首版：在独立试验目录中工作，不访问私人文件，不修改文件、不推送、不部署。若目标项目未选中，说明需要用户指定。请直接完成以下用户请求中允许的部分。\n"
        try input.fileHandleForWriting.write(contentsOf:Data((brief+speech).utf8))
        try input.fileHandleForWriting.close()
    }
}
