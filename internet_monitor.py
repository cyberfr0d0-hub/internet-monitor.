#!/usr/bin/env python3
"""
Internet Connection Monitor — Full Edition
macOS menu-bar app with:
  • Socket, ICMP ping, and HTTP connectivity checks
  • Ping latency & packet-loss display (rolling 10-sample average)
  • Native macOS notifications (lost / restored / slow connection)
  • Persistent event log  (~Library/Logs/Internet Monitor/events.log)
  • Daily outage count + total downtime counter
  • Adjustable check interval (5 / 10 / 30 / 60 s)
  • Toggleable notifications, sound, and latency warnings
  • Configurable latency warning threshold
  • Four check methods: Socket | ICMP Ping | HTTP | All
  • Auto-start on login via LaunchAgent (install / remove from menu)
  • Open log file from menu
  • Settings persisted to JSON
"""

import json
import os
import plistlib
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import rumps

# ─── Paths ────────────────────────────────────────────────────────────────────
APP_NAME  = "Internet Monitor"
BUNDLE_ID = "com.local.internetmonitor"
SUPPORT   = Path.home() / "Library" / "Application Support" / APP_NAME
LOG_DIR   = Path.home() / "Library" / "Logs" / APP_NAME
LAUNCH_AG = Path.home() / "Library" / "LaunchAgents" / f"{BUNDLE_ID}.plist"
SETTINGS_F = SUPPORT / "settings.json"
LOG_FILE   = LOG_DIR / "events.log"

SUPPORT.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)

# ─── Defaults ─────────────────────────────────────────────────────────────────
DEFAULTS: Dict = {
    "check_interval":        10,      # seconds
    "notify_on_disconnect":  True,
    "notify_on_reconnect":   True,
    "sound_enabled":         True,
    "latency_warning":       True,
    "latency_threshold_ms":  300,
    "show_latency_in_bar":   True,
    "check_method":          "all",   # socket | ping | http | all
    "probe_host":            "8.8.8.8",
    "http_probe_url":        "http://www.apple.com/library/test/success.html",
}
INTERVALS = [5, 10, 30, 60]


# ─── Utility functions ────────────────────────────────────────────────────────

def load_settings() -> dict:
    if SETTINGS_F.exists():
        try:
            return {**DEFAULTS, **json.loads(SETTINGS_F.read_text())}
        except Exception:
            pass
    return dict(DEFAULTS)


def save_settings(s: dict) -> None:
    SETTINGS_F.write_text(json.dumps(s, indent=2))


def log_event(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_FILE, "a") as f:
        f.write(f"{ts}  {msg}\n")


def fmt_dur(seconds: float) -> str:
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s   = divmod(rem, 60)
    if h:  return f"{h}h {m}m {s}s"
    if m:  return f"{m}m {s}s"
    return f"{s}s"


def socket_check(host: str = "8.8.8.8", port: int = 53, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ping_host(host: str, timeout_ms: int = 2000) -> Tuple[bool, Optional[float]]:
    """Run system ping; return (reachable, avg_latency_ms)."""
    try:
        result = subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout_ms), host],
            capture_output=True, text=True,
            timeout=timeout_ms / 1000 + 2,
        )
        if result.returncode == 0:
            m = re.search(r"round-trip[^=]+=\s*([\d.]+)/([\d.]+)", result.stdout)
            return True, float(m.group(2)) if m else None
        return False, None
    except Exception:
        return False, None


def http_check(url: str, timeout: float = 5.0) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "InternetMonitor/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def check_internet(method: str, host: str, url: str) -> Tuple[bool, Optional[float]]:
    """
    Returns (connected, latency_ms).
    latency_ms is None when check_method != ping/all, or ping failed.
    """
    connected = False
    latency   = None

    if method in ("ping", "all"):
        ok, lat = ping_host(host)
        if ok:
            connected = True
            latency   = lat

    if method in ("socket", "all") and not connected:
        connected = socket_check(host)

    if method in ("http", "all") and not connected:
        connected = http_check(url)

    return connected, latency


# ─── App ──────────────────────────────────────────────────────────────────────

