"""Deep macOS GUI navigation: Accessibility (AXUIElement), Screenshots, Mouse & Keyboard."""

from __future__ import annotations

import base64
import io
import subprocess
import time
from pathlib import Path
from typing import Any

import ApplicationServices as AS
import Quartz

from core import skydive
from AppKit import NSWorkspace
from PIL import Image, ImageDraw

from config import TMP_DIR

# macOS virtual keycodes (US ANSI layout, independent of input language for shortcuts)
KEYCODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26,
    "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35,
    "return": 36, "enter": 36,
    "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
    "tab": 48, "space": 49, "`": 50, "backspace": 51, "delete": 51,
    "escape": 53, "esc": 53,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "home": 115, "pageup": 116, "forwarddelete": 117, "end": 119, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
}

# names for keys the shortcut parser can't spell ("cmd+-" would split on "-")
KEYCODES.update({"minus": KEYCODES["-"], "equal": KEYCODES["="], "plus": KEYCODES["="]})

MODIFIER_FLAGS: dict[str, int] = {
    "cmd": Quartz.kCGEventFlagMaskCommand,
    "command": Quartz.kCGEventFlagMaskCommand,
    "ctrl": Quartz.kCGEventFlagMaskControl,
    "control": Quartz.kCGEventFlagMaskControl,
    "alt": Quartz.kCGEventFlagMaskAlternate,
    "option": Quartz.kCGEventFlagMaskAlternate,
    "opt": Quartz.kCGEventFlagMaskAlternate,
    "shift": Quartz.kCGEventFlagMaskShift,
}

INTERACTIVE_ROLES = {
    "AXButton", "AXLink", "AXTextField", "AXTextArea", "AXSearchField",
    "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXComboBox",
    "AXMenuItem", "AXMenuButton", "AXTab", "AXTabGroup", "AXSlider",
    "AXDisclosureTriangle", "AXIncrementor", "AXToolbar", "AXStaticText",
    "AXCell", "AXRow", "AXOutlineRow",
}


def _ax_attr(el: Any, attr: str) -> Any:
    err, val = AS.AXUIElementCopyAttributeValue(el, attr, None)
    return val if err == 0 else None


def _ax_frame(el: Any) -> tuple[int, int, int, int] | None:
    pos_val = _ax_attr(el, "AXPosition")
    size_val = _ax_attr(el, "AXSize")
    if pos_val is None or size_val is None:
        return None
    ok_p, pt = AS.AXValueGetValue(pos_val, AS.kAXValueCGPointType, None)
    ok_s, sz = AS.AXValueGetValue(size_val, AS.kAXValueCGSizeType, None)
    if not (ok_p and ok_s):
        return None
    if sz.width <= 0 or sz.height <= 0:
        return None
    return int(pt.x), int(pt.y), int(sz.width), int(sz.height)


