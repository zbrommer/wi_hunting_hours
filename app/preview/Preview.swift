// CI-only preview renderer (.github/workflows/widget-preview.yml): a tiny simulator app that draws the real
// Lock Screen / Dynamic Island / widget view structs from app/widget/HuntViews.swift with fixed sample data,
// then writes one PNG per state (light, dark and Night mode) to its Documents folder and a "done" file.
// Timers are frozen at each sample's `now` through the frozenNow environment value; on the phone it's nil.
// Not part of the app; never signed or uploaded.
import SwiftUI
import UIKit

let wi: Calendar = {
    var c = Calendar(identifier: .gregorian)
    c.timeZone = chicagoZone
    return c
}()

/// A Wisconsin clock time on a 2026 day.
func t(_ mo: Int, _ d: Int, _ h: Int, _ m: Int, _ s: Int = 0) -> Date {
    wi.date(from: DateComponents(year: 2026, month: mo, day: d, hour: h, minute: m, second: s))!
}

struct LA {
    let name: String
    let now: Date
    let a: HuntAttributes
    var s: HuntAttributes.ContentState
    var stale = false
    var left: HuntPhase? = nil  // the phase of an older drawing that iOS left up (never redrawn since)
    var phase: HuntPhase { left ?? s.display(isStale: stale, now: now) }
    /// The same sample with the page's Night mode on.
    var night: LA { var x = self; x.s.night = true; return x }
}

let eauClaire = HuntAttributes(spot: "Northern Zone E · Deer & small game", place: "Eau Claire", zone: "E", area: "N", kind: "big")
let horicon = HuntAttributes(spot: "Southern Zone B · Waterfowl & spring turkey", place: "Horicon", zone: "B", area: "S", kind: "bird")
let activities: [LA] = [
    LA(name: "pre", now: t(11, 30, 5, 41, 48), a: eauClaire,
       s: .init(started: t(11, 30, 5, 12), open: t(11, 30, 6, 49), close: t(11, 30, 16, 41))),
    LA(name: "legal", now: t(11, 30, 10, 14, 57), a: eauClaire,
       s: .init(started: t(11, 30, 7, 30), open: t(11, 30, 6, 49), close: t(11, 30, 16, 41))),
    // Started before legal light; staleDate (legal light) has passed: the headline has moved on to "Legal until".
    LA(name: "legal-from-stale", now: t(11, 30, 7, 2, 10), a: eauClaire,
       s: .init(started: t(11, 30, 5, 12), open: t(11, 30, 6, 49), close: t(11, 30, 16, 41)), stale: true),
    // Started mid-day, stale at close − 30: "Last light".
    LA(name: "last", now: t(11, 30, 16, 22, 13), a: eauClaire,
       s: .init(started: t(11, 30, 14, 0), open: t(11, 30, 6, 49), close: t(11, 30, 16, 41)), stale: true),
    LA(name: "after", now: t(11, 30, 19, 30), a: eauClaire,
       s: .init(started: t(11, 30, 19, 29, 45), open: t(12, 1, 6, 50), close: t(12, 1, 16, 41), tomorrow: true,
                endedToday: t(11, 30, 16, 41))),
    LA(name: "closed", now: t(11, 30, 16, 52), a: eauClaire,
       s: .init(started: t(11, 30, 16, 20), open: t(11, 30, 6, 49), close: t(11, 30, 16, 41)), stale: true),
    // The same 5:12 banner after close, when iOS never redrew it (its one staleDate went at legal light): what's left on
    // the Lock Screen must not claim it's legal now.
    LA(name: "left-after-close", now: t(11, 30, 16, 55), a: eauClaire,
       s: .init(started: t(11, 30, 5, 12), open: t(11, 30, 6, 49), close: t(11, 30, 16, 41)), stale: true, left: .legal),
    LA(name: "teal", now: t(9, 5, 5, 20), a: horicon,
       s: .init(started: t(9, 5, 5, 0), open: t(9, 5, 5, 57), close: t(9, 5, 19, 20), tealOpen: t(9, 5, 6, 27))),
    // Teal day after teal start, after close, and the night before a teal morning (small activity hides "Teal from").
    LA(name: "teal-legal", now: t(9, 5, 9, 15), a: horicon,
       s: .init(started: t(9, 5, 9, 0), open: t(9, 5, 5, 57), close: t(9, 5, 19, 20), tealOpen: t(9, 5, 6, 27))),
    LA(name: "teal-after", now: t(9, 5, 19, 31), a: horicon,
       s: .init(started: t(9, 5, 18, 0), open: t(9, 5, 5, 57), close: t(9, 5, 19, 20), tealOpen: t(9, 5, 6, 27)), stale: true),
    LA(name: "teal-tomorrow", now: t(9, 4, 21, 0), a: horicon,
       s: .init(started: t(9, 4, 20, 59), open: t(9, 5, 5, 57), close: t(9, 5, 19, 20), tealOpen: t(9, 5, 6, 27),
                tomorrow: true, endedToday: t(9, 4, 19, 22))),
    // Long-name worst case for the brand row (place truncates before the brand) and GPS place text.
    LA(name: "longplace", now: t(11, 30, 5, 41, 48),
       a: HuntAttributes(spot: "Northern Zone E · Deer & small game", place: "Near Lac du Flambeau Reservation", zone: "E", area: "N", kind: "big"),
       s: .init(started: t(11, 30, 5, 12), open: t(11, 30, 6, 49), close: t(11, 30, 16, 41))),
    LA(name: "noplace", now: t(11, 30, 10, 14, 57),
       a: HuntAttributes(spot: "Northern Zone F · Deer & small game", place: "", zone: "F", area: "N", kind: "big"),
       s: .init(started: t(11, 30, 7, 30), open: t(11, 30, 6, 49), close: t(11, 30, 16, 41))),
]

