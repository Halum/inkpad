import SwiftUI
import WebKit

/// One full-screen web view that loads the Ink Pad page and carries the Pencil bridge (agent ADR 0030).
struct WebShell: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> WebViewController { WebViewController() }
    func updateUIViewController(_ controller: WebViewController, context: Context) {}
}

final class WebViewController: UIViewController, WKScriptMessageHandler, WKNavigationDelegate {
    private var webView: WKWebView!
    /// The only origin this web view may show and listen to (scheme, host, port of InkPadURL).
    private var origin: String?

    private static func origin(of url: URL?) -> String? {
        guard let url, let scheme = url.scheme, let host = url.host else { return nil }
        return "\(scheme)://\(host):\(url.port ?? (scheme == "https" ? 443 : 80))"
    }
    private let pencil = PencilRecognizer()
    private let fingers = FingerLogger()

    override func viewDidLoad() {
        super.viewDidLoad()
        let config = WKWebViewConfiguration()
        // The page turns its native path on when this handler exists (web/app.js).
        config.userContentController.add(self, name: "inkpad")
        webView = WKWebView(frame: view.bounds, configuration: config)
        webView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        // View coordinates must equal the page's visual viewport coordinates.
        webView.scrollView.contentInsetAdjustmentBehavior = .never
        #if DEBUG
        webView.isInspectable = true
        #endif
        webView.navigationDelegate = self
        view.addSubview(webView)

        pencil.webView = webView
        fingers.webView = webView
        webView.addGestureRecognizer(pencil)
        webView.addGestureRecognizer(fingers)

        let text = Bundle.main.object(forInfoDictionaryKey: "InkPadURL") as? String ?? ""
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
        guard let body = message.body as? [String: Any], body["type"] as? String == "pages",
              let list = body["rects"] as? [[String: Double]] else { return }
        func rects(_ list: [[String: Double]]) -> [CGRect] {
            list.compactMap { r in
                guard let x = r["x"], let y = r["y"], let w = r["w"], let h = r["h"] else { return nil }
                return CGRect(x: x, y: y, width: w, height: h)
            }
        }
        pencil.pageRects = rects(list)
        pencil.holes = rects(body["holes"] as? [[String: Double]] ?? [])
    }

    /// Only the configured origin may load: a link or redirect elsewhere is refused, not followed.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url
        let allowed = url?.absoluteString == "about:blank" || (origin != nil && Self.origin(of: url) == origin)
        decisionHandler(allowed || origin == nil ? .allow : .cancel)
    }
}
