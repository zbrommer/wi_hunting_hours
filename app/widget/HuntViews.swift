// The Lock Screen / Dynamic Island / widget views, built from plain values (HuntAttributes, its ContentState,
// a HuntPhase, WidgetModel) so the same structs draw the real widget extension (WIHoursWidget.swift) and the
// CI preview renderer (app/preview, .github/workflows/widget-preview.yml).
// Only timer views move without the app: Countdown (Text(timerInterval:)), TimerBar and Ring
// (ProgressView(timerInterval:)). Everything else is drawn once per render.
import SwiftUI
import UIKit
import WidgetKit

// MARK: - Brand and colors

enum Brand {
    /// The name shown on the Lock Screen banner and wherever else the views name the app. Change it here only.
    static let name = "WI Shooting Hours"
}

let spruce = Color(red: 0x13 / 255, green: 0x20 / 255, blue: 0x1B / 255)  // background, text on blaze
let blaze = Color(red: 1, green: 0x5F / 255, blue: 0)                   // legal time only
let flare = Color(red: 1, green: 0x8A / 255, blue: 0x3D / 255)          // brand word, "Legal until", teal
let ink2 = Color.white.opacity(0.72)                                    // secondary text

// Night mode (i7): dim red on black, the page's own night colors (root.night in src/template.html: --bg, --ink, --mute,
// and #b4250f, its bar fill; check.py keeps them equal), so a 5 AM Lock Screen doesn't cost the hunter's night vision.
let nightBack = Color.black
let nightInk = Color(red: 0xE8 / 255, green: 0x55 / 255, blue: 0x3F / 255)    // text, countdown (5.8:1 on black)
let nightQuiet = Color(red: 0xD0 / 255, green: 0x46 / 255, blue: 0x32 / 255)  // secondary text (4.6:1)
let nightFill = Color(red: 0xB4 / 255, green: 0x25 / 255, blue: 0x0F / 255)   // the legal stretch, keyline

/// The colors of the Lock Screen banner and the Dynamic Island: the day look, or Night mode. Only colors differ: the
/// words, times and phases are the same in both. Red has no blaze / white split, so before legal light the night sun is
/// an outline (`outlineSun`) and it fills in at legal light.
struct ActivityColors {
    var ink = Color.white, quiet = ink2, hot = blaze, warm = flare
    var sun = blaze, sunWaiting = Color.white, horizon = flare, outlineSun = false
    var wait = Color.white, geese = Color.white.opacity(0.5), legal = blaze, last = flare    // step track segments
    var nodeOn = Color.white, nodeOff = Color.white.opacity(0.5), ringTrack = Color.primary.opacity(0.25)
    static let day = ActivityColors()
    static let night = ActivityColors(ink: nightInk, quiet: nightQuiet, hot: nightInk, warm: nightInk,
                                      sun: nightInk, sunWaiting: nightInk, horizon: nightQuiet, outlineSun: true,
                                      wait: nightQuiet, geese: nightInk.opacity(0.4), legal: nightFill, last: nightInk,
                                      nodeOn: nightInk, nodeOff: nightInk.opacity(0.5), ringTrack: nightInk.opacity(0.25))
    static func of(night: Bool) -> ActivityColors { night ? .night : .day }
}

// MARK: - Clock text (always Wisconsin time; the charts are local clock time)

let chicagoZone = TimeZone(identifier: "America/Chicago")!

// Shared, read-only formatters: never changed after setup, so formatting from any thread is safe (Apple: iOS 7+).
// The SDK marks Formatter Sendable, so a plain global let is fine (no nonisolated(unsafe) needed).
private func fmt(_ f: String) -> DateFormatter {
    let d = DateFormatter()
    d.timeZone = chicagoZone
    d.locale = Locale(identifier: "en_US")
    d.dateFormat = f
    return d
}
private let clockFmt = fmt("h:mm a"), dayFmt = fmt("EEE")

func clock(_ d: Date) -> String { clockFmt.string(from: d) }        // "6:49 AM"
func shortClock(_ d: Date) -> String { String(clock(d).dropLast(3)) }  // "6:49"
func ampm(_ d: Date) -> String { String(clock(d).suffix(2)) }          // "AM"
func weekday(_ d: Date) -> String { dayFmt.string(from: d) }           // "Tue"

// MARK: - Dynamic Type
// Text uses text styles where one has the same default size (.footnote 13, .subheadline 15, .title2 22 ...), else
// scaledFont, so everything grows with the reader's text size. Each surface caps the size where its fixed space
// would clip (TypeCap). A view that reads dynamicTypeSize itself (for scaledFont) sees the size before its own
// .dynamicTypeSize cap, so it passes min(dts, cap). Above the default size the step track drops its time labels
// (the same times are in the text above it) so the banner and expanded island stay within iOS's height.

enum TypeCap {
    static let banner = DynamicTypeSize.xLarge           // Lock Screen banner: iOS gives it at most 160 pt of height
    static let widget = DynamicTypeSize.xxLarge          // Home small and Lock Screen widgets: fixed size
    static let island = DynamicTypeSize.xLarge           // expanded Dynamic Island
    static let compact = DynamicTypeSize.large           // compact / minimal island: a fixed slot beside the camera
    static let small = DynamicTypeSize.large             // small activity (CarPlay, Apple Watch Smart Stack): fixed slot
}

