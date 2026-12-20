#!/bin/zsh
# Miri — voice assistant in the menu bar.
#   ./start.sh            run Miri (menu bar + voice)
#   ./start.sh cli        text/voice in the terminal
#   ./start.sh install    start Miri automatically at login
#   ./start.sh uninstall  stop starting at login
#   ./start.sh lab        voice lab: record test sentences
#   ./start.sh test       replay the recordings through Miri (args pass through, e.g. --stt-only)
#   ./start.sh setup      install dependencies (scripts/install.sh)
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
PLIST="$HOME/Library/LaunchAgents/com.miri.assistant.plist"
# Python: $MIRI_PYTHON, else the venv made by scripts/install.sh, else python3 on the PATH
if [ -n "$MIRI_PYTHON" ]; then PY="$MIRI_PYTHON"
elif [ -x "$HOME/.miri-venv/bin/python" ]; then PY="$HOME/.miri-venv/bin/python"
elif [ -x "$DIR/.venv/bin/python" ]; then PY="$DIR/.venv/bin/python"
else PY="$(command -v python3)"; fi

# Load user zshrc exports if OPENROUTER_API_KEY isn't already set
if [ -z "$OPENROUTER_API_KEY" ] && [ -f "$HOME/.zshrc" ]; then
  source "$HOME/.zshrc" >/dev/null 2>&1 || true
fi

case "$1" in
  lab)
    exec "$PY" "$DIR/tests/voicelab/lab.py" ;;
  test)
    shift; exec "$PY" "$DIR/tests/voicelab/run.py" "$@" ;;
  setup)
    shift; exec /bin/bash "$DIR/scripts/install.sh" "$@" ;;
  cli)
    exec "$PY" "$DIR/cli.py" ;;
  install)
    mkdir -p "$HOME/Library/LaunchAgents" "$HOME/.miri"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.miri.assistant</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$DIR/miri_app.py</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$HOME/.miri/miri.log</string>
  <key>StandardErrorPath</key><string>$HOME/.miri/miri.log</string>
</dict></plist>
EOF
    launchctl unload "$PLIST" 2>/dev/null || true
    launchctl load "$PLIST"
    echo "✦ מירי תעלה אוטומטית בכל התחברות (ועכשיו). לוג: ~/.miri/miri.log"
    echo "  שים לב: ייתכן ש-macOS יבקש שוב הרשאות Accessibility / Microphone עבור python3." ;;
  uninstall)
    launchctl unload "$PLIST" 2>/dev/null || true
    rm -f "$PLIST"
    echo "מירי לא תעלה יותר אוטומטית." ;;
  *)
    exec "$PY" "$DIR/miri_app.py" ;;
esac
