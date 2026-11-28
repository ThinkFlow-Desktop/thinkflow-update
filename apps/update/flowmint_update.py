#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""FlowMint F12 Update — Standalone GTK3 update manager (APT + Flatpak, history <=30d, cleanup, zero telemetry)."""

import argparse
import datetime
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import threading

MAX_HISTORY_DAYS = 30


def classify_apt_package(pkg: str, suite: str) -> str:
    if "security" in suite.lower():
        return "Keamanan"
    if pkg.startswith(("linux-image-", "linux-headers-", "linux-modules-", "linux-generic")):
        return "Kernel"
    return "Aplikasi"


def parse_apt_upgradable(raw: str) -> list[dict[str, str]]:
    """Parse `apt list --upgradable` into structured update items."""
    items: list[dict[str, str]] = []
    for line in raw.splitlines():
        if "/" not in line or line.startswith("Listing"):
            continue
        pkg, rest = line.split("/", 1)
        pkg = pkg.strip()
        parts = rest.split()
        suite = parts[0] if parts else ""
        new_ver = parts[1] if len(parts) > 1 else "-"
        old_match = re.search(r"upgradable from:\s*([^\]]+)", line)
        old_ver = old_match.group(1).strip() if old_match else "-"
        items.append({
            "package": pkg,
            "old_version": old_ver,
            "new_version": new_ver,
            "category": classify_apt_package(pkg, suite),
            "source": "APT",
        })
    return items