/// A system font of `size` points at the default text size that scales with Dynamic Type like `style`
/// (for sizes no text style has: 14, 19, 26, 40). Pass the view's @Environment(\.dynamicTypeSize).
func scaledFont(_ size: CGFloat, _ style: UIFont.TextStyle, _ dts: DynamicTypeSize,
                weight: Font.Weight = .regular, design: Font.Design = .default) -> Font {
    let traits = UITraitCollection(preferredContentSizeCategory: contentSize(dts))
    return .system(size: UIFontMetrics(forTextStyle: style).scaledValue(for: size, compatibleWith: traits),
                   weight: weight, design: design)
}

private func contentSize(_ d: DynamicTypeSize) -> UIContentSizeCategory {
    switch d {
    case .xSmall: return .extraSmall
    case .small: return .small
    case .medium: return .medium
    case .large: return .large
    case .xLarge: return .extraLarge
    case .xxLarge: return .extraExtraLarge
    case .xxxLarge: return .extraExtraExtraLarge
    case .accessibility1: return .accessibilityMedium
    case .accessibility2: return .accessibilityLarge
    case .accessibility3: return .accessibilityExtraLarge
    case .accessibility4: return .accessibilityExtraExtraLarge
    case .accessibility5: return .accessibilityExtraExtraExtraLarge
    @unknown default: return .large
    }
}

// MARK: - Spoken durations ("1 hour, 7 minutes", never "1:07:23")

private func wordsFmt(_ units: NSCalendar.Unit) -> DateComponentsFormatter {
    let f = DateComponentsFormatter()
    f.unitsStyle = .full
    var cal = Calendar(identifier: .gregorian)
    cal.locale = Locale(identifier: "en_US")
    f.calendar = cal
    f.allowedUnits = units
    return f
}
// One fixed formatter per unit set (never changed after setup, so safe to share; see clockFmt).
private let hmWords = wordsFmt([.hour, .minute]), secWords = wordsFmt([.second])

/// "1 hour, 7 minutes" / "45 seconds".
func durationWords(_ seconds: TimeInterval) -> String {
    let s = max(0, seconds.rounded())
    return (s >= 60 ? hmWords : secWords).string(from: s) ?? ""
}

/// What VoiceOver says for a countdown to `target` in the frozen CI previews ("1 hour, 7 minutes").
/// On the phone there is no custom label: a relative-date Text as an accessibility label made
/// WidgetKit drop every real entry and leave the widgets on the redacted placeholder (build 281, board q9), so
/// VoiceOver reads the live timer itself, as in 1.1.2. Accessibility labels in widget / Live Activity views must be
/// plain strings.
func spokenLeft(_ target: Date, frozen: Date) -> String {
    durationWords(target.timeIntervalSince(frozen))
}

/// A spoken phase line without its trailing ", in" (used where no countdown follows it).
func withoutIn(_ s: String) -> String { s.hasSuffix(", in") ? String(s.dropLast(4)) : s }

/// a...b, never inverted (an inverted ClosedRange traps).
func span(_ a: Date, _ b: Date) -> ClosedRange<Date> { a...max(a, b) }

// MARK: - Timer views (frozen at a fixed moment only in the CI previews)

private struct FrozenNowKey: EnvironmentKey { static let defaultValue: Date? = nil }
extension EnvironmentValues {
    /// Set only by the preview renderer, so snapshots show fixed sample times. nil on the phone: timers run.
    var frozenNow: Date? {
        get { self[FrozenNowKey.self] }
        set { self[FrozenNowKey.self] = newValue }
    }
}

private func fraction(_ r: ClosedRange<Date>, at t: Date, countsDown: Bool) -> Double {
    let len = r.upperBound.timeIntervalSince(r.lowerBound)
    let v = len > 0 ? min(max(t.timeIntervalSince(r.lowerBound) / len, 0), 1) : 1
    return countsDown ? 1 - v : v
}

/// Self-ticking countdown to the end of `range`; it stops at 0:00 (unlike style: .timer, which counts back up).
struct Countdown: View {
    let range: ClosedRange<Date>
    @Environment(\.frozenNow) private var frozen
    var body: some View {
        if let f = frozen {
            // Preview only: the time left at `f`, in the timer's own h:mm:ss / m:ss format
            // (pauseTime shows the time elapsed instead, so it can't be used for this).
            let left = Int(max(0, range.upperBound.timeIntervalSince(max(f, range.lowerBound))).rounded())
            Text(left >= 3600 ? String(format: "%d:%02d:%02d", left / 3600, left / 60 % 60, left % 60)
                              : String(format: "%d:%02d", left / 60, left % 60))
                .monospacedDigit()
                .accessibilityLabel(spokenLeft(range.upperBound, frozen: f))
        } else {
            // VoiceOver gets words, not the digits ("1 hour, 7 minutes").
            // No accessibilityLabel here: see spokenLeft (q9). VoiceOver reads the live timer.
            Text(timerInterval: range, countsDown: true).monospacedDigit()
        }
    }
}

