// App side of the Lock Screen / Dynamic Island banner (Live Activity).
// The web page calls LiveHunt.start({spot, open, close, tealOpen, tomorrow, endedToday, night, place, zone, area, kind})
// (times in ms since 1970; tealOpen/endedToday may be null) each time the app comes to the front, the spot changes
// or Night mode is switched, unless the "Lock Screen countdown" switch is off (then it calls stop). iOS only lets an app start a
// Live Activity while it's open. The banner's countdowns tick on their own, its staleDate is the next boundary
// (so iOS redraws it there and the headline moves on a phase), and iOS ends it after about 8 hours.
// start doesn't flicker the banner on every open: if the one running shows the same window and spot and is under
// maxAge old, it's kept (updated in place if its phase moved on or Night mode was switched); only otherwise is it ended and a new one started.
// Resolves {ok, why, kept}; the page shows a status line from it. Calls run one at a time (startQueue): a second call
// that arrives while the first is still waiting for the app to become active waits for it, then sees its activity,
// so two overlapping calls can't leave two banners. stop joins the same queue, so a quick off -> on can't end the new
// banner. Each start answers within `answerWithin` of arriving (under the page's 10 s "didn't answer" timer): waiting
// in the queue, for the app to become active and the retries all share that budget; if it's used up the start
// resolves {ok: false, why: "busy"} and the page tries again on its next 30 s refresh.
import ActivityKit
import Capacitor
import Foundation
import StoreKit
import UIKit

/// A CAPPluginCall carried into a Task. CAPPluginCall isn't marked Sendable, but resolve/reject are safe from any
/// thread (they hand the result to the bridge), and nothing else touches the call after it's boxed.
struct SendableCall: @unchecked Sendable {
    let call: CAPPluginCall
    func resolve(_ data: PluginCallResultData = [:]) { call.resolve(data) }
}

