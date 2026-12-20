"""Miri draws on the screen (Skydive-style guidance): point at a button, circle an area, highlight,
leave a note, draw freehand — and show her own glowing cursor flying to wherever she acts.

A transparent, click-through, full-screen panel over the main display. It is hidden from screenshots
(so Miri never "sees" her own drawings and gets confused), unless MIRI_OVERLAY_CAPTURE=1.
All methods must run on the main thread; from other threads use core.skydive.draw(...).

Coordinates come in macOS "logical" points with the origin at the TOP-left (same as clicks / Accessibility).

Demo: python3 -m core.overlay
"""

from __future__ import annotations

import math
import os
import time
from typing import Any

import objc
from AppKit import (
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSMakePoint,
    NSMakeRect,
    NSPanel,
    NSScreen,
    NSScreenSaverWindowLevel,
    NSString,
    NSView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorStationary,
    NSWindowSharingNone,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSObject, NSTimer

FPS = 60.0
COLORS = {
    "violet": (0.62, 0.42, 1.00),
    "blue": (0.25, 0.60, 1.00),
    "green": (0.20, 0.85, 0.45),
    "yellow": (1.00, 0.80, 0.15),
    "orange": (1.00, 0.55, 0.15),
    "red": (1.00, 0.30, 0.30),
    "pink": (1.00, 0.40, 0.75),
    "white": (1.00, 1.00, 1.00),
}
HE_COLORS = {"סגול": "violet", "כחול": "blue", "ירוק": "green", "צהוב": "yellow", "כתום": "orange", "אדום": "red", "ורוד": "pink", "לבן": "white"}
DEFAULT_COLOR = "violet"
DEFAULT_SECONDS = 45.0


def _rgb(name: str) -> tuple[float, float, float]:
    name = HE_COLORS.get(str(name), str(name or DEFAULT_COLOR)).strip().lower()
    if name.startswith("#") and len(name) in (7, 9):
        try:
            return int(name[1:3], 16) / 255, int(name[3:5], 16) / 255, int(name[5:7], 16) / 255
        except ValueError:
            pass
    return COLORS.get(name, COLORS[DEFAULT_COLOR])


def _c(name: str, a: float = 1.0) -> NSColor:
    r, g, b = _rgb(name)
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, max(0.0, min(1.0, a)))