/// Self-filling linear bar.
struct TimerBar: View {
    let range: ClosedRange<Date>
    var countsDown = false
    var tint: Color? = nil
    @Environment(\.frozenNow) private var frozen
    var body: some View {
        Group {
            if let f = frozen {
                ProgressView(value: fraction(range, at: f, countsDown: countsDown))
            } else {
                ProgressView(timerInterval: range, countsDown: countsDown,
                             label: { EmptyView() }, currentValueLabel: { EmptyView() })
            }
        }
        .progressViewStyle(.linear)
        .tint(tint)
    }
}

/// Self-filling ring (Dynamic Island minimal, circular widget). Outside widgets iOS draws a determinate
/// circular ProgressView as a spinner, so the frozen preview draws the ring itself.
struct Ring: View {
    let range: ClosedRange<Date>
    var countsDown = false
    var tint: Color? = nil
    var width: CGFloat = 3
    var track = Color.primary.opacity(0.25)  // frozen previews only: iOS draws the live ring's track itself
    @Environment(\.frozenNow) private var frozen
    var body: some View {
        if let f = frozen {
            ZStack {
                Circle().stroke(track, lineWidth: width)
                Circle().trim(from: 0, to: fraction(range, at: f, countsDown: countsDown))
                    .stroke(tint ?? .primary, style: StrokeStyle(lineWidth: width, lineCap: .round))
                    .rotationEffect(.degrees(-90))
            }
            .padding(width / 2)
        } else {
            ProgressView(timerInterval: range, countsDown: countsDown,
                         label: { EmptyView() }, currentValueLabel: { EmptyView() })
                .progressViewStyle(.circular)
                .tint(tint)
        }
    }
}

// MARK: - Brand mark: the app icon's half sun on the horizon (tools/make_icons.py)

struct SunMark: View {
    var w: CGFloat = 20
    var sun: Color = blaze
    var horizon: Color = flare
    var outline = false  // Night mode before legal light: an empty sun (shape, not hue, tells it from legal)
    var body: some View {
        let d = w * 0.65
        VStack(spacing: 0) {
            Group {
                if outline { Circle().strokeBorder(sun, lineWidth: max(1.5, w * 0.075)) } else { Circle().fill(sun) }
            }
            .frame(width: d, height: d)
                .frame(width: d, height: d / 2, alignment: .top).clipped()  // top half only
            Capsule().fill(horizon).frame(width: w, height: max(1.5, w * 0.075))
        }
        .accessibilityHidden(true)
    }
}

// MARK: - Live Activity copy

@available(iOS 16.1, *)
extension HuntAttributes {
    var kindName: String { kind == "bird" ? "Waterfowl & spring turkey" : "Deer & small game" }
    var kindShort: String { kind == "bird" ? "Waterfowl & turkey" : "Deer & small game" }
    var areaName: String { area == "S" ? "Southern" : area == "N" ? "Northern" : "" }
    /// "Eau Claire" / "Near Eau Claire", else "Northern"; then the zone goes after it.
    var placeOrArea: String { place.isEmpty ? (areaName.isEmpty ? spot : areaName) : place }
    var spotShort: String { zone.isEmpty ? placeOrArea : "\(placeOrArea) · Zone \(zone)" }
}

@available(iOS 16.1, *)
extension HuntAttributes.ContentState {
    var teal: Bool { tealOpen != nil }
    /// The headline countdown's range: to legal light while waiting, else to close (lower bound already past).
    func heroRange(_ p: HuntPhase) -> ClosedRange<Date> {
        p == .waiting ? span(started, legalOpen) : span(legalOpen, close)
    }
    func target(_ p: HuntPhase) -> Date { p == .waiting ? legalOpen : close }
    /// What to paint with: Night mode's dim red, or the day colors.
    var colors: ActivityColors { .of(night: night) }
    /// The banner headline label. The legal phase names its end instead of saying "now": one activity gets one redraw
    /// (staleDate), so a banner started before legal light can still show this text after close, with the countdown at
    /// 0:00, and "Legal now" would then be false (i5). `large` (text bigger than the default) uses shorter words so it fits (QA i11).
    func label(_ p: HuntPhase, large: Bool = false) -> String {
        switch p {
        case .waiting:
            if tomorrow { return large ? (teal ? "Tomorrow · teal" : "Tomorrow") : teal ? "Tomorrow · teal legal in" : "Tomorrow · legal light in" }
            return teal ? "Teal legal in" : "Legal light in"
        case .legal: return large ? "Ends in" : "Legal until \(clock(close))"
        case .lastLight: return "Last light · ends in"
        case .closed: return "Shooting hours ended"
        }
    }
    /// The small activity's label (CarPlay, Apple Watch): the banner's long wording, "Starts tomorrow in" overnight.
    func smallLabel(_ p: HuntPhase) -> String {
        if p == .waiting && tomorrow { return teal ? "Teal tomorrow in" : "Starts tomorrow in" }
        return label(p)
    }
    func shortLabel(_ p: HuntPhase) -> String {
        switch p {
        case .waiting: return teal ? "Teal in" : "Legal in"
        case .legal: return "Legal to \(shortClock(close))"
        case .lastLight: return "Last light"
        case .closed: return "Ended"
        }
    }
    /// What VoiceOver says before the countdown.
    func spoken(_ p: HuntPhase) -> String {
        switch p {
        case .waiting: return "\(tomorrow ? "Tomorrow, " : "")\(teal ? "teal " : "")legal light at \(clock(legalOpen)), in"
        case .legal: return "Legal until \(clock(close)). Shooting hours end, in"
        case .lastLight: return "Last light. Shooting hours end at \(clock(close)), in"
        case .closed: return "Shooting hours ended at \(clock(close))"
        }
    }
}

