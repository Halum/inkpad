import SwiftUI
import WebKit

/// One full-screen web view that loads the Ink Pad page and carries the Pencil bridge (agent ADR 0030).
struct WebShell: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> WebViewController { WebViewController() }
    func updateUIViewController(_ controller: WebViewController, context: Context) {}
}

final class WebViewController: UIViewController, WKScriptMessageHandler {
    private var webView: WKWebView!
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
        webView.isInspectable = true
        view.addSubview(webView)

        pencil.webView = webView
        fingers.webView = webView
        webView.addGestureRecognizer(pencil)
        webView.addGestureRecognizer(fingers)

        let text = Bundle.main.object(forInfoDictionaryKey: "InkPadURL") as? String ?? ""
        if let url = URL(string: text), url.host != nil {
            webView.load(URLRequest(url: url))
        } else {
            webView.loadHTMLString("<h1 style='font-family:sans-serif'>InkPadURL is not set (ios/Local.xcconfig)</h1>", baseURL: nil)
        }
    }

    /// {type: "pages", rects: [{x, y, w, h}]}: the page elements on screen, in this view's coordinates.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], body["type"] as? String == "pages",
              let list = body["rects"] as? [[String: Double]] else { return }
        pencil.pageRects = list.compactMap { r in
            guard let x = r["x"], let y = r["y"], let w = r["w"], let h = r["h"] else { return nil }
            return CGRect(x: x, y: y, width: w, height: h)
        }
    }
}
