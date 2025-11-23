# -*- coding: utf-8 -*-
# TR Gündem Botu - Masaüstü Uygulaması (PyQt5)
# Özellikler:
# - Uygulama ikonu, System Tray bildirimleri
# - Botu Başlat/Durdur
# - Minimum puan filtresi (SpinBox)
# - Döngü aralığı (saniye) (SpinBox) ve QTimer
# - Veritabanı görüntüleme (SQLite -> QTableView/QAbstractTableModel)
# - Arama kutusu, kaynak filtresi, son saat filtresi
# - Ayarlar paneli: API anahtarı, otomatik başlat, log dosyası yolu
# - Ayarları config.json’a kaydetme/yükleme
# - Logları GUI ve dosyaya yazma

import os
import sys
import json
import sqlite3
import datetime

from PyQt5.QtCore import Qt, QTimer, QAbstractTableModel, QModelIndex
from PyQt5.QtGui import QIcon, QColor
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QSpinBox, QLabel, QPlainTextEdit, QTabWidget,
    QLineEdit, QCheckBox, QFileDialog, QComboBox, QTableView, QMessageBox,
    QSystemTrayIcon, QMenu, QAction, QStyle
)

APP_NAME = "TR Gündem Haber Botu"
DB_PATH = "veritabani.db"
CONFIG_PATH = "config.json"
ICON_PATH = os.path.join("assets", "icon.ico")
LOG_DIR = "logs"

# -----------------------------
# Yardımcı: Config okuma/yazma
# -----------------------------
DEFAULT_CONFIG = {
    "min_puan": 12,
    "interval_s": 60,
    "api_key": "",
    "autostart": False,
    "log_path": os.path.join(LOG_DIR, "gundem_bot.log")
}

def load_config():
    if not os.path.exists(CONFIG_PATH):
        return DEFAULT_CONFIG.copy()
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        # defaultlarla birleştir (eksik anahtarları tamamla)
        cfg = DEFAULT_CONFIG.copy()
        cfg.update(data)
        return cfg
    except Exception:
        return DEFAULT_CONFIG.copy()

def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False

# -----------------------------
# Log yardımcıları
# -----------------------------
def ensure_log_dir():
    os.makedirs(LOG_DIR, exist_ok=True)

def append_file_log(path, text):
    try:
        ensure_log_dir()
        with open(path, "a", encoding="utf-8") as f:
            ts = datetime.datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
            f.write(f"{ts} {text}\n")
    except Exception:
        pass  # GUI log yine düşecek

