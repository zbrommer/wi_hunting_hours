// App side of the Lock Screen / Dynamic Island banner (Live Activity).
// The web page calls LiveHunt.start({spot, open, close, tealOpen, tomorrow, endedToday, place, zone, area, kind})
// (times in ms since 1970; tealOpen/endedToday may be null) each time the app comes to the front; iOS only lets
// an app start a Live Activity while it's open. The banner's countdowns tick on their own, its staleDate is the
// next boundary (so iOS redraws it there and the headline moves on a phase), and iOS ends it after about 8 hours,
// so the page restarts it on every open.
// Resolves {ok, why}; the page shows a status line from it.
import ActivityKit
import Capacitor
import Foundation
import StoreKit
import UIKit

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
        Task { @MainActor in
            if let scene = UIApplication.shared.connectedScenes
                .first(where: { $0.activationState == .foregroundActive }) as? UIWindowScene {
                if #available(iOS 16.0, *) { AppStore.requestReview(in: scene) }
                else { SKStoreReviewController.requestReview(in: scene) }
            }
            call.resolve()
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
        let tomorrow = call.getBool("tomorrow") ?? false
        let attributes = HuntAttributes(spot: spot, place: call.getString("place") ?? "", zone: call.getString("zone") ?? "",
                                        area: call.getString("area") ?? "", kind: call.getString("kind") ?? "big")
        Task { @MainActor in
            // The page can call this while the app is still coming to the front; iOS refuses until it's active.
            await Self.waitUntilActive()
            await Self.endAll()
            let state = HuntAttributes.ContentState(started: Date(), open: open, close: close, tealOpen: tealOpen,
                                                    tomorrow: tomorrow, endedToday: endedToday)
            var why = ""
            for _ in 0..<3 {
                do {
                    // Stale at the next boundary: iOS redraws then and the view moves the headline on one phase.
                    // A middle relevance so we don't outrank a delivery or ride in the Dynamic Island.
                    _ = try Activity.request(attributes: attributes,
                                             content: ActivityContent(state: state, staleDate: state.nextBoundary,
                                                                      relevanceScore: 50))
                    call.resolve(["ok": true]); return
                } catch {
                    why = "\(error) (\(error.localizedDescription))"
                    try? await Task.sleep(nanoseconds: 1_000_000_000)
                }
            }
            call.resolve(["ok": false, "why": why])
        }
    }

    @objc func stop(_ call: CAPPluginCall) {
        guard #available(iOS 16.2, *) else { call.resolve(); return }
        Task { await Self.endAll(); call.resolve() }
    }

    @MainActor static func waitUntilActive() async {
        var tries = 0
        while UIApplication.shared.applicationState != .active && tries < 50 {
            tries += 1
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    @available(iOS 16.2, *)
    static func endAll() async {
        for a in Activity<HuntAttributes>.activities { await a.end(nil, dismissalPolicy: .immediate) }
    }
}

/// Capacitor's view controller plus our in-app plugin (Main.storyboard is pointed here by ios_patch.py).
class MainViewController: CAPBridgeViewController {
    override open func capacitorDidLoad() {
        bridge?.registerPluginInstance(LiveHuntPlugin())
    }
}
