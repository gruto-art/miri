"""Browser automation tool for Google Chrome and Safari on macOS via AppleScript."""

from __future__ import annotations

import json
import re
import subprocess
import urllib.parse
from typing import Any


def _run_osascript(script: str, timeout: int = 12) -> tuple[bool, str, str]:
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode == 0, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return False, "", "AppleScript timeout"
    except Exception as e:
        return False, "", str(e)


def _as_str(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class BrowserTool:
    def __init__(self, default_browser: str = "Google Chrome") -> None:
        self.default_browser = default_browser

    def _browser(self, browser: str | None = None) -> str:
        b = (browser or self.default_browser).strip()
        if b.lower() in ("chrome", "google chrome"):
            return "Google Chrome"
        if b.lower() == "safari":
            return "Safari"
        return b

    @staticmethod
    def chrome_profiles() -> list[dict[str, str]]:
        """Chrome's profiles: folder + the names the user sees (profile name and account first name)."""
        import os
        try:
            with open(os.path.expanduser("~/Library/Application Support/Google/Chrome/Local State"), encoding="utf-8") as f:
                cache = json.load(f).get("profile", {}).get("info_cache", {})
        except Exception:
            return []
        return [{"dir": k, "name": str(v.get("name", "")), "person": str(v.get("gaia_given_name", "") or v.get("gaia_name", ""))}
                for k, v in cache.items()]

    def _find_profile(self, wanted: str) -> tuple[dict[str, str] | None, list[str]]:
        w = wanted.strip().lower()
        profs = self.chrome_profiles()
        names = [p["name"] for p in profs]
        for key in ("name", "person", "dir"):
            hits = [p for p in profs if p[key].strip().lower() == w]
            if len(hits) == 1:
                return hits[0], names
        hits = [p for p in profs if w and (w in p["name"].lower() or w in p["person"].lower())]
        if len(hits) == 1:
            return hits[0], names
        # how people say it: a full name for a profile saved by first name ("דניאל כהן" → "דניאל"), or a word
        # heard without its vowel letters ("דנאל" → "דניאל"). Only a single clear winner counts.
        import difflib

        def norm(t: str) -> str:
            t = t.strip().lower()
            return re.sub(r"(?<=.)[יוא](?=.)", "", t) if re.search(r"[\u0590-\u05FF]", t) else t

        words = [norm(x) for x in re.findall(r"[\w\u0590-\u05FF.]+", w)]
        scored: list[tuple[float, dict[str, str]]] = []
        for p in profs:
            best = 0.0
            for field in (p["name"], p["person"]):
                f = norm(field)
                if not f:
                    continue
                for x in words + [norm(w)]:
                    best = max(best, 1.0 if x == f else difflib.SequenceMatcher(None, x, f).ratio())
            scored.append((best, p))
        scored.sort(key=lambda t: -t[0])
        if scored and scored[0][0] >= 0.8 and (len(scored) == 1 or scored[1][0] < scored[0][0] - 0.1):
            return scored[0][1], names
        return None, names

    def open_url(self, url: str, new_tab: bool = True, browser: str | None = None, profile: str | None = None) -> dict[str, Any]:
        b = self._browser(browser)
        if not url.startswith(("http://", "https://", "file://", "about:")):
            url = "https://" + url
        if profile:  # a specific Chrome profile: Chrome opens it (or focuses it) and loads the URL there
            prof, names = self._find_profile(profile)
            if not prof:
                return {"ok": False, "error": f"לא מצאתי פרופיל כרום אחד בשם '{profile}'. הפרופילים: {', '.join(names)}"}
            try:
                subprocess.run(["open", "-na", "Google Chrome", "--args", f"--profile-directory={prof['dir']}", url],
                               capture_output=True, text=True, timeout=10, check=True)
            except Exception as e:
                return {"ok": False, "error": f"פתיחת הפרופיל נכשלה: {e}"}
            return {"ok": True, "stdout": f"נפתח {url} בפרופיל הכרום '{prof['name']}'"}
        u = _as_str(url)
        if b == "Google Chrome":
            if new_tab:
                script = f'''
                tell application "Google Chrome"
                    activate
                    if (count of windows) = 0 then
                        make new window
                        set URL of active tab of front window to "{u}"
                    else
                        tell front window to make new tab with properties {{URL:"{u}"}}
                    end if
                end tell
                '''
            else:
                script = f'''
                tell application "Google Chrome"
                    activate
                    if (count of windows) = 0 then make new window
                    set URL of active tab of front window to "{u}"
                end tell
                '''
        else:
            if new_tab:
                script = f'''
                tell application "Safari"
                    activate
                    if (count of windows) = 0 then
                        make new document with properties {{URL:"{u}"}}
                    else
                        tell front window
                            set current tab to (make new tab with properties {{URL:"{u}"}})
                        end tell
                    end if
                end tell
                '''
            else:
                script = f'''
                tell application "Safari"
                    activate
                    if (count of windows) = 0 then
                        make new document with properties {{URL:"{u}"}}
                    else
                        set URL of current tab of front window to "{u}"
                    end if
                end tell
                '''
        ok, out, err = _run_osascript(script)
        return {"ok": ok, "url": url, "browser": b, "stdout": out or f"נפתח {url} ב-{b}", "error": err if not ok else ""}

    def search_web(self, query: str, engine: str = "google", browser: str | None = None) -> dict[str, Any]:
        q = urllib.parse.quote_plus(query)
        urls = {
            "google": f"https://www.google.com/search?q={q}",
            "youtube": f"https://www.youtube.com/results?search_query={q}",
            "github": f"https://github.com/search?q={q}",
            "wikipedia": f"https://he.wikipedia.org/w/index.php?search={q}",
        }
        url = urls.get(engine.lower(), urls["google"])
        return self.open_url(url, new_tab=True, browser=browser)

    def get_active_tab(self, browser: str | None = None) -> dict[str, Any]:
        b = self._browser(browser)
        if b == "Google Chrome":
            script = '''
            tell application "System Events"
                if not (exists process "Google Chrome") then return "NOT_RUNNING"
            end tell
            tell application "Google Chrome"
                if (count of windows) = 0 then return "NO_WINDOWS"
                set t to active tab of front window
                return (title of t) & "|||" & (URL of t)
            end tell
            '''
        else:
            script = '''
            tell application "System Events"
                if not (exists process "Safari") then return "NOT_RUNNING"
            end tell
            tell application "Safari"
                if (count of windows) = 0 then return "NO_WINDOWS"
                set t to current tab of front window
                return (name of t) & "|||" & (URL of t)
            end tell
            '''
        ok, out, err = _run_osascript(script, timeout=5)
        if not ok:
            return {"ok": False, "error": err, "browser": b}
        if out in ("NOT_RUNNING", "NO_WINDOWS", ""):
            return {"ok": True, "running": out != "NOT_RUNNING", "title": "", "url": "", "browser": b}
        parts = out.split("|||", 1)
        return {
            "ok": True,
            "running": True,
            "title": parts[0].strip(),
            "url": parts[1].strip() if len(parts) > 1 else "",
            "browser": b,
        }

    def list_tabs(self, browser: str | None = None) -> dict[str, Any]:
        b = self._browser(browser)
        if b == "Google Chrome":
            script = '''
            tell application "System Events"
                if not (exists process "Google Chrome") then return ""
            end tell
            tell application "Google Chrome"
                set out to ""
                set wIdx to 0
                repeat with w in windows
                    set wIdx to wIdx + 1
                    set tIdx to 0
                    repeat with t in tabs of w
                        set tIdx to tIdx + 1
                        set out to out & wIdx & ":" & tIdx & "|||" & (title of t) & "|||" & (URL of t) & linefeed
                    end repeat
                end repeat
                return out
            end tell
            '''
        else:
            script = '''
            tell application "System Events"
                if not (exists process "Safari") then return ""
            end tell
            tell application "Safari"
                set out to ""
                set wIdx to 0
                repeat with w in windows
                    set wIdx to wIdx + 1
                    set tIdx to 0
                    repeat with t in tabs of w
                        set tIdx to tIdx + 1
                        set out to out & wIdx & ":" & tIdx & "|||" & (name of t) & "|||" & (URL of t) & linefeed
                    end repeat
                end repeat
                return out
            end tell
            '''
        ok, out, err = _run_osascript(script, timeout=6)
        if not ok:
            return {"ok": False, "tabs": [], "error": err}
        tabs = []
        for line in out.splitlines():
            parts = line.split("|||")
            if len(parts) >= 3:
                w_t = parts[0].split(":")
                tabs.append({
                    "window": int(w_t[0]),
                    "index": int(w_t[1]),
                    "title": parts[1],
                    "url": parts[2],
                })
        return {"ok": True, "browser": b, "tabs": tabs}

    def switch_tab(self, query: str = "", index: int | None = None, browser: str | None = None) -> dict[str, Any]:
        b = self._browser(browser)
        tabs_res = self.list_tabs(b)
        if not tabs_res.get("ok"):
            return tabs_res
        tabs = tabs_res.get("tabs", [])
        target = None
        if index is not None:
            for t in tabs:
                if t["window"] == 1 and t["index"] == index:
                    target = t
                    break
        elif query:
            q = query.lower()
            for t in tabs:
                if q in t["title"].lower() or q in t["url"].lower():
                    target = t
                    break
        if not target:
            return {"ok": False, "error": f"לא נמצאה לשונית תואמת ({query or index})"}

        w_idx, t_idx = target["window"], target["index"]
        if b == "Google Chrome":
            script = f'''
            tell application "Google Chrome"
                activate
                set active tab index of window {w_idx} to {t_idx}
                set index of window {w_idx} to 1
            end tell
            '''
        else:
            script = f'''
            tell application "Safari"
                activate
                set current tab of window {w_idx} to tab {t_idx} of window {w_idx}
                set index of window {w_idx} to 1
            end tell
            '''
        ok, _, err = _run_osascript(script)
        return {"ok": ok, "tab": target, "error": err if not ok else ""}

    def close_active_tab(self, browser: str | None = None) -> dict[str, Any]:
        b = self._browser(browser)
        if b == "Google Chrome":
            script = 'tell application "Google Chrome" to close active tab of front window'
        else:
            script = 'tell application "Safari" to close current tab of front window'
        ok, _, err = _run_osascript(script)
        return {"ok": ok, "stdout": "נסגרה הלשונית הפעילה" if ok else "", "error": err if not ok else ""}

    def navigate(self, action: str, browser: str | None = None) -> dict[str, Any]:
        """action: back | forward | reload"""
        b = self._browser(browser)
        act = action.lower().strip()
        if b == "Google Chrome":
            if act == "back":
                script = 'tell application "Google Chrome" to go back active tab of front window'
            elif act == "forward":
                script = 'tell application "Google Chrome" to go forward active tab of front window'
            else:
                script = 'tell application "Google Chrome" to reload active tab of front window'
        else:
            js = {"back": "history.back()", "forward": "history.forward()", "reload": "location.reload()"}.get(act, "location.reload()")
            return self.execute_js(js, browser=b)
        ok, _, err = _run_osascript(script)
        return {"ok": ok, "action": act, "error": err if not ok else ""}

    def execute_js(self, js_code: str, browser: str | None = None) -> dict[str, Any]:
        """Run JavaScript in the active tab. Note: Chrome requires View -> Developer -> Allow JavaScript from Apple Events."""
        b = self._browser(browser)
        js_escaped = _as_str(js_code)
        if b == "Google Chrome":
            script = f'''
            tell application "Google Chrome"
                execute active tab of front window javascript "{js_escaped}"
            end tell
            '''
        else:
            script = f'''
            tell application "Safari"
                do JavaScript "{js_escaped}" in current tab of front window
            end tell
            '''
        ok, out, err = _run_osascript(script, timeout=10)
        if not ok and "Allow JavaScript from Apple Events" in err:
            return {
                "ok": False,
                "needs_js_permission": True,
                "error": (
                    "כרום חוסם הרצת JavaScript מ-Apple Events. "
                    "כדי לאפשר: בכרום לחץ על View → Developer → Allow JavaScript from Apple Events. "
                    "לחלופין ניתן להשתמש ב-gui_inspect / vision_click."
                ),
            }
        return {"ok": ok, "result": out, "error": err if not ok else ""}

    def get_page_elements(self, browser: str | None = None) -> dict[str, Any]:
        """Extract visible interactive elements (links, buttons, inputs) and readable text from current tab."""
        js = (
            "(function(){"
            "var els=[];"
            "var nodes=document.querySelectorAll('a,button,input,textarea,select,[role=button],[role=link],[role=textbox]');"
            "for(var i=0;i<nodes.length && els.length<60;i++){"
            "  var el=nodes[i];"
            "  var r=el.getBoundingClientRect();"
            "  if(r.width<2||r.height<2||r.bottom<0||r.top>window.innerHeight) continue;"
            "  var txt=(el.innerText||el.value||el.placeholder||el.getAttribute('aria-label')||el.title||'').trim().slice(0,80);"
            "  if(!txt && el.tagName!=='INPUT' && el.tagName!=='TEXTAREA') continue;"
            "  els.push({i:els.length,tag:el.tagName.toLowerCase(),type:el.type||'',text:txt,id:el.id||'',name:el.name||''});"
            "}"
            "return JSON.stringify({title:document.title,url:location.href,elements:els,snippet:(document.body.innerText||'').slice(0,1200)});"
            "})()"
        )
        res = self.execute_js(js, browser=browser)
        if not res.get("ok"):
            return res
        try:
            data = json.loads(res["result"])
            return {"ok": True, **data}
        except Exception:
            return {"ok": True, "raw": res.get("result", "")}

    def click_element(self, text_or_selector: str, browser: str | None = None) -> dict[str, Any]:
        """Click an element on the active webpage by CSS selector or visible text."""
        q = json.dumps(text_or_selector)
        js = (
            f"(function(q){{"
            "var el=null;"
            "try{el=document.querySelector(q);}catch(e){}"
            "if(!el){"
            "  var ql=q.toLowerCase();"
            "  var nodes=document.querySelectorAll('a,button,input[type=submit],[role=button],[role=link],span,div');"
            "  for(var i=0;i<nodes.length;i++){"
            "    var n=nodes[i];"
            "    var t=(n.innerText||n.value||n.getAttribute('aria-label')||'').trim().toLowerCase();"
            "    if(t && (t===ql || t.includes(ql))){"
            "      var r=n.getBoundingClientRect();"
            "      if(r.width>2 && r.height>2){el=n; break;}"
            "    }"
            "  }"
            "}"
            "if(!el) return 'NOT_FOUND';"
            "el.scrollIntoView({block:'center'});"
            "el.click();"
            "return 'CLICKED:'+(el.innerText||el.value||el.tagName).slice(0,60);"
            f"}})({q})"
        )
        res = self.execute_js(js, browser=browser)
        if not res.get("ok"):
            return res
        if res.get("result") == "NOT_FOUND":
            return {"ok": False, "error": f"לא נמצא אלמנט בדף בשם/סלקטור: {text_or_selector}"}
        return {"ok": True, "result": res.get("result", "")}

    def fill_input(self, selector_or_label: str, value: str, submit: bool = False, browser: str | None = None) -> dict[str, Any]:
        """Fill an input/textarea on the active webpage."""
        q = json.dumps(selector_or_label)
        v = json.dumps(value)
        sub = "true" if submit else "false"
        js = (
            f"(function(q,v,sub){{"
            "var el=null;"
            "try{el=document.querySelector(q);}catch(e){}"
            "if(!el){"
            "  var ql=q.toLowerCase();"
            "  var nodes=document.querySelectorAll('input,textarea,[contenteditable=true]');"
            "  for(var i=0;i<nodes.length;i++){"
            "    var n=nodes[i];"
            "    var h=((n.placeholder||'')+' '+(n.getAttribute('aria-label')||'')+' '+(n.name||'')+' '+(n.id||'')).toLowerCase();"
            "    if(h.includes(ql)){el=n; break;}"
            "  }"
            "}"
            "if(!el) return 'NOT_FOUND';"
            "el.focus();"
            "if(el.isContentEditable){el.innerText=v;}else{el.value=v;}"
            "el.dispatchEvent(new Event('input',{bubbles:true}));"
            "el.dispatchEvent(new Event('change',{bubbles:true}));"
            "if(sub){"
            "  if(el.form){el.form.submit();}"
            "  else{el.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',keyCode:13,bubbles:true}));}"
            "}"
            "return 'FILLED';"
            f"}})({q},{v},{sub})"
        )
        res = self.execute_js(js, browser=browser)
        if not res.get("ok"):
            return res
        if res.get("result") == "NOT_FOUND":
            return {"ok": False, "error": f"לא נמצא שדה קלט תואם: {selector_or_label}"}
        return {"ok": True, "result": f"מולא שדה '{selector_or_label}'"}
