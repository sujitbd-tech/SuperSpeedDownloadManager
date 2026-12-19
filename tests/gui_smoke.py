import os, sys, tempfile, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from rangeserver import serve
from ssdm.settings import Settings
from ssdm.manager import DownloadManager
from ssdm.ui.main_window import MainWindow
from ssdm.ui.dialogs import AddDialog, SettingsDialog, ScheduleDialog
from ssdm.ui.theme import QSS, make_app_icon, save_icon_files

root = tempfile.mkdtemp(); src = os.path.join(root, "src"); os.makedirs(src)
for n, mb in (("movie.mp4", 120), ("setup.exe", 60), ("book.pdf", 4)):
    with open(os.path.join(src, n), "wb") as f: f.write(os.urandom(mb * 1024 * 1024))
srv, port = serve(src)
app = QApplication([]); app.setStyleSheet(QSS)
s = Settings(os.path.join(root, "s.json")); s["download_dir"] = os.path.join(root, "dl"); s["speed_limit_kbps"] = 20000
m = DownloadManager(s, os.path.join(root, "d.json"))
for n in ("movie.mp4", "setup.exe", "book.pdf"): m.add(f"http://127.0.0.1:{port}/{n}")
m.add("http://127.0.0.1:%d/nope.zip" % port)
w = MainWindow(s, m); w.resize(1180, 640)
def snap():
    w.refresh(); w.grab().save("/tmp/main.png")
    d = AddDialog(s, w, {"url": f"http://127.0.0.1:{port}/movie.mp4", "kind": "auto"}); d.show()
    QTimer.singleShot(1500, lambda: (d.grab().save("/tmp/add.png"), d.close(), sd()))
def sd():
    dlg = SettingsDialog(s, w); dlg.show(); dlg.grab().save("/tmp/settings.png"); dlg.close()
    ScheduleDialog(s, w).grab().save("/tmp/sched.png")
    save_icon_files("/home/claude/SuperSpeedDM/assets")
    m.shutdown(); app.quit()
QTimer.singleShot(3500, snap)
app.exec(); print("gui smoke ok")