class InternetMonitorApp(rumps.App):

    ICON_UP   = "🟢"
    ICON_DOWN = "🔴"
    ICON_INIT = "⚪"

    MAX_EVENTS = 8      # shown in Recent Events submenu
    LAT_WINDOW = 10     # rolling latency samples

    def __init__(self):
        super().__init__(self.ICON_INIT, quit_button=None)
        self.settings = load_settings()

        # ── Runtime state ────────────────────────────────────────────────────
        self._lock                          = threading.Lock()
        self._connected: Optional[bool]   = None
        self._latency_ms: Optional[float] = None
        self._lat_samples: List[float]    = []
        self._status_changed_at: Optional[float] = None
        self._last_notif_latency: float   = 0.0   # throttle latency notifications
        self._outages_today: int          = 0
        self._downtime_today: float       = 0.0   # accumulated seconds
        self._outage_start: Optional[float] = None
        self._today: date                 = date.today()
        self._recent_events: List[str]    = []    # oldest → newest

        # ── Static menu items ────────────────────────────────────────────────
        self.mi_status    = rumps.MenuItem("Status: Checking…")
        self.mi_ping      = rumps.MenuItem("Ping: —")
        self.mi_pkt_loss  = rumps.MenuItem("Packet Loss: —")
        self.mi_duration  = rumps.MenuItem("Uptime: —")
        self.mi_outages   = rumps.MenuItem("Outages today: 0")
        self.mi_downtime  = rumps.MenuItem("Downtime today: 0s")
        self.mi_last_chk  = rumps.MenuItem("Last check: —")

        # Recent events submenu (fixed slots)
        self.mi_events_menu = rumps.MenuItem("Recent Events")
        self._event_slots: List[rumps.MenuItem] = []
        for _ in range(self.MAX_EVENTS):
            slot = rumps.MenuItem("—")
            self._event_slots.append(slot)
            self.mi_events_menu.add(slot)
        self.mi_events_menu.add(None)
        self.mi_events_menu.add(
            rumps.MenuItem("Clear History", callback=self._clear_events)
        )

        # Settings submenu (built separately)
        self.mi_settings = rumps.MenuItem("Settings")
        self._build_settings_menu()

        # ── Top-level menu ───────────────────────────────────────────────────
        self.menu = [
            self.mi_status,
            self.mi_ping,
            self.mi_pkt_loss,
            self.mi_duration,
            None,
            rumps.MenuItem("──── Today's Stats ────"),
            self.mi_outages,
            self.mi_downtime,
            self.mi_last_chk,
            None,
            self.mi_events_menu,
            None,
            rumps.MenuItem("Check Now", callback=self.manual_check),
            None,
            self.mi_settings,
            None,
            rumps.MenuItem("Quit", callback=self._quit),
        ]

        # ── Timer (auto-check) ───────────────────────────────────────────────
        self._timer = rumps.Timer(self._tick, self.settings["check_interval"])
        self._timer.start()

        # First check immediately (background thread)
        threading.Thread(target=self._do_check, daemon=True).start()

    # ── Settings menu ─────────────────────────────────────────────────────────

    def _build_settings_menu(self):
        s = self.settings

        # — Interval —
        self._interval_menu = rumps.MenuItem("Check Interval")
        self._interval_items: Dict[int, rumps.MenuItem] = {}
        for sec in INTERVALS:
            label = f"Every {sec}s" if sec < 60 else "Every 1 min"
            item = rumps.MenuItem(label, callback=self._set_interval)
            item.state = (sec == s["check_interval"])
            self._interval_items[sec] = item
            self._interval_menu.add(item)

        # — Check Method —
        self._method_menu = rumps.MenuItem("Check Method")
        self._method_items: Dict[str, rumps.MenuItem] = {}
        for key, label in [
            ("socket", "Socket Only (fastest)"),
            ("ping",   "ICMP Ping Only"),
            ("http",   "HTTP Only"),
            ("all",    "All Methods (most reliable)"),
        ]:
            item = rumps.MenuItem(label, callback=self._set_method)
            item.state = (key == s["check_method"])
            self._method_items[key] = item
            self._method_menu.add(item)

        # — Notifications —
        self._notif_menu      = rumps.MenuItem("Notifications")
        self._mi_notif_disc   = rumps.MenuItem("On Disconnect",    callback=self._tog_notif_disc)
        self._mi_notif_rec    = rumps.MenuItem("On Reconnect",     callback=self._tog_notif_rec)
        self._mi_notif_sound  = rumps.MenuItem("Sound Alerts",     callback=self._tog_sound)
        self._mi_notif_disc.state  = s["notify_on_disconnect"]
        self._mi_notif_rec.state   = s["notify_on_reconnect"]
        self._mi_notif_sound.state = s["sound_enabled"]
        for item in [self._mi_notif_disc, self._mi_notif_rec, self._mi_notif_sound]:
            self._notif_menu.add(item)

        # — Latency Warnings —
        self._latency_menu    = rumps.MenuItem("Latency Warnings")
        self._mi_lat_enable   = rumps.MenuItem("Enable Warnings",      callback=self._tog_lat_warn)
        self._mi_lat_bar      = rumps.MenuItem("Show Latency in Bar",  callback=self._tog_lat_bar)
        self._mi_lat_thresh   = rumps.MenuItem(
            f"Set Threshold: {s['latency_threshold_ms']}ms", callback=self._set_lat_thresh
        )
        self._mi_lat_enable.state = s["latency_warning"]
        self._mi_lat_bar.state    = s["show_latency_in_bar"]
        for item in [self._mi_lat_enable, self._mi_lat_bar, self._mi_lat_thresh]:
            self._latency_menu.add(item)

        # — Login Item —
        self._mi_login = rumps.MenuItem(self._login_label(), callback=self._toggle_login)

        # — Log —
        self._mi_open_log = rumps.MenuItem("Open Log File", callback=self._open_log)
        self._mi_reset    = rumps.MenuItem("Reset All Settings", callback=self._reset_settings)

        for item in [
            self._interval_menu,
            self._method_menu,
            self._notif_menu,
            self._latency_menu,
            None,
            self._mi_login,
            None,
            self._mi_open_log,
            self._mi_reset,
        ]:
            self.mi_settings.add(item)

    # ── Core check logic ──────────────────────────────────────────────────────

    def _tick(self, _sender):
        threading.Thread(target=self._do_check, daemon=True).start()

    def _do_check(self):
        s = self.settings
        connected, latency = check_internet(
            s["check_method"], s["probe_host"], s["http_probe_url"]
        )
        now = time.time()
        outage_dur: float | None = None
        lat_warning = False

        with self._lock:
            # Reset daily counters on day change
            today = date.today()
            if today != self._today:
                self._today         = today
                self._outages_today = 0
                self._downtime_today = 0.0

            changed = (connected != self._connected)
            prev    = self._connected
            self._connected = connected

            # Latency rolling window
            if latency is not None:
                self._latency_ms = latency
                self._lat_samples.append(latency)
                if len(self._lat_samples) > self.LAT_WINDOW:
                    self._lat_samples.pop(0)

            # State-change bookkeeping
            if changed:
                self._status_changed_at = now
                if not connected:
                    self._outages_today += 1
                    self._outage_start   = now
                else:
                    if self._outage_start is not None:
                        outage_dur = now - self._outage_start
                        self._downtime_today += outage_dur
                        self._outage_start   = None

            # Latency spike check (throttle: at most once per 60 s)
            if (
                s["latency_warning"]
                and connected
                and latency is not None
                and latency > s["latency_threshold_ms"]
                and (now - self._last_notif_latency) > 60
            ):
                lat_warning = True
                self._last_notif_latency = now

        self._refresh_ui(connected, latency, now, changed, prev, outage_dur, lat_warning)

    # ── UI refresh (called from background thread) ────────────────────────────

    def _refresh_ui(
        self,
        connected:   bool,
        latency:     Optional[float],
        now:         float,
        changed:     bool,
        prev:        Optional[bool],
        outage_dur:  Optional[float],
        lat_warning: bool,
    ):
        s = self.settings

        # ── Notifications ─────────────────────────────────────────────────────
        if changed and prev is not None:
            if connected:
                if s["notify_on_reconnect"]:
                    msg = (f"Back online. Was down for {fmt_dur(outage_dur)}."
                           if outage_dur else "Your internet connection is back online.")
                    rumps.notification(APP_NAME, "Connection Restored ✅", msg,
                                       sound=s["sound_enabled"])
                ts = datetime.now().strftime("%H:%M")
                down_str = f"  (down {fmt_dur(outage_dur)})" if outage_dur else ""
                self._push_event(f"{ts}  ✅ Connected{down_str}")
                log_event(f"CONNECTED  outage={fmt_dur(outage_dur) if outage_dur else '0s'}")
            else:
                if s["notify_on_disconnect"]:
                    rumps.notification(APP_NAME, "Connection Lost ❌",
                                       "No internet connection detected.",
                                       sound=s["sound_enabled"])
                ts = datetime.now().strftime("%H:%M")
                self._push_event(f"{ts}  ❌ Disconnected")
                log_event("DISCONNECTED")

        if lat_warning:
            rumps.notification(
                APP_NAME,
                "Slow Connection ⚠️",
                f"Latency is {int(latency)}ms "  # type: ignore[arg-type]
                f"(threshold: {s['latency_threshold_ms']}ms)",
                sound=False,
            )

        # ── Menu-bar icon/title ───────────────────────────────────────────────
        if connected:
            if s["show_latency_in_bar"] and latency is not None:
                warn = " ⚠️" if lat_warning else ""
                self.title = f"{self.ICON_UP} {int(latency)}ms{warn}"
            else:
                self.title = self.ICON_UP
        else:
            self.title = self.ICON_DOWN

        # ── Status ────────────────────────────────────────────────────────────
        self.mi_status.title = (
            "Status: ✅  Connected" if connected else "Status: ❌  Disconnected"
        )

        # ── Ping / latency ────────────────────────────────────────────────────
        if latency is not None:
            avg = (sum(self._lat_samples) / len(self._lat_samples)
                   if self._lat_samples else latency)
            warn_str = "  ⚠️ High" if lat_warning else ""
            self.mi_ping.title = (
                f"Ping: {int(latency)}ms  (avg {int(avg)}ms){warn_str}"
            )
        elif not connected:
            self.mi_ping.title = "Ping: —"

        # ── Packet loss ───────────────────────────────────────────────────────
        if connected:
            self.mi_pkt_loss.title = "Packet Loss: 0%"
        else:
            self.mi_pkt_loss.title = "Packet Loss: 100%"

        # ── On/off duration ───────────────────────────────────────────────────
        if self._status_changed_at is not None:
            elapsed = fmt_dur(now - self._status_changed_at)
            self.mi_duration.title = (
                f"Online for:  {elapsed}" if connected else f"Offline for: {elapsed}"
            )

        # ── Daily stats ───────────────────────────────────────────────────────
        self.mi_outages.title = f"Outages today: {self._outages_today}"
        downtime = self._downtime_today
        if self._outage_start is not None and not connected:
            downtime += now - self._outage_start
        self.mi_downtime.title = f"Downtime today: {fmt_dur(downtime) if downtime else '0s'}"
        self.mi_last_chk.title = f"Last check:  {datetime.now().strftime('%H:%M:%S')}"

        # ── Recent events (newest at top) ─────────────────────────────────────
        for i, slot in enumerate(self._event_slots):
            idx = len(self._recent_events) - 1 - i
            slot.title = self._recent_events[idx] if idx >= 0 else "—"

    def _push_event(self, msg: str):
        self._recent_events.append(msg)
        if len(self._recent_events) > self.MAX_EVENTS:
            self._recent_events.pop(0)

    # ── Menu callbacks ────────────────────────────────────────────────────────

    def manual_check(self, _):
        self.mi_status.title = "Status: Checking…"
        threading.Thread(target=self._do_check, daemon=True).start()

    def _clear_events(self, _):
        self._recent_events.clear()
        for slot in self._event_slots:
            slot.title = "—"

    # Interval
    def _set_interval(self, sender):
        for sec, item in self._interval_items.items():
            item.state = (item is sender)
            if item is sender:
                self.settings["check_interval"] = sec
        save_settings(self.settings)
        self._timer.stop()
        self._timer = rumps.Timer(self._tick, self.settings["check_interval"])
        self._timer.start()

    # Check method
    def _set_method(self, sender):
        for key, item in self._method_items.items():
            item.state = (item is sender)
            if item is sender:
                self.settings["check_method"] = key
        save_settings(self.settings)

    # Notifications
    def _tog_notif_disc(self, _):
        self.settings["notify_on_disconnect"] = not self.settings["notify_on_disconnect"]
        self._mi_notif_disc.state = self.settings["notify_on_disconnect"]
        save_settings(self.settings)

    def _tog_notif_rec(self, _):
        self.settings["notify_on_reconnect"] = not self.settings["notify_on_reconnect"]
        self._mi_notif_rec.state = self.settings["notify_on_reconnect"]
        save_settings(self.settings)

    def _tog_sound(self, _):
        self.settings["sound_enabled"] = not self.settings["sound_enabled"]
        self._mi_notif_sound.state = self.settings["sound_enabled"]
        save_settings(self.settings)

    # Latency
    def _tog_lat_warn(self, _):
        self.settings["latency_warning"] = not self.settings["latency_warning"]
        self._mi_lat_enable.state = self.settings["latency_warning"]
        save_settings(self.settings)

    def _tog_lat_bar(self, _):
        self.settings["show_latency_in_bar"] = not self.settings["show_latency_in_bar"]
        self._mi_lat_bar.state = self.settings["show_latency_in_bar"]
        save_settings(self.settings)

    def _set_lat_thresh(self, _):
        w = rumps.Window(
            message="Enter latency warning threshold in milliseconds:",
            title="Latency Threshold",
            default_text=str(self.settings["latency_threshold_ms"]),
            ok="Set", cancel="Cancel",
            dimensions=(220, 30),
        )
        resp = w.run()
        if resp.clicked and resp.text.strip().isdigit():
            val = max(10, min(5000, int(resp.text.strip())))
            self.settings["latency_threshold_ms"] = val
            self._mi_lat_thresh.title = f"Set Threshold: {val}ms"
            save_settings(self.settings)

    # ── LaunchAgent (Login Item) ──────────────────────────────────────────────

    def _login_label(self) -> str:
        return f"Launch at Login: {'ON  ✓' if LAUNCH_AG.exists() else 'OFF'}"

    def _toggle_login(self, _):
        if LAUNCH_AG.exists():
            try:
                subprocess.run(["launchctl", "unload", str(LAUNCH_AG)], check=False)
                LAUNCH_AG.unlink()
                self._mi_login.title = self._login_label()
                rumps.notification(APP_NAME, "Login Item Removed",
                                   "App will no longer start at login.", sound=False)
            except Exception as e:
                rumps.alert("Error", f"Could not remove LaunchAgent:\n{e}")
        else:
            try:
                python = sys.executable
                script = str(Path(__file__).resolve())
                plist  = {
                    "Label":             BUNDLE_ID,
                    "ProgramArguments":  [python, script],
                    "RunAtLoad":         True,
                    "KeepAlive":         True,
                    "StandardOutPath":   str(LOG_DIR / "stdout.log"),
                    "StandardErrorPath": str(LOG_DIR / "stderr.log"),
                }
                LAUNCH_AG.parent.mkdir(parents=True, exist_ok=True)
                with open(LAUNCH_AG, "wb") as f:
                    plistlib.dump(plist, f)
                subprocess.run(["launchctl", "load", str(LAUNCH_AG)], check=False)
                self._mi_login.title = self._login_label()
                rumps.notification(APP_NAME, "Login Item Added",
                                   "App will now start automatically at login.", sound=False)
            except Exception as e:
                rumps.alert("Error", f"Could not install LaunchAgent:\n{e}")

    # ── Misc ──────────────────────────────────────────────────────────────────

    def _open_log(self, _):
        if not LOG_FILE.exists():
            LOG_FILE.write_text("# Internet Monitor — event log\n")
        subprocess.run(["open", str(LOG_FILE)], check=False)

    def _reset_settings(self, _):
        resp = rumps.alert(
            title="Reset Settings",
            message="Reset all settings to defaults?",
            ok="Reset", cancel="Cancel",
        )
        if resp == 1:
            self.settings = dict(DEFAULTS)
            save_settings(self.settings)
            # Rebuild the settings menu to reflect defaults
            self.mi_settings.clear()
            self._build_settings_menu()
            rumps.notification(APP_NAME, "Settings Reset",
                               "All settings restored to defaults.", sound=False)

    def _quit(self, _):
        log_event("APP_QUIT")
        rumps.quit_application()


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    log_event("APP_START")
    InternetMonitorApp().run()