class OverlayView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(OverlayView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.owner = None
        return self

    def isOpaque(self) -> bool:
        return False

    def isFlipped(self) -> bool:
        return True  # top-left origin, same as screen/click coordinates

    def drawRect_(self, _rect) -> None:
        if self.owner is not None:
            try:
                self.owner.draw()
            except Exception:
                import traceback

                traceback.print_exc()


class MiriOverlay(NSObject):
    def init(self):
        self = objc.super(MiriOverlay, self).init()
        if self is None:
            return None
        self.shapes: list[dict[str, Any]] = []
        self.cursor: dict[str, Any] | None = None
        self.timer = None
        self._build()
        return self

    # ------------------------------------------------------------------ window

    @objc.python_method
    def _build(self) -> None:
        fr = NSScreen.mainScreen().frame()
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            fr, NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel, NSBackingStoreBuffered, False
        )
        panel.setLevel_(NSScreenSaverWindowLevel)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(False)
        panel.setIgnoresMouseEvents_(True)
        panel.setHidesOnDeactivate_(False)
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorStationary
        )
        if not os.getenv("MIRI_OVERLAY_CAPTURE"):
            panel.setSharingType_(NSWindowSharingNone)
        view = OverlayView.alloc().initWithFrame_(NSMakeRect(0, 0, fr.size.width, fr.size.height))
        view.owner = self
        panel.setContentView_(view)
        self.panel, self.view = panel, view

    # ------------------------------------------------------------------ commands

    @objc.python_method
    def apply(self, cmd: dict[str, Any]) -> None:
        kind = str(cmd.get("kind", ""))
        now = time.time()
        if kind == "clear":
            self.shapes.clear()
            self.cursor = None
        elif kind == "erase":
            sid = str(cmd.get("id") or "")
            self.shapes = [sh for sh in self.shapes if not sid or sh.get("id") != sid]
        elif kind == "cursor":
            x, y = float(cmd.get("x", 0)), float(cmd.get("y", 0))
            prev = self.cursor
            fx, fy = (prev["x"], prev["y"]) if prev and now - prev["t"] < 6 else (x, y - 40)
            self.cursor = {"fx": fx, "fy": fy, "x": x, "y": y, "t": now, "glide": float(cmd.get("glide", 0.15)), "label": str(cmd.get("label", ""))[:40]}
        else:
            s = dict(cmd)
            s["t"] = now
            secs = 3600.0 if cmd.get("keep") else float(cmd.get("seconds") or DEFAULT_SECONDS)
            s["until"] = now + max(1.0, min(3600.0, secs))
            if s.get("id"):  # same id = the drawing moves/changes instead of piling up
                self.shapes = [sh for sh in self.shapes if sh.get("id") != s["id"]]
            self.shapes.append(s)
            self.shapes = self.shapes[-40:]
        self.panel.orderFrontRegardless()
        if self.timer is None:
            self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1.0 / FPS, self, "tick:", None, True)
        self.view.setNeedsDisplay_(True)

    @property
    def has_content(self) -> bool:
        return bool(self.shapes) or self.cursor is not None

    def tick_(self, _timer) -> None:
        now = time.time()
        self.shapes = [s for s in self.shapes if s["until"] > now]
        if self.cursor and now - self.cursor["t"] > 2.2:
            self.cursor = None
        if not self.has_content:
            self.panel.orderOut_(None)
            if self.timer is not None:
                self.timer.invalidate()
                self.timer = None
        self.view.setNeedsDisplay_(True)

    # ------------------------------------------------------------------ drawing

    @objc.python_method
    def draw(self) -> None:
        now = time.time()
        for s in self.shapes:
            age = now - s["t"]
            fade_in = min(1.0, age / 0.18)
            fade_out = min(1.0, (s["until"] - now) / 0.4)
            a = max(0.0, min(fade_in, fade_out))
            getattr(self, "_draw_" + str(s.get("kind")), self._draw_point)(s, a, age)
        if self.cursor:
            self._draw_cursor(self.cursor, now)

    @objc.python_method
    def _rect(self, s: dict[str, Any]) -> tuple[float, float, float, float]:
        w, h = float(s.get("w") or 0), float(s.get("h") or 0)
        if w <= 0 or h <= 0:
            w = h = 56.0
        return float(s.get("x", 0)) - w / 2, float(s.get("y", 0)) - h / 2, w, h

    @objc.python_method
    def _draw_circle(self, s: dict[str, Any], a: float, age: float) -> None:
        x, y, w, h = self._rect(s)
        pad = 12.0
        r = NSMakeRect(x - pad, y - pad, w + 2 * pad, h + 2 * pad)
        # hand-drawn feel: the ellipse "draws itself" in the first 0.45 s
        prog = min(1.0, age / 0.45)
        path = NSBezierPath.bezierPath()
        cx, cy, rx, ry = r.origin.x + r.size.width / 2, r.origin.y + r.size.height / 2, r.size.width / 2, r.size.height / 2
        n = 72
        start = -math.pi / 2 - 0.25
        for i in range(int(n * prog * 1.08) + 1):
            ang = start + 2 * math.pi * i / n
            wob = 1.0 + 0.025 * math.sin(i * 0.9)
            p = NSMakePoint(cx + rx * wob * math.cos(ang), cy + ry * wob * math.sin(ang))
            path.moveToPoint_(p) if i == 0 else path.lineToPoint_(p)
        path.setLineWidth_(9.0)
        path.setLineCapStyle_(1)
        _c(s.get("color", DEFAULT_COLOR), 0.28 * a).setStroke()
        path.stroke()
        path.setLineWidth_(4.0)
        _c(s.get("color", DEFAULT_COLOR), a).setStroke()
        path.stroke()
        self._label(s, a, cx, r.origin.y + r.size.height + 8)

    @objc.python_method
    def _draw_highlight(self, s: dict[str, Any], a: float, age: float) -> None:
        x, y, w, h = self._rect(s)
        pulse = 0.5 + 0.5 * math.sin(age * 4.0)
        r = NSMakeRect(x - 6, y - 6, w + 12, h + 12)
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, 10, 10)
        _c(s.get("color", "yellow"), (0.16 + 0.10 * pulse) * a).setFill()
        path.fill()
        path.setLineWidth_(3.0)
        _c(s.get("color", "yellow"), a).setStroke()
        path.stroke()
        self._label(s, a, x + w / 2, y + h + 14)

    @objc.python_method
    def _draw_point(self, s: dict[str, Any], a: float, age: float) -> None:
        x, y, w, h = self._rect(s)
        cx, cy = x + w / 2, y + h / 2
        col = s.get("color", DEFAULT_COLOR)
        # pulsing target ring
        for k in range(2):
            ph = ((age * 0.9) + k * 0.5) % 1.0
            rad = max(w, h) / 2 + 6 + 26 * ph
            ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - rad, cy - rad, 2 * rad, 2 * rad))
            ring.setLineWidth_(3.0)
            _c(col, a * (1 - ph) * 0.9).setStroke()
            ring.stroke()
        # arrow coming in from the side with more room, bobbing toward the target
        sw = NSScreen.mainScreen().frame().size.width
        dirx = -1.0 if cx > sw * 0.6 else 1.0
        bob = 6 * math.sin(age * 5.0)
        tipx = cx - dirx * (max(w, h) / 2 + 10 + bob)
        tipy = cy + (max(w, h) / 2 + 10 + bob) * 0.55
        tailx, taily = tipx - dirx * 70, tipy + 46
        shaft = NSBezierPath.bezierPath()
        shaft.moveToPoint_(NSMakePoint(tailx, taily))
        shaft.lineToPoint_(NSMakePoint(tipx, tipy))
        shaft.setLineWidth_(7.0)
        shaft.setLineCapStyle_(1)
        _c(col, a).setStroke()
        shaft.stroke()
        ang = math.atan2(tipy - taily, tipx - tailx)
        head = NSBezierPath.bezierPath()
        head.moveToPoint_(NSMakePoint(tipx + 6 * math.cos(ang), tipy + 6 * math.sin(ang)))
        for d in (2.55, -2.55):
            head.lineToPoint_(NSMakePoint(tipx + 22 * math.cos(ang + d), tipy + 22 * math.sin(ang + d)))
        head.closePath()
        _c(col, a).setFill()
        head.fill()
        self._label(s, a, tailx, taily + 10)

    @objc.python_method
    def _draw_draw(self, s: dict[str, Any], a: float, age: float) -> None:
        pts = [p for p in (s.get("points") or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) < 2:
            return
        prog = min(1.0, age / 0.6)
        n = max(2, int(len(pts) * prog))
        path = NSBezierPath.bezierPath()
        path.moveToPoint_(NSMakePoint(float(pts[0][0]), float(pts[0][1])))
        for p in pts[1:n]:
            path.lineToPoint_(NSMakePoint(float(p[0]), float(p[1])))
        path.setLineWidth_(5.0)
        path.setLineCapStyle_(1)
        path.setLineJoinStyle_(1)
        _c(s.get("color", DEFAULT_COLOR), a).setStroke()
        path.stroke()
        if s.get("text"):
            self._label(s, a, float(pts[-1][0]), float(pts[-1][1]) + 12)

    @objc.python_method
    def _draw_note(self, s: dict[str, Any], a: float, age: float) -> None:
        text = str(s.get("text", ""))[:300]
        if not text:
            return
        x, y = float(s.get("x", 0)), float(s.get("y", 0))
        self._bubble(text, x, y, a, s.get("color", DEFAULT_COLOR), size=19.0, anchor_center=False)

    @objc.python_method
    def _label(self, s: dict[str, Any], a: float, cx: float, top: float) -> None:
        if s.get("text"):
            self._bubble(str(s["text"])[:200], cx, top, a, s.get("color", DEFAULT_COLOR), size=17.0, anchor_center=True)

    @objc.python_method
    def _bubble(self, text: str, x: float, y: float, a: float, color: str, size: float, anchor_center: bool) -> None:
        attrs = {NSFontAttributeName: NSFont.systemFontOfSize_weight_(size, 0.3),
                 NSForegroundColorAttributeName: NSColor.colorWithSRGBRed_green_blue_alpha_(1, 1, 1, a)}
        ns = NSString.stringWithString_(text)
        maxw = 420.0
        br = ns.boundingRectWithSize_options_attributes_(  # NSStringDrawingUsesLineFragmentOrigin = 1
            (maxw, 2000.0), 1, attrs)
        tw, th = min(maxw, br.size.width) + 2, br.size.height + 2
        pad = 12.0
        bw, bh = tw + 2 * pad, th + 2 * pad
        fr = NSScreen.mainScreen().frame()
        bx = x - bw / 2 if anchor_center else x
        bx = max(8.0, min(fr.size.width - bw - 8, bx))
        by = max(8.0, min(fr.size.height - bh - 8, y))
        box = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(bx, by, bw, bh), 12, 12)
        NSColor.colorWithSRGBRed_green_blue_alpha_(0.07, 0.06, 0.12, 0.86 * a).setFill()
        box.fill()
        box.setLineWidth_(2.0)
        _c(color, a).setStroke()
        box.stroke()
        ns.drawWithRect_options_attributes_(NSMakeRect(bx + pad, by + pad, tw, th), 1, attrs)

    @objc.python_method
    def _draw_cursor(self, c: dict[str, Any], now: float) -> None:
        age = now - c["t"]
        g = max(0.01, c["glide"])
        t = min(1.0, age / g)
        t = t * t * (3 - 2 * t)
        x = c["fx"] + (c["x"] - c["fx"]) * t
        y = c["fy"] + (c["y"] - c["fy"]) * t
        a = 1.0 if age < 1.6 else max(0.0, 1 - (age - 1.6) / 0.6)
        # glow
        for rad, al in ((22, 0.12), (15, 0.22)):
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.62, 0.42, 1.0, al * a).setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - rad, y - rad, 2 * rad, 2 * rad)).fill()
        dot = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - 8, y - 8, 16, 16))
        NSColor.colorWithSRGBRed_green_blue_alpha_(0.70, 0.52, 1.0, 0.95 * a).setFill()
        dot.fill()
        dot.setLineWidth_(2.5)
        NSColor.colorWithSRGBRed_green_blue_alpha_(1, 1, 1, 0.95 * a).setStroke()
        dot.stroke()
        if t >= 1.0 and age - g < 0.5:  # "click" ripple on arrival
            ph = (age - g) / 0.5
            rad = 10 + 26 * ph
            ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - rad, y - rad, 2 * rad, 2 * rad))
            ring.setLineWidth_(3.0)
            NSColor.colorWithSRGBRed_green_blue_alpha_(0.70, 0.52, 1.0, (1 - ph) * a).setStroke()
            ring.stroke()
        if c.get("label"):
            self._bubble(c["label"], x + 18, y + 14, a * 0.95, DEFAULT_COLOR, size=14.0, anchor_center=False)