@objc(LiveHuntPlugin)
public class LiveHuntPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "LiveHuntPlugin"
    public let jsName = "LiveHunt"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "start", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "stop", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "review", returnType: CAPPluginReturnPromise),
    ]

    /// Apple's "Enjoying WI Hours?" (iOS uses the display name) star prompt. iOS decides whether it actually appears (max 3 times a year).
    @objc func review(_ call: CAPPluginCall) {
        let reply = SendableCall(call: call)
        Task { @MainActor in
            if let scene = UIApplication.shared.connectedScenes
                .first(where: { $0.activationState == .foregroundActive }) as? UIWindowScene {
                if #available(iOS 16.0, *) { AppStore.requestReview(in: scene) }
                else { SKStoreReviewController.requestReview(in: scene) }
            }
            reply.resolve()
        }
    }

    @objc func start(_ call: CAPPluginCall) {
        // The banner is drawn by the widget extension, which needs iOS 17.
        guard #available(iOS 17.0, *) else { call.resolve(["ok": false, "why": "ios"]); return }
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { call.resolve(["ok": false, "why": "off"]); return }
        guard let spot = call.getString("spot"), let o = call.getDouble("open"), let c = call.getDouble("close") else {
            call.reject("spot, open and close are required"); return
        }
        let ms = { (v: Double) in Date(timeIntervalSince1970: v / 1000) }
        let open = ms(o), close = ms(c)
        guard close > Date() else { call.resolve(["ok": false, "why": "past"]); return }
        let tealOpen = call.getDouble("tealOpen").map(ms), endedToday = call.getDouble("endedToday").map(ms)
        let tomorrow = call.getBool("tomorrow") ?? false, night = call.getBool("night") ?? false
        let attributes = HuntAttributes(spot: spot, place: call.getString("place") ?? "", zone: call.getString("zone") ?? "",
                                        area: call.getString("area") ?? "", kind: call.getString("kind") ?? "big")
        let reply = SendableCall(call: call)
        let deadline = Date().addingTimeInterval(Self.answerWithin)
        Task { @MainActor in
            // One start at a time: wait for the one before (all on the main actor, so reading and replacing
            // startQueue can't interleave), then decide afresh with whatever activity it left.
            let before = Self.startQueue
            let mine = Task { @MainActor in
                await before?.value
                await Self.run(reply, attributes, open: open, close: close, tealOpen: tealOpen, tomorrow: tomorrow,
                               endedToday: endedToday, night: night, deadline: deadline)
            }
            Self.startQueue = mine
            await mine.value
        }
    }

    /// The start or stop call running or last run; the next one waits for it.
    @MainActor static var startQueue: Task<Void, Never>?

    /// A start answers within this many seconds of arriving; the page gives up after 10.
    static let answerWithin: TimeInterval = 8

    @available(iOS 17.0, *)
    @MainActor static func run(_ call: SendableCall, _ attributes: HuntAttributes, open: Date, close: Date,
                               tealOpen: Date?, tomorrow: Bool, endedToday: Date?, night: Bool, deadline: Date) async {
        guard close > Date() else { call.resolve(["ok": false, "why": "past"]); return }
        // Waited in the queue past the page's patience: answer now; the page retries on its next refresh.
        guard Date() < deadline else { call.resolve(["ok": false, "why": "busy"]); return }
        // The page can call this while the app is still coming to the front; iOS refuses until it's active.
        // Leave a second of the budget for the request itself.
        await Self.waitUntilActive(by: deadline.addingTimeInterval(-1))
        let state = HuntAttributes.ContentState(started: Date(), open: open, close: close, tealOpen: tealOpen,
                                                tomorrow: tomorrow, endedToday: endedToday, night: night)
        // Same window and spot, and young enough: leave it up (no end + restart flicker on every open).
        let live = Activity<HuntAttributes>.activities.filter { $0.activityState == .active || $0.activityState == .stale }
        if live.count == 1, let a = live.first, Self.same(a, attributes, state),
           let born = Self.born[a.id], Date().timeIntervalSince(born) < Self.maxAge {
            let old = a.content.state
            // Its phase moved on since it started (it's stale, or the app is back after a boundary): refresh it in
            // place so its staleDate points at the next boundary again.
            if a.activityState == .stale || old.phase(at: old.started) != state.phase(at: state.started) {
                await a.update(ActivityContent(state: state, staleDate: state.nextBoundary, relevanceScore: 50))
            } else if old.night != night {
                // Only Night mode changed: recolor it. Same `started`, so the same phase, staleDate and progress bars.
                var recolored = old
                recolored.night = night
                await a.update(ActivityContent(state: recolored, staleDate: old.nextBoundary, relevanceScore: 50))
            }
            call.resolve(["ok": true, "kept": true]); return
        }
        await Self.endAll()
        var why = ""
        for _ in 0..<3 {
            do {
                // Stale at the next boundary: iOS redraws then and the view moves the headline on one phase.
                // A middle relevance so we don't outrank a delivery or ride in the Dynamic Island.
                let a = try Activity.request(attributes: attributes,
                                             content: ActivityContent(state: state, staleDate: state.nextBoundary,
                                                                      relevanceScore: 50))
                Self.born = [a.id: Date()]
                call.resolve(["ok": true, "kept": false]); return
            } catch {
                why = "\(error) (\(error.localizedDescription))"
                // Retry after a second only if that still answers within the budget.
                guard Date().addingTimeInterval(1) < deadline else { break }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
        call.resolve(["ok": false, "why": why])
    }

    @objc func stop(_ call: CAPPluginCall) {
        guard #available(iOS 16.2, *) else { call.resolve(); return }
        let reply = SendableCall(call: call)
        Task { @MainActor in
            // In the same queue as start: it ends what an earlier start made, and a start that comes after it
            // (switch off, then quickly on) waits for it, so this can't end the new banner.
            let before = Self.startQueue
            let mine = Task { @MainActor in
                await before?.value
                await Self.endAll()
            }
            Self.startQueue = mine
            await mine.value
            reply.resolve()
        }
    }

    @MainActor static func waitUntilActive(by deadline: Date) async {
        while UIApplication.shared.applicationState != .active && Date() < deadline {
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    @available(iOS 16.2, *)
    @MainActor static func endAll() async {
        for a in Activity<HuntAttributes>.activities { await a.end(nil, dismissalPolicy: .immediate) }
        born = [:]
    }

    /// Restart a kept banner once it's this old, well before iOS ends it at about 8 hours.
    static let maxAge: TimeInterval = 6 * 3600

    /// When each running banner was started (activity id → date), kept across app launches.
    static var born: [String: Date] {
        get {
            let d = UserDefaults.standard.dictionary(forKey: "liveHuntBorn") as? [String: Double] ?? [:]
            return d.mapValues { Date(timeIntervalSince1970: $0) }
        }
        set { UserDefaults.standard.set(newValue.mapValues { $0.timeIntervalSince1970 }, forKey: "liveHuntBorn") }
    }

    /// Same spot and the same window (everything but `started`, which is just when it was drawn, and `night`, its colors).
    @available(iOS 16.2, *)
    static func same(_ a: Activity<HuntAttributes>, _ attr: HuntAttributes, _ state: HuntAttributes.ContentState) -> Bool {
        let x = a.attributes
        var old = a.content.state
        old.started = state.started
        old.night = state.night
        return x.spot == attr.spot && x.place == attr.place && x.zone == attr.zone && x.area == attr.area
            && x.kind == attr.kind && old == state
    }
}

/// Capacitor's view controller plus our in-app plugin (ios_patch.py makes it the SceneDelegate window's root).
class MainViewController: CAPBridgeViewController {
    override open func capacitorDidLoad() {
        bridge?.registerPluginInstance(LiveHuntPlugin())
    }
}
