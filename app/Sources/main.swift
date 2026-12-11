import AppKit
import Foundation

let argv = CommandLine.arguments
if argv.contains("--selftest") {
    exit(SelfTest.run())
}
if argv.count >= 5 && argv[1] == "--selftest-desk" {
    // Drives a real desk (a bin/ux-test stub root) through the app's pty and
    // state machine, answering with the panel's own answer() calls.
    exit(SelfTest.driveDesk(root: argv[2], name: argv[3], mode: argv[4]))
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let controller = AppController()
app.delegate = controller
app.run()
