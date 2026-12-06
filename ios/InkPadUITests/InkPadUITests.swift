import XCTest

/// Taps the page with a finger, the way a Pencil-less touch would. The scratch-server check in docs/ios-shell.md then reads
/// the sheet's ink: a finger tap must not draw (fingers scroll, only the Pencil draws).
final class InkPadUITests: XCTestCase {
    func testFingerTapOnAPageDrawsNothing() {
        let app = XCUIApplication()
        app.launch()
        let web = app.webViews.firstMatch
        XCTAssertTrue(web.waitForExistence(timeout: 30), "the web view did not appear")
        sleep(5) // the page loads and the socket opens
        web.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        web.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.6)).press(forDuration: 0.3)
        sleep(2) // time for a stroke to reach the server, were there one
    }
}
