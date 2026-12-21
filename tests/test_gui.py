"""GUI smoke tests: PySide6 offscreen, fake Bluetooth/Audio objects.

Skips cleanly if PySide6 is missing. HOME is never overridden; every
window gets a temporary config_dir and QSettings is pointed at a
temporary folder too.
"""
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import (QApplication, QCheckBox, QLabel,
                                   QPushButton, QRadioButton)
    from multitooth import app, core
    HAVE_PYSIDE = True
except ImportError:
    HAVE_PYSIDE = False

ALSA = "alsa_output.pci-0000_00_1f.3.analog-stereo"
BT = "bluez_output.AA_BB_CC_DD_EE_FF.1"

_qsettings_dir = None


def setUpModule():
    if not HAVE_PYSIDE:
        return
    global _qsettings_dir
    _qsettings_dir = tempfile.mkdtemp(prefix="multitooth-qsettings-")
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, _qsettings_dir)
    qapp = QApplication.instance() or QApplication([])
    qapp.setStyleSheet(app.STYLE)   # the real stylesheet, indicators included


if HAVE_PYSIDE:
    class FakeBluetooth:
        def devices(self):
            return [core.BTDevice("AA:BB:CC:DD:EE:FF", "Living Room Speaker",
                                  paired=True, connected=True, audio=True),
                    core.BTDevice("11:22:33:44:55:66", "A Mouse",
                                  paired=True, connected=False, audio=False)]

        def scan(self, seconds=8):
            return self.devices()

        def pair(self, address):
            return ""

        def connect(self, address):
            return ""

        def disconnect(self, address):
            return ""

    class FakeAudio:
        def __init__(self):
            self.started = []
            self.stopped = 0
            self.volumes = []
            self.tests = []
            self.catch_calls = 0
            self.catch_result = {"playing": ["Firefox"], "caught": ["Firefox"], "failed": []}

        def sinks(self):
            return [core.Sink(ALSA, "Family 17h/19h HD Audio Controller "
                                    "Analog Stereo", False, volume=65),
                    core.Sink(BT, "Living Room Speaker", True)]

        def cleanup_leftovers(self):
            return False

        def start(self, mode, setups):
            self.started.append((mode, setups))
            return {"modules": ["41"], "previous_default": ALSA,
                    "moved_streams": 0}

        def stop(self):
            self.stopped += 1
            return []

        def set_volume(self, sink, percent):
            self.volumes.append((sink, percent))

        def play_file(self, path, sink):
            pass

        def play_test(self, path, sink, percent):
            self.tests.append((path, sink, percent))

        def catch_streams(self):
            self.catch_calls += 1
            return dict(self.catch_result)


