#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build Debian/Ubuntu .deb packages for all ThinkFlow components and meta-packages.

set -euo pipefail
umask 022

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${1:-all}"
RAW_VER="${2:-1.0.0}"
VERSION="${RAW_VER#v}"
OUT_DIR="${3:-${REPO_ROOT}/dist}"

ALL_PKGS=(
    thinkflow-shell
    thinkflow-hud
    thinkflow-files
    thinkflow-store
    thinkflow-taskmanager
    thinkflow-settings
    thinkflow-drivers
    thinkflow-update
    thinkflow-runtime
    thinkflow-desktop-full
    thinkflow-suite-only
)

mkdir -p "$OUT_DIR"

write_deb_meta() {
    local stage="$1" pkg="$2" deps="$3" recs="$4" desc="$5" postinst_extra="${6:-}" prerm_extra="${7:-}"
    mkdir -p "${stage}/DEBIAN"
    chmod 0755 "${stage}/DEBIAN"
    {
        echo "Package: ${pkg}"
        echo "Version: ${VERSION}"
        echo "Section: x11"
        echo "Priority: optional"
        echo "Architecture: all"
        echo "Maintainer: jaiz-lana <jaiz-lana@users.noreply.github.com>"
        echo "Homepage: https://github.com/jaiz-lana/${pkg}"
        [[ -n "$deps" ]] && echo "Depends: ${deps}"
        [[ -n "$recs" ]] && echo "Recommends: ${recs}"
        echo "Description: ${desc}"
        echo " Universal Debian/Ubuntu desktop layer and native GTK3 suite (ThinkFlow)."
    } > "${stage}/DEBIAN/control"

    cat > "${stage}/DEBIAN/postinst" <<EOF
#!/usr/bin/env bash
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
${postinst_extra}
exit 0
EOF
    chmod 0755 "${stage}/DEBIAN/postinst"

    cat > "${stage}/DEBIAN/prerm" <<EOF
#!/usr/bin/env bash
set -e
${prerm_extra}
exit 0
EOF
    chmod 0755 "${stage}/DEBIAN/prerm"
}

install_desktop_file() {
    local src="$1" dest_dir="$2" dest_name="$3" old_exec="$4" new_exec="$5"
    mkdir -p "$dest_dir"
    sed "s|${old_exec}|${new_exec}|g" "$src" > "${dest_dir}/${dest_name}"
    chmod 0644 "${dest_dir}/${dest_name}"
}

build_one() {
    local pkg="$1"
    local stage
    stage="$(mktemp -d "/tmp/${pkg}.XXXXXX")"
    trap 'rm -rf "$stage"' RETURN

    case "$pkg" in
        thinkflow-shell)
            mkdir -p "${stage}/usr/share/thinkflow/shell" \
                     "${stage}/usr/share/thinkflow/assets/menus" \
                     "${stage}/usr/share/thinkflow/assets/wallpapers" \
                     "${stage}/usr/share/thinkflow/assets/logo" \
                     "${stage}/usr/bin"
            cp -a "${REPO_ROOT}/shell/." "${stage}/usr/share/thinkflow/shell/"
            cp -a "${REPO_ROOT}/assets/menus/." "${stage}/usr/share/thinkflow/assets/menus/"
            cp -a "${REPO_ROOT}/assets/wallpapers/." "${stage}/usr/share/thinkflow/assets/wallpapers/"
            cp -a "${REPO_ROOT}/assets/logo/." "${stage}/usr/share/thinkflow/assets/logo/"
            install -m 0755 "${REPO_ROOT}/scripts/flowmint-mode" "${stage}/usr/bin/thinkflow-mode"
            ln -sfn thinkflow-mode "${stage}/usr/bin/flowmint-mode"
            cat > "${stage}/usr/bin/thinkflow-install-cinnamon-minimal" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
