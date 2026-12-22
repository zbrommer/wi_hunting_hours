// Shared by the app (which starts the Live Activity) and the widget extension (which draws it).
// The app and the extension ship together, but a banner started by an older version can still be running after an
// update, so every field added after build 10 decodes with a default.
import ActivityKit
import Foundation

@available(iOS 16.1, *)
struct HuntAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        var started: Date            // when the app started this banner
        var open: Date               // chart legal light; on early-teal days = geese & other waterfowl
        var close: Date              // end of shooting hours
        var tealOpen: Date? = nil    // sunrise on early-teal days (waterfowl only): the hero "legal light"
        var tomorrow: Bool = false   // the window is the day after `started` (Wisconsin time)
        var endedToday: Date? = nil  // today's close when `tomorrow` ("today ended 4:41")
        var night: Bool = false      // the page's Night mode: draw dim red on black (colors only, never the times)
    }
    var spot: String                 // "Northern Zone E · Deer & small game" (accessibility / fallback)
    var place: String = ""           // "Eau Claire", "Near Eau Claire" or "" (never typed coordinates)
    var zone: String = ""            // "E"
    var area: String = ""            // "N" | "S"
    var kind: String = "big"         // "big" | "bird"
}

// Missing keys fall back to the defaults (Swift's synthesized decoder only does that for optionals).
@available(iOS 16.1, *)
extension HuntAttributes.ContentState {
    private enum K: String, CodingKey { case started, open, close, tealOpen, tomorrow, endedToday, night }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: K.self)
        started = try c.decode(Date.self, forKey: .started)
        open = try c.decode(Date.self, forKey: .open)
        close = try c.decode(Date.self, forKey: .close)
        tealOpen = try c.decodeIfPresent(Date.self, forKey: .tealOpen)
        tomorrow = try c.decodeIfPresent(Bool.self, forKey: .tomorrow) ?? false
        endedToday = try c.decodeIfPresent(Date.self, forKey: .endedToday)
        night = try c.decodeIfPresent(Bool.self, forKey: .night) ?? false
    }
}

@available(iOS 16.1, *)
extension HuntAttributes {
    private enum K: String, CodingKey { case spot, place, zone, area, kind }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: K.self)
        spot = try c.decode(String.self, forKey: .spot)
        place = try c.decodeIfPresent(String.self, forKey: .place) ?? ""
        zone = try c.decodeIfPresent(String.self, forKey: .zone) ?? ""
        area = try c.decodeIfPresent(String.self, forKey: .area) ?? ""
        kind = try c.decodeIfPresent(String.self, forKey: .kind) ?? "big"
    }
}

/// Where the banner is in the day: before legal light, legal, the last 30 minutes, after close.
enum HuntPhase: Int, Comparable {
    case waiting, legal, lastLight, closed
    static func < (a: HuntPhase, b: HuntPhase) -> Bool { a.rawValue < b.rawValue }
}

@available(iOS 16.1, *)
extension HuntAttributes.ContentState {
    var legalOpen: Date { tealOpen ?? open }                   // the hero "legal light"
    var lastStart: Date { close.addingTimeInterval(-30 * 60) }
    func phase(at t: Date) -> HuntPhase {
        t < legalOpen ? .waiting : t < lastStart ? .legal : t < close ? .lastLight : .closed
    }
    /// The phase at start, advanced one step once the activity is stale (staleDate = the next boundary).
    func shown(isStale: Bool) -> HuntPhase {
        let p = phase(at: started)
        return isStale ? HuntPhase(rawValue: min(p.rawValue + 1, 3))! : p
    }
    /// What to draw: whichever is later of the stale-advanced phase and the phase at render time.
    func display(isStale: Bool, now: Date = Date()) -> HuntPhase { max(shown(isStale: isStale), phase(at: now)) }
    /// staleDate: legal light, else the start of the last 30 minutes, else close.
    var nextBoundary: Date {
        switch phase(at: started) {
        case .waiting: return legalOpen
        case .legal: return lastStart
        default: return close
        }
    }
}