# ---------------------------------------------------------------------------- more shapes (Freefall's set)

def _w(s: dict[str, Any], default: float) -> float:
    try:
        return max(1.0, min(24.0, float(s.get("width") or default)))
    except (TypeError, ValueError):
        return default


def _draw_box(self, s: dict[str, Any], a: float, age: float) -> None:
    x, y, w, h = self._rect(s)
    r = NSMakeRect(x - 4, y - 4, w + 8, h + 8)
    path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, 8, 8)
    path.setLineWidth_(_w(s, 3.5))
    _c(s.get("color", DEFAULT_COLOR), a).setStroke()
    path.stroke()
    self._label(s, a, x + w / 2, y + h + 12)


def _draw_ellipse(self, s: dict[str, Any], a: float, age: float) -> None:
    x, y, w, h = self._rect(s)
    path = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x, y, w, h))
    path.setLineWidth_(_w(s, 4.0))
    _c(s.get("color", DEFAULT_COLOR), a).setStroke()
    path.stroke()
    self._label(s, a, x + w / 2, y + h + 10)


def _draw_line(self, s: dict[str, Any], a: float, age: float, arrow: bool = False) -> None:
    x1, y1 = float(s.get("x", 0)), float(s.get("y", 0))
    x2, y2 = float(s.get("x2", x1)), float(s.get("y2", y1))
    prog = min(1.0, age / 0.35)
    ex, ey = x1 + (x2 - x1) * prog, y1 + (y2 - y1) * prog
    path = NSBezierPath.bezierPath()
    path.moveToPoint_(NSMakePoint(x1, y1))
    curved = arrow and not s.get("straight")
    if curved:  # a gentle bow, like a hand-drawn arrow
        mx, my = (x1 + ex) / 2, (y1 + ey) / 2
        dx, dy = ex - x1, ey - y1
        path.curveToPoint_controlPoint1_controlPoint2_(NSMakePoint(ex, ey), NSMakePoint(mx - dy * 0.18, my + dx * 0.18), NSMakePoint(mx - dy * 0.18, my + dx * 0.18))
    else:
        path.lineToPoint_(NSMakePoint(ex, ey))
    path.setLineWidth_(_w(s, 5.0 if arrow else 4.0))
    path.setLineCapStyle_(1)
    _c(s.get("color", DEFAULT_COLOR), a).setStroke()
    path.stroke()
    if arrow and prog >= 1.0:
        ang = math.atan2(y2 - (y1 + y2) / 2 - (x2 - x1) * 0.18 * (1 if curved else 0), x2 - (x1 + x2) / 2 + (y2 - y1) * 0.18 * (1 if curved else 0)) if curved else math.atan2(y2 - y1, x2 - x1)
        head = NSBezierPath.bezierPath()
        head.moveToPoint_(NSMakePoint(x2, y2))
        for d in (2.6, -2.6):
            head.lineToPoint_(NSMakePoint(x2 + 20 * math.cos(ang + d), y2 + 20 * math.sin(ang + d)))
        head.closePath()
        _c(s.get("color", DEFAULT_COLOR), a).setFill()
        head.fill()
    if s.get("text"):
        self._bubble(str(s["text"])[:120], x1, y1 + 10, a, s.get("color", DEFAULT_COLOR), size=16.0, anchor_center=True)


