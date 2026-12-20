"""Miri — a voice assistant that lives in the menu bar.

No window to work in: double-tap ⌥ Option (or say "היי מירי"), talk, and Miri does it.
A small floating bubble appears only while she listens, thinks, asks, or answers — then gets out of the way.
"""

from __future__ import annotations

import importlib
import math
import os
import socket
import sys
import threading
import time
from typing import Any

import ApplicationServices as AS
import objc
from AppKit import (
    NSAppearance,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSEvent,
    NSEventMaskFlagsChanged,
    NSEventMaskKeyDown,
    NSEventModifierFlagCommand,
    NSEventModifierFlagControl,
    NSEventModifierFlagOption,
    NSEventModifierFlagShift,
    NSFont,
    NSLineBreakByWordWrapping,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSOffState,
    NSOnState,
    NSPanel,
    NSScreen,
    NSStatusBar,
    NSStatusWindowLevel,
    NSTextAlignmentRight,
    NSTextField,
    NSURL,
    NSVariableStatusItemLength,
    NSView,
    NSVisualEffectView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorStationary,
    NSWindowSharingNone,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
    NSWorkspace,
)
from Foundation import NSAttributedString, NSObject, NSTimer
from AppKit import NSFontAttributeName, NSForegroundColorAttributeName
from PyObjCTools import AppHelper

from config import settings
from core.agent import MiriAgent
from core import skydive
from core.eyes import MiriEyes, menu_bar_icon, render_app_icon
from core.overlay import MiriOverlay
from core.voice import WakeWordListener

import re as _re

# Said during the follow-up window: end the conversation quietly instead of starting a new task.
END_CONVERSATION_RE = _re.compile(r"^(תודה|תודה רבה|זהו|זה הכל|זה הכול|זהו זה|לא צריך|לא תודה|ביי|יאללה ביי|סיימנו|מספיק)[\s.!,]*$")

KEY_SPACE, KEY_ESC = 49, 53
ESC_TWICE_S = 1.0  # Skydive: Esc twice within one second = stop
# NSEventMask bits for "the user is using the mouse": moved, left/right down, dragged, scroll
_USER_MOUSE_MASK = (1 << 5) | (1 << 1) | (1 << 3) | (1 << 6) | (1 << 22)
W = 380
PAD = 16
STRIP_MIN_W, STRIP_MAX_W = 240, 900   # the glass strip grows with the text, then wraps
SPAD, SPAD_V = 26, 14
COLORS = {
    "listen": (0.98, 0.35, 0.45),
    "think": (0.65, 0.55, 0.98),
    "ask": (0.98, 0.75, 0.25),
    "ok": (0.25, 0.85, 0.55),
    "fail": (0.97, 0.42, 0.42),
}
AUTONOMY_HE = {"cautious": "זהירה", "balanced": "מאוזנת", "autonomous": "עצמאית"}
EFFORT_HE = {"none": "בלי", "minimal": "מינימלית", "low": "נמוכה", "medium": "בינונית", "high": "גבוהה",
             "xhigh": "גבוהה מאוד", "max": "מקסימלית"}
HARNESS_KEYS = ("harness", "harness_models", "harness_efforts")


_OPT_MODS: dict[str, Any] = {}


def _opt_mod(name: str):
    """George-style feature modules are optional: if one is missing or broken, its menu items just hide.
    Looked up once per launch (the menu asks on every opening)."""
    if name not in _OPT_MODS:
        try:
            _OPT_MODS[name] = importlib.import_module(f"core.{name}")
        except Exception as e:  # noqa: BLE001
            print(f"[miri] core.{name} unavailable: {e}")
            _OPT_MODS[name] = None
    return _OPT_MODS[name]


def _label(size: float, bold: bool = False, secondary: bool = False) -> NSTextField:
    t = NSTextField.labelWithString_("")
    t.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
    t.setAlignment_(NSTextAlignmentRight)
    t.setBaseWritingDirection_(1)  # right-to-left
    t.setLineBreakMode_(NSLineBreakByWordWrapping)
    t.setMaximumNumberOfLines_(0)
    t.setTextColor_(NSColor.secondaryLabelColor() if secondary else NSColor.labelColor())
    t.setSelectable_(False)
    return t


