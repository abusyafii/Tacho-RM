#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
APP_ID="tacho-rm"
LEGACY_APP_ID="tray-resource-monitor"
APP_NAME="Tacho RM"
BIN_DIR="${HOME}/.local/bin"
APPS_DIR="${HOME}/.local/share/applications"
AUTOSTART_DIR="${HOME}/.config/autostart"
ICON_PATH="${SCRIPT_DIR}/assets/${APP_ID}.png"
EXEC_SRC="${SCRIPT_DIR}/${APP_ID}"
EXEC_LINK="${BIN_DIR}/${APP_ID}"

usage() {
    cat <<EOF
Usage: $0 [install|uninstall|autostart|no-autostart]

  install       Install CLI symlink in ~/.local/bin and desktop launcher (default)
  uninstall     Remove CLI symlink, desktop launcher, and autostart entry
  autostart     Enable autostart on login (~/.config/autostart)
  no-autostart  Disable autostart on login
EOF
}

ensure_icon() {
    mkdir -p "${SCRIPT_DIR}/assets"
    python3 -c "
import sys
sys.path.insert(0, '${SCRIPT_DIR}')
from tray_monitor.icon_renderer import save_static_app_icon
save_static_app_icon('${ICON_PATH}', size=256)
"
}

write_desktop_file() {
    local target="$1"
    local is_autostart="$2"
    mkdir -p "$(dirname "${target}")"
    cat > "${target}" <<EOF
[Desktop Entry]
Type=Application
Name=${APP_NAME}
Comment=Real-time CPU, RAM, and Storage usage monitor in the system tray
Exec=${EXEC_LINK}
Icon=${ICON_PATH}
Terminal=false
Categories=System;Monitor;
StartupNotify=false
EOF
    if [[ "${is_autostart}" == "1" ]]; then
        cat >> "${target}" <<EOF
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Delay=3
EOF
    fi
}

cmd="${1:-install}"
case "${cmd}" in
    install)
        chmod +x "${EXEC_SRC}"
        ensure_icon
        mkdir -p "${BIN_DIR}" "${APPS_DIR}"
        rm -f "${BIN_DIR}/${LEGACY_APP_ID}" "${APPS_DIR}/${LEGACY_APP_ID}.desktop"
        ln -sf "${EXEC_SRC}" "${EXEC_LINK}"
        write_desktop_file "${APPS_DIR}/${APP_ID}.desktop" 0
        echo "Installed:"
        echo "  CLI      : ${EXEC_LINK}"
        echo "  Launcher : ${APPS_DIR}/${APP_ID}.desktop"
        echo "  Icon     : ${ICON_PATH}"
        echo ""
        echo "Run with: ${EXEC_LINK} &"
        echo "Or search for '${APP_NAME}' in your application launcher."
        ;;
    autostart)
        chmod +x "${EXEC_SRC}"
        ensure_icon
        mkdir -p "${BIN_DIR}"
        rm -f "${AUTOSTART_DIR}/${LEGACY_APP_ID}.desktop"
        ln -sf "${EXEC_SRC}" "${EXEC_LINK}"
        write_desktop_file "${AUTOSTART_DIR}/${APP_ID}.desktop" 1
        echo "Autostart enabled: ${AUTOSTART_DIR}/${APP_ID}.desktop"
        ;;
    no-autostart)
        rm -f "${AUTOSTART_DIR}/${APP_ID}.desktop" "${AUTOSTART_DIR}/${LEGACY_APP_ID}.desktop"
        echo "Autostart disabled."
        ;;
    uninstall)
        rm -f "${EXEC_LINK}" "${APPS_DIR}/${APP_ID}.desktop" "${AUTOSTART_DIR}/${APP_ID}.desktop"
        rm -f "${BIN_DIR}/${LEGACY_APP_ID}" "${APPS_DIR}/${LEGACY_APP_ID}.desktop" "${AUTOSTART_DIR}/${LEGACY_APP_ID}.desktop"
        echo "Launcher, symlink, and autostart entry removed."
        ;;
    -h|--help)
        usage
        ;;
    *)
        usage
        exit 1
        ;;
esac
