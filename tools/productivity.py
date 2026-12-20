"""Notes, Reminders, Calendar, Messages, Mail, Contacts and Music via AppleScript."""

from __future__ import annotations

import re
import subprocess
from typing import Any


def _osa(script: str, timeout: int = 20) -> tuple[bool, str, str]:
    try:
        p = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, (p.stdout or "").strip(), (p.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return False, "", "AppleScript timeout (ייתכן שממתין לאישור הרשאה במאק)"
    except Exception as e:
        return False, "", str(e)


def _q(text: str) -> str:
    return str(text or "").replace("\\", "\\\\").replace('"', '\\"')


def _date_script(var: str, iso: str) -> str:
    """AppleScript that builds a date from 'YYYY-MM-DD HH:MM' independent of the Mac's region format."""
    m = re.match(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?", iso or "")
    if not m:
        raise ValueError(f"תאריך לא תקין (נדרש YYYY-MM-DD HH:MM): {iso}")
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hh, mm = int(m.group(4) or 9), int(m.group(5) or 0)
    return (
        f"set {var} to current date\n"
        f"set day of {var} to 1\n"
        f"set year of {var} to {y}\n"
        f"set month of {var} to {mo}\n"
        f"set day of {var} to {d}\n"
        f"set time of {var} to {hh * 3600 + mm * 60}\n"
    )


def _res(ok: bool, out: str, err: str, success_msg: str) -> dict[str, Any]:
    return {"ok": ok, "stdout": (out or success_msg) if ok else "", "error": err if not ok else ""}


class ProductivityTool:
    # ---------- Notes ----------
    def notes_create(self, title: str, body: str = "") -> dict[str, Any]:
        html = f"<h1>{_q(title)}</h1>" + "".join(f"<div>{_q(line) or '<br>'}</div>" for line in str(body).splitlines())
        ok, out, err = _osa(f'tell application "Notes" to make new note at folder 1 of default account with properties {{body:"{html}"}}')
        return _res(ok, "", err, f"נוצר פתק '{title}'")

    def notes_search(self, query: str, limit: int = 10) -> dict[str, Any]:
        script = f'''
        tell application "Notes"
            set out to ""
            set c to 0
            repeat with n in (every note whose name contains "{_q(query)}" or plaintext contains "{_q(query)}")
                set c to c + 1
                if c > {int(limit)} then exit repeat
                set t to plaintext of n
                if length of t > 300 then set t to text 1 thru 300 of t
                set out to out & (name of n) & " ::: " & t & " ¶¶" & linefeed
            end repeat
            return out
        end tell'''
        ok, out, err = _osa(script, timeout=25)
        notes = []
        for chunk in out.split(" ¶¶"):
            chunk = chunk.strip()
            if chunk:
                title, _, text = chunk.partition(" ::: ")
                notes.append({"title": title, "text": text.replace("\n", " ")[:300]})
        return {"ok": ok, "notes": notes, "error": err if not ok else ""}

    # ---------- Reminders ----------
    def reminders_create(self, title: str, due: str = "", list_name: str = "") -> dict[str, Any]:
        props = f'name:"{_q(title)}"'
        pre, due_clause = "", ""
        if due:
            try:
                pre = _date_script("dueD", due)
            except ValueError as e:
                return {"ok": False, "error": str(e)}
            due_clause = "set due date of r to dueD"
        target = f'list "{_q(list_name)}"' if list_name else "default list"
        script = pre + f'''
        tell application "Reminders"
            set r to make new reminder at end of {target} with properties {{{props}}}
            {due_clause}
        end tell'''
        ok, _, err = _osa(script)
        return _res(ok, "", err, f"נוספה תזכורת '{title}'" + (f" ל-{due}" if due else ""))

    def reminders_list(self, limit: int = 20) -> dict[str, Any]:
        script = f'''
        tell application "Reminders"
            set out to ""
            set c to 0
            repeat with r in (every reminder whose completed is false)
                set c to c + 1
                if c > {int(limit)} then exit repeat
                set d to ""
                try
                    set d to (due date of r) as string
                end try
                set out to out & (name of r) & " ::: " & d & linefeed
            end repeat
            return out
        end tell'''
        ok, out, err = _osa(script, timeout=25)
        items = [{"title": l.split(" ::: ")[0], "due": l.split(" ::: ", 1)[-1]} for l in out.splitlines() if l.strip()]
        return {"ok": ok, "reminders": items, "error": err if not ok else ""}

    # ---------- Calendar ----------
    def calendar_events(self, days: int = 1) -> dict[str, Any]:
        script = f'''
        set startD to current date
        set hours of startD to 0
        set minutes of startD to 0
        set seconds of startD to 0
        set endD to startD + ({int(days)} * days)
        set out to ""
        tell application "Calendar"
            repeat with cal in calendars
                try
                    repeat with e in (every event of cal whose start date ≥ startD and start date < endD)
                        set out to out & ((start date of e) as string) & " ::: " & (summary of e) & " ::: " & (name of cal) & linefeed
                    end repeat
                end try
            end repeat
        end tell
        return out'''
        ok, out, err = _osa(script, timeout=40)
        events = []
        for l in out.splitlines():
            parts = l.split(" ::: ")
            if len(parts) >= 2:
                events.append({"start": parts[0], "title": parts[1], "calendar": parts[2] if len(parts) > 2 else ""})
        return {"ok": ok, "events": events, "error": err if not ok else ""}

    def calendar_create(self, title: str, start: str, duration_minutes: int = 60, calendar: str = "") -> dict[str, Any]:
        cal = f'calendar "{_q(calendar)}"' if calendar else "first calendar whose writable is true"
        try:
            pre = _date_script("s", start)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        script = pre + f'''
        set e to s + ({int(duration_minutes)} * minutes)
        tell application "Calendar"
            tell ({cal})
                make new event at end with properties {{summary:"{_q(title)}", start date:s, end date:e}}
            end tell
        end tell'''
        ok, _, err = _osa(script, timeout=25)
        return _res(ok, "", err, f"נקבע אירוע '{title}' ב-{start}")

    # ---------- Contacts ----------
    def contacts_find(self, name: str) -> dict[str, Any]:
        script = f'''
        tell application "Contacts"
            set out to ""
            repeat with p in (every person whose name contains "{_q(name)}")
                set ph to ""
                try
                    set ph to value of phone 1 of p
                end try
                set em to ""
                try
                    set em to value of email 1 of p
                end try
                set out to out & (name of p) & " ::: " & ph & " ::: " & em & linefeed
            end repeat
            return out
        end tell'''
        ok, out, err = _osa(script, timeout=25)
        people = []
        for l in out.splitlines():
            parts = l.split(" ::: ")
            if parts and parts[0].strip():
                people.append({"name": parts[0], "phone": parts[1] if len(parts) > 1 else "", "email": parts[2] if len(parts) > 2 else ""})
        return {"ok": ok, "contacts": people[:15], "error": err if not ok else ""}

    # ---------- Messages / Mail ----------
    def messages_send(self, to: str, text: str) -> dict[str, Any]:
        script = f'''
        tell application "Messages"
            set svc to 1st account whose service type = iMessage
            send "{_q(text)}" to participant "{_q(to)}" of svc
        end tell'''
        ok, _, err = _osa(script)
        return _res(ok, "", err, f"נשלחה הודעה ל-{to}")

    def mail_draft(self, to: str, subject: str, body: str) -> dict[str, Any]:
        script = f'''
        tell application "Mail"
            set m to make new outgoing message with properties {{subject:"{_q(subject)}", content:"{_q(body)}", visible:true}}
            tell m to make new to recipient at end of to recipients with properties {{address:"{_q(to)}"}}
            activate
        end tell'''
        ok, _, err = _osa(script)
        return _res(ok, "", err, f"נפתחה טיוטת מייל ל-{to} (לא נשלחה)")

    # ---------- Music / Spotify ----------
    def media_control(self, action: str, app: str = "") -> dict[str, Any]:
        act = action.lower().strip()
        target = app
        if not target:
            ok, out, _ = _osa('tell application "System Events" to (name of processes) contains "Spotify"')
            target = "Spotify" if ok and out == "true" else "Music"
        verbs = {
            "play": "play", "pause": "pause", "toggle": "playpause", "playpause": "playpause",
            "next": "next track", "previous": "previous track", "prev": "previous track",
        }
        if act == "now_playing":
            ok, out, err = _osa(f'tell application "{target}" to (name of current track) & " — " & (artist of current track)')
            return {"ok": ok, "stdout": out, "error": err if not ok else ""}
        if act.startswith("search:"):
            q = act.split(":", 1)[1].strip()
            if target == "Spotify":
                ok, _, err = _osa(f'tell application "Spotify" to play track "spotify:search:{_q(q)}"')
                if not ok:
                    subprocess.run(["open", f"spotify:search:{q}"])
                    return {"ok": True, "stdout": f"נפתח חיפוש ב-Spotify: {q}"}
                return _res(ok, "", err, f"מנגנת: {q}")
            ok, _, err = _osa(f'tell application "Music" to play (first track of library playlist 1 whose name contains "{_q(q)}")')
            return _res(ok, "", err, f"מנגנת: {q}")
        verb = verbs.get(act)
        if not verb:
            return {"ok": False, "error": f"פעולת מדיה לא מוכרת: {action}"}
        ok, _, err = _osa(f'tell application "{target}" to {verb}')
        return _res(ok, "", err, f"{target}: {act}")