func model(_ phase: WidgetModel.Phase, now: Date) -> WidgetModel {
    let open = t(11, 30, 6, 49), close = t(11, 30, 16, 41)
    switch phase {
    case .waiting:
        return WidgetModel(phase: .waiting, date: now, target: open, open: open, close: close, ringFrom: t(11, 29, 16, 42),
                           line: "6:49 AM – 4:41 PM", inline: "Legal 6:49 AM · Zone E", spotLine: "Zone E · Deer")
    case .legal, .lastLight:
        return WidgetModel(phase: phase, date: now, target: close, open: open, close: close,
                           line: "until 4:41 PM", inline: "Legal until 4:41 PM", spotLine: "Zone E · Deer")
    default:
        return WidgetModel(phase: .tomorrow, date: now, target: t(12, 1, 6, 50), open: t(12, 1, 6, 50), close: t(12, 1, 16, 41),
                           ringFrom: close, line: "Tomorrow 6:50 AM – 4:41 PM", inline: "Legal 6:50 AM tomorrow", spotLine: "Zone E · Deer")
    }
}
let widgetStates: [(String, WidgetModel)] = [
    ("pre", model(.waiting, now: t(11, 30, 5, 41, 48))),
    ("legal", model(.legal, now: t(11, 30, 10, 14, 57))),
    ("last", model(.lastLight, now: t(11, 30, 16, 22, 13))),
    ("tomorrow", model(.tomorrow, now: t(11, 30, 19, 30))),
]

// MARK: - Backdrops (approximations of the system chrome around our content)

struct Wallpaper: View {
    let dark: Bool
    var body: some View {
        dark ? LinearGradient(colors: [Color(red: 0.17, green: 0.23, blue: 0.31), Color(red: 0.02, green: 0.03, blue: 0.04)],
                              startPoint: .top, endPoint: .bottom)
             : LinearGradient(colors: [Color(red: 0.74, green: 0.84, blue: 0.93), Color(red: 0.85, green: 0.80, blue: 0.70)],
                              startPoint: .top, endPoint: .bottom)
    }
}

func bannerShot(_ x: LA, dark: Bool, dim: Bool = false) -> some View {
    BannerView(a: x.a, s: x.s, phase: x.phase)
        .frame(width: 371)
        .background(x.s.night ? nightBack : spruce)
        .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
        .environment(\.isLuminanceReduced, dim)
        .padding(11)
        .background(dim ? AnyView(Color.black) : AnyView(Wallpaper(dark: dark)))
}

func compactShot(_ x: LA) -> some View {
    HStack(spacing: 0) {
        IslandCompactLeading(phase: x.phase, night: x.s.night).frame(width: 52, alignment: .leading).padding(.leading, 8)
        Color.black.frame(width: 126)
        IslandCompactTrailing(s: x.s, phase: x.phase).frame(width: 52, alignment: .trailing).padding(.trailing, 8)
    }
    .frame(height: 37)
    .background(Capsule().fill(.black).overlay(Capsule().stroke((x.s.night ? nightFill : blaze).opacity(0.6), lineWidth: 1)))
    .padding(16)
    .background(Wallpaper(dark: true))
}

func minimalShot(_ x: LA) -> some View {
    HStack(spacing: 6) {
        Capsule().fill(.black).frame(width: 126, height: 37)  // another app's island
        IslandMinimal(s: x.s, phase: x.phase).frame(width: 37, height: 37).background(Circle().fill(.black))
    }
    .padding(16)
    .background(Wallpaper(dark: true))
}

func expandedShot(_ x: LA) -> some View {
    VStack(spacing: 0) {
        HStack(alignment: .top) {
            IslandExpandedLeading(s: x.s, phase: x.phase)
            Spacer()
            IslandExpandedTrailing(s: x.s, phase: x.phase)
        }
        IslandExpandedBottom(a: x.a, s: x.s, phase: x.phase).padding(.top, 10)
    }
    .padding(.horizontal, 20).padding(.top, 14).padding(.bottom, 16)
    .frame(width: 371)
    .background(RoundedRectangle(cornerRadius: 44, style: .continuous).fill(.black)
        .overlay(RoundedRectangle(cornerRadius: 44, style: .continuous).stroke((x.s.night ? nightFill : blaze).opacity(0.55), lineWidth: 1)))
    .padding(11)
    .background(Wallpaper(dark: true))
}

/// The small activity (CarPlay, Apple Watch Smart Stack) on its own platter. No padding is added around the view:
/// CarPlay gives the small family no content margins (IOS-CP1: the harness used to add 12 pt here, which hid the
/// owner's "text hugs the left edge" bug), so SmallActivityView has to inset itself.
func smallShot(_ x: LA, dark: Bool, size: CGSize) -> some View {
    let scheme: ColorScheme = dark ? .dark : .light
    return SmallActivityView(a: x.a, s: x.s, phase: x.phase)
        .frame(width: size.width, height: size.height)
        .background(SmallActivityView.background(scheme, night: x.s.night))
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .padding(12)
        .background(dark ? Color.black : Color(red: 0.88, green: 0.89, blue: 0.91))
}

