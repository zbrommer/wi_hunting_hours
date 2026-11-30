// WI Hours Lock Screen / Home Screen widget (iOS 17+).
// Shows today's legal shooting hours for a chosen hunt type, area and zone, with a countdown that iOS
// ticks by itself (Text(date, style: .timer)), so no server or app launch is needed.
// The spot is picked in the widget's own settings (long-press → Edit Widget). Times come from hours.json,
// written by build.py from the same DNR charts as the website: Zone A minutes after local midnight,
// one [open, close] pair per day of the year; each zone adds 4 minutes per step west.
import AppIntents
import SwiftUI
import WidgetKit

// MARK: - Settings shown in "Edit Widget"

enum HuntKind: String, AppEnum {
    case big, bird
    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Hunting for"
    static var caseDisplayRepresentations: [HuntKind: DisplayRepresentation] = [
        .big: "Deer, bear, small game & fall turkey",
        .bird: "Waterfowl & spring turkey",
    ]
    var short: String { self == .big ? "Deer" : "Waterfowl" }
}

enum Area: String, AppEnum {
    case north = "N", south = "S"
    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Area"
    static var caseDisplayRepresentations: [Area: DisplayRepresentation] = [
        .north: "Northern", .south: "Southern",
    ]
}

enum Zone: String, AppEnum {
    case a = "A", b = "B", c = "C", d = "D", e = "E", f = "F"
    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Zone"
    static var caseDisplayRepresentations: [Zone: DisplayRepresentation] = [
        .a: "A (east of 88°)", .b: "B (88°–89°)", .c: "C (89°–90°)",
        .d: "D (90°–91°)", .e: "E (91°–92°)", .f: "F (west of 92°)",
    ]
    /// Minutes added to the Zone A chart times.
    var offset: Int { ["A": 0, "B": 4, "C": 8, "D": 12, "E": 16, "F": 20][rawValue]! }
}

struct SpotIntent: WidgetConfigurationIntent {
    static var title: LocalizedStringResource = "Your spot"
    static var description = IntentDescription("Pick the hunt type, area and zone to show.")
    // Same defaults as the website (Northern, Zone E, deer).
    @Parameter(title: "Hunting for", default: .big) var kind: HuntKind
    @Parameter(title: "Area", default: .north) var area: Area
    @Parameter(title: "Zone", default: .e) var zone: Zone
}

// MARK: - Shooting-hours math

struct Hours: Decodable {
    let year: Int
    let big: [String: [[Int]]]
    let bird: [String: [[Int]]]

    static let shared: Hours? = {
        guard let url = Bundle.main.url(forResource: "hours", withExtension: "json"),
              let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(Hours.self, from: data)
    }()
}

/// The charts are Wisconsin clock time (DST included), so all math happens in America/Chicago.
let chicago: Calendar = {
    var c = Calendar(identifier: .gregorian)
    c.timeZone = TimeZone(identifier: "America/Chicago")!
    return c
}()

let clockFmt: DateFormatter = {
    let f = DateFormatter()
    f.timeZone = chicago.timeZone
    f.locale = Locale(identifier: "en_US")
    f.dateFormat = "h:mm a"
    return f
}()

func clock(_ d: Date) -> String { clockFmt.string(from: d) }
func shortClock(_ d: Date) -> String { String(clock(d).dropLast(3)) }  // "6:21"

/// Legal open/close for the calendar day (Wisconsin time) containing `day`, or nil past the chart's year.
func window(on day: Date, _ spot: SpotIntent) -> (open: Date, close: Date)? {
    guard let hours = Hours.shared, chicago.component(.year, from: day) == hours.year,
          let doy = chicago.ordinality(of: .day, in: .year, for: day),
          let table = (spot.kind == .big ? hours.big : hours.bird)[spot.area.rawValue],
          doy <= table.count, table[doy - 1].count == 2 else { return nil }
    let start = chicago.startOfDay(for: day)
    func at(_ m: Int) -> Date { chicago.date(bySettingHour: m / 60, minute: m % 60, second: 0, of: start)! }
    let r = table[doy - 1]
    return (at(r[0] + spot.zone.offset), at(r[1] + spot.zone.offset))
}

/// What the widget shows at one moment.
struct Status {
    var title: String          // "Opens in" / "Legal · closes in" / "Closed"
    var target: Date?          // countdown target
    var legal = false
    var line: String           // "6:21 AM – 4:44 PM"
    var inline: String         // one line for above the clock
    var circleLabel: String    // "OPENS" / "CLOSES"
    var circleTime: String     // "6:21"
}

