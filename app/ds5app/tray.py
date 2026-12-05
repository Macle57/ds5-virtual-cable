"""System-tray front end -- N controllers, a switch for each, and one for all.

A thin layer over `BridgeManager`, the way it used to be a thin layer over
`BridgeService`. Everything that is genuinely hard (which controller, what port,
what order to tear down in, how to survive a hard kill) lives below this file
and is shared byte for byte with the CLI. The tray adds four things: an icon
whose colour is the aggregate state, a menu of toggles, a balloon notification
when something needs attention, and the settings that make all of it survive a
reboot.

Three things this file exists to get right
------------------------------------------
**1. A way to turn it off.** The point of a virtual wired controller is that
some games only light up for one. That is not always what you want: a title
with real DualSense Bluetooth support, or a launcher that gets confused by two
pads, is better served by the native stack. So there is a master switch and a
per-controller switch, both persisted -- and "off" means the bridge stops and
the controller is left alone on Bluetooth for whatever else wants it. Nothing
is uninstalled and no driver is touched; the controller simply goes back to
being an ordinary Bluetooth pad.

**2. It should already be running.** Before this, using the tray meant
launching it and clicking Start. Now `config.autostart_on_login` puts it in the
Run key and the hotplug watcher bridges each enabled controller as it appears,
so the honest answer to "do I have to do anything after setup?" is no: turn the
controller on, and a wired DualSense shows up in Windows a few seconds later.

**3. The menu must be current, and must not move under the cursor.** These
pull in opposite directions, and the first version got the balance wrong in a
way that is worth spelling out because the pystray documentation invites it.

`text`, `checked`, `visible` and `enabled` may all be CALLABLES, so the menu is
built exactly once in `_menu()` and every dynamic thing in it is a lambda over
the latest snapshot; controllers come and go by flipping `visible` on a fixed
bank of slots, which is why `MAX_SLOTS` exists. What is NOT true -- and what
this file assumed for a while -- is that those callables are re-evaluated when
the menu is opened. On Windows they are not. `pystray._win32` evaluates every
one of them in `_update_menu()` and bakes the answers into a native HMENU;
right-clicking the icon only calls `TrackPopupMenuEx` on that cached handle. So
the menu froze at the moment `_mark_ready()` built it -- before any controller
had been discovered -- and stayed frozen. The bug the user sees is: plug in a
second controller, watch the console bridge it, open the menu, and be told
there is one. Then click any row, and the menu is suddenly right -- because
pystray wraps every item's action in `_handler`, which calls `update_menu()`
afterwards. "Rescan for controllers" appeared to be what fixed it. It was not:
the click was.

So `_refresh_now()` fingerprints what the menu RENDERS (`_menu_key`) and calls
`icon.update_menu()` when that changes -- which is the documented contract for
dynamic menus, and rare, because the fingerprint deliberately ignores the
report rate ticking between 249/s and 251/s. The other half is `_menu_open`:
`update_menu()` destroys the HMENU it replaces, `TrackPopupMenuEx` is modal on
the message-loop thread, and this refresh runs on another thread -- so a
rebuild that lands while the menu is on screen would destroy the menu somebody
is reading. `_watch_menu_visibility()` wraps pystray's own notify handler to
know when that is, and a rebuild that arrives during it is deferred to the
moment the menu closes.

**4. A click is an intent, not an order to move hardware right now.** Starting
a bridge takes seconds and cloaking a pad talks to a kernel driver, and a user
working a menu of checkboxes will click three of them in four seconds. So every
toggle updates the config file and the checkbox INSTANTLY, but the side effects
are debounced: each click (re)arms one `APPLY_DELAY_S` timer, and when it
expires the DIFF between what the user asked for (`_pending`) and what the
manager is actually doing is applied -- so a box ticked and unticked inside the
window is a no-op, and three clicks cost one apply pass. See `_poke_apply` /
`_apply_now` for the mechanics and `_quit` for why quitting CANCELS rather than
flushes.

A note on the menu's shape, because it was tried the other way first: pystray
cannot make one item both a checkbox you can click and a submenu you can open.
`MenuItem` takes a single `action` that is either a callable or a `Menu`, and
`MenuItem.__call__` refuses to invoke a `Menu` action; on Windows the backend
would even RENDER `checked` on a submenu item (`_win32._create_menu_item` sets
MFS_CHECKED and hSubMenu independently), but an MF_POPUP item never sends
WM_COMMAND, so the checkmark would be a picture of a control rather than a
control. Hence the fallback shape: a checkable "Bridging enabled" row with a
"Controllers" submenu next to it, and the same pair for hiding.

Why pystray and not tkinter: a tray icon is what a background utility should
be, a tkinter window is one more thing to minimise, and pystray's Windows
backend already exposes native balloon notifications through `icon.notify()` --
so there is no third notification dependency (win10toast is unmaintained; plyer
pulls in a stack for one call). Pillow draws the icon in memory, so no image
file has to ship or be found at runtime, which also keeps the frozen exe a
single file.

    ds5bridge tray [--serial BDADDR] [--no-hotplug]
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time

from . import _bootstrap  # noqa: F401  (sys.path side effect)
from . import __version__ as VERSION
from . import autostart as A
from . import config as K
from . import controller as C
from . import icon_art as IA
from . import manager as M
from . import service as S
from . import update as U
from . import winsvc as W

log = logging.getLogger("ds5app.tray")

REFRESH_S = 2.0

#: How long the cached "start at login" answer is trusted before the poll
#: thread asks Task Scheduler again. The dashboard streams that answer 30
#: times a second and the menu reads it on every rebuild, and `schtasks` is a
#: subprocess -- so it is read on this cadence, at every toggle, and at every
#: dashboard save, never on demand.
AUTOSTART_TTL_S = 60.0

#: The tray's own log, next to the config: `<config dir>\logs\tray.log`,
#: rotated at 2 MB x 3. A windowed exe has no console, so before this the
#: manager's event lines (every "controller appeared", every hide, every
#: teardown) went nowhere -- and "open the logs" from the dashboard would have
#: had nothing to open.
LOG_MAX_BYTES = 2_000_000
LOG_BACKUPS = 3

#: How long a toggled checkbox waits for the user's next click before its side
#: effects run. Two seconds is long enough to tick three boxes in one visit to
#: the menu and short enough that "I clicked it and nothing happened" never has
#: time to form as a thought. Config and checkbox state change at click time;
#: only the bridge starts/stops and HidHide cloaks wait for this.
APPLY_DELAY_S = 2.0

#: Fixed per-controller menu slots. A slot is a menu item whose `visible` is a
#: lambda, so the menu object never has to be rebuilt (see the module docstring).
#: Eight is well past anything real -- Windows tops out at four DualSenses for
#: most games -- and an invisible slot costs nothing.
MAX_SLOTS = 8

#: The Microphone submenu, in `config.MIC_MODES` order: (mode, row text).
#: Radio rows; the dashboard's help text carries the longer explanation.
MIC_ROWS = (
    (K.MIC_VOICE, "Voice chat (cancel everything the PC plays)"),
    (K.MIC_PAD, "Pad only (cancel the pad's own speaker)"),
    (K.MIC_STUDIO, "Studio (send everything)"),
)

#: Grey stopped, blue starting, green running, amber degraded, red error.
COLORS = {
    S.STOPPED:  (110, 110, 118),
    S.STARTING: (70, 130, 200),
    S.RUNNING:  (60, 170, 90),
    S.DEGRADED: (215, 155, 40),
    S.STOPPING: (110, 110, 118),
    S.ERROR:    (200, 60, 60),
}
DISABLED_COLOR = (86, 86, 92)


def _icon_image(rgb, battery: int | None, count: int = 0, size: int = 64):
    """A DualSense-ish silhouette in the state colour, with a battery bar.

    Drawn rather than loaded: a bundled .ico is one more thing for a one-file
    exe to unpack and find, and at 64 px the shape only has to read as "a
    gamepad" at 16 px.

    `count` is how many controllers are bridged. Two pads at 16 px is an
    unreadable smudge, so a second one is a pip in the corner instead.
    """
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 64.0
    # body and sticks: the same drawing the packaged .ico is made from
    IA.draw_pad(d, rgb, s)
    if count > 1:
        # A filled pip, outlined so it stays visible against the body colour.
        d.ellipse([44 * s, 2 * s, 62 * s, 20 * s], fill=(30, 30, 34, 255))
        d.ellipse([46 * s, 4 * s, 60 * s, 18 * s], fill=rgb + (255,))
    if battery is not None:
        w = max(2, int(48 * s * min(100, max(0, battery)) / 100))
        low = battery <= C.BATTERY_WARN_PERCENT
        d.rectangle([8 * s, 52 * s, 56 * s, 58 * s], fill=(0, 0, 0, 90))
        d.rectangle([8 * s, 52 * s, 8 * s + w, 58 * s],
                    fill=(215, 60, 60, 255) if low else (60, 190, 100, 255))
    return img


def _is_elevated() -> bool:
    """Module-level seam over `hidhide.is_elevated`, so tests can pin it."""
    try:
        from . import hidhide as HH

        return HH.is_elevated()
    except Exception:  # noqa: BLE001
        return False


def _open_url_deelevated(url: str) -> bool:
    """Open a URL in the default browser WITHOUT passing our token on.

    As SYSTEM (the service child): with the signed-in user's own token, via
    `winsvc.open_url_as_user` -- explorer would otherwise start the browser
    as SYSTEM. Elevated on Windows: `explorer.exe <url>` -- the shell opens
    it with the desktop's ordinary token (`_open_dashboard` says why that
    matters). Otherwise `webbrowser.open`, which is the right call when there
    is no elevation to shed. Returns whether a launch was attempted
    successfully.
    """
    if sys.platform == "win32" and W.is_system():
        try:
            if W.open_url_as_user(url):
                return True
        except Exception:  # noqa: BLE001
            log.debug("open_url_as_user failed", exc_info=True)
    if sys.platform == "win32" and _is_elevated():
        try:
            import subprocess

            subprocess.Popen(["explorer.exe", url], close_fds=True)
            return True
        except Exception:  # noqa: BLE001
            log.debug("explorer.exe could not open %s", url, exc_info=True)
    import webbrowser

    return bool(webbrowser.open(url))


def logs_dir() -> str:
    """Where the tray writes its log: `<config dir>\\logs`. Never creates."""
    return os.path.join(K.config_dir(), "logs")


def install_file_log() -> str | None:
    """Send the `ds5app` loggers to a rotating file. -> its path, or None.

    Best effort and never fatal: a read-only profile costs the log, not the
    tray. `ds5app` is raised to INFO so the manager's `_emit` lines (which it
    already logs at that level) land in the file; the root logger and its
    handlers are left alone, so a console run prints exactly what it did.
    """
    try:
        from logging.handlers import RotatingFileHandler

        d = logs_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "tray.log")
        h = RotatingFileHandler(path, maxBytes=LOG_MAX_BYTES,
                                backupCount=LOG_BACKUPS, encoding="utf-8")
        h.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        h.setLevel(logging.INFO)
        pkg = logging.getLogger("ds5app")
        pkg.addHandler(h)
        if pkg.level == logging.NOTSET or pkg.level > logging.INFO:
            pkg.setLevel(logging.INFO)
        return path
    except Exception:  # noqa: BLE001
        log.debug("could not open the log file", exc_info=True)
        return None


def short(serial: str) -> str:
    """A bdaddr shortened for a menu. Keeps both ends -- the middle is noise."""
    s = (serial or "").strip()
    return s if len(s) <= 8 else f"{s[:4]}..{s[-4:]}"


def describe(c: dict) -> str:
    """One controller as a single menu line.

    Reads left to right as identity, then what it is doing, then why you might
    care: 'a0fa..d8bb  running 250/s  20%'.
    """
    label = (c.get("label") or "").strip()
    name = f"{label} ({short(c['serial'])})" if label else short(c["serial"])
    bits = [name]
    if not c.get("enabled"):
        bits.append("off")
    elif not c.get("present"):
        bits.append("not connected")
    elif c["state"] == S.RUNNING:
        bits.append(f"{c.get('reports_per_s') or 0:.0f}/s")
    elif c.get("linger_left_s") is not None:
        # Offline, but its virtual controller is being held for its return
        # (config.disconnect_linger): a different promise from "offline".
        bits.append(f"waiting to reconnect, {int(c['linger_left_s'])}s left")
    elif c["state"] == S.STOPPED and c.get("error"):
        bits.append("failed")
    else:
        bits.append(str(c["state"]))
    bat = c.get("battery_percent")
    if bat is not None:
        bits.append(f"{bat}%")
    return "  ".join(bits)


class TrayApp:
    #: Class-level defaults so an instance whose __init__ was bypassed (the
    #: test rig builds them with __new__) still renders a menu and a state
    #: frame: every menu lambda goes through U.* helpers that accept None.
    updater = None
    #: Whether `updater` has its daily loop running (`config.update_check`).
    #: The object itself may outlive the loop: a found update stays
    #: installable after the user switches the check off.
    _update_loop_on = False
    #: `time.time()` of the last check attempt, for the dashboard.
    _update_checked_at = None
    #: What the last check attempt raised, if anything (`update.error`);
    #: None after a check that returned, whatever it returned.
    _update_error = None
    #: An "Install update" is in flight (download, hand-off, exit).
    _update_installing = False
    #: (enabled, mode) as last read from the machine -- see AUTOSTART_TTL_S.
    _autostart_cache = (False, "none")
    _autostart_checked_at = 0.0
    _elevated = False
    _has_hidhide = False
    service_child = False
    _exit_code = 0

    def __init__(self, args):
        self.args = args
        self.icon = None
        self._stop = threading.Event()
        #: Under the Windows service (winsvc.py) this tray is the service's
        #: child: Quit stops the service (exit code EXIT_STOP_SERVICE, which
        #: the supervisor reads as "do not restart me"), a stop from the
        #: service arrives on a named event, and everything else is the same.
        self.service_child = bool(getattr(args, "service_child", False))
        self._exit_code = 0
        self._busy: dict[str, bool] = {}
        self._lock = threading.Lock()
        #: What the menu looked like the last time it was actually rebuilt, and
        #: whether a rebuild is waiting for an open menu to close. See point 3
        #: of the module docstring.
        self._menu_key_built: tuple | None = None
        self._menu_open = False
        self._menu_dirty = False
        #: The debounced-intent ledger -- see point 4 of the module docstring.
        #: Keys are "master", ("enabled", serial) and ("hide", serial); the
        #: value is what the user last asked for. An entry exists only between
        #: a click and the apply pass that honoured (or no-op'd) it, so the
        #: rule for reading state anywhere in this file is: pending first,
        #: then the snapshot. Guarded by `_lock`, like everything else the
        #: menu handlers and the worker threads both touch.
        self._pending: dict = {}
        self._apply_timer = None
        #: `threading.Timer` in production; tests inject a hand-fired fake so
        #: that "wait two seconds" never appears in a test run.
        self._timer_factory = threading.Timer

        self.cfg = K.load()
        self._reconcile_autostart()
        self._refresh_autostart()
        self._elevated = _is_elevated()
        # A --serial on the command line is a one-run override, not a settings
        # change: it restricts this session to one controller without editing
        # what the user has chosen for every other run.
        self.only = K.norm_serial(getattr(args, "serial", None)) or None

        #: Whether HidHide is installed, decided ONCE. The menu's `visible`
        #: lambdas are evaluated on every draw and must stay cheap, and
        #: installing HidHide requires a reboot anyway, so there is nothing to
        #: notice mid-session.
        self.hidhide_cli = getattr(args, "hidhide_cli", None) or self.cfg.hidhide_cli
        self._has_hidhide = self._detect_hidhide()

        #: Background update check (None until `update_check` is on, or a
        #: manual "Check now" from the dashboard). Everything but the wiring
        #: lives in update.py, deliberately: see its module docstring, "The
        #: tray touchpoint". `_apply_update_check` is also what the dashboard
        #: reaches when it saves the `update_check` key mid-session.
        self.updater = None
        self._apply_update_check(bool(self.cfg.update_check))

        #: The dashboard's two halves, both strictly optional passengers: the
        #: telemetry hub (a UDP socket every child is told about, so live
        #: input reaches the page) and the web server itself. Either failing
        #: is a log line -- a tray that cannot serve a web page must still
        #: bridge controllers exactly as before.
        self.hub = None
        self.dash = None
        try:
            from . import telemetry as TM

            self.hub = TM.TelemetryHub()
            self.hub.start()
        except Exception:  # noqa: BLE001
            log.exception("the telemetry hub could not start; the dashboard "
                          "will have no live input")

        #: Opens each newly bridged pad's speaker once so a game's first open
        #: of it is not the slow cold one (audio_prime.py). `enabled` reads
        #: the LIVE config, so the dashboard switch applies at the next
        #: bridge-up with nothing to rebuild.
        self.primer = None
        try:
            from . import audio_prime as AP

            self.primer = AP.AutoPrimer(enabled=lambda: bool(
                getattr(self.cfg, "audio_auto_prime", True)))
        except Exception:  # noqa: BLE001
            log.exception("the speaker auto-prime is unavailable")

        self.mgr = M.BridgeManager(
            base_port=self.cfg.port_base,
            ports=self._ports(),
            enabled=self._enabled(),
            hide_bluetooth={s: cc.hide_bluetooth
                            for s, cc in self.cfg.controllers.items()},
            hide_default=self.cfg.hide_bluetooth_default,
            hidhide_cli=self.hidhide_cli,
            master_enabled=self.cfg.enabled,
            default_enabled=self.cfg.auto_bridge_new,
            usbip_exe=getattr(args, "usbip", None),
            audio_target=getattr(args, "audio_target", "speaker"),
            hotplug_interval=float(getattr(args, "hotplug_interval", 5.0)),
            linger_s=self.cfg.disconnect_linger.linger_s(),
            telemetry_port=(self.hub.port if self.hub is not None else None),
            on_event=self._on_event,
            on_enabled_changed=self._persist_enabled,
            on_master_changed=self._persist_master,
            on_port_assigned=self._persist_port,
            on_hide_changed=self._persist_hide,
            on_starting=(self.primer.expect if self.primer is not None
                         else None),
            on_bridged=(self.primer.schedule if self.primer is not None
                        else None))
        self._snap = self.mgr.snapshot()

        try:
            from . import dashboard as DB

            self.dash = DB.DashboardServer(
                hub=self.hub, snapshot_fn=self.mgr.snapshot,
                port=self.cfg.dashboard_port,
                on_config_saved=self._on_dashboard_config,
                state_extras=self._dashboard_extras,
                on_action=self._dashboard_action)
        except Exception:  # noqa: BLE001
            log.exception("the dashboard could not be constructed")

    @staticmethod
    def _detect_hidhide() -> bool:
        try:
            from . import hidhide as HH

            return HH.HidHide.detect() is not None
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _journal_count() -> int:
        """How many controllers WE have hidden. 0 on any failure.

        Drives the visibility of "Unhide everything now", so it must answer even
        when HidHide has been uninstalled underneath us -- that is precisely the
        state a user needs to escape from.
        """
        try:
            from . import hidhide as HH

            return HH.journal_count()
        except Exception:  # noqa: BLE001
            return 0

    # -- settings ----------------------------------------------------------

    def _reconcile_autostart(self) -> None:
        """THE MACHINE WINS. `config.autostart_on_login` only mirrors it.

        Two places can say whether this program starts at login, and they can
        disagree for reasons that have nothing to do with each other: the
        scheduled task is edited in Task Scheduler, by `autostart.enable()`
        called directly, by a profile migration, or by a security product
        deleting it; the config file is edited by hand and copied between
        machines. Observed straight away in practice (with the Run key this
        used to be) -- the entry was set from outside the tray and
        `autostart_on_login` stayed false.

        Only one can be the answer, and it has to be the mechanism Windows
        actually obeys. So the checkbox reads `autostart.is_enabled()` and this
        drags the config field into line at startup, which keeps the field
        honest for anything that reads it later without making it load-bearing.

        First, though, the migration: an install older than 0.5.0 registered
        start-at-login as an HKCU Run value, and Windows silently refuses to
        start an elevated program from there -- which the tray now is. The
        value is turned into the task once (`autostart.migrate_legacy`), and
        only when this process can (it is elevated as the tray; a source
        checkout that is not simply leaves the value alone).
        """
        if not A.available():
            return
        try:
            A.migrate_legacy()
        except Exception:  # noqa: BLE001  -- best effort, and logged there
            pass
        live = A.is_enabled()
        if live != self.cfg.autostart_on_login:
            self.cfg.autostart_on_login = live
            K.try_save(self.cfg)

    @staticmethod
    def _autostart_mode() -> str:
        """`task` | `service` | `none` -- how this install starts with Windows.

        `autostart.mode()` is the service work's to provide; until it exists
        the only mechanism is the scheduled task, so that is the answer
        whenever the task machinery is available at all.
        """
        mode = getattr(A, "mode", None)
        if callable(mode):
            try:
                return str(mode() or "none")
            except Exception:  # noqa: BLE001
                log.debug("autostart.mode() failed", exc_info=True)
        try:
            return "task" if A.available() else "none"
        except Exception:  # noqa: BLE001
            return "none"

    def _refresh_autostart(self) -> tuple:
        """Re-read the machine's answer into the cache. -> (enabled, mode)."""
        try:
            if not A.available():
                self._autostart_cache = (False, "none")
            else:
                self._autostart_cache = (bool(A.is_enabled()),
                                         self._autostart_mode())
        except Exception:  # noqa: BLE001
            log.debug("could not read the autostart state", exc_info=True)
        self._autostart_checked_at = time.monotonic()
        return self._autostart_cache

    def _autostart_enabled(self) -> bool:
        return bool(self._autostart_cache[0])

    def _ports(self) -> dict:
        return {s: cc.port for s, cc in self.cfg.controllers.items() if cc.port}

    def _enabled(self) -> dict:
        """The per-controller switches, with `--serial` applied on top.

        With `--serial`, everything else is off for this run only -- nothing is
        written, so the next plain launch is back to the user's real settings.
        """
        out = {s: cc.enabled for s, cc in self.cfg.controllers.items()}
        if self.only:
            out = {s: (s == self.only) for s in set(out) | {self.only}}
        return out

    def _save(self) -> None:
        # try_save, never save: an exception raised inside a pystray menu
        # handler unwinds through the Win32 message loop and takes the icon
        # with it, and a tray utility that vanishes when you click a checkbox
        # is worse than one that quietly fails to remember a setting.
        if not K.try_save(self.cfg):
            self._notify("ds5bridge", "Could not save settings to "
                                      f"{K.config_path()}")

    def _persist_enabled(self, serial: str, value: bool) -> None:
        if self.only:
            return                      # a one-run override must not be written
        self.cfg.set_enabled(serial, value)
        self._save()

    def _persist_master(self, value: bool) -> None:
        self.cfg.set_master_enabled(value)
        self._save()

    def _persist_hide(self, serial: str, value: bool) -> None:
        self.cfg.set_hide_bluetooth(serial, value)
        self._save()

    def _persist_port(self, serial: str, port: int) -> None:
        # Trap 5 from the manager's hardware testing: a controller that comes
        # back on a different port is a NEW devnode to Windows, so it loses its
        # per-device settings (button mapping, per-game bindings). The map has
        # to outlive the process for the port to be stable.
        self.cfg.get(serial).port = port
        self._save()

    def _on_dashboard_config(self, cfg) -> None:
        """The dashboard's settings panel just SAVED a config. Make it true.

        The file is already written (the dashboard goes through `config.save`
        itself); what is left is this process's copy and the running state.
        Adopting the object first means the tray's next `_save()` writes the
        dashboard's values instead of resurrecting the old ones -- the same
        stale-copy hazard `_reconcile_autostart` documents for the registry.

        The manager work is pushed through `_work`, exactly like a menu click,
        because `set_enabled(True)` blocks for as long as a bridge start takes
        and this callback runs on the dashboard's HTTP thread.
        """
        self.cfg = cfg
        # Keep-connected-after-disconnect, here and not in `apply`: it only
        # stores a number and wakes the watcher, and `_work` drops a second
        # save that arrives while the first is still running. The watcher
        # reads it on every pass, so a bridge already waiting is judged by
        # the new value.
        linger = getattr(cfg, "disconnect_linger", None)
        if linger is not None:
            self.mgr.set_linger(linger.linger_s())

        def apply():
            if self.mgr.master_enabled != bool(cfg.enabled):
                self.mgr.set_master_enabled(bool(cfg.enabled))
            for serial, cc in list(cfg.controllers.items()):
                if self.only and serial != self.only:
                    continue          # --serial is a one-run override; keep it
                if self.mgr.is_enabled(serial) != bool(cc.enabled):
                    self.mgr.set_enabled(serial, bool(cc.enabled))
                if self.mgr.is_hiding(serial) != bool(cc.hide_bluetooth):
                    self.mgr.set_hide_bluetooth(serial, bool(cc.hide_bluetooth))
            self.mgr.hide_default = bool(cfg.hide_bluetooth_default)
            # Autostart: the registry normally wins (`_reconcile_autostart`),
            # but a saved checkbox is the user speaking, same as the menu row.
            try:
                if A.available() and A.is_enabled() != bool(cfg.autostart_on_login):
                    A.set_enabled(bool(cfg.autostart_on_login))
            except A.AutostartError as e:
                self._notify("Start with Windows", str(e))
            self._refresh_autostart()
            # The update check used to be read once, at startup; a dashboard
            # that switches it off should stop the daily poll now, and one
            # that switches it on should not wait for the next launch.
            self._apply_update_check(bool(getattr(cfg, "update_check", True)))
            # -- SERVICE region: the automatic-install switch applies live,
            # like update_check's sibling rows (config.update_auto_install).
            if self.updater is not None:
                self.updater.auto_install = bool(cfg.update_auto_install)
            # -- end SERVICE region
            self._refresh_now()

        self._work("dashboard-config", apply)

    # -- the dashboard's window onto the tray: state extras and actions -----

    def _dashboard_extras(self) -> dict:
        """The `update`, `autostart` and `tray` fields of `/api/state`.

        Called 30 times a second per open stream, so everything here is a
        field read: the updater's answer is held under its own lock, the
        autostart answer is the cache `AUTOSTART_TTL_S` describes, and the
        elevation check was done once at startup.
        """
        info = self.updater.available if self.updater is not None else None
        enabled, mode = self._autostart_cache
        return {
            "update": {"available": info.version if info else None,
                       "url": info.page_url if info else None,
                       "checked_at": self._update_checked_at,
                       "installing": bool(self._update_installing),
                       "error": self._update_error},
            "autostart": {"enabled": bool(enabled), "mode": mode},
            "tray": {"version": VERSION, "hidhide": bool(self._has_hidhide),
                     "elevated": bool(self._elevated), "pid": os.getpid()},
        }

    def _dashboard_action(self, op: str, body: dict):
        """`POST /api/action` -> {"ok", "text"}, or None for an op not ours.

        The ops are the buttons of the dashboard's "Bridging & tray" card,
        and each one is the same code the equivalent menu row runs. The slow
        ones (a rescan can block on a bridge start, an unhide-all stops every
        bridge) are honest about it in `text` rather than making the page
        wait; the update check is synchronous because its answer IS the
        result the user pressed the button for.
        """
        handlers = {"rescan": self._act_rescan,
                    "unhide_all": self._act_unhide_all,
                    "update_check": self._act_update_check,
                    "update_install": self._act_update_install,
                    "open_logs": self._act_open_logs}
        fn = handlers.get(op)
        if fn is None:
            return None
        return fn()

    def _act_rescan(self) -> dict:
        if self._work("rescan", self.mgr.poll_once):
            return {"ok": True, "text": "Rescanning for controllers."}
        return {"ok": False, "text": "A rescan is already running."}

    def _act_unhide_all(self) -> dict:
        with self._lock:
            if self._busy.get("unhide-all"):
                return {"ok": False, "text": "Already unhiding every pad."}
            self._busy["unhide-all"] = True
        try:
            ok, text = self._do_unhide_all()
        finally:
            with self._lock:
                self._busy["unhide-all"] = False
            self._refresh_now()
        return {"ok": ok, "text": text}

    def _act_update_check(self) -> dict:
        try:
            info = self._update_check_now()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "text": f"The update check failed: {e}"}
        if info is not None:
            return {"ok": True,
                    "text": f"ds5bridge {info.version} is available "
                            f"(you have {VERSION})."}
        return {"ok": True,
                "text": f"No newer release found (you have {VERSION})."}

    def _act_update_install(self) -> dict:
        info = self.updater.available if self.updater is not None else None
        if info is None:
            return {"ok": False,
                    "text": "No update is available. Check for updates first."}
        if self._update_installing:
            return {"ok": False, "text": f"Already installing {info.version}."}
        self._update_installing = True

        def note(title: str, text: str) -> None:
            if title.lower().startswith("update failed"):
                self._update_installing = False
            self._notify(title, text)

        U.install(self.updater, notify=note, quit_cb=self._quit)
        return {"ok": True,
                "text": f"Downloading ds5bridge {info.version}. The tray "
                        f"will exit and come back once it is installed."}

    def _act_open_logs(self) -> dict:
        d = logs_dir()
        try:
            os.makedirs(d, exist_ok=True)
            if sys.platform == "win32":
                import subprocess

                # explorer.exe, as `_open_dashboard` does: from an elevated
                # tray the shell opens the folder with the desktop's token.
                subprocess.Popen(["explorer.exe", d], close_fds=True)
            else:
                import webbrowser

                webbrowser.open("file://" + d)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "text": f"Could not open {d}: {e}"}
        return {"ok": True, "text": f"Opened {d}."}

    # -- the update check, switchable at runtime ----------------------------

    def _make_updater(self):
        """An `Updater` that also stamps `_update_checked_at`.

        update.py owns the check; the tray only wants to know WHEN the last
        one ran, so the instance's `check_once` is wrapped rather than the
        class subclassed -- the loop calls it through `self`, so both the
        daily poll and a manual check land here.
        """
        # The "update available" balloon obeys the `notifications.update` switch.
        upd = U.Updater(
            notify=lambda t, x: self._notify_if("update", t, x),
            # The automatic install (config.update_auto_install) runs the
            # same code as the "Install update" row, from the updater's
            # own thread, and only after the person has said yes to the
            # box below; without an install_fn and an ask there is no
            # automatic path.
            auto_install=bool(getattr(self.cfg, "update_auto_install", True)),
            install_fn=lambda: self._act_update_install(),
            ask=self._ask_install_update)
        inner = upd.check_once

        def check_once():
            try:
                result = inner()
            except Exception as e:  # noqa: BLE001
                # update.py's own contract is "never raises"; if it ever
                # does, the page gets the reason instead of a stale answer.
                self._update_error = str(e) or e.__class__.__name__
                raise
            else:
                self._update_error = None
                return result
            finally:
                self._update_checked_at = time.time()
        upd.check_once = check_once
        return upd

    def _apply_update_check(self, enabled: bool) -> None:
        """Start or stop the daily update poll to match `update_check`.

        Idempotent. Stopping keeps the object: an update the poll already
        found stays on the menu and in the dashboard, installable; only the
        polling ends. Starting after a stop makes a fresh one, because a
        stopped `Updater` cannot be restarted.
        """
        if enabled:
            if self._update_loop_on:
                return
            try:
                self.updater = self._make_updater().start()
                self._update_loop_on = True
            except Exception:  # noqa: BLE001
                log.exception("the update check could not start")
        else:
            if not self._update_loop_on:
                return
            self._update_loop_on = False
            try:
                if self.updater is not None:
                    self.updater.stop()
            except Exception:  # noqa: BLE001
                log.debug("stopping the update check failed", exc_info=True)
            log.info("update checks are off (update_check: false)")

    def _update_check_now(self):
        """One synchronous check, whether or not the daily poll is on.

        With the poll off there is no updater yet, so a one-off is made and
        kept (unstarted): the answer has to live somewhere the menu row and
        `/api/state` can read it.
        """
        if self.updater is None:
            self.updater = self._make_updater()
        return self.updater.check_once()

    def _stop_dashboard(self) -> None:
        """Best-effort, idempotent, and never in the way of the real teardown."""
        for attr in ("dash", "hub"):
            obj = getattr(self, attr, None)
            setattr(self, attr, None)
            if obj is not None:
                try:
                    obj.stop()
                except Exception:  # noqa: BLE001
                    log.exception("stopping the %s failed", attr)

    # -- events from the manager -------------------------------------------

    def _on_event(self, serial: str, kind: str, text: str) -> None:
        print(f"  {short(serial)} {kind}: {text}", flush=True)
        if self.icon is None:
            return
        if kind == "error":
            # Never gated by a category: a bridge that died is not news a
            # person opts out of. The master switch still silences it.
            self._notify_if(None, f"ds5bridge -- {short(serial)}", text)
        elif kind == "warn":
            # Every warn the manager emits is about the controller's
            # connection (offline, gone, extras detached).
            self._notify_if("connection", f"ds5bridge -- {short(serial)}", text)
        elif kind == "battery_low":
            # Once per threshold per discharge (manager.LowBatteryAlerts);
            # the label the user gave the pad, else the short serial.
            self._notify_if("battery_low", "ds5bridge",
                            f"{self._name_of(serial)} {text}")
        elif kind == "toast":
            # The chord engine's notifications (`show_battery`, remote mode,
            # the keyboard): `category|title|body`, `{pad}` = this pad.
            parsed = M.parse_toast_event(text)
            if parsed is None:
                return
            category, title, body = parsed
            self._notify_if(category, title,
                            body.replace("{pad}", self._name_of(serial)))

    def _name_of(self, serial: str) -> str:
        try:
            label = self.cfg.controllers[K.norm_serial(serial)].label
        except (KeyError, AttributeError):
            label = ""
        return (label or "").strip() or short(serial)

    def _notifications_allow(self, category) -> bool:
        """The `notifications` config: the master switch, then the category
        (None = master switch only). Read live -- `_on_dashboard_config`
        adopts a saved config, so a toggle applies to the next balloon."""
        try:
            n = self.cfg.notifications
        except AttributeError:
            return True
        return n.allows(category) if category is not None else bool(n.enabled)

    def _notify_if(self, category, title: str, text: str) -> None:
        """`_notify`, gated by the `notifications` config."""
        if self._notifications_allow(category):
            self._notify(title, text)

    def _notify(self, title: str, text: str) -> None:
        try:
            self.icon.notify(text[:250], title)
        except Exception:  # noqa: BLE001  (no notification support is not fatal)
            pass

    # -- menu actions ------------------------------------------------------

    def _work(self, key: str, fn) -> bool:
        """Run a menu action off the UI thread, once at a time per key.

        `start()` takes seconds -- it spawns a child, waits for a socket and
        runs `usbip attach` -- and pystray calls menu handlers on the thread
        pumping the Win32 message loop. Doing this inline freezes the menu and
        the icon; doing it without the guard lets an impatient double-click
        start two bridges for one controller, which the manager's own in-flight
        guard would then have to refuse.

        Returns whether the work was actually started: False means an earlier
        run under the same key is still going, which `_apply_pending` uses to
        try again later rather than silently dropping the user's intent.
        """
        with self._lock:
            if self._busy.get(key):
                return False
            self._busy[key] = True

        def run():
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self._notify("ds5bridge", str(e))
            finally:
                with self._lock:
                    self._busy[key] = False
                self._refresh_now()
        threading.Thread(target=run, name=f"tray-{key}", daemon=True).start()
        return True

    # -- desired state: what the user has asked for, applied or not ---------

    def _desired_master(self) -> bool:
        with self._lock:
            want = self._pending.get("master")
        if want is not None:
            return bool(want)
        return bool(self._snap.get("master_enabled", True))

    def _desired_enabled(self, serial: str) -> bool:
        with self._lock:
            want = self._pending.get(("enabled", serial))
        if want is not None:
            return bool(want)
        c = self._snap.get("controllers", {}).get(serial) or {}
        return bool(c.get("enabled"))

    def _desired_hide(self, serial: str) -> bool:
        with self._lock:
            want = self._pending.get(("hide", serial))
        if want is not None:
            return bool(want)
        c = self._snap.get("controllers", {}).get(serial) or {}
        return bool(c.get("hide_bluetooth"))

    # -- the debounce: click now, move hardware in APPLY_DELAY_S ------------

    def _poke_apply(self) -> None:
        """(Re)arm the one apply timer. Called at the end of every toggle.

        One timer for the whole menu, not one per switch: the point is that a
        burst of clicks -- master off, two pads re-enabled, one hide flipped --
        settles into a single apply pass over the net difference, and separate
        timers would turn that back into four staggered ones.
        """
        with self._lock:
            if self._apply_timer is not None:
                self._apply_timer.cancel()
            t = self._timer_factory(APPLY_DELAY_S, self._apply_pending)
            t.daemon = True
            self._apply_timer = t
        t.start()

    def _apply_pending(self) -> None:
        """The timer expired with no further clicks -- run the apply pass.

        Runs on the timer thread, so it goes through `_work` like every other
        slow action. A refusal means the PREVIOUS apply pass is still running
        (a bridge start mid-flight); re-arming the timer instead of dropping is
        what keeps a click made during that window from being lost -- the diff
        is computed at execution time, so the retry always applies the newest
        intent.
        """
        if not self._work("apply", self._apply_now):
            self._poke_apply()

    def _apply_now(self) -> None:
        """Diff the intent ledger against the manager and apply the NET change.

        A switch that was flipped on and back off inside the window compares
        equal to what the manager is already doing and costs nothing -- that is
        the entire contract of the debounce, and it falls out of diffing here
        rather than remembering what each click said.

        The order is deliberate: master-off first, so the per-controller flags
        that follow are bookkeeping against an already-stopped fleet instead of
        a stop apiece; then the per-controller switches; then master-on, whose
        `start_all()` starts exactly the set the flags now describe; then the
        hides, which want the bridges in their final state so a cloak lands on
        a pad that is actually being bridged.

        Entries are cleared only if the user has not touched them again while
        this ran -- a click mid-apply re-armed the timer, and its entry stays
        pending for that next pass.
        """
        with self._lock:
            todo = dict(self._pending)
        if not todo:
            return
        want_master = todo.get("master")
        if want_master is not None and not want_master \
                and self.mgr.master_enabled:
            self.mgr.set_master_enabled(False)
        for key, want in todo.items():
            if isinstance(key, tuple) and key[0] == "enabled" \
                    and bool(want) != self.mgr.is_enabled(key[1]):
                self.mgr.set_enabled(key[1], bool(want))
        if want_master is not None and want_master \
                and not self.mgr.master_enabled:
            self.mgr.set_master_enabled(True)
        hid, shown = [], []
        for key, want in todo.items():
            if isinstance(key, tuple) and key[0] == "hide" \
                    and bool(want) != self.mgr.is_hiding(key[1]):
                self.mgr.set_hide_bluetooth(key[1], bool(want))
                (hid if want else shown).append(key[1])
        with self._lock:
            for key, want in todo.items():
                if self._pending.get(key) == want:
                    del self._pending[key]
        self._notify_hide_applied(hid, shown)

    def _notify_hide_applied(self, hid: list, shown: list) -> None:
        """ONE balloon for what an apply pass hid or unhid, however it got here.

        The per-controller path has to name the pad it is talking about; a
        coalesced click on the all-switch is about all of them, and N balloons
        for one gesture is how a helpful message becomes something a user turns
        off. Without HidHide nothing was cloaked and the CLICK already said so,
        so this stays quiet rather than repeating it two seconds later.
        """
        if not self._has_hidhide or not (hid or shown):
            return
        # THE TRUTH, NOT THE LIST. `hide_effective` is what the manager's hide
        # found in the pad's device stack (hidhide.ensure_filter): False means
        # HidHide has the entry and the filter is not attached to that device,
        # which is exactly the fresh-install case where this balloon used to
        # say "hidden" while every game still saw the pad.
        controllers = self.mgr.snapshot().get("controllers", {})
        ineffective = [(s, (controllers.get(s) or {}).get("hide_note") or "")
                       for s in hid
                       if (controllers.get(s) or {}).get("hide_effective") is False]
        if ineffective:
            s, note = ineffective[0]
            more = (f" (and {len(ineffective) - 1} more)"
                    if len(ineffective) > 1 else "")
            self._notify_if("hide", "Hide Bluetooth pad -- NOT hidden yet",
                         f"{short(s)}{more}: {note}")
            return
        if len(hid) == 1 and not shown:
            # HidHide gates IRP_MJ_CREATE, so an already-open handle is
            # untouched: a game that is running right now keeps seeing the
            # pad. Saying so here is the difference between a feature that
            # looks broken and one that looks honest.
            self._notify_if("hide", "Hide Bluetooth pad",
                         f"{short(hid[0])} is hidden. Games started "
                         f"from now on will not see the Bluetooth pad.")
        elif len(shown) == 1 and not hid:
            self._notify_if("hide", "Hide Bluetooth pad",
                         f"{short(shown[0])} is visible to everything again.")
        else:
            bits = []
            if hid:
                bits.append(f"{len(hid)} controller(s) hidden. Games started "
                            f"from now on will not see the Bluetooth pads.")
            if shown:
                bits.append(f"{len(shown)} controller(s) visible to "
                            f"everything again.")
            self._notify_if("hide", "Hide Bluetooth pads", " ".join(bits))

    def _cancel_pending(self) -> None:
        """Drop every unapplied intent and disarm the timer. Used at teardown.

        Cancelling is safe precisely because the config was written at click
        time: nothing the user chose is lost, the next launch reads the file
        and converges on it.
        """
        with self._lock:
            t, self._apply_timer = self._apply_timer, None
            self._pending.clear()
        if t is not None:
            try:
                t.cancel()
            except Exception:  # noqa: BLE001
                pass

    # -- menu toggles: instant config + checkbox, debounced hardware --------

    def _toggle_master(self, *_):
        want = not self._desired_master()
        with self._lock:
            self._pending["master"] = want
        self.cfg.set_master_enabled(want)
        self._save()
        self._poke_apply()

    def _toggle_controller(self, serial: str):
        def act(*_):
            want = not self._desired_enabled(serial)
            with self._lock:
                self._pending[("enabled", serial)] = want
            self._persist_enabled(serial, want)
            self._poke_apply()
        return act

    def _toggle_hide(self, serial: str):
        def act(*_):
            want = not self._desired_hide(serial)
            with self._lock:
                self._pending[("hide", serial)] = want
            self._persist_hide(serial, want)
            if not self._has_hidhide:
                # Said at click time, not two seconds later: with HidHide
                # absent there is no hardware side to wait for, and delaying
                # "this will do nothing" makes it read like it did something.
                self._notify_if("hide", "Hide Bluetooth pad",
                             "HidHide is not installed, so nothing is "
                             "hidden. See the user guide.")
            self._poke_apply()
        return act

    def _toggle_hide_all(self, *_):
        """One click for every controller, and for the ones not here yet.

        Hiding two pads used to be two clicks in two different rows, and there
        was no way at all to say "and anything else I plug in". This says both:
        every present controller's flag goes into the intent ledger (the
        debounced apply pushes them through the manager, which applies each to
        a running bridge), and `hide_bluetooth_default` records the same answer
        for a controller seen for the first time.

        The seed is written to BOTH halves immediately, and forgetting either
        one makes the all-switch look like it did not stick:
        `hide_bluetooth_default` seeds `hide_bluetooth` on a first sighting, so
        it is what a pad plugged in tomorrow inherits; the manager took a COPY
        of it at construction (`hide_default`), so it is also what a pad
        plugged in five minutes from now inherits, without a restart. The copy
        is assigned directly because the manager has no setter for it -- a bare
        bool store is atomic, and the manager only ever reads it as a fallback.
        It is not debounced: seeding is a pure settings write with no hardware
        behind it, exactly like the per-controller config flags.
        """
        want = not self._hide_all_checked()
        serials = [c["serial"] for c in self._controllers()]
        with self._lock:
            for serial in serials:
                self._pending[("hide", serial)] = want
        self.cfg.set_hide_bluetooth_default(want)
        for serial in serials:
            self.cfg.set_hide_bluetooth(serial, want)
        self._save()
        self.mgr.hide_default = bool(want)
        if not self._has_hidhide:
            self._notify_if("hide", "Hide Bluetooth pads",
                         "HidHide is not installed, so nothing is hidden. "
                         "See the user guide.")
        elif not serials:
            self._notify_if("hide", "Hide Bluetooth pads",
                         "No controller is connected. Pads that show up "
                         "from now on will be hidden while bridged."
                         if want else
                         "No controller is connected. Pads that show up "
                         "from now on will stay visible.")
        self._poke_apply()

    def _mic_serials(self) -> list[str]:
        """Every controller the Microphone rows answer for: each one in the
        config, plus any listed right now (`_controllers()` creates their
        entries anyway)."""
        serials = set(self.cfg.controllers)
        serials.update(c["serial"] for c in self._controllers())
        return sorted(serials)

    def _mic_checked_mode(self) -> str | None:
        """The mode the Microphone rows show as chosen: the one EVERY
        controller has, or None (no row checked) when they disagree -- a
        radio group with no third state, so a mixed selection shows nothing
        rather than claiming one pad's mode for all of them. With no
        controller at all, the mode a new one gets."""
        return self.cfg.shared_mic_mode(self._mic_serials())

    def _set_mic_mode_all(self, mode: str):
        """The action of one Microphone row: `mode` for every controller.

        A pure settings write, so not debounced (like the hide seed in
        `_toggle_hide_all`): there is no hardware behind it in this process.
        Each running bridge child follows its controller's `mic_mode` in
        config.json (`service.MicSetting`, polled every ~2 s) and switches its
        canceller and the pad's audioControl byte live, without a re-bridge.
        """
        def act(*_):
            if self.only:
                return                  # a one-run override must not be written
            serials = self._mic_serials()
            if not serials:
                self._notify("Microphone",
                             "No controller is set up yet. A new controller "
                             "starts in Voice chat.")
                return
            for serial in serials:
                self.cfg.set_mic_mode(serial, mode)
            self._save()
        return act

    def _mic_rows(self):
        """[(text, checked, action)] for the Microphone submenu -- callables
        over the latest config, so the menu stays built-exactly-once. The mode
        is bound as a default argument: a bare closure over the loop variable
        would make every row answer for the last mode."""
        return [(text,
                 lambda _i=None, m=mode: self._mic_checked_mode() == m,
                 self._set_mic_mode_all(mode))
                for mode, text in MIC_ROWS]

    def _mic_menu(self):
        """The `Microphone >` submenu: three radio rows, one per mode. Built
        once, like every other submenu here."""
        import pystray

        return pystray.Menu(*[pystray.MenuItem(text, action, checked=checked,
                                               radio=True)
                              for text, checked, action in self._mic_rows()])

    def _open_dashboard(self, *_):
        """Open the local status dashboard in whatever browser is the default.

        `webbrowser.open` can block for however long the OS takes to find and
        launch a browser, and this is a pystray menu handler, so it goes
        through `_work` like everything else slow. The port comes from the
        config so the menu item and the server (which lives elsewhere) can
        never disagree about the address.

        FROM AN ELEVATED TRAY THE BROWSER MUST NOT INHERIT THE TOKEN. The tray
        runs as administrator since 0.5.0 (see ds5bridge.spec), and a child
        started with `ShellExecute`/`webbrowser` from an elevated process is
        elevated too: an administrator Chrome that refuses to start because
        the ordinary one is running, or worse, one that runs and browses with
        admin rights. Handing the URL to `explorer.exe` instead makes the
        desktop shell -- which runs with the user's ordinary token -- open it,
        so the browser comes up de-elevated. The standard trick, and the same
        one install.ps1 used to launch the tray.
        """
        url = f"http://127.0.0.1:{getattr(self.cfg, 'dashboard_port', K.DEFAULT_DASHBOARD_PORT)}"

        def go():
            if not _open_url_deelevated(url):
                self._notify("Open dashboard",
                             f"Could not open a browser. The dashboard is at "
                             f"{url}.")
        self._work("dashboard", go)

    def _unhide_all(self, *_):
        """The panic button. Stop everything first, then force the sweep.

        Stopping first is what makes the state coherent afterwards: every
        bridge's own `stop()` unhides its controller through the normal path, so
        the forced sweep only has to deal with what a crash left behind.

        What it must never do is say "every pad is visible again" on the
        strength of an empty journal. The journal is a list of debts we know
        about, and the failure this button exists for -- 2026-08-27, "unhiding
        does not unhide" -- produces a blacklist entry with no debt recorded
        against it. On that machine, this notification was the all-clear that
        sent the user away from the one control that could still have helped.
        So the sweep's own count is reported, and then HidHide is asked.
        """
        def go():
            ok, text = self._do_unhide_all()
            self._notify("ds5bridge", text)
        self._work("unhide-all", go)

    def _do_unhide_all(self) -> tuple:
        """The work behind the panic button. -> (all clear?, what to say).

        Shared by the menu row and the dashboard's `unhide_all` action, so
        that both say the same thing about the same machine state.
        """
        from . import hidhide as HH

        self.mgr.stop_all()
        # Whose pads this is answerable for, taken BEFORE the sweep -- a
        # cleared record is a deleted record, and the serials are what the
        # visibility check below needs.
        owed = [r.get("serial") for r in HH.read_records() if r.get("serial")]
        n = HH.sweep(force=True, log_fn=lambda t: print("  " + t, flush=True))
        left = HH.journal_count()
        stray = HH.unrecorded_hidden()
        stuck = [s for s in owed if HH.pad_visible(s) is False]
        if left:
            # A record that survives the sweep is the worse failure of the
            # two and names the real culprit, so it is reported first even
            # though its pad is necessarily in `stuck` as well.
            return False, (f"{left} controller(s) could not be unhidden. Use "
                           f"HidHideClient.exe, or run `ds5bridge unhide`.")
        if stuck:
            # The blacklist can be empty and the controller still gone: the
            # HID devnode under it goes phantom, and only a re-enumeration
            # brings it back. `sweep()` has already tried, including the
            # elevated route if this process happens to have it.
            return False, (HH.power_cycle_hint(short(stuck[0]))
                           if len(stuck) == 1 else
                           f"{len(stuck)} controllers are unhidden but still "
                           f"not showing up. Switch each one off and on "
                           f"again.")
        if stray is None:
            return False, ("HidHide would not say what it is hiding, so this "
                           "cannot confirm your pads are visible. Check "
                           "HidHideClient.exe.")
        if stray:
            return False, (f"HidHide is still hiding {len(stray)} device(s) "
                           f"that ds5bridge has no record of. Run `ds5bridge "
                           f"unhide --all-hidhide`, or untick them in "
                           f"HidHideClient.exe.")
        return True, (f"Unhid {n} controller(s). Every pad is visible to "
                      f"Windows again.")

    def _toggle_autostart(self, *_):
        def act():
            want = not A.is_enabled()
            service = A.mode() == A.MODE_SERVICE
            try:
                A.set_enabled(want)
            except A.AutostartError as e:
                self._notify("Start with Windows" if service
                             else "Start at login", str(e))
                return
            self.cfg.autostart_on_login = want
            self._save()
            self._refresh_autostart()
            if service:
                self._notify("ds5bridge",
                             "ds5bridge will start with Windows, before "
                             "anyone signs in." if want else
                             "ds5bridge will no longer start with Windows "
                             "(the service stays installed; start it from "
                             "the Start menu).")
            else:
                self._notify("ds5bridge",
                             "ds5bridge will start when you log in."
                             if want else
                             "ds5bridge will no longer start at login.")
        self._work("autostart", act)

    def _ask_install_update(self, info) -> bool:
        """The question behind `update_auto_install`: a Yes/No box, on the
        updater's thread (it blocks there, which is fine: that thread has
        nothing else to do until it is answered). Plain on purpose -- not
        topmost, not forced to the foreground: a box that jumped in front
        of a full-screen game would be its own kind of interruption, so it
        waits behind, with the taskbar flashing, and the toast has already
        said what it is about. No is the default button: a stray Enter must
        never pull the controller out from under someone."""
        text = (f"ds5bridge {info.version} is ready to install (you have "
                f"{VERSION}).\n\n"
                f"Installing restarts the bridge: every connected controller "
                f"drops out for about a minute, so not in the middle of a "
                f"game.\n\n"
                f"Install it now?\n\n"
                f"No keeps {VERSION}. Install it any time from the tray menu "
                f"(Install update {info.version}) or the dashboard; you will "
                f"be asked again the next time ds5bridge starts.")
        return _yes_no_box(text, "ds5bridge update")

    def _install_update(self, *_):
        """The "Install update" row. All of it happens in update.py; the tray
        only supplies its own notifier and the clean way to exit -- the swap
        helper is waiting on this PID, so `_quit` (teardown, then exit) is
        exactly the right hand-off. Same path as the dashboard's button."""
        result = self._act_update_install()
        if not result.get("ok"):
            self._notify("Install update", result.get("text") or "")

    def _rescan(self, *_):
        self._work("rescan", self.mgr.poll_once)

    def _copy_status(self, *_):
        # No clipboard dependency: printing to the console the tray was
        # launched from is enough, and a hidden console is the user's choice.
        for line in self.mgr.statuses() or ["no controllers"]:
            print("  " + line, flush=True)

    def _shutdown_icon(self) -> None:
        """Break the message loop. Safe from any thread and safe twice.

        Followed by a hard-exit watchdog, which is not paranoia: measured
        2026-08-25 on the FROZEN tray, a Ctrl+Break tore the bridge down
        correctly (the virtual device really did detach) and the process then
        stayed alive with a dead bridge and a stale icon. A windowed build has
        no console, the signal never becomes a `KeyboardInterrupt` the message
        loop can see, and something in the GUI stack keeps a thread alive. By
        the time this fires the teardown has already completed and been
        verified, so there is nothing left to lose by leaving abruptly -- and a
        tray icon that will not go away is a genuinely bad user experience.
        """
        self._stop.set()
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:  # noqa: BLE001
                pass

        def _hard_exit():
            time.sleep(3.0)
            os._exit(self._exit_code)

        threading.Thread(target=_hard_exit, name="tray-exit", daemon=True).start()

    def _quit(self, *_, stop_service: bool = True):
        """Cancel unapplied intents, then tear down. CANCEL, not flush.

        Under the service, `stop_service` decides the exit code: True (the
        menu's Quit, the updater's hand-off) exits with EXIT_STOP_SERVICE so
        the supervisor stops the service rather than restarting this tray;
        False (the service itself asked, via the stop event) exits 0.

        The choice matters and was made on one question: which behaviour can
        strand a pad hidden? Cancelling cannot. A pending "hide" was never
        applied, so there is no cloak to strand; a pending "unhide" names a pad
        that IS cloaked, and `mgr.close()` unhides everything this process hid
        regardless of any intent -- each bridge's stop path uncloaks its own
        pad and the final sweep clears the journal. Flushing, by contrast, is
        the dangerous one: it could start a bridge or lay a fresh cloak
        milliseconds before `close()` tears it down, racing the three-second
        `os._exit` watchdog that `_shutdown_icon` arms -- and a cloak applied
        just before a hard exit is exactly how a pad gets stranded invisible.
        Nothing the user chose is lost either way, because every click already
        wrote the config; the next launch converges on it.
        """
        if self.service_child and stop_service:
            self._exit_code = W.EXIT_STOP_SERVICE
        self._cancel_pending()
        try:
            self.mgr.close()
        finally:
            self._shutdown_icon()

    def _quit_for_service(self) -> None:
        """The service asked us to stop (its stop event): tear down, exit 0."""
        self._quit(stop_service=False)

    def _watch_service_stop(self) -> None:
        """Under the service: a thread that waits on the supervisor's stop
        event and runs the normal Quit path when it fires. Nothing without
        the event (a tray started by hand with --service-child)."""
        if not self.service_child:
            return
        handle = W.open_stop_event()
        if handle is None:
            log.warning("--service-child without a stop event; the service "
                        "will have to terminate this tray to stop it")
            return

        def wait():
            if W.wait_event(handle):
                print("  the service asked us to stop", flush=True)
                try:
                    self._quit_for_service()
                except Exception:  # noqa: BLE001
                    log.exception("teardown on the service's stop request failed")
                    os._exit(1)

        threading.Thread(target=wait, name="service-stop", daemon=True).start()

    def _install_close_handler(self) -> None:
        """WM_CLOSE on the icon's window -- what `taskkill` (without /F) and
        the installer's stop-app send -- becomes a proper Quit instead of
        being ignored (pystray's window procedure swallows every message it
        has no handler for). Reaches into pystray's private handler table,
        exactly as `_watch_menu_visibility` does, and fails just as softly.
        """
        handlers = getattr(self.icon, "_message_handlers", None)
        if not isinstance(handlers, dict):
            return
        WM_CLOSE = 0x0010

        def on_close(_w, _l):
            print("  close requested; quitting", flush=True)
            self._quit(stop_service=False)
            return 0

        handlers[WM_CLOSE] = on_close

    # -- rendering ---------------------------------------------------------

    def _controllers(self) -> list[dict]:
        """The snapshot's controllers, in a STABLE order.

        Sorted by serial, deliberately. Enumeration order is not stable
        (`controller.py`), and a menu whose rows swap places between two
        openings is a menu you cannot click reliably.
        """
        cs = list(self._snap.get("controllers", {}).values())
        for c in cs:
            c.setdefault("label", self.cfg.get(c["serial"]).label)
        return sorted(cs, key=lambda c: c["serial"])

    def _slot(self, i: int):
        def visible(_item=None) -> bool:
            return i < len(self._controllers())

        def text(_item=None) -> str:
            cs = self._controllers()
            return describe(cs[i]) if i < len(cs) else ""

        def checked(_item=None) -> bool:
            # Desired, not actual: the checkbox must move at click time, two
            # seconds before the bridge does. The row TEXT stays actual
            # (`describe`), so a glance still says what is really running.
            cs = self._controllers()
            return self._desired_enabled(cs[i]["serial"]) if i < len(cs) \
                else False

        def action(*_):
            cs = self._controllers()
            if i < len(cs):
                self._toggle_controller(cs[i]["serial"])()

        return visible, text, checked, action

    def _hide_slot(self, i: int):
        """One row of the hide submenu -- the same fixed-slot trick as `_slot`.

        A second bank of slots rather than reusing the bridging rows: the
        bridging rows are click-to-toggle-bridging, which is the common case,
        and overloading them with a second meaning would make the frequent
        action pay for the rare one.
        """
        def visible(_item=None) -> bool:
            return self._has_hidhide and i < len(self._controllers())

        def text(_item=None) -> str:
            cs = self._controllers()
            if i >= len(cs):
                return ""
            label = (cs[i].get("label") or "").strip()
            return f"{label} ({short(cs[i]['serial'])})" if label \
                else short(cs[i]["serial"])

        def checked(_item=None) -> bool:
            # Desired, like the bridging rows: the box moves at click time.
            cs = self._controllers()
            return self._desired_hide(cs[i]["serial"]) if i < len(cs) \
                else False

        def action(*_):
            cs = self._controllers()
            if i < len(cs):
                self._toggle_hide(cs[i]["serial"])()

        return visible, text, checked, action

    def _hide_all_checked(self, _item=None) -> bool:
        """Checked only when EVERY listed controller is set to hide. Mixed
        reads off.

        This is the tri-state rule flattened for a control with two states:
        all-on renders checked, all-off and PARTIAL both render unchecked --
        pystray has no third state, so a mixed selection has to pick one, and
        the choice is made by what the next click should do. An unchecked box
        hides the remainder, which is the reason somebody opens this menu with
        one pad already hidden. Checking it on a mixed state would instead
        unhide the pad that is already hidden -- the opposite of what the row
        is for, and destructive of a setting the user made deliberately.

        Reads DESIRED state (`_desired_hide`), so the box answers for the
        click the user just made rather than the cloak that lands two seconds
        later.

        With nothing connected the row shows the SEED
        (`hide_bluetooth_default`) rather than the vacuous `all([]) is True`.
        A checkbox that is ticked when there is nothing to tick would claim a
        state that does not exist, and clicking it would then unhide-by-default
        every controller that ever appears.
        """
        cs = self._controllers()
        if not cs:
            return bool(self.cfg.hide_bluetooth_default)
        return all(self._desired_hide(c["serial"]) for c in cs)

    def _hide_all_row(self):
        """(visible, checked, action) for the top-level hide switch.

        This is the OUTER checkbox now -- "Hide Bluetooth pads while bridged"
        in the main menu, next to the per-controller submenu -- but the shape
        is unchanged: visible on exactly the rule the per-controller rows use,
        because a switch over rows that are not there explains nothing. Kept as
        a factory so the menu can stay built-exactly-once and so this is
        testable without pystray.
        """
        return (lambda _item=None: self._has_hidhide,
                self._hide_all_checked,
                self._toggle_hide_all)

    def _hide_menu(self):
        """The per-controller half of hiding -- the submenu. Built once.

        The all-switch is NOT in here any more: it is the checkable
        "Hide Bluetooth pads while bridged" row in the main menu, one level up
        (see the module docstring for why pystray cannot put the checkbox and
        the submenu on one item). This menu is only the per-pad checkboxes and
        the escape hatch.

        Two visibility rules that are deliberate:

        * with HidHide absent, the per-controller rows are HIDDEN and a single
          disabled row explains why. Greying out the checkboxes instead would
          leave an unexplained grey control, which invites a support question
          that the row answers for free.
        * `Unhide everything now` is visible whenever the journal is non-empty
          EVEN IF HidHide is undetected, because "HidHide is gone and my pad is
          still hidden" is exactly the state a user needs to escape.
        """
        import pystray

        items = []
        for i in range(MAX_SLOTS):
            visible, text, checked, action = self._hide_slot(i)
            items.append(pystray.MenuItem(text, action, checked=checked,
                                          visible=visible))
        items += [
            pystray.MenuItem("HidHide is not installed", lambda *_: None,
                             enabled=lambda _i: False,
                             visible=lambda _i: not self._has_hidhide),
            pystray.MenuItem(
                lambda _i: ("No controller connected" if self._has_hidhide
                            else ""),
                lambda *_: None, enabled=lambda _i: False,
                visible=lambda _i: (self._has_hidhide
                                    and not self._controllers())),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Unhide everything now", self._unhide_all,
                             visible=lambda _i: self._journal_count() > 0),
        ]
        return pystray.Menu(*items)

    def _title(self) -> str:
        """The tooltip, and the first row of the menu.

        An offline controller is counted apart from the bridged ones rather
        than among them. Both numbers are true -- a bridge whose Bluetooth link
        has dropped keeps its virtual device attached and feeds the game
        neutral input on purpose, which is what `running` counts -- but "2 of 2
        bridged" is not what a person wants to read about a controller they can
        see is switched off, and it is the line that made the program look
        wrong when it was merely being slow (`offline_grace`).
        """
        agg = self._snap.get("aggregate", {})
        if not self._snap.get("master_enabled", True):
            return "ds5bridge -- off"
        running, present = agg.get("running", 0), agg.get("present", 0)
        offline = agg.get("degraded", 0)
        # A subset of `offline`: bridges holding their virtual controller for
        # the pad's return (config.disconnect_linger). Said apart, because
        # "offline" reads as "about to disconnect" and these are not.
        waiting = agg.get("lingering", 0) or 0
        if not present:
            return "ds5bridge -- no controller connected"
        head = f"ds5bridge -- {running - offline} of {present} bridged"
        if offline - waiting:
            head += f", {offline - waiting} offline"
        if waiting:
            head += f", {waiting} waiting to reconnect"
        bits = [head]
        for c in self._controllers():
            bits.append("  " + describe(c))
        return "\n".join(bits)[:127]      # Win32 tooltips are capped at 128

    def _art(self) -> tuple:
        """(colour, battery, count) -- also the redraw key.

        The icon is a PNG encode on every change, and this is evaluated every
        couple of seconds forever, so the battery is bucketed to 10 % and the
        redraw only happens when this tuple actually moves.
        """
        agg = self._snap.get("aggregate", {})
        # Enabled AND present: a pad the manager remembers but that is
        # switched off (`present: False`) is not a bridge that failed to
        # come up, and must not turn the icon amber.
        cs = [c for c in self._controllers()
              if c.get("enabled") and c.get("present")]
        if not self._snap.get("master_enabled", True):
            return DISABLED_COLOR, None, 0
        if agg.get("errors"):
            state = S.ERROR
        elif agg.get("running"):
            state = (S.RUNNING if agg["running"] == len(cs) or agg["running"] > 1
                     else S.DEGRADED)
        elif any(c["state"] in (S.STARTING, S.STOPPING) for c in cs):
            state = S.STARTING
        else:
            state = S.STOPPED
        bats = [c["battery_percent"] for c in cs if c.get("battery_percent") is not None]
        return COLORS.get(state, (128, 128, 128)), (min(bats) if bats else None), \
            agg.get("running", 0)

    def _menu_key(self) -> tuple:
        """Everything the MENU shows, as one comparable value. In memory only.

        The redraw key for the menu, exactly as `_art()` is the redraw key for
        the icon, and bucketed for the same reason: the report rate moves every
        single tick, and rebuilding a native menu twice a second forever to
        keep "250/s" honest would be all cost and no benefit. Anything a person
        would actually notice -- a controller appearing or going away, a state,
        a checkbox, the battery, the count in the first row -- is in here.

        Deliberately absent: `_journal_count()`, a directory listing that is
        evaluated when the menu is rebuilt and must not be put on a two-second
        timer just to notice a change that only a click can cause -- and a
        click rebuilds the menu anyway, through pystray's own `_handler`. The
        autostart checkbox IS in here, but as the cached answer
        (`_autostart_cache`, refreshed by every toggle, every dashboard save
        and the poll thread on `AUTOSTART_TTL_S`), never as a live query: that
        is what lets a "start with Windows" flipped on the dashboard show in
        the menu straight away.
        """
        return (self._title().splitlines()[0],
                # DESIRED values for everything a checkbox renders, so the
                # menu that pystray rebuilds right after a click (its own
                # `_handler` calls `update_menu`) is recognised here as the
                # current one rather than rebuilt again two seconds later.
                self._desired_master(),
                self._hide_all_checked(),
                # A mode chosen on the dashboard (or by a sibling row) has to
                # move the radio dot without waiting for a click.
                self._mic_checked_mode(),
                self._autostart_enabled(),
                # In-memory read; this is how the "Install update" row appears
                # when the daily background check lands mid-session.
                U.menu_visible(self.updater),
                tuple((c["serial"], (c.get("label") or ""), c.get("state"),
                       self._desired_enabled(c["serial"]),
                       bool(c.get("present")),
                       self._desired_hide(c["serial"]), bool(c.get("error")),
                       c.get("battery_percent"),
                       round((c.get("reports_per_s") or 0.0) / 10.0),
                       # A lingering pad's countdown, in 5 s steps: enough
                       # to watch it move without a rebuild every tick.
                       (None if c.get("linger_left_s") is None
                        else int(c["linger_left_s"]) // 5))
                      for c in self._controllers()))

    def _sync_menu(self) -> None:
        """Rebuild the native menu if what it renders has moved. Never mid-open.

        `update_menu()` destroys the HMENU it replaces (`pystray._win32`), and
        `TrackPopupMenuEx` is modal on the message-loop thread while this runs
        on the poll thread -- so a rebuild landing while the menu is on screen
        would pull it out from under the cursor, or worse. When that is the
        case the rebuild is remembered instead, and `_watch_menu_visibility`
        runs it the moment the menu closes.

        `_menu_key_built` is only advanced by a rebuild that actually happened,
        so a deferred one is still pending on the next tick if the menu is
        somehow still open.
        """
        if self.icon is None:
            return
        key = self._menu_key()
        if key == self._menu_key_built:
            return
        with self._lock:
            if self._menu_open:
                self._menu_dirty = True
                return
            self._menu_dirty = False
        try:
            self.icon.update_menu()
        except Exception:  # noqa: BLE001  (a stale menu is not worth a crash)
            return
        self._menu_key_built = key

    def _watch_menu_visibility(self) -> None:
        """Know when the menu is on screen, by wrapping pystray's own handler.

        There is no public way to ask. `_on_notify` is what displays the menu
        and it does not return until the user has dismissed it, so wrapping it
        brackets exactly the window in which a rebuild is unsafe -- and gives
        the natural moment to run one that was deferred.

        Reaching into `_message_handlers` is reaching into a private API, so it
        is done by identity rather than by hardcoding `WM_NOTIFY`, and every
        failure is survivable: without the wrapper the menu still refreshes,
        it just refreshes without knowing whether anyone is looking at it.
        """
        handlers = getattr(self.icon, "_message_handlers", None)
        inner = getattr(self.icon, "_on_notify", None)
        if not isinstance(handlers, dict) or inner is None:
            return
        codes = [code for code, fn in handlers.items() if fn == inner]
        if not codes:
            return

        def on_notify(wparam, lparam):
            with self._lock:
                self._menu_open = True
            try:
                return inner(wparam, lparam)
            finally:
                with self._lock:
                    self._menu_open = False
                    dirty = self._menu_dirty
                if dirty:
                    self._sync_menu()

        for code in codes:
            handlers[code] = on_notify

    def _refresh_now(self) -> None:
        if self.icon is None:
            return
        self._snap = self.mgr.snapshot()
        title = self._title()
        if title != getattr(self, "_last_title", None):
            self._last_title = title
            self.icon.title = title
        rgb, bat, count = self._art()
        key = (rgb, None if bat is None else bat // 10, count)
        if key != getattr(self, "_last_art", None):
            self._last_art = key
            self.icon.icon = _icon_image(rgb, bat, count)
        # The menu OBJECT is never reassigned -- every item in it is a lambda
        # over `self._snap`. What has to be asked for is the native rebuild
        # that re-evaluates those lambdas; see point 3 of the module docstring.
        self._sync_menu()

    def _controllers_menu(self):
        """The per-controller bridging rows -- the `Controllers >` submenu.

        These used to sit at the top level; a machine with two pads made the
        main menu mostly serials, and the switch a user actually reaches for
        nine times out of ten is the master one. The rows themselves are
        unchanged -- `describe()` text, checkbox is the enable switch -- and
        the explanatory row keeps the submenu non-empty (pystray hides a
        submenu item whose menu has no visible rows), so "Controllers" never
        blinks out of existence just because the last pad powered off.
        """
        import pystray

        items = []
        for i in range(MAX_SLOTS):
            visible, text, checked, action = self._slot(i)
            items.append(pystray.MenuItem(text, action, checked=checked,
                                          visible=visible,
                                          # Greyed out, not hidden, when the
                                          # master switch is off: the row still
                                          # says what it would do.
                                          enabled=lambda _i:
                                              self._desired_master()))
        items.append(pystray.MenuItem(
            "No controller connected", lambda *_: None,
            enabled=lambda _i: False,
            visible=lambda _i: not self._controllers()))
        return pystray.Menu(*items)

    def _menu(self):
        """Built once. Every dynamic value below is a lambda -- see the docstring.

        The shape is pairs: a checkable row that answers for ALL controllers,
        with the per-controller submenu directly under it. One item doing both
        jobs was the first design and pystray cannot express it -- see the
        module docstring -- so the checkbox and the submenu are adjacent rows
        instead.
        """
        import pystray

        all_visible, all_checked, all_action = self._hide_all_row()
        items = [pystray.MenuItem(lambda _i: self._title().splitlines()[0],
                                  self._copy_status, default=True),
                 pystray.Menu.SEPARATOR,
                 pystray.MenuItem("Open dashboard", self._open_dashboard),
                 pystray.Menu.SEPARATOR,
                 pystray.MenuItem(
                     "Bridging enabled", self._toggle_master,
                     checked=lambda _i: self._desired_master()),
                 pystray.MenuItem("Controllers", self._controllers_menu()),
                 # What the pads' microphones remove, for every controller at
                 # once (per pad: the dashboard). Radio rows; none is checked
                 # when the pads disagree.
                 pystray.MenuItem("Microphone", self._mic_menu()),
                 pystray.Menu.SEPARATOR,
                 # The pair for hiding: the checkbox is the all-switch (checked
                 # only when EVERY pad is set to hide -- `_hide_all_checked`),
                 # the submenu is the per-pad boxes. The submenu stays visible
                 # on the wider rule: when HidHide is gone but the journal says
                 # we still owe a pad its visibility, the escape hatch in there
                 # is exactly what the user needs.
                 pystray.MenuItem("Hide Bluetooth pads while bridged",
                                  all_action, checked=all_checked,
                                  visible=all_visible),
                 pystray.MenuItem("Hide per controller",
                                  self._hide_menu(),
                                  visible=lambda _i: (self._has_hidhide
                                                      or self._journal_count()
                                                      > 0)),
                 pystray.Menu.SEPARATOR,
                 pystray.MenuItem("Rescan for controllers", self._rescan),
                 pystray.MenuItem(lambda _i: A.label(), self._toggle_autostart,
                                  checked=lambda _i: self._autostart_enabled(),
                                  visible=lambda _i: A.available()),
                 # Hidden until the background check finds a newer release; the
                 # action stages the download, hands off to the swap helper and
                 # quits so the helper can replace the locked exe. See update.py.
                 pystray.MenuItem(lambda _i: U.menu_text(self.updater),
                                  self._install_update,
                                  visible=lambda _i:
                                      U.menu_visible(self.updater)),
                 pystray.Menu.SEPARATOR,
                 pystray.MenuItem(self._quit_label(), self._quit)]
        return pystray.Menu(*items)

    def _quit_label(self) -> str:
        """Under the service the menu must say what Quit really does: the
        supervisor would otherwise just restart the tray, so Quit stops the
        service, and nothing bridges until it is started again."""
        return ("Quit (stops the ds5bridge service)" if self.service_child
                else "Quit")

    def _poll(self) -> None:
        while not self._stop.wait(REFRESH_S):
            try:
                if (time.monotonic() - self._autostart_checked_at
                        >= AUTOSTART_TTL_S):
                    self._refresh_autostart()
                self._refresh_now()
            except Exception:  # noqa: BLE001
                pass

    def _announce_switches(self) -> None:
        """Say out loud when a switch, not a fault, is why nothing is bridging.

        Measured 2026-08-27 on this project's own dev launcher: the master
        switch was off in the settings, so `poll_once` returned at its first
        line, so no controller was ever started -- and the console printed
        NOTHING AT ALL. Every symptom of a switch being off is identical to the
        program being broken: no bridge, no virtual pad, no error. The tray icon
        does say "off", but a developer running the console form is reading the
        console, and an empty one is indistinguishable from a hang.

        A switch is a setting somebody chose; being quiet about a fault is a
        bug, and being quiet about a choice that stops the entire program from
        doing its job is the same bug wearing better clothes.
        """
        if not self.mgr.master_enabled:
            print("  bridging is OFF -- the \"Bridging enabled\" switch in the "
                  "tray menu is unticked,\n  so no controller will be bridged "
                  "until it is turned back on.", flush=True)
            return
        off = sorted(s for s in self.mgr.known() if not self.mgr.is_enabled(s))
        for serial in off:
            print(f"  {short(serial)} is switched off in the tray menu and will "
                  f"not be bridged.", flush=True)

    # -- startup and shutdown ----------------------------------------------

    def _install_teardown_hooks(self) -> None:
        """Ctrl+Break, SIGTERM, logoff and shutdown all reach `_teardown_all`,
        which stops every bridge -- but the `raise KeyboardInterrupt` that ends
        the CLI does not escape pystray's Win32 `GetMessage` loop, so without
        the second hook the tray tears down and then lives on as a process with
        dead bridges and a stale icon. Measured 2026-08-25: CTRL_BREAK detached
        the device and the process never exited.

        THE ORDER IS LOAD-BEARING, and it is not the order these were first
        written in. `_shutdown_icon` arms a three-second `os._exit(0)`
        watchdog, so everything that must actually finish has to be registered
        BEFORE it: `mgr.close()` stops every child, detaches every virtual
        device and unhides every cloaked pad, which on a two-controller machine
        is comfortably more than three seconds of work. The other way round, a
        Ctrl+C exits the process mid-detach and leaves behind precisely the
        zombie device and the invisible controller this path exists to prevent.

        `_cancel_pending` goes first for the same reason `_quit` cancels
        rather than flushes: a debounce timer that fires mid-close would be
        applying toggles to a manager that is tearing the bridges down under
        it, and the one thing it could add is a cloak for `close()` to miss.
        """
        S.ON_TEARDOWN.append(self._cancel_pending)
        S.ON_TEARDOWN.append(self.mgr.close)
        S.ON_TEARDOWN.append(self._shutdown_icon)

    def _startup_reconcile(self) -> None:
        """Clear what a previous run's death left on the machine.

        An armed auto-re-attach and any virtual controller still attached with
        no server behind it -- neither of which is visible in this program's own
        memory, because both live in the usbip driver and outlive every process
        on this side. Synchronous and before the hotplug watcher, deliberately:
        it is two fast usbip calls, and a pass racing it would be starting
        bridges into a machine still holding the last run's wreckage.

        HidHide's half of the same job has already run, from
        `install_crash_handlers()` -> `hidhide_sweep_once()`.
        """
        try:
            self.mgr.reconcile_stale(log_fn=lambda t: print("  " + t, flush=True))
        except Exception:  # noqa: BLE001  (housekeeping must not stop the tray)
            log.exception("the startup reconciliation failed")
        # Same idea for the Windows Audio service: a bridge killed between
        # the stop and the start of its one restart this boot would leave it
        # stopped (audio_range.py). Off the UI path; a no-op when it runs.
        try:
            from . import audio_range as AR

            threading.Thread(target=AR.ensure_running_now, name="audiosrv-check",
                             daemon=True).start()
        except Exception:  # noqa: BLE001
            log.exception("the audio service check failed to start")

    # -- entry point -------------------------------------------------------

    def run(self) -> int:
        import pystray

        S.install_crash_handlers()
        self._install_teardown_hooks()

        self.icon = pystray.Icon("ds5bridge", _icon_image(COLORS[S.STOPPED], None),
                                 "ds5bridge -- starting", menu=self._menu())
        self._watch_menu_visibility()
        self._install_close_handler()
        self._watch_service_stop()
        threading.Thread(target=self._poll, name="tray-poll", daemon=True).start()

        self._startup_reconcile()

        # The dashboard, before the first bridge: its URL should already serve
        # when the "ready" balloon appears. A failure here (usually the port
        # being taken by another instance) costs the page, never the bridging.
        if self.dash is not None:
            try:
                self.dash.start()
                print(f"  dashboard at {self.dash.url}", flush=True)
            except Exception as e:  # noqa: BLE001
                print(f"  the dashboard could not start ({e}); "
                      f"bridging continues without it", flush=True)
                self.dash = None

        # This is the answer to "do I have to do anything after setup?".
        # Nothing is clicked: the watcher bridges every enabled controller that
        # is already on, and every one that appears later.
        self._announce_switches()
        if not getattr(self.args, "no_hotplug", False):
            self.mgr.start_hotplug()
        else:
            self._work("startall", self.mgr.start_all)

        try:
            self.icon.run()
        finally:
            self._stop.set()
            self._cancel_pending()
            self.mgr.close()
            self._stop_dashboard()
        return self._exit_code


def _service_already_running(args) -> bool:
    """A tray started BY HAND while the service's own tray is running would
    be a second instance fighting the first for the same ports and pads.
    Say so (a message box: there is no console) and decline. Only when the
    service is genuinely running -- a stopped service is no obstacle."""
    if getattr(args, "service_child", False) or sys.platform != "win32":
        return False
    try:
        if not W.is_running():
            return False
    except Exception:  # noqa: BLE001
        return False
    text = ("ds5bridge is already running as a Windows service -- its icon "
            "is next to the clock.\n\nTo run it by hand instead, stop the "
            "service first (right-click the icon > Quit, or "
            "`ds5bridge.exe service stop`).")
    print("  " + text.replace("\n\n", " "), flush=True)
    _message_box(text, "ds5bridge")
    return True


def _message_box(text: str, title: str) -> None:
    """A modal information box -- module-level so tests can replace it."""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)
    except Exception:  # noqa: BLE001
        pass


def _yes_no_box(text: str, title: str) -> bool:
    """A modal Yes/No question with No as the default button -- module-level
    so tests can replace it. Anything but a plain Yes (No, the close box,
    no desktop to show it on) is False."""
    try:
        import ctypes

        # MB_YESNO | MB_ICONINFORMATION | MB_DEFBUTTON2; IDYES is 6.
        return ctypes.windll.user32.MessageBoxW(
            None, text, title, 0x4 | 0x40 | 0x100) == 6
    except Exception:  # noqa: BLE001
        return False


def run_tray(args) -> int:
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError:
        print("The tray needs pystray and Pillow:\n"
              "    python -m pip install pystray pillow\n"
              "Or use `ds5bridge` (no tray) instead.", file=sys.stderr)
        return 3
    if _service_already_running(args):
        return 5
    path = install_file_log()
    if path:
        print(f"  log: {path}", flush=True)
    return TrayApp(args).run()
