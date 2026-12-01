// WI Hours Lock Screen / Home Screen widget (iOS 17+).
// Shows today's legal shooting hours for a chosen hunt type, area and zone, with a countdown that iOS
// ticks by itself (Text(date, style: .timer)), so no server or app launch is needed.
// The spot is picked in the widget's own settings (long-press → Edit Widget). Times come from hours.json,
// written by build.py from the same DNR charts as the website: Zone A minutes after local midnight,
// one [open, close] pair per day of the year; each zone adds 4 minutes per step west.
import ActivityKit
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

/// One year of hours.json ({"2026": {...}, "2027": {...}}; years after the newest DNR chart are computed by build.py).
struct Hours: Decodable {
    let big: [String: [[Int]]]
    let bird: [String: [[Int]]]

    static let byYear: [String: Hours] = {
        guard let url = Bundle.main.url(forResource: "hours", withExtension: "json"),
              let data = try? Data(contentsOf: url) else { return [:] }
        return (try? JSONDecoder().decode([String: Hours].self, from: data)) ?? [:]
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

/// Legal open/close for the calendar day (Wisconsin time) containing `day`, or nil past the last year in hours.json.
func window(on day: Date, _ spot: SpotIntent) -> (open: Date, close: Date)? {
    guard let hours = Hours.byYear[String(chicago.component(.year, from: day))],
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

// MARK: - Live Activity (Lock Screen banner + Dynamic Island), started by the app (LiveHunt.swift)

/// Two countdowns that iOS ticks on its own: to legal light, then to the end of shooting hours.
/// The view can't change after it's started, so both rows are always shown.
struct HuntRows: View {
    let s: HuntAttributes.ContentState
    var beforeOpen: Bool { s.started < s.open }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Legal light \(clock(s.open))")
                Spacer()
                if beforeOpen {
                    Text(timerInterval: s.started...s.open, countsDown: true)
                        .monospacedDigit().multilineTextAlignment(.trailing).frame(width: 96, alignment: .trailing)
                } else {
                    Text("Legal now").bold().foregroundStyle(blaze)
                }
            }
            HStack {
                Text("Shooting ends \(clock(s.close))")
                Spacer()
                // Starts at `started`, not `open`: a range that starts in the future shows its
                // full length frozen (9:48:00) until then, which reads as a stuck countdown.
                Text(timerInterval: s.started...s.close, countsDown: true)
                    .monospacedDigit().multilineTextAlignment(.trailing).frame(width: 96, alignment: .trailing)
            }
            ProgressView(timerInterval: s.open...s.close, countsDown: false, label: { EmptyView() },
                         currentValueLabel: { EmptyView() })
                .tint(blaze)
        }
        .font(.subheadline.weight(.semibold))
    }
}

/// Countdown to whichever comes next when the banner started (compact Dynamic Island).
struct NextTimer: View {
    let s: HuntAttributes.ContentState
    var body: some View {
        Text(timerInterval: s.started...(s.started < s.open ? s.open : s.close), countsDown: true)
            .monospacedDigit().multilineTextAlignment(.trailing).frame(maxWidth: 64)
    }
}

struct HuntLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: HuntAttributes.self) { ctx in
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("WI Hours").font(.caption.bold()).foregroundStyle(blaze)
                    Spacer()
                    Text(ctx.attributes.spot).font(.caption).lineLimit(1).minimumScaleFactor(0.7)
                }
                HuntRows(s: ctx.state)
            }
            .padding(16)
            .foregroundStyle(.white)
            .activityBackgroundTint(night)
            .activitySystemActionForegroundColor(.white)
        } dynamicIsland: { ctx in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Text("WI Hours").font(.caption.bold()).foregroundStyle(blaze)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    Text(ctx.attributes.spot).font(.caption2).lineLimit(1).minimumScaleFactor(0.7)
                }
                DynamicIslandExpandedRegion(.bottom) {
                    HuntRows(s: ctx.state)
                }
            } compactLeading: {
                Image(systemName: "scope").foregroundStyle(blaze)
            } compactTrailing: {
                NextTimer(s: ctx.state)
            } minimal: {
                Image(systemName: "scope").foregroundStyle(blaze)
            }
        }
    }
}

@main
struct WIHoursBundle: WidgetBundle {
    var body: some Widget {
        WIHoursWidget()
        HuntLiveActivity()
    }
}