// MARK: - Step track: wait → (teal) → legal → last 30 min, each segment its own self-filling bar

/// Places each label centered under its anchor (a fraction of the width), kept inside the row and apart.
struct AnchorRow: Layout {
    var anchors: [CGFloat]
    var gap: CGFloat = 10
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        CGSize(width: proposal.width ?? 300,
               height: subviews.map { $0.sizeThatFits(.unspecified).height }.max() ?? 0)
    }
    func placeSubviews(in b: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let w = subviews.map { $0.sizeThatFits(.unspecified).width }
        var x = subviews.indices.map { i in min(max(anchors[i] * b.width - w[i] / 2, 0), b.width - w[i]) }
        for i in x.indices.dropFirst() { x[i] = max(x[i], x[i - 1] + w[i - 1] + gap) }
        for i in x.indices.reversed() {
            x[i] = min(x[i], i == x.count - 1 ? b.width - w[i] : x[i + 1] - gap - w[i])
        }
        for i in subviews.indices {
            subviews[i].place(at: CGPoint(x: b.minX + max(0, x[i]), y: b.minY), proposal: .unspecified)
        }
    }
}

@available(iOS 16.1, *)
struct StepTrack: View {
    let s: HuntAttributes.ContentState
    let phase: HuntPhase
    var bg: Color = spruce  // node rings match the background
    @Environment(\.frozenNow) private var frozen
    @Environment(\.dynamicTypeSize) private var dts

    var showWait: Bool { s.started < s.open }
    var c: ActivityColors { s.colors }
    var fWait: CGFloat { showWait ? 0.26 : 0 }
    var fTeal: CGFloat { s.teal ? 0.09 : 0 }
    let fLast: CGFloat = 0.18

    var body: some View {
        let now = frozen ?? Date()
        VStack(spacing: 3) {
            GeometryReader { g in
                let W = g.size.width
                ZStack(alignment: .leading) {
                    HStack(spacing: 0) {
                        if showWait { seg(span(s.started, s.open), W * fWait, c.wait) }
                        if let t = s.tealOpen { seg(span(s.open, t), W * fTeal, c.geese) }
                        seg(span(s.legalOpen, s.lastStart), W * (1 - fWait - fTeal - fLast), c.legal)
                        seg(span(s.lastStart, s.close), W * fLast, c.last)
                    }
                    ForEach(nodes(now), id: \.x) { n in
                        ZStack {
                            Circle().fill(bg).frame(width: 12, height: 12)
                            Circle().fill(n.c).frame(width: 8, height: 8)
                        }
                        .position(x: min(max(n.x * W, 6), W - 6), y: 6)
                    }
                }
            }
            .frame(height: 12)
            if dts <= .large { labels }
        }
        .accessibilityHidden(true)
    }

    struct Node { let x: CGFloat; let c: Color }
    func nodes(_ now: Date) -> [Node] {
        let dot = { (d: Date) in d <= now ? c.nodeOn : c.nodeOff }
        var n = [Node(x: 0, c: c.nodeOn)]
        if showWait { n.append(Node(x: fWait, c: dot(s.open))) }
        if let t = s.tealOpen { n.append(Node(x: fWait + fTeal, c: dot(t))) }
        n.append(Node(x: 1 - fLast, c: phase >= .lastLight ? c.hot : dot(s.lastStart)))
        n.append(Node(x: 1, c: dot(s.close)))
        return n
    }

    func seg(_ r: ClosedRange<Date>, _ w: CGFloat, _ c: Color) -> some View {
        TimerBar(range: r, tint: c).scaleEffect(x: 1, y: 1.5).frame(width: max(w, 0))
    }

    var labels: some View {
        var items: [(CGFloat, String, Color)] = []
        if let t = s.tealOpen {
            items.append((fWait, shortClock(s.open), c.quiet))
            items.append((fWait + fTeal, "\(shortClock(t)) teal", c.warm))
        } else {
            items.append((fWait, clock(s.legalOpen), c.quiet))
        }
        if phase == .legal || phase == .lastLight { items.append((1 - fLast, shortClock(s.lastStart), c.quiet)) }
        items.append((1, clock(s.close), c.quiet))
        return AnchorRow(anchors: items.map(\.0)) {
            ForEach(items.indices, id: \.self) { i in
                Text(items[i].1).foregroundStyle(items[i].2).lineLimit(1).fixedSize()
            }
        }
        .font(.caption.weight(.semibold).monospacedDigit())
    }
}

// MARK: - Lock Screen banner

@available(iOS 16.1, *)
struct BannerView: View {
    let a: HuntAttributes
    let s: HuntAttributes.ContentState
    let phase: HuntPhase
    @Environment(\.isLuminanceReduced) private var dim
    @Environment(\.dynamicTypeSize) private var dts

