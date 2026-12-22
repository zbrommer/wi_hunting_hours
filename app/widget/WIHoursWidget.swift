// WI Shooting Hours Lock Screen / Home Screen widget (iOS 17+).
// Shows today's legal shooting hours for a chosen hunt type, area and zone, with a countdown that iOS
// ticks by itself (Text(timerInterval:)), so no server or app launch is needed. The views are in HuntViews.swift.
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
    static let typeDisplayRepresentation: TypeDisplayRepresentation = "Hunting for"
    static let caseDisplayRepresentations: [HuntKind: DisplayRepresentation] = [
        .big: "Deer, bear, small game & fall turkey",
        .bird: "Waterfowl & spring turkey",
    ]
    var short: String { self == .big ? "Deer" : "Waterfowl" }
}

enum Area: String, AppEnum {
    case north = "N", south = "S"
    static let typeDisplayRepresentation: TypeDisplayRepresentation = "Area"
    static let caseDisplayRepresentations: [Area: DisplayRepresentation] = [
        .north: "Northern", .south: "Southern",
    ]
}

enum Zone: String, AppEnum {
    case a = "A", b = "B", c = "C", d = "D", e = "E", f = "F"
    static let typeDisplayRepresentation: TypeDisplayRepresentation = "Zone"
    static let caseDisplayRepresentations: [Zone: DisplayRepresentation] = [
        .a: "A (east of 88°)", .b: "B (88°–89°)", .c: "C (89°–90°)",
        .d: "D (90°–91°)", .e: "E (91°–92°)", .f: "F (west of 92°)",
    ]
    /// Minutes added to the Zone A chart times.
    var offset: Int { ["A": 0, "B": 4, "C": 8, "D": 12, "E": 16, "F": 20][rawValue]! }
}

struct SpotIntent: WidgetConfigurationIntent {
    static let title: LocalizedStringResource = "Your spot"
    static let description = IntentDescription("Pick the hunt type, area and zone to show.")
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
    c.timeZone = chicagoZone
    return c
}()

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

/// What the widget shows at one moment (WidgetModel and the views are in HuntViews.swift).
func status(at now: Date, _ spot: SpotIntent) -> WidgetModel {
    let spotLine = "Zone \(spot.zone.rawValue) · \(spot.kind.short)"
    guard let today = window(on: now, spot) else {
        return WidgetModel(phase: .noData, date: now, line: "Update WI Shooting Hours for the new year",
                           inline: "Update WI Shooting Hours", spotLine: spotLine)
    }
    let range = "\(clock(today.open)) – \(clock(today.close))"
    if now < today.open {
        let yesterday = window(on: chicago.date(byAdding: .day, value: -1, to: now)!, spot)
        return WidgetModel(phase: .waiting, date: now, target: today.open, open: today.open, close: today.close,
                           ringFrom: yesterday?.close ?? chicago.startOfDay(for: now), line: range,
                           inline: "Legal \(clock(today.open)) · Zone \(spot.zone.rawValue)", spotLine: spotLine)
    }
    if now < today.close {
        let last = now >= today.close.addingTimeInterval(-30 * 60)
        return WidgetModel(phase: last ? .lastLight : .legal, date: now, target: today.close, open: today.open,
                           close: today.close, line: "until \(clock(today.close))",
                           inline: "Legal until \(clock(today.close))", spotLine: spotLine)
    }
    guard let next = window(on: chicago.date(byAdding: .day, value: 1, to: now)!, spot) else {
        return WidgetModel(phase: .noData, date: now, line: "Ended \(clock(today.close))",
                           inline: "Closed for today", spotLine: spotLine)
    }
    return WidgetModel(phase: .tomorrow, date: now, target: next.open, open: next.open, close: next.close,
                       ringFrom: today.close, line: "Tomorrow \(clock(next.open)) – \(clock(next.close))",
                       inline: "Legal \(clock(next.open)) tomorrow", spotLine: spotLine)
}

// MARK: - Timeline

struct Entry: TimelineEntry {
    let date: Date
    let spot: SpotIntent
    let status: WidgetModel
}

struct Provider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> Entry {
        let spot = SpotIntent()
        return Entry(date: .now, spot: spot, status: status(at: .now, spot))
    }

    func snapshot(for spot: SpotIntent, in context: Context) async -> Entry {
        Entry(date: .now, spot: spot, status: status(at: .now, spot))
    }

    /// One entry now, then one at every open, last-30-minutes start, close and midnight for the next 3 days
    /// (Countdown stops at 0:00, so an entry exactly at each boundary flips the text).
    func timeline(for spot: SpotIntent, in context: Context) async -> Timeline<Entry> {
        let now = Date.now
        var times = [now]
        for i in 0...3 {
            let day = chicago.date(byAdding: .day, value: i, to: now)!
            times.append(chicago.startOfDay(for: day))
            if let w = window(on: day, spot) { times += [w.open, w.close.addingTimeInterval(-30 * 60), w.close] }
        }
        let entries = Set(times.filter { $0 >= now }).sorted().map { Entry(date: $0, spot: spot, status: status(at: $0, spot)) }
        return Timeline(entries: entries, policy: .atEnd)
    }
}

// MARK: - Views

