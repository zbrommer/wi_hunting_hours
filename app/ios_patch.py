#!/usr/bin/env python3
"""Customize the Capacitor-generated ios/ project (run in CI after `npx cap add ios`).
Sets the app icon, a plain dark launch screen, Info.plist keys and a silent alert sound."""
import json, plistlib, struct, sys, wave, zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
from make_icons import png  # same artwork as the website icons

APP = HERE / "ios" / "App" / "App"
ASSETS = APP / "Assets.xcassets"

def solid_png(size, rgb):
    raw = zlib.compress((b"\x00" + bytes(rgb) * size) * size, 9)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")

def one_image_set(folder, name, data, extra):
    for f in folder.glob("*.png"):
        f.unlink()
    (folder / name).write_bytes(data)
    (folder / "Contents.json").write_text(json.dumps(
        {"images": [{"filename": name, "idiom": "universal", **extra}], "info": {"author": "xcode", "version": 1}}, indent=2))

# App icon: the 1024px image (no transparency, App Store rule) plus the dark and tinted appearance variants
# (iOS 18+; iOS 26 builds its Liquid Glass dark / tinted / clear looks from them instead of guessing from the
# default). Dark has a transparent background, tinted is grayscale. Icon Composer's layered .icon needs a Mac.
icons = ASSETS / "AppIcon.appiconset"
for f in icons.glob("*.png"):
    f.unlink()
entries = []
for variant, name, look in (("default", "AppIcon-1024.png", None), ("dark", "AppIcon-1024-dark.png", "dark"),
                            ("tinted", "AppIcon-1024-tinted.png", "tinted")):
    (icons / name).write_bytes(png(1024, variant=variant))
    e = {"filename": name, "idiom": "universal", "platform": "ios", "size": "1024x1024"}
    if look:
        e["appearances"] = [{"appearance": "luminosity", "value": look}]
    entries.append(e)
(icons / "Contents.json").write_text(json.dumps({"images": entries, "info": {"author": "xcode", "version": 1}}, indent=2))
# Launch screen: the page's dark background instead of Capacitor's logo (the storyboard fills the screen with it).
one_image_set(ASSETS / "Splash.imageset", "splash.png", solid_png(16, (0x13, 0x20, 0x1B)), {})

plist = APP / "Info.plist"
info = plistlib.loads(plist.read_bytes())
info.update({
    "CFBundleDisplayName": "WI Hours",
    "NSLocationWhenInUseUsageDescription": "Your location picks your shooting-hours zone and area. It stays on your phone.",
    "ITSAppUsesNonExemptEncryption": False,
    "UISupportedInterfaceOrientations": ["UIInterfaceOrientationPortrait"],
    "UIStatusBarStyle": "UIStatusBarStyleLightContent",  # white status bar text over the dark countdown bar
    "UIViewControllerBasedStatusBarAppearance": False,
    "NSSupportsLiveActivities": True,  # Lock Screen / Dynamic Island banner (widget/LiveHunt.swift)
})
info.pop("UISupportedInterfaceOrientations~ipad", None)
plist.write_bytes(plistlib.dumps(info))

# Use our CAPBridgeViewController subclass (widget/LiveHunt.swift), which registers the in-app LiveHunt plugin.
board = APP / "Base.lproj" / "Main.storyboard"
old = 'customClass="CAPBridgeViewController" customModule="Capacitor"'
text = board.read_text(encoding="utf-8")
if old not in text:
    sys.exit("Main.storyboard: CAPBridgeViewController not found (Capacitor template changed?)")
board.write_text(text.replace(old, 'customClass="MainViewController" customModule="App" customModuleProvider="target"'), encoding="utf-8")

# Also register the in-app LiveHunt plugin the way Capacitor loads npm plugins (packageClassList, read at
# launch), in case MainViewController's registration doesn't run: an unregistered plugin's calls are dropped silently.
cfg_path = APP / "capacitor.config.json"
cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
cfg["packageClassList"] = sorted(set(cfg.get("packageClassList", [])) | {"LiveHuntPlugin"})
cfg_path.write_text(json.dumps(cfg, indent="\t"), encoding="utf-8")

# Alerts vibrate but make no sound (like the website), so they don't spook game.
with wave.open(str(APP / "silence.wav"), "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\x00\x00" * 4000)
print("ios project patched")
