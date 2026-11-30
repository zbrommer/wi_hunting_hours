// App side of the Lock Screen / Dynamic Island banner (Live Activity).
// The web page calls LiveHunt.start({spot, open, close}) (times in ms since 1970) each time the app comes
// to the front; iOS only lets an app start a Live Activity while it's open. The banner's countdowns tick
// on their own, and iOS ends it after about 8 hours, so the page restarts it on every open.
import ActivityKit
import Capacitor
import Foundation

@objc(LiveHuntPlugin)
public class LiveHuntPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "LiveHuntPlugin"
    public let jsName = "LiveHunt"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "start", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "stop", returnType: CAPPluginReturnPromise),
    ]

    @objc func start(_ call: CAPPluginCall) {
        guard #available(iOS 16.2, *) else { call.resolve(["ok": false, "why": "ios"]); return }
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { call.resolve(["ok": false, "why": "off"]); return }
        guard let spot = call.getString("spot"), let o = call.getDouble("open"), let c = call.getDouble("close") else {
            call.reject("spot, open and close are required"); return
        }
        let open = Date(timeIntervalSince1970: o / 1000), close = Date(timeIntervalSince1970: c / 1000)
        guard close > Date() else { call.resolve(["ok": false, "why": "past"]); return }
        Task {
            await Self.endAll()
            let state = HuntAttributes.ContentState(started: Date(), open: open, close: close)
            do {
                _ = try Activity.request(attributes: HuntAttributes(spot: spot),
                                         content: ActivityContent(state: state, staleDate: close))
                call.resolve(["ok": true])
            } catch {
                call.resolve(["ok": false, "why": error.localizedDescription])
            }
        }
    }

    @objc func stop(_ call: CAPPluginCall) {
        guard #available(iOS 16.2, *) else { call.resolve(); return }
        Task { await Self.endAll(); call.resolve() }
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