struct WIHoursView: View {
    @Environment(\.widgetFamily) var family
    @Environment(\.showsWidgetContainerBackground) var showsBackground  // false in StandBy / iPad Lock Screen
    @Environment(\.widgetRenderingMode) var renderingMode                // .accented on tinted / clear Home Screens
    let entry: Entry

    var look: WidgetLook {
        renderingMode != .fullColor ? .tinted : showsBackground ? .filled : .bare
    }

    var face: WidgetFace {
        switch family {
        case .accessoryInline: return .inline
        case .accessoryCircular: return .circular
        case .accessoryRectangular: return .rectangular
        default: return .small
        }
    }

    var body: some View {
        WidgetFaceView(face: face, m: entry.status, look: look).containerBackground(for: .widget) { background }
    }

    @ViewBuilder var background: some View {
        switch family {
        case .systemSmall: WidgetFaceView.smallBackground(entry.status)
        case .accessoryCircular: AccessoryWidgetBackground()
        default: Color.clear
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
// Only the timers move by themselves. staleDate is the next boundary (legal light, close − 30 min or close);
// when it passes iOS redraws with context.isStale and the headline moves on one phase (HuntAttributes.swift).

// iOS 18+ also gets the small family (.supplementalActivityFamilies([.small])): CarPlay (iOS 26) and the Apple Watch
// Smart Stack draw SmallActivityView instead of the compact island pair. Both are iOS 18 API and the extension
// supports iOS 17, and WidgetBundleBuilder has no `else`, so main() picks one of two bundles at launch.

/// The Lock Screen banner (and, before iOS 18, every content surface).
struct HuntBanner: View {
    let ctx: ActivityViewContext<HuntAttributes>
    var body: some View {
        BannerView(a: ctx.attributes, s: ctx.state, phase: ctx.state.display(isStale: ctx.isStale))
            .activityBackgroundTint(ctx.state.night ? nightBack : spruce)
            .activitySystemActionForegroundColor(ctx.state.night ? nightInk : .white)
    }
}

/// .small (CarPlay, Apple Watch) gets the glanceable view; .medium (Lock Screen) keeps the banner.
@available(iOS 18.0, *)
struct HuntActivityContent: View {
    let ctx: ActivityViewContext<HuntAttributes>
    @Environment(\.activityFamily) private var family
    @Environment(\.colorScheme) private var scheme
    var body: some View {
        switch family {
        case .small:
            SmallActivityView(a: ctx.attributes, s: ctx.state, phase: ctx.state.display(isStale: ctx.isStale))
                .activityBackgroundTint(SmallActivityView.background(scheme, night: ctx.state.night))
                .activitySystemActionForegroundColor(ctx.state.night ? nightInk : scheme == .dark ? .white : spruce)
        default:
            HuntBanner(ctx: ctx)
        }
    }
}

func huntIsland(_ ctx: ActivityViewContext<HuntAttributes>) -> DynamicIsland {
    let s = ctx.state, p = s.display(isStale: ctx.isStale)
    return DynamicIsland {
        DynamicIslandExpandedRegion(.leading) { IslandExpandedLeading(s: s, phase: p) }
        DynamicIslandExpandedRegion(.trailing) { IslandExpandedTrailing(s: s, phase: p) }
        DynamicIslandExpandedRegion(.bottom) { IslandExpandedBottom(a: ctx.attributes, s: s, phase: p) }
    } compactLeading: {
        IslandCompactLeading(phase: p, night: s.night)
    } compactTrailing: {
        IslandCompactTrailing(s: s, phase: p)
    } minimal: {
        IslandMinimal(s: s, phase: p)
    }
    .keylineTint(s.night ? nightFill : blaze)
}

/// iOS 17: banner + Dynamic Island.
struct HuntLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: HuntAttributes.self) { ctx in
            HuntBanner(ctx: ctx)
        } dynamicIsland: { ctx in
            huntIsland(ctx)
        }
    }
}

/// iOS 18+: the same, plus the small family for CarPlay and the Apple Watch Smart Stack.
@available(iOS 18.0, *)
struct HuntLiveActivitySmall: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: HuntAttributes.self) { ctx in
            HuntActivityContent(ctx: ctx)
        } dynamicIsland: { ctx in
            huntIsland(ctx)
        }
        .supplementalActivityFamilies([.small])
    }
}

// Keep the two bundles in step: the same widgets in the same order, apart from the Live Activity type
// (HuntLiveActivity / HuntLiveActivitySmall). check.py checks it; a widget added to one only is missing on the other iOS.
struct WIHoursBundle: WidgetBundle {
    var body: some Widget {
        WIHoursWidget()
        HuntLiveActivity()
    }
}

// Keep in step with WIHoursBundle (see above).
@available(iOS 18.0, *)
struct WIHoursBundleSmall: WidgetBundle {
    var body: some Widget {
        WIHoursWidget()
        HuntLiveActivitySmall()
    }
}

/// Exactly one bundle runs, so HuntAttributes has exactly one ActivityConfiguration on every iOS version.
@main
enum WIHoursExtension {
    @MainActor static func main() {
        if #available(iOS 18.0, *) {
            WIHoursBundleSmall.main()
        } else {
            WIHoursBundle.main()
        }
    }
}