/// The bare slot for the probe: square, clipped to the slot (overflow shows as ink on the edge), nothing around.
/// `cover` paints background-colour rectangles (pt, in slot coordinates) over parts of rows: the self-test's "row
/// drawn in the background colour" and "row cut short" mutants.
func slotShot(_ x: LA, dark: Bool, size: CGSize, cover: [CGRect] = []) -> some View {
    let bg = SmallActivityView.background(dark ? .dark : .light, night: x.s.night)
    return SmallActivityView(a: x.a, s: x.s, phase: x.phase)
        .frame(width: size.width, height: size.height)
        .overlay(alignment: .topLeading) {
            ZStack(alignment: .topLeading) {
                ForEach(cover.indices, id: \.self) { i in
                    bg.frame(width: cover[i].width, height: cover[i].height).offset(x: cover[i].minX, y: cover[i].minY)
                }
            }
        }
        .background(bg)
        .clipped()
}

/// One ViewThatFits step of the small view at its ideal size (no slot, nothing scaled or truncated), on the slot's
/// background: what each row should look like when it has room.
func idealShot(_ x: LA, dark: Bool, step: Int) -> some View {
    SmallActivityView(a: x.a, s: x.s, phase: x.phase, only: step)
        .fixedSize()
        .background(SmallActivityView.background(dark ? .dark : .light, night: x.s.night))
}

/// Slot sizes from Apple's HIG (Live Activities, Specifications): CarPlay 240x100, 240x78, 170x78; the watch row
/// is the 45 mm Smart Stack size (184x80.5). CarPlay may scale these to the car's screen.
let carSlots: [(String, CGSize)] = [("240x100", CGSize(width: 240, height: 100)), ("240x78", CGSize(width: 240, height: 78)),
                                    ("170x78", CGSize(width: 170, height: 78))]
let watchSlot = CGSize(width: 184, height: 80.5)
/// Probed too: 170x70 is below Apple's sizes, to show the last fallback still keeps the label and range whole when
/// nothing fits; there the countdown may shrink (its minimumScaleFactor 0.6), nothing else may.
let probeSlots = carSlots + [("watch", watchSlot), ("170x70", CGSize(width: 170, height: 70))]
let heroMayShrinkIn: Set<String> = ["170x70"]