def parse_dpkg_history(raw: str, days: int = 30, now: datetime.datetime | None = None) -> list[dict[str, str]]:
    """Parse dpkg.log lines (upgrade/install/remove) clamped to at most 30 days."""
    clamped = max(1, min(int(days), MAX_HISTORY_DAYS))
    ref = now or datetime.datetime.now()
    cutoff = ref - datetime.timedelta(days=clamped)
    action_map = {"upgrade": "Diperbarui", "install": "Dipasang", "remove": "Dihapus"}
    rows: list[dict[str, str]] = []

    for line in raw.splitlines():
        parts = line.split()
        if len(parts) < 6:
            continue
        action = parts[2]
        if action not in action_map:
            continue
        try:
            ts = datetime.datetime.strptime(f"{parts[0]} {parts[1]}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ts < cutoff:
            continue
        pkg = parts[3].split(":", 1)[0]
        old_ver = parts[4] if parts[4] != "<none>" else "-"
        new_ver = parts[5] if parts[5] != "<none>" else "-"
        rows.append({
            "timestamp": ts.strftime("%Y-%m-%d %H:%M"),
            "action": action_map[action],
            "package": pkg,
            "old_version": old_ver,
            "new_version": new_ver,
        })
    rows.sort(key=lambda r: r["timestamp"], reverse=True)
    return rows


def read_update_history(days: int = 30) -> list[dict[str, str]]:
    chunks: list[str] = []
    for p in (pathlib.Path("/var/log/dpkg.log.1"), pathlib.Path("/var/log/dpkg.log")):
        if p.is_file():
            try:
                chunks.append(p.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                continue
    return parse_dpkg_history("\n".join(chunks), days=days)


def dir_stats(path: pathlib.Path, pattern: str = "*") -> tuple[int, int]:
    """Return (file_count, total_bytes) under path."""
    if not path.is_dir():
        return 0, 0
    count = 0
    total = 0
    try:
        for p in path.rglob(pattern):
            if p.is_file() and not p.is_symlink():
                try:
                    total += p.stat().st_size
                    count += 1
                except OSError:
                    continue
    except OSError:
        pass
    return count, total


def format_mib(num_bytes: int) -> str:
    mib = num_bytes / (1024.0 * 1024.0)
    if mib >= 1024.0:
        return f"{mib / 1024.0:.2f} GiB"
    return f"{mib:.1f} MiB"


def scan_cleanable_items(home: pathlib.Path | None = None) -> list[dict[str, object]]:
    """Scan safe-to-delete old caches/files and return selectable cleanup items."""
    user_home = home or pathlib.Path.home()
    items: list[dict[str, object]] = []

    apt_cnt, apt_bytes = dir_stats(pathlib.Path("/var/cache/apt/archives"), "*.deb")
    items.append({
        "id": "apt-cache",
        "name": "Cache Paket APT (.deb lama)",
        "detail": f"/var/cache/apt/archives ({apt_cnt} file)",
        "size_bytes": apt_bytes,
        "size_text": format_mib(apt_bytes),
        "needs_root": True,
    })

    thumb_dir = user_home / ".cache/thumbnails"
    th_cnt, th_bytes = dir_stats(thumb_dir)
    items.append({
        "id": "thumbnails",
        "name": "Cache Thumbnail Lama",
        "detail": f"{thumb_dir} ({th_cnt} file)",
        "size_bytes": th_bytes,
        "size_text": format_mib(th_bytes),
        "needs_root": False,
    })

    wt_dir = user_home / ".cache/winetricks"
    wt_cnt, wt_bytes = dir_stats(wt_dir)
    items.append({
        "id": "winetricks",
        "name": "Cache Unduhan Winetricks",
        "detail": f"{wt_dir} ({wt_cnt} file)",
        "size_bytes": wt_bytes,
        "size_text": format_mib(wt_bytes),
        "needs_root": False,
    })

    j_cnt, j_bytes = dir_stats(pathlib.Path("/var/log/journal"))
    items.append({
        "id": "journal",
        "name": "Log Jurnal Sistem (> 7 hari)",
        "detail": f"/var/log/journal ({j_cnt} file)",
        "size_bytes": j_bytes,
        "size_text": format_mib(j_bytes),
        "needs_root": True,
    })

    items.append({
        "id": "autoremove",
        "name": "Paket & Kernel Lama Tak Terpakai",
        "detail": "apt-get autoremove (dependensi yatim & kernel lama)",
        "size_bytes": 0,
        "size_text": "Otomatis",
        "needs_root": True,
    })
    return items


def clean_user_cache_dir(path: pathlib.Path) -> int:
    """Safely remove files inside a user cache directory without removing the directory itself."""
    removed = 0
    if not path.is_dir():
        return 0
    for child in list(path.iterdir()):
        try:
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def check_available_updates() -> list[dict[str, str]]:
    updates: list[dict[str, str]] = []
    res = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True, check=False)
    updates.extend(parse_apt_upgradable(res.stdout))

    if shutil.which("flatpak"):
        fp = subprocess.run(
            ["flatpak", "remote-ls", "--updates", "--columns=application,version"],
            capture_output=True, text=True, check=False,
        )
        for line in fp.stdout.splitlines():
            cols = line.strip().split("\t")
            if cols and cols[0]:
                updates.append({
                    "package": cols[0],
                    "old_version": "-",
                    "new_version": cols[1] if len(cols) > 1 else "-",
                    "category": "Flatpak",
                    "source": "Flatpak",
                })
    return updates


def list_installed_kernels() -> list[tuple[str, str]]:
    res = subprocess.run(
        ["dpkg-query", "-W", "-f=${Package}\t${Status}\n", "linux-image-*"],
        capture_output=True, text=True, check=False,
    )
    kernels: list[tuple[str, str]] = []
    active = platform.release()
    for line in res.stdout.splitlines():
        if "\t" not in line:
            continue
        pkg, status = line.split("\t", 1)
        if "install ok installed" not in status:
            continue
        if pkg.endswith("-generic") or re.search(r"\d+\.\d+\.\d+", pkg):
            tag = "Aktif" if active in pkg else "Terpasang"
            kernels.append((pkg, tag))
    return sorted(kernels)


def get_package_details(pkg: str, source: str) -> str:
    if source == "Flatpak":
        res = subprocess.run(["flatpak", "info", pkg], capture_output=True, text=True, check=False)
        return res.stdout.strip() or f"Aplikasi Flatpak: {pkg}"
    res = subprocess.run(["apt-cache", "show", pkg], capture_output=True, text=True, check=False)
    wanted = []
    for ln in res.stdout.splitlines():
        if ln.startswith(("Package:", "Version:", "Installed-Size:", "Size:", "Description-en:", "Description:")):
            wanted.append(ln)
        if len(wanted) >= 8:
            break
    return "\n".join(wanted) if wanted else f"Paket APT: {pkg}"


def is_reboot_required() -> bool:
    return pathlib.Path("/var/run/reboot-required").exists()


def is_daily_timer_enabled() -> bool:
    if not shutil.which("systemctl"):
        return False
    res = subprocess.run(
        ["systemctl", "--user", "is-enabled", "flowmint-update-check.timer"],
        capture_output=True, text=True, check=False,
    )
    return res.stdout.strip() == "enabled"


def run_daily_notify() -> int:
    """Read-only daily check; sends desktop notification if updates exist. Never auto-installs."""
    updates = check_available_updates()
    if updates and shutil.which("notify-send"):
        sec_cnt = sum(1 for u in updates if u["category"] == "Keamanan")
        extra = f" ({sec_cnt} keamanan)" if sec_cnt else ""
        subprocess.run([
            "notify-send",
            "-i", "system-software-update",
            "FlowMint Update",
            f"Tersedia {len(updates)} pembaruan paket{extra}. Buka FlowMint Update untuk meninjau & memasang.",
        ], check=False)
    print(f"updates_available={len(updates)}")
    return 0


def run_gui() -> int:
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    class UpdateWindow(Gtk.Window):
        def __init__(self):
            super().__init__(title="ThinkFlow Update")
            self.set_default_size(920, 570)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.set_icon_name("system-software-update")

            self._hist_days = 30
            self._hist_query = ""

            hb = Gtk.HeaderBar()
            hb.set_show_close_button(True)
            hb.set_title("ThinkFlow Update")
            hb.set_subtitle("Mandiri • Tanpa Telemetry • 0 MB RAM Idle")

            self._refresh_btn = Gtk.Button(label="Segarkan Cache")
            self._refresh_btn.set_tooltip_text("Jalankan apt-get update lalu periksa ulang daftar pembaruan")
            self._refresh_btn.connect("clicked", self._on_refresh_cache)
            hb.pack_start(self._refresh_btn)

            if shutil.which("timeshift-gtk"):
                ts_btn = Gtk.Button(label="Timeshift")
                ts_btn.set_tooltip_text("Buat snapshot sistem sebelum pembaruan besar")
                ts_btn.connect("clicked", lambda _w: subprocess.Popen(["timeshift-gtk"]))
                hb.pack_start(ts_btn)

            self._inst_btn = Gtk.Button(label="Pasang Terpilih")
            self._inst_btn.get_style_context().add_class("suggested-action")
            self._inst_btn.connect("clicked", self._on_install_selected)
            hb.pack_end(self._inst_btn)

            self.set_titlebar(hb)

            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            self.add(root)

            self._reboot_bar = Gtk.InfoBar()
            self._reboot_bar.set_message_type(Gtk.MessageType.WARNING)
            self._reboot_bar.get_content_area().add(
                Gtk.Label(label="Pembaruan sistem memerlukan restart komputer agar berlaku penuh.")
            )
            self._reboot_bar.set_no_show_all(True)
            root.pack_start(self._reboot_bar, False, False, 0)

            notebook = Gtk.Notebook()
            root.pack_start(notebook, True, True, 0)

            notebook.append_page(self._build_updates_tab(), Gtk.Label(label="Pembaruan"))
            notebook.append_page(self._build_history_tab(), Gtk.Label(label="Riwayat Pembaruan"))
            notebook.append_page(self._build_cleanup_tab(), Gtk.Label(label="File Lama & Kernel"))
            notebook.append_page(self._build_schedule_tab(), Gtk.Label(label="Jadwal Harian"))

            self._status = Gtk.Label(label="Memeriksa pembaruan...", xalign=0)
            self._status.set_margin_start(12)
            self._status.set_margin_top(6)
            self._status.set_margin_bottom(6)
            root.pack_start(Gtk.Separator(), False, False, 0)
            root.pack_start(self._status, False, False, 0)

            self._check_reboot_banner()
            self._load_updates_async()

        def _check_reboot_banner(self):
            if is_reboot_required():
                self._reboot_bar.show()
            else:
                self._reboot_bar.hide()

        def _build_updates_tab(self) -> Gtk.Box:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            box.set_border_width(10)

            sel_row = Gtk.Box(spacing=6)
            for label, mode in [
                ("Pilih Semua", "all"),
                ("Hanya Keamanan", "security"),
                ("Batal Pilih", "none"),
            ]:
                b = Gtk.Button(label=label)
                b.connect("clicked", lambda _w, m=mode: self._bulk_select(m))
                sel_row.pack_start(b, False, False, 0)

            chk_btn = Gtk.Button(label="Cek Cepat")
            chk_btn.connect("clicked", lambda _w: self._load_updates_async())
            sel_row.pack_end(chk_btn, False, False, 0)
            box.pack_start(sel_row, False, False, 0)

            self._store = Gtk.ListStore(bool, str, str, str, str, str)
            self._view = Gtk.TreeView(model=self._store)
            self._view.get_selection().connect("changed", self._on_row_selected)

            tr = Gtk.CellRendererToggle()
            tr.connect("toggled", self._on_toggled)
            self._view.append_column(Gtk.TreeViewColumn("Pilih", tr, active=0))
            for title, idx, width in [
                ("Paket", 1, 240),
                ("Kategori", 2, 100),
                ("Versi Lama", 3, 165),
                ("Versi Baru", 4, 175),
                ("Sumber", 5, 80),
            ]:
                col = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=idx)
                col.set_min_width(width)
                col.set_resizable(True)
                col.set_sort_column_id(idx)
                self._view.append_column(col)

            paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
            paned.set_position(280)

            scroll_top = Gtk.ScrolledWindow()
            scroll_top.add(self._view)
            paned.pack1(scroll_top, True, False)

            self._log_buf = Gtk.TextBuffer()
            self._log_buf.set_text("Pilih salah satu paket untuk melihat detail, atau klik 'Pasang Terpilih'.")
            log_view = Gtk.TextView(buffer=self._log_buf)
            log_view.set_editable(False)
            log_view.set_monospace(True)
            log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            scroll_bot = Gtk.ScrolledWindow()
            scroll_bot.add(log_view)
            paned.pack2(scroll_bot, True, False)

            box.pack_start(paned, True, True, 0)
            return box

        def _build_history_tab(self) -> Gtk.Box:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            box.set_border_width(10)

            bar = Gtk.Box(spacing=8)
            bar.pack_start(Gtk.Label(label="Rentang waktu:"), False, False, 0)

            self._hist_combo = Gtk.ComboBoxText()
            self._hist_options = [
                ("1", "24 Jam Terakhir"),
                ("7", "7 Hari Terakhir"),
                ("14", "14 Hari Terakhir"),
                ("30", "30 Hari Terakhir (Maks. 1 Bulan)"),
            ]
            for val, lbl in self._hist_options:
                self._hist_combo.append(val, lbl)
            self._hist_combo.set_active_id("30")
            self._hist_combo.connect("changed", self._on_history_filter_changed)
            bar.pack_start(self._hist_combo, False, False, 0)

            self._hist_search = Gtk.SearchEntry()
            self._hist_search.set_placeholder_text("Cari nama paket di riwayat...")
            self._hist_search.connect("search-changed", self._on_history_search)
            bar.pack_start(self._hist_search, True, True, 0)

            self._hist_count_lbl = Gtk.Label(label="")
            bar.pack_end(self._hist_count_lbl, False, False, 4)
            box.pack_start(bar, False, False, 0)

            # Store: timestamp, action, package, old_ver, new_ver
            self._hist_store = Gtk.ListStore(str, str, str, str, str)
            self._hist_filter = self._hist_store.filter_new()
            self._hist_filter.set_visible_func(self._filter_hist_row)
            hview = Gtk.TreeView(model=self._hist_filter)
            for title, idx, width in [
                ("Waktu", 0, 135),
                ("Aksi", 1, 95),
                ("Paket", 2, 230),
                ("Versi Lama", 3, 180),
                ("Versi Baru", 4, 180),
            ]:
                col = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=idx)
                col.set_min_width(width)
                col.set_resizable(True)
                hview.append_column(col)

            scroll = Gtk.ScrolledWindow()
            scroll.add(hview)
            box.pack_start(scroll, True, True, 0)

            self._reload_history()
            return box

        def _build_cleanup_tab(self) -> Gtk.Box:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            box.set_border_width(12)

            hdr = Gtk.Label(xalign=0)
            hdr.set_markup("<b>File &amp; Cache Lama yang Aman Dihapus</b>")
            box.pack_start(hdr, False, False, 0)

            # Store: selected, name, detail, size_text, item_id, needs_root
            self._clean_store = Gtk.ListStore(bool, str, str, str, str, bool)
            cview = Gtk.TreeView(model=self._clean_store)
            tr = Gtk.CellRendererToggle()
            tr.connect("toggled", self._on_clean_toggled)
            cview.append_column(Gtk.TreeViewColumn("Pilih", tr, active=0))
            for title, idx, width in [
                ("Item Pembersihan", 1, 250),
                ("Lokasi / Keterangan", 2, 340),
                ("Ukuran", 3, 110),
            ]:
                col = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=idx)
                col.set_min_width(width)
                col.set_resizable(True)
                cview.append_column(col)

            scroll_c = Gtk.ScrolledWindow()
            scroll_c.set_min_content_height(185)
            scroll_c.add(cview)
            box.pack_start(scroll_c, True, True, 0)

            c_bar = Gtk.Box(spacing=8)
            rescan_btn = Gtk.Button(label="Pindai Ulang")
            rescan_btn.connect("clicked", lambda _w: self._reload_cleanup())
            self._clean_btn = Gtk.Button(label="Hapus Item Terpilih")
            self._clean_btn.get_style_context().add_class("destructive-action")
            self._clean_btn.connect("clicked", self._on_run_cleanup)
            c_bar.pack_start(rescan_btn, False, False, 0)
            c_bar.pack_end(self._clean_btn, False, False, 0)
            box.pack_start(c_bar, False, False, 0)

            box.pack_start(Gtk.Separator(), False, False, 4)

            cur = Gtk.Label(xalign=0)
            cur.set_markup(f"<b>Kernel aktif:</b> {platform.release()}")
            box.pack_start(cur, False, False, 0)

            self._kernel_store = Gtk.ListStore(str, str)
            kview = Gtk.TreeView(model=self._kernel_store)
            kview.append_column(Gtk.TreeViewColumn("Paket Kernel Terpasang", Gtk.CellRendererText(), text=0))
            kview.append_column(Gtk.TreeViewColumn("Status", Gtk.CellRendererText(), text=1))
            scroll_k = Gtk.ScrolledWindow()
            scroll_k.set_min_content_height(110)
            scroll_k.add(kview)
            box.pack_start(scroll_k, True, True, 0)

            self._reload_cleanup()
            self._reload_kernels()
            return box

        def _build_schedule_tab(self) -> Gtk.Box:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            box.set_border_width(18)

            row = Gtk.Box(spacing=12)
            lbl = Gtk.Label(
                label="Aktifkan cek pembaruan harian otomatis (hanya notifikasi, 0 MB RAM idle):",
                xalign=0,
            )
            sw = Gtk.Switch()
            sw.set_active(is_daily_timer_enabled())
            sw.connect("notify::active", self._on_toggle_timer)
            row.pack_start(lbl, True, True, 0)
            row.pack_end(sw, False, False, 0)
            box.pack_start(row, False, False, 0)

            note = Gtk.Label(
                label=(
                    "FlowMint Update memakai systemd --user timer (flowmint-update-check.timer) "
                    "sehingga tidak ada ikon tray yang terus memakan RAM di latar belakang, "
                    "dan tidak pernah memasang pembaruan tanpa persetujuan Anda."
                ),
                xalign=0,
            )
            note.set_line_wrap(True)
            box.pack_start(note, False, False, 0)
            return box

        def _reload_history(self):
            rows = read_update_history(days=self._hist_days)
            self._hist_store.clear()
            for r in rows:
                self._hist_store.append([
                    r["timestamp"], r["action"], r["package"], r["old_version"], r["new_version"]
                ])
            self._hist_count_lbl.set_text(f"{len(rows)} catatan")

        def _on_history_filter_changed(self, combo):
            active_id = combo.get_active_id() or "30"
            self._hist_days = min(int(active_id), MAX_HISTORY_DAYS)
            self._reload_history()

        def _on_history_search(self, entry):
            self._hist_query = entry.get_text().strip().lower()
            self._hist_filter.refilter()

        def _filter_hist_row(self, model, tree_iter, _data):
            if not self._hist_query:
                return True
            return self._hist_query in str(model[tree_iter][2]).lower()

        def _reload_cleanup(self):
            self._clean_store.clear()
            for it in scan_cleanable_items():
                default_checked = int(it["size_bytes"]) > 0
                self._clean_store.append([
                    default_checked,
                    str(it["name"]),
                    str(it["detail"]),
                    str(it["size_text"]),
                    str(it["id"]),
                    bool(it["needs_root"]),
                ])

        def _on_clean_toggled(self, _widget, path):
            self._clean_store[path][0] = not self._clean_store[path][0]

        def _on_run_cleanup(self, _btn):
            chosen = [(row[4], row[1], row[5]) for row in self._clean_store if row[0]]
            if not chosen:
                self._status.set_text("Pilih minimal satu item file lama untuk dihapus.")
                return

            names = "\n".join(f"• {name}" for _, name, _ in chosen)
            dlg = Gtk.MessageDialog(
                transient_for=self, flags=0, message_type=Gtk.MessageType.WARNING,
                buttons=Gtk.ButtonsType.YES_NO, text="Hapus file lama terpilih?",
            )
            dlg.format_secondary_text(f"Item berikut akan dibersihkan:\n{names}")
            resp = dlg.run()
            dlg.destroy()
            if resp != Gtk.ResponseType.YES:
                return

            self._clean_btn.set_sensitive(False)
            self._status.set_text("Membersihkan file lama terpilih...")

            def worker():
                root_cmds: list[str] = []
                for item_id, _, _ in chosen:
                    if item_id == "thumbnails":
                        clean_user_cache_dir(pathlib.Path.home() / ".cache/thumbnails")
                    elif item_id == "winetricks":
                        clean_user_cache_dir(pathlib.Path.home() / ".cache/winetricks")
                    elif item_id == "apt-cache":
                        root_cmds.append("apt-get clean")
                    elif item_id == "journal":
                        root_cmds.append("journalctl --vacuum-time=7d")
                    elif item_id == "autoremove":
                        root_cmds.append("apt-get autoremove -y")
                rc = 0
                if root_cmds:
                    res = subprocess.run(["pkexec", "sh", "-c", " && ".join(root_cmds)], check=False)
                    rc = res.returncode
                GLib.idle_add(self._on_cleanup_done, rc)

            threading.Thread(target=worker, daemon=True).start()

        def _on_cleanup_done(self, rc: int):
            self._clean_btn.set_sensitive(True)
            self._reload_cleanup()
            self._reload_kernels()
            self._status.set_text(
                "Pembersihan file lama selesai." if rc == 0 else "Sebagian pembersihan root dibatalkan/gagal."
            )
            return False

        def _reload_kernels(self):
            self._kernel_store.clear()
            for pkg, tag in list_installed_kernels():
                self._kernel_store.append([pkg, tag])

        def _on_toggled(self, _widget, path):
            self._store[path][0] = not self._store[path][0]

        def _bulk_select(self, mode: str):
            for row in self._store:
                if mode == "all":
                    row[0] = True
                elif mode == "none":
                    row[0] = False
                elif mode == "security":
                    row[0] = row[2] == "Keamanan"

        def _on_row_selected(self, selection):
            model, it = selection.get_selected()
            if it is None:
                return
            pkg, src = model[it][1], model[it][5]

            def worker():
                detail = get_package_details(pkg, src)
                GLib.idle_add(self._log_buf.set_text, detail)

            threading.Thread(target=worker, daemon=True).start()

        def _load_updates_async(self):
            self._status.set_text("Memeriksa daftar pembaruan...")

            def worker():
                items = check_available_updates()
                GLib.idle_add(self._populate_updates, items)

            threading.Thread(target=worker, daemon=True).start()

        def _populate_updates(self, items: list[dict[str, str]]):
            self._store.clear()
            for it in items:
                self._store.append([
                    True, it["package"], it["category"], it["old_version"], it["new_version"], it["source"],
                ])
            self._inst_btn.set_sensitive(len(items) > 0)
            sec = sum(1 for i in items if i["category"] == "Keamanan")
            if not items:
                self._status.set_text("Sistem sudah mutakhir (0 pembaruan menunggu).")
            else:
                self._status.set_text(f"Tersedia {len(items)} pembaruan ({sec} keamanan).")
            self._check_reboot_banner()
            return False

        def _append_log(self, text: str):
            end = self._log_buf.get_end_iter()
            self._log_buf.insert(end, text)
            return False

        def _run_stream_command(self, cmd: list[str], title: str, on_done):
            self._inst_btn.set_sensitive(False)
            self._refresh_btn.set_sensitive(False)
            self._log_buf.set_text(f"=== {title} ===\n")
            self._status.set_text(title)

            def worker():
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                assert proc.stdout is not None
                for line in proc.stdout:
                    GLib.idle_add(self._append_log, line)
                rc = proc.wait()
                GLib.idle_add(on_done, rc)

            threading.Thread(target=worker, daemon=True).start()

        def _on_refresh_cache(self, _btn):
            def done(rc: int):
                self._refresh_btn.set_sensitive(True)
                self._status.set_text("Cache diperbarui." if rc == 0 else "Gagal/dibatalkan memperbarui cache.")
                self._load_updates_async()
                return False

            self._run_stream_command(["pkexec", "apt-get", "update"], "Menyegarkan cache APT...", done)

        def _on_install_selected(self, _btn):
            apt_pkgs = [row[1] for row in self._store if row[0] and row[5] == "APT"]
            fp_pkgs = [row[1] for row in self._store if row[0] and row[5] == "Flatpak"]
            if not apt_pkgs and not fp_pkgs:
                self._status.set_text("Pilih minimal satu paket terlebih dahulu.")
                return

            def finish_all(rc: int):
                self._refresh_btn.set_sensitive(True)
                self._status.set_text("Pembaruan selesai dipasang." if rc == 0 else "Pemasangan dibatalkan/gagal.")
                self._reload_kernels()
                self._reload_history()
                self._reload_cleanup()
                self._load_updates_async()
                return False

            if apt_pkgs:
                cmd = ["pkexec", "apt-get", "install", "-y", "--only-upgrade", *apt_pkgs]

                def after_apt(rc: int):
                    if rc == 0 and fp_pkgs:
                        self._run_stream_command(
                            ["flatpak", "update", "-y", *fp_pkgs],
                            f"Memperbarui {len(fp_pkgs)} paket Flatpak...",
                            finish_all,
                        )
                        return False
                    return finish_all(rc)

                self._run_stream_command(cmd, f"Memasang {len(apt_pkgs)} pembaruan APT...", after_apt)
            else:
                self._run_stream_command(
                    ["flatpak", "update", "-y", *fp_pkgs],
                    f"Memperbarui {len(fp_pkgs)} paket Flatpak...",
                    finish_all,
                )

        def _on_toggle_timer(self, sw, _param):
            action = "enable" if sw.get_active() else "disable"
            subprocess.run(["systemctl", "--user", action, "--now", "flowmint-update-check.timer"], check=False)
            self._status.set_text(
                "Cek harian otomatis diaktifkan." if sw.get_active() else "Cek harian otomatis dimatikan."
            )

    win = UpdateWindow()
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FlowMint Update Manager")
    parser.add_argument("--check-notify", action="store_true", help="Cek harian read-only + notifikasi desktop")
    args = parser.parse_args(argv)
    if args.check_notify:
        return run_daily_notify()
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
