import UIKit
import WebKit

/// Calls into the page. The page ignores these when it has no native path.
private func callPage(_ webView: WKWebView?, _ js: String) {
    webView?.evaluateJavaScript("window.inkpadNative && window.inkpadNative." + js, completionHandler: nil)
}

private func jsString(_ s: String) -> String {
    "'" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "'", with: "\\'") + "'"
}

/// Follows every Pencil touch that starts inside a page and sends its points to the page, once per frame. It only
/// observes: it never recognizes, cancels or delays anything, so it receives the touch's end and cancel whatever WebKit
/// or the system does (a recognizer that tried to win the touch was reset without a word, and the page never heard of
/// the end). WebKit still gets the Pencil too; the page ignores WebKit's own pen events while this bridge is on.
/// A touch that starts outside a page, or on a control over a page, is not followed. Fingers are not allowed.
final class PencilRecognizer: UIGestureRecognizer, UIGestureRecognizerDelegate {
    weak var webView: WKWebView?
    /// The page elements on screen, in the web view's coordinates (reported by the page).
    var pageRects: [CGRect] = []
    /// Controls that sit over pages (toolbar, audio bar, panels). A Pencil touch on one is left to WebKit so it clicks.
    var holes: [CGRect] = []

    private var touch: UITouch?
    private var pending: [[CGFloat]] = []
    private var link: CADisplayLink?
    private var lastSend = CACurrentMediaTime()
    private var observer: NSObjectProtocol?

    override init(target: Any?, action: Selector?) {
        super.init(target: target, action: action)
        allowedTouchTypes = [NSNumber(value: UITouch.TouchType.pencil.rawValue)]
        cancelsTouchesInView = false
        delaysTouchesBegan = false
        delaysTouchesEnded = false
        delegate = self
        // Every native down must end in exactly one up or cancel, also when the app leaves the screen mid-stroke.
        observer = NotificationCenter.default.addObserver(forName: UIApplication.willResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
            self?.end("cancel", "native pencil cancelled: app resigned active")
        }
    }

    convenience init() { self.init(target: nil, action: nil) }

    deinit { if let observer { NotificationCenter.default.removeObserver(observer) } }

    func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }

    private func sample(_ t: UITouch) -> [CGFloat] {
        let p = t.location(in: webView)
        let max = t.maximumPossibleForce
        let force = max > 0 ? Swift.min(1, Swift.max(0, t.force / max)) : 0
        return [p.x, p.y, force]
    }

    private func points(_ list: [[CGFloat]]) -> String {
        "[" + list.map { "[\($0[0]),\($0[1]),\($0[2])]" }.joined(separator: ",") + "]"
    }

    /// Once per frame: the new points, or every 0.25 s an empty move so the page knows the Pencil is still down.
    private func flush() {
        let now = CACurrentMediaTime()
        if !pending.isEmpty {
            callPage(webView, "pen('move', \(points(pending)))")
            pending.removeAll()
            lastSend = now
        } else if now - lastSend > 0.25 {
            callPage(webView, "pen('move', [])")
            lastSend = now
        }
    }

    /// The one end of a followed touch: the last points, then up or cancel, then the log line.
    private func end(_ phase: String, _ message: String) {
        guard touch != nil else { return }
        touch = nil
        link?.invalidate()
        link = nil
        flush()
        callPage(webView, "pen('\(phase)', [])")
        callPage(webView, "log(\(jsString(message)))")
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let t = touches.first(where: { $0.type == .pencil }) else { return }
        end("cancel", "native pencil cancelled: a new touch began before the old one ended")
        let first = sample(t)
        let at = CGPoint(x: first[0], y: first[1])
        guard webView != nil, pageRects.contains(where: { $0.contains(at) }), !holes.contains(where: { $0.contains(at) }) else {
            callPage(webView, "log(\(jsString("native pencil began outside a page or on a control, not followed")))")
            return
        }
        touch = t
        callPage(webView, "log(\(jsString("native pencil began followed")))")
        callPage(webView, "pen('down', \(points([first])))")
        lastSend = CACurrentMediaTime()
        let l = CADisplayLink(target: self, selector: #selector(frame))
        l.add(to: .main, forMode: .common)
        link = l
    }

    @objc private func frame() { flush() }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let t = touch, touches.contains(t) else { return }
        // Every coalesced sample, so a fast stroke keeps its shape.
        for c in event.coalescedTouches(for: t) ?? [t] { pending.append(sample(c)) }
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let t = touch, touches.contains(t) else { return }
        for c in event.coalescedTouches(for: t) ?? [t] { pending.append(sample(c)) }
        end("up", "native pencil ended")
    }

    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) {
        guard let t = touch, touches.contains(t) else { return }
        end("cancel", "native pencil cancelled by the system")
    }

    /// UIKit resets a recognizer that stays possible once its touches are gone; a touch still held here lost its end.
    override func reset() {
        super.reset()
        end("cancel", "native pencil cancelled: reset without an end")
        pending.removeAll()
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