class GuiTool:
    def __init__(self) -> None:
        # Short-lived Set-of-Mark element ref cache: {ref_id: {"ax": AXUIElement, "meta": dict}}
        self._som_refs: dict[int, dict[str, Any]] = {}

    def get_screen_size(self) -> tuple[int, int]:
        main = Quartz.CGMainDisplayID()
        bounds = Quartz.CGDisplayBounds(main)
        return int(bounds.size.width), int(bounds.size.height)

    # ---- coordinates: the model works in the pixels of the screenshot it was shown (like Freefall);
    # the Mac clicks in logical points. last_shot remembers the mapping.
    last_shot: dict[str, Any] = {}

    def shot_space(self) -> dict[str, Any]:
        """The mapping of the last screenshot; before any screenshot, the one a default 1024-wide shot would have."""
        if self.last_shot:
            return self.last_shot
        sw, sh = self.get_screen_size()
        iw = min(1024, sw * 2)
        return {"sw": sw, "sh": sh, "iw": iw, "ih": int(sh * iw / sw)}

    def to_screen(self, x: float, y: float) -> tuple[float, float]:
        """Screenshot pixel → logical screen point."""
        ls = self.shot_space()
        return float(x) * ls["sw"] / ls["iw"], float(y) * ls["sh"] / ls["ih"]

    def to_image(self, x: float, y: float) -> tuple[int, int]:
        ls = self.shot_space()
        return int(float(x) * ls["iw"] / ls["sw"]), int(float(y) * ls["ih"] / ls["sh"])

    def zoom(self, x: float, y: float, w: float, h: float, out_width: int = 1024) -> dict[str, Any]:
        """Crop a region (screenshot pixels) of the last full-resolution capture, enlarged — to read small text."""
        ls = self.last_shot
        if not ls or not Path(ls.get("path", "")).exists():
            return {"ok": False, "error": "אין צילום מסך עדכני — קראי קודם ל-screen_observe"}
        img = Image.open(ls["path"]).convert("RGB")
        fx, fy = img.width / ls["iw"], img.height / ls["ih"]
        box = (max(0, int(x * fx)), max(0, int(y * fy)), min(img.width, int((x + w) * fx)), min(img.height, int((y + h) * fy)))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            return {"ok": False, "error": "האזור קטן מדי"}
        crop = img.crop(box)
        scale = min(3.0, out_width / crop.width)
        crop = crop.resize((int(crop.width * scale), int(crop.height * scale)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        crop.save(buf, format="JPEG", quality=80)
        return {"ok": True, "image_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
                "stdout": f"הגדלה של האזור ({int(x)},{int(y)}) {int(w)}x{int(h)} — מצורפת. הקואורדינטות להמשך הן עדיין של צילום המסך המלא."}

    def move(self, x: float, y: float) -> dict[str, Any]:
        """Hover: move the pointer (logical points) without clicking — opens tooltips / hover menus."""
        skydive.show_cursor(x, y)
        skydive.glide_pointer(float(x), float(y))
        skydive.activity.own_action()
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, Quartz.CGPoint(float(x), float(y)), Quartz.kCGMouseButtonLeft))
        skydive.settle()
        return {"ok": True, "stdout": "העכבר הוזז (בלי לחיצה)"}

    def drag(self, points: list[tuple[float, float]], button: str = "left", seconds: float = 0.0) -> dict[str, Any]:
        """Press at the first point, move through the rest, release at the last (logical points).
        Drags files/sliders/windows, and DRAWS in paint apps / whiteboards (choose their pen tool first)."""
        pts = [(float(a), float(b)) for a, b in points]
        if len(pts) < 2:
            return {"ok": False, "error": "לגרירה צריך לפחות 2 נקודות"}
        right = button.lower() == "right"
        down_t = Quartz.kCGEventRightMouseDown if right else Quartz.kCGEventLeftMouseDown
        up_t = Quartz.kCGEventRightMouseUp if right else Quartz.kCGEventLeftMouseUp
        drag_t = Quartz.kCGEventRightMouseDragged if right else Quartz.kCGEventLeftMouseDragged
        btn = Quartz.kCGMouseButtonRight if right else Quartz.kCGMouseButtonLeft
        skydive.show_cursor(*pts[0])
        skydive.glide_pointer(*pts[0])
        post = lambda t, p: Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, t, Quartz.CGPoint(*p), btn))
        skydive.activity.own_action()
        post(Quartz.kCGEventMouseMoved, pts[0])
        time.sleep(0.05)
        post(down_t, pts[0])
        time.sleep(0.06)
        # densify so apps draw smooth lines, and pace it (total `seconds`, default ~ 1 s per 600 px)
        dense: list[tuple[float, float]] = []
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            n = max(1, int(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 / 6))
            dense += [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(1, n + 1)]
        total = seconds if seconds > 0 else min(6.0, max(0.25, len(dense) * 6 / 600.0))
        dt = total / max(1, len(dense))
        for p in dense:
            post(drag_t, p)
            skydive.activity.own_action()
            time.sleep(dt)
        post(up_t, pts[-1])
        skydive.activity.own_action()
        skydive.settle()
        return {"ok": True, "stdout": f"נגרר דרך {len(pts)} נקודות"}

    def screenshot(
        self,
        max_width: int = 1024,
        with_grid: bool = False,
        som_elements: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Capture screen, resize for Vision LLM, optionally stamp Set-of-Mark numbered badges [0],[1],..."""
        proc, out_path, sw, sh = self._start_capture()
        return self._finish_screenshot(proc, out_path, sw, sh, max_width, with_grid, som_elements)

    def _start_capture(self) -> tuple[subprocess.Popen, Path, int, int]:
        """Start screencapture in the background (JPEG: ~half the time of a 2.8MB PNG); finish with _finish_screenshot."""
        out_path = TMP_DIR / "screen.jpg"
        out_path.unlink(missing_ok=True)
        sw, sh = self.get_screen_size()
        proc = subprocess.Popen(["screencapture", "-x", "-t", "jpg", str(out_path)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return proc, out_path, sw, sh

    def _finish_screenshot(
        self,
        proc: subprocess.Popen,
        out_path: Path,
        sw: int,
        sh: int,
        max_width: int = 1024,
        with_grid: bool = False,
        som_elements: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        try:
            rc = proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = -1
        if rc != 0 or not out_path.exists():
            return {
                "ok": False,
                "error": (
                    "צילום מסך נכשל. יש לאשר הרשאת Screen Recording בהגדרות המאק: "
                    "System Settings → Privacy & Security → Screen & System Audio Recording"
                ),
            }

        img = Image.open(out_path)
        full_w = img.width
        scale = min(1.0, max_width / float(full_w))
        new_w, new_h = int(full_w * scale), int(img.height * scale)
        # JPEG draft: libjpeg decodes straight at 1/2 or 1/4 size (Retina 2880 → 1440), far cheaper than a full decode
        img.draft("RGB", (new_w, new_h))
        img = img.convert("RGB")
        img_resized = img.resize((new_w, new_h), Image.Resampling.BILINEAR) if img.size != (new_w, new_h) else img

        if with_grid or som_elements:
            draw = ImageDraw.Draw(img_resized)
            if with_grid:
                step_x = max(120, (sw // 8 // 50) * 50)
                step_y = max(120, (sh // 6 // 50) * 50)
                # labels are SCREENSHOT pixels — the same numbers the model gives back for x/y
                for lx in range(step_x, sw, step_x):
                    px = int(lx * new_w / sw)
                    draw.line([(px, 0), (px, new_h)], fill=(255, 80, 80), width=1)
                    draw.text((px + 3, 4), str(px), fill=(255, 220, 0))
                for ly in range(step_y, sh, step_y):
                    py = int(ly * new_h / sh)
                    draw.line([(0, py), (new_w, py)], fill=(255, 80, 80), width=1)
                    draw.text((4, py + 3), str(py), fill=(255, 220, 0))

            # Set-of-Mark (SoM) numbered overlays stamped directly on interactive AXUIElements
            if som_elements:
                sx = new_w / float(sw)
                sy = new_h / float(sh)
                for el in som_elements[:60]:
                    idx = el["index"]
                    x0 = max(0, int((el["x"] - el["w"] // 2) * sx))
                    y0 = max(0, int((el["y"] - el["h"] // 2) * sy))
                    x1 = min(new_w - 1, int((el["x"] + el["w"] // 2) * sx))
                    y1 = min(new_h - 1, int((el["y"] + el["h"] // 2) * sy))
                    if x1 < x0 or y1 < y0:  # element lies off-screen (e.g. on another display)
                        continue
                    draw.rectangle([x0, y0, x1, y1], outline=(0, 220, 140), width=2)
                    tag = str(idx)
                    tw = 8 + len(tag) * 7
                    th = 14
                    bx0, by0 = x0, max(0, y0 - th)
                    draw.rectangle([bx0, by0, bx0 + tw, by0 + th], fill=(220, 38, 38))
                    draw.text((bx0 + 3, by0 + 1), tag, fill=(255, 255, 255))

        GuiTool.last_shot = {"sw": sw, "sh": sh, "iw": new_w, "ih": new_h, "path": str(out_path)}
        buf = io.BytesIO()
        img_resized.save(buf, format="JPEG", quality=70)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return {
            "ok": True,
            "screen_width": sw,
            "screen_height": sh,
            "image_width": new_w,
            "image_height": new_h,
            "base64_jpeg": b64,
            "path": str(out_path),
        }

    def capture_som(self, app_name: str | None = None, max_elements: int = 60) -> dict[str, Any]:
        """Capture combined Accessibility UI tree + Set-of-Mark annotated screenshot (AX-first + SoM)."""
        # the capture runs as its own process while the Accessibility walk happens here, in parallel
        proc, out_path, sw, sh = self._start_capture()
        try:
            tree = self.inspect_ui_tree(app_name=app_name, max_elements=max_elements)
        except Exception as e:  # never leave the capture process behind
            tree = {"ok": False, "error": str(e)}
        elements = tree.get("elements", []) if tree.get("ok") else []
        shot = self._finish_screenshot(proc, out_path, sw, sh, max_width=1024, with_grid=True, som_elements=elements)
        return {
            "ok": shot.get("ok", False),
            "app": tree.get("app", ""),
            "elements": elements,
            "screen_width": shot.get("screen_width", 1440),
            "screen_height": shot.get("screen_height", 900),
            "base64_jpeg": shot.get("base64_jpeg", ""),
            "error": shot.get("error", "") or tree.get("error", ""),
        }

    def click_ref(self, ref_id: int, clicks: int = 1, button: str = "left") -> dict[str, Any]:
        """Click a cached Set-of-Mark UI element by its numeric ref ID.
        Uses native AXPress first for single left clicks (fast & background-safe), with CGEvent fallback.
        """
        entry = self._som_refs.get(int(ref_id))
        if not entry:
            return {"ok": False, "error": f"אלמנט [{ref_id}] לא נמצא במטמון Set-of-Mark הנוכחי"}
        meta = entry["meta"]
        ax_el = entry.get("ax")
        skydive.show_cursor(meta["x"], meta["y"], str(meta.get("label", ""))[:30])
        if button == "left" and clicks == 1 and ax_el is not None:
            try:
                skydive.activity.own_action()
                err = AS.AXUIElementPerformAction(ax_el, "AXPress")
                skydive.settle()
                if err == 0:
                    return {
                        "ok": True,
                        "method": "AXPress",
                        "clicked": meta,
                        "stdout": f"נלחץ [{ref_id}] '{meta['label']}' ישירות דרך Accessibility (AXPress)",
                    }
            except Exception:
                pass
        res = self.click(meta["x"], meta["y"], button=button, clicks=clicks)
        res["method"] = "CGEvent"
        res["clicked"] = meta
        return res

    def inspect_ui_tree(self, app_name: str | None = None, max_elements: int = 80, max_depth: int = 8) -> dict[str, Any]:
        """Inspect interactive UI elements of the frontmost (or named) app via macOS Accessibility API."""
        if not AS.AXIsProcessTrusted():
            return {
                "ok": False,
                "error": "חסרה הרשאת נגישות (Accessibility). יש לאשר ב-System Settings → Privacy & Security → Accessibility.",
            }

        ws = NSWorkspace.sharedWorkspace()
        target_app = None
        if app_name:
            for a in ws.runningApplications():
                if (a.localizedName() or "").lower() == app_name.lower():
                    target_app = a
                    break
        if target_app is None:
            target_app = ws.frontmostApplication()
        if target_app is None:
            return {"ok": False, "error": "לא נמצאה אפליקציה פעילה"}

        pid = int(target_app.processIdentifier())
        app_title = str(target_app.localizedName() or "")
        ax_app = AS.AXUIElementCreateApplication(pid)

        win = _ax_attr(ax_app, "AXFocusedWindow")
        if win is None:
            wins = _ax_attr(ax_app, "AXWindows")
            if wins and len(wins) > 0:
                win = wins[0]
        if win is None:
            return {"ok": True, "app": app_title, "elements": [], "note": "אין חלון פתוח באפליקציה"}

        elements: list[dict[str, Any]] = []
        self._som_refs = {}

        def walk(node: Any, depth: int) -> None:
            if depth > max_depth or len(elements) >= max_elements:
                return
            role = _ax_attr(node, "AXRole") or ""
            title = _ax_attr(node, "AXTitle") or ""
            desc = _ax_attr(node, "AXDescription") or ""
            secure = (_ax_attr(node, "AXSubrole") or "") == "AXSecureTextField"
            val = None if secure else _ax_attr(node, "AXValue")  # never read what's inside a password field
            val_str = str(val)[:80] if isinstance(val, (str, int, float)) else ""
            label = (str(title) or str(desc) or val_str).strip()

            if role in INTERACTIVE_ROLES and (label or role in ("AXTextField", "AXTextArea", "AXSearchField")):
                frame = _ax_frame(node)
                if frame:
                    x, y, w, h = frame
                    if w >= 4 and h >= 4 and x >= -10 and y >= -10:
                        idx = len(elements)
                        meta = {
                            "index": idx,
                            "role": "AXSecureTextField" if secure else str(role),
                            "label": label[:100],
                            "x": x + w // 2,
                            "y": y + h // 2,
                            "w": w,
                            "h": h,
                        }
                        elements.append(meta)
                        self._som_refs[idx] = {"ax": node, "meta": meta}

            children = _ax_attr(node, "AXChildren")
            if children:
                for ch in children:
                    if len(elements) >= max_elements:
                        break
                    walk(ch, depth + 1)

        walk(win, 0)
        return {"ok": True, "app": app_title, "count": len(elements), "elements": elements}

    def click_ui_element(self, label: str, role: str | None = None, app_name: str | None = None) -> dict[str, Any]:
        """Find a UI element by label (substring match) in the active app and click its center."""
        tree = self.inspect_ui_tree(app_name=app_name, max_elements=150, max_depth=10)
        if not tree.get("ok"):
            return tree
        q = label.strip().lower()
        candidates = []
        for el in tree.get("elements", []):
            if role and el["role"].lower() != role.lower():
                continue
            el_lbl = el["label"].lower()
            if el_lbl == q:
                candidates.insert(0, el)
            elif q in el_lbl:
                candidates.append(el)
        if not candidates:
            return {"ok": False, "error": f"לא נמצא אלמנט ממשק בשם '{label}' באפליקציה {tree.get('app', '')}"}
        chosen = candidates[0]
        self.click(chosen["x"], chosen["y"])
        return {"ok": True, "clicked": chosen, "stdout": f"נלחץ '{chosen['label']}' ב-({chosen['x']}, {chosen['y']})"}

    def click_menu_item(self, menu_path: list[str], app_name: str | None = None) -> dict[str, Any]:
        """Click a macOS menu bar item, e.g. ['File', 'New Window']."""
        if not menu_path or len(menu_path) < 2:
            return {"ok": False, "error": "יש לספק נתיב תפריט בן לפחות 2 רמות, למשל ['File', 'New Window']"}
        target_app = app_name
        if not target_app:
            a = NSWorkspace.sharedWorkspace().frontmostApplication()
            target_app = str(a.localizedName() or "") if a else ""
        if not target_app:
            return {"ok": False, "error": "לא נמצאה אפליקציה פעילה"}

        # Build AppleScript menu click
        safe_app = target_app.replace('"', '\\"')
        top = menu_path[0].replace('"', '\\"')
        if len(menu_path) == 2:
            item = menu_path[1].replace('"', '\\"')
            script = f'''
            tell application "System Events"
                tell process "{safe_app}"
                    click menu item "{item}" of menu 1 of menu bar item "{top}" of menu bar 1
                end tell
            end tell
            '''
        else:
            sub = menu_path[1].replace('"', '\\"')
            item = menu_path[2].replace('"', '\\"')
            script = f'''
            tell application "System Events"
                tell process "{safe_app}"
                    click menu item "{item}" of menu 1 of menu item "{sub}" of menu 1 of menu bar item "{top}" of menu bar 1
                end tell
            end tell
            '''
        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=8)
        return {
            "ok": proc.returncode == 0,
            "stdout": f"נלחץ תפריט {' → '.join(menu_path)}" if proc.returncode == 0 else "",
            "error": proc.stderr.strip() if proc.returncode != 0 else "",
        }

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        """Perform mouse click at logical screen coordinates (x, y)."""
        pt = Quartz.CGPoint(float(x), float(y))
        btn = button.lower()
        if btn == "right":
            down_t, up_t, cg_btn = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight
        else:
            down_t, up_t, cg_btn = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft

        skydive.show_cursor(x, y)
        skydive.glide_pointer(float(x), float(y))
        skydive.activity.own_action()
        move_ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pt, cg_btn)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, move_ev)
        time.sleep(0.03)

        for i in range(1, max(1, int(clicks)) + 1):
            ev_down = Quartz.CGEventCreateMouseEvent(None, down_t, pt, cg_btn)
            Quartz.CGEventSetIntegerValueField(ev_down, Quartz.kCGMouseEventClickState, i)
            ev_up = Quartz.CGEventCreateMouseEvent(None, up_t, pt, cg_btn)
            Quartz.CGEventSetIntegerValueField(ev_up, Quartz.kCGMouseEventClickState, i)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_down)
            time.sleep(0.025)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_up)
            time.sleep(0.04)
        skydive.settle()

        return {"ok": True, "x": x, "y": y, "button": btn, "clicks": clicks, "stdout": f"קליק ({btn} x{clicks}) ב-({x}, {y})"}

    def scroll(self, dy: int = -5, dx: int = 0, x: int | None = None, y: int | None = None) -> dict[str, Any]:
        """Scroll mouse wheel. Negative dy scrolls down, positive dy scrolls up."""
        skydive.activity.own_action()
        if x is not None and y is not None:
            pt = Quartz.CGPoint(float(x), float(y))
            Quartz.CGEventPost(
                Quartz.kCGHIDEventTap,
                Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pt, Quartz.kCGMouseButtonLeft),
            )
            time.sleep(0.03)
        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, int(dy), int(dx))
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        direction = "למטה" if dy < 0 else "למעלה"
        return {"ok": True, "dy": dy, "dx": dx, "stdout": f"גלילה {direction} ({abs(dy)} שורות)"}

    def press_hotkey(self, keys: str) -> dict[str, Any]:
        """Press a key or shortcut, e.g. 'cmd+t', 'cmd+shift+n', 'enter', 'escape', 'down'."""
        parts = [p.strip().lower() for p in keys.replace("-", "+").split("+") if p.strip()]
        if not parts:
            return {"ok": False, "error": "לא סופקו מקשים"}

        flags = 0
        main_key = None
        for p in parts:
            if p in MODIFIER_FLAGS:
                flags |= MODIFIER_FLAGS[p]
            else:
                main_key = p

        if main_key is None or main_key not in KEYCODES:
            return {"ok": False, "error": f"מקש לא מוכר: {main_key or keys}"}

        keycode = KEYCODES[main_key]
        skydive.activity.own_action()
        ev_down = Quartz.CGEventCreateKeyboardEvent(None, keycode, True)
        ev_up = Quartz.CGEventCreateKeyboardEvent(None, keycode, False)
        if flags:
            Quartz.CGEventSetFlags(ev_down, flags)
            Quartz.CGEventSetFlags(ev_up, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_down)
        time.sleep(0.03)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev_up)
        skydive.activity.own_action()
        return {"ok": True, "keys": keys, "stdout": f"נלחץ קיצור המקשים {keys}"}

    def type_text(self, text: str, press_enter: bool = False) -> dict[str, Any]:
        """Type Unicode text (Hebrew, English, symbols) reliably via clipboard paste while preserving previous clipboard."""
        prev_clip = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout
        try:
            subprocess.run(["pbcopy"], input=text, text=True, check=True)
            time.sleep(0.04)
            self.press_hotkey("cmd+v")
            time.sleep(0.08)
            if press_enter:
                self.press_hotkey("enter")
        finally:
            # Restore original clipboard gently
            time.sleep(0.08)
            subprocess.run(["pbcopy"], input=prev_clip, text=True)
        return {"ok": True, "stdout": f"הוקלד טקסט: {text[:80]}" + (" + Enter" if press_enter else "")}

    def wait(self, seconds: float = 1.0) -> dict[str, Any]:
        sec = max(0.1, min(15.0, float(seconds)))
        time.sleep(sec)
        return {"ok": True, "stdout": f"המתנה של {sec:.1f} שניות"}