class MiriController(NSObject):
    # ------------------------------------------------------------------ setup

    def initWithAgent_(self, agent: MiriAgent):
        self = objc.super(MiriController, self).init()
        if self is None:
            return None
        self.agent = agent
        self.voice = agent.voice
        self.wake: WakeWordListener | None = None
        self._gen = 0
        self._mode = "think"
        self._pulse_t = 0.0
        self._opt_down_at = 0.0
        self._opt_clean = False
        self._last_tap = 0.0
        self._ctrl_down_at, self._ctrl_clean, self._ctrl_last_tap = 0.0, False, 0.0
        self._gate_title, self._gate_body, self._gate_buttons = "", "", ()
        self._harness_cache: list[dict[str, Any]] | None = None
        self._harness_current: dict[str, Any] = {}
        self._harness_loading = False
        self._learning = False
        self._build_status_item()
        self._build_bubble()
        self.eyes = MiriEyes.alloc().init()
        self.overlay = MiriOverlay.alloc().init()
        skydive.set_overlay_sink(lambda cmd: AppHelper.callAfter(self.overlay.apply, cmd))
        self._esc_at = 0.0
        self._install_hotkeys()
        self._timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(0.05, self, "pulse:", None, True)
        agent.add_listener(lambda ev: AppHelper.callAfter(self.on_event, ev))
        return self

    # ---- menu bar

    @objc.python_method
    def _build_status_item(self) -> None:
        self.status = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.status.button().setTitle_("")
        self.status.button().setImage_(menu_bar_icon())
        self.status.button().setToolTip_("מירי — הקש ⌥ פעמיים כדי לדבר")
        menu = NSMenu.alloc().init()
        menu.setDelegate_(self)

        def item(title: str, action: str | None, key: str = "") -> NSMenuItem:
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
            it.setTarget_(self)
            menu.addItem_(it)
            return it

        item("🎙  דברי עם מירי   (⌥ ⌥)", "talk:")
        item("⏹  עצרי   (⌥ Esc)", "stopTask:")
        menu.addItem_(NSMenuItem.separatorItem())
        auto_item = item("🛡  רמת אוטונומיה", None)
        sub = NSMenu.alloc().init()
        self.autonomy_items = {}
        for key, he in AUTONOMY_HE.items():
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(he, "setAutonomy:", "")
            it.setTarget_(self)
            it.setRepresentedObject_(key)
            sub.addItem_(it)
            self.autonomy_items[key] = it
        auto_item.setSubmenu_(sub)
        # George-style: which agent thinks, its model and how hard it thinks
        self.harness_item = item("🤖  סוכן", None)
        self.harness_menu = NSMenu.alloc().init()
        self.harness_item.setSubmenu_(self.harness_menu)
        self.model_item = item("🧩  מודל", None)
        self.model_menu = NSMenu.alloc().init()
        self.model_item.setSubmenu_(self.model_menu)
        self.full_access_item = item("🔓  גישה מלאה", "toggleFullAccess:")
        self.desktop_item = item("🖥  עבודה על המסך", "toggleDesktop:")
        menu.addItem_(NSMenuItem.separatorItem())
        self.wake_item = item("👂  האזנה ל״היי מירי״   (⌃⌃)", "toggleWake:")
        self.tts_item = None  # speech archived — answers are text on the screen
        self.eyes_item = item("👀  עיניים על המסך", "toggleEyes:")
        menu.addItem_(NSMenuItem.separatorItem())
        self.learn_item = item("🔴  התחילי ללמוד ממני", "toggleLearn:")
        self.update_item = item("⬆️  בדיקת עדכונים", "checkUpdates:")
        item("🧭  הגדרה ראשונית…", "openOnboarding:")
        item("⚙️  הגדרות…", "openSettings:", ",")
        menu.addItem_(NSMenuItem.separatorItem())
        item("יציאה", "quit:", "q")
        self.menu = menu
        self.status.setMenu_(menu)

    def menuNeedsUpdate_(self, _menu) -> None:
        for key, it in self.autonomy_items.items():
            it.setState_(NSOnState if settings.autonomy == key else NSOffState)
        self.wake_item.setState_(NSOnState if settings.wake_word_enabled else NSOffState)
        if self.tts_item is not None:
            self.tts_item.setState_(NSOnState if settings.tts_enabled else NSOffState)
        self.eyes_item.setState_(NSOnState if settings.eyes_enabled else NSOffState)
        self.full_access_item.setState_(NSOnState if settings.full_access else NSOffState)
        self.desktop_item.setState_(NSOnState if settings.desktop_enabled else NSOffState)
        self._rebuild_agent_menus()
        rec = self._recorder_obj()
        self.learn_item.setHidden_(rec is None)
        if rec is not None:
            if self._learning:
                self.learn_item.setTitle_("⏳  לומדת ממה שעשית…")
            elif getattr(rec, "recording", False):
                self.learn_item.setTitle_("⏹  סיימתי — שמרי")
            else:
                self.learn_item.setTitle_("🔴  התחילי ללמוד ממני")
            self.learn_item.setEnabled_(not self._learning)
        self.update_item.setHidden_(_opt_mod("updater") is None)
        self._refresh_harnesses()  # in the background: the next opening shows fresh sign-in state

    # ---- agents (harness) menus

    @objc.python_method
    def _refresh_harnesses(self) -> None:
        """list_harnesses() may run CLIs to check install/sign-in — never on the main thread."""
        if self._harness_loading:
            return
        h = _opt_mod("harness")
        if h is None:
            self._harness_cache = None
            return
        self._harness_loading = True

        def _go() -> None:
            try:
                items, cur = h.list_harnesses(), h.current()
            except Exception as e:  # noqa: BLE001
                print(f"[miri] list_harnesses failed: {e}")
                items, cur = None, {}
            def _done() -> None:
                self._harness_loading = False
                if items is None:
                    return
                new = (list(items), dict(cur or {}))
                if new != (self._harness_cache, self._harness_current):  # don't disturb an open menu for nothing
                    self._harness_cache, self._harness_current = new
                    self._rebuild_agent_menus()
            AppHelper.callAfter(_done)

        threading.Thread(target=_go, daemon=True).start()

    @objc.python_method
    def _current_harness(self) -> dict[str, Any]:
        cur = dict(self._harness_current)
        hid = settings.harness or cur.get("harness", "")
        if hid != cur.get("harness"):
            cur = {"harness": hid, "model": "", "effort": ""}
        cur.setdefault("model", (settings.harness_models or {}).get(hid, ""))
        cur.setdefault("effort", (settings.harness_efforts or {}).get(hid, ""))
        return cur

    @objc.python_method
    def _menu_item(self, menu, title: str, action: str | None, obj: Any = None, on: bool = False, enabled: bool = True):
        it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
        it.setTarget_(self)
        if obj is not None:
            it.setRepresentedObject_(obj)
        it.setState_(NSOnState if on else NSOffState)
        it.setEnabled_(enabled)
        menu.addItem_(it)
        return it

    @objc.python_method
    def _rebuild_agent_menus(self) -> None:
        items = self._harness_cache
        available = _opt_mod("harness") is not None
        self.harness_item.setHidden_(not available)
        self.model_item.setHidden_(not available)
        if not available:
            return
        cur = self._current_harness()
        self.harness_menu.removeAllItems()
        self.model_menu.removeAllItems()
        if items is None:
            self._menu_item(self.harness_menu, "בודקת אילו סוכנים מותקנים…", None, enabled=False)
            self.model_item.setHidden_(True)
            return
        installed = [h for h in items if h.get("installed")]
        for h in installed:
            title = h.get("name") or h.get("id")
            if not h.get("signed_in"):
                title += "  (לא מחובר)"
            self._menu_item(self.harness_menu, title, "setHarness:", h.get("id"), on=h.get("id") == cur.get("harness"))
        if not installed:
            self._menu_item(self.harness_menu, "לא נמצא סוכן מותקן", None, enabled=False)
        self.harness_menu.addItem_(NSMenuItem.separatorItem())
        self._menu_item(self.harness_menu, "התקנה והתחברות…", "openSettings:")
        h = next((x for x in items if x.get("id") == cur.get("harness")), None)
        models = (h or {}).get("models") or []
        self.model_item.setHidden_(not models)
        if not models:
            return
        self.model_item.setTitle_(f"🧩  מודל ({h.get('name') or h.get('id')})")
        mid = cur.get("model") or h.get("default_model") or ""
        for m in models:
            self._menu_item(self.model_menu, m.get("name") or m.get("id"), "setModel:", m.get("id"), on=m.get("id") == mid)
        model = next((m for m in models if m.get("id") == mid), models[0])
        efforts = model.get("efforts") or []
        if efforts:
            self.model_menu.addItem_(NSMenuItem.separatorItem())
            self._menu_item(self.model_menu, "רמת חשיבה", None, enabled=False)
            eff = cur.get("effort") or h.get("default_effort") or ""
            for e in efforts:
                self._menu_item(self.model_menu, "   " + EFFORT_HE.get(e, e), "setEffort:", e, on=e == eff)

    @objc.python_method
    def _switch_harness(self, hid: str, model: str, effort: str, done_msg: Any) -> None:
        h = _opt_mod("harness")
        if h is None:
            return

        def _go() -> None:
            try:
                cur = h.set_harness(hid, model, effort)
                ok, msg = True, done_msg(cur or {})
            except Exception as e:  # noqa: BLE001
                cur, ok, msg = None, False, f"לא הצלחתי להחליף: {e}"
            def _done() -> None:
                if cur:
                    self._harness_current = dict(cur)
                self._rebuild_agent_menus()
                self.show("", msg, "ok" if ok else "fail", hide_after=2.2)
            AppHelper.callAfter(_done)

        threading.Thread(target=_go, daemon=True).start()

    @objc.python_method
    def _harness_name(self, hid: str) -> str:
        h = next((x for x in (self._harness_cache or []) if x.get("id") == hid), None)
        return (h or {}).get("name") or hid

    def setHarness_(self, sender) -> None:
        hid = str(sender.representedObject())
        if hid == settings.harness:
            return
        model = (settings.harness_models or {}).get(hid, "")
        effort = (settings.harness_efforts or {}).get(hid, "")
        self._switch_harness(hid, model, effort, lambda cur: f"עברתי ל־{self._harness_name(cur.get('harness') or hid)} ✓")

    def setModel_(self, sender) -> None:
        cur = self._current_harness()
        mid = str(sender.representedObject())
        h = next((x for x in (self._harness_cache or []) if x.get("id") == cur.get("harness")), {}) or {}
        m = next((x for x in h.get("models") or [] if x.get("id") == mid), {}) or {}
        efforts = m.get("efforts") or []
        eff = cur.get("effort") if cur.get("effort") in efforts else (h.get("default_effort") if h.get("default_effort") in efforts
                                                                     else (efforts[0] if efforts else ""))
        name = m.get("name") or mid
        self._switch_harness(cur.get("harness", ""), mid, eff, lambda _c: f"מודל: {name} ✓")

    def setEffort_(self, sender) -> None:
        cur = self._current_harness()
        e = str(sender.representedObject())
        self._switch_harness(cur.get("harness", ""), cur.get("model", ""), e, lambda _c: f"רמת חשיבה: {EFFORT_HE.get(e, e)} ✓")

    @objc.python_method
    def _set_status_title(self) -> None:
        """The menu-bar icon is a tiny pair of eyes that mirrors Miri's state."""
        st = self.agent.state
        if self.voice.is_listening:
            key = "listen"
        elif st == "acting":
            key = "act"
        elif st == "thinking":
            key = "think"
        elif st.startswith("awaiting"):
            key = "ask"
        else:
            key = "idle"
        if key != getattr(self, "_icon_key", None):
            self._icon_key = key
            look, pupil = {"listen": ((0, -0.2), 1.25), "think": ((0.6, 0.6), 0.9), "act": ((0.7, -0.3), 0.9),
                           "ask": ((0, 0), 1.15), "idle": ((0, 0), 1.0)}[key]
            self.status.button().setImage_(menu_bar_icon(look, pupil))

    # ---- floating bubble

    @objc.python_method
    def _build_bubble(self) -> None:
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, 90), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel, NSBackingStoreBuffered, False
        )
        panel.setLevel_(NSStatusWindowLevel)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setFloatingPanel_(True)
        panel.setHidesOnDeactivate_(False)
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorStationary
        )
        panel.setSharingType_(NSWindowSharingNone)  # invisible to screenshots → never confuses Miri's own vision
        panel.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameVibrantDark"))

        fx = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, W, 90))
        fx.setMaterial_(13)  # HUD window
        fx.setBlendingMode_(0)
        fx.setState_(1)
        fx.setWantsLayer_(True)
        fx.layer().setCornerRadius_(18)
        fx.layer().setMasksToBounds_(True)
        panel.setContentView_(fx)
        self.tint = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, W, 90))
        self.tint.setWantsLayer_(True)
        self.tint.layer().setBackgroundColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(0.07, 0.06, 0.12, 0.78).CGColor())
        self.tint.layer().setCornerRadius_(18)
        self.tint.layer().setBorderWidth_(1)
        self.tint.layer().setBorderColor_(NSColor.colorWithWhite_alpha_(1, 0.10).CGColor())
        fx.addSubview_(self.tint)

        self.orb = NSView.alloc().initWithFrame_(NSMakeRect(W - PAD - 14, 0, 14, 14))
        self.orb.setWantsLayer_(True)
        self.orb.layer().setCornerRadius_(7)
        fx.addSubview_(self.orb)
        self.titleLabel = _label(13, bold=True, secondary=True)
        self.bodyLabel = _label(23)
        self.bodyLabel.setFont_(NSFont.systemFontOfSize_weight_(23, 0.23))  # medium weight, readable from afar
        fx.addSubview_(self.titleLabel)
        fx.addSubview_(self.bodyLabel)

        self.buttons = {}
        styles = {"yes": ((0.62, 0.50, 0.98, 1), (0.06, 0.04, 0.14, 1)), "all": ((1, 1, 1, 0.10), (0.93, 0.93, 0.97, 1)),
                  "no": ((1, 1, 1, 0.10), (0.93, 0.93, 0.97, 1))}
        for key, text, sel in (("yes", "כן", "yes:"), ("all", "אשרי הכל", "approveAll:"), ("no", "לא", "no:")):
            b = NSButton.buttonWithTitle_target_action_(text, self, sel)
            b.setBordered_(False)
            b.setWantsLayer_(True)
            bg, fg = styles[key]
            b.layer().setBackgroundColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(*bg).CGColor())
            b.layer().setCornerRadius_(9)
            b.setAttributedTitle_(NSAttributedString.alloc().initWithString_attributes_(text, {
                NSForegroundColorAttributeName: NSColor.colorWithSRGBRed_green_blue_alpha_(*fg),
                NSFontAttributeName: NSFont.boldSystemFontOfSize_(13) if key == "yes" else NSFont.systemFontOfSize_(13),
            }))
            fx.addSubview_(b)
            self.buttons[key] = b
        self.panel, self.fx = panel, fx

    @objc.python_method
    def show(self, title: str, body: str, mode: str = "think", buttons: tuple[str, ...] = (), hide_after: float | None = None,
             hide_when_quiet: bool = False) -> None:
        self._gen += 1
        gen = self._gen
        self._mode = mode
        r, g, b = COLORS.get(mode, COLORS["think"])
        self.orb.layer().setBackgroundColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, 1).CGColor())
        # A glass strip: big text on one line that grows sideways, and wraps only when it no longer fits.
        text = body or title
        small = title if (body and mode == "ask") else ""
        self.bodyLabel.setStringValue_(text)
        self.titleLabel.setStringValue_(small)
        self.titleLabel.setHidden_(not small)
        vf = NSScreen.mainScreen().visibleFrame()
        max_w = min(STRIP_MAX_W, vf.size.width * 0.8)
        orb_w = 14 + 12
        one_line = self.bodyLabel.cell().cellSizeForBounds_(NSMakeRect(0, 0, 10000, 10000)).width if text else 0
        btn_w = 0
        for key in ("no", "all", "yes"):
            btn = self.buttons[key]
            btn.setHidden_(key not in buttons)
            if key in buttons:
                btn.sizeToFit()
                btn_w += max(70, btn.frame().size.width + 24) + 8
        width = max(STRIP_MIN_W, min(max_w, one_line + 2 * SPAD + orb_w + 4), btn_w + 2 * SPAD)
        text_w = width - 2 * SPAD - orb_w
        body_h = min(vf.size.height * 0.45, self.bodyLabel.cell().cellSizeForBounds_(NSMakeRect(0, 0, text_w, 10000)).height) if text else 0
        title_h = 18 if small else 0
        btn_h = 32 if buttons else 0
        h = SPAD_V + btn_h + (10 if buttons else 0) + body_h + (4 if small else 0) + title_h + SPAD_V
        y = SPAD_V
        x_btn = (width - btn_w + 8) / 2  # buttons centred under the text
        for key in ("no", "all", "yes"):
            btn = self.buttons[key]
            if key in buttons:
                fw = max(70, btn.frame().size.width + 24)
                btn.setFrame_(NSMakeRect(x_btn, y, fw, 30))
                x_btn += fw + 8
        y += btn_h + (10 if buttons else 0)
        self.bodyLabel.setFrame_(NSMakeRect(SPAD, y, text_w, body_h))
        self.orb.setFrame_(NSMakeRect(width - SPAD - 14, y + body_h - min(body_h, 30) / 2 - 7 if body_h else y, 14, 14))
        y += body_h + (4 if small else 0)
        self.titleLabel.setFrame_(NSMakeRect(SPAD, y, text_w, title_h))
        radius = min(h / 2, 28)
        self.fx.layer().setCornerRadius_(radius)
        self.tint.layer().setCornerRadius_(radius)

        if settings.eyes_enabled:
            # the eyes float at the top centre; the strip hangs just below them
            self.eyes.show(self._eye_mode(mode))
            frame = NSMakeRect(self.eyes.center_x() - width / 2, self.eyes.bottom_y() - h - 4, width, h)
        else:
            frame = NSMakeRect(vf.origin.x + (vf.size.width - width) / 2, vf.origin.y + vf.size.height - h - 10, width, h)
        was_visible = bool(self.panel.isVisible())
        self.fx.setFrame_(NSMakeRect(0, 0, width, h))
        self.tint.setFrame_(NSMakeRect(0, 0, width, h))
        self.panel.setFrame_display_animate_(frame, True, was_visible)  # it stretches smoothly to the new text
        self.panel.setAlphaValue_(1.0)
        self.panel.orderFrontRegardless()
        self._set_status_title()

        if hide_after is not None:
            threading.Timer(hide_after, lambda: AppHelper.callAfter(self._hide_if, gen)).start()
        if hide_when_quiet:
            read_s = min(15.0, 2.5 + 0.06 * len(body or ""))  # time to read it (nothing is spoken)

            def _later() -> None:
                time.sleep(0.4)
                self.voice.wait_until_quiet(90)
                time.sleep(read_s)
                AppHelper.callAfter(self._hide_if, gen)
            threading.Thread(target=_later, daemon=True).start()

    @objc.python_method
    def _eye_mode(self, mode: str) -> str:
        if mode == "think" and self.agent.state == "acting":
            return "act"  # she's clicking around → the eyes follow the cursor
        return mode

    # ------------------------------------------------------------------ follow-up conversation
    # After she answers, Miri keeps listening for a few seconds: the user can go on without "היי מירי".

    @objc.python_method
    def _in_followup(self, grace: float = 0.0) -> bool:
        # grace: speech that began inside the window but ended just after it still counts
        return time.time() < getattr(self, "_followup_until", 0.0) + grace

    @objc.python_method
    def _end_followup(self) -> None:
        self._followup_until = 0.0

    @objc.python_method
    def _voice_command(self, text: str, who: Any = None) -> None:
        in_followup = self._in_followup() and not self.agent.state.startswith("awaiting")
        if in_followup:
            self._followup_used = True
        self._end_followup()
        if in_followup and END_CONVERSATION_RE.match(text.strip()):
            self.voice.speak("בכיף")
            AppHelper.callAfter(self.show, "", "בכיף 🙂", "ok", (), 1.5)
            return
        self.agent.handle_user_input(text, speaker=who)

    @objc.python_method
    def _start_followup(self, summary: str) -> None:
        gen_at_start = self._gen

        def _go() -> None:
            time.sleep(0.4)
            self.voice.wait_until_quiet(90)  # let her finish talking first
            if self._gen != gen_at_start or self.agent.state.startswith("awaiting") or self.agent.state in ("thinking", "acting"):
                return
            secs = float(settings.follow_up_seconds)
            self._followup_until = time.time() + secs
            self.voice.chime("Tink")
            AppHelper.callAfter(self.show, "מירי", summary if summary and summary != "✓" else "✓  מקשיבה, אפשר להמשיך", "listen")
            self._followup_used = False
            if not (self.wake and self.wake.running):
                # no wake-word listener: record the follow-up ourselves
                rec = self.voice.record_until_silence(max_seconds=secs, silence_seconds=1.1, source="reply")
                if rec.get("ok") and rec.get("text"):
                    self._voice_command(rec["text"], rec.get("speaker"))
                    return
                self._end_followup()
            else:
                while self._in_followup():
                    time.sleep(0.25)
                if getattr(self, "_followup_used", False):
                    return  # he went on talking — a new task is under way
            self._end_followup()
            AppHelper.callAfter(lambda: self._hide_if(self._gen))

        threading.Thread(target=_go, daemon=True).start()

    @objc.python_method
    def _wake_final(self, text: str, who: Any = None) -> bool:
        if (who or {}).get("verdict") == "not_me":
            if self.agent._speech_open.is_set():
                self.agent._speech_open.clear()
                self.agent.stop()
            return True
        return self.agent.speech_final(text, who)

    @objc.python_method
    def _hide_if(self, gen: int) -> None:
        if self._in_followup():
            return
        if gen == self._gen and not self.agent.state.startswith("awaiting") and not self.voice.is_listening:
            self.panel.orderOut_(None)
            self.eyes.hide()
        self._set_status_title()

    def pulse_(self, _timer) -> None:
        if not self.panel.isVisible():
            return
        self._pulse_t += 0.05
        busy = self._mode in ("listen", "think") or self.agent.state in ("thinking", "acting")
        speed = 7.0 if self._mode == "listen" else 4.0
        self.orb.setAlphaValue_(0.55 + 0.45 * math.sin(self._pulse_t * speed) if busy else 1.0)

    # ------------------------------------------------------------------ hotkeys

    @objc.python_method
    def _install_hotkeys(self) -> None:
        mask = NSEventMaskKeyDown | NSEventMaskFlagsChanged
        NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, self._on_key_event)

        def local(ev):
            self._on_key_event(ev)
            return ev

        NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, local)
        # take-over detection: real mouse use anywhere (Miri's own synthetic events are filtered out)
        NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(_USER_MOUSE_MASK, lambda ev: self._on_user_input(ev, "mouse"))

    @objc.python_method
    def _on_user_input(self, ev, kind: str) -> None:
        if not self.agent.busy:
            return
        skydive.activity.user_input(kind, _event_pid(ev))

    @objc.python_method
    def _on_key_event(self, ev) -> None:
        flags = ev.modifierFlags()
        opt = bool(flags & NSEventModifierFlagOption)
        others = bool(flags & (NSEventModifierFlagCommand | NSEventModifierFlagControl | NSEventModifierFlagShift))
        now = time.time()
        if ev.type() == 10:  # key down
            self._opt_clean = False
            self._ctrl_clean = False  # ⌃C, ⌃A…: a shortcut, not a tap
            synthetic = _event_pid(ev) == os.getpid()
            if not synthetic:
                self._on_user_input(ev, "key")
            if ev.keyCode() == KEY_ESC and not synthetic and not (opt or others):
                if now - self._esc_at < ESC_TWICE_S:
                    self._esc_at = 0.0
                    if self.agent.busy or self.agent.state != "idle" or self.overlay.has_content:
                        self.stopTask_(None)
                        self.overlay.apply({"kind": "clear"})
                else:
                    self._esc_at = now
                return
            if opt and not others and ev.keyCode() == KEY_SPACE:
                self.talk_(None)
            elif opt and ev.keyCode() == KEY_ESC:
                self.stopTask_(None)
            return
        # flags changed: a clean double tap of Control = "היי מירי" mode on/off (listening all the time costs CPU)
        ctrl = bool(flags & NSEventModifierFlagControl)
        ctrl_others = bool(flags & (NSEventModifierFlagCommand | NSEventModifierFlagOption | NSEventModifierFlagShift))
        if ctrl and not ctrl_others:
            self._ctrl_down_at, self._ctrl_clean = now, True
        elif not ctrl and self._ctrl_down_at:
            if self._ctrl_clean and not ctrl_others and now - self._ctrl_down_at < 0.35:
                if now - self._ctrl_last_tap < 0.5:
                    self._ctrl_last_tap = 0.0
                    self.toggleWake_(None)
                else:
                    self._ctrl_last_tap = now
            self._ctrl_down_at = 0.0
        elif ctrl:
            self._ctrl_clean = False
        # flags changed: detect a clean double tap of Option
        if opt and not others:
            self._opt_down_at, self._opt_clean = now, True
        elif not opt and self._opt_down_at:
            if self._opt_clean and not others and now - self._opt_down_at < 0.35:
                if now - self._last_tap < 0.5:
                    self._last_tap = 0.0
                    self.talk_(None)
                else:
                    self._last_tap = now
            self._opt_down_at = 0.0
        else:
            self._opt_clean = False

    # ------------------------------------------------------------------ voice flow

    def talk_(self, _sender) -> None:
        if self.voice.is_listening:
            self.voice.finish_listening()  # second tap = "I'm done talking"
            return
        threading.Thread(target=self._listen_once, daemon=True).start()

    @objc.python_method
    def _listen_once(self, max_seconds: float = 20.0) -> None:
        self.agent.prefetch_context()  # read the screen context while he is still talking
        self.voice.stop_speaking()
        self.voice.chime("Pop")
        AppHelper.callAfter(self.show, "מקשיבה…", "", "listen")
        rec = self.voice.record_until_silence(max_seconds=max_seconds, silence_seconds=1.1, source="hotkey",
                                              on_partial=lambda t: self.agent.speech_partial(t, {"source": "hotkey"}))
        if rec.get("ok") and rec.get("text"):
            if not self.agent.speech_final(rec["text"], rec.get("speaker")):
                self.agent.handle_user_input(rec["text"], speaker=rec.get("speaker"))
            if rec.get("early") and not (self.wake and self.wake.running):
                # Miri already started on a short pause; if he goes on talking, the rest steers the running task
                more = self.voice.record_until_silence(max_seconds=12, silence_seconds=1.0, source="hotkey",
                                                       no_speech_timeout=1.6, keep_speaking=True)
                if more.get("ok") and more.get("text"):
                    self.agent.handle_user_input(more["text"], speaker=more.get("speaker"))
        else:
            AppHelper.callAfter(self._after_silence)

    @objc.python_method
    def _after_silence(self) -> None:
        if self.agent.state.startswith("awaiting"):
            # Still waiting for an answer: keep the question up, the user can tap ⌥⌥ or click.
            self.show(self._gate_title, self._gate_body, "ask", self._gate_buttons)
        else:
            self.show("", "לא שמעתי כלום", "fail", hide_after=1.6)

    @objc.python_method
    def _auto_listen_for_reply(self) -> None:
        if not settings.auto_listen_replies or (self.wake and self.wake.running):
            return  # the wake-word listener already takes replies without "היי מירי"

        def _go() -> None:
            time.sleep(0.3)
            self.voice.wait_until_quiet(60)
            if self.agent.state.startswith("awaiting") and not self.voice.is_listening:
                self.voice.chime("Tink")
                AppHelper.callAfter(self.show, self._gate_title, self._gate_body + "\n🎙 מקשיבה לתשובה…", "listen", self._gate_buttons)
                rec = self.voice.record_until_silence(max_seconds=10, silence_seconds=1.0, source="reply")
                if rec.get("ok") and rec.get("text"):
                    self.agent.handle_user_input(rec["text"], speaker=rec.get("speaker"))
                else:
                    AppHelper.callAfter(self._after_silence)

        threading.Thread(target=_go, daemon=True).start()

    # ------------------------------------------------------------------ agent events → bubble

    @objc.python_method
    def on_event(self, ev: dict[str, Any]) -> None:
        t = ev.get("type")
        if t == "transcript":
            self.show("שמעתי", f"״{ev['text']}״", "think")
        elif t == "state" and ev.get("state") == "thinking" and self.panel.isVisible() and self._mode != "ask":
            self.titleLabel.setStringValue_("חושבת…")
        elif t == "action" and ev["action"]["status"] == "running":
            self.show("מבצעת", ev["action"]["title"], "think")
            self.eyes.set_mode("act")
        elif t == "escalated":
            self.titleLabel.setStringValue_("עוברת למודל החזק…")
        elif t in ("confirm_required", "question"):
            plan = ev.get("plan") or {}
            steps = "\n".join(f"• {s}" for s in (plan.get("steps_he") or [])[:8])
            msg = ev.get("message", "")
            for tail in (". לאשר?", " לאשר?", "לאשר?"):
                if msg.endswith(tail) and t != "question":
                    msg = msg[: -len(tail)].rstrip() or msg
                    break
            body = msg + (f"\n{steps}" if steps and ev.get("kind") == "plan" else "")
            risky = (ev.get("action") or {}).get("risk") == "high"
            if t == "question":
                title, buttons = "שאלה", ("no",)
            else:
                title = "⚠️ פעולה רגישה — לאשר?" if risky else "לאשר?"
                buttons = ("yes", "no") if risky else ("yes", "all", "no")
            self._gate_title, self._gate_body, self._gate_buttons = title, body, buttons
            self.show(title, body, "ask", buttons)
            self._auto_listen_for_reply()
        elif t == "task_finished":
            if not ev.get("summary") and ev.get("success", True):
                ev = {**ev, "summary": "✓"}  # Skydive: done quietly
            if settings.follow_up_seconds > 0 and not ev.get("ended_conversation"):
                self.show("מירי", ev.get("summary", ""), "ok" if ev.get("success", True) else "fail")
                self._start_followup(ev.get("summary", ""))
            else:
                self.show("מירי", ev.get("summary", ""), "ok" if ev.get("success", True) else "fail", hide_when_quiet=True)
        elif t == "stopped":
            if settings.follow_up_seconds > 0:
                self.show("מירי", "עצרתי", "fail")
                self._start_followup("עצרתי. מה לעשות — להמשיך, לתקן משהו?")
            else:
                self.show("", "עצרתי", "fail", hide_after=1.5)
        elif t == "timer":
            self.show("⏰ טיימר", ev.get("message", ""), "ask", hide_when_quiet=True)
        elif t == "wake":
            self.agent.prefetch_context()
            self.show("מקשיבה…", "", "listen")
        elif t == "review":
            secs = float(ev.get("seconds") or 0)
            self.show("עוד רגע…", f"{ev.get('message', '')}\n(Esc פעמיים, \"לא\" או ✕ — ואני לא עושה)", "ask", ("no",))
        elif t == "status" and (self.agent.busy or not settings.tts_enabled) and ev.get("message"):
            # with speech archived, status lines are how she talks (voice enrollment prompts, "waiting for you"…)
            self.show("מירי", ev.get("message", ""), "think" if self.agent.busy else "ask")
        elif t == "error":
            self.show("שגיאה", ev.get("message", ""), "fail", hide_after=5)
        self._set_status_title()

    # ------------------------------------------------------------------ actions

    def yes_(self, _s) -> None:
        self.voice.finish_listening()
        self.agent.confirm(False)

    def approveAll_(self, _s) -> None:
        self.voice.finish_listening()
        self.agent.confirm(True)

    def no_(self, _s) -> None:
        self.voice.finish_listening()
        if self.agent.state == "reviewing":
            self.agent.cancel_review()
            return
        self.agent.reject("")

    def stopTask_(self, _s) -> None:
        self.voice.finish_listening()
        self.agent.stop()

    def setAutonomy_(self, sender) -> None:
        from core import settings_store

        settings_store.update({"autonomy": str(sender.representedObject())})
        self.show("רמת אוטונומיה", AUTONOMY_HE[settings.autonomy], "ok", hide_after=1.5)

    def toggleWake_(self, _s) -> None:
        from core import settings_store

        settings_store.update({"wake_word_enabled": not settings.wake_word_enabled})
        self.apply_settings(["wake_word_enabled"])
        self.show("", "מקשיבה ל״היי מירי״" if settings.wake_word_enabled else "האזנה ל״היי מירי״ כבויה", "ok", hide_after=1.8)

    def toggleTTS_(self, _s) -> None:
        from core import settings_store

        settings_store.update({"tts_enabled": not settings.tts_enabled})
        self.apply_settings(["tts_enabled"])

    def toggleEyes_(self, _s) -> None:
        from core import settings_store

        settings_store.update({"eyes_enabled": not settings.eyes_enabled})
        if not settings.eyes_enabled:
            self.eyes.hide()
        self.show("", "העיניים דולקות 👀" if settings.eyes_enabled else "העיניים כבויות", "ok", hide_after=1.8)

    def openSettings_(self, _s) -> None:
        import server

        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(server.settings_url()))

    def openOnboarding_(self, _s) -> None:
        import server

        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(server.onboarding_url()))

    def toggleFullAccess_(self, _s) -> None:
        from core import settings_store

        changed = settings_store.update({"full_access": not settings.full_access})
        self.apply_settings(changed)
        self.show("", "גישה מלאה: הסוכן עובד בלי לשאול (תשלום, שליחה ומחיקה — עדיין באישור שלך)" if settings.full_access
                  else "גישה מלאה כבויה — הסוכן ישאל לפני פקודות", "ok", hide_after=2.6)

    def toggleDesktop_(self, _s) -> None:
        from core import settings_store

        changed = settings_store.update({"desktop_enabled": not settings.desktop_enabled})
        self.apply_settings(changed)
        self.show("", "אני יכולה לעבוד על המסך 🖥" if settings.desktop_enabled
                  else "לא אעבוד על המסך — שום תמונה שלו לא יוצאת מהמחשב", "ok", hide_after=2.4)

    # ---- learning by watching

    @objc.python_method
    def _recorder_obj(self):
        r = _opt_mod("recorder")
        if r is None:
            return None
        try:
            return r.get()
        except Exception as e:  # noqa: BLE001
            print(f"[miri] recorder unavailable: {e}")
            return None

    def toggleLearn_(self, _s) -> None:
        mod, rec = _opt_mod("recorder"), self._recorder_obj()
        if rec is None or self._learning:
            return
        if not getattr(rec, "recording", False):
            def _start() -> None:
                try:
                    res = rec.start() or {}
                except Exception as e:  # noqa: BLE001
                    res = {"ok": False, "error": str(e)}
                try:
                    import server
                    server._last_recording.clear()  # the settings page must not offer to save an older recording
                except Exception:  # noqa: BLE001
                    pass
                if res.get("ok", True):
                    AppHelper.callAfter(self.show, "צופה ולומדת", "עשה את זה כרגיל. בסוף: תפריט מירי ← ״סיימתי — שמרי״",
                                        "listen", (), 4.0)
                else:
                    AppHelper.callAfter(self.show, "", res.get("error") or "לא הצלחתי להתחיל לצפות", "fail", (), 3.0)
            threading.Thread(target=_start, daemon=True).start()
            return
        self._learning = True
        self.show("", "לומדת ממה שעשית…", "think")

        def _stop_and_learn() -> None:
            try:
                res = rec.stop() or {}
                if not res.get("ok"):
                    out = (False, res.get("error") or "לא נקלט כלום")
                else:
                    learned = mod.learn(self.agent, res, "") or {}
                    if learned.get("ok"):
                        out = (True, f"שמרתי שגרה ״{learned.get('routine_name', '')}״ ✓\n{learned.get('summary_he', '')}".strip())
                    else:
                        out = (False, learned.get("error") or "לא הצלחתי ללמוד מזה")
            except Exception as e:  # noqa: BLE001
                out = (False, f"לא הצלחתי ללמוד מזה: {e}")

            def _done() -> None:
                self._learning = False
                self.show("למידה מצפייה", out[1], "ok" if out[0] else "fail", hide_when_quiet=True)
            AppHelper.callAfter(_done)

        threading.Thread(target=_stop_and_learn, daemon=True).start()

    # ---- updates

    def checkUpdates_(self, _s) -> None:
        u = _opt_mod("updater")
        if u is None:
            return
        self.show("", "בודקת אם יש גרסה חדשה…", "think")

        def _go() -> None:
            try:
                r = u.check() or {}
            except Exception as e:  # noqa: BLE001
                r = {"ok": False, "error": str(e)}
            if not r.get("ok"):
                AppHelper.callAfter(self.show, "", r.get("error") or "לא הצלחתי לבדוק עדכונים", "fail", (), 3.5)
            elif r.get("newer"):
                AppHelper.callAfter(self.show, "יש גרסה חדשה", f"מירי {r.get('latest', '')} יצאה — אפשר להוריד מדף ההגדרות",
                                    "ok", (), 5.0)
                AppHelper.callAfter(self.openSettings_, None)
            else:
                AppHelper.callAfter(self.show, "", "זו הגרסה החדשה ביותר ✓", "ok", (), 2.5)

        threading.Thread(target=_go, daemon=True).start()

    def quit_(self, _s) -> None:
        self.agent.stop()
        if self.wake:
            self.wake.stop()
        NSApplication.sharedApplication().terminate_(None)

    # ------------------------------------------------------------------ settings

    @objc.python_method
    def apply_settings(self, changed: list[str]) -> None:
        if "wake_word_enabled" in changed:
            if settings.wake_word_enabled:
                if self.wake is None:
                    self.wake = WakeWordListener(
                        self.voice,
                        on_command=lambda text, who=None: self._voice_command(text, who),
                        # no wake word needed while she's waiting for an answer, working on a task (corrections,
                        # "עצרי", "תמשיכי") or in the follow-up window after she answered
                        is_awaiting_reply=lambda: (self.agent.state.startswith("awaiting") or self.agent.busy
                                                   or self._in_followup(grace=4.0)),
                        on_wake=lambda: AppHelper.callAfter(self.on_event, {"type": "wake"}),
                        on_partial=lambda t: self.agent.speech_partial(t, {"source": "wake", "verdict": "me"}),
                        on_final=self._wake_final,
                    )
                self.wake.start()
            elif self.wake:
                self.wake.stop()
        if "eyes_enabled" in changed and not settings.eyes_enabled:
            self.eyes.hide()
        if "tts_enabled" in changed and not settings.tts_enabled:
            self.voice.stop_speaking()
        if "default_browser" in changed:
            self.agent.tools.browser.default_browser = settings.default_browser
        if any(k in changed for k in HARNESS_KEYS):
            self._harness_current = {}
            self._rebuild_agent_menus()
            self._refresh_harnesses()