def _draw_arrow(self, s: dict[str, Any], a: float, age: float) -> None:
    _draw_line(self, s, a, age, arrow=True)


def _draw_step(self, s: dict[str, Any], a: float, age: float) -> None:
    x, y = float(s.get("x", 0)), float(s.get("y", 0))
    r = 15.0
    pop = min(1.0, age / 0.2)
    rr = r * (0.6 + 0.4 * pop)
    disc = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - rr, y - rr, 2 * rr, 2 * rr))
    _c(s.get("color", DEFAULT_COLOR), a).setFill()
    disc.fill()
    disc.setLineWidth_(2.0)
    NSColor.colorWithSRGBRed_green_blue_alpha_(1, 1, 1, a).setStroke()
    disc.stroke()
    num = NSString.stringWithString_(str(s.get("n", 1))[:2])
    attrs = {NSFontAttributeName: NSFont.boldSystemFontOfSize_(16.0), NSForegroundColorAttributeName: NSColor.colorWithSRGBRed_green_blue_alpha_(1, 1, 1, a)}
    sz = num.sizeWithAttributes_(attrs)
    num.drawAtPoint_withAttributes_(NSMakePoint(x - sz.width / 2, y - sz.height / 2), attrs)
    if s.get("text"):
        self._bubble(str(s["text"])[:120], x + r + 6, y - 14, a, s.get("color", DEFAULT_COLOR), size=15.0, anchor_center=False)


