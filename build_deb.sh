#!/bin/bash
# build_deb.sh - packages URC as a .deb for the CardputerZero APPLaunch launcher
# usage: ./build_deb.sh              (no extra sound file)
#        WITH_MSN=1 ./build_deb.sh   (adds ./msn_notify.wav - personal use only, never publish)
set -e
SRC="$(cd "$(dirname "$0")" && pwd)"
VERSION="$(grep -m1 '^VERSION' "$SRC/urc.py" | cut -d'"' -f2)"
PKG="urc"
OUT="$SRC/dist"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
chmod 755 "$STAGE"

APP="$STAGE/usr/share/APPLaunch"
mkdir -p "$STAGE/DEBIAN" "$APP/bin" "$APP/applications" "$APP/share/images" "$APP/share/urc"

install -m 644 "$SRC/urc.py" "$APP/share/urc/urc.py"
if [ "$WITH_MSN" = "1" ] && [ -f "$SRC/msn_notify.wav" ]; then
    install -m 644 "$SRC/msn_notify.wav" "$APP/share/urc/msn_notify.wav"
    echo "(a incluir msn_notify.wav - não publiques este pacote)"
fi

cat > "$APP/bin/urc" <<'WRAP'
#!/bin/sh
exec /usr/bin/python3 /usr/share/APPLaunch/share/urc/urc.py "$@"
WRAP
chmod 755 "$APP/bin/urc"

cat > "$APP/applications/urc.desktop" <<'DESK'
[Desktop Entry]
Name=URC
Exec=/usr/share/APPLaunch/bin/urc
Terminal=false
Icon=share/images/urc.png
Type=Application
DESK
chmod 644 "$APP/applications/urc.desktop"

ICON="$APP/share/images/urc.png"
if [ -f "$SRC/urc_logo.png" ]; then
    # logo do projeto, redimensionado para o tamanho dos ícones do launcher
    python3 - "$SRC/urc_logo.png" "$ICON" <<'PY'
import sys, os
from PIL import Image
size = (128, 128)
ref = "/usr/share/APPLaunch/share/images/ir-chat.png"
if os.path.exists(ref):
    size = Image.open(ref).size
Image.open(sys.argv[1]).convert("RGBA").resize(size, Image.LANCZOS).save(sys.argv[2])
print("icone %dx%d a partir de urc_logo.png" % size)
PY
elif [ -f "$SRC/urc.png" ]; then
    install -m 644 "$SRC/urc.png" "$ICON"
else
    python3 - "$ICON" <<'PY'
import sys
from PIL import Image, ImageDraw, ImageFont
w, h = Image.open("/usr/share/APPLaunch/share/images/ir-chat.png").size
img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([0, 0, w - 1, h - 1], radius=max(4, w // 6), fill=(20, 60, 130, 255))
f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", max(8, w // 3))
bb = d.textbbox((0, 0), "URC", font=f)
d.text(((w - (bb[2] - bb[0])) // 2 - bb[0], (h - (bb[3] - bb[1])) // 2 - bb[1]), "URC", font=f, fill=(255, 255, 255, 255))
img.save(sys.argv[1])
PY
fi
chmod 644 "$ICON"

SIZE="$(du -sk "$STAGE/usr" | cut -f1)"
cat > "$STAGE/DEBIAN/control" <<CTRL
Package: $PKG
Version: $VERSION
Section: net
Priority: optional
Architecture: arm64
Maintainer: rwr0N1N <rwr0n1n@users.noreply.github.com>
Installed-Size: $SIZE
Depends: python3
Recommends: python3-pygame, python3-evdev, python3-requests
Description: URC - Universal Relay Chat for the M5Stack CardputerZero
 Chat client (rooms, private messages, notifications) for the 320x170
 screen and keyboard of the CardputerZero. User data lives in ~/.config/urc.
CTRL

mkdir -p "$OUT"
DEB="$OUT/${PKG}_${VERSION}_arm64.deb"
dpkg-deb --root-owner-group --build "$STAGE" "$DEB" >/dev/null
echo "pacote: $DEB"
dpkg-deb -c "$DEB" | awk '{print "  " $1, $6}'
