"""Miri's face: a pair of floating 3D glass eyes.

A transparent, click-through window at the top of the screen. Each eye is a glass sphere —
you see the screen through the white — with an iris and pupil that move with real
foreshortening (the iris flattens into an ellipse as it rolls toward the rim), blink,
breathe, and look at what matters: at you while listening, up and away while thinking,
at the mouse cursor while Miri is clicking around.
"""

from __future__ import annotations

import math
import os
import random
import time

import objc
from AppKit import (
    NSAffineTransform,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSColorSpace,
    NSEvent,
    NSGradient,
    NSGraphicsContext,
    NSMakePoint,
    NSMakeRect,
    NSPanel,
    NSScreen,
    NSStatusWindowLevel,
    NSView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorStationary,
    NSWindowSharingNone,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSObject, NSTimer

EYE_R = 58.0          # sphere radius (points)
GAP = 30.0            # space between the two spheres
WIN_W = 2 * (2 * EYE_R) + GAP + 60
WIN_H = 2 * EYE_R + 70
FPS = 50.0

# iris tint per mode: (inner rgb, outer rgb)
IRIS = {
    "listen": ((0.55, 0.85, 1.00), (0.10, 0.35, 0.75)),   # bright attentive blue
    "think":  ((0.80, 0.70, 1.00), (0.38, 0.22, 0.80)),   # violet
    "act":    ((0.55, 1.00, 0.90), (0.05, 0.50, 0.55)),   # teal
    "ask":    ((1.00, 0.88, 0.50), (0.75, 0.45, 0.05)),   # amber
    "ok":     ((0.65, 1.00, 0.70), (0.10, 0.55, 0.30)),   # green
    "fail":   ((1.00, 0.65, 0.60), (0.70, 0.15, 0.15)),   # red
}


def _rgba(r: float, g: float, b: float, a: float = 1.0) -> NSColor:
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a)


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _mix(c1: tuple, c2: tuple, t: float) -> tuple:
    return tuple(_lerp(x, y, t) for x, y in zip(c1, c2))


def _radial(path: NSBezierPath, stops: list[tuple[tuple[float, float, float, float], float]], center: tuple[float, float] = (0, 0)) -> None:
    colors = [_rgba(*c) for c, _ in stops]
    locs = [loc for _, loc in stops]
    grad = NSGradient.alloc().initWithColors_atLocations_colorSpace_(colors, locs, NSColorSpace.sRGBColorSpace())
    grad.drawInBezierPath_relativeCenterPosition_(path, NSMakePoint(*center))


def _oval(cx: float, cy: float, rx: float, ry: float) -> NSBezierPath:
    return NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - rx, cy - ry, 2 * rx, 2 * ry))


