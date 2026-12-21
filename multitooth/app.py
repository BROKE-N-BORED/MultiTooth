"""MultiTooth. Native Qt window.

Identity: a small movie room seen from above. The screen glows at the
top, the couch sits in the middle, and your speakers appear where you
put them. Tabs keep one job per screen: Room, Bluetooth, Speakers.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from multitooth import core, loglayer  # noqa: E402
from multitooth.core import AudioError  # noqa: E402

from PySide6.QtCore import (Qt, QSettings, QThread, QTimer, Signal,
                            QLockFile, QDir)
from PySide6.QtGui import QAction, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QFrame, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QPushButton, QRadioButton,
                               QScrollArea, QSlider, QTabWidget, QVBoxLayout,
                               QWidget)

# One token set (entry 072: dark gray base, lighter raised surfaces,
# desaturated amber accent, no pure black, no pure white).
STYLE = """
QWidget { background:#17131d; color:#ece5d8; font-size:13px; }
QLabel, QCheckBox, QRadioButton { background:transparent; }
QTabWidget::pane { border:1px solid #3a3049; border-radius:12px; }
QTabBar::tab { background:#221c2e; padding:12px 26px; border:1px solid #3a3049;
  border-bottom:none; border-top-left-radius:10px; border-top-right-radius:10px; }
QTabBar::tab:selected { background:#2e253f; color:#f2c98a; }
QPushButton { background:#2e253f; border:1px solid #55456e; border-radius:10px;
  padding:8px 16px; min-height:28px; }
QPushButton:hover { background:#3a2f50; }
QPushButton:pressed { background:#241b33; }
QPushButton:disabled { color:#7d7390; background:#1e1928; }
QPushButton#start { background:#8a5a1e; color:#fff3df; border:1px solid #d9a45c;
  font-size:19px; font-weight:bold; border-radius:14px; }
QPushButton#stop { font-size:19px; font-weight:bold; border-radius:14px; }
QPushButton:focus, QCheckBox:focus, QComboBox:focus, QListWidget:focus,
QRadioButton:focus, QSlider:focus, QTabBar::tab:focus {
  border:2px solid #f2c98a; }
QListWidget, QComboBox, QPlainTextEdit { background:#1e1928;
  border:1px solid #3a3049; border-radius:10px; padding:6px; }
QFrame#card { background:#221c2e; border:1px solid #3a3049; border-radius:12px; }
QLabel#hint { color:#b9adc9; }
QLabel#status { font-weight:bold; }
QMenuBar, QMenu { background:#1e1928; }
QMenu::item:selected { background:#3a2f50; }
QSlider::groove:horizontal { height:8px; background:#3a3049; border-radius:4px; }
QSlider::handle:horizontal { width:24px; margin:-8px 0; border-radius:12px;
  background:#d9a45c; border:1px solid #8a5a1e; }
/* Indicators are drawn HERE, never left to the system style. With an
   app stylesheet and no indicator rules, Qt drew no box at all for an
   unchecked checkbox or radio on a real Mint PC (photo, 2026-12-10),
   so there was nothing to see or tick. Big, amber, filled when on. */
QCheckBox, QRadioButton { spacing:12px; }
QCheckBox::indicator { width:26px; height:26px; border:2px solid #d9a45c;
  border-radius:6px; background:#17131d; }
QCheckBox::indicator:checked { background:#d9a45c; border:2px solid #f2c98a; }
QRadioButton::indicator { width:24px; height:24px; border:2px solid #d9a45c;
  border-radius:13px; background:#17131d; }
QRadioButton::indicator:checked { background:#d9a45c; border:2px solid #f2c98a; }
QLabel#speaker { font-size:16px; font-weight:bold; }
"""

ROLE_SPOTS = {   # x, y as fractions of the room
    "Front": (0.50, 0.20), "Center": (0.50, 0.13), "Left": (0.10, 0.45),
    "Right": (0.90, 0.45), "Rear": (0.50, 0.82), "Same sound": (0.50, 0.68),
}

HOW_TO = """HOW TO USE MULTITOOTH

The movie setup (one speaker in front, one behind you)
1. Bluetooth tab: put the speaker in pairing mode, press Scan, click
   its name, press Pair. Speakers already paired in Mint settings are
   already in the list. Press Connect for each one you want.
2. Speakers tab: tick Use this speaker on the computer speakers
   and give them the job Front. Tick Use this speaker on the
   Bluetooth speaker behind you and give it Rear.
   Press Test sound if you are not sure which is which.
3. Room tab: pick Movie front + rear, then press Start.
4. Play the movie. Turn the rear speaker volume down a little so it
   feels like the room, not a second TV.

While MultiTooth is started it keeps watch. If the browser tries
to play straight to a speaker and sneak around the app, MultiTooth
catches it and moves it in, and the Room tab says what is playing
through MultiTooth.

If the speakers do not line up
Bluetooth is slower than the computer speakers, so the computer
has to wait. On the Room tab while started: press Use 180 ms as a
starting point, press Sync clicks, then move the hold-back slider
and press Apply delay until you hear one clean click. The app
re-applies the routing for you. 180 is only a starting point, not
a promise; your ears finish the job.

The three ways to split sound
Same sound everywhere: every ticked speaker plays the full sound.
Movie front + rear: works with normal stereo movies and browser
sound. The rear is never silent.
True surround: real separate front, rear and center channels, only
when the movie itself has surround sound (5.1). The separate bass
channel is not sent anywhere.

Good to know
Stop puts sound back on the speaker you had before. Closing the app
does the same. Your setup is remembered and loaded next time, and
the app says so. Some Bluetooth adapters stutter with many speakers
at once; two is usually fine. If a movie was already open and stays
on one speaker after Start, pause it and play it again.
"""


class Worker(QThread):
    done = Signal(object, object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(), None)
        except Exception as e:      # shown in plain words, never swallowed
            self.done.emit(None, e)


class StreamWatcher(QThread):
    """Catches programs that start after Start, or get restored by
    the sound system straight to a remembered Bluetooth speaker.
    Cheap pass every 1.5 seconds, off the UI thread, stopped for
    good by Stop and by closing the app."""
    checked = Signal(object, object)

    def __init__(self, audio):
        super().__init__()
        self.audio = audio
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        while not self._stop:
            try:
                self.checked.emit(self.audio.catch_streams(), None)
            except Exception as e:
                self.checked.emit(None, e)
            for _ in range(15):          # 1.5 s, quick to stop
                if self._stop:
                    return
                self.msleep(100)


class RoomView(QWidget):
    """The room from above: screen, couch, and the speakers you picked."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(420, 320)
        self.placed = []            # (role, label)
        self.playing = False

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#120e18"))
        # rug
        p.setBrush(QColor("#2a1f33")); p.setPen(QPen(QColor("#4a3558"), 2))
        p.drawRoundedRect(int(w * .07), int(h * .06), int(w * .86),
                          int(h * .88), 26, 26)
        # screen, glowing warmer while playing
        p.setBrush(QColor("#f2c98a" if self.playing else "#6e5a7d"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(int(w * .28), int(h * .025), int(w * .44), 14, 7, 7)
        p.setPen(QColor("#b9adc9")); p.setFont(QFont("Sans", 10))
        p.drawText(0, int(h * .025) + 30, w, 18, Qt.AlignCenter, "screen")
        # couch
        p.setBrush(QColor("#4c3550")); p.setPen(QPen(QColor("#6e4f72"), 2))
        p.drawRoundedRect(int(w * .36), int(h * .46), int(w * .28),
                          int(h * .13), 16, 16)
        p.setPen(QColor("#ece5d8"))
        p.drawText(int(w * .36), int(h * .46), int(w * .28), int(h * .13),
                   Qt.AlignCenter, "you")
        counts = {}
        for role, label in self.placed:
            n = counts.get(role, 0); counts[role] = n + 1
            fx, fy = ROLE_SPOTS.get(role, (0.5, 0.68))
            x = int(w * fx) + (n * 46 - 23 if n else 0)
            y = int(h * fy)
            if self.playing:        # sound rings, still and cheap
                p.setBrush(Qt.NoBrush)
                for r, alpha in ((30, 120), (44, 60)):
                    c = QColor("#d9a45c"); c.setAlpha(alpha)
                    p.setPen(QPen(c, 2)); p.drawEllipse(x - r, y - r, 2 * r, 2 * r)
            p.setBrush(QColor("#2e253f")); p.setPen(QPen(QColor("#d9a45c"), 2))
            p.drawRoundedRect(x - 17, y - 22, 34, 44, 8, 8)
            p.setBrush(QColor("#d9a45c")); p.setPen(Qt.NoPen)
            p.drawEllipse(x - 9, y - 2, 18, 18)
            p.drawEllipse(x - 4, y - 16, 8, 8)
            p.setPen(QColor("#ece5d8")); p.setFont(QFont("Sans", 9))
            p.drawText(x - 80, y + 24, 160, 28,
                       Qt.AlignCenter | Qt.TextWordWrap,
                       "%s\n%s" % (role, label[:22]))
        if not self.placed:
            p.setPen(QColor("#b9adc9")); p.setFont(QFont("Sans", 11))
            p.drawText(20, int(h * .72), w - 40, 44,
                       Qt.AlignCenter | Qt.TextWordWrap,
                       "No speakers placed yet. Tick speakers on the "
                       "Speakers tab and they will show up in this room.")
        p.end()


class NoWheelSlider(QSlider):
    """Scrolling the page must never turn a speaker down.

    A plain QSlider eats the mouse wheel and moves 3 points a notch
    (probed), and these sliders span the whole card, so scrolling the
    Speakers tab drives volumes toward 0 while the page sits still.
    Ignore the wheel and let the scroll area have it. Dragging and
    the keyboard still work.
    """
    def wheelEvent(self, event):
        event.ignore()


class NoWheelCombo(QComboBox):
    """Same trap: one wheel notch changed a blank job to Front."""
    def wheelEvent(self, event):
        event.ignore()


def _label(text, hint=False):
    lab = QLabel(text)
    lab.setWordWrap(True)
    if hint:
        lab.setObjectName("hint")
    return lab


def _button(text, fn):
    b = QPushButton(text)
    b.setMinimumHeight(44)          # entry 042 working standard
    b.clicked.connect(fn)
    return b


class MainWindow(QMainWindow):
    def __init__(self, bluetooth=None, audio=None, config_dir=core.CONFIG_DIR):
        super().__init__()
        self.bt = bluetooth or core.Bluetooth()
        self.audio = audio or core.Audio(config_dir=config_dir)
        self.config_dir = config_dir
        self.devices, self.sinks, self.rows = [], [], {}
        self.shown_devices = []
        self.show_unnamed = False      # junk starts out of the way
        self.running = False
        self.last_detail = ""
        self._workers = []
        self._watcher = None
        self._running_mode = ""
        self._running_setups = []
        self.saved = core.load_config(config_dir)
        loglayer.setup(config_dir)
        self.setWindowTitle("MultiTooth")
        self.resize(1020, 680)      # fits a 1366 by 768 screen
        self._menus()
        self.tabs = QTabWidget()
        self.tabs.addTab(self._room_tab(), "Room")
        self.tabs.addTab(self._bluetooth_tab(), "Bluetooth")
        self.tabs.addTab(self._speakers_tab(), "Speakers")
        outer = QWidget(); lay = QVBoxLayout(outer)
        lay.addWidget(self.tabs)
        bar = QHBoxLayout()
        self.light = QLabel("●")
        self.light.setStyleSheet("color:#7d7390; font-size:18px;")
        self.state_word = QLabel("Not playing")
        self.state_word.setStyleSheet("font-weight:bold;")
        self.status_label = _label("")
        self.status_label.setObjectName("status")
        bar.addWidget(self.light); bar.addWidget(self.state_word)
        bar.addWidget(self.status_label, 1)
        bar.addWidget(_button("Details", self.show_detail))
        lay.addLayout(bar)
        self.setCentralWidget(outer)
        settings = QSettings("Broke n Bored", "MultiTooth")
        geo = settings.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        try:
            if self.audio.cleanup_leftovers():
                self.status("Cleaned up sound routing left over from last time.")
        except Exception as e:
            self._error(e)
        self.refresh_bluetooth(quiet=True)
        self.refresh_speakers(quiet=True)
        self._sync_room()
        if self.saved:
            self.status("Your saved setup was loaded. Check the room, "
                        "then press Start.")
        elif not self.status_label.text():
            self.status("Nothing is picked yet. The checklist shows the way.")

    # ---------------------------------------------------------------- menus
    def _menus(self):
        file_menu = self.menuBar().addMenu("File")
        for text, fn in [("Refresh Bluetooth", lambda: self.refresh_bluetooth()),
                         ("Refresh speakers", lambda: self.refresh_speakers()),
                         ("Quit", self.close)]:
            a = QAction(text, self); a.triggered.connect(fn)
            file_menu.addAction(a)
        go = self.menuBar().addMenu("Go to")
        for i, text in enumerate(["Room", "Bluetooth", "Speakers"]):
            a = QAction(text, self)
            a.triggered.connect(lambda _c=False, i=i: self.tabs.setCurrentIndex(i))
            go.addAction(a)
        help_menu = self.menuBar().addMenu("Help")
        for text, fn in [("How to Use", lambda: self._text_dialog(
                             "How to Use", HOW_TO)),
                         ("Debug report", lambda: self._text_dialog(
                             "Debug report", loglayer.report()))]:
            a = QAction(text, self); a.triggered.connect(fn)
            help_menu.addAction(a)

    def _text_dialog(self, title, text):
        d = QDialog(self); d.setWindowTitle(title); d.resize(640, 520)
        lay = QVBoxLayout(d)
        view = QPlainTextEdit(text); view.setReadOnly(True)
        lay.addWidget(view)         # long text scrolls, never clips
        lay.addWidget(_button("Close", d.accept))
        d.exec()

    # ------------------------------------------------------------------ tabs
    def _room_tab(self):
        page = QWidget(); lay = QHBoxLayout(page)
        left = QVBoxLayout()
        self.room = RoomView(); left.addWidget(self.room, 1)
        lay.addLayout(left, 3)
        right = QVBoxLayout()
        card = QFrame(); card.setObjectName("card")
        card_lay = QVBoxLayout(card)
        card_lay.addWidget(_label("Getting sound in the room"))
        self.checklist = QLabel(""); self.checklist.setWordWrap(True)
        card_lay.addWidget(self.checklist)
        self.setup_card = card
        right.addWidget(card)
        self.split_label = _label("How should the sound be split?")
        right.addWidget(self.split_label)
        self.mode_hints = []
        self.mode_buttons = {}
        notes = {
            "same": "Every ticked speaker plays the full sound.",
            "movie": "Front plays the movie. Rear plays it too, so a "
                     "normal stereo movie is never silent behind you. "
                     "Turn the rear volume down until it feels like the room.",
            "surround": "Real separate channels, only when the movie "
                        "itself has surround sound (5.1). The separate "
                        "bass channel is not sent anywhere.",
        }
        for key, text in core.MODES.items():
            radio = QRadioButton(text)      # none picked for you
            radio.setMinimumHeight(32)
            radio.toggled.connect(lambda _c: self._sync_room())
            self.mode_buttons[key] = radio
            right.addWidget(radio)
            hint = _label("    " + notes[key], hint=True)
            self.mode_hints.append(hint)
            right.addWidget(hint)
        if self.saved and self.saved.get("mode") in self.mode_buttons:
            self.mode_buttons[self.saved["mode"]].setChecked(True)
        row = QHBoxLayout()
        self.start_btn = _button("Start", self.start)
        self.start_btn.setObjectName("start"); self.start_btn.setMinimumHeight(60)
        self.stop_btn = _button("Stop", self.stop)
        self.stop_btn.setObjectName("stop"); self.stop_btn.setMinimumHeight(60)
        self.stop_btn.setEnabled(False)
        row.addWidget(self.start_btn); row.addWidget(self.stop_btn)
        right.addLayout(row)
        self.now_label = _label("Nothing is playing through MultiTooth "
                                "yet. Press Start, then start your movie.")
        right.addWidget(self.now_label)
        self.sync_card = QFrame(); self.sync_card.setObjectName("card")
        sync = QVBoxLayout(self.sync_card)
        sync.addWidget(_label("Speakers out of sync?"))
        sync.addWidget(_label("Bluetooth is slower, so hold the computer "
                              "speakers back until the clicks line up.",
                              hint=True))
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Hold back ms"))
        self.sync_slider = NoWheelSlider(Qt.Horizontal)
        self.sync_slider.setRange(0, 600); self.sync_slider.setValue(0)
        self.sync_slider.setMinimumHeight(36)
        self.sync_value = QLabel("0"); self.sync_value.setMinimumWidth(38)
        self.sync_slider.valueChanged.connect(
            lambda v: self.sync_value.setText(str(v)))
        srow.addWidget(self.sync_slider, 1); srow.addWidget(self.sync_value)
        sync.addLayout(srow)
        brow = QHBoxLayout()
        brow.addWidget(_button("Use 180 ms", self.use_180))
        brow.addWidget(_button("Apply delay", self.apply_delay))
        sync.addLayout(brow)
        sync.addWidget(_button("Sync clicks", self.sync_clicks))
        sync.addWidget(_label("180 is a starting point, not a promise. "
                              "One clean click is in sync; a double "
                              "click means move the slider and Apply "
                              "again.", hint=True))
        self.sync_card.setVisible(False)   # running state only
        right.addWidget(self.sync_card)
        right.addStretch(1)
        lay.addLayout(right, 2)
        return page

    def _bluetooth_tab(self):
        page = QWidget(); lay = QVBoxLayout(page)
        lay.addWidget(_label("Put a speaker in pairing mode, press Scan, "
                             "click its name, then press Pair. Speakers you "
                             "already paired in Mint settings show up here "
                             "too. Audio devices are listed first. "
                             "Devices with no name are kept out of the "
                             "way below."))
        self.bt_list = QListWidget()
        lay.addWidget(self.bt_list, 1)
        hidden_row = QHBoxLayout()
        self.unnamed_label = _label("", hint=True)
        self.unnamed_btn = _button("Show them anyway",
                                   self._toggle_unnamed)
        hidden_row.addWidget(self.unnamed_label, 1)
        hidden_row.addWidget(self.unnamed_btn)
        lay.addLayout(hidden_row)
        row = QHBoxLayout()
        for text, fn in [("Scan", self.scan), ("Pair", self.pair),
                         ("Connect", self.connect),
                         ("Disconnect", self.disconnect),
                         ("Refresh", lambda: self.refresh_bluetooth())]:
            row.addWidget(_button(text, fn))
        lay.addLayout(row)
        return page

    def _speakers_tab(self):
        page = QWidget(); lay = QVBoxLayout(page)
        lay.addWidget(_label("Tick Use this speaker on each speaker you want, then give "
                             "it a job. The computer speakers are in this "
                             "list too. Volume changes the real speaker "
                             "right away. Delay takes effect at Start."))
        self.speaker_box = QVBoxLayout()
        holder = QWidget(); holder.setLayout(self.speaker_box)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        scroll.setWidget(holder)
        lay.addWidget(scroll, 1)
        lay.addWidget(_button("Refresh speakers",
                              lambda: self.refresh_speakers()))
        return page

    # --------------------------------------------------------------- helpers
    def status(self, text):
        self.status_label.setText(text)
        loglayer.log.info(text)

    def _set_state(self, word, color):
        self.state_word.setText(word)       # word plus light, never color alone
        self.light.setStyleSheet("color:%s; font-size:18px;" % color)

    def _error(self, e):
        loglayer.note_error(e)
        if isinstance(e, AudioError):
            self.last_detail = e.detail or e.plain
            self.status(e.plain)
        else:
            self.last_detail = repr(e)
            self.status("Something went wrong. Your picks are still here. "
                        "Details has the exact error.")

    def show_detail(self):
        self._text_dialog("Details", self.last_detail or
                          "No problem has happened yet.")

    def _bg(self, work, done):
        worker = Worker(work)
        self._workers.append(worker)
        worker.done.connect(done)
        worker.finished.connect(lambda: self._workers.remove(worker)
                                if worker in self._workers else None)
        worker.start()

    def mode(self):
        for key, radio in self.mode_buttons.items():
            if radio.isChecked():
                return key
        return ""

    def setups(self):
        return [core.SpeakerSetup(name, r["role"].currentText(),
                                  r["volume"].value(), r["delay"].value())
                for name, r in self.rows.items() if r["use"].isChecked()]

    def _sync_room(self):
        names = {s.name: s.plain_name for s in self.sinks}
        picked = self.setups() if hasattr(self, "rows") else []
        self.room.placed = [(s.role, names.get(s.sink, s.sink))
                            for s in picked if s.role]
        self.room.playing = self.running
        self.room.update()
        steps = [
            (True, "Open the app"),
            (bool(self.sinks), "Have a speaker connected (Bluetooth tab)"),
            (bool(picked) and all(s.role and s.volume > 0 for s in picked),
             "Tick Use this speaker and give each a job (Speakers tab)"),
            (bool(self.mode()), "Pick how to split the sound, then Start"),
        ]
        self.checklist.setText("\n".join(
            ("[x] " if done else "[ ] ") + text for done, text in steps))

    # ------------------------------------------------------------- Bluetooth
    def _toggle_unnamed(self):
        self.show_unnamed = not self.show_unnamed
        self._show_devices()

    def _show_devices(self):
        self.bt_list.clear()
        shown, hidden = core.split_devices(self.devices)
        self.shown_devices = shown + (hidden if self.show_unnamed else [])
        for d in self.shown_devices:
            kind = "speaker / audio" if d.audio else "other device"
            state = ("connected" if d.connected else
                     "paired" if d.paired else "not paired")
            text = "%s   (%s, %s)" % (d.display_name, kind, state)
            if self.show_unnamed and d in hidden:
                # Only in this revealed view, and only so rows can be
                # told apart. The address is never the name.
                text += "   " + d.address
            item = QListWidgetItem(text)
            item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            self.bt_list.addItem(item)
        if not self.shown_devices:
            self.bt_list.addItem("No named Bluetooth devices found yet. "
                                 "Put a speaker in pairing mode and "
                                 "press Scan.")
        count = len(hidden)
        self.unnamed_label.setVisible(bool(count))
        self.unnamed_btn.setVisible(bool(count))
        if count:
            self.unnamed_label.setText(
                "%d unnamed %s %s. %s not broadcast a name, so nobody "
                "can tell what %s." % (
                    count, "device" if count == 1 else "devices",
                    "shown" if self.show_unnamed else "hidden",
                    "It does" if count == 1 else "They do",
                    "it is" if count == 1 else "they are"))
            self.unnamed_btn.setText("Hide them again" if self.show_unnamed
                                     else "Show them anyway")

    def refresh_bluetooth(self, quiet=False):
        try:
            self.devices = self.bt.devices()
        except Exception as e:
            self.devices = []
            self.last_detail = getattr(e, "detail", repr(e))
            if not quiet:
                self._error(e)
        self._show_devices()

    def scan(self):
        self._set_state("Scanning", "#d9a45c")
        self.status("Scanning for Bluetooth devices for 8 seconds.")
        def done(devices, error):
            self._set_state("Playing" if self.running else "Not playing",
                            "#7fc97f" if self.running else "#7d7390")
            if error:
                return self._error(error)
            self.devices = devices; self._show_devices()
            self.status("Scan done. Click a speaker, then Pair or Connect.")
        self._bg(self.bt.scan, done)

    def _bt_action(self, fn, doing, done_text):
        row = self.bt_list.currentRow()
        if row < 0 or row >= len(self.shown_devices):
            self.status("Click a device in the Bluetooth list first.")
            return
        d = self.shown_devices[row]   # the row on screen, not the full list
        self._set_state("Working", "#d9a45c")
        self.status("%s %s." % (doing, d.display_name))
        def done(_r, error):
            self._set_state("Playing" if self.running else "Not playing",
                            "#7fc97f" if self.running else "#7d7390")
            if error:
                self._error(error)
            else:
                self.status(done_text % d.display_name)
            self.refresh_bluetooth(quiet=True)
            self.refresh_speakers(quiet=True)
            self._sync_room()
        self._bg(lambda: fn(d.address), done)

    def pair(self):
        self._bt_action(self.bt.pair, "Pairing with",
                        "%s is paired and connected. Find it on the "
                        "Speakers tab.")

    def connect(self):
        self._bt_action(self.bt.connect, "Connecting to",
                        "%s is connected. Find it on the Speakers tab.")

    def disconnect(self):
        self._bt_action(self.bt.disconnect, "Disconnecting",
                        "%s is disconnected.")

    # -------------------------------------------------------------- speakers
    def _starting_volume(self, sink, old, keep):
        """Never silently 0. In-session picks are the user's, a current
        saved setup is too, but an unversioned v1.0 config could hold
        wheel-zeroed volumes, so its zeros are ignored once. Then the
        speaker's real current level, then 80."""
        if old:
            return int(old["volume"])
        if keep and keep.get("volume") is not None:
            saved = max(0, min(100, int(keep["volume"])))
            if saved > 0 or (self.saved or {}).get("version", 1) >= 2:
                return saved
        if sink.volume:
            return max(1, min(100, int(sink.volume)))
        return 80

    def _apply_volume(self, sink, slider):
        percent = slider.value()
        self._bg(lambda: self.audio.set_volume(sink.name, percent),
                 lambda _r, e: self._error(e) if e else None)

    def refresh_speakers(self, quiet=False):
        try:
            self.sinks = self.audio.sinks()
        except Exception as e:
            self.sinks = []
            self.last_detail = getattr(e, "detail", repr(e))
            if not quiet:
                self._error(e)
        current = {n: {"use": r["use"].isChecked(),
                       "role": r["role"].currentText(),
                       "volume": r["volume"].value(),
                       "delay_ms": r["delay"].value()}
                   for n, r in self.rows.items()}
        saved = {s["sink"]: s for s in (self.saved or {}).get("speakers", [])
                 if isinstance(s, dict) and "sink" in s}
        while self.speaker_box.count():
            item = self.speaker_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.rows = {}
        if not self.sinks:
            self.speaker_box.addWidget(_label(
                "No speakers found. Connect one on the Bluetooth tab, "
                "then press Refresh speakers."))
            return
        for sink in self.sinks:
            old = current.get(sink.name)
            keep = None if old else saved.get(sink.name)
            card = QFrame(); card.setObjectName("card")
            lay = QVBoxLayout(card)
            heading = _label(sink.plain_name +
                             ("  [Bluetooth]" if sink.bluetooth else ""))
            heading.setObjectName("speaker")
            lay.addWidget(heading)
            if sink.description != sink.plain_name:
                lay.addWidget(_label(sink.description, hint=True))
            use = QCheckBox("Use this speaker")
            use.setMinimumHeight(44)
            use.setChecked(bool(old["use"]) if old else bool(keep))
            lay.addWidget(use)
            row = QHBoxLayout()
            row.addWidget(QLabel("Job:"))
            role = NoWheelCombo(); role.addItem(""); role.addItems(core.ROLES)
            role.setMinimumHeight(40)
            role.setCurrentText(old["role"] if old else (keep or {}).get("role", ""))
            row.addWidget(role)
            row.addWidget(_button("Test sound",
                                  lambda _c=False, s=sink: self.test_sound(s)))
            row.addStretch(1)
            lay.addLayout(row)
            lay.addWidget(_label("Where this speaker sits in the room.",
                                 hint=True))
            sliders = {}
            for key, text, top, start, why in [
                    ("volume", "Volume", 100,
                     self._starting_volume(sink, old, keep),
                     "How loud this speaker is. Moving it changes the "
                     "real speaker right away."),
                    ("delay", "Delay ms", 600,
                     int(old["delay_ms"]) if old else int((keep or {}).get("delay_ms", 0)),
                     "Holds this speaker back so a fast speaker can wait "
                     "for a slow Bluetooth one. 0 means no extra delay.")]:
                srow = QHBoxLayout()
                srow.addWidget(QLabel(text))
                slider = NoWheelSlider(Qt.Horizontal)
                slider.setRange(0, top); slider.setValue(start)
                slider.setMinimumHeight(36)
                value = QLabel(str(slider.value())); value.setMinimumWidth(38)
                slider.valueChanged.connect(
                    lambda v, lab=value: lab.setText(str(v)))
                srow.addWidget(slider, 1); srow.addWidget(value)
                lay.addLayout(srow)
                lay.addWidget(_label(why, hint=True))
                sliders[key] = slider
            self.rows[sink.name] = {"use": use, "role": role, **sliders}
            use.toggled.connect(lambda _c: self._sync_room())
            role.currentTextChanged.connect(lambda _t: self._sync_room())
            timer = QTimer(sliders["volume"]); timer.setSingleShot(True)
            timer.timeout.connect(
                lambda s=sink, sl=sliders["volume"]: self._apply_volume(s, sl))
            sliders["volume"].valueChanged.connect(
                lambda _v, t=timer: (t.start(300), self._sync_room()))
            self.speaker_box.addWidget(card)
        self.speaker_box.addStretch(1)

    def test_sound(self, sink):
        slider = self.rows[sink.name]["volume"]
        note = ""
        if slider.value() == 0:
            slider.setValue(60)
            note = "Volume was 0, so I set it to 60. "
        percent = slider.value()
        path = core.make_tone_wav(os.path.join(
            tempfile.gettempdir(), "multitooth-test.wav"))
        self.status("%sUnmuting %s, setting volume %d, playing two beeps."
                    % (note, sink.plain_name, percent))
        self._bg(lambda: self.audio.play_test(path, sink.name, percent),
                 lambda _r, e: self._error(e) if e else
                 self.status("%sThat was %s at volume %d."
                             % (note, sink.plain_name, percent)))

    def sync_clicks(self):
        if not self.running:
            self.status("Press Start first, then Sync clicks. The clicks "
                        "have to go through your setup, delays and all.")
            return
        path = core.make_click_wav(os.path.join(
            tempfile.gettempdir(), "multitooth-clicks.wav"))
        self.status("Clicks playing. One clean click is in sync. A "
                    "double click means move the hold-back slider and "
                    "press Apply delay.")
        self._bg(lambda: self.audio.play_file(path, core.VIRTUAL),
                 lambda _r, e: self._error(e) if e else None)


    # ------------------------------------------------------- stream watcher
    def _start_watcher(self):
        self._stop_watcher()
        self._watcher = StreamWatcher(self.audio)
        self._watcher.checked.connect(self._watcher_checked)
        self._watcher.start()

    def _stop_watcher(self):
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher.wait(3000)
            self._watcher = None

    def _watcher_checked(self, result, error):
        if not self.running:
            return
        if error:
            self.last_detail = getattr(error, "detail", repr(error))
            self.now_label.setText("Could not check what is playing. "
                                   "Details has the exact error.")
            return
        self.now_label.setText(core.now_playing_text(result))

    def _running_layout(self, running):
        # While playing, setup homework gets out of the way so the
        # sync controls are on screen, not below a scroll.
        self.setup_card.setVisible(not running)
        self.split_label.setVisible(not running)
        for hint in self.mode_hints:
            hint.setVisible(not running)
        self.sync_card.setVisible(running)

    def use_180(self):
        self.sync_slider.setValue(180)
        self.apply_delay()

    def apply_delay(self):
        if not self.running:
            self.status("Press Start first, then set the delay.")
            return
        bluetooth = {s.name for s in self.sinks if s.bluetooth}
        wired = [s for s in self._running_setups if s.sink not in bluetooth]
        if not wired:
            self.status("No computer or wired speaker is in this setup, "
                        "so there is nothing to hold back here. Per "
                        "speaker delay is on the Speakers tab.")
            return
        ms = self.sync_slider.value()
        for setup in wired:
            setup.delay_ms = ms
            if setup.sink in self.rows:
                self.rows[setup.sink]["delay"].setValue(ms)
        mode, setups = self._running_mode, list(self._running_setups)
        self._stop_watcher()
        self._set_state("Applying", "#d9a45c")
        self.status("Holding the computer speakers back %d ms. "
                    "Re-applying the routing for you." % ms)
        def work():
            self.audio.stop()
            return self.audio.start(mode, setups)
        def done(_result, error):
            if error:
                self.running = False
                self.start_btn.setEnabled(True)
                self.stop_btn.setEnabled(False)
                self._running_layout(False)
                self._set_state("Not playing", "#7d7390")
                return self._error(error)
            self._set_state("Playing", "#7fc97f")
            core.save_config({"mode": mode, "speakers": [
                {"sink": x.sink, "role": x.role, "volume": x.volume,
                 "delay_ms": x.delay_ms} for x in setups]}, self.config_dir)
            self.status("Computer speakers held back %d ms. Press Sync "
                        "clicks and listen for one clean click." % ms)
            self._start_watcher()
            self._sync_room()
        self._bg(work, done)

    # ------------------------------------------------------------- start/stop
    def _missing(self):
        """Everything Start still needs, in plain words, all at once."""
        setups = self.setups()
        names = {s.name: s.plain_name for s in self.sinks}
        missing = []
        if not setups:
            missing.append("tick Use this speaker for at least one "
                           "speaker on the Speakers tab")
        for s in setups:
            if not s.role:
                missing.append("give %s a job, like Front or Rear"
                               % names.get(s.sink, s.sink))
            if s.volume == 0:
                missing.append("turn %s volume up, it is 0"
                               % names.get(s.sink, s.sink))
        if not self.mode():
            missing.append("pick how you want the sound split on the "
                           "Room tab")
        return missing

    def start(self):
        if self.running:
            return
        mode, setups = self.mode(), self.setups()
        missing = self._missing()
        if missing:
            self.status("Still needed: " + "; ".join(missing) + ".")
            self.tabs.setCurrentIndex(
                2 if any("Speakers tab" in m or "job" in m or "volume" in m
                         for m in missing) else 0)
            return
        try:
            core.plan_commands(mode, setups)
        except Exception as e:
            return self._error(e)
        self._set_state("Starting", "#d9a45c")
        self.status("Setting up the speakers.")
        def done(result, error):
            if error:
                self._set_state("Not playing", "#7d7390")
                return self._error(error)
            self.running = True
            self._running_mode, self._running_setups = mode, list(setups)
            self.start_btn.setEnabled(False); self.stop_btn.setEnabled(True)
            self._set_state("Playing", "#7fc97f")
            bluetooth = {x.name for x in self.sinks if x.bluetooth}
            wired = [x for x in setups if x.sink not in bluetooth]
            self.sync_slider.setValue(wired[0].delay_ms if wired else 0)
            self._running_layout(True)
            self.now_label.setText("Nothing is playing yet. "
                                   "Start your movie.")
            self._start_watcher()
            core.save_config({"mode": mode, "speakers": [
                {"sink": s.sink, "role": s.role, "volume": s.volume,
                 "delay_ms": s.delay_ms} for s in setups]}, self.config_dir)
            names = {s.name: s.plain_name for s in self.sinks}
            self.status("Playing through: %s. MultiTooth is watching, "
                        "so the browser cannot sneak around it."
                        % ", ".join("%s = %s" % (names.get(s.sink, s.sink),
                                                 s.role) for s in setups))
            self._sync_room()
        self._bg(lambda: self.audio.start(mode, setups), done)

    def stop(self):
        self._stop_watcher()      # nothing moves streams after Stop
        errors = []
        try:
            errors = self.audio.stop()
        except Exception as e:
            self._error(e)
        self.running = False
        self._running_mode, self._running_setups = "", []
        self._running_layout(False)
        self.now_label.setText("Nothing is playing through MultiTooth "
                               "yet. Press Start, then start your movie.")
        self.start_btn.setEnabled(True); self.stop_btn.setEnabled(False)
        self._set_state("Not playing", "#7d7390")
        if errors:
            self.last_detail = "\n".join(errors)
            self.status("Stopped, but the sound system complained about "
                        "part of the cleanup. Details has the exact error.")
        else:
            self.status("Stopped. Sound is back on the speaker you had before.")
        self._sync_room()

    def closeEvent(self, event):
        self._stop_watcher()
        if self.running:
            try:
                self.audio.stop()
            except Exception as e:
                loglayer.note_error(e)   # state file cleans up next launch
        QSettings("Broke n Bored", "MultiTooth").setValue(
            "geometry", self.saveGeometry())
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("MultiTooth")
    app.setStyleSheet(STYLE)
    lock = QLockFile(os.path.join(QDir.tempPath(), "multitooth.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, "MultiTooth",
                                "MultiTooth is already open.")
        return 0
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
