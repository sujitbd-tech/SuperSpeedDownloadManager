from __future__ import annotations

import os
import subprocess
import sys
import time

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QHeaderView, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu,
                               QMessageBox, QSplitter, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                               QSystemTrayIcon, QTableView, QToolBar, QWidget)

from ..manager import ACTIVE, DownloadManager
from ..utils import (APP_NAME, CATEGORY_NAMES, human_eta, human_size, human_speed, is_video_page_host,
                     looks_downloadable)
from .dialogs import AddDialog, ScheduleDialog, SettingsDialog
from .theme import ACCENT, ACCENT2, BORDER, GREEN, MUTED, PANEL2, RED, make_app_icon

COLS = ["Name", "Size", "Progress", "Speed", "ETA", "Status", "Conn.", "Added"]
CAT_ICON = {"Video": "🎬", "Music": "🎵", "Documents": "📄", "Compressed": "🗜", "Programs": "💿", "Images": "🖼",
            "Other": "📁"}
STATUS_TEXT = {"queued": "Queued", "downloading": "Downloading", "merging": "Merging...", "pausing": "Pausing...",
               "paused": "Paused", "completed": "Completed", "error": "Error"}


class DownloadModel(QAbstractTableModel):
    def __init__(self, manager: DownloadManager):
        super().__init__()
        self.manager = manager
        self.rows: list = []
        self.filter = lambda it: True

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLS[section]

    def refresh(self) -> bool:
        with self.manager.lock:
            rows = [i for i in self.manager.items if self.filter(i)]
        reset = [i.id for i in rows] != [i.id for i in self.rows]
        if reset:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()
        else:
            self.rows = rows
            if rows:
                self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, len(COLS) - 1))
        return reset

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        it = self.rows[index.row()]
        c = index.column()
        if role == Qt.UserRole:
            return it.progress if c == 2 else None
        if role == Qt.UserRole + 1:
            return it.status
        if role == Qt.TextAlignmentRole and c in (1, 3, 4, 6):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole:
            return it.error if (c == 5 and it.error) else (it.path or it.url)
        if role == Qt.ForegroundRole and c == 5:
            return QColor({"completed": GREEN, "error": RED, "downloading": ACCENT2}.get(it.status, MUTED))
        if role != Qt.DisplayRole:
            return None
        if c == 0:
            cat = it.category or ("Video" if it.kind == "video" else "Other")
            return f"{CAT_ICON.get(cat, '📁')}  {it.display_name}"
        if c == 1:
            return human_size(it.size) if it.size else ("-" if it.status != "downloading" else human_size(it.downloaded))
        if c == 2:
            return f"{it.progress:.0f}%"
        if c == 3:
            return human_speed(it.speed)
        if c == 4:
            return human_eta(it.eta)
        if c == 5:
            return STATUS_TEXT.get(it.status, it.status) if it.status != "error" else "Error: " + it.error[:60]
        if c == 6:
            return str(it.active_connections) if it.status == "downloading" and it.kind == "http" else ""
        if c == 7:
            return time.strftime("%d %b %H:%M", time.localtime(it.added))


class ProgressDelegate(QStyledItemDelegate):
    def paint(self, p: QPainter, opt, idx):
        val = idx.data(Qt.UserRole)
        if val is None:
            return super().paint(p, opt, idx)
        o = QStyleOptionViewItem(opt)
        self.initStyleOption(o, idx)
        o.text = ""
        (opt.widget.style() if opt.widget else QApplication.style()).drawControl(QStyle.CE_ItemViewItem, o, p, opt.widget)
        status = idx.data(Qt.UserRole + 1)
        r = QRectF(opt.rect.adjusted(6, 8, -6, -8))
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(PANEL2))
        p.drawRoundedRect(r, 5, 5)
        color = {"completed": QColor(GREEN), "error": QColor(RED), "paused": QColor("#6b7488"),
                 "queued": QColor("#6b7488")}.get(status, QColor(ACCENT))
        w = max(0.0, min(1.0, float(val) / 100.0)) * r.width()
        if w > 0:
            p.setBrush(color)
            p.drawRoundedRect(QRectF(r.x(), r.y(), max(w, 10), r.height()), 5, 5)
        p.setPen(QColor("white"))
        p.drawText(r, Qt.AlignCenter, f"{val:.0f}%")
        p.restore()


