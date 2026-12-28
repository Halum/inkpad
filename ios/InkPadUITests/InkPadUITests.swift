import XCTest

/// The shell's test matrix (docs/ios-shell.md): every finger and tap feature of the web app, inside the app,
/// against a scratch server (ios/sim-test.sh starts it and passes its address). Pencil strokes cannot be simulated
/// here; tests/e2e/test_native_bridge.py covers them.
final class InkPadUITests: XCTestCase {
    let server = ProcessInfo.processInfo.environment["INKPAD_SERVER"] ?? "http://127.0.0.1:18000"
    let audioSheet = ProcessInfo.processInfo.environment["INKPAD_AUDIO_SHEET"] ?? ""
    /// The scratch server's admin space folder (ios/sim-test.sh puts recorder b00000000001 on the audio sheet).
    let space = ProcessInfo.processInfo.environment["INKPAD_SPACE"] ?? ""
    /// The scratch server's data folder (the simulator shares the Mac's file system).
    let data = ProcessInfo.processInfo.environment["INKPAD_DATA"] ?? ""
    /// The scratch server's admin key (ios/sim-test.sh reads it from the first-key file).
    let key = ProcessInfo.processInfo.environment["INKPAD_KEY"] ?? ""
    /// URLSession.shared keeps the session cookie, so the test's own API calls log in once.
    static var loggedIn = false

    override func setUp() {
        continueAfterFailure = false
        if !Self.loggedIn {
            api("POST", "/api/login", ["key": key])
            Self.loggedIn = true
        }
    }

    // MARK: helpers

