"""Privacy filter: what leaves the Mac for the model is scrubbed first.

Tool results (files, web pages, terminal output, clipboard, screen element labels) pass through `scrub()` before
they are sent to any model. Screenshots are withheld entirely while a password field or a password manager is on
screen. The user's own words are not touched — if they dictate something to type, that's their choice.
"""

from __future__ import annotations

import re
from typing import Any

MASK = "[מוסתר]"

# Known credential formats (API keys, tokens, private keys).
_TOKEN_PATTERNS = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
    r"\bsk-(?:or-|ant-|proj-)?[A-Za-z0-9_-]{20,}",
    r"\bAIza[0-9A-Za-z_-]{30,}",
    r"\bAQ\.[A-Za-z0-9_-]{30,}",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}",
    r"\bgithub_pat_[A-Za-z0-9_]{30,}",
    r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",   # JWT
    r"\b(?:bot)?\d{8,10}:[A-Za-z0-9_-]{35}\b",                           # Telegram bot token
]
_TOKEN_RE = re.compile("|".join(_TOKEN_PATTERNS))

# "password: xxx", "API_KEY=xxx", "סיסמה - xxx", "token": "xxx"
_KV_RE = re.compile(
    r"((?:password|passwd|passcode|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|auth|cvv|cvc|pin|otp|"
    r"סיסמה|סיסמא|סיסמת|קוד אימות|קוד סודי|קוד חד[- ]פעמי|מפתח)[\w\"' -]{0,20}?[\"']?\s*[:=：-]\s*[\"']?)([^\s\"',;]{3,})",
    re.I,
)
# Card-like numbers: 13–19 digits, optionally grouped by spaces/dashes, Luhn-valid.
_CARD_RE = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,7}(?:[ ]?[A-Z0-9]{1,3})?\b")

SENSITIVE_APPS = ("1password", "bitwarden", "keychain access", "גישה לצרור המפתחות", "passwords", "סיסמאות", "lastpass",
                  "dashlane", "keepass", "enpass", "nordpass", "authy", "authenticator")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def scrub(text: str) -> str:
    if not text:
        return text
    out = _TOKEN_RE.sub(MASK, text)
    out = _KV_RE.sub(lambda m: m.group(1) + MASK, out)

    def card(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return MASK if 13 <= len(digits) <= 19 and _luhn(digits) else m.group(0)

    out = _CARD_RE.sub(card, out)
    out = _IBAN_RE.sub(MASK, out)
    return out


def scrub_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return scrub(obj)
    if isinstance(obj, dict):
        return {k: scrub_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub_obj(v) for v in obj]
    return obj


def screenshot_blocked(app: str, elements: list[dict[str, Any]]) -> str:
    """Return a reason (Hebrew) when the screen must not be sent to the model, else ''."""
    a = (app or "").lower()
    if any(s in a for s in SENSITIVE_APPS):
        return f"מנהל סיסמאות פתוח ({app})"
    for e in elements or []:
        role = str(e.get("role", ""))
        label = str(e.get("label", "")).lower()
        if "SecureTextField" in role or re.search(r"password|סיסמ|passcode|cvv|cvc|קוד אבטחה", label):
            return "יש שדה סיסמה על המסך"
    return ""