/// Which pixels of a rendered image are ink: any channel differs from the background (the most common pixel) by
/// more than 20/255. nil if the image can't be read.
struct InkMap {
    let w: Int, h: Int, scale: CGFloat, ink: [Bool]
    init?(_ img: UIImage) {
        guard let cg = img.cgImage, let space = CGColorSpace(name: CGColorSpace.sRGB), cg.width > 0, cg.height > 0 else { return nil }
        let w = cg.width, h = cg.height
        var px = [UInt8](repeating: 0, count: w * h * 4)
        let drawn: Bool = px.withUnsafeMutableBytes { buf in
            guard let ctx = CGContext(data: buf.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                      space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
            ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
            return true
        }
        guard drawn else { return nil }
        var count: [UInt32: Int] = [:]
        for i in stride(from: 0, to: px.count, by: 4) {
            count[UInt32(px[i]) << 16 | UInt32(px[i + 1]) << 8 | UInt32(px[i + 2]), default: 0] += 1
        }
        guard let bg = count.max(by: { $0.value < $1.value })?.key else { return nil }
        let br = Int(bg >> 16 & 0xFF), bgG = Int(bg >> 8 & 0xFF), bb = Int(bg & 0xFF)
        var ink = [Bool](repeating: false, count: w * h)
        for p in 0..<(w * h) {
            let i = p * 4
            ink[p] = max(abs(Int(px[i]) - br), abs(Int(px[i + 1]) - bgG), abs(Int(px[i + 2]) - bb)) > 20
        }
        self.w = w; self.h = h; self.scale = img.scale; self.ink = ink
    }
}

/// A run of pixel rows with ink (one text row of the view), in pt.
struct Band { let top, bottom, left, right: CGFloat }

/// The ink rows top to bottom; a row with no ink separates two bands.
func bands(_ m: InkMap) -> [Band] {
    var out: [Band] = [], top = -1, l = Int.max, r = -1
    for y in 0...m.h {
        var rl = Int.max, rr = -1
        if y < m.h { for x in 0..<m.w where m.ink[y * m.w + x] { rl = min(rl, x); rr = max(rr, x) } }
        if rr >= 0 {
            if top < 0 { top = y }
            l = min(l, rl); r = max(r, rr)
        } else if top >= 0 {
            out.append(Band(top: CGFloat(top) / m.scale, bottom: CGFloat(y) / m.scale,
                            left: CGFloat(l) / m.scale, right: CGFloat(r + 1) / m.scale))
            top = -1; l = Int.max; r = -1
        }
    }
    return out
}

/// Where the ink sits in a slot: the distance (pt) from each edge to the nearest ink, and `corner`: how far the ink
/// nearest a corner stays inside a card rounded at `cardRadius` (negative = under the curve). nil if there's no ink.
struct InkMargins { let left, right, top, bottom, corner: CGFloat }
/// CarPlay's card corner radius isn't published; ~13 pt in the owner's photo, so 20 is on the safe side.
let cardRadius: CGFloat = 20
func inkMargins(_ m: InkMap) -> InkMargins? {
    let r = cardRadius * m.scale, W = CGFloat(m.w), H = CGFloat(m.h)
    var minX = m.w, maxX = -1, minY = m.h, maxY = -1, corner = CGFloat.infinity
    for y in 0..<m.h {
        for x in 0..<m.w where m.ink[y * m.w + x] {
            minX = min(minX, x); maxX = max(maxX, x); minY = min(minY, y); maxY = max(maxY, y)
            // In a corner square: distance inside the corner's arc (centre r in from both edges).
            let cx = CGFloat(x) + 0.5, cy = CGFloat(y) + 0.5
            let dx = cx < r ? r - cx : cx > W - r ? cx - (W - r) : -1
            let dy = cy < r ? r - cy : cy > H - r ? cy - (H - r) : -1
            if dx >= 0 && dy >= 0 { corner = min(corner, r - (dx * dx + dy * dy).squareRoot()) }
        }
    }
    guard maxX >= 0 else { return nil }
    let s = m.scale
    return InkMargins(left: CGFloat(minX) / s, right: CGFloat(m.w - 1 - maxX) / s, top: CGFloat(minY) / s,
                      bottom: CGFloat(m.h - 1 - maxY) / s, corner: corner.isFinite ? corner / s : cardRadius)
}

/// Content check: the slot's ink rows must match one ViewThatFits step drawn at its ideal size, row for row (same
/// number of rows, each the same height and width within `bandSlack`). A missing, blank, background-coloured, shrunk
/// (minimumScaleFactor) or cut-short row matches no step. Only step 0's last row (the place line, which truncates in
/// the middle by design) may be narrower than its ideal. With `heroMayShrink` (170x70, where nothing fits) the
/// countdown row (row 1) may be scaled down to `heroMinScale`, but only uniformly: its width and height ratios must
/// agree within bandSlack / its height, so a countdown cut short (narrower, same height) still fails.
let bandSlack: CGFloat = 1.5, heroMinScale: CGFloat = 0.85
struct ContentMatch { let step: Int?; let why: String }
func rowMiss(_ k: Int, _ i: Int, _ w: Band, _ g: Band, heroMayShrink: Bool, last: Bool) -> String? {
    let gw = g.right - g.left, ww = w.right - w.left, gh = g.bottom - g.top, wh = w.bottom - w.top
    let say = { (what: String, got: CGFloat, want: CGFloat) in String(format: "row %ld %@ %.1f vs %.1f", i, what, got, want) }
    if heroMayShrink && i == 1 {
        guard ww > 0, wh > 0 else { return say("width", gw, ww) }
        let rw = gw / ww, rh = gh / wh
        if rw < heroMinScale || rw > 1 + bandSlack / ww { return say("width", gw, ww) }
        if rh < heroMinScale || rh > 1 + bandSlack / wh { return say("height", gh, wh) }
        if abs(rw - rh) > bandSlack / wh { return String(format: "row 1 scaled unevenly: width x%.3f, height x%.3f", rw, rh) }
        return nil
    }
    if abs(gh - wh) > bandSlack { return say("height", gh, wh) }
    if k == 0 && last { return gw > 0 && gw <= ww + bandSlack ? nil : say("width", gw, ww) }
    return abs(gw - ww) <= bandSlack ? nil : say("width", gw, ww)
}
func matchingStep(_ slot: [Band], _ ideals: [[Band]], heroMayShrink: Bool = false) -> ContentMatch {
    var best: (score: Int, k: Int, why: String)? = nil
    for (k, want) in ideals.enumerated() {
        guard !want.isEmpty else { continue }
        guard want.count == slot.count else {
            let why = "\(slot.count) rows vs \(want.count)"
            if best == nil { best = (-1, k, why) }
            continue
        }
        var miss: (Int, String)? = nil
        for (i, (w, g)) in zip(want, slot).enumerated() {
            if let m = rowMiss(k, i, w, g, heroMayShrink: heroMayShrink, last: i == want.count - 1) { miss = (i, m); break }
        }
        guard let m = miss else { return ContentMatch(step: k, why: "") }
        if best == nil || m.0 > best!.score { best = (m.0, k, m.1) }
    }
    guard let b = best else { return ContentMatch(step: nil, why: "no ideal rows to compare") }
    return ContentMatch(step: nil, why: "closest step \(b.k): \(b.why)")
}

/// IOS-CP1 floors: text clear of CarPlay's rounded card on every side (glyph tops sit ~3 pt below a line's top, so
/// 6 pt of ink margin means a real inset, not the line's own leading) and 4 pt inside the rounded corners.
let minSideInk: CGFloat = 10, minEndInk: CGFloat = 6, minCornerInk: CGFloat = 4

/// The bare Night mode surfaces for the color probe, on black with no wallpaper or keyline.
func nightBare(_ x: LA) -> [(String, AnyView)] {
    [("banner", AnyView(BannerView(a: x.a, s: x.s, phase: x.phase).frame(width: 371).background(nightBack))),
     ("compact", AnyView(HStack(spacing: 40) {
         IslandCompactLeading(phase: x.phase, night: x.s.night)
         IslandCompactTrailing(s: x.s, phase: x.phase)
     }.padding(8).background(Color.black))),
     ("minimal", AnyView(IslandMinimal(s: x.s, phase: x.phase).padding(8).background(Color.black))),
     ("expanded", AnyView(VStack(spacing: 10) {
         HStack(alignment: .top) { IslandExpandedLeading(s: x.s, phase: x.phase); Spacer(); IslandExpandedTrailing(s: x.s, phase: x.phase) }
         IslandExpandedBottom(a: x.a, s: x.s, phase: x.phase)
     }.padding(16).frame(width: 371).background(Color.black))),
     ("small", AnyView(slotShot(x, dark: false, size: carSlots[0].1)))]
}

/// Night mode's color rule, measured on the drawn pixels: nothing brighter than nightInk (0xE8 0x55 0x3F) in any channel,
/// and green and blue at most half of (red + `nightGrey`). So the one grey that passes is a dim one (up to `nightGrey`): the
/// empty part of iOS's own progress bar, about rgb(43, 43, 46) in dark mode, which has no color setting. The rule is
/// linear, so the blended pixels where a red fill meets that grey pass too. Returns the worst pixel, or nil if all pass. `seen`: how many red pixels there were, so a blank render can't pass.
let nightGrey = 56
func nightLeak(_ img: UIImage) -> (seen: Int, worst: String?) {
    guard let cg = img.cgImage, let space = CGColorSpace(name: CGColorSpace.sRGB) else { return (0, "unreadable") }
    let w = cg.width, h = cg.height
    var px = [UInt8](repeating: 0, count: w * h * 4)
    let drawn: Bool = px.withUnsafeMutableBytes { buf in
        guard let ctx = CGContext(data: buf.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        return true
    }
    guard drawn else { return (0, "unreadable") }
    var seen = 0, bad = 0, worst = (0, 0, 0)
    for i in stride(from: 0, to: px.count, by: 4) {
        let r = Int(px[i]), g = Int(px[i + 1]), b = Int(px[i + 2])
        if r > 100 { seen += 1 }
        let tooBright = r > 0xE8 + 4 || g > 0x55 + 4 || b > 0x3F + 4
        let notRed = max(g, b) * 2 > r + nightGrey
        if tooBright || notRed {
            bad += 1
            if r + g + b > worst.0 + worst.1 + worst.2 { worst = (r, g, b) }
        }
    }
    return (seen, bad == 0 ? nil : "\(bad) px, brightest rgb(\(worst.0), \(worst.1), \(worst.2))")
}

/// Night mode's data rules, no drawing: a state saved by an older app version (no `night` key) still decodes and shows the
/// day look; `night` survives a round trip and changes no time, phase or word; and no drawing says "now", because iOS can
/// leave one up after close. One line per rule that breaks.
func nightDataProblems() -> [String] {
    var out: [String] = []
    let dec = JSONDecoder(), enc = JSONEncoder()
    let old115 = #"{"started":806757120,"open":806762940,"close":806798460,"tomorrow":false}"#  // as 1.1.5 encodes it
    let old10 = #"{"started":806757120,"open":806762940,"close":806798460}"#                    // build 10: three dates
    for (name, json) in [("1.1.5", old115), ("build 10", old10)] {
        guard let s = try? dec.decode(HuntAttributes.ContentState.self, from: Data(json.utf8)) else {
            out.append("a \(name) state doesn't decode"); continue
        }
        if s.night { out.append("a \(name) state decodes as night") }
        if s.close.timeIntervalSinceReferenceDate != 806798460 || s.open.timeIntervalSinceReferenceDate != 806762940 {
            out.append("a \(name) state's times changed")
        }
    }
    for x in activities {
        let n = x.night
        guard let d = try? enc.encode(n.s), let back = try? dec.decode(HuntAttributes.ContentState.self, from: d) else {
            out.append("\(x.name): night state doesn't round-trip"); continue
        }
        if back != n.s || !back.night { out.append("\(x.name): night lost in a round trip") }
        if n.phase != x.phase || n.s.nextBoundary != x.s.nextBoundary { out.append("\(x.name): night changes the phase or staleDate") }
        for p in [HuntPhase.waiting, .legal, .lastLight, .closed] {
            let words = { (s: HuntAttributes.ContentState) in
                [s.label(p), s.label(p, large: true), s.smallLabel(p), s.shortLabel(p), s.spoken(p)]
            }
            if words(n.s) != words(x.s) { out.append("\(x.name): night changes the words") }
            // The minimal island speaks the line without its ", in" on the phone: it must still be whole, ending in the time.
            if !withoutIn(x.s.spoken(p)).hasSuffix(clock(x.s.target(p))) { out.append("\(x.name): the spoken line without its countdown is cut off") }
            if words(x.s).contains(where: { $0.lowercased().contains("now") }) { out.append("\(x.name): a drawing says now") }
        }
    }
    return out
}

func widgetShot(_ face: WidgetFace, _ m: WidgetModel, dark: Bool, look: WidgetLook = .filled) -> some View {
    let ink = dark ? Color.white.opacity(0.9) : Color(red: 0.08, green: 0.12, blue: 0.18).opacity(0.85)
    return Group {
        switch face {
        case .inline:
            WidgetFaceView(face: .inline, m: m).font(.system(size: 16, weight: .semibold)).frame(width: 300)
        case .rectangular:
            WidgetFaceView(face: .rectangular, m: m).frame(width: 160, height: 72)  // accessory widgets have no margins
                .background(RoundedRectangle(cornerRadius: 14).fill(.white.opacity(dark ? 0.08 : 0.28)))
        case .circular:
            WidgetFaceView(face: .circular, m: m).padding(2).frame(width: 72, height: 72)
                .background(Circle().fill(.white.opacity(dark ? 0.1 : 0.3)))
        case .small:
            switch look {
            case .filled:
                WidgetFaceView(face: .small, m: m).padding(14).frame(width: 170, height: 170)
                    .background(WidgetFaceView.smallBackground(m))
                    .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
            case .bare:
                // StandBy: iOS drops the container background; the content sits on black.
                WidgetFaceView(face: .small, m: m, look: .bare).padding(14).frame(width: 170, height: 170)
            case .tinted:
                // Tinted Home Screen (approximation): iOS draws the content in one tint color on a dark glass tile.
                WidgetFaceView(face: .small, m: m, look: .tinted).padding(14).frame(width: 170, height: 170)
                    .environment(\.colorScheme, .dark)
                    .grayscale(1).colorMultiply(Color(red: 1, green: 0.85, blue: 0.6))
                    .background(RoundedRectangle(cornerRadius: 22, style: .continuous).fill(Color.white.opacity(0.14)))
            }
        }
    }
    .foregroundStyle(ink).tint(ink)
    .padding(16)
    .background(look == .bare ? AnyView(Color.black) : AnyView(Wallpaper(dark: dark || look == .tinted)))
}

// MARK: - Rendering

// IOS-SDK27: built with the iOS 27 SDK, an app without a scene delegate doesn't launch (run 48176623316 wrote
// no PNGs), so the window comes from PreviewSceneDelegate (named in the preview Info.plist's scene manifest).
@main
class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ app: UIApplication, didFinishLaunchingWithOptions o: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        true
    }