umask 022
echo "Memasang desktop Cinnamon minimal untuk ThinkFlow Shell..."
sudo apt-get update
sudo apt-get install -y cinnamon-core x11-apps
EOF
            chmod 0755 "${stage}/usr/bin/thinkflow-install-cinnamon-minimal"
            write_deb_meta "$stage" "$pkg" \
                "python3, dconf-gsettings-backend | gsettings-backend" \
                "cinnamon | cinnamon-core, x11-apps" \
                "ThinkFlow liquid glass Cinnamon shell, themes, icons, cursors, and applets"
            ;;

        thinkflow-hud)
            mkdir -p "${stage}/usr/share/thinkflow/desktop" "${stage}/usr/bin"
            cp -a "${REPO_ROOT}/desktop/." "${stage}/usr/share/thinkflow/desktop/"
            find "${stage}/usr/share/thinkflow/desktop" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
            for bin_name in flowmint-desktop flowmint-eco flowmint-viz; do
                chmod 0755 "${stage}/usr/share/thinkflow/desktop/${bin_name}"
                tf_name="${bin_name/flowmint/thinkflow}"
                ln -sfn "/usr/share/thinkflow/desktop/${bin_name}" "${stage}/usr/bin/${tf_name}"
                ln -sfn "${tf_name}" "${stage}/usr/bin/${bin_name}"
            done
            chmod 0755 "${stage}/usr/share/thinkflow/desktop/lyrics/flowmint_lyrics.py"
            ln -sfn "/usr/share/thinkflow/desktop/lyrics/flowmint_lyrics.py" "${stage}/usr/bin/thinkflow-lyrics"
            ln -sfn "thinkflow-lyrics" "${stage}/usr/bin/flowmint-lyrics"
            write_deb_meta "$stage" "$pkg" \
                "python3, python3-gi, gir1.2-gtk-3.0" \
                "conky-all | conky, cava, playerctl" \
                "ThinkFlow HUD widgets (Clock Hub, Conky, Cava Visualizer, Lyrics, Eco Mode)"
            ;;

        thinkflow-files)
            mkdir -p "${stage}/usr/lib/thinkflow/files" "${stage}/usr/bin"
            install -m 0755 "${REPO_ROOT}/apps/files/flowmint_files.py" "${stage}/usr/lib/thinkflow/files/flowmint_files.py"
            ln -sfn "/usr/lib/thinkflow/files/flowmint_files.py" "${stage}/usr/bin/thinkflow-files"
            ln -sfn "thinkflow-files" "${stage}/usr/bin/flowmint-files"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-files.desktop" \
                "${stage}/usr/share/applications" "thinkflow-files.desktop" "flowmint-files" "/usr/bin/thinkflow-files"
            write_deb_meta "$stage" "$pkg" \
                "python3, python3-gi, gir1.2-gtk-3.0, gir1.2-gdkpixbuf-2.0, xdg-utils" \
                "" \
                "ThinkFlow Files — modern GTK3 multi-tab dual-pane file manager"
            ;;

        thinkflow-store)
            mkdir -p "${stage}/usr/lib/thinkflow/store" "${stage}/usr/bin"
            install -m 0755 "${REPO_ROOT}/apps/store/flowmint_store.py" "${stage}/usr/lib/thinkflow/store/flowmint_store.py"
            install -m 0644 "${REPO_ROOT}/apps/store/catalog.json" "${stage}/usr/lib/thinkflow/store/catalog.json"
            ln -sfn "/usr/lib/thinkflow/store/flowmint_store.py" "${stage}/usr/bin/thinkflow-store"
            ln -sfn "thinkflow-store" "${stage}/usr/bin/flowmint-store"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-store.desktop" \
                "${stage}/usr/share/applications" "thinkflow-store.desktop" "flowmint-store" "/usr/bin/thinkflow-store"
            write_deb_meta "$stage" "$pkg" \
                "python3, python3-gi, gir1.2-gtk-3.0, apt" \
                "policykit-1 | pkexec, flatpak" \
                "ThinkFlow Store — curated APT, Flathub, Wine, and APK application store"
            ;;

        thinkflow-taskmanager)
            mkdir -p "${stage}/usr/lib/thinkflow/task-manager" "${stage}/usr/bin"
            install -m 0755 "${REPO_ROOT}/apps/task-manager/flowmint_taskmanager.py" "${stage}/usr/lib/thinkflow/task-manager/flowmint_taskmanager.py"
            ln -sfn "/usr/lib/thinkflow/task-manager/flowmint_taskmanager.py" "${stage}/usr/bin/thinkflow-taskmanager"
            ln -sfn "thinkflow-taskmanager" "${stage}/usr/bin/flowmint-taskmanager"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-taskmanager.desktop" \
                "${stage}/usr/share/applications" "thinkflow-taskmanager.desktop" "flowmint-taskmanager" "/usr/bin/thinkflow-taskmanager"
            write_deb_meta "$stage" "$pkg" \
                "python3, python3-gi, gir1.2-gtk-3.0, procps, iproute2" \
                "" \
                "ThinkFlow Task Manager — GTK3 process, performance, services, and ports monitor"
            ;;

        thinkflow-settings)
            mkdir -p "${stage}/usr/lib/thinkflow/settings" "${stage}/usr/bin"
            install -m 0755 "${REPO_ROOT}/apps/settings/flowmint_settings.py" "${stage}/usr/lib/thinkflow/settings/flowmint_settings.py"
            install -m 0755 "${REPO_ROOT}/apps/power/flowmint_power.py" "${stage}/usr/lib/thinkflow/settings/flowmint_power.py"
            ln -sfn "/usr/lib/thinkflow/settings/flowmint_settings.py" "${stage}/usr/bin/thinkflow-settings"
            ln -sfn "thinkflow-settings" "${stage}/usr/bin/flowmint-settings"
            ln -sfn "/usr/lib/thinkflow/settings/flowmint_power.py" "${stage}/usr/bin/thinkflow-power"
            ln -sfn "thinkflow-power" "${stage}/usr/bin/flowmint-power"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-settings.desktop" \
                "${stage}/usr/share/applications" "thinkflow-settings.desktop" "flowmint-settings" "/usr/bin/thinkflow-settings"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-power.desktop" \
                "${stage}/usr/share/applications" "thinkflow-power.desktop" "flowmint-power" "/usr/bin/thinkflow-power"
            write_deb_meta "$stage" "$pkg" \
                "python3, python3-gi, gir1.2-gtk-3.0, gsettings-desktop-schemas" \
                "pulseaudio-utils | pipewire-pulse, network-manager" \
                "ThinkFlow Settings & Power Management — universal GTK3 system settings"
            ;;

        thinkflow-drivers)
            mkdir -p "${stage}/usr/lib/thinkflow/drivers" "${stage}/usr/bin"
            install -m 0755 "${REPO_ROOT}/apps/drivers/flowmint_drivers.py" "${stage}/usr/lib/thinkflow/drivers/flowmint_drivers.py"
            ln -sfn "/usr/lib/thinkflow/drivers/flowmint_drivers.py" "${stage}/usr/bin/thinkflow-drivers"
            ln -sfn "thinkflow-drivers" "${stage}/usr/bin/flowmint-drivers"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-drivers.desktop" \
                "${stage}/usr/share/applications" "thinkflow-drivers.desktop" "flowmint-drivers" "/usr/bin/thinkflow-drivers"
            write_deb_meta "$stage" "$pkg" \
                "python3, python3-gi, gir1.2-gtk-3.0, pciutils" \
                "fwupd, ubuntu-drivers-common" \
                "ThinkFlow Drivers — universal Debian/Ubuntu hardware & driver inspector"
            ;;

        thinkflow-update)
            mkdir -p "${stage}/usr/lib/thinkflow/update" "${stage}/usr/bin" "${stage}/usr/lib/systemd/user"
            install -m 0755 "${REPO_ROOT}/apps/update/flowmint_update.py" "${stage}/usr/lib/thinkflow/update/flowmint_update.py"
            install -m 0644 "${REPO_ROOT}/apps/update/flowmint-update-check.service" "${stage}/usr/lib/systemd/user/flowmint-update-check.service"
            install -m 0644 "${REPO_ROOT}/apps/update/flowmint-update-check.timer" "${stage}/usr/lib/systemd/user/flowmint-update-check.timer"
            ln -sfn "/usr/lib/thinkflow/update/flowmint_update.py" "${stage}/usr/bin/thinkflow-update"
            ln -sfn "thinkflow-update" "${stage}/usr/bin/flowmint-update"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-update.desktop" \
                "${stage}/usr/share/applications" "thinkflow-update.desktop" "flowmint-update" "/usr/bin/thinkflow-update"
            write_deb_meta "$stage" "$pkg" \
                "python3, python3-gi, gir1.2-gtk-3.0, apt" \
                "policykit-1 | pkexec, flatpak" \
                "ThinkFlow Update — GTK3 APT + Flatpak updater, history, and cache cleaner"
            ;;

        thinkflow-runtime)
            mkdir -p "${stage}/usr/lib/thinkflow/runtime" "${stage}/usr/bin"
            for py in flowmint_wine_launcher.py flowmint_android_launcher.py flowmint_linux_launcher.py flowmint_office_setup.py; do
                install -m 0755 "${REPO_ROOT}/apps/app-worlds/${py}" "${stage}/usr/lib/thinkflow/runtime/${py}"
            done
            ln -sfn "/usr/lib/thinkflow/runtime/flowmint_wine_launcher.py" "${stage}/usr/bin/thinkflow-wine-launcher"
            ln -sfn "thinkflow-wine-launcher" "${stage}/usr/bin/flowmint-wine-launcher"
            ln -sfn "/usr/lib/thinkflow/runtime/flowmint_android_launcher.py" "${stage}/usr/bin/thinkflow-android-launcher"
            ln -sfn "thinkflow-android-launcher" "${stage}/usr/bin/flowmint-android-launcher"
            ln -sfn "/usr/lib/thinkflow/runtime/flowmint_linux_launcher.py" "${stage}/usr/bin/thinkflow-linux-launcher"
            ln -sfn "thinkflow-linux-launcher" "${stage}/usr/bin/flowmint-linux-launcher"
            ln -sfn "/usr/lib/thinkflow/runtime/flowmint_office_setup.py" "${stage}/usr/bin/thinkflow-office-setup"
            ln -sfn "thinkflow-office-setup" "${stage}/usr/bin/flowmint-office-setup"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-wine-handler.desktop" \
                "${stage}/usr/share/applications" "thinkflow-wine-handler.desktop" "flowmint-wine-launcher" "/usr/bin/thinkflow-wine-launcher"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-android-handler.desktop" \
                "${stage}/usr/share/applications" "thinkflow-android-handler.desktop" "flowmint-android-launcher" "/usr/bin/thinkflow-android-launcher"
            install_desktop_file "${REPO_ROOT}/assets/desktop/flowmint-android-window.desktop" \
                "${stage}/usr/share/applications" "thinkflow-android-window.desktop" "flowmint-android-launcher" "/usr/bin/thinkflow-android-launcher"
            write_deb_meta "$stage" "$pkg" \
                "python3, python3-gi, gir1.2-gtk-3.0" \
                "flatpak, wine, waydroid, weston" \
                "ThinkFlow Runtime — unified Linux, Windows (Wine), and Android (Waydroid) launchers"
            ;;

        thinkflow-desktop-full)
            mkdir -p "${stage}/usr/share/doc/thinkflow-desktop-full"
            echo "ThinkFlow Full Desktop meta-package (${VERSION})" > "${stage}/usr/share/doc/thinkflow-desktop-full/README"
            write_deb_meta "$stage" "$pkg" \
                "thinkflow-shell (>= ${VERSION}), thinkflow-hud (>= ${VERSION}), thinkflow-files (>= ${VERSION}), thinkflow-store (>= ${VERSION}), thinkflow-taskmanager (>= ${VERSION}), thinkflow-settings (>= ${VERSION}), thinkflow-drivers (>= ${VERSION}), thinkflow-update (>= ${VERSION}), thinkflow-runtime (>= ${VERSION})" \
                "cinnamon-core | cinnamon" \
                "ThinkFlow Full Desktop — complete ThinkFlow shell, HUD, apps, and runtimes"
            ;;

        thinkflow-suite-only)
            mkdir -p "${stage}/usr/share/doc/thinkflow-suite-only"
            echo "ThinkFlow Suite Only meta-package (${VERSION})" > "${stage}/usr/share/doc/thinkflow-suite-only/README"
            write_deb_meta "$stage" "$pkg" \
                "thinkflow-hud (>= ${VERSION}), thinkflow-files (>= ${VERSION}), thinkflow-store (>= ${VERSION}), thinkflow-taskmanager (>= ${VERSION}), thinkflow-settings (>= ${VERSION}), thinkflow-drivers (>= ${VERSION}), thinkflow-update (>= ${VERSION}), thinkflow-runtime (>= ${VERSION})" \
                "" \
                "ThinkFlow Suite Only — ThinkFlow apps and HUD for GNOME, XFCE, KDE, and MATE"
            ;;

        *)
            echo "Paket tidak dikenal: ${pkg}" >&2
            return 1
            ;;
    esac

    local out_deb="${OUT_DIR}/${pkg}_${VERSION}_all.deb"
    dpkg-deb --build --root-owner-group "$stage" "$out_deb" >/dev/null
    echo "Built: ${out_deb}"
}

if [[ "$TARGET" == "all" ]]; then
    for pkg in "${ALL_PKGS[@]}"; do
        build_one "$pkg"
    done
else
    build_one "$TARGET"
fi
