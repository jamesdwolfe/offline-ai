import Cocoa
import WebKit
import Speech
import AVFoundation

final class AppDelegate: NSObject, NSApplicationDelegate, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandlerWithReply {
    private var window: NSWindow!
    private var webView: WKWebView!
    private var server: Process?
    private var output: Pipe?
    private var baseURL: URL?
    private var startupBuffer = ""
    private var startupFinished = false
    private var shuttingDown = false
    private var terminationSignal: DispatchSourceSignal?
    private let environment = ProcessInfo.processInfo.environment
    private var audioEngine: AVAudioEngine?
    private var speechRequest: SFSpeechAudioBufferRecognitionRequest?
    private var speechTask: SFSpeechRecognitionTask?
    private var speechRecognizer: SFSpeechRecognizer?
    private var dictating = false
    private var voiceStarting = false
    private var voiceID = UUID()
    private var voiceTimer: Timer?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Route process termination through normal app cleanup, including child runtimes.
        signal(SIGTERM, SIG_IGN)
        let termination = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        termination.setEventHandler { NSApp.terminate(nil) }
        termination.resume()
        terminationSignal = termination
        NSApp.setActivationPolicy(.regular)
        installMenu()
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 850),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Offline AI"
        window.minSize = NSSize(width: 430, height: 570)
        window.appearance = NSAppearance(named: .aqua)
        window.center()
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = environment["OFFLINE_AI_DATA_DIR"] == nil ? .default() : .nonPersistent()
        configuration.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "offlineAI")
        webView = WKWebView(frame: .zero, configuration: configuration)
        webView.uiDelegate = self
        webView.navigationDelegate = self
        window.contentView = webView
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        startServer()
    }

    private func installMenu() {
        let main = NSMenu()
        let application = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit Offline AI", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        application.submenu = appMenu
        main.addItem(application)
        let edit = NSMenuItem()
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        edit.submenu = editMenu
        main.addItem(edit)
        NSApp.mainMenu = main
    }

    private func startServer() {
        let backend = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/OfflineAIServer.app/Contents/MacOS/offline-ai-server")
        guard FileManager.default.isExecutableFile(atPath: backend.path) else {
            showError("The packaged backend is missing. Rebuild with build_macos.sh or reinstall Offline AI.")
            return
        }
        let port = environment["OFFLINE_AI_PORT"] ?? "8765"
        guard let portNumber = Int(port), (0...65535).contains(portNumber) else {
            showError("OFFLINE_AI_PORT must be between 0 and 65535.")
            return
        }
        let process = Process()
        let pipe = Pipe()
        process.executableURL = backend
        var arguments = ["--port", port, "--load-model"]
        if let dataDirectory = environment["OFFLINE_AI_DATA_DIR"] {
            arguments += ["--data-dir", dataDirectory]
        }
        process.arguments = arguments
        process.currentDirectoryURL = Bundle.main.resourceURL
        process.environment = environment.filter {
            !$0.key.hasPrefix("PYTHON") && !$0.key.hasPrefix("_PYI") &&
            !["DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH", "LD_LIBRARY_PATH"].contains($0.key)
        }
        process.standardOutput = pipe
        process.standardError = pipe
        output = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.startupBuffer += text
                if !self.startupFinished,
                   let line = self.startupBuffer.components(separatedBy: "\n").first(where: { $0.hasPrefix("Offline AI: http://") }),
                   let url = URL(string: String(line.dropFirst("Offline AI: ".count))) {
                    self.startupFinished = true
                    self.baseURL = url
                    self.webView.load(URLRequest(url: url))
                }
                self.startupBuffer = String(self.startupBuffer.suffix(16000))
            }
        }
        process.terminationHandler = { [weak self] process in
            DispatchQueue.main.async {
                guard let self = self, !self.shuttingDown else { return }
                guard !self.startupFinished else {
                    self.showError("The local backend stopped. Quit and reopen the app.\n\n" + self.startupBuffer)
                    return
                }
                guard self.environment["OFFLINE_AI_DATA_DIR"] == nil, portNumber > 0 else {
                    self.showError(self.startupBuffer)
                    return
                }
                // A command-line instance may already be running on the usual port.
                let url = URL(string: "http://127.0.0.1:\(portNumber)/api/bootstrap")!
                URLSession.shared.dataTask(with: url) { data, _, _ in
                    let object = data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
                    DispatchQueue.main.async {
                        if object?["app"] as? String == "offline-ai" {
                            self.startupFinished = true
                            self.baseURL = URL(string: "http://127.0.0.1:\(portNumber)")!
                            self.webView.load(URLRequest(url: self.baseURL!))
                        } else {
                            self.showError(self.startupBuffer.isEmpty ? "Could not start the packaged backend. Reinstall the app." : self.startupBuffer)
                        }
                    }
                }.resume()
            }
        }
        server = process
        do { try process.run() }
        catch { showError("Could not start the local app: \(error.localizedDescription)") }
    }

    private func showError(_ message: String) {
        let alert = NSAlert()
        alert.messageText = "Offline AI could not start"
        alert.informativeText = message
        alert.runModal()
    }

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.frameInfo.isMainFrame,
              let url = message.frameInfo.request.url,
              url.scheme == "http", url.host == "127.0.0.1", url.port == baseURL?.port,
              let body = message.body as? [String: Any], let action = body["action"] as? String else {
            replyHandler(nil, "This action is available only in the local app.")
            return
        }
        if action == "choose_file" || action == "choose_folder" {
            let panel = NSOpenPanel()
            panel.canChooseDirectories = action == "choose_folder"
            panel.canChooseFiles = action == "choose_file"
            panel.allowsMultipleSelection = false
            panel.beginSheetModal(for: window) { result in
                replyHandler(result == .OK ? panel.url?.path ?? "" : "", nil)
            }
        } else if action == "voice_start" {
            startDictation(replyHandler)
        } else if action == "voice_stop" {
            stopDictation()
            replyHandler(true, nil)
        } else {
            replyHandler(nil, "Unknown native action.")
        }
    }

    private func voiceEvent(_ values: [String: Any]) {
        guard !shuttingDown, let data = try? JSONSerialization.data(withJSONObject: values),
              let encoded = String(data: data, encoding: .utf8) else { return }
        webView.evaluateJavaScript("window.dispatchEvent(new CustomEvent('offline-ai-voice', {detail: \(encoded)}))", completionHandler: nil)
    }

    private func startDictation(_ reply: @escaping (Any?, String?) -> Void) {
        guard !dictating && !voiceStarting else {
            reply(nil, "Dictation is already active.")
            return
        }
        guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US")),
              recognizer.supportsOnDeviceRecognition else {
            reply(nil, "On-device English speech recognition is unavailable. Install the language in macOS settings, or use browser dictation with whisper.cpp.")
            return
        }
        voiceStarting = true
        speechRecognizer = recognizer
        SFSpeechRecognizer.requestAuthorization { [weak self] permission in
            DispatchQueue.main.async {
                guard let self = self else { return }
                guard permission == .authorized else {
                    self.voiceStarting = false
                    reply(nil, "Allow Speech Recognition for Offline AI in macOS Privacy & Security.")
                    return
                }
                AVCaptureDevice.requestAccess(for: .audio) { allowed in
                    DispatchQueue.main.async {
                        self.voiceStarting = false
                        guard allowed, !self.shuttingDown else {
                            reply(nil, "Allow Microphone access for Offline AI in macOS Privacy & Security.")
                            return
                        }
                        self.beginAudioRecognition(recognizer, reply)
                    }
                }
            }
        }
    }

    private func beginAudioRecognition(_ recognizer: SFSpeechRecognizer, _ reply: @escaping (Any?, String?) -> Void) {
        let engine = AVAudioEngine()
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0 && format.channelCount > 0 else {
            reply(nil, "No microphone input is available.")
            return
        }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.taskHint = .dictation
        voiceID = UUID()
        let session = voiceID
        speechRequest = request
        audioEngine = engine
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in request.append(buffer) }
        dictating = true
        speechTask = recognizer.recognitionTask(with: request) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self = self, self.voiceID == session else { return }
                if let result = result {
                    self.voiceEvent(["text": result.bestTranscription.formattedString, "done": result.isFinal])
                    if result.isFinal { self.stopDictation() }
                } else if let error = error, self.dictating {
                    self.voiceEvent(["error": error.localizedDescription, "done": true])
                    self.stopDictation()
                }
            }
        }
        do {
            engine.prepare()
            try engine.start()
            voiceTimer = Timer.scheduledTimer(withTimeInterval: 120, repeats: false) { [weak self] _ in self?.stopDictation() }
            reply(true, nil)
        } catch {
            stopDictation()
            reply(nil, error.localizedDescription)
        }
    }

    private func stopDictation() {
        dictating = false
        voiceTimer?.invalidate()
        voiceTimer = nil
        if let engine = audioEngine {
            engine.stop()
            engine.inputNode.removeTap(onBus: 0)
        }
        audioEngine = nil
        speechRequest?.endAudio()
        speechRequest = nil
        speechTask?.finish()
        speechTask = nil
        voiceEvent(["done": true])
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "Continue")
        alert.addButton(withTitle: "Cancel")
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if url.scheme == "http", url.host == "127.0.0.1", url.port == baseURL?.port {
            decisionHandler(action.shouldPerformDownload ? .download : .allow)
        } else if url.scheme == "blob" {
            decisionHandler(.download)
        } else {
            if action.navigationType == .linkActivated, ["https", "http"].contains(url.scheme ?? "") {
                NSWorkspace.shared.open(url)
            }
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        shuttingDown = true
        stopDictation()
        output?.fileHandleForReading.readabilityHandler = nil
        if let process = server, process.isRunning {
            process.terminate()
            process.waitUntilExit()
        }
    }
}

extension AppDelegate: WKDownloadDelegate {
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.begin { result in completionHandler(result == .OK ? panel.url : nil) }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