    /// A synchronous call to the scratch server's API.
    @discardableResult
    func api(_ method: String, _ path: String, _ body: [String: Any]? = nil) -> [String: Any] {
        var req = URLRequest(url: URL(string: server + path)!)
        req.httpMethod = method
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if let body { req.httpBody = try? JSONSerialization.data(withJSONObject: body) }
        var out: [String: Any] = [:]
        let done = DispatchSemaphore(value: 0)
        URLSession.shared.dataTask(with: req) { data, _, _ in
            if let data, let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] { out = json }
            done.signal()
        }.resume()
        _ = done.wait(timeout: .now() + 20)
        return out
    }

    /// A new sheet with `pages` pages; returns its id and page ids.
    func newSheet(_ name: String, pages: Int = 1) -> (id: String, pages: [String]) {
        var sheet = api("POST", "/api/sheets", ["name": name])
        let id = sheet["id"] as! String
        for _ in 1..<max(pages, 1) { sheet = api("POST", "/api/sheets/\(id)/pages", [:]) }
        let ids = (sheet["pages"] as? [[String: Any]] ?? []).compactMap { $0["id"] as? String }
        return (id, ids)
    }

    func strokes(_ sheet: String, _ page: String) -> [[String: Any]] {
        api("GET", "/api/sheets/\(sheet)/pages/\(page)/ink")["strokes"] as? [[String: Any]] ?? []
    }

    /// Type the key into the login page when it shows (fresh storage starts with no session cookie). Waits for the login page
    /// or the control `ready`, whichever comes: on a slow CI runner the first one took more than 20 s.
    func logInIfAsked(_ web: XCUIElement, unless ready: String) {
        let field = web.secureTextFields.firstMatch // the password field, not its label text
        let page = el(web, ready)
        let either = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in field.exists || page.exists }, object: nil)
        _ = XCTWaiter.wait(for: [either], timeout: 60)
        // not `field.exists`: the field drops out of the tree for a moment while the login page still loads its styles
        if page.exists { return }
        XCTAssertTrue(field.waitForExistence(timeout: 30), "neither the login page nor the page loaded")
        field.tap()
        field.typeText(key)
        tap(web, "Log in")
    }

    /// Log in once in the persistent store and quit, so a launch with -InkPadBridgeFollowsFingers needs no tap on the login
    /// page: the bridge follows only the first finger touch, and a login tap would use it up.
    func loggedInBeforeLaunch() {
        let (app, _) = launch("#/", fresh: false)
        app.terminate()
    }

    func launch(_ hash: String, fresh: Bool = true) -> (XCUIApplication, XCUIElement) {
        let app = XCUIApplication()
        // fresh storage: no setting (debug, script scroll, pen colour) and no cookie leaks from one test or launch into the next
        app.launchArguments = ["-InkPadURL", server + "/" + hash] + (fresh ? ["-InkPadFreshStorage", "YES"] : [])
        app.launch()
        let web = app.webViews.firstMatch
        XCTAssertTrue(web.waitForExistence(timeout: 30), "the web view did not appear")
        let ready = hash.hasPrefix("#/sheet") ? "Black pen" : "New sheet"
        logInIfAsked(web, unless: ready)
        // wait until the page is built and its handlers are attached before a test taps anything
        XCTAssertTrue(el(web, ready).waitForExistence(timeout: 30), "the page did not load")
        sleep(1)
        return (app, web)
    }

    func isPressed(_ b: XCUIElement) -> Bool {
        b.isSelected || (b.value as? String) == "1" || (b.value as? String) == "true"
    }

    /// A control by its accessible name, whatever its role (a button with aria-pressed is exposed as a toggle).
    func el(_ web: XCUIElement, _ name: String) -> XCUIElement {
        web.descendants(matching: .any).matching(NSPredicate(format: "label == %@", name)).firstMatch
    }

    func tap(_ web: XCUIElement, _ name: String, file: StaticString = #filePath, line: UInt = #line) {
        let b = el(web, name)
        XCTAssertTrue(b.waitForExistence(timeout: 15), "no button \(name)", file: file, line: line)
        // below the screen XCTest scrolls and taps at once, and a tap while the page still moves only stops it (seen in CI)
        if b.frame.maxY > web.frame.maxY {
            for _ in 0..<4 where b.frame.maxY > web.frame.maxY { web.swipeUp() }
            var y = CGFloat.infinity
            for _ in 0..<20 where b.frame.minY != y {
                y = b.frame.minY
                usleep(300_000)
            }
        }
        b.tap()
    }

    func link(_ web: XCUIElement, startingWith name: String) -> XCUIElement {
        web.links.matching(NSPredicate(format: "label BEGINSWITH %@", name)).firstMatch
    }

    func pageCaption(_ web: XCUIElement, _ n: Int, of total: Int) -> XCUIElement { web.staticTexts["Page \(n) of \(total)"] }

    // MARK: 1 and 2: finger gestures

    func testFingerSwipeScrollsASheet() {
        let s = newSheet("Scroll", pages: 3)
        let (_, web) = launch("#/sheet/\(s.id)")
        let caption = pageCaption(web, 2, of: 3)
        XCTAssertTrue(caption.waitForExistence(timeout: 30), "the sheet did not load")
        let before = caption.frame.minY
        web.swipeUp()
        sleep(1)
        XCTAssertLessThan(caption.frame.minY, before - 100, "the sheet did not scroll")
    }

    func testFingerSwipeScrollsWithDebugOn() {
        let s = newSheet("ScrollDebug", pages: 3)
        let (_, web) = launch("#/sheet/\(s.id)")
        tap(web, "Debug")
        let caption = pageCaption(web, 2, of: 3)
        XCTAssertTrue(caption.waitForExistence(timeout: 30))
        let before = caption.frame.minY
        web.swipeUp()
        sleep(1)
        XCTAssertLessThan(caption.frame.minY, before - 100, "the sheet did not scroll with Debug on")
        // issue 69: the swipe left a native probe and the web view's pan in the debug log (Flag saves it on the scratch server)
        tap(web, "Flag")
        // a member's debug logs live under data/debug/<member id>/flags (agent ADR 0033); the admin's id names its space folder
        let flags = URL(fileURLWithPath: data).appendingPathComponent("debug/\(URL(fileURLWithPath: space).lastPathComponent)/flags")
        var saved = ""
        for _ in 0..<30 where !(saved.contains("native probe: pan=") && saved.contains("native pan began")) {
            sleep(1)
            let files = (try? FileManager.default.contentsOfDirectory(at: flags, includingPropertiesForKeys: nil)) ?? []
            saved = files.compactMap { try? String(contentsOf: $0, encoding: .utf8) }.joined()
        }
        XCTAssertTrue(saved.contains("native probe: pan="), "no native probe in the saved debug log")
        XCTAssertTrue(saved.contains("native pan began"), "no native pan in the saved debug log")
        tap(web, "Debug") // and off again
        let again = caption.frame.minY
        web.swipeUp()
        sleep(1)
        XCTAssertLessThan(caption.frame.minY, again - 100, "the sheet did not scroll after Debug went off")
    }

    /// A finger tap on a control must not stop later swipes from scrolling (a passive recognizer that never ended after a tap did).
    func testFingerSwipeScrollsAfterATap() {
        let s = newSheet("ScrollAfterTap", pages: 3)
        let (_, web) = launch("#/sheet/\(s.id)")
        let caption = pageCaption(web, 2, of: 3)
        XCTAssertTrue(caption.waitForExistence(timeout: 30))
        tap(web, "Text")
        tap(web, "Text")
        let before = caption.frame.minY
        web.swipeUp()
        sleep(1)
        XCTAssertLessThan(caption.frame.minY, before - 100, "the sheet did not scroll after a tap on a control")
    }

    /// A followed drag reaches the page whole (issue 69: on the iPad, WebKit's deferring recognizers failed the bridge a few
    /// frames into every stroke, so each one was a 5-point stub). The simulator has no Pencil, so a finger stands in for it.
    func testAFollowedDragDrawsAWholeStroke() {
        let s = newSheet("FollowedDrag", pages: 3)
        loggedInBeforeLaunch()
        let app = XCUIApplication()
        app.launchArguments = ["-InkPadURL", server + "/#/sheet/\(s.id)", "-InkPadBridgeFollowsFingers", "YES"]
        app.launch()
        let web = app.webViews.firstMatch
        XCTAssertTrue(pageCaption(web, 2, of: 3).waitForExistence(timeout: 30), "the page did not load")
        sleep(1)
        let from = web.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.4))
        from.press(forDuration: 0.05, thenDragTo: web.coordinate(withNormalizedOffset: CGVector(dx: 0.7, dy: 0.45)), withVelocity: 300, thenHoldForDuration: 0.1)
        var saved: [[String: Any]] = []
        for _ in 0..<20 where saved.isEmpty { sleep(1); saved = strokes(s.id, s.pages[0]) }
        XCTAssertEqual(saved.count, 1, "the followed drag did not save one stroke")
        let points = (saved.first?["points"] as? [Any])?.count ?? 0
        XCTAssertGreaterThan(points, 20, "the followed drag saved a stub of \(points) points")
    }

    /// A touch the bridge followed must not stop later finger swipes from scrolling (issue 69: on the iPad, finger scroll
    /// died after the first Pencil stroke). The simulator has no Pencil, so a finger stands in for it here.
    func testFingerSwipeScrollsAfterAFollowedTouch() {
        let s = newSheet("ScrollAfterPencil", pages: 3)
        loggedInBeforeLaunch()
        let app = XCUIApplication()
        app.launchArguments = ["-InkPadURL", server + "/#/sheet/\(s.id)", "-InkPadBridgeFollowsFingers", "YES"]
        app.launch()
        let web = app.webViews.firstMatch
        let caption = pageCaption(web, 2, of: 3)
        XCTAssertTrue(caption.waitForExistence(timeout: 30), "the sheet did not load")
        sleep(1)
        web.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap() // followed by the bridge, like a Pencil stroke
        sleep(1)
        let before = caption.frame.minY
        web.swipeUp()
        sleep(1)
        XCTAssertLessThan(caption.frame.minY, before - 100, "the sheet did not scroll after a followed touch")
    }

    /// Issue 81: no zoom of any kind in the shell (a resting palm pinch-zoomed the page). A pinch and a double tap leave
    /// every element at its width (a zoom scales widths; layout may move a frame by a fraction of a point). The pinch half
    /// is red without the viewport lock; the double tap is a guard only: it did not zoom before the lock either (a
    /// width=device-width page gets no double-tap zoom in WebKit), on .page or on its footer.
    func testPinchAndDoubleTapNeverZoom() {
        let s = newSheet("NoZoom", pages: 2)
        let (_, web) = launch("#/sheet/\(s.id)")
        let caption = pageCaption(web, 1, of: 2)
        XCTAssertTrue(caption.waitForExistence(timeout: 30))
        let pen = el(web, "Black pen")
        let before = (caption.frame, pen.frame)
        web.pinch(withScale: 2.5, velocity: 2.0)
        sleep(1)
        XCTAssertEqual(caption.frame.width, before.0.width, accuracy: 1, "a pinch zoomed the page")
        XCTAssertEqual(pen.frame.width, before.1.width, accuracy: 1, "a pinch zoomed the toolbar")
        caption.doubleTap()
        sleep(1)
        XCTAssertEqual(caption.frame.width, before.0.width, accuracy: 1, "a double tap zoomed the page")
        XCTAssertEqual(pen.frame.width, before.1.width, accuracy: 1, "a double tap zoomed the toolbar")
    }

    // MARK: 3, 4 and 8: the list

    func testOpenASheetBackOpenAFolderBack() {
        let folder = api("POST", "/api/folders", ["name": "Ordner Eins"])["id"] as! String
        _ = newSheet("Blatt Eins")
        _ = folder
        let (_, web) = launch("#/")
        let sheet = link(web, startingWith: "Blatt Eins")
        XCTAssertTrue(sheet.waitForExistence(timeout: 30))
        sheet.tap()
        let back = web.links["Sheets"]
        XCTAssertTrue(back.waitForExistence(timeout: 15), "the sheet did not open")
        back.tap()
        let ordner = link(web, startingWith: "Ordner Eins")
        XCTAssertTrue(ordner.waitForExistence(timeout: 15), "Back did not return to the list")
        ordner.tap()
        let backAll = web.links["Back to all sheets"]
        XCTAssertTrue(backAll.waitForExistence(timeout: 15), "the folder did not open")
        backAll.tap()
        XCTAssertTrue(link(web, startingWith: "Ordner Eins").waitForExistence(timeout: 15))
    }

    func testDragHandleReordersTheList() {
        _ = newSheet("Zebra Reihe")
        _ = newSheet("Apfel Reihe") // newest first: Apfel above Zebra
        let (_, web) = launch("#/")
        let upper = el(web, "Move Apfel Reihe")
        let lower = el(web, "Move Zebra Reihe")
        XCTAssertTrue(upper.waitForExistence(timeout: 30))
        XCTAssertTrue(lower.waitForExistence(timeout: 5))
        XCTAssertLessThan(upper.frame.minY, lower.frame.minY)
        // drag the lower row's handle to the top quarter of the upper row
        let from = lower.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        let to = upper.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: -0.4))
        from.press(forDuration: 0.4, thenDragTo: to)
        sleep(2)
        XCTAssertLessThan(lower.frame.minY, upper.frame.minY, "the drag did not reorder the list")
    }

    func testMoveDialogMovesASheetIntoAFolder() {
        let folder = api("POST", "/api/folders", ["name": "Ziel Ordner"])["id"] as! String
        let s = newSheet("Umzug Blatt")
        let (_, web) = launch("#/")
        tap(web, "Move Umzug Blatt to a folder")
        let choice = web.staticTexts["Ziel Ordner"]
        XCTAssertTrue(choice.waitForExistence(timeout: 15), "the Move dialog did not open")
        choice.tap()
        el(web, "Move").tap()
        sleep(2)
        XCTAssertEqual(api("GET", "/api/sheets/\(s.id)")["folder"] as? String, folder, "the sheet is not in the folder")
    }

    // MARK: 5: toolbar

    func testEveryToolbarButtonRespondsToATap() {
        let s = newSheet("Toolbar")
        let (_, web) = launch("#/sheet/\(s.id)")
        XCTAssertTrue(el(web, "Black pen").waitForExistence(timeout: 30))
        func pressed(_ name: String) -> Bool {
            isPressed(el(web, name))
        }
        for pen in ["Blue pen", "Red pen", "Black pen"] {
            tap(web, pen)
            XCTAssertTrue(pressed(pen), "\(pen) did not become selected")
        }
        for size in ["Thin", "Medium", "Thick"] {
            tap(web, size)
            XCTAssertTrue(pressed(size), "\(size) did not become selected")
        }
        for tool in ["Eraser", "Text"] {
            tap(web, tool)
            XCTAssertTrue(pressed(tool), "\(tool) did not become selected")
        }
        // Scratch out is a switch, on by default: a tap flips it
        let scratchBefore = pressed("Scratch out to erase")
        tap(web, "Scratch out to erase")
        XCTAssertNotEqual(pressed("Scratch out to erase"), scratchBefore, "Scratch did not flip")
        // The lock is saved on the device: put it back
        let lockBefore = pressed("Lock page buttons")
        tap(web, "Lock page buttons")
        XCTAssertNotEqual(pressed("Lock page buttons"), lockBefore, "Lock did not flip")
        tap(web, "Lock page buttons")
        tap(web, "Undo") // nothing to undo: must not break
        tap(web, "Debug")
        XCTAssertTrue(el(web, "Flag").waitForExistence(timeout: 10), "Debug did not open its panel")
        tap(web, "Debug")
        tap(web, "Ask AI about this sheet")
        XCTAssertTrue(el(web, "Send").waitForExistence(timeout: 10), "Ask Claude did not open its dialog")
    }

    // MARK: 6 and 12: text and taps

    func testTextToolTypedAnswerIsSaved() {
        let s = newSheet("Typed Sheet")
        let (_, web) = launch("#/sheet/\(s.id)")
        tap(web, "Text")
        sleep(1)
        web.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.5)).tap()
        let field = el(web, "Typed answer")
        XCTAssertTrue(field.waitForExistence(timeout: 10), "a tap in Text mode did not open the typed answer")
        field.typeText("der Tisch\n")
        sleep(2)
        let items = strokes(s.id, s.pages[0]).filter { $0["kind"] as? String == "text" }
        XCTAssertEqual(items.first?["text"] as? String, "der Tisch")
    }

    func testAFingerTapAndPressNeverDraw() {
        let s = newSheet("Nodraw")
        let (_, web) = launch("#/sheet/\(s.id)")
        XCTAssertTrue(el(web, "Black pen").waitForExistence(timeout: 30))
        sleep(3)
        web.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        web.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.6)).press(forDuration: 0.3)
        sleep(2)
        XCTAssertTrue(strokes(s.id, s.pages[0]).isEmpty, "a finger drew a stroke")
    }

    // MARK: hints (spec #200)

    /// A sheet with one hint on a word, written into the scratch server's space like a sheet maker does.
    func sheetWithHint(_ name: String) throws -> (id: String, pages: [String]) {
        try XCTSkipIf(space.isEmpty, "no space folder (run ios/sim-test.sh)")
        let s = newSheet(name)
        let item: [String: Any] = ["id": "d00000000001", "page": s.pages[0], "boxes": [[300, 500, 400, 40]], "text": "die Tasse"]
        let json = try JSONSerialization.data(withJSONObject: ["items": [item]])
        try json.write(to: URL(fileURLWithPath: "\(space)/sheets/\(s.id)/hints.json"), options: .atomic)
        return s
    }

    func testAFingerTapOpensAndClosesAHint() throws {
        let s = try sheetWithHint("Hint Tap")
        let (_, web) = launch("#/sheet/\(s.id)")
        let hint = el(web, "Hint 1")
        XCTAssertTrue(hint.waitForExistence(timeout: 30), "no hint on the page")
        let word = hint.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        let label = web.staticTexts["die Tasse"]
        XCTAssertFalse(label.exists, "the hint was open before any tap")
        word.tap()
        XCTAssertTrue(label.waitForExistence(timeout: 10), "a finger tap did not open the hint")
        sleep(1)
        word.tap()
        XCTAssertTrue(label.waitForNonExistence(timeout: 10), "a second tap did not close the hint")
        // a tap anywhere else closes it too, and a toolbar button still acts (issue #249)
        for (name, spot) in [("the page", hint.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 8))), ("the toolbar", el(web, "Eraser").coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)))] {
            sleep(1)
            word.tap()
            XCTAssertTrue(label.waitForExistence(timeout: 10), "a finger tap did not open the hint again")
            sleep(1)
            spot.tap()
            XCTAssertTrue(label.waitForNonExistence(timeout: 10), "a tap on \(name) did not close the hint")
        }
        XCTAssertTrue(isPressed(el(web, "Eraser")), "the toolbar tap that closed the hint did not choose the eraser")
        XCTAssertTrue(strokes(s.id, s.pages[0]).isEmpty, "a tap on a hint drew a stroke")
    }

    /// The Pencil writes over a hint and never opens it; a followed finger stands in for the Pencil.
    func testAFollowedDragWritesOverAHint() throws {
        let s = try sheetWithHint("Hint Drag")
        loggedInBeforeLaunch()
        let app = XCUIApplication()
        app.launchArguments = ["-InkPadURL", server + "/#/sheet/\(s.id)", "-InkPadBridgeFollowsFingers", "YES"]
        app.launch()
        let web = app.webViews.firstMatch
        let hint = el(web, "Hint 1")
        XCTAssertTrue(hint.waitForExistence(timeout: 30), "no hint on the page")
        sleep(1)
        let from = hint.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.5))
        from.press(forDuration: 0.05, thenDragTo: hint.coordinate(withNormalizedOffset: CGVector(dx: 1.5, dy: 0.8)), withVelocity: 300, thenHoldForDuration: 0.1)
        var saved: [[String: Any]] = []
        for _ in 0..<20 where saved.isEmpty { sleep(1); saved = strokes(s.id, s.pages[0]) }
        XCTAssertEqual(saved.count, 1, "the followed drag over a hint did not save one stroke")
        let points = saved.first?["points"] as? [[Double]] ?? []
        XCTAssertGreaterThan(points.count, 20, "the followed drag over a hint saved a stub of \(points.count) points")
        XCTAssertLessThan(points.first?.first ?? 9999, 400, "the stroke lost its start on the hinted word")
        XCTAssertFalse(web.staticTexts["die Tasse"].exists, "writing over the hint opened it")
    }

    // MARK: sounds (spec #207)

    /// A finger tap on a speaker really starts playback: iOS plays only from a gesture it counts, and the page's tap is
    /// a pointerup. A refused play() returns the button to "Play sound 1" at once, so a clip must run and end. On a slow CI
    /// runner one look at the page can take 10 s: the clip that is stopped by a tap is long, and the one that ends by itself
    /// is timed instead of looked at half way.
    func testAFingerTapPlaysASoundAndASecondStopsIt() throws {
        try XCTSkipIf(audioSheet.isEmpty || space.isEmpty, "no space folder (run ios/sim-test.sh)")
        let s = newSheet("Sound Tap")
        let folder = "\(space)/sheets/\(s.id)"
        let clip = try Data(contentsOf: URL(fileURLWithPath: "\(space)/sheets/\(audioSheet)/audio-a00000000001.mp3")) // 12 s
        let long = Data((0..<10).map { _ in clip }.joined()) // MP3 frames play on, one file after the other
        try long.write(to: URL(fileURLWithPath: "\(folder)/sound-e00000000001.mp3"))
        try clip.write(to: URL(fileURLWithPath: "\(folder)/sound-e00000000002.mp3"))
        let items: [[String: Any]] = [
            ["id": "e00000000001", "page": s.pages[0], "box": [300, 500, 200, 40]],
            ["id": "e00000000002", "page": s.pages[0], "box": [300, 700, 200, 40]],
        ]
        try JSONSerialization.data(withJSONObject: ["items": items]).write(to: URL(fileURLWithPath: "\(folder)/sounds.json"), options: .atomic)
        let (_, web) = launch("#/sheet/\(s.id)")
        let origin = web.frame.origin
        // a spot on the screen: the button changes its name while it plays
        func spot(_ button: XCUIElement) -> XCUICoordinate {
            let at = button.frame
            return web.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: at.midX - origin.x, dy: at.midY - origin.y))
        }
        let play = el(web, "Play sound 1"), stop = el(web, "Stop sound 1")
        XCTAssertTrue(play.waitForExistence(timeout: 30), "no speaker on the page")
        let first = spot(play)
        first.tap()
        XCTAssertTrue(stop.waitForExistence(timeout: 15), "a finger tap did not start the sound")
        sleep(3)
        XCTAssertTrue(stop.exists, "the sound did not keep playing: iOS refused it")
        first.tap()
        XCTAssertTrue(play.waitForExistence(timeout: 15), "a second tap did not stop the sound")

        let playShort = el(web, "Play sound 2"), stopShort = el(web, "Stop sound 2")
        let second = spot(playShort)
        func playToItsEnd() -> TimeInterval {
            let start = Date()
            second.tap()
            XCTAssertTrue(stopShort.waitForExistence(timeout: 15), "the short clip did not start")
            XCTAssertTrue(playShort.waitForExistence(timeout: 60), "the clip never ended: it was not playing")
            return Date().timeIntervalSince(start)
        }
        XCTAssertGreaterThan(playToItsEnd(), 11, "the normal play ended too early") // 12 s
        // 12 s at 0.65 speed, but only when the tap comes within 3 s of the end (#241): one that comes late plays at normal
        // speed, and the next can be slow again
        XCTAssertTrue((1...3).contains { _ in playToItsEnd() > 17 }, "no repeat played slowly")
        XCTAssertTrue(strokes(s.id, s.pages[0]).isEmpty, "a tap on a sound drew a stroke")
    }

    /// A tap on another speaker while one plays stops the first and really plays the second: both share one player, and
    /// iOS must accept its new clip in the middle of the old one.
    func testATapOnAnotherSoundWhileOnePlaysGoesOverToIt() throws {
        try XCTSkipIf(audioSheet.isEmpty || space.isEmpty, "no space folder (run ios/sim-test.sh)")
        let s = newSheet("Sound Change")
        let folder = "\(space)/sheets/\(s.id)"
        let clip = try Data(contentsOf: URL(fileURLWithPath: "\(space)/sheets/\(audioSheet)/audio-a00000000001.mp3"))
        let long = Data((0..<10).map { _ in clip }.joined()) // 2 minutes: neither ends by itself during the test
        var items: [[String: Any]] = []
        for n in 1...2 {
            try long.write(to: URL(fileURLWithPath: "\(folder)/sound-e0000000000\(n).mp3"))
            items.append(["id": "e0000000000\(n)", "page": s.pages[0], "box": [300, 300 + 200 * n, 200, 40]])
        }
        try JSONSerialization.data(withJSONObject: ["items": items]).write(to: URL(fileURLWithPath: "\(folder)/sounds.json"), options: .atomic)
        let (_, web) = launch("#/sheet/\(s.id)")
        XCTAssertTrue(el(web, "Play sound 2").waitForExistence(timeout: 30), "no speakers on the page")
        let origin = web.frame.origin
        let spots = (1...2).map { n -> XCUICoordinate in
            let at = el(web, "Play sound \(n)").frame
            return web.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: at.midX - origin.x, dy: at.midY - origin.y))
        }
        for n in [1, 2, 1, 2] {
            spots[n - 1].tap()
            XCTAssertTrue(el(web, "Stop sound \(n)").waitForExistence(timeout: 15), "sound \(n) did not start")
            XCTAssertTrue(el(web, "Play sound \(3 - n)").exists, "sound \(3 - n) did not stop")
            sleep(2)
            XCTAssertTrue(el(web, "Stop sound \(n)").exists, "sound \(n) did not keep playing")
        }
    }

    // MARK: 7: audio

    /// The recorder works in the shell (#118): the first Record press asks iOS for the microphone once (the shell grants
    /// the web view's capture for its own origin), the simulator records the Mac's input, and Submit lands the recording
    /// on the server.
    func testRecorderRecordsAndTheRecordingReachesTheServer() throws {
        try XCTSkipIf(audioSheet.isEmpty || space.isEmpty, "no recorder sheet (run ios/sim-test.sh)")
        XCUIApplication().resetAuthorizationStatus(for: .microphone) // so a run never depends on an earlier one's answer
        let (app, web) = launch("#/sheet/\(audioSheet)")
        XCTAssertTrue(el(web, "Frage 1").waitForExistence(timeout: 30), "no recorder panel")
        tap(web, "Record")
        // iOS asks once per install where it asks at all (the simulator grants the Mac's input without asking); WebKit itself
        // must never ask, because the shell grants its own origin.
        let allow = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.buttons["Allow"]
        if allow.waitForExistence(timeout: 3) { allow.tap() }
        XCTAssertTrue(el(web, "Stop recording").waitForExistence(timeout: 15), "recording did not start")
        XCTAssertEqual(app.alerts.count, 0, "WebKit asked for the microphone again")
        sleep(2)
        tap(web, "Stop recording")
        tap(web, "Submit")
        let folder = space + "/sheets/" + audioSheet
        let deadline = Date().addingTimeInterval(20)
        var stored: String?
        while stored == nil && Date() < deadline {
            stored = (try? FileManager.default.contentsOfDirectory(atPath: folder))?.first { $0.hasPrefix("recording-b00000000001.") }
            if stored == nil { sleep(1) }
        }
        XCTAssertNotNil(stored, "no recording on the server")
        XCTAssertTrue(el(web, "Play my answer").waitForExistence(timeout: 15), "the panel does not offer the submitted answer")
    }

    func testAudioBarPlaysAndTheTimeMoves() throws {
        try XCTSkipIf(audioSheet.isEmpty, "no audio sheet (run ios/sim-test.sh)")
        let (_, web) = launch("#/sheet/\(audioSheet)")
        let play = el(web, "Play audio")
        XCTAssertTrue(play.waitForExistence(timeout: 30), "no audio bar")
        let time = web.staticTexts.matching(NSPredicate(format: "label MATCHES '\\\\d+:\\\\d\\\\d'")).firstMatch // the position, over the length
        XCTAssertTrue(time.waitForExistence(timeout: 10))
        let before = time.label
        play.tap()
        XCTAssertTrue(el(web, "Pause audio").waitForExistence(timeout: 10), "Play did not start")
        sleep(3)
        XCTAssertNotEqual(time.label, before, "the time did not move")
        el(web, "Pause audio").tap()
        XCTAssertTrue(el(web, "Play audio").waitForExistence(timeout: 10), "Pause did not pause")
    }

    func testAFingerTapOpensTheSpeedMenuAndPicksOne() throws {
        try XCTSkipIf(audioSheet.isEmpty, "no audio sheet (run ios/sim-test.sh)")
        let (app, web) = launch("#/sheet/\(audioSheet)")
        let speed = el(web, "Playback speed")
        XCTAssertTrue(speed.waitForExistence(timeout: 30), "no speed control")
        speed.tap()
        let half = app.buttons["0.5×"].firstMatch
        XCTAssertTrue(half.waitForExistence(timeout: 10), "the speed menu did not open")
        half.tap()
        let picked = NSPredicate(format: "value CONTAINS '0.5'")
        expectation(for: picked, evaluatedWith: speed)
        waitForExpectations(timeout: 10)
    }

    // MARK: 9: pages and confirm dialogs

    func testAddPageAndDeletePage() {
        let s = newSheet("Pages")
        let (app, web) = launch("#/sheet/\(s.id)")
        tap(web, "Add page below page 1")
        // both buttons ask with confirm(): the shell must show it
        let ask = app.alerts.firstMatch
        XCTAssertTrue(ask.waitForExistence(timeout: 10), "confirm() showed nothing, so a page can never be added")
        ask.buttons["OK"].tap()
        XCTAssertTrue(pageCaption(web, 2, of: 2).waitForExistence(timeout: 15), "the page was not added")
        tap(web, "Delete page 2")
        let alert = app.alerts.firstMatch
        XCTAssertTrue(alert.waitForExistence(timeout: 10), "confirm() showed nothing, so a page can never be deleted")
        alert.buttons["OK"].tap()
        XCTAssertTrue(pageCaption(web, 1, of: 1).waitForExistence(timeout: 15), "the page was not deleted")
    }

    func testRenameASheetAsksWithAPrompt() {
        _ = newSheet("Alt Name")
        let (app, web) = launch("#/")
        tap(web, "Rename Alt Name")
        let alert = app.alerts.firstMatch
        XCTAssertTrue(alert.waitForExistence(timeout: 10), "prompt() showed nothing, so a sheet can never be renamed")
        let field = alert.textFields.firstMatch
        field.tap()
        field.clearAndType("Neu Name")
        XCTAssertEqual(field.value as? String, "Neu Name", "the prompt field holds another text (autocorrect?)")
        // the alert slides up while the keyboard appears: a tap at its old place misses OK
        _ = app.keyboards.firstMatch.waitForExistence(timeout: 5)
        var frame = CGRect.null
        for _ in 0..<20 where alert.frame != frame {
            frame = alert.frame
            usleep(300_000)
        }
        alert.buttons["OK"].tap()
        XCTAssertTrue(alert.waitForNonExistence(timeout: 10), "OK did not close the prompt")
        XCTAssertTrue(link(web, startingWith: "Neu Name").waitForExistence(timeout: 15))
    }

    // MARK: 10: position

    func testSheetPositionSurvivesARelaunch() {
        let s = newSheet("Position", pages: 3)
        // the iPad keeps its login over a relaunch; fresh storage would put a login (and its reload) before the sheet each time
        loggedInBeforeLaunch()
        var (app, web) = launch("#/sheet/\(s.id)", fresh: false)
        let start = pageCaption(web, 2, of: 3).frame.minY
        for _ in 0..<4 { web.swipeUp() }
        sleep(3) // scrolling stops for 1 s, then the position is saved
        let scrolled = pageCaption(web, 2, of: 3).frame.minY
        XCTAssertLessThan(scrolled, start - 500, "the sheet did not scroll")
        XCTAssertNotNil(api("GET", "/api/sheets/\(s.id)")["position"] as? [String: Any], "the position was not saved")
        app.terminate()
        (app, web) = launch("#/sheet/\(s.id)", fresh: false)
        sleep(2)
        let again = pageCaption(web, 2, of: 3).frame.minY
        XCTAssertEqual(again, scrolled, accuracy: 60, "the sheet did not reopen where it was left")
    }

    // MARK: login

    func testLoginShowsFirstAndPersistsAcrossARelaunch() {
        let app = XCUIApplication()
        app.launchArguments = ["-InkPadURL", server + "/#/", "-InkPadFreshStorage", "YES"]
        app.launch()
        let web = app.webViews.firstMatch
        XCTAssertTrue(el(web, "Member key").waitForExistence(timeout: 30), "fresh storage did not start at the login page")
        app.terminate()
        // the persistent store, as on the iPad: log in once, then a relaunch goes straight to the list
        var (persistent, page) = launch("#/", fresh: false)
        persistent.terminate()
        (persistent, page) = launch("#/", fresh: false)
        XCTAssertFalse(el(page, "Member key").exists, "the login did not survive a relaunch")
        XCTAssertTrue(el(page, "New sheet").exists)
    }

    // MARK: 11: debug panel

    func testDebugPanelButtons() {
        let s = newSheet("Panel Sheet")
        let (_, web) = launch("#/sheet/\(s.id)")
        tap(web, "Debug")
        XCTAssertTrue(el(web, "Flag").waitForExistence(timeout: 10))
        tap(web, "Flag")
        XCTAssertTrue(el(web, "Flag 1 set").waitForExistence(timeout: 10), "Flag did nothing")
        for name in ["Palm guard on", "Script scroll off"] {
            XCTAssertTrue(el(web, name).waitForExistence(timeout: 10), "no switch \(name)")
        }
        tap(web, "Script scroll off")
        XCTAssertTrue(el(web, "Script scroll on").waitForExistence(timeout: 10), "the switch did not flip")
        tap(web, "Script scroll on")
        tap(web, "Hide")
        XCTAssertTrue(el(web, "Show").waitForExistence(timeout: 10), "Hide did not switch to the quiet bar")
        tap(web, "Show")
        XCTAssertTrue(el(web, "Hide").waitForExistence(timeout: 10), "Show did not bring the panel back")
    }






}

extension XCUIElement {
    func clearAndType(_ text: String) {
        guard let current = value as? String else { typeText(text); return }
        typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: current.count) + text)
    }
}