def _draw_label(self, s: dict[str, Any], a: float, age: float) -> None:
    self._bubble(str(s.get("text", ""))[:120], float(s.get("x", 0)), float(s.get("y", 0)), a, s.get("color", DEFAULT_COLOR), size=15.0, anchor_center=True)


def _draw_text(self, s: dict[str, Any], a: float, age: float) -> None:
    text = NSString.stringWithString_(str(s.get("text", ""))[:200])
    size = float(s.get("size") or 22)
    col = _c(s.get("color", "white"), a)
    halo = {NSFontAttributeName: NSFont.boldSystemFontOfSize_(size), NSForegroundColorAttributeName: NSColor.colorWithSRGBRed_green_blue_alpha_(0, 0, 0, 0.55 * a)}
    x, y = float(s.get("x", 0)), float(s.get("y", 0))
    for dx, dy in ((-1.5, 0), (1.5, 0), (0, -1.5), (0, 1.5)):
        text.drawAtPoint_withAttributes_(NSMakePoint(x + dx, y + dy), halo)
    text.drawAtPoint_withAttributes_(NSMakePoint(x, y), {NSFontAttributeName: NSFont.boldSystemFontOfSize_(size), NSForegroundColorAttributeName: col})


def _draw_stroke(self, s: dict[str, Any], a: float, age: float) -> None:
    """Freehand: a smooth path through the points, drawn at a pace (pen = thin, marker = wide highlighter)."""
    pts = [(float(p[0]), float(p[1])) for p in (s.get("points") or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
    if len(pts) < 2:
        return
    marker = s.get("kind") == "marker"
    pace = {"slow": 300.0, "normal": 700.0, "fast": 1600.0}.get(str(s.get("speed") or "normal"), 700.0)
    length = sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))
    drawn = age * pace if s.get("kind") in ("pen", "marker") else length * min(1.0, age / 0.6)
    path = NSBezierPath.bezierPath()
    path.moveToPoint_(NSMakePoint(*pts[0]))
    run = 0.0
    for p, q in zip(pts, pts[1:]):
        seg = math.dist(p, q)
        if run + seg >= drawn:
            t = max(0.0, (drawn - run) / seg) if seg else 1.0
            path.lineToPoint_(NSMakePoint(p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))
            break
        path.lineToPoint_(NSMakePoint(*q))
        run += seg
    path.setLineWidth_(_w(s, 16.0 if marker else 4.0))
    path.setLineCapStyle_(1)
    path.setLineJoinStyle_(1)
    _c(s.get("color", "yellow" if marker else DEFAULT_COLOR), (0.38 if marker else 1.0) * a).setStroke()
    path.stroke()
    if s.get("text") and drawn >= length:
        self._label(s, a, pts[-1][0], pts[-1][1] + 12)