# -----------------------------
# Veritabanı kurulum
# -----------------------------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS haberler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            baslik TEXT NOT NULL,
            puan INTEGER NOT NULL,
            kaynak TEXT,
            zaman TEXT
        )
    """)
    conn.commit()
    conn.close()

# -----------------------------
# Table Model
# -----------------------------
class HaberTableModel(QAbstractTableModel):
    HEADERS = ["ID", "Başlık", "Puan", "Kaynak", "Zaman"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.load()

    def load(self, min_puan=None, kaynak=None, text_query=None, last_hours=None):
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        query = "SELECT id, baslik, puan, kaynak, zaman FROM haberler WHERE 1=1"
        params = []

        if min_puan is not None:
            query += " AND puan >= ?"
            params.append(min_puan)
        if kaynak and kaynak in ("RSS", "API"):
            query += " AND kaynak = ?"
            params.append(kaynak)
        if text_query:
            query += " AND baslik LIKE ?"
            params.append(f"%{text_query}%")
        if last_hours and last_hours > 0:
            since = (datetime.datetime.now() - datetime.timedelta(hours=last_hours)).strftime("%Y-%m-%d %H:%M:%S")
            query += " AND zaman >= ?"
            params.append(since)

        query += " ORDER BY zaman DESC"
        cur.execute(query, params)
        self.rows = cur.fetchall()
        conn.close()
        self.layoutChanged.emit()

    def rowCount(self, parent=QModelIndex()):
        return len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.HEADERS)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        value = self.rows[index.row()][index.column()]
        if role == Qt.DisplayRole:
            return value
        if role == Qt.ForegroundRole and index.column() == 2:
            puan = self.rows[index.row()][2]
            if puan >= 14:
                return QColor("#2e7d32")  # yeşil
            elif puan <= 10:
                return QColor("#c62828")  # kırmızı
            else:
                return QColor("#f9a825")  # sarı
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.HEADERS[section]
        return None

# -----------------------------
# Ana Pencere
# -----------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        # Config yükle
        self.cfg = load_config()

        # İkon
        if os.path.exists(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))

        self.setWindowTitle(APP_NAME)
        self.resize(980, 700)

        # Durum
        self.bot_running = False
        self.loop_timer = QTimer(self)
        self.loop_timer.timeout.connect(self.bot_cycle)

        # Üst bar
        top_bar = QHBoxLayout()

        self.btn_start = QPushButton("Botu Başlat")
        self.btn_start.clicked.connect(self.start_bot)
        self.btn_stop = QPushButton("Botu Durdur")
        self.btn_stop.clicked.connect(self.stop_bot)
        self.btn_stop.setEnabled(False)

        self.lbl_status = QLabel("Durum: Durduruldu")
        self.lbl_status.setStyleSheet("color:#c62828; font-weight:bold;")

        self.spin_puan = QSpinBox()
        self.spin_puan.setRange(0, 100)
        self.spin_puan.setValue(int(self.cfg.get("min_puan", 12)))

        self.spin_interval = QSpinBox()
        self.spin_interval.setRange(5, 600)
        self.spin_interval.setValue(int(self.cfg.get("interval_s", 60)))

        top_bar.addWidget(self.btn_start)
        top_bar.addWidget(self.btn_stop)
        top_bar.addSpacing(10)
        top_bar.addWidget(QLabel("Minimum Puan Filtresi:"))
        top_bar.addWidget(self.spin_puan)
        top_bar.addSpacing(10)
        top_bar.addWidget(QLabel("Döngü Aralığı (sn):"))
        top_bar.addWidget(self.spin_interval)
        top_bar.addStretch(1)
        top_bar.addWidget(self.lbl_status)

        # Sekmeler
        tabs = QTabWidget()
        tabs.addTab(self.build_log_tab(), "Loglar")
        tabs.addTab(self.build_db_tab(), "Veritabanı")
        tabs.addTab(self.build_settings_tab(), "Ayarlar")

        # Ana layout
        central = QWidget()
        main_layout = QVBoxLayout(central)
        main_layout.addLayout(top_bar)
        main_layout.addWidget(tabs)
        self.setCentralWidget(central)

        # System Tray
        self.tray = QSystemTrayIcon(self)
        if os.path.exists(ICON_PATH):
            self.tray.setIcon(QIcon(ICON_PATH))
        else:
            self.tray.setIcon(self.style().standardIcon(QStyle.SP_ComputerIcon))
        self.tray.setToolTip(APP_NAME)
        tray_menu = QMenu()
        act_show = QAction("Göster", self)
        act_show.triggered.connect(self.showNormal)
        act_exit = QAction("Çıkış", self)
        act_exit.triggered.connect(self.close)
        tray_menu.addAction(act_show)
        tray_menu.addAction(act_exit)
        self.tray.setContextMenu(tray_menu)
        self.tray.show()

        # Log klasörü hazırla
        ensure_log_dir()
        self.log_file = self.cfg.get("log_path", os.path.join(LOG_DIR, "gundem_bot.log"))

        # İlk yükleme
        self.log("Uygulama başlatıldı.", tag="bilgi")
        self.refresh_table()

        # Otomatik başlat ayarı
        if bool(self.cfg.get("autostart", False)):
            self.start_bot()

    # -------------------------
    # Sekme: Loglar
    # -------------------------
    def build_log_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)

        filter_bar = QHBoxLayout()
        self.combo_log_filter = QComboBox()
        self.combo_log_filter.addItems(["Hepsi", "Gönderilen", "Hata", "Bilgi"])
        self.combo_log_filter.currentTextChanged.connect(self.apply_log_filter)

        self.btn_clear_log = QPushButton("Logları Temizle")
        self.btn_clear_log.clicked.connect(lambda: self.log_area.setPlainText(""))

        filter_bar.addWidget(QLabel("Log filtresi:"))
        filter_bar.addWidget(self.combo_log_filter)
        filter_bar.addStretch(1)
        filter_bar.addWidget(self.btn_clear_log)

        self.log_area = QPlainTextEdit()
        self.log_area.setReadOnly(True)
        self.log_area.setStyleSheet("font-family: Consolas, monospace;")

        layout.addLayout(filter_bar)
        layout.addWidget(self.log_area)
        return w

    def apply_log_filter(self, _):
        self.log(f"Log filtresi değiştirildi: {self.combo_log_filter.currentText()}", tag="bilgi")

    def log(self, text, tag="bilgi"):
        ts = datetime.datetime.now().strftime("[%H:%M:%S]")
        icon = {"gonder": "📤", "hata": "⛔", "bilgi": "🔵"}.get(tag, "ℹ️")
        line = f"{ts} {icon} {text}"
        self.log_area.appendPlainText(line)
        append_file_log(self.log_file, line)

    # -------------------------
    # Sekme: Veritabanı
    # -------------------------
    def build_db_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)

        # Filtre bar
        filter_bar = QHBoxLayout()
        self.db_min_puan = QSpinBox()
        self.db_min_puan.setRange(0, 100)
        self.db_min_puan.setValue(0)
        self.db_source = QComboBox()
        self.db_source.addItems(["Hepsi", "RSS", "API"])
        self.db_text = QLineEdit()
        self.db_text.setPlaceholderText("Başlıkta ara...")
        self.db_last_hours = QSpinBox()
        self.db_last_hours.setRange(0, 168)
        self.db_last_hours.setValue(24)

        btn_refresh = QPushButton("Yenile")
        btn_refresh.clicked.connect(self.refresh_table)

        filter_bar.addWidget(QLabel("Min puan:"))
        filter_bar.addWidget(self.db_min_puan)
        filter_bar.addSpacing(10)
        filter_bar.addWidget(QLabel("Kaynak:"))
        filter_bar.addWidget(self.db_source)
        filter_bar.addSpacing(10)
        filter_bar.addWidget(QLabel("Arama:"))
        filter_bar.addWidget(self.db_text)
        filter_bar.addSpacing(10)
        filter_bar.addWidget(QLabel("Son saat:"))
        filter_bar.addWidget(self.db_last_hours)
        filter_bar.addStretch(1)
        filter_bar.addWidget(btn_refresh)

        # Tablo
        self.table_model = HaberTableModel(self)
        self.table_view = QTableView()
        self.table_view.setModel(self.table_model)
        self.table_view.setSelectionBehavior(QTableView.SelectRows)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.setSortingEnabled(False)
        self.table_view.horizontalHeader().setStretchLastSection(True)

        layout.addLayout(filter_bar)
        layout.addWidget(self.table_view)
        return w

    def refresh_table(self):
        min_puan = self.db_min_puan.value() if hasattr(self, "db_min_puan") else None
        kaynak = self.db_source.currentText() if hasattr(self, "db_source") else None
        if kaynak == "Hepsi":
            kaynak = None
        text_query = self.db_text.text() if hasattr(self, "db_text") else None
        last_hours = self.db_last_hours.value() if hasattr(self, "db_last_hours") else None
        self.table_model.load(min_puan=min_puan, kaynak=kaynak, text_query=text_query, last_hours=last_hours)
        self.log("Veritabanı tablosu güncellendi.", tag="bilgi")

    # -------------------------
    # Sekme: Ayarlar
    # -------------------------
    def build_settings_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)

        self.edit_api_key = QLineEdit(self.cfg.get("api_key", ""))
        self.edit_api_key.setPlaceholderText("API anahtarı (opsiyonel)")
        self.chk_autostart = QCheckBox("Uygulama açılınca botu otomatik başlat")
        self.chk_autostart.setChecked(bool(self.cfg.get("autostart", False)))
        self.edit_log_path = QLineEdit(self.cfg.get("log_path", os.path.join(LOG_DIR, "gundem_bot.log")))
        self.edit_log_path.setPlaceholderText("Log dosyası yolu")
        btn_browse_log = QPushButton("Gözat")
        btn_browse_log.clicked.connect(self.browse_log_path)

        save_bar = QHBoxLayout()
        btn_save = QPushButton("Ayarları Kaydet")
        btn_save.clicked.connect(self.save_settings)
        save_bar.addStretch(1)
        save_bar.addWidget(btn_save)

        layout.addWidget(QLabel("API anahtarı:"))
        layout.addWidget(self.edit_api_key)
        layout.addWidget(self.chk_autostart)
        layout.addWidget(QLabel("Log dosyası:"))
        h = QHBoxLayout()
        h.addWidget(self.edit_log_path)
        h.addWidget(btn_browse_log)
        layout.addLayout(h)
        layout.addLayout(save_bar)
        layout.addStretch(1)
        return w

    def browse_log_path(self):
        path, _ = QFileDialog.getSaveFileName(self, "Log dosyası seç", "", "Log Files (*.log);;All Files (*)")
        if path:
            self.edit_log_path.setText(path)

    def save_settings(self):
        self.cfg["min_puan"] = self.spin_puan.value()
        self.cfg["interval_s"] = self.spin_interval.value()
        self.cfg["api_key"] = self.edit_api_key.text().strip()
        self.cfg["autostart"] = bool(self.chk_autostart.isChecked())
        self.cfg["log_path"] = self.edit_log_path.text().strip() or os.path.join(LOG_DIR, "gundem_bot.log")
        ok = save_config(self.cfg)
        self.log_file = self.cfg["log_path"]
        msg = "Ayarlar kaydedildi." if ok else "Ayarlar kaydedilemedi!"
        self.log(msg, tag="bilgi" if ok else "hata")
        QMessageBox.information(self, "Ayarlar", msg)

    # -------------------------
    # Bot kontrol ve döngü
    # -------------------------
    def start_bot(self):
        if self.bot_running:
            return
        self.bot_running = True
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.lbl_status.setText("Durum: Çalışıyor")
        self.lbl_status.setStyleSheet("color:#2e7d32; font-weight:bold;")

        interval_ms = self.spin_interval.value() * 1000
        self.loop_timer.start(interval_ms)
        self.log(f"Bot başlatıldı (Puan filtresi = {self.spin_puan.value()})", tag="bilgi")

        # İlk döngüyü hemen çalıştır
        self.bot_cycle()

    def stop_bot(self):
        if not self.bot_running:
            return
        self.bot_running = False
        self.loop_timer.stop()
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.lbl_status.setText("Durum: Durduruldu")
        self.lbl_status.setStyleSheet("color:#c62828; font-weight:bold;")
        self.log("Bot durduruldu.", tag="hata")

    def bot_cycle(self):
        """Gerçek entegrasyon noktan: buraya RSS/API çekim ve DB yazımını bağla.
        Aşağıda sadece DB’den min puana göre ‘gönderilecek’ haberleri logluyoruz."""
        if not self.bot_running:
            return

        min_puan = self.spin_puan.value()
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""
            SELECT id, baslik, puan, kaynak FROM haberler
            WHERE puan >= ?
            ORDER BY zaman DESC
            LIMIT 12
        """, (min_puan,))
        rows = cur.fetchall()
        conn.close()

        sent_count = 0
        for rid, baslik, puan, kaynak in rows:
            self.log(f"Gönderildi: {baslik} (Puan: {puan}, Kaynak: {kaynak or '-'})", tag="gonder")
            sent_count += 1

        self.log(f"Döngüde gönderilen toplam haber: {sent_count}", tag="bilgi")
        if self.tray.isSystemTrayAvailable():
            self.tray.showMessage(APP_NAME, f"Gönderilen: {sent_count}", QSystemTrayIcon.Information, 2500)

    # -------------------------
    # Pencere olayları
    # -------------------------
    def closeEvent(self, event):
        reply = QMessageBox.question(self, "Çıkış", "Uygulamayı kapatmak istiyor musun?",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            event.accept()
        else:
            event.ignore()

    def changeEvent(self, event):
        # Simge durumuna alındığında tray’e gizleme (opsiyonel)
        try:
            if event.type() == event.WindowStateChange and self.isMinimized():
                self.hide()
                if self.tray.isSystemTrayAvailable():
                    self.tray.showMessage(APP_NAME, "Arka planda çalışıyor.", QSystemTrayIcon.Information, 1500)
        except Exception:
            pass

# -----------------------------
# Uygulama Girişi
# -----------------------------
def main():
    init_db()
    os.makedirs("assets", exist_ok=True)
    ensure_log_dir()

    app = QApplication(sys.argv)
    app.setStyle("fusion")  # basit tema

    win = MainWindow()
    win.show()

    sys.exit(app.exec_())

if __name__ == "__main__":
    main()