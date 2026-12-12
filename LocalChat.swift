import Foundation
import FoundationModels

@MainActor final class ChatBackend {
    private let model = Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent("models/qwen2.5-1.5b-instruct-q4_k_m.gguf")
    private var engine: Process?
    private var apiKey = ""
    private var port = 0
    private let session: URLSession
    init() {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.connectionProxyDictionary = [:]
        cfg.httpShouldSetCookies = false
        cfg.urlCache = nil
        session = URLSession(configuration:cfg)
    }
    var qwenReady: Bool { FileManager.default.fileExists(atPath:model.path) && FileManager.default.isExecutableFile(atPath:"/opt/homebrew/bin/llama-server") }
    var available: Bool { SystemLanguageModel.default.isAvailable || qwenReady }
    var status: String {
        if SystemLanguageModel.default.isAvailable { return "本机聊天模型：Apple Intelligence" }
        if qwenReady { return "本机聊天模型：Qwen 1.5B" }
        return "本机聊天模型未就绪；仍可查磁盘"
    }
    func stop() {
        if let engine, engine.isRunning { engine.terminate() }
        engine = nil
    }
    private func request(_ path: String, timeout: TimeInterval) -> URLRequest {
        var req = URLRequest(url:URL(string:"http://127.0.0.1:\(port)\(path)")!,timeoutInterval:timeout)
        req.setValue("Bearer "+apiKey,forHTTPHeaderField:"Authorization")
        return req
    }
    private func startServer() async throws {
        if let engine, engine.isRunning { return }
        guard qwenReady else { throw URLError(.fileDoesNotExist) }
        let p=Process()
        port=Int.random(in:39100...55000)
        apiKey=UUID().uuidString
        p.executableURL=URL(fileURLWithPath:"/opt/homebrew/bin/llama-server")
        p.arguments=["-m",model.path,"--host","127.0.0.1","--port",String(port),"--api-key",apiKey,"-c","3072","-np","1","--no-webui","--no-mmap"]
        p.environment=["PATH":"/opt/homebrew/bin:/usr/bin:/bin","HOME":NSHomeDirectory()]
        p.standardOutput=FileHandle.nullDevice
        p.standardError=FileHandle.nullDevice
        try p.run()
        engine=p
        do {
            for _ in 0..<120 {
                try Task.checkCancellation()
                guard p.isRunning, engine === p else { throw URLError(.cannotConnectToHost) }
                if let (_, res) = try? await session.data(for:request("/health",timeout:1.5)),
                   (res as? HTTPURLResponse)?.statusCode == 200 { return }
                try await Task.sleep(for:.milliseconds(250))
            }
            throw URLError(.timedOut)
        } catch {
            if engine === p { self.stop() }
            throw error
        }
    }
    func reply(turns: [(String,String)], input: String, instruction: String = prompt) async throws -> String {
        if SystemLanguageModel.default.isAvailable {
            let s = LanguageModelSession(instructions:instruction)
            return try await s.respond(to:transcriptPrompt(turns:turns,next:input)).content
        }
        try await startServer()
        var messages=[["role":"system","content":instruction]]
        for (user, assistant) in turns.suffix(8) {
            messages.append(["role":"user","content":String(user.prefix(180))])
            messages.append(["role":"assistant","content":String(assistant.prefix(220))])
        }
        messages.append(["role":"user","content":String(input.prefix(600))])
        var req=request("/v1/chat/completions",timeout:35)
        req.httpMethod="POST"
        req.setValue("application/json",forHTTPHeaderField:"Content-Type")
        req.httpBody=try JSONSerialization.data(withJSONObject:["messages":messages,"max_tokens":128,"temperature":0.4,"stream":false])
        let (data,res)=try await session.data(for:req)
        guard (res as? HTTPURLResponse)?.statusCode == 200,
              let doc=try JSONSerialization.jsonObject(with:data) as? [String:Any],
              let choices=doc["choices"] as? [[String:Any]],
              let message=choices.first?["message"] as? [String:Any],
              let content=message["content"] as? String, !content.isEmpty
        else { throw URLError(.badServerResponse) }
        return content
    }
}