def _draw_card(self, s: dict[str, Any], a: float, age: float) -> None:
    self._bubble(str(s.get("text", ""))[:600], float(s.get("x", 0)), float(s.get("y", 0)), a, s.get("color", DEFAULT_COLOR), size=16.0, anchor_center=False)


def _draw_answer(self, s: dict[str, Any], a: float, age: float) -> None:
    """The written answer card (top-right): '## ' headings, '1. ' steps, '- ' lists, plain lines."""
    from AppKit import NSMutableAttributedString, NSAttributedString, NSMutableParagraphStyle, NSParagraphStyleAttributeName

    fr = NSScreen.mainScreen().frame()
    W = 460.0
    text = str(s.get("text", ""))[:4000]
    out = NSMutableAttributedString.alloc().init()
    para = NSMutableParagraphStyle.alloc().init()
    para.setBaseWritingDirection_(1 if any("\u0590" <= ch <= "\u05FF" for ch in text) else 0)  # RTL for Hebrew
    para.setAlignment_(2 if any("\u0590" <= ch <= "\u05FF" for ch in text) else 0)
    para.setParagraphSpacing_(4)
    white = NSColor.colorWithSRGBRed_green_blue_alpha_(1, 1, 1, a)
    for line in text.replace("\\n", "\n").split("\n"):
        if line.startswith("## ") or line.startswith("# "):
            font, line = NSFont.boldSystemFontOfSize_(19.0), line.lstrip("# ")
        else:
            font = NSFont.systemFontOfSize_(16.0)
            if line.startswith("- "):
                line = "•  " + line[2:]
        out.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(line + "\n", {
            NSFontAttributeName: font, NSForegroundColorAttributeName: white, NSParagraphStyleAttributeName: para}))
    br = out.boundingRectWithSize_options_((W - 36, 2000.0), 1)
    h = min(fr.size.height - 120, br.size.height + 36)
    x = float(s["x"]) if s.get("x") is not None else fr.size.width - W - 24
    y = float(s["y"]) if s.get("y") is not None else 90.0
    box = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, W, h), 16, 16)
    NSColor.colorWithSRGBRed_green_blue_alpha_(0.08, 0.07, 0.14, 0.92 * a).setFill()
    box.fill()
    box.setLineWidth_(2.0)
    _c(s.get("color", DEFAULT_COLOR), a).setStroke()
    box.stroke()
    out.drawWithRect_options_(NSMakeRect(x + 18, y + 18, W - 36, h - 36), 1)


