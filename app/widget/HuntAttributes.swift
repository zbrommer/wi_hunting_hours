// Shared by the app (which starts the Live Activity) and the widget extension (which draws it).
import ActivityKit
import Foundation

@available(iOS 16.1, *)
struct HuntAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var started: Date  // when the app started this banner
        var open: Date     // legal light
        var close: Date    // end of shooting hours
    }
    var spot: String       // "Northern Zone E · Deer & small game"
}
