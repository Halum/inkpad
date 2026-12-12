import SwiftUI
import WebKit

/// One full-screen web view that loads the Ink Pad page and carries the Pencil bridge (agent ADR 0030).
struct WebShell: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> WebViewController { WebViewController() }
    func updateUIViewController(_ controller: WebViewController, context: Context) {}
}

final class WebViewController: UIViewController, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate {
    private var webView: WKWebView!
    /// The only origin this web view may show and listen to (scheme, host, port of InkPadURL).
    private var origin: String?

    private static func origin(of url: URL?) -> String? {
        guard let url, let scheme = url.scheme, let host = url.host else { return nil }
        return "\(scheme)://\(host):\(url.port ?? (scheme == "https" ? 443 : 80))"
    }
    private let pencil = PencilRecognizer()

    override func viewDidLoad() {
        super.viewDidLoad()
        let config = WKWebViewConfiguration()
        #if DEBUG
        // UI tests start with empty storage so no setting leaks between tests (-InkPadFreshStorage YES).
        if UserDefaults.standard.bool(forKey: "InkPadFreshStorage") { config.websiteDataStore = .nonPersistent() }
        #endif
        // The page turns its native path on when this handler exists (web/app.js).
        config.userContentController.add(self, name: "inkpad")
        // No zoom of any kind in the shell (issue 81: a resting palm pinch-zoomed the page): a locked viewport stops pinch,
        // double-tap and field-focus zoom. WKWebView honours user-scalable=no while ignoresViewportScaleLimits is false.
        config.ignoresViewportScaleLimits = false
        config.userContentController.addUserScript(WKUserScript(source: """
            const m = document.querySelector('meta[name=viewport]');
            if (m) m.content += ', maximum-scale=1, user-scalable=no';
            """, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        webView = WKWebView(frame: view.bounds, configuration: config)
        webView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        // View coordinates must equal the page's visual viewport coordinates.
        webView.scrollView.contentInsetAdjustmentBehavior = .never
        #if DEBUG
        webView.isInspectable = true
        #endif
        webView.navigationDelegate = self
        webView.uiDelegate = self
        view.addSubview(webView)

        pencil.webView = webView
        #if DEBUG
        pencil.followsFingers = UserDefaults.standard.bool(forKey: "InkPadBridgeFollowsFingers")
        #endif
        // On the controller's view, not the web view: WebKit's deferring recognizers fail every recognizer installed on or under
        // the web view as soon as the page answers a touch, so a stroke ended a few frames in with no end (issue 69).
        view.addGestureRecognizer(pencil)
        #if DEBUG
        // Debug builds only (the page drops native lines while Debug is off): when WebKit's own pan starts and ends.
        webView.scrollView.panGestureRecognizer.addTarget(self, action: #selector(panChanged))
        #endif

        var text = Bundle.main.object(forInfoDictionaryKey: "InkPadURL") as? String ?? ""
        #if DEBUG
        // The UI tests start the app on a scratch server: -InkPadURL <url> beats the built-in address (debug builds only).
        if let override = UserDefaults.standard.string(forKey: "InkPadURL") { text = override }
        #endif
        if let url = URL(string: text), url.host != nil {
            origin = Self.origin(of: url)
            webView.load(URLRequest(url: url))
        } else {
            webView.loadHTMLString("<h1 style='font-family:sans-serif'>InkPadURL is not set (ios/Local.xcconfig)</h1>", baseURL: nil)
        }
    }

    /// {type: "pages", rects: [{x, y, w, h}]}: the page elements on screen, in this view's coordinates.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        let sender = message.frameInfo.securityOrigin
        let senderOrigin = "\(sender.protocol)://\(sender.host):\(sender.port != 0 ? sender.port : (sender.protocol == "https" ? 443 : 80))"
        guard message.frameInfo.isMainFrame, senderOrigin == origin else { return }
        guard let body = message.body as? [String: Any] else { return }
        if body["type"] as? String == "probe" { probe(); return }
        guard body["type"] as? String == "pages", let list = body["rects"] as? [[String: Double]] else { return }
        func rects(_ list: [[String: Double]]) -> [CGRect] {
            list.compactMap { r in
                guard let x = r["x"], let y = r["y"], let w = r["w"], let h = r["h"] else { return nil }
                return CGRect(x: x, y: y, width: w, height: h)
            }
        }
        pencil.pageRects = rects(list)
    }

    // Issue 69: finger scroll died now and then in the shell. The page asks for this probe while Debug is on, when a finger
    // has moved 30 px on a page; the line shows whether the web view's pan started and which recognizer holds the touch.
    private static func name(_ s: UIGestureRecognizer.State) -> String {
        switch s {
        case .possible: return "possible"
        case .began: return "began"
        case .changed: return "changed"
        case .ended: return "ended"
        case .cancelled: return "cancelled"
        case .failed: return "failed"
        @unknown default: return "unknown"
        }
    }

    private func probe() {
        let scroll = webView.scrollView
        let pan = scroll.panGestureRecognizer
        var busy: [String] = []
        func walk(_ v: UIView) {
            for g in v.gestureRecognizers ?? [] where g.state != .possible || !g.isEnabled {
                busy.append("\(type(of: g)):\(Self.name(g.state))\(g.isEnabled ? "" : ",disabled")")
            }
            v.subviews.forEach(walk)
        }
        walk(webView)
        let line = "native probe: pan=\(Self.name(pan.state))\(pan.isEnabled ? "" : ",disabled") scrollEnabled=\(scroll.isScrollEnabled) "
            + "pencil=\(Self.name(pencil.state))\(pencil.following ? ",following" : "") others=[\(busy.joined(separator: " "))]"
        callPage(webView, "log(\(jsString(line)))")
    }

    @objc private func panChanged(_ pan: UIPanGestureRecognizer) {
        if pan.state == .began || pan.state == .ended || pan.state == .cancelled {
            callPage(webView, "log(\(jsString("native pan \(Self.name(pan.state))")))")
        }
    }

    // The page asks with alert(), confirm() and prompt() (delete a page or sheet, rename, new folder). WKWebView shows
    // nothing and answers no unless the app does, so those features would silently fail in the shell.
    private func present(_ alert: UIAlertController) {
        var top: UIViewController = self
        while let next = top.presentedViewController { top = next }
        top.present(alert, animated: true)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
        present(alert)
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
        alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(false) })
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
        present(alert)
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = UIAlertController(title: nil, message: prompt, preferredStyle: .alert)
        alert.addTextField { $0.text = defaultText }
        alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in completionHandler(nil) })
        alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(alert.textFields?.first?.text) })
        present(alert)
    }

    // The recorder (#118): grant the microphone to the app's own origin, so only iOS asks (once per install, from the
    // usage description) and WebKit adds no second question; any other origin or a camera request is refused.
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        let asker = "\(origin.protocol)://\(origin.host):\(origin.port != 0 ? origin.port : (origin.protocol == "https" ? 443 : 80))"
        decisionHandler(type == .microphone && asker == self.origin ? .grant : .deny)
    }

    /// Only the configured origin may load: a link or redirect elsewhere is refused, not followed.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        let allowed = url?.absoluteString == "about:blank" || (origin != nil && Self.origin(of: url) == origin)
        decisionHandler(allowed || origin == nil ? .allow : .cancel)
    }
}