for _name, _fn in {"box": _draw_box, "ellipse": _draw_ellipse, "line": _draw_line, "arrow": _draw_arrow, "step": _draw_step,
                   "label": _draw_label, "text": _draw_text, "stroke": _draw_stroke, "pen": _draw_stroke, "marker": _draw_stroke,
                   "card": _draw_card, "answer": _draw_answer}.items():
    setattr(MiriOverlay, "_draw_" + _name, objc.python_method(_fn))
MiriOverlay._draw_draw = objc.python_method(_draw_stroke)  # older "draw" = freehand
MiriOverlay._draw_note = objc.python_method(_draw_card)


def demo() -> None:
    """python3 -m core.overlay — shows every kind of mark for a few seconds."""
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from PyObjCTools import AppHelper

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    ov = MiriOverlay.alloc().init()
    fr = NSScreen.mainScreen().frame()
    W, H = fr.size.width, fr.size.height
    ov.apply({"kind": "point", "x": W * 0.25, "y": H * 0.3, "w": 90, "h": 30, "text": "כאן לוחצים", "seconds": 8})
    ov.apply({"kind": "circle", "x": W * 0.7, "y": H * 0.3, "w": 220, "h": 90, "color": "red", "text": "האזור הזה", "seconds": 8})
    ov.apply({"kind": "highlight", "x": W * 0.25, "y": H * 0.65, "w": 260, "h": 44, "text": "שדה החיפוש", "seconds": 8})
    ov.apply({"kind": "note", "x": W * 0.55, "y": H * 0.55, "text": "שלום! ככה אני מסמנת לך דברים על המסך", "color": "green", "seconds": 8})
    pts = [[W * 0.5 + 120 * math.cos(i / 10), H * 0.8 + 40 * math.sin(i / 5)] for i in range(60)]
    ov.apply({"kind": "draw", "points": pts, "color": "yellow", "seconds": 8})
    ov.apply({"kind": "cursor", "x": W * 0.5, "y": H * 0.5, "label": "לוחצת", "glide": 0.3})
    ov.apply({"kind": "arrow", "x": W * 0.08, "y": H * 0.9, "x2": W * 0.2, "y2": H * 0.75, "text": "חץ", "color": "#30d0ff", "seconds": 8})
    ov.apply({"kind": "step", "n": 1, "x": W * 0.42, "y": H * 0.12, "text": "קודם כאן", "seconds": 8})
    ov.apply({"kind": "step", "n": 2, "x": W * 0.42, "y": H * 0.2, "text": "ואז כאן", "seconds": 8})
    ov.apply({"kind": "box", "x": W * 0.85, "y": H * 0.7, "w": 160, "h": 60, "text": "מסגרת", "color": "green", "seconds": 8})
    ov.apply({"kind": "marker", "points": [[W * 0.3, H * 0.9], [W * 0.45, H * 0.9]], "seconds": 8})
    ov.apply({"kind": "answer", "text": "## איך מוסיפים לשונית\n1. לוחצים על הפלוס למעלה\n2. או ⌘T\n- עובד בכל דפדפן", "seconds": 8})
    AppHelper.callLater(8.5, AppHelper.stopEventLoop)
    AppHelper.runEventLoop(installInterrupt=True)


if __name__ == "__main__":
    demo()
