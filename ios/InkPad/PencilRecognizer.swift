import UIKit
import WebKit

/// Calls into the page. The page ignores these when it has no native path.
private func callPage(_ webView: WKWebView?, _ js: String) {
    webView?.evaluateJavaScript("window.inkpadNative && window.inkpadNative." + js, completionHandler: nil)
}

private func jsString(_ s: String) -> String {
    "'" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "'", with: "\\'") + "'"
}

/// Claims every Pencil touch that starts inside a page and sends its points to the page, once per frame.
/// A touch that starts anywhere else fails here at once and goes to WebKit as before. Fingers are not allowed.
final class PencilRecognizer: UIGestureRecognizer, UIGestureRecognizerDelegate {
    weak var webView: WKWebView?
    /// The page elements on screen, in the web view's coordinates (reported by the page).
    var pageRects: [CGRect] = []
    /// Controls that sit over pages (toolbar, audio bar, panels). A Pencil touch on one is left to WebKit so it clicks.
    var holes: [CGRect] = []

    private var touch: UITouch?
    private var pending: [[CGFloat]] = []
    private var link: CADisplayLink?

    override init(target: Any?, action: Selector?) {
        super.init(target: target, action: action)
        setUp()
    }

    convenience init() { self.init(target: nil, action: nil) }

    private func setUp() {
        allowedTouchTypes = [NSNumber(value: UITouch.TouchType.pencil.rawValue)]
        // The web view must never see a claimed touch, not even a touchstart that is cancelled later.
        delaysTouchesBegan = true
        cancelsTouchesInView = true
        delegate = self
    }

    func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { false }

    private func sample(_ t: UITouch) -> [CGFloat] {
        let p = t.location(in: webView)
        let max = t.maximumPossibleForce
        let force = max > 0 ? Swift.min(1, Swift.max(0, t.force / max)) : 0
        return [p.x, p.y, force]
    }

    private func points(_ list: [[CGFloat]]) -> String {
        "[" + list.map { "[\($0[0]),\($0[1]),\($0[2])]" }.joined(separator: ",") + "]"
    }

    private func flush() {
        guard !pending.isEmpty else { return }
        callPage(webView, "pen('move', \(points(pending)))")
        pending.removeAll()
    }

    private func finish(_ phase: String) {
        link?.invalidate()
        link = nil
        flush()
        callPage(webView, "pen('\(phase)', [])")
        callPage(webView, "log(\(jsString("native pencil " + (phase == "up" ? "ended" : "cancelled"))))")
        touch = nil
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
        guard touch == nil, let t = touches.first(where: { $0.type == .pencil }) else {
            for t in touches { ignore(t, for: event) }
            return
        }
        let first = sample(t)
        let at = CGPoint(x: first[0], y: first[1])
        guard webView != nil, pageRects.contains(where: { $0.contains(at) }), !holes.contains(where: { $0.contains(at) }) else {
            callPage(webView, "log(\(jsString("native pencil began outside a page or on a control, left to WebKit")))")
            state = .failed
            return
        }
        touch = t
        callPage(webView, "log(\(jsString("native pencil began claimed")))")
        callPage(webView, "pen('down', \(points([first])))")
        state = .began
        let l = CADisplayLink(target: self, selector: #selector(frame))
        l.add(to: .main, forMode: .common)
        link = l
    }

    @objc private func frame() { flush() }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let t = touch, touches.contains(t) else { return }
        // Every coalesced sample, so a fast stroke keeps its shape.
        for c in event.coalescedTouches(for: t) ?? [t] { pending.append(sample(c)) }
        state = .changed
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let t = touch, touches.contains(t) else { return }
        for c in event.coalescedTouches(for: t) ?? [t] { pending.append(sample(c)) }
        finish("up")
        state = .ended
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let t = touch, touches.contains(t) else { return }
        finish("cancel")
        state = .cancelled
    }

    override func reset() {
        super.reset()
        link?.invalidate()
        link = nil
        pending.removeAll()
        touch = nil
    }
}

/// Logs each finger touch to the page's debug log and does nothing else: it never recognizes, never cancels,
/// never delays, so WebKit scrolls and zooms as usual. Its log shows whether a finger was cancelled and how big it was.
final class FingerLogger: UIGestureRecognizer, UIGestureRecognizerDelegate {
    weak var webView: WKWebView?

    override init(target: Any?, action: Selector?) {
        super.init(target: target, action: action)
        allowedTouchTypes = [NSNumber(value: UITouch.TouchType.direct.rawValue)]
        cancelsTouchesInView = false
        delaysTouchesBegan = false
        delaysTouchesEnded = false
        delegate = self
    }

    convenience init() { self.init(target: nil, action: nil) }

    func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }

    private func log(_ what: String, _ touches: Set<UITouch>) {
        for t in touches {
            let p = t.location(in: webView)
            callPage(webView, "log(\(jsString(String(format: "native finger %@ r=%.1f x=%.0f y=%.0f", what, t.majorRadius, p.x, p.y))))")
        }
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
        super.touchesBegan(touches, with: event)
        log("began", touches)
    }
    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) {
        super.touchesEnded(touches, with: event)
        log("ended", touches)
    }
    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) {
        super.touchesCancelled(touches, with: event)
        log("cancelled", touches)
    }
    // Stays possible for the whole touch (never sets state), so it keeps receiving the touch's end or cancel.
}