class EyesView(NSView):
    def initWithFrame_(self, frame):
        self = objc.super(EyesView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.owner = None
        return self

    def isOpaque(self) -> bool:
        return False

    def drawRect_(self, _rect) -> None:
        if self.owner is not None:
            try:
                self.owner.draw(self.bounds())
            except Exception:  # never let a drawing bug take the whole app down
                import traceback

                traceback.print_exc()


class MiriEyes(NSObject):
    """Owns the eyes window and its animation. All methods must run on the main thread."""

    def init(self):
        self = objc.super(MiriEyes, self).init()
        if self is None:
            return None
        self.mode = "listen"
        self.visible_target = False
        self.appear = 0.0          # 0 hidden → 1 fully shown
        self.t0 = time.time()
        self.look = [0.0, 0.0]     # current gaze, -1..1
        self.look_v = [0.0, 0.0]
        self.target = [0.0, 0.0]
        self.next_saccade = 0.0
        self.blink_at = time.time() + 2.5
        self.blink = 0.0           # 0 open → 1 closed
        self.pupil = 1.0
        self.iris_in, self.iris_out = IRIS["listen"]
        self._build()
        self.timer = None
        return self

    # ------------------------------------------------------------------ window

    @objc.python_method
    def _build(self) -> None:
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WIN_W, WIN_H), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel, NSBackingStoreBuffered, False
        )
        panel.setLevel_(NSStatusWindowLevel + 1)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(False)
        panel.setIgnoresMouseEvents_(True)  # clicks pass straight through to whatever is behind
        panel.setHidesOnDeactivate_(False)
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorStationary
        )
        if not os.getenv("MIRI_EYES_CAPTURE"):
            panel.setSharingType_(NSWindowSharingNone)  # never shows up in Miri's own screenshots
        view = EyesView.alloc().initWithFrame_(NSMakeRect(0, 0, WIN_W, WIN_H))
        view.owner = self
        panel.setContentView_(view)
        self.panel, self.view = panel, view
        self._place()

    @objc.python_method
    def _place(self) -> None:
        vf = NSScreen.mainScreen().visibleFrame()
        x = vf.origin.x + (vf.size.width - WIN_W) / 2
        y = vf.origin.y + vf.size.height - WIN_H - 6
        self.panel.setFrameOrigin_(NSMakePoint(x, y))

    @objc.python_method
    def bottom_y(self) -> float:
        """Screen y of the eyes' lower edge, so the text bubble can hang right below them."""
        f = self.panel.frame()
        return f.origin.y + 14

    @objc.python_method
    def center_x(self) -> float:
        f = self.panel.frame()
        return f.origin.x + f.size.width / 2

    # ------------------------------------------------------------------ public API

    @objc.python_method
    def show(self, mode: str = "listen") -> None:
        self.set_mode(mode)
        if not self.visible_target:
            self.visible_target = True
            self._place()
            self.blink_at = time.time() + 0.6
            self.panel.orderFrontRegardless()
            self._start_timer()

    @objc.python_method
    def hide(self) -> None:
        self.visible_target = False

    @objc.python_method
    def set_mode(self, mode: str) -> None:
        if mode in IRIS and mode != self.mode:
            self.mode = mode
            self.next_saccade = 0.0
            if mode in ("ask", "fail", "ok"):
                self.blink_at = time.time() + 0.15  # a blink on every change of heart

    @property
    def is_visible(self) -> bool:
        return self.visible_target or self.appear > 0.01

    # ------------------------------------------------------------------ animation

    @objc.python_method
    def _start_timer(self) -> None:
        if self.timer is None:
            self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1.0 / FPS, self, "tick:", None, True)

    def tick_(self, _timer) -> None:
        try:
            self._tick()
        except Exception:
            import traceback

            traceback.print_exc()

    @objc.python_method
    def _tick(self) -> None:
        now = time.time()
        dt = 1.0 / FPS
        # appear / disappear
        goal = 1.0 if self.visible_target else 0.0
        self.appear += (goal - self.appear) * (0.16 if goal else 0.22)
        if not self.visible_target and self.appear < 0.01:
            self.appear = 0.0
            self.panel.orderOut_(None)
            self.timer.invalidate()
            self.timer = None
            return

        self._update_target(now)
        # critically-damped spring toward the target, with quick saccades
        k, damp = 260.0, 2 * math.sqrt(260.0) * 0.9
        for i in (0, 1):
            acc = k * (self.target[i] - self.look[i]) - damp * self.look_v[i]
            self.look_v[i] += acc * dt
            self.look[i] += self.look_v[i] * dt

        # blinking
        if now >= self.blink_at:
            phase = (now - self.blink_at) / 0.17
            if phase >= 1.0:
                self.blink = 0.0
                self.blink_at = now + random.uniform(2.2, 5.5) * (0.5 if random.random() < 0.15 else 1.0)
            else:
                self.blink = math.sin(phase * math.pi)
        # pupil: dilate while listening, contract when something went wrong
        want = {"listen": 1.22, "ask": 1.12, "think": 0.95, "act": 0.88, "ok": 1.05, "fail": 0.75}.get(self.mode, 1.0)
        want *= 1.0 + 0.04 * math.sin((now - self.t0) * 2.1)
        self.pupil += (want - self.pupil) * 0.08
        # iris colour cross-fade
        tin, tout = IRIS.get(self.mode, IRIS["think"])
        self.iris_in = _mix(self.iris_in, tin, 0.08)
        self.iris_out = _mix(self.iris_out, tout, 0.08)
        self.view.setNeedsDisplay_(True)

    @objc.python_method
    def _cursor_gaze(self) -> tuple[float, float]:
        m = NSEvent.mouseLocation()
        f = self.panel.frame()
        dx = m.x - (f.origin.x + f.size.width / 2)
        dy = m.y - (f.origin.y + f.size.height / 2)
        d = math.hypot(dx, dy) or 1.0
        s = min(1.0, d / 220.0) * 0.95
        return dx / d * s, dy / d * s

    @objc.python_method
    def _update_target(self, now: float) -> None:
        mode = self.mode
        if mode in ("act", "ok"):
            # Miri is clicking around: watch the cursor, with a little jitter
            cx, cy = self._cursor_gaze()
            self.target = [cx, cy]
            return
        if now < self.next_saccade:
            return
        if mode == "listen":
            # looking at you: mostly centre, slightly down, small micro-saccades
            self.target = [random.uniform(-0.18, 0.18), random.uniform(-0.35, -0.1)]
            self.next_saccade = now + random.uniform(0.5, 1.4)
        elif mode == "think":
            # up and to the side, darting between ideas
            side = random.choice((-1, 1))
            self.target = [side * random.uniform(0.35, 0.8), random.uniform(0.35, 0.8)]
            self.next_saccade = now + random.uniform(0.6, 1.5)
        elif mode == "ask":
            self.target = [random.uniform(-0.12, 0.12), random.uniform(-0.3, -0.15)]
            self.next_saccade = now + random.uniform(1.0, 2.2)
        elif mode == "fail":
            self.target = [random.uniform(-0.3, 0.3), random.uniform(-0.75, -0.55)]
            self.next_saccade = now + random.uniform(1.2, 2.5)
        else:
            self.target = [random.uniform(-0.6, 0.6), random.uniform(-0.4, 0.5)]
            self.next_saccade = now + random.uniform(0.8, 2.0)

    # ------------------------------------------------------------------ drawing

    @objc.python_method
    def draw(self, bounds) -> None:
        a = self.appear
        if a <= 0.001:
            return
        now = time.time() - self.t0
        w, h = bounds.size.width, bounds.size.height
        ctx = NSGraphicsContext.currentContext()
        ctx.saveGraphicsState()
        # pop-in: scale around the centre with a slight overshoot, gentle float
        ease = 1 - (1 - a) ** 3
        scale = 0.55 + 0.45 * ease + 0.04 * math.sin(math.pi * ease) * (1 if self.visible_target else 0)
        bob = 3.5 * math.sin(now * 1.4)
        tr = NSAffineTransform.transform()
        tr.translateXBy_yBy_(w / 2, h / 2 + 6 + bob)
        tr.scaleBy_(scale)
        tr.translateXBy_yBy_(-w / 2, -h / 2)
        tr.concat()

        cy = h / 2 + 4
        offset = EYE_R + GAP / 2
        sway = 0.04 * math.sin(now * 0.9)
        for i, cx in enumerate((w / 2 - offset, w / 2 + offset)):
            # slight convergence: each eye turns a touch toward the nose when looking at you
            conv = (0.06 if i == 0 else -0.06) if self.mode in ("listen", "ask") else 0.0
            self._draw_eye(cx, cy, EYE_R, self.look[0] + conv + sway, self.look[1], a)
        ctx.restoreGraphicsState()

    @objc.python_method
    def _draw_eye(self, cx: float, cy: float, R: float, gx: float, gy: float, alpha: float) -> None:
        ctx = NSGraphicsContext.currentContext()

        # contact shadow floating under the sphere
        sh = _oval(cx, cy - R * 1.08, R * 0.8, R * 0.16)
        _radial(sh, [((0, 0, 0, 0.28 * alpha), 0.0), ((0, 0, 0, 0.0), 1.0)])

        ctx.saveGraphicsState()
        # blink: squash the sphere vertically about its centre
        if self.blink > 0.001:
            bt = NSAffineTransform.transform()
            bt.translateXBy_yBy_(cx, cy)
            bt.scaleXBy_yBy_(1.0 + 0.04 * self.blink, 1.0 - 0.9 * self.blink)
            bt.translateXBy_yBy_(-cx, -cy)
            bt.concat()

        ball = _oval(cx, cy, R, R)
        # glass sclera: clear-ish in the middle (the screen shows through), milky toward the rim (fresnel)
        _radial(ball, [
            ((1.0, 1.0, 1.0, 0.16 * alpha), 0.0),
            ((0.98, 0.99, 1.0, 0.32 * alpha), 0.55),
            ((0.90, 0.93, 1.0, 0.68 * alpha), 0.86),
            ((0.70, 0.76, 0.90, 0.92 * alpha), 1.0),
        ], (0.0, 0.12))
        # body shading: light from upper-left, the lower-right falls into shadow
        _radial(ball, [
            ((1, 1, 1, 0.0), 0.0),
            ((1, 1, 1, 0.0), 0.45),
            ((0.25, 0.30, 0.50, 0.30 * alpha), 1.0),
        ], (-0.35, 0.40))

        # iris + pupil, rolled onto the sphere and clipped to it
        ctx.saveGraphicsState()
        ball.addClip()
        mag = math.hypot(gx, gy)
        if mag > 1.0:
            gx, gy, mag = gx / mag, gy / mag, 1.0
        reach = R * 0.50
        ix, iy = cx + gx * reach, cy + gy * reach
        tilt = math.asin(min(0.95, mag * reach / R))
        squash = math.cos(tilt)                    # foreshortening toward the rim
        ang = math.degrees(math.atan2(gy, gx)) if mag > 1e-4 else 0.0

        it = NSAffineTransform.transform()
        it.translateXBy_yBy_(ix, iy)
        it.rotateByDegrees_(ang)
        it.scaleXBy_yBy_(squash, 1.0)
        it.rotateByDegrees_(-ang)
        ctx.saveGraphicsState()
        it.concat()
        ri = R * 0.46
        iris = _oval(0, 0, ri, ri)
        (r1, g1, b1), (r2, g2, b2) = self.iris_in, self.iris_out
        _radial(iris, [
            ((0.05, 0.05, 0.10, 0.95 * alpha), 0.0),
            ((r1, g1, b1, 0.92 * alpha), 0.30),
            ((_lerp(r1, r2, 0.5), _lerp(g1, g2, 0.5), _lerp(b1, b2, 0.5), 0.92 * alpha), 0.65),
            ((r2, g2, b2, 0.95 * alpha), 0.90),
            ((r2 * 0.4, g2 * 0.4, b2 * 0.4, 0.98 * alpha), 1.0),
        ])
        # iris fibres
        fib = NSBezierPath.bezierPath()
        for k in range(36):
            th = k * math.tau / 36 + 0.05 * math.sin(k * 7.3)
            r0 = ri * (0.30 + 0.06 * math.sin(k * 3.1))
            fib.moveToPoint_(NSMakePoint(r0 * math.cos(th), r0 * math.sin(th)))
            fib.lineToPoint_(NSMakePoint(ri * 0.93 * math.cos(th + 0.08), ri * 0.93 * math.sin(th + 0.08)))
        fib.setLineWidth_(0.9)
        _rgba(1, 1, 1, 0.16 * alpha).setStroke()
        fib.stroke()
        # limbal ring
        ring = _oval(0, 0, ri, ri)
        ring.setLineWidth_(2.2)
        _rgba(0.02, 0.02, 0.06, 0.55 * alpha).setStroke()
        ring.stroke()
        # pupil
        rp = ri * 0.42 * self.pupil
        _radial(_oval(0, 0, rp, rp), [((0.0, 0.0, 0.02, 0.98 * alpha), 0.0), ((0.02, 0.02, 0.06, 0.96 * alpha), 0.85),
                                      ((0.05, 0.05, 0.12, 0.0), 1.0)])
        ctx.restoreGraphicsState()
        ctx.restoreGraphicsState()

        # glass rim: a thin bright inner edge and a darker outer one
        inner = _oval(cx, cy, R - 1.8, R - 1.8)
        inner.setLineWidth_(1.4)
        _rgba(1, 1, 1, 0.55 * alpha).setStroke()
        inner.stroke()
        outer = _oval(cx, cy, R, R)
        outer.setLineWidth_(1.0)
        _rgba(0.35, 0.40, 0.60, 0.55 * alpha).setStroke()
        outer.stroke()

        # specular highlights (fixed to the glass, the iris moves underneath them)
        ctx.saveGraphicsState()
        hl = NSAffineTransform.transform()
        hl.translateXBy_yBy_(cx - R * 0.36, cy + R * 0.48)
        hl.rotateByDegrees_(28)
        hl.concat()
        _radial(_oval(0, 0, R * 0.36, R * 0.17), [((1, 1, 1, 0.85 * alpha), 0.0), ((1, 1, 1, 0.35 * alpha), 0.55), ((1, 1, 1, 0.0), 1.0)])
        ctx.restoreGraphicsState()
        _radial(_oval(cx - R * 0.12, cy + R * 0.22, R * 0.07, R * 0.07), [((1, 1, 1, 0.95 * alpha), 0.0), ((1, 1, 1, 0.0), 1.0)])
        # bounce light along the lower-right rim
        ctx.saveGraphicsState()
        bl = NSAffineTransform.transform()
        bl.translateXBy_yBy_(cx + R * 0.42, cy - R * 0.55)
        bl.rotateByDegrees_(40)
        bl.concat()
        _radial(_oval(0, 0, R * 0.30, R * 0.08), [((1, 1, 1, 0.35 * alpha), 0.0), ((1, 1, 1, 0.0), 1.0)])
        ctx.restoreGraphicsState()

        ctx.restoreGraphicsState()