class SpeedGraph(QWidget):
    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.setFixedSize(170, 24)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(BORDER), 1))
        p.setBrush(QColor("#121720"))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 5, 5)
        h = list(self.manager.speed_history)
        mx = max(max(h), 1.0)
        pts = [QPointF(2 + i * (self.width() - 4) / (len(h) - 1), self.height() - 3 - (v / mx) * (self.height() - 6))
               for i, v in enumerate(h)]
        p.setPen(QPen(QColor(ACCENT2), 1.6))
        p.drawPolyline(pts)


class MainWindow(QMainWindow):
    add_requested = Signal(dict)
    show_requested = Signal()
    notify = Signal(str, str)
    quit_requested = Signal()

    def __init__(self, settings, manager: DownloadManager, start_hidden: bool = False):
        super().__init__()
        self.settings = settings
        self.manager = manager
        self._really_quit = False
        self._clip_last = ""
        self._clip_pending = ""
        self._ignore_clip_until = 0.0
        self._told_tray = False
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_app_icon())
        self.resize(1180, 680)
        self.setAcceptDrops(True)

        # toolbar
        tb = QToolBar()
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)
        self.act = {}
        for key, text, fn in [
            ("add", "➕  Add URL", self.show_add_dialog),
            ("video", "🎬  Grab Video", lambda: self.show_add_dialog(payload={"kind": "video"})),
            ("resume", "▶  Resume", lambda: self.manager.start(self.selected_ids())),
            ("pause", "⏸  Pause", lambda: self.manager.pause(self.selected_ids())),
            ("pause_all", "⏹  Stop All", self.manager.pause_all),
            ("start_all", "⏩  Start All", self.manager.start_all),
            ("delete", "🗑  Delete", self.delete_selected),
            ("sched", "⏰  Scheduler", self.show_schedule),
            ("settings", "⚙  Settings", self.show_settings),
        ]:
            a = QAction(text, self)
            a.triggered.connect(lambda _=False, f=fn: f())
            tb.addAction(a)
            self.act[key] = a
            if key in ("video", "pause_all", "delete", "sched"):
                tb.addSeparator()

        # sidebar + table
        self.side = QListWidget()
        self.side.setFixedWidth(190)
        self.side_defs = [("all", "📥  All downloads"), ("active", "⬇  Downloading"), ("waiting", "⏳  Queued / Paused"),
                          ("done", "✅  Completed"), ("error", "⚠  Failed")]
        for key, text in self.side_defs:
            self._add_side(key, text)
        sep = QListWidgetItem("")
        sep.setFlags(Qt.NoItemFlags)
        sep.setSizeHint(QSize(0, 8))
        self.side.addItem(sep)
        for cat in CATEGORY_NAMES + []:
            self._add_side("cat:" + cat, f"{CAT_ICON.get(cat, '📁')}  {cat}")
        self.side.setCurrentRow(0)
        self.side.currentItemChanged.connect(self._filter_changed)

        self.model = DownloadModel(manager)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(2, ProgressDelegate(self.table))
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.ExtendedSelection)
        self.table.setEditTriggers(QTableView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(38)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for c, w in [(1, 90), (2, 170), (3, 100), (4, 80), (5, 150), (6, 50), (7, 110)]:
            hh.setSectionResizeMode(c, QHeaderView.Fixed)
            self.table.setColumnWidth(c, w)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.table.doubleClicked.connect(lambda _: self.open_selected())
        sp = QSplitter()
        sp.addWidget(self.side)
        sp.addWidget(self.table)
        sp.setStretchFactor(1, 1)
        sp.setHandleWidth(1)
        sp.setChildrenCollapsible(False)
        sp.setSizes([190, 990])
        self.setCentralWidget(sp)

        # status bar
        self.lbl_speed = QLabel("⬇ 0 B/s")
        self.lbl_counts = QLabel("")
        self.graph = SpeedGraph(manager)
        sb = self.statusBar()
        sb.addWidget(self.lbl_speed)
        sb.addWidget(self.lbl_counts)
        sb.addPermanentWidget(self.graph)

        # tray
        self.tray = QSystemTrayIcon(make_app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        tm = QMenu()
        tm.addAction("Open", self.bring_to_front)
        tm.addAction("Add URL...", lambda: (self.bring_to_front(), self.show_add_dialog()))
        tm.addAction("Stop all", self.manager.pause_all)
        tm.addAction("Start all", self.manager.start_all)
        tm.addSeparator()
        tm.addAction("Exit", self.quit_app)
        self.tray.setContextMenu(tm)
        self.tray.activated.connect(lambda r: self.bring_to_front() if r == QSystemTrayIcon.Trigger else None)
        self.tray.messageClicked.connect(self._tray_clicked)
        self.tray.show()

        # signals / events
        self.add_requested.connect(self.on_external_add)
        self.show_requested.connect(self.bring_to_front)
        self.notify.connect(lambda t, m: self.tray.showMessage(t, m, QSystemTrayIcon.Information, 5000))
        self.quit_requested.connect(self.quit_app)
        manager.subscribe(self._manager_event)
        QGuiApplication.clipboard().dataChanged.connect(self._clip_changed)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.refresh()
        if not start_hidden:
            self.show()

    # ------------------------------------------------------------------ sidebar / filtering
    def _add_side(self, key, text):
        it = QListWidgetItem(text)
        it.setData(Qt.UserRole, key)
        it.setData(Qt.UserRole + 1, text)
        self.side.addItem(it)

    def _filter_changed(self, cur, _prev=None):
        key = cur.data(Qt.UserRole) if cur else "all"
        if not key:
            return
        f = {
            "all": lambda i: True,
            "active": lambda i: i.status in ACTIVE,
            "waiting": lambda i: i.status in ("queued", "paused"),
            "done": lambda i: i.status == "completed",
            "error": lambda i: i.status == "error",
        }.get(key)
        if f is None and key.startswith("cat:"):
            cat = key[4:]
            f = lambda i, cat=cat: (i.category or ("Video" if i.kind == "video" else "Other")) == cat  # noqa: E731
        self.model.filter = f or (lambda i: True)
        self.refresh()

    def _update_side_counts(self):
        with self.manager.lock:
            items = list(self.manager.items)
        counts = {"all": len(items), "active": sum(i.status in ACTIVE for i in items),
                  "waiting": sum(i.status in ("queued", "paused") for i in items),
                  "done": sum(i.status == "completed" for i in items), "error": sum(i.status == "error" for i in items)}
        for cat in CATEGORY_NAMES:
            counts["cat:" + cat] = sum((i.category or ("Video" if i.kind == "video" else "Other")) == cat for i in items)
        for r in range(self.side.count()):
            it = self.side.item(r)
            key = it.data(Qt.UserRole)
            if key:
                n = counts.get(key, 0)
                it.setText(it.data(Qt.UserRole + 1) + (f"   ({n})" if n else ""))

    # ------------------------------------------------------------------ refresh
    def selected_ids(self):
        return {self.model.rows[i.row()].id for i in self.table.selectionModel().selectedRows()
                if i.row() < len(self.model.rows)}

    def refresh(self):
        sel = self.selected_ids()
        if self.model.refresh():
            sm = self.table.selectionModel()
            for r, it in enumerate(self.model.rows):
                if it.id in sel:
                    sm.select(self.model.index(r, 0), sm.Select | sm.Rows)
        st = self.manager.stats()
        self.lbl_speed.setText("⬇ " + (human_speed(st["speed"]) or "0 B/s"))
        self.lbl_counts.setText(f"Active {st['active']}  ·  Queued {st['queued']}  ·  Completed {st['completed']}")
        self.graph.update()
        self._update_side_counts()

    # ------------------------------------------------------------------ actions
    def show_add_dialog(self, payload: dict | None = None):
        dlg = AddDialog(self.settings, self, payload if isinstance(payload, dict) else None)
        if dlg.exec():
            for spec in dlg.result_items():
                self.manager.add(spec.pop("url"), spec.pop("kind"), spec.pop("filename", ""), spec.pop("folder"),
                                 spec.pop("start"), **spec)
            self.refresh()

    def show_settings(self):
        if SettingsDialog(self.settings, self).exec():
            self.manager.apply_settings()
            set_autostart(bool(self.settings["start_with_windows"]))

    def show_schedule(self):
        ScheduleDialog(self.settings, self).exec()

    def _selected_items(self):
        ids = self.selected_ids()
        return [i for i in self.model.rows if i.id in ids]

    def delete_selected(self):
        items = self._selected_items()
        if not items:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Delete")
        box.setText(f"Remove {len(items)} download(s) from the list?")
        b1 = box.addButton("Remove from list", QMessageBox.AcceptRole)
        b2 = box.addButton("Remove and delete file", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() in (b1, b2):
            self.manager.remove({i.id for i in items}, delete_files=box.clickedButton() is b2)
            self.refresh()

    def open_selected(self):
        for it in self._selected_items():
            if it.status == "completed" and it.path and os.path.exists(it.path):
                QDesktopServices.openUrl(QUrl.fromLocalFile(it.path))

    def open_folder(self):
        for it in self._selected_items():
            if it.path and os.path.exists(it.path):
                if sys.platform == "win32":
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(it.path)])
                else:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(it.path)))
            elif it.folder and os.path.isdir(it.folder):
                QDesktopServices.openUrl(QUrl.fromLocalFile(it.folder))

    def copy_url(self):
        items = self._selected_items()
        if items:
            self._ignore_clip_until = time.time() + 2
            QApplication.clipboard().setText("\n".join(i.url for i in items))

    def context_menu(self, pos):
        items = self._selected_items()
        if not items:
            return
        m = QMenu(self)
        done = all(i.status == "completed" for i in items)
        if done:
            m.addAction("Open", self.open_selected)
        m.addAction("Open folder", self.open_folder)
        m.addSeparator()
        m.addAction("Resume", lambda: self.manager.start({i.id for i in items}))
        m.addAction("Pause", lambda: self.manager.pause({i.id for i in items}))
        m.addAction("Download again", lambda: [self.manager.redownload(i.id) for i in items])
        m.addSeparator()
        m.addAction("Copy link", self.copy_url)
        m.addAction("Remove...", self.delete_selected)
        m.exec(self.table.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ external events
    def on_external_add(self, p: dict):
        kind = p.get("kind", "auto")
        url = p["url"]
        if kind == "auto":
            low = url.lower().split("?")[0]
            kind = "video" if (is_video_page_host(url) or low.endswith((".m3u8", ".mpd"))) else "http"
        p = dict(p, kind=kind)
        if self.settings["confirm_dialog"]:
            self.bring_to_front()
            self.show_add_dialog(p)
        else:
            hdr = p.get("headers") or {}
            self.manager.add(url, kind, p.get("filename", ""), None, True, referer=p.get("referer", ""),
                             cookie=p.get("cookie", ""), user_agent=p.get("user_agent", ""), headers=hdr,
                             page_url=p.get("page_url", ""), title=p.get("title", ""))
            self.notify.emit("Download added", p.get("title") or url)

    def _manager_event(self, event, item):  # called from worker threads -> signals only
        if event == "completed":
            self.notify.emit("Download complete", item.display_name)
        elif event == "error":
            self.notify.emit("Download failed", f"{item.display_name}\n{item.error[:120]}")
        elif event == "quit":
            self.quit_requested.emit()
        elif event == "power_action":
            self.notify.emit("All downloads finished",
                             "Shutting down in 60 s. Run 'shutdown /a' to cancel." if item == "shutdown" else "Going to sleep...")

    def _clip_changed(self):
        if not self.settings["clipboard_monitor"] or time.time() < self._ignore_clip_until:
            return
        text = (QApplication.clipboard().text() or "").strip()
        if text and text != self._clip_last and "\n" not in text and looks_downloadable(text):
            self._clip_last = text
            self._clip_pending = text
            self.tray.showMessage("Download link detected", "Click here to download:\n" + text[:100],
                                  QSystemTrayIcon.Information, 6000)

    def _tray_clicked(self):
        if self._clip_pending:
            url, self._clip_pending = self._clip_pending, ""
            self.bring_to_front()
            self.show_add_dialog({"url": url, "kind": "auto"})

    def bring_to_front(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------------ drag & drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        urls = [u.toString() for u in md.urls() if u.scheme() in ("http", "https")] if md.hasUrls() else []
        text = "\n".join(urls) or md.text()
        if text.strip():
            dlg_payload = {"url": text.strip(), "kind": "auto"}
            self.show_add_dialog(dlg_payload)

    # ------------------------------------------------------------------ closing
    def closeEvent(self, e):
        if not self._really_quit and self.settings["minimize_to_tray"] and self.tray.isVisible():
            e.ignore()
            self.hide()
            if not self._told_tray:
                self._told_tray = True
                self.tray.showMessage(APP_NAME, "Still running in the tray. Downloads continue.",
                                      QSystemTrayIcon.Information, 3000)
            return
        self._shutdown()
        e.accept()
        QApplication.quit()

    def quit_app(self):
        self._really_quit = True
        self._shutdown()
        QApplication.quit()

    def _shutdown(self):
        self.timer.stop()
        self.manager.shutdown()
        self.tray.hide()


def set_autostart(enabled: bool):
    if sys.platform != "win32":
        return
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                             winreg.KEY_SET_VALUE)
        if enabled:
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}" --minimized'
            else:
                pyw = sys.executable.replace("python.exe", "pythonw.exe")
                cmd = f'"{pyw}" "{os.path.abspath(sys.argv[0])}" --minimized'
            winreg.SetValueEx(key, "SuperSpeedDM", 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, "SuperSpeedDM")
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
    except OSError:
        pass
