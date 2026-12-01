#!/bin/bash
# Собирает Клиппер.app. По умолчанию кладёт в /Applications.
#   packaging/mac/build_app.sh [папка_назначения]
set -e
SRC="$(cd "$(dirname "$0")/../.." && pwd)"
DEST="${1:-/Applications}"
APPDIR="$DEST/Клиппер.app"
TMP="$(mktemp -d)"

rm -rf "$APPDIR"
mkdir -p "$APPDIR/Contents/MacOS" "$APPDIR/Contents/Resources/app"

# код программы (без окружения, кэшей и тестов)
rsync -a --exclude .venv --exclude __pycache__ --exclude '*.egg-info' --exclude tests --exclude packaging \
  --exclude dist --exclude .pytest_cache --exclude ui/dev --exclude .claude "$SRC/" "$APPDIR/Contents/Resources/app/"

cp "$SRC/packaging/mac/launcher.sh" "$APPDIR/Contents/MacOS/Klipper"
chmod +x "$APPDIR/Contents/MacOS/Klipper"
cp "$SRC/packaging/mac/klipper-mcp.sh" "$APPDIR/Contents/MacOS/klipper-mcp"
chmod +x "$APPDIR/Contents/MacOS/klipper-mcp"

# иконка
ICONSET="$TMP/icon.iconset"
mkdir -p "$ICONSET"
for s in 16 32 64 128 256 512; do
  sips -z $s $s "$SRC/ui/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2))
  sips -z $d $d "$SRC/ui/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APPDIR/Contents/Resources/icon.icns"

VER="$(grep -m1 '^version' "$SRC/pyproject.toml" | cut -d'"' -f2)"
cat > "$APPDIR/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Клиппер</string>
  <key>CFBundleDisplayName</key><string>Клиппер</string>
  <key>CFBundleIdentifier</key><string>ru.klipper.mac</string>
  <key>CFBundleVersion</key><string>$VER</string>
  <key>CFBundleShortVersionString</key><string>$VER</string>
  <key>CFBundleExecutable</key><string>Klipper</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.video</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppleEventsUsageDescription</key><string>Клиппер показывает уведомления и открывает папки с клипами.</string>
</dict></plist>
PLIST

rm -rf "$TMP"
xattr -cr "$APPDIR" 2>/dev/null || true
codesign --force --deep --sign - "$APPDIR" >/dev/null 2>&1 || true
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APPDIR" >/dev/null 2>&1 || true
echo "Готово: $APPDIR"