    func application(_ app: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let c = UISceneConfiguration(name: "Default", sessionRole: session.role)
        c.delegateClass = PreviewSceneDelegate.self
        return c
    }

    @discardableResult
    @MainActor func shot<V: View>(_ name: String, _ now: Date, dark: Bool, in w: UIWindow, _ v: V) async -> UIImage {
        let root = v.environment(\.frozenNow, now).environment(\.colorScheme, dark ? .dark : .light).fixedSize()
        let host = UIHostingController(rootView: root)
        host.overrideUserInterfaceStyle = dark ? .dark : .light
        host.view.backgroundColor = .clear
        host.safeAreaRegions = []  // draw from the top-left corner, not below the status bar
        let size = host.sizeThatFits(in: CGSize(width: 1000, height: 1000))
        host.view.frame = CGRect(origin: CGPoint(x: 0, y: 0), size: size)
        w.rootViewController!.addChild(host)
        w.rootViewController!.view.addSubview(host.view)
        host.didMove(toParent: w.rootViewController)
        host.view.layoutIfNeeded()
        try? await Task.sleep(nanoseconds: 400_000_000)
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3
        fmt.preferredRange = .standard  // sRGB PNGs, so colors read true in any viewer
        let img = UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        let url = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("\(name).png")
        if let png = img.pngData() {
            do { try png.write(to: url) } catch { previewFailed("\(name).png not written: \(error.localizedDescription)") }
        } else {
            previewFailed("\(name).png: no PNG data")
        }
        host.willMove(toParent: nil)
        host.view.removeFromSuperview()
        host.removeFromParent()
        print("wrote \(name).png \(Int(size.width))x\(Int(size.height))")
        return img
    }