func status(at now: Date, _ spot: SpotIntent) -> Status {
    guard let today = window(on: now, spot) else {
        return Status(title: "No hours yet", target: nil, line: "Update WI Hours for the new year",
                      inline: "WI Hours: update the app", circleLabel: "WI", circleTime: "—")
    }
    let range = "\(clock(today.open)) – \(clock(today.close))"
    if now < today.open {
        return Status(title: "Opens in", target: today.open, line: range,
                      inline: "Opens \(clock(today.open))", circleLabel: "OPENS", circleTime: shortClock(today.open))
    }
    if now < today.close {
        return Status(title: "Legal · closes in", target: today.close, legal: true, line: range,
                      inline: "Legal until \(clock(today.close))", circleLabel: "CLOSES", circleTime: shortClock(today.close))
    }
    let tomorrow = chicago.date(byAdding: .day, value: 1, to: now)!
    guard let next = window(on: tomorrow, spot) else {
        return Status(title: "Closed", target: nil, line: "Ended \(clock(today.close))",
                      inline: "Closed for today", circleLabel: "CLOSED", circleTime: shortClock(today.close))
    }
    return Status(title: "Closed · opens in", target: next.open,
                  line: "Tomorrow \(clock(next.open)) – \(clock(next.close))",
                  inline: "Opens \(clock(next.open)) tomorrow", circleLabel: "OPENS", circleTime: shortClock(next.open))
}

// MARK: - Timeline

struct Entry: TimelineEntry {
    let date: Date
    let spot: SpotIntent
    let status: Status
}

struct Provider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> Entry {
        let spot = SpotIntent()
        return Entry(date: .now, spot: spot, status: status(at: .now, spot))
    }

    func snapshot(for spot: SpotIntent, in context: Context) async -> Entry {
        Entry(date: .now, spot: spot, status: status(at: .now, spot))
    }

    /// One entry now, then one at every open, close and midnight for the next 3 days.
    func timeline(for spot: SpotIntent, in context: Context) async -> Timeline<Entry> {
        let now = Date.now
        var times = [now]
        for i in 0...3 {
            let day = chicago.date(byAdding: .day, value: i, to: now)!
            times.append(chicago.startOfDay(for: day))
            if let w = window(on: day, spot) { times += [w.open, w.close] }
        }
        let entries = Set(times.filter { $0 >= now }).sorted().map { Entry(date: $0, spot: spot, status: status(at: $0, spot)) }
        return Timeline(entries: entries, policy: .atEnd)
    }
}

// MARK: - Views

let night = Color(red: 0x13 / 255, green: 0x20 / 255, blue: 0x1B / 255)
let blaze = Color(red: 1, green: 0x5F / 255, blue: 0)

struct WIHoursView: View {
    @Environment(\.widgetFamily) var family
    let entry: Entry
    var s: Status { entry.status }
    var spotLine: String { "\(entry.spot.area == .north ? "N" : "S") · Zone \(entry.spot.zone.rawValue) · \(entry.spot.kind.short)" }

    var body: some View {
        content.containerBackground(for: .widget) { background }
    }

    @ViewBuilder var background: some View {
        switch family {
        case .systemSmall: s.legal ? blaze : night
        case .accessoryCircular: AccessoryWidgetBackground()
        default: Color.clear
        }
    }

    @ViewBuilder var content: some View {
        switch family {
        case .accessoryInline:
            Text(s.inline)
        case .accessoryCircular:
            VStack(spacing: 0) {
                Text(s.circleLabel).font(.system(size: 9, weight: .bold))
                Text(s.circleTime).font(.system(size: 17, weight: .semibold)).minimumScaleFactor(0.6)
            }
        case .accessoryRectangular:
            VStack(alignment: .leading, spacing: 0) {
                Text(s.title).font(.headline).widgetAccentable()
                if let t = s.target {
                    Text(t, style: .timer).font(.title2.weight(.semibold).monospacedDigit())
                }
                Text(s.line).font(.caption).lineLimit(1).minimumScaleFactor(0.7)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        default:
            VStack(alignment: .leading, spacing: 2) {
                Text(s.title).font(.subheadline.weight(.semibold))
                if let t = s.target {
                    Text(t, style: .timer).font(.system(size: 30, weight: .bold).monospacedDigit())
                        .minimumScaleFactor(0.6).lineLimit(1)
                }
                Spacer(minLength: 0)
                Text(s.line).font(.caption.weight(.medium)).lineLimit(2).minimumScaleFactor(0.7)
                Text(spotLine).font(.caption2).opacity(0.8).lineLimit(1).minimumScaleFactor(0.7)
            }
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        }
    }
}

// MARK: - Widget

struct WIHoursWidget: Widget {
    var body: some WidgetConfiguration {
        AppIntentConfiguration(kind: "WIHours", intent: SpotIntent.self, provider: Provider()) { entry in
            WIHoursView(entry: entry)
        }
        .configurationDisplayName("Shooting hours")
        .description("Today's legal shooting hours and a live countdown for your zone.")
        .supportedFamilies([.accessoryRectangular, .accessoryInline, .accessoryCircular, .systemSmall])
    }
}

@main
struct WIHoursBundle: WidgetBundle {
    var body: some Widget { WIHoursWidget() }
}