    // Always-On dims the day colors; Night mode is dim enough already.
    var c: ActivityColors { s.colors }
    var white: Color { dim && !s.night ? .white.opacity(0.8) : c.ink }
    var hot: Color { dim && !s.night ? flare.opacity(0.8) : c.hot }
    var on: Bool { phase == .legal || phase == .lastLight }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 7) {
                SunMark(w: 20, sun: c.sun, horizon: c.horizon, outline: c.outlineSun && phase == .waiting)
                Text(Brand.name).font(.footnote.weight(.semibold)).foregroundStyle(c.warm)
                    .lineLimit(1).fixedSize().layoutPriority(2)  // the place text truncates first
                Spacer(minLength: 8)
                Text(a.spotShort).font(.footnote.weight(.medium)).foregroundStyle(c.quiet)
                    .lineLimit(1).truncationMode(.middle)
            }
            .frame(minHeight: 18)

            HStack(alignment: .lastTextBaseline) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(s.label(phase, large: dts > .large)).font(.subheadline.weight(.semibold))
                        .foregroundStyle(on ? c.warm : c.quiet).lineLimit(1)
                        .accessibilityLabel(s.spoken(phase))
                    hero
                }
                .layoutPriority(1)
                Spacer(minLength: 8)
                VStack(alignment: .trailing, spacing: 1) {
                    if phase != .closed {
                        (Text(shortClock(s.target(phase))).font(.system(.title2, design: .rounded).weight(.semibold))
                            + Text(" " + ampm(s.target(phase))).font(.subheadline.weight(.semibold)))
                            .monospacedDigit().foregroundStyle(white)
                            .accessibilityHidden(true)
                    }
                    Text(sub).font(.footnote.weight(.medium))
                        .foregroundStyle(phase == .waiting && s.teal ? c.warm : c.quiet)
                        .multilineTextAlignment(.trailing).lineLimit(2)
                }
                .fixedSize()
            }
            .accessibilityElement(children: .combine)
            .padding(.top, 8)

            StepTrack(s: s, phase: phase, bg: s.night ? nightBack : spruce).padding(.top, 10)
        }
        // 10 pt at the bottom (not 14) keeps the default-size banner near 156 pt, under iOS's 160 pt (QA i11).
        .padding(.horizontal, 14).padding(.top, 14).padding(.bottom, 10)
        .foregroundStyle(white)
        .dynamicTypeSize(...TypeCap.banner)
    }

    @ViewBuilder var hero: some View {
        let font = scaledFont(40, .largeTitle, min(dts, TypeCap.banner), weight: .bold, design: .rounded)
        if phase == .closed {
            // Static close time in Wisconsin time (style: .time would use the phone's zone), with a small AM/PM.
            (Text(shortClock(s.close)).font(font) + Text(" " + ampm(s.close)).font(.headline))
                .monospacedDigit().foregroundStyle(c.quiet).lineLimit(1).minimumScaleFactor(0.7)
        } else {
            Countdown(range: s.heroRange(phase)).font(font).lineLimit(1).minimumScaleFactor(0.7)
                .foregroundStyle(phase == .lastLight ? hot : white)
        }
    }

    var sub: String {
        switch phase {
        case .waiting:
            if s.teal { return "Geese & others \(shortClock(s.open))" }
            if s.tomorrow {
                return s.endedToday.map { "\(weekday(s.legalOpen)) · today ended \(shortClock($0))" } ?? weekday(s.legalOpen)
            }
            return a.kindName
        case .legal, .lastLight: return "end of shooting"
        case .closed: return "Open \(Brand.name)\nfor tomorrow"
        }
    }
}

// MARK: - Dynamic Island

@available(iOS 16.1, *)
struct IslandCompactLeading: View {
    let phase: HuntPhase
    var night = false
    var body: some View {
        let c = ActivityColors.of(night: night), waiting = phase == .waiting
        SunMark(w: 24, sun: waiting ? c.sunWaiting : c.sun, horizon: c.horizon, outline: c.outlineSun && waiting)
            .padding(.leading, 2)
    }
}

@available(iOS 16.1, *)
struct IslandCompactTrailing: View {
    let s: HuntAttributes.ContentState
    let phase: HuntPhase
    @Environment(\.dynamicTypeSize) private var dts
    var body: some View {
        Group {
            if phase == .closed {
                Text(shortClock(s.close)).foregroundStyle(s.colors.quiet)
            } else if s.tomorrow && phase == .waiting {
                Text(shortClock(s.legalOpen)).foregroundStyle(s.colors.ink)  // no seconds overnight; "11:20:15" won't fit
            } else {
                Countdown(range: s.heroRange(phase)).foregroundStyle(phase == .waiting ? s.colors.ink : s.colors.hot)
            }
        }
        .font(scaledFont(14, .callout, min(dts, TypeCap.compact), weight: .semibold, design: .rounded).monospacedDigit())
        .lineLimit(1).minimumScaleFactor(0.8)
        .multilineTextAlignment(.trailing)
        .frame(maxWidth: 50, alignment: .trailing)
        .dynamicTypeSize(...TypeCap.compact)
    }
}

