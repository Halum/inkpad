import SwiftUI

@main
struct InkPadApp: App {
    var body: some Scene {
        WindowGroup {
            WebShell()
                .ignoresSafeArea()
                .statusBarHidden(true)
        }
    }
}
