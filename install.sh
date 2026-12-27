#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
VENV_DIR="$APP_DIR/.venv"
SKIP_APT=0

for arg in "$@"; do
  case "$arg" in
    --no-apt) SKIP_APT=1 ;;
    -h|--help)
      echo "Usage: ./install.sh [--no-apt]"
      echo "  --no-apt   Skip apt system package installation (use if already installed)"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

echo "==> USB-Display Installer"

if [[ "${XDG_SESSION_TYPE:-}" != "wayland" ]]; then
  echo "Warning: XDG_SESSION_TYPE is '${XDG_SESSION_TYPE:-unset}'. USB-Display requires GNOME on Wayland."
fi

APT_PKGS=(
  adb
  python3-venv
  python3-gi
  gir1.2-gstreamer-1.0
  gstreamer1.0-pipewire
  gstreamer1.0-plugins-base
  gstreamer1.0-plugins-bad
  gstreamer1.0-plugins-ugly
  pipewire
  wireplumber
)

if [[ "$SKIP_APT" -eq 0 ]]; then
  if ! command -v apt-get >/dev/null 2>&1; then
    echo "Non-apt distro detected. Install: adb, python3-venv, PyGObject, PipeWire, WirePlumber, GStreamer (base/bad/ugly/pipewire), then run ./install.sh --no-apt" >&2
    exit 1
  fi
  MISSING_PKGS=()
  for pkg in "${APT_PKGS[@]}"; do
    if ! dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q "install ok installed"; then
      MISSING_PKGS+=("$pkg")
    fi
  done

  if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
    echo "Installing missing system packages via apt:"
    printf '  %s\n' "${MISSING_PKGS[@]}"
    sudo apt-get update
    sudo apt-get install -y "${MISSING_PKGS[@]}"
  else
    echo "All required Ubuntu system packages are already installed."
  fi
fi

if [[ ! -d "$VENV_DIR" ]]; then
  echo "Creating Python virtual environment at $VENV_DIR (--system-site-packages)..."
  python3 -m venv --system-site-packages "$VENV_DIR"
fi

echo "Installing Python dependencies from requirements.txt..."
"$VENV_DIR/bin/pip" install -r "$APP_DIR/requirements.txt"

chmod +x "$APP_DIR/USB-Display" "$APP_DIR/virtual_display.py"
mkdir -p "$BIN_DIR"
ln -sf "$APP_DIR/USB-Display" "$BIN_DIR/USB-Display"

echo ""
echo "Installed USB-Display -> $BIN_DIR/USB-Display"
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  echo "Note: $BIN_DIR is not in your PATH. Add this to ~/.bashrc:"
  echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
fi
echo "Plug in your Android device (USB debugging enabled) and run: USB-Display"