@available(iOS 16.1, *)
struct IslandMinimal: View {
    let s: HuntAttributes.ContentState
    let phase: HuntPhase
    @Environment(\.frozenNow) private var frozen
    var body: some View {
        let waiting = phase == .waiting, c = s.colors
        ZStack {
            Ring(range: s.heroRange(phase), countsDown: !waiting, tint: waiting ? c.sunWaiting : c.sun, track: c.ringTrack)
            SunMark(w: 12, sun: waiting ? c.sunWaiting : c.sun, horizon: c.horizon, outline: c.outlineSun && waiting)
        }
        .frame(width: 24, height: 24)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(phase == .closed ? s.spoken(phase)
                            : frozen.map { s.spoken(phase) + " " + spokenLeft(s.target(phase), frozen: $0) }
                                ?? withoutIn(s.spoken(phase)))
    }
}

@available(iOS 16.1, *)
struct IslandExpandedLeading: View {
    let s: HuntAttributes.ContentState
    let phase: HuntPhase
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            SunMark(w: 26, sun: s.colors.sun, horizon: s.colors.horizon, outline: s.colors.outlineSun && phase == .waiting)
            Text(s.shortLabel(phase)).font(.footnote.weight(.semibold))
                .foregroundStyle(phase == .waiting || phase == .closed ? s.colors.quiet : s.colors.warm).lineLimit(1)
        }
        .padding(.top, 4)
        .dynamicTypeSize(...TypeCap.island)
    }
}

@available(iOS 16.1, *)
struct IslandExpandedTrailing: View {
    let s: HuntAttributes.ContentState
    let phase: HuntPhase
    var body: some View {
        VStack(alignment: .trailing, spacing: 0) {
            Group {
                if phase == .closed {
                    Text(shortClock(s.close)).foregroundStyle(s.colors.quiet)
                } else {
                    Countdown(range: s.heroRange(phase)).foregroundStyle(phase == .lastLight ? s.colors.hot : s.colors.ink)
                }
            }
            .font(.system(.title, design: .rounded).weight(.bold)).lineLimit(1).minimumScaleFactor(0.7)
            .multilineTextAlignment(.trailing)
            Text(phase == .closed ? "ended" : "until \(clock(s.target(phase)))")
                .font(.caption.weight(.medium)).foregroundStyle(s.colors.quiet).lineLimit(1)
        }
        .accessibilityElement(children: .combine)
        .dynamicTypeSize(...TypeCap.island)
    }
}

@available(iOS 16.1, *)
struct IslandExpandedBottom: View {
    let a: HuntAttributes
    let s: HuntAttributes.ContentState
    let phase: HuntPhase
    var body: some View {
        VStack(spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                (Text(a.zone.isEmpty ? a.placeOrArea : "\(a.placeOrArea) · ")
                    + Text(a.zone.isEmpty ? "" : "Zone \(a.zone)").foregroundColor(s.colors.warm))
                    .font(.subheadline.weight(.semibold)).foregroundStyle(s.colors.ink)
                    .lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 8)
                Text(a.kindShort).font(.footnote.weight(.medium)).foregroundStyle(s.colors.quiet)
                    .lineLimit(1).fixedSize()
            }
            StepTrack(s: s, phase: phase, bg: .black)
        }
        .padding(.top, 6)
        .dynamicTypeSize(...TypeCap.island)
    }
}

// MARK: - Small activity: CarPlay and the Apple Watch Smart Stack (iOS 18+ draws it for activityFamily .small;
// without it CarPlay showed only the compact island pair). Read at a glance while driving: what the countdown is to,
// a big countdown, the day's open–close, the teal start on early-teal days, and the place and zone.
// CarPlay and the watch can draw it light or dark, so the colors follow colorScheme (blaze on a light platter is
// under 3:1, so light mode uses the darker blazeInk). Night mode is dim red on black in both, on a black backing of its
// own: CarPlay may put its card where activityBackgroundTint would go, and red on a light card is hard to read.

let paper = Color(red: 0xF6 / 255, green: 0xF2 / 255, blue: 0xE9 / 255)     // small activity, light background
let blazeInk = Color(red: 0xB3 / 255, green: 0x3F / 255, blue: 0)          // blaze for text on paper (5:1)

@available(iOS 16.1, *)
struct SmallActivityView: View {
    let a: HuntAttributes
    let s: HuntAttributes.ContentState
    let phase: HuntPhase
    /// Preview only (widget-preview's content probe): draw just this ViewThatFits step at its ideal size. nil on the phone.
    var only: Int? = nil
    @Environment(\.colorScheme) private var scheme
    @Environment(\.isLuminanceReduced) private var dim
    @Environment(\.dynamicTypeSize) private var dts

    static func background(_ scheme: ColorScheme, night: Bool = false) -> Color {
        night ? nightBack : scheme == .dark ? spruce : paper
    }
    var dark: Bool { scheme == .dark }
    var ink: Color { s.night ? nightInk : dark ? (dim ? .white.opacity(0.8) : .white) : spruce }
    var quiet: Color { s.night ? nightQuiet : dark ? ink2 : spruce.opacity(0.75) }
    var hot: Color { s.night ? nightInk : dark ? (dim ? flare.opacity(0.8) : blaze) : blazeInk }
    var warm: Color { s.night ? nightInk : dark ? (dim ? flare.opacity(0.8) : flare) : blazeInk }
    var on: Bool { phase == .legal || phase == .lastLight }