def demo() -> None:
    """python3 -m core.eyes — show the eyes and cycle through their moods."""
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from PyObjCTools import AppHelper

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    eyes = MiriEyes.alloc().init()
    eyes.show("listen")
    modes = ["listen", "think", "act", "ask", "ok", "fail"]
    state = {"i": 0}

    class Cycler(NSObject):
        def step_(self, _t):
            state["i"] += 1
            if state["i"] >= len(modes):
                eyes.hide()
                return
            print("mode:", modes[state["i"]])
            eyes.set_mode(modes[state["i"]])

    c = Cycler.alloc().init()
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(3.0, c, "step:", None, True)
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(20.0, app, "terminate:", None, False)
    print("mode: listen")
    AppHelper.runEventLoop(installInterrupt=True)


if __name__ == "__main__":
    demo()


# ---------------------------------------------------------------------- icons

def menu_bar_icon(look: tuple[float, float] = (0.0, 0.0), pupil: float = 1.0, closed: bool = False):
    """A tiny pair of eyes for the menu bar (template image: macOS tints it for light/dark bars)."""
    from AppKit import NSImage, NSMakeSize

    W_, H_ = 26.0, 18.0

    def draw(_rect) -> bool:
        NSColor.blackColor().set()
        for cx in (7.0, 19.0):
            cy, r = 9.0, 6.2
            if closed:
                lid = NSBezierPath.bezierPath()
                lid.moveToPoint_(NSMakePoint(cx - r, cy))
                lid.curveToPoint_controlPoint1_controlPoint2_(NSMakePoint(cx + r, cy), NSMakePoint(cx - r / 2, cy - 3.2), NSMakePoint(cx + r / 2, cy - 3.2))
                lid.setLineWidth_(1.6)
                lid.stroke()
                continue
            ring = _oval(cx, cy, r, r)
            ring.setLineWidth_(1.5)
            ring.stroke()
            pr = 2.5 * pupil
            px, py = cx + look[0] * (r - pr - 1.0), cy + look[1] * (r - pr - 1.0)
            _oval(px, py, pr, pr).fill()
        return True

    img = NSImage.imageWithSize_flipped_drawingHandler_(NSMakeSize(W_, H_), False, draw)
    img.setTemplate_(True)
    return img


def render_app_icon(size: int = 512):
    """The full-colour glass eyes on a dark rounded tile — Miri's app icon."""
    from AppKit import NSImage, NSMakeSize

    eyes = MiriEyes.alloc().init()
    eyes.iris_in, eyes.iris_out = IRIS["listen"]
    eyes.pupil, eyes.blink = 1.1, 0.0
    img = NSImage.alloc().initWithSize_(NSMakeSize(size, size))
    img.lockFocus()
    s = float(size)
    tile = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(s * 0.05, s * 0.05, s * 0.9, s * 0.9), s * 0.2, s * 0.2)
    grad = NSGradient.alloc().initWithStartingColor_endingColor_(_rgba(0.20, 0.16, 0.38), _rgba(0.05, 0.04, 0.12))
    grad.drawInBezierPath_angle_(tile, -90)
    R = s * 0.19
    for cx, gx in ((s * 0.5 - R * 1.12, 0.12), (s * 0.5 + R * 1.12, -0.12)):
        eyes._draw_eye(cx, s * 0.52, R, gx, -0.15, 1.0)
    img.unlockFocus()
    eyes.panel.close()
    return img
