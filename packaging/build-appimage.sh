#!/usr/bin/env bash
# Builds dist/DVD_Ripper-x86_64.AppImage.
#
# The AppImage contains its own Python and Qt. MakeMKV, eject and mpv are taken
# from the system. Building needs uv, curl, ar, objdump and xz.
set -euo pipefail
cd "$(dirname "$0")/.."

python_version=3.14
max_glibc=2.34 # what PySide6 needs anyway: Ubuntu 22.04, Debian 12 or newer
# Small libraries that Qt needs on X11, but that many systems do not have. They
# come from Debian 12, because those of a newer system need a newer glibc.
debian=https://snapshot.debian.org/archive/debian/20260101T000000Z/pool/main
xcb_packages=(
  "libx/libxcb/libxcb-render0_1.15-1_amd64.deb 29c32cc76be9393f409378be79a0f534b9f07dea06ae52fa80a7f27e298de239"
  "libx/libxcb/libxcb-shape0_1.15-1_amd64.deb e0d0e31db4d72e2f7246d40edc6bd75e0249ae3138839e60a268db7da40a6ae2"
  "x/xcb-util/libxcb-util1_0.4.0-1+b1_amd64.deb 4c48af51fb2ac1be0490067e7450aeda27bf6c6c395165de02199eee4835336f"
  "x/xcb-util-cursor/libxcb-cursor0_0.1.4-1_amd64.deb a4b3c32dc008275ffcacccc1c77c030f01aad38e232e05d5ad116b76656c607c"
  "x/xcb-util-image/libxcb-image0_0.4.0-2_amd64.deb a475522faef7672ca065fdcd2594bc755bfcc4d819909f9d944e8c002b4460d1"
  "x/xcb-util-keysyms/libxcb-keysyms1_0.4.0-1+b2_amd64.deb aed1436db9a3e63b10d00c4ed16248b5c82b5dd2963a83a761f406af65eb4b49"
  "x/xcb-util-renderutil/libxcb-render-util0_0.3.9-1+b1_amd64.deb be4b38a63e65c84e2f1322f044d05a9baa677e0f3dc68b742a0a109a3ff40ae9"
  "x/xcb-util-wm/libxcb-icccm4_0.4.1-1.1_amd64.deb f323194cb04cd4e5ae064fafec39db6dcf8a431cbd65a0bc53fa6c359862d8ff"
)

tool_url=https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
tool_sha256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
runtime_url=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
runtime_sha256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
app=$work/AppDir
mkdir "$app"

fetch() { # url sha256 target
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum --check --quiet
}
fetch "$tool_url" "$tool_sha256" "$work/appimagetool"
fetch "$runtime_url" "$runtime_sha256" "$work/runtime"
chmod +x "$work/appimagetool"

