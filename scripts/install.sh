#!/bin/bash
# Miri installer — one command for a new Mac:
#
#   ./scripts/install.sh              install (asks before each optional part) and start Miri
#   ./scripts/install.sh --dry-run    show what would happen, change nothing
#   ./scripts/install.sh --yes        say yes to the optional Python parts (never to big model downloads)
#   ./scripts/install.sh --no-launch  install only
#   ./scripts/install.sh --local-venv use ./.venv inside the source folder instead of ~/.miri-venv
#
# Safe to run again: an existing venv is reused and pip only adds what is missing.
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV="${MIRI_VENV:-$HOME/.miri-venv}"
DRY=0; YES=0; LAUNCH=1
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --yes|-y) YES=1 ;;
    --no-launch) LAUNCH=0 ;;
    --local-venv) VENV="$DIR/.venv" ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Unknown option: $a"; exit 2 ;;
  esac
done

say()  { printf '\033[1;35m✦\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m✗\033[0m %s\n' "$*"; exit 1; }
run()  { if [ "$DRY" = 1 ]; then echo "  [dry-run] $*"; else "$@"; fi; }
ask()  { # ask "question" default(y|n)
  local q="$1" def="${2:-n}" ans
  if [ "$YES" = 1 ] && [ "$def" = y ]; then return 0; fi
  if [ ! -t 0 ]; then [ "$def" = y ]; return; fi
  read -r -p "  $q [$( [ "$def" = y ] && echo Y/n || echo y/N )] " ans || true
  ans="${ans:-$def}"; [[ "$ans" =~ ^([Yy]|כ) ]]
}

say "מתקינה את מירי · Installing Miri  (${DIR##*/})"
[ "$DRY" = 1 ] && warn "dry-run: nothing will be changed"

# ---- 1. macOS and the kind of Mac
[ "$(uname -s)" = Darwin ] || die "Miri runs on macOS only."
MACOS="$(sw_vers -productVersion)"
ARCH="$(uname -m)"
say "macOS $MACOS · $([ "$ARCH" = arm64 ] && echo 'Apple silicon' || echo 'Intel') ($ARCH)"
[ "${MACOS%%.*}" -ge 13 ] || warn "macOS 13 or later is recommended."

# ---- 2. Python 3.11+
PY=""
for c in "${MIRI_PYTHON:-}" python3.13 python3.12 python3.11 python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  [ -n "$c" ] || continue
  p="$(command -v "$c" 2>/dev/null)" || continue
  if "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  die "Python 3.11 or newer is needed. Install it from https://www.python.org/downloads/macos/ or: brew install python@3.12"
fi
say "Python: $PY ($("$PY" -c 'import platform; print(platform.python_version())'))"

# ---- 3. venv
if [ -x "$VENV/bin/python" ]; then
  say "venv קיים, משתמשת בו: $VENV"
else
  say "יוצרת venv: $VENV"
  run "$PY" -m venv "$VENV"
fi
VPY="$VENV/bin/python"

pip_install() { run "$VPY" -m pip install --disable-pip-version-check -q "$@"; }

# ---- 4. core requirements
say "מתקינה חבילות בסיס (requirements.txt)…"
pip_install --upgrade pip
pip_install -r "$DIR/requirements.txt"

# ---- 5. optional parts — each one asked
if [ "$ARCH" = arm64 ]; then
  if ask "Whisper מקומי על ה-GPU (mlx-whisper, תמלול בלי שקול יוצא מהמחשב)?" y; then
    pip_install "mlx-whisper>=0.4" "huggingface_hub>=0.23"; LOCAL_STT=1
  fi
fi
if ask "Whisper על המעבד (faster-whisper — נדרש ל״היי מירי״ ולמקי Intel)?" y; then
  pip_install "faster-whisper>=1.0"; LOCAL_STT=1
fi
if ask "זיהוי קול — מירי מגיבה רק לך (sherpa-onnx)?" n; then
  pip_install "sherpa-onnx>=1.10" "scipy>=1.11"
fi
if ask "תמלול בענן עם מפתח Gemini משלך (google-genai)?" n; then
  pip_install "google-genai>=1.0"
fi

# ---- 6. speech models are big: never downloaded without asking (and never with --yes)
if [ "${LOCAL_STT:-0}" = 1 ]; then
  YES_SAVED=$YES; YES=0
  if ask "להוריד עכשיו את מודל ה-Whisper הקטן (~250MB)? אפשר גם אחר כך מההגדרות" n; then
    if [ "$ARCH" = arm64 ]; then
      run "$VPY" -c 'from huggingface_hub import snapshot_download as d; print(d("mlx-community/whisper-small-mlx"))'
    else
      run "$VPY" -c 'from faster_whisper import WhisperModel as W; W("small", device="cpu", compute_type="int8")'
    fi
  else
    say "המודל יורד רק כשתבחרו בו בהגדרות."
  fi
  YES=$YES_SAVED
fi

# ---- 7. an agent to think with
FOUND=""
for a in claude codex grok agy gemini opencode; do
  if command -v "$a" >/dev/null 2>&1; then FOUND="$FOUND $a"; fi
done
if [ -n "$FOUND" ]; then
  say "סוכנים שנמצאו:$FOUND — בוחרים ביניהם בהגדרות של מירי."
else
  warn "לא נמצא סוכן. מירי צריכה אחד מותקן ומחובר (אחד מספיק):"
  cat <<'EOF'
    Claude Code   npm install -g @anthropic-ai/claude-code   ואז: claude   (התחברות)
    Codex         npm install -g @openai/codex                ואז: codex login
    Gemini CLI    npm install -g @google/gemini-cli           ואז: gemini
    OpenCode      curl -fsSL https://opencode.ai/install | bash
    Grok / Antigravity (agy) — לפי ההוראות של היצרן
EOF
fi

# ---- 8. launch
if [ "$LAUNCH" = 1 ]; then
  say "מפעילה את מירי… (בהפעלה הראשונה נפתח מסך הגדרה עם ההרשאות)"
  if [ "$DRY" = 1 ]; then
    echo "  [dry-run] MIRI_PYTHON=$VPY $DIR/start.sh"
  else
    mkdir -p "$HOME/.miri"
    MIRI_PYTHON="$VPY" nohup "$DIR/start.sh" >>"$HOME/.miri/miri.log" 2>&1 &
    say "מירי בשורת התפריטים (✦). לוג: ~/.miri/miri.log"
  fi
fi
say "סיום. להפעלה אוטומטית בכל התחברות: MIRI_PYTHON=$VPY $DIR/start.sh install"