def _event_pid(ev) -> int:
    """Process that posted the event (0 = real hardware). Miri's own clicks/keys carry her pid."""
    try:
        import Quartz

        cg = ev.CGEvent()
        return int(Quartz.CGEventGetIntegerValueField(cg, Quartz.kCGEventSourceUnixProcessID)) if cg is not None else 0
    except Exception:
        return 0


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _maybe_open_onboarding(server) -> None:
    """First launch: open the setup page once in the browser (the menu keeps a way back to it)."""
    from config import DATA_DIR

    marker = DATA_DIR / ".onboarding_opened"
    if settings.onboarded or marker.exists():
        return
    try:
        marker.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass

    def _open() -> None:
        time.sleep(1.5)  # let the server come up
        AppHelper.callAfter(lambda: NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(server.onboarding_url())))
    threading.Thread(target=_open, daemon=True).start()


def main() -> None:
    if _port_in_use(settings.port):
        print("מירי כבר רצה (הפורט תפוס). אם לא — שנה MIRI_PORT.")
        sys.exit(1)
    import server

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # menu bar only, no Dock icon
    app.setApplicationIconImage_(render_app_icon())  # notifications / alerts / app switcher show Miri's eyes

    agent = MiriAgent()
    agent.voice.preload_whisper()
    controller = MiriController.alloc().initWithAgent_(agent)
    server.start_in_background(agent, on_change=lambda changed: AppHelper.callAfter(controller.apply_settings, changed))
    if settings.wake_word_enabled:
        controller.apply_settings(["wake_word_enabled"])

    if not settings.api_key:
        controller.show("חסר מפתח API", "הוסף GEMINI_API_KEY (או OPENROUTER_API_KEY) לקובץ ~/.env ואז הפעל מחדש.", "fail", hide_after=10)
    elif not AS.AXIsProcessTrusted():
        controller.show("חסרה הרשאת נגישות", "System Settings → Privacy & Security → Accessibility — אשר את Terminal / Python, אחרת הקיצור ⌥⌥ והשליטה במחשב לא יעבדו.", "fail", hide_after=12)
    else:
        hint = "הקש ⌥ פעמיים" + (" או אמור ״היי מירי״" if settings.wake_word_enabled else "")
        controller.show("מירי מוכנה ✦", hint, "ok", hide_after=3.5)

    controller._refresh_harnesses()
    _maybe_open_onboarding(server)

    print(f"✦ {settings.assistant_name} פועלת בשורת התפריטים.  ⌥⌥ לדבר · ⌥Esc לעצור · הגדרות: {server.settings_url()}")
    AppHelper.runEventLoop(installInterrupt=True)


if __name__ == "__main__":
    main()