    /// Our own inset (IOS-CP1): CarPlay gives the small family no content margins, so without it the text sat on the
    /// card's left edge. 14 pt at the sides (the HIG's Live Activity margin), 8 pt top and bottom so the 78 pt CarPlay
    /// slots still fit the label, the countdown and the open – close row. widget-preview's margin probe checks it.
    static let inset = EdgeInsets(top: 8, leading: 14, bottom: 8, trailing: 14)

    /// The countdown's size steps for short slots (ViewThatFits in body).
    enum HeroSize { case full, smaller, smallest }

    /// The ViewThatFits steps, longest first (body tries them in order).
    static let steps = 5
    @ViewBuilder func step(_ i: Int) -> some View {
        switch i {
        case 0: lines(place: true)
        case 1: lines(place: false)
        case 2: lines(place: false, tealLine: false)
        case 3: lines(place: false, tealLine: false, hero: .smaller)
        default: lines(place: false, tealLine: false, hero: .smallest)
        }
    }

    var body: some View {
        // When the slot is short the place line goes first, then on teal mornings "Teal from X" takes the open–close
        // row (the countdown's target stays visible), then the countdown drops from 34 to 26 pt, then (78 pt CarPlay
        // slots) to 22 pt with caption-size label and range. The label, the countdown and the target time always stay.
        Group {
            if let i = only {
                step(i)
            } else {
                ViewThatFits(in: .vertical) {
                    step(0)
                    step(1)
                    step(2)
                    step(3)
                    step(4)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        .padding(Self.inset)
        .background(s.night ? nightBack : .clear)
        .foregroundStyle(ink)
        .dynamicTypeSize(...TypeCap.small)
    }

    func lines(place: Bool, tealLine: Bool = true, hero size: HeroSize = .full) -> some View {
        let tight = size == .smallest
        let small: Font = (tight ? Font.caption : .footnote).weight(.semibold)
        return VStack(alignment: .leading, spacing: tight ? 0 : 1) {
            Text(s.smallLabel(phase)).font(small)
                .foregroundStyle(on ? warm : quiet).lineLimit(1).minimumScaleFactor(0.8)
                .accessibilityLabel(s.spoken(phase))
            hero(size)
            if !tealLine, let t = tealStart {
                // Tight slot on a teal morning: the countdown's target (teal start) beats the open–close range.
                tealText(t, font: small)
            } else {
                Text("\(clock(s.open)) – \(clock(s.close))").font(small).monospacedDigit()
                    .lineLimit(1).minimumScaleFactor(0.8)
                    .accessibilityLabel("Shooting hours \(clock(s.open)) to \(clock(s.close))")
            }
            if tealLine, let t = tealStart { tealText(t) }
            if place {
                Text(a.spotShort).font(.caption.weight(.medium)).foregroundStyle(quiet)
                    .lineLimit(1).truncationMode(.middle)
            }
        }
        .accessibilityElement(children: .combine)
    }

    /// Teal start, only while counting down to it (once teal has started, or after close, it's old news).
    var tealStart: Date? { phase == .waiting ? s.tealOpen : nil }

    func tealText(_ t: Date, font: Font = .footnote.weight(.semibold)) -> some View {
        Text("Teal from \(clock(t))").font(font).monospacedDigit()
            .foregroundStyle(warm).lineLimit(1).minimumScaleFactor(0.8)
    }

    @ViewBuilder func hero(_ size: HeroSize) -> some View {
        let font: Font = switch size {
        case .full: scaledFont(34, .largeTitle, min(dts, TypeCap.small), weight: .bold, design: .rounded)
        case .smaller: scaledFont(26, .title1, min(dts, TypeCap.small), weight: .bold, design: .rounded)
        case .smallest: scaledFont(22, .title2, min(dts, TypeCap.small), weight: .bold, design: .rounded)
        }
        if phase == .closed {
            (Text(shortClock(s.close)).font(font) + Text(" " + ampm(s.close)).font(.headline))
                .monospacedDigit().foregroundStyle(quiet).lineLimit(1).minimumScaleFactor(0.6)
        } else {
            Countdown(range: s.heroRange(phase)).font(font).lineLimit(1).minimumScaleFactor(0.6)
                .foregroundStyle(on ? hot : ink)
        }
    }
}

// MARK: - Home and Lock Screen widgets

/// Everything a widget shows at one moment (built by status(at:) in WIHoursWidget.swift).
struct WidgetModel {
    enum Phase { case waiting, legal, lastLight, tomorrow, noData }
    var phase: Phase
    var date: Date             // the timeline entry's date
    var target: Date?          // countdown target
    var open: Date?            // the window shown (today's, or tomorrow's after close)
    var close: Date?
    var ringFrom: Date?        // start of the circular ring's range: yesterday's close while waiting
    var line: String           // "6:49 AM – 4:41 PM" / "until 4:41 PM"
    var inline: String         // "Legal 6:49 AM · Zone E"
    var spotLine: String       // "Zone E · Deer"

    var legal: Bool { phase == .legal || phase == .lastLight }
    /// The header label; `large` (text bigger than the default) uses shorter words so it fits (QA i11).
    func label(large: Bool = false) -> String {
        switch phase {
        case .waiting: return "Legal in"
        case .legal: return large ? "Ends in" : "Legal · ends in"
        case .lastLight: return "Last light"
        case .tomorrow: return large ? "Tomorrow" : "Tomorrow in"
        case .noData: return "No hours yet"
        }
    }
    var circleLabel: String { legal ? "ENDS" : phase == .noData ? "WI" : "LEGAL" }
    var circleTime: String { target.map(shortClock) ?? "—" }
    var ringRange: ClosedRange<Date>? {
        guard let t = target else { return nil }
        return legal ? span(open ?? date, t) : span(ringFrom ?? date, t)
    }
    var spoken: String {
        guard let t = target else { return line }
        return legal ? "Legal now. Shooting hours end at \(clock(t)), in" : "Legal light \(phase == .tomorrow ? "tomorrow " : "")at \(clock(t)), in"
    }
}

enum WidgetFace { case inline, rectangular, circular, small }

/// How iOS draws the Home small widget (WIHoursView picks it from the environment; the previews set it directly).
/// - filled: our own container background (blaze while legal, else spruce).
/// - bare: no container background, e.g. StandBy and iPad Lock Screen: content sits on black, so legal text
///   is blaze instead of spruce (spruce on black is unreadable).
/// - tinted: tinted / clear Home Screens (accented rendering): iOS recolors everything, so draw in .primary and
///   mark the sun and countdown as the accent group.
enum WidgetLook { case filled, bare, tinted }

struct WidgetFaceView: View {
    let face: WidgetFace
    let m: WidgetModel
    var look: WidgetLook = .filled
    @Environment(\.dynamicTypeSize) private var dts

    /// Home small background: blaze while legal (with spruce text, 5.5:1), else spruce.
    static func smallBackground(_ m: WidgetModel) -> Color { m.legal ? blaze : spruce }

    var body: some View {
        content.dynamicTypeSize(...TypeCap.widget)
    }

    @ViewBuilder var content: some View {
        switch face {
        case .inline:
            Label { Text(m.inline) } icon: { Image(systemName: m.legal ? "sunset.fill" : "sunrise.fill") }
        case .rectangular:
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 4) {
                    SunMark(w: 14, sun: .primary, horizon: .primary).widgetAccentable()
                    Text(m.label(large: dts > .large)).font(.footnote.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.85)
                        .widgetAccentable()
                        .accessibilityLabel(m.spoken)
                    Spacer(minLength: 2)
                    if let t = m.target {
                        Text(shortClock(t)).font(.footnote.weight(.medium).monospacedDigit()).opacity(0.8)
                            .lineLimit(1).fixedSize()
                            .accessibilityHidden(true)
                    }
                }
                if let t = m.target {
                    Countdown(range: span(m.date, t)).font(scaledFont(26, .title1, min(dts, TypeCap.widget), weight: .bold, design: .rounded))
                        .lineLimit(1).minimumScaleFactor(0.7)
                } else {
                    Text(m.line).font(.footnote.weight(.medium)).lineLimit(2).minimumScaleFactor(0.8)
                }
                if let o = m.open, let c = m.close { TimerBar(range: span(o, c), tint: .primary).accessibilityHidden(true) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
        case .circular:
            ZStack {
                if let r = m.ringRange { Ring(range: r, countsDown: m.legal, width: 4) }
                VStack(spacing: 0) {
                    Text(m.circleLabel).font(.caption2.weight(.bold)).lineLimit(1).minimumScaleFactor(0.7)
                    Text(m.circleTime).font(scaledFont(19, .title3, min(dts, TypeCap.widget), weight: .bold, design: .rounded).monospacedDigit())
                        .lineLimit(1).minimumScaleFactor(0.6)
                }
                .padding(.horizontal, 6)
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(m.target.map { m.legal ? "Legal until \(clock($0))" : "Legal light at \(clock($0))" } ?? m.line)
        case .small:
            let filled = look == .filled, tinted = look == .tinted
            // Text: spruce on our blaze fill; blaze on black when iOS drops the fill; system color when tinted.
            let ink: Color = tinted ? .primary : m.legal ? (filled ? spruce : blaze) : .white
            let sun: Color = tinted ? .primary : m.legal && filled ? spruce : blaze
            let horizon: Color = tinted ? .primary : m.legal && filled ? spruce : flare
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 6) {
                    SunMark(w: 18, sun: sun, horizon: horizon).widgetAccentable()
                    Text(m.label(large: dts > .large)).font(.footnote.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.8)
                        .accessibilityLabel(m.spoken)
                }
                if let t = m.target {
                    Countdown(range: span(m.date, t)).font(.system(.largeTitle, design: .rounded).weight(.bold))
                        .lineLimit(1).minimumScaleFactor(0.6).padding(.top, 6)
                        .widgetAccentable()
                }
                Spacer(minLength: 0)
                if let o = m.open, let c = m.close {
                    TimerBar(range: span(o, c), tint: tinted ? .primary : m.legal && filled ? spruce : blaze)
                        .accessibilityHidden(true)
                }
                Text(m.line).font(.footnote.weight(.semibold).monospacedDigit())
                    .lineLimit(1).minimumScaleFactor(0.7).padding(.top, 7)
                Text(m.spotLine).font(.caption.weight(.medium)).opacity(0.75).lineLimit(1).minimumScaleFactor(0.8)
            }
            .foregroundStyle(ink)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
        }
    }
}