@unittest.skipUnless(HAVE_PYSIDE, "PySide6 is not installed")
class GuiTests(unittest.TestCase):
    def make_window(self, saved=None, raw_saved=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        if saved is not None:
            core.save_config(saved, tmp.name)
        if raw_saved is not None:      # an old unversioned config, as on disk
            import json
            with open(os.path.join(tmp.name, "config.json"), "w") as f:
                json.dump(raw_saved, f)
        audio = FakeAudio()
        window = app.MainWindow(bluetooth=FakeBluetooth(), audio=audio,
                                config_dir=tmp.name)
        self.addCleanup(window.close)   # runs before tmp.cleanup (LIFO)
        return window, audio

    def test_window_builds_with_room_bluetooth_speakers_tabs(self):
        w, _ = self.make_window()
        self.assertEqual(w.windowTitle(), "MultiTooth")
        self.assertEqual([w.tabs.tabText(i) for i in range(w.tabs.count())],
                         ["Room", "Bluetooth", "Speakers"])
        self.assertEqual(set(w.rows), {ALSA, BT})
        self.assertEqual(w.bt_list.count(), 2)
        self.assertIn("Living Room Speaker", w.bt_list.item(0).text())
        self.assertFalse(w.running)
        self.assertFalse(w.stop_btn.isEnabled())

    def test_first_run_nothing_selected_by_default(self):
        w, _ = self.make_window()
        # No mode radio checked, anywhere in the window.
        self.assertEqual(w.mode(), "")
        self.assertFalse(any(r.isChecked() for r in w.mode_buttons.values()))
        self.assertFalse(any(r.isChecked()
                             for r in w.findChildren(QRadioButton)))
        # No speaker checkbox checked, every role blank.
        self.assertFalse(any(c.isChecked() for c in w.findChildren(QCheckBox)))
        for row in w.rows.values():
            self.assertFalse(row["use"].isChecked())
            self.assertEqual(row["role"].currentText(), "")
        self.assertEqual(w.setups(), [])
        self.assertEqual(w.room.placed, [])
        self.assertIn("Nothing is picked yet", w.status_label.text())

    def test_no_bare_ampersand_or_em_dash_in_visible_text(self):
        w, _ = self.make_window()
        texts = [w.tabs.tabText(i) for i in range(w.tabs.count())]
        for kind in (QLabel, QPushButton, QCheckBox, QRadioButton):
            texts += [widget.text() for widget in w.findChildren(kind)]
        texts.append(w.windowTitle())
        self.assertGreater(len(texts), 30)        # really swept the window
        for text in texts:
            with self.subTest(text=text):
                # A bare & is a Qt mnemonic marker and eats a letter.
                self.assertNotIn("&", text)
                self.assertNotIn("\u2014", text)   # em-dash
                self.assertNotIn("\u2013", text)   # en-dash, same family

    def test_saved_config_restores_picks(self):
        w, _ = self.make_window(saved={
            "mode": "movie",
            "speakers": [
                {"sink": ALSA, "role": "Front", "volume": 80, "delay_ms": 150},
                {"sink": BT, "role": "Rear", "volume": 55, "delay_ms": 0},
                {"sink": "a_sink_that_is_gone", "role": "Left",
                 "volume": 70, "delay_ms": 0}]})
        self.assertEqual(w.mode(), "movie")
        self.assertTrue(w.mode_buttons["movie"].isChecked())
        self.assertFalse(w.mode_buttons["same"].isChecked())
        self.assertTrue(w.rows[ALSA]["use"].isChecked())
        self.assertEqual(w.rows[ALSA]["role"].currentText(), "Front")
        self.assertEqual(w.rows[ALSA]["delay"].value(), 150)
        self.assertTrue(w.rows[BT]["use"].isChecked())
        self.assertEqual(w.rows[BT]["role"].currentText(), "Rear")
        self.assertEqual(w.rows[BT]["volume"].value(), 55)
        self.assertEqual([(s.sink, s.role) for s in w.setups()],
                         [(ALSA, "Front"), (BT, "Rear")])
        self.assertIn("saved setup was loaded", w.status_label.text())

    def test_room_view_places_speakers_after_ticking_and_role(self):
        w, _ = self.make_window()
        w.rows[ALSA]["use"].setChecked(True)
        self.assertEqual(w.room.placed, [])        # ticked but no job yet
        w.rows[ALSA]["role"].setCurrentText("Front")
        w.rows[BT]["use"].setChecked(True)
        w.rows[BT]["role"].setCurrentText("Rear")
        self.assertEqual(w.room.placed,
                         [("Front", "Computer speakers"),
                          ("Rear", "Living Room Speaker")])
        w.room.repaint()                           # painting must not blow up
        w.rows[BT]["use"].setChecked(False)
        self.assertEqual(w.room.placed,
                         [("Front", "Computer speakers")])

    def test_start_validation_error_shows_plain_status(self):
        w, audio = self.make_window()
        w.start()                                  # nothing picked at all
        self.assertIn("Still needed", w.status_label.text())
        self.assertIn("tick Use this speaker", w.status_label.text())
        self.assertIn("pick how you want the sound split",
                      w.status_label.text())
        self.assertEqual(audio.started, [])
        self.assertFalse(w.running)

        w.mode_buttons["movie"].setChecked(True)
        w.start()                                  # mode, but no speakers
        self.assertIn("at least one speaker", w.status_label.text())
        self.assertEqual(audio.started, [])

        w.rows[BT]["use"].setChecked(True)
        w.start()                                  # speaker, but no job
        self.assertIn("give Living Room Speaker a job", w.status_label.text())
        self.assertEqual(audio.started, [])
        self.assertFalse(w.running)

    def test_unnamed_junk_collapsed_with_real_count_and_toggle(self):
        import re
        w, _ = self.make_window()
        w.devices = [
            core.BTDevice("AA:BB:CC:DD:EE:01", "SoundBox Pro+",
                          paired=True, audio=True),
            core.BTDevice("AA:BB:CC:DD:EE:02", "", audio=True),
            core.BTDevice("AA:BB:CC:DD:EE:05", "TY")] + [
            core.BTDevice("22:4D:7E:E6:97:%02X" % i, "") for i in range(15)]
        w._show_devices()
        rows = [w.bt_list.item(i).text() for i in range(w.bt_list.count())]
        self.assertEqual(len(rows), 3)
        self.assertIn("SoundBox Pro+", rows[0])
        self.assertIn("Unnamed speaker", rows[1])
        self.assertIn("TY", rows[2])
        for row in rows:     # no address, in either form, on the main list
            self.assertIsNone(re.search(
                r"[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}", row), row)
        self.assertFalse(w.show_unnamed)
        self.assertIn("15 unnamed devices hidden", w.unnamed_label.text())
        self.assertIn("do not broadcast a name", w.unnamed_label.text())
        self.assertEqual(w.unnamed_btn.text(), "Show them anyway")
        # The row on screen is the device an action would use.
        self.assertEqual(w.shown_devices[1].address, "AA:BB:CC:DD:EE:02")

        w.unnamed_btn.click()
        rows = [w.bt_list.item(i).text() for i in range(w.bt_list.count())]
        self.assertEqual(len(rows), 18)
        self.assertTrue(all(r.startswith("Unnamed device")
                            for r in rows[3:]))
        self.assertIn("22:4D:7E:E6:97:00", rows[3])  # secondary only
        self.assertEqual(w.unnamed_btn.text(), "Hide them again")
        w.unnamed_btn.click()
        self.assertEqual(w.bt_list.count(), 3)

    def _amber_pixels(self, widget):
        image = widget.grab().toImage()
        return sum(1 for y in range(image.height())
                   for x in range(min(44, image.width()))
                   if image.pixelColor(x, y).name() == "#d9a45c")

    def test_tick_boxes_and_radios_are_actually_visible_pixels(self):
        # v1.0 on a real Mint PC drew no unchecked box at all. Widget
        # state said a checkbox existed; the pixels said otherwise.
        w, _ = self.make_window()
        w.show(); w.tabs.setCurrentIndex(2)
        QApplication.processEvents()
        box = w.rows[ALSA]["use"]
        self.assertEqual(box.text(), "Use this speaker")
        self.assertGreaterEqual(box.minimumHeight(), 44)
        self.assertGreater(self._amber_pixels(box), 40)      # amber outline
        box.setChecked(True); QApplication.processEvents()
        self.assertGreater(self._amber_pixels(box), 400)     # filled amber
        w.tabs.setCurrentIndex(0); QApplication.processEvents()
        radio = w.mode_buttons["movie"]
        self.assertGreater(self._amber_pixels(radio), 30)
        radio.setChecked(True); QApplication.processEvents()
        self.assertGreater(self._amber_pixels(radio), 250)

    def test_plain_names_and_real_starting_volumes(self):
        w, _ = self.make_window()
        texts = [x.text() for x in w.findChildren(QLabel)]
        self.assertIn("Computer speakers", texts)
        self.assertIn("Family 17h/19h HD Audio Controller Analog Stereo",
                      texts)       # hardware kept, small and secondary
        self.assertIn("Living Room Speaker  [Bluetooth]", texts)
        self.assertEqual(w.rows[ALSA]["volume"].value(), 65)  # real sink level
        self.assertEqual(w.rows[BT]["volume"].value(), 80)    # unknown, not 0

    def test_broken_v1_zero_volumes_recovered_deliberate_zero_kept(self):
        old = {"mode": "movie", "speakers": [
            {"sink": ALSA, "role": "Front", "volume": 0, "delay_ms": 0},
            {"sink": BT, "role": "Rear", "volume": 0, "delay_ms": 0}]}
        w, _ = self.make_window(raw_saved=old)
        self.assertEqual(w.rows[ALSA]["volume"].value(), 65)
        self.assertEqual(w.rows[BT]["volume"].value(), 80)
        # A current config saying 0 was saved on purpose. Keep it, and
        # Start says exactly why it will not play silence.
        w2, audio = self.make_window(saved=old)
        self.assertEqual(w2.rows[BT]["volume"].value(), 0)
        w2.start()
        self.assertIn("turn Living Room Speaker volume up, it is 0",
                      w2.status_label.text())
        self.assertEqual(audio.started, [])

    def test_mouse_wheel_cannot_zero_volume_or_change_job(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        w, _ = self.make_window()
        slider, combo = w.rows[ALSA]["volume"], w.rows[ALSA]["role"]
        for widget in (slider, combo):
            for _i in range(30):
                event = QWheelEvent(QPointF(50, 10), QPointF(50, 10),
                                    QPoint(0, 0), QPoint(0, -120),
                                    Qt.NoButton, Qt.NoModifier,
                                    Qt.NoScrollPhase, False)
                QApplication.sendEvent(widget, event)
                self.assertFalse(event.isAccepted())  # page scrolls instead
        self.assertEqual(slider.value(), 65)
        self.assertEqual(combo.currentText(), "")

    def test_test_sound_rescues_zero_and_uses_slider_level(self):
        import time
        w, audio = self.make_window()
        w.rows[BT]["volume"].setValue(0)
        w.test_sound(w.sinks[1])
        for _i in range(200):
            QApplication.processEvents()
            if audio.tests:
                break
            time.sleep(0.01)
        self.assertEqual(w.rows[BT]["volume"].value(), 60)
        self.assertEqual([(s, v) for _p, s, v in audio.tests], [(BT, 60)])
        self.assertIn("Volume was 0", w.status_label.text())


    def _wait(self, check):
        import time
        for _i in range(300):
            QApplication.processEvents()
            if check():
                return True
            time.sleep(0.01)
        return check()

    def _start_movie(self, w):
        w.rows[ALSA]["use"].setChecked(True)
        w.rows[ALSA]["role"].setCurrentText("Front")
        w.rows[BT]["use"].setChecked(True)
        w.rows[BT]["role"].setCurrentText("Rear")
        w.mode_buttons["movie"].setChecked(True)
        w.start()
        self.assertTrue(self._wait(lambda: w.running))

    def test_watcher_shows_caught_browser_and_stop_stops_it(self):
        w, audio = self.make_window()
        self.assertFalse(w.sync_card.isVisibleTo(w))
        self._start_movie(w)
        self.assertTrue(self._wait(lambda: audio.catch_calls >= 1))
        QApplication.processEvents()
        self.assertIn("Caught Firefox", w.now_label.text())
        self.assertIn("control it now", w.now_label.text())
        self.assertIsNotNone(w._watcher)
        w.stop()
        self.assertIsNone(w._watcher)          # no thread left moving
        self.assertFalse(w.running)
        self.assertEqual(audio.stopped, 1)
        calls = audio.catch_calls
        import time; time.sleep(0.2); QApplication.processEvents()
        self.assertEqual(audio.catch_calls, calls)

    def test_delay_180_applies_without_tab_hunting(self):
        w, audio = self.make_window()
        self._start_movie(w)
        self.assertTrue(w.sync_card.isVisibleTo(w))
        self.assertEqual(w.sync_slider.value(), 0)   # no magic truth
        w.use_180()
        self.assertTrue(self._wait(lambda: len(audio.started) == 2
                                   and w._watcher is not None))
        mode, setups = audio.started[-1]
        self.assertEqual(mode, "movie")
        self.assertEqual({x.sink: x.delay_ms for x in setups},
                         {ALSA: 180, BT: 0})
        self.assertEqual(w.rows[ALSA]["delay"].value(), 180)
        self.assertEqual(audio.stopped, 1)      # routing re-applied for him
        self.assertIn("held back 180 ms", w.status_label.text())
        w.stop()


if __name__ == "__main__":
    unittest.main()