# A relocatable Python with the locked dependencies and the wheel
uv python install --quiet --no-bin --install-dir "$work/python" "$python_version"
mv "$work"/python/cpython-"$python_version".*/ "$app/python"
python=$app/python/bin/python3
uv export --quiet --locked --no-dev --no-emit-project --output-file "$work/requirements.txt"
install=(uv pip install --quiet --python "$python" --break-system-packages --link-mode copy)
"${install[@]}" --require-hashes --requirement "$work/requirements.txt"
uv build --quiet --wheel --out-dir "$work/wheel"
"${install[@]}" --no-deps "$work"/wheel/*.whl

# Leave out what the app never loads: QML, developer tools, Tk, headers
site=$app/python/lib/python$python_version/site-packages
qt=$site/PySide6
rm -rf "$qt"/Qt/{qml,translations,metatypes,libexec} "$qt"/{include,typesystems,scripts,glue,doc}
rm -f "$qt"/*.pyi "$qt"/{assistant,balsam,balsamui,designer,linguist,lrelease,lupdate,qmlformat,qmllint,qmlls,svgtoqml}
rm -f "$qt"/Qt{Designer,Help,Labs,Qml,Quick,Sql,Test,UiTools}*.so "$qt"/libpyside6qml*
rm -f "$qt"/Qt/lib/libQt6{Designer,Help,Labs,Lottie,Qml,Quick,Sql,Test,UiTools,WaylandCompositor,WaylandEglCompositor}*
rm -rf "$qt"/Qt/plugins/{designer,egldeviceintegrations,qmllint,qmlls,qmltooling,sqldrivers,vectorimageformats,wayland-graphics-integration-server}
rm -f "$qt"/Qt/plugins/{imageformats/libqpdf,platforminputcontexts/libqtvirtualkeyboardplugin}.so
rm -f "$qt"/Qt/plugins/platforms/libq{eglfs,linuxfb,minimalegl,vkkhrdisplay,vnc}.so "$qt"/Qt/lib/libQt6Egl*
rm -rf "$app"/python/{include,share} "$app"/python/lib/{tcl,tk,itcl,thread,pkgconfig}*
rm -rf "$app"/python/lib/python"$python_version"/{ensurepip,idlelib,tkinter,turtledemo,test,config-*}
rm -f "$app"/python/lib/lib{tcl,tk}*

mkdir "$work/xcb"
for package in "${xcb_packages[@]}"; do
  read -r path sha256 <<<"$package"
  fetch "$debian/$path" "$sha256" "$work/package.deb"
  ar p "$work/package.deb" data.tar.xz | tar -xJ -C "$work/xcb"
done
for lib in "$work"/xcb/usr/lib/x86_64-linux-gnu/*.so.?; do
  target=$qt/Qt/lib/$(basename "$lib")
  install -m 755 "$lib" "$target"
  # shellcheck disable=SC2016 # $ORIGIN is for the loader: look next to this file
  uvx --quiet patchelf@0.17.2.4 --set-rpath '$ORIGIN' "$target"
done

cp -R "$work/xcb/usr/share/doc" "$app/licenses"

# Fail here instead of on the computers of users
binaries=$(find "$app" -type f \( -name '*.so' -o -name '*.so.*' \))
# (ldd would also accept Qt libraries installed on this computer)
for lib in $(xargs objdump -p <<<"$binaries" 2>/dev/null | awk '/NEEDED +libQt6/ {print $2}' | sort -u); do
  [ -e "$qt/Qt/lib/$lib" ] || { echo "Removed too much: $lib is still needed" >&2; exit 1; }
done
glibc=$(xargs objdump -T <<<"$binaries" 2>/dev/null | grep -oE 'GLIBC_[0-9.]+' | cut -d_ -f2 | sort -Vu | tail -1)
if [ "$(printf '%s\n' "$glibc" "$max_glibc" | sort -V | tail -1)" != "$max_glibc" ]; then
  echo "Needs glibc $glibc, but only $max_glibc is allowed" >&2
  exit 1
fi

# Desktop integration, shared with "dvd-ripper --install-menu-entry"
"$python" -I - "$app" <<'PY'
import shutil
import sys
from pathlib import Path

from dvd_ripper.desktop import ENTRY, ICON

app = Path(sys.argv[1])
(app / "dvd-ripper.desktop").write_text(ENTRY.format(command="dvd-ripper"), encoding="utf-8")
shutil.copyfile(ICON, app / "dvd-ripper.svg")
PY
ln -s dvd-ripper.svg "$app/.DirIcon"
cat > "$app/AppRun" <<'SH'
#!/bin/sh
# -I ignores Python settings and packages of the user
exec "$APPDIR/python/bin/python3" -I -m dvd_ripper.main "$@"
SH
chmod +x "$app/AppRun"

mkdir -p dist
target=dist/DVD_Ripper-x86_64.AppImage
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$work/appimagetool" \
  --no-appstream --runtime-file "$work/runtime" "$app" "$target"
echo "Built $target ($(du -h "$target" | cut -f1))"
