import AppKit

@MainActor final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: StatusItemController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        Conversation.shared.startStandby()
        statusItem = StatusItemController(call: Conversation.shared)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        // Closing the window leaves the menu-bar standby running.
        false
    }
}

@MainActor final class StatusItemController: NSObject, NSMenuDelegate {
    private let call: Conversation
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private let menu = NSMenu()
    private let statusLine = NSMenuItem(title:"后台值守", action:nil, keyEquivalent:"")
    private let startItem = NSMenuItem(title:"开始通话", action:nil, keyEquivalent:"")
    private let endItem = NSMenuItem(title:"结束通话", action:nil, keyEquivalent:"")
    private let stopItem = NSMenuItem(title:"停止播报", action:nil, keyEquivalent:"")
    private let resumeItem = NSMenuItem(title:"恢复后台播报", action:nil, keyEquivalent:"")
    private var timer: Timer?

    init(call: Conversation) {
        self.call = call
        super.init()
        menu.addItem(statusLine)
        menu.addItem(.separator())
        startItem.action = #selector(startCall)
        endItem.action = #selector(endCall)
        stopItem.action = #selector(stopAnnouncement)
        resumeItem.action = #selector(resumeAnnouncements)
        menu.addItem(startItem)
        menu.addItem(endItem)
        menu.addItem(stopItem)
        menu.addItem(resumeItem)
        menu.addItem(.separator())
        let openItem = NSMenuItem(title:"打开窗口", action:#selector(openWindow), keyEquivalent:"o")
        let quitItem = NSMenuItem(title:"退出", action:#selector(quit), keyEquivalent:"q")
        menu.addItem(openItem)
        menu.addItem(quitItem)
        for entry in menu.items { entry.target = self }
        menu.delegate = self
        item.menu = menu
        if let button = item.button {
            button.image = NSImage(systemSymbolName:"waveform.circle", accessibilityDescription:"Agent 语音值守")
            button.image?.isTemplate = true
            button.toolTip = "Agent 语音转接 · 后台值守"
        }
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval:1.5, repeats:true) { [weak self] _ in
            Task { @MainActor [weak self] in self?.refresh() }
        }
    }

    func menuWillOpen(_ menu: NSMenu) { refresh() }

    private func refresh() {
        let summary = call.standbySummary
        statusLine.title = summary
        startItem.isEnabled = !call.active
        endItem.isEnabled = call.active
        stopItem.isEnabled = call.canStopStandbyAnnouncement
        resumeItem.isHidden = !call.standbyHeld
        item.button?.title = call.active ? " 通话中" : (call.standbyHeld ? " 静音" : "")
        item.button?.setAccessibilityLabel("Agent 语音转接：" + summary)
    }

    @objc private func startCall() { call.start() }
    @objc private func endCall() { call.stop() }
    @objc private func stopAnnouncement() { call.stopStandbyAnnouncement() }
    @objc private func resumeAnnouncements() { call.resumeStandbyAnnouncements() }

    @objc private func openWindow() {
        NSApp.activate(ignoringOtherApps:true)
        if let window = NSApp.windows.first(where:{ $0.canBecomeKey }) {
            window.makeKeyAndOrderFront(nil)
        }
    }

    @objc private func quit() { NSApp.terminate(nil) }
}