    @MainActor func renderAll(_ w: UIWindow) async {
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        for x in activities {
            for dark in [true, false] {
                await shot("banner-\(x.name)-\(dark ? "dark" : "light")", x.now, dark: dark, in: w, bannerShot(x, dark: dark))
            }
        }
        let by = Dictionary(uniqueKeysWithValues: activities.map { ($0.name, $0) })
        // Night mode (i7): every banner state on the dark wallpaper, two on the light one, and the island.
        for x in activities.map(\.night) {
            await shot("banner-\(x.name)-night", x.now, dark: true, in: w, bannerShot(x, dark: true))
        }
        for n in ["pre", "legal"] {
            await shot("banner-\(n)-night-lightwall", by[n]!.now, dark: false, in: w, bannerShot(by[n]!.night, dark: false))
        }
        await shot("banner-legal-night-alwayson", by["legal"]!.now, dark: true, in: w, bannerShot(by["legal"]!.night, dark: true, dim: true))
        for n in ["pre", "legal", "last", "after", "teal"] {
            let x = by[n]!.night
            await shot("island-compact-\(n)-night", x.now, dark: true, in: w, compactShot(x))
            await shot("island-minimal-\(n)-night", x.now, dark: true, in: w, minimalShot(x))
            await shot("island-expanded-\(n)-night", x.now, dark: true, in: w, expandedShot(x))
        }
        await shot("banner-legal-alwayson", by["legal"]!.now, dark: true, in: w, bannerShot(by["legal"]!, dark: true, dim: true))
        for n in ["pre", "legal", "last", "after", "teal"] {
            let x = by[n]!
            await shot("island-compact-\(n)", x.now, dark: true, in: w, compactShot(x))
            await shot("island-minimal-\(n)", x.now, dark: true, in: w, minimalShot(x))
            await shot("island-expanded-\(n)", x.now, dark: true, in: w, expandedShot(x))
        }
        for (n, m) in widgetStates {
            for dark in [true, false] {
                let mode = dark ? "dark" : "light"
                for (f, face) in [("inline", WidgetFace.inline), ("rect", .rectangular), ("circle", .circular)] {
                    await shot("widget-\(f)-\(n)-\(mode)", m.date, dark: dark, in: w, widgetShot(face, m, dark: dark))
                }
            }
            await shot("widget-small-\(n)", m.date, dark: false, in: w, widgetShot(.small, m, dark: false))
            await shot("widget-small-\(n)-standby", m.date, dark: true, in: w, widgetShot(.small, m, dark: true, look: .bare))
            await shot("widget-small-\(n)-tinted", m.date, dark: true, in: w, widgetShot(.small, m, dark: true, look: .tinted))
        }
        // Small activity (CarPlay / Apple Watch), every phase, light, dark and Night mode, at each CarPlay slot size.
        // Night is drawn with the light color scheme, the harder case: it must be red on black there too.
        let modes: [(mode: String, dark: Bool, night: Bool)] = [("dark", true, false), ("light", false, false), ("night", false, true)]
        // Night has the day layout's exact text, so three samples cover its rows (its colors are probed for every sample).
        let nightRows: Set<String> = ["pre", "legal", "teal"]
        for day in activities {
            for (mode, dark, night) in modes {
                let x = night ? day.night : day
                for (tag, size) in carSlots where !night || tag == "240x100" {
                    await shot("small-car-\(tag)-\(x.name)-\(mode)", x.now, dark: dark, in: w, smallShot(x, dark: dark, size: size))
                }
                await shot("small-watch-\(x.name)-\(mode)", x.now, dark: dark, in: w, smallShot(x, dark: dark, size: watchSlot))
            }
        }
        // IOS-CP1 probe: every phase in every slot, bare (CarPlay adds no margins), light, dark and night, at the default text
        // size (the view caps type at TypeCap.small = the default, so larger sizes draw the same). Margins: ink clear
        // of every edge and corner. Content: the slot's ink rows match one ViewThatFits step drawn at its ideal size
        // (matchingStep). Then a self-test: mutants that hide or truncate a row must fail the content check.
        // Writes small-margins.txt ending "; F failing of N"; the workflow needs F = 0 and N at least the full count.
        var report: [String] = [], failed = 0, probes = 0
        var ideals: [String: [[Band]]] = [:]
        for day in activities {
            for (mode, dark, night) in modes where !night || nightRows.contains(day.name) {
                let x = night ? day.night : day
                var steps: [[Band]] = []
                for k in 0..<SmallActivityView.steps {
                    let img = await shot("ideal-\(x.name)-\(k)-\(mode)", x.now, dark: dark, in: w, idealShot(x, dark: dark, step: k))
                    let rows = InkMap(img).map(bands) ?? []
                    if rows.isEmpty { failed += 1; report.append("FAIL ideal \(x.name) \(mode) step \(k) unreadable") }
                    steps.append(rows)
                }
                ideals["\(x.name)-\(mode)"] = steps
            }
        }
        var legalBands: [Band] = [], legal70: [Band] = []   // "legal" rows (dark) in 240x100 and 170x70, for the self-test
        for day in activities {
            for (tag, size) in probeSlots {
                for (mode, dark, night) in modes where !night || nightRows.contains(day.name) {
                    let x = night ? day.night : day
                    probes += 1
                    let img = await shot("probe-\(tag)-\(x.name)-\(mode)", x.now, dark: dark, in: w, slotShot(x, dark: dark, size: size))
                    guard let map = InkMap(img), let m = inkMargins(map) else {
                        failed += 1; report.append("FAIL \(tag) \(x.name) \(mode): no ink found"); continue
                    }
                    let rows = bands(map)
                    let match = matchingStep(rows, ideals["\(x.name)-\(mode)"] ?? [], heroMayShrink: heroMayShrinkIn.contains(tag))
                    let step = match.step
                    if x.name == "legal" && tag == "240x100" && dark { legalBands = rows }
                    if x.name == "legal" && tag == "170x70" && dark { legal70 = rows }
                    let ok = m.left >= minSideInk && m.right >= minSideInk && m.top >= minEndInk && m.bottom >= minEndInk
                        && m.corner >= minCornerInk && step != nil
                    if !ok { failed += 1 }
                    report.append(String(format: "%@ %@ %@ %@ left=%.1f right=%.1f top=%.1f bottom=%.1f corner=%.1f rows=%ld step=%@",
                                         ok ? "ok  " : "FAIL", tag, x.name, mode, m.left, m.right, m.top, m.bottom, m.corner,
                                         rows.count, step.map { "\($0)" } ?? "none (\(match.why))"))
                }
            }
        }
        // Self-test: each mutant must fail the content check, or the check is broken (counts as a failure).
        if let legal = by["legal"], legalBands.count >= 3, legal70.count >= 3 {
            let size = carSlots[0].1, size70 = CGSize(width: 170, height: 70)
            // A row painted over (whole width), or its right part from `from` (0...1 of the row's ink width) on.
            let pad: (Band, CGSize) -> CGRect = { b, sz in CGRect(x: 0, y: b.top - 1, width: sz.width, height: b.bottom - b.top + 2) }
            let cut: (Band, CGFloat) -> CGRect = { b, from in
                let x = b.left + from * (b.right - b.left)
                return CGRect(x: x, y: b.top - 1, width: b.right - x + 2, height: b.bottom - b.top + 2)
            }
            // (name, view, checked with the 170x70 rule that lets the countdown shrink)
            let mutants: [(String, AnyView, Bool)] = [
                ("countdown drawn in the background colour", AnyView(slotShot(legal, dark: true, size: size, cover: [pad(legalBands[1], size)])), false),
                ("open-close row blank", AnyView(slotShot(legal, dark: true, size: size, cover: [pad(legalBands[2], size)])), false),
                ("everything squeezed (110 pt slot)", AnyView(slotShot(legal, dark: true, size: CGSize(width: 110, height: 100))), false),
                ("open-close row cut short (right 30% gone)", AnyView(slotShot(legal, dark: true, size: size, cover: [cut(legalBands[2], 0.7)])), false),
                ("open-close row blank, 170x70 rule", AnyView(slotShot(legal, dark: true, size: size70, cover: [pad(legal70[2], size70)])), true),
                ("shrunk countdown cut short (right third gone), 170x70 rule",
                 AnyView(slotShot(legal, dark: true, size: size70, cover: [cut(legal70[1], 2.0 / 3)])), true),
            ]
            for (n, (name, view, shrink)) in mutants.enumerated() {
                probes += 1
                let img = await shot("selftest-\(n)", legal.now, dark: true, in: w, view)
                let got = InkMap(img).map { matchingStep(bands($0), ideals["legal-dark"] ?? [], heroMayShrink: shrink) }
                let caught = got.map { $0.step == nil } ?? false  // unreadable: not caught
                if !caught { failed += 1 }
                report.append("\(caught ? "ok  " : "FAIL") self-test: \(name) "
                              + (caught ? "fails the content check (\(got?.why ?? ""))" : "PASSED the content check"))
            }
        } else {
            failed += 1; report.append("FAIL self-test: no 'legal' 240x100 / 170x70 rows to mutate")
        }
        // Night mode's colors, measured on every surface and state (nightLeak), and its data rules (nightDataProblems).
        // Self-test: the day banner must fail the color rule.
        for x in activities.map(\.night) {
            for (surface, view) in nightBare(x) {
                probes += 1  // dark mode has the lighter track; the small view's harder case is light mode
                let (seen, worst) = nightLeak(await shot("nightprobe-\(surface)-\(x.name)", x.now, dark: surface != "small", in: w, view))
                let ok = worst == nil && seen >= 50
                if !ok { failed += 1 }
                report.append("\(ok ? "ok  " : "FAIL") night colors \(surface) \(x.name): \(worst ?? "only red on black") (\(seen) red px)")
            }
        }
        probes += 1
        let dayBanner = by["legal"]!
        let caught = nightLeak(await shot("selftest-night", dayBanner.now, dark: false, in: w, nightBare(dayBanner)[0].1)).worst
        if caught == nil { failed += 1 }
        report.append("\(caught == nil ? "FAIL" : "ok  ") self-test: the day banner \(caught.map { "fails the night color rule (\($0))" } ?? "PASSED the night color rule")")
        probes += 1
        let data = nightDataProblems()
        if !data.isEmpty { failed += 1 }
        report.append(data.isEmpty ? "ok   night data: older states decode, night changes no time, phase or word, no drawing says now"
                                   : "FAIL night data: \(data.joined(separator: "; "))")
        // 13 samples x 5 slots x light and dark, 3 samples x 5 slots at night, 6 mutants, 13 x 5 night surfaces, and the
        // two above: a loop that ran short fails.
        let expected = 13 * 5 * 2 + 3 * 5 + 6 + 13 * 5 + 2
        if probes != expected { failed += 1; report.append("FAIL ran \(probes) probes, expected \(expected) (update it with the samples)") }
        report.append("floors: left/right >= \(minSideInk) pt, top/bottom >= \(minEndInk) pt, corners >= \(minCornerInk) pt "
                      + "inside a \(cardRadius) pt radius, rows match a step within \(bandSlack) pt; \(failed) failing of \(probes)")
        // The workflow passes only if this file exists and its last line ends "; 0 failing of N" with N at least the
        // full count (a lost write or a probe loop that ran nothing fails it).
        do {
            try (report.joined(separator: "\n") + "\n").write(to: docs.appendingPathComponent("small-margins.txt"), atomically: true, encoding: .utf8)
        } catch { previewFailed("small-margins.txt not written: \(error.localizedDescription)") }
        // Larger Text: each surface at its cap (TypeCap) and at AX3, which must look the same as the cap.
        for (tag, size) in [("xxl", DynamicTypeSize.xxLarge), ("ax3", DynamicTypeSize.accessibility3)] as [(String, DynamicTypeSize)] {
            for n in ["pre", "legal", "teal", "after"] {
                let x = by[n]!
                await shot("type-\(tag)-banner-\(n)", x.now, dark: true, in: w,
                           bannerShot(x, dark: true).environment(\.dynamicTypeSize, size))
            }
            let x = by["legal"]!
            await shot("type-\(tag)-island-expanded-legal", x.now, dark: true, in: w, expandedShot(x).environment(\.dynamicTypeSize, size))
            await shot("type-\(tag)-island-compact-legal", x.now, dark: true, in: w, compactShot(x).environment(\.dynamicTypeSize, size))
            for n in ["legal", "teal"] {
                for (st, slot) in carSlots {
                    await shot("type-\(tag)-small-car-\(st)-\(n)", by[n]!.now, dark: true, in: w,
                               smallShot(by[n]!, dark: true, size: slot).environment(\.dynamicTypeSize, size))
                }
                await shot("type-\(tag)-small-watch-\(n)", by[n]!.now, dark: true, in: w,
                           smallShot(by[n]!, dark: true, size: watchSlot).environment(\.dynamicTypeSize, size))
            }
            for (n, m) in widgetStates where n == "pre" || n == "legal" {
                await shot("type-\(tag)-widget-small-\(n)", m.date, dark: false, in: w,
                           widgetShot(.small, m, dark: false).environment(\.dynamicTypeSize, size))
                await shot("type-\(tag)-widget-rect-\(n)", m.date, dark: true, in: w,
                           widgetShot(.rectangular, m, dark: true).environment(\.dynamicTypeSize, size))
                await shot("type-\(tag)-widget-circle-\(n)", m.date, dark: true, in: w,
                           widgetShot(.circular, m, dark: true).environment(\.dynamicTypeSize, size))
            }
        }
        do {
            try "ok".write(to: docs.appendingPathComponent("done.txt"), atomically: true, encoding: .utf8)
        } catch { previewFailed("done.txt not written: \(error.localizedDescription)") }
        print("preview done")
    }
}

/// IOS-SDK27b: the renderer's own failure. Writes Documents/failed.txt, which the workflow polls next to done.txt, then
/// quits, so a renderer that can't draw fails the run at once (on failed.txt, or on the exited process if even that
/// write fails, e.g. a full disk) instead of after the 12 min wait for done.txt.
func previewFailed(_ why: String) -> Never {
    print("preview FAILED: \(why)")
    let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    try? (why + "\n").write(to: docs.appendingPathComponent("failed.txt"), atomically: true, encoding: .utf8)
    exit(1)
}

/// The preview window (UIScene lifecycle): renders every shot once the scene connects.
@objc(PreviewSceneDelegate)
class PreviewSceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let ws = scene as? UIWindowScene, let app = UIApplication.shared.delegate as? AppDelegate else {
            previewFailed("no window scene or app delegate; nothing rendered")
        }
        let w = UIWindow(windowScene: ws)
        w.rootViewController = UIViewController()
        w.makeKeyAndVisible()
        window = w
        Task { @MainActor in await app.renderAll(w) }
    }
}
