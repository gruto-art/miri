#!/bin/bash
# Build dist/Miri.app — a light app bundle around Miri's Python source (no py2app: pyobjc + mlx bundle badly).
#
#   ./scripts/build_app.sh            build dist/Miri.app (ad-hoc signed)
#   MIRI_SIGN="Developer ID Application: …" ./scripts/build_app.sh   sign with your own identity
#   MIRI_SIGN=none ./scripts/build_app.sh                            don't sign
#
# The bundle carries the source in Contents/Resources/app, not a Python. At launch it copies that source to
# ~/Library/Application Support/Miri/app (so the signed bundle is never written to) and runs it with the venv
# made by scripts/install.sh (~/.miri-venv). If there is no venv yet, it offers to run the installer.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(python3 -c 'exec(open("core/version.py").read()); print(__version__)')"
APP="dist/Miri.app"
C="$APP/Contents"

rm -rf "$APP"
mkdir -p "$C/MacOS" "$C/Resources/app"

# ---- source, without caches, tests, local data or secrets
rsync -a \
  --exclude '__pycache__' --exclude '*.pyc' --exclude '.tmp' --exclude 'tests' --exclude 'dist' --exclude 'build' \
  --exclude '.venv' --exclude 'venv' --exclude '.git' --exclude '.env*' --exclude '*.log' --exclude '.DS_Store' \
  --exclude '*.dmg' --exclude '*.egg-info' \
  ./ "$C/Resources/app/"
echo "$VERSION" > "$C/Resources/app/.bundle-version"

# ---- icon: Miri's glass eyes, rendered from core/eyes.py (falls back to web/icon.png)
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
src="$work/icon.png"
if ! python3 scripts/make_icon.py "$src" 512 >/dev/null 2>&1; then cp web/icon.png "$src"; fi
set_dir="$work/Miri.iconset"; mkdir -p "$set_dir"
for s in 16 32 128 256 512; do
  sips -z $s $s "$src" --out "$set_dir/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2)); sips -z $d $d "$src" --out "$set_dir/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$set_dir" -o "$C/Resources/Miri.icns"

# ---- Info.plist
cat > "$C/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Miri</string>
  <key>CFBundleDisplayName</key><string>Miri</string>
  <key>CFBundleIdentifier</key><string>com.miri.assistant</string>
  <key>CFBundleExecutable</key><string>Miri</string>
  <key>CFBundleIconFile</key><string>Miri</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleDevelopmentRegion</key><string>he</string>
  <key>CFBundleLocalizations</key><array><string>he</string><string>en</string></array>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>מירי מקשיבה כשמדברים אליה (⌥⌥ או ״היי מירי״). Miri listens when you talk to her.</string>
  <key>NSAppleEventsUsageDescription</key><string>מירי שולטת באפליקציות כשמבקשים ממנה (Finder, Safari, Music…). Miri controls apps when you ask her to.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>מירי מתמללת את מה שאומרים לה. Miri transcribes what you say to her.</string>
  <key>NSScreenCaptureUsageDescription</key><string>מירי רואה את המסך כשהיא עובדת עליו. Miri looks at the screen while she works on it.</string>
  <key>NSCalendarsUsageDescription</key><string>מירי מוסיפה וקוראת אירועים כשמבקשים. Miri reads and adds events when asked.</string>
  <key>NSRemindersUsageDescription</key><string>מירי יוצרת תזכורות כשמבקשים. Miri creates reminders when asked.</string>
  <key>NSContactsUsageDescription</key><string>מירי מוצאת אנשי קשר כשמבקשים. Miri looks up contacts when asked.</string>
</dict></plist>
EOF
printf 'APPL????' > "$C/PkgInfo"

# ---- launcher
cat > "$C/MacOS/Miri" <<'EOF'
#!/bin/bash
# Miri.app launcher: copy the bundled source out of the (signed, read-only) bundle, then run it with the venv.
HERE="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$HERE/Resources/app"
SUPPORT="$HOME/Library/Application Support/Miri"
APPDIR="$SUPPORT/app"
mkdir -p "$SUPPORT" "$HOME/.miri"
LOG="$HOME/.miri/miri.log"
if [ ! -f "$APPDIR/.bundle-version" ] || ! cmp -s "$SRC/.bundle-version" "$APPDIR/.bundle-version"; then
  rsync -a --delete --exclude '.tmp' --exclude '.venv' "$SRC/" "$APPDIR/"
fi
for p in "$MIRI_PYTHON" "$HOME/.miri-venv/bin/python" "$APPDIR/.venv/bin/python"; do
  if [ -n "$p" ] && [ -x "$p" ]; then PY="$p"; break; fi
done
if [ -z "${PY:-}" ]; then
  answer=$(/usr/bin/osascript -e 'button returned of (display dialog "מירי צריכה לסיים התקנה (חבילות Python, בלי מודלים גדולים).\nMiri needs to finish installing its Python packages." buttons {"Later", "Install"} default button "Install" with title "Miri")' 2>/dev/null)
  if [ "$answer" = "Install" ]; then
    CMD="$SUPPORT/install-miri.command"
    printf '#!/bin/bash\n"%s/scripts/install.sh"\n' "$APPDIR" > "$CMD"; chmod +x "$CMD"
    /usr/bin/open -a Terminal "$CMD"
  fi
  exit 0
fi
cd "$APPDIR"
export MIRI_APP_BUNDLE="$HERE/.."
exec "$PY" "$APPDIR/miri_app.py" >>"$LOG" 2>&1
EOF
chmod +x "$C/MacOS/Miri" "$C/Resources/app/start.sh" "$C/Resources/app/scripts/"*.sh

# ---- sign (ad-hoc by default)
SIGN="${MIRI_SIGN:--}"
if [ "$SIGN" != none ]; then
  codesign --force --deep --sign "$SIGN" "$APP"
  codesign --verify --deep --strict "$APP" && echo "signed: $SIGN"
fi
plutil -lint "$C/Info.plist" >/dev/null
echo "Ready: $APP ($VERSION, $(du -sh "$APP" | cut -f1))"
