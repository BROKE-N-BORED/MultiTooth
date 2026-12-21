"""Core tests: stdlib unittest, fake runner injection, no audio hardware.

Run: python3 -m unittest tests.test_core -v   (or this file directly)
"""
import json
import os
import struct
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from multitooth import core  # noqa: E402
from multitooth.core import AudioError, SpeakerSetup  # noqa: E402

ALSA = "alsa_output.pci-0000_00_1f.3.analog-stereo"
BT = "bluez_output.AA_BB_CC_DD_EE_FF.1"
BT2 = "bluez_output.11_22_33_44_55_66.1"


def opts(argv):
    return dict(a.split("=", 1) for a in argv if "=" in a)


class FakeRunner:
    """Records every command; answers pactl the way a healthy server would."""

    def __init__(self, default=ALSA, sink_inputs="7\t1\t1\tfloat32le\n9\t2\t1\tfloat32le\n",
                 fail_load=None, first_module=41, extra=None):
        self.calls = []
        self.default = default
        self.sink_inputs = sink_inputs
        self.fail_load = fail_load        # 1-based load-module call to fail
        self.next_module = first_module
        self.load_count = 0
        self.extra = extra                # callable(cmd) -> tuple or None

    def __call__(self, cmd, timeout=20):
        cmd = list(cmd)
        self.calls.append(cmd)
        if self.extra:
            answer = self.extra(cmd)
            if answer is not None:
                return answer
        if cmd == ["pactl", "get-default-sink"]:
            return 0, self.default + "\n", ""
        if cmd == ["pactl", "list", "short", "sink-inputs"]:
            return 0, self.sink_inputs, ""
        if cmd[:2] == ["pactl", "load-module"]:
            self.load_count += 1
            if self.load_count == self.fail_load:
                return 1, "", "Failure: Module initialization failed"
            index = self.next_module
            self.next_module += 1
            return 0, "%d\n" % index, ""
        return 0, "", ""

    def find(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


# --------------------------------------------------------------- Bluetooth
class BluetoothParsingTests(unittest.TestCase):
    def test_devices_lines(self):
        devices = core.parse_devices(
            "Device AA:BB:CC:DD:EE:FF Living Room Speaker\n"
            "Device 11:22:33:44:55:66 JBL Flip 6\n"
            "some junk line\n"
            "\n")
        self.assertEqual([d.address for d in devices],
                         ["AA:BB:CC:DD:EE:FF", "11:22:33:44:55:66"])
        self.assertEqual(devices[0].name, "Living Room Speaker")
        self.assertEqual(devices[1].name, "JBL Flip 6")
        # Parsing the list alone claims nothing about state.
        self.assertFalse(devices[0].paired or devices[0].connected
                         or devices[0].audio)

    def test_devices_lowercase_mac_and_missing_name(self):
        devices = core.parse_devices("Device aa:bb:cc:dd:ee:ff\n")
        self.assertEqual(devices[0].address, "AA:BB:CC:DD:EE:FF")
        self.assertEqual(devices[0].name, "")   # no name, not numbers

    def test_info_paired_connected_speaker_icon(self):
        info = core.parse_device_info(
            "Device AA:BB:CC:DD:EE:FF (public)\n"
            "\tName: Living Room Speaker\n"
            "\tAlias: Living Room Speaker\n"
            "\tIcon: audio-speakers\n"
            "\tPaired: yes\n"
            "\tTrusted: yes\n"
            "\tConnected: yes\n")
        self.assertEqual(info, {"paired": True, "connected": True,
                                "audio": True, "name": "Living Room Speaker",
                                "alias": "Living Room Speaker"})

    def test_info_audio_sink_uuid_without_icon(self):
        info = core.parse_device_info(
            "\tName: Mystery Box\n\tPaired: yes\n\tConnected: no\n"
            "\tUUID: Audio Sink                (0000110b-0000-1000-8000-00805f9b34fb)\n")
        self.assertTrue(info["audio"])
        self.assertTrue(info["paired"])
        self.assertFalse(info["connected"])

    def test_info_headset_icon_is_audio(self):
        info = core.parse_device_info("\tIcon: audio-headset\n\tPaired: no\n")
        self.assertTrue(info["audio"])
        self.assertFalse(info["paired"])

    def test_info_mouse_is_not_audio(self):
        info = core.parse_device_info(
            "\tName: MX Master\n\tIcon: input-mouse\n"
            "\tPaired: yes\n\tConnected: yes\n"
            "\tUUID: Human Interface Device    (00001124-0000-1000-8000-00805f9b34fb)\n")
        self.assertFalse(info["audio"])
        self.assertTrue(info["paired"] and info["connected"])

    def test_devices_via_runner_audio_first(self):
        infos = {
            "AA:BB:CC:DD:EE:FF": "\tName: Speaker\n\tIcon: audio-speakers\n"
                                 "\tPaired: yes\n\tConnected: yes\n",
            "11:22:33:44:55:66": "\tName: A Mouse\n\tIcon: input-mouse\n"
                                 "\tPaired: yes\n\tConnected: no\n",
        }

        def runner(cmd, timeout=20):
            if cmd == ["bluetoothctl", "devices"]:
                return 0, ("Device 11:22:33:44:55:66 A Mouse\n"
                           "Device AA:BB:CC:DD:EE:FF Speaker\n"), ""
            if cmd[:2] == ["bluetoothctl", "info"]:
                return 0, infos[cmd[2]], ""
            return 0, "", ""

        devices = core.Bluetooth(runner=runner).devices()
        self.assertEqual([d.name for d in devices], ["Speaker", "A Mouse"])
        self.assertTrue(devices[0].audio and devices[0].connected)

    def test_unnamed_detection(self):
        addr = "22:4D:7E:E6:97:8F"
        for name in ("", "   ", "22-4D-7E-E6-97-8F", "22:4d:7e:e6:97:8f",
                     "22:4D:7E:E6:97:8F", "AA-BB-CC-DD-EE-FF"):
            with self.subTest(name=name):
                self.assertTrue(core.is_unnamed(name, addr))
        for name in ("SoundBox Pro+", "TY", "Speaker 22-4D"):
            with self.subTest(name=name):
                self.assertFalse(core.is_unnamed(name, addr))

    def test_real_name_or_alias_wins_over_address_alias(self):
        addr = "22:4D:7E:E6:97:8F"
        self.assertEqual(core.real_device_name(addr, "22-4D-7E-E6-97-8F",
                                               "Kitchen Speaker"),
                         "Kitchen Speaker")
        self.assertEqual(core.real_device_name(addr, "My Speaker",
                                               "Factory Name"), "My Speaker")
        self.assertEqual(core.real_device_name(addr, "22-4D-7E-E6-97-8F"), "")

    def test_photo_shaped_list_hides_only_unnamed_junk(self):
        # The shape of Joshua's 2026-12-10 photo, addresses invented.
        junk = [core.BTDevice("22:4D:7E:E6:97:%02X" % i, "")
                for i in range(15)]
        devices = [core.BTDevice("AA:BB:CC:DD:EE:01", "SoundBox Pro+",
                                 paired=True, audio=True),
                   core.BTDevice("AA:BB:CC:DD:EE:02", "", audio=True),
                   core.BTDevice("AA:BB:CC:DD:EE:03", "", paired=True),
                   core.BTDevice("AA:BB:CC:DD:EE:04", "", connected=True),
                   core.BTDevice("AA:BB:CC:DD:EE:05", "TY"),
                   core.BTDevice("AA:BB:CC:DD:EE:06", "TY")] + junk
        shown, hidden = core.split_devices(devices)
        self.assertEqual([d.display_name for d in shown],
                         ["SoundBox Pro+", "Unnamed speaker",
                          "Unnamed device", "Unnamed device", "TY", "TY"])
        self.assertEqual(len(hidden), 15)
        for d in shown:      # never numbers as a name on the main list
            self.assertFalse(core.is_unnamed(d.display_name, d.address))

    def test_unnamed_info_alias_does_not_become_a_name(self):
        def runner(cmd, timeout=20):
            if cmd == ["bluetoothctl", "devices"]:
                return 0, ("Device 22:4D:7E:E6:97:8F 22-4D-7E-E6-97-8F\n"
                           "Device AA:BB:CC:DD:EE:FF SoundBox Pro+\n"), ""
            if cmd[2].startswith("22:"):
                return 0, "\tAlias: 22-4D-7E-E6-97-8F\n\tPaired: no\n", ""
            return 0, ("\tName: SoundBox Pro+\n\tAlias: SoundBox Pro+\n"
                       "\tIcon: audio-speakers\n\tPaired: yes\n"), ""
        devices = core.Bluetooth(runner=runner).devices()
        shown, hidden = core.split_devices(devices)
        self.assertEqual([d.display_name for d in shown], ["SoundBox Pro+"])
        self.assertEqual(len(hidden), 1)
        self.assertEqual(hidden[0].name, "")


# -------------------------------------------------------------------- sinks
class SinkParsingTests(unittest.TestCase):
    def test_json_virtual_excluded_bluetooth_flagged(self):
        sinks = core.parse_sinks_json(json.dumps([
            {"name": ALSA, "description": "Built-in Audio Analog Stereo"},
            {"name": BT, "description": "Living Room Speaker"},
            {"name": core.VIRTUAL, "description": "MultiTooth"},
            {"name": core.VIRTUAL + "_spk0", "description": "leftover"},
            {"name": "", "description": "nameless"},
            {"name": "usb_output", "description": "Bluetooth dongle thing"},
            {"name": "hdmi_output"},
        ]))
        self.assertEqual([s.name for s in sinks],
                         [ALSA, BT, "usb_output", "hdmi_output"])
        self.assertEqual([s.bluetooth for s in sinks],
                         [False, True, True, False])
        self.assertEqual(sinks[3].description, "hdmi_output")  # fallback

    def test_text_virtual_excluded_bluetooth_flagged(self):
        sinks = core.parse_sinks_text(
            "Sink #0\n\tState: RUNNING\n\tName: %s\n"
            "\tDescription: Built-in Audio Analog Stereo\n"
            "Sink #1\n\tState: IDLE\n\tName: %s\n"
            "\tDescription: Living Room Speaker\n"
            "Sink #2\n\tState: IDLE\n\tName: %s\n"
            "\tDescription: MultiTooth\n"
            "Sink #3\n\tName: %s_spk1\n\tDescription: leftover\n"
            % (ALSA, BT, core.VIRTUAL, core.VIRTUAL))
        self.assertEqual([(s.name, s.description, s.bluetooth) for s in sinks],
                         [(ALSA, "Built-in Audio Analog Stereo", False),
                          (BT, "Living Room Speaker", True)])

    def test_sinks_falls_back_to_text_when_json_unusable(self):
        def extra(cmd):
            if cmd == ["pactl", "--format=json", "list", "sinks"]:
                return 1, "", "old pactl"
            if cmd == ["pactl", "list", "sinks"]:
                return 0, "Sink #0\n\tName: %s\n\tDescription: Built-in\n" % ALSA, ""
            return None
        with tempfile.TemporaryDirectory() as d:
            audio = core.Audio(runner=FakeRunner(extra=extra), config_dir=d)
            self.assertEqual([s.name for s in audio.sinks()], [ALSA])

    def test_short_ids(self):
        self.assertEqual(core.parse_short_ids("7\t1\t1\njunk\n\n9\t2\t1\n"),
                         ["7", "9"])


# ------------------------------------------------------------------- plan
class PlanTests(unittest.TestCase):
    def assert_virtual(self, cmd, channels, cmap):
        kind, argv = cmd
        self.assertEqual(kind, "virtual")
        self.assertEqual(argv[:3], ["pactl", "load-module", "module-null-sink"])
        o = opts(argv)
        self.assertEqual(o["sink_name"], core.VIRTUAL)
        self.assertEqual(o["channels"], str(channels))
        self.assertEqual(o["channel_map"], cmap)

    def test_same_mode_plain_stereo_for_every_role(self):
        cmds = core.plan_commands("same", [
            SpeakerSetup(ALSA, "Left"), SpeakerSetup(BT, "Center"),
            SpeakerSetup(BT2, "Rear")])
        self.assert_virtual(cmds[0], 2, "front-left,front-right")
        # Party mode: no remaps at all, everybody copies the monitor.
        self.assertEqual([k for k, _ in cmds],
                         ["virtual", "loopback", "loopback", "loopback"])
        for _, argv in cmds[1:]:
            self.assertEqual(opts(argv)["source"], core.VIRTUAL + ".monitor")
        self.assertEqual([opts(a)["sink"] for _, a in cmds[1:]],
                         [ALSA, BT, BT2])

    def test_movie_rear_is_not_silent_plain_stereo_loopback(self):
        cmds = core.plan_commands("movie", [
            SpeakerSetup(ALSA, "Front"), SpeakerSetup(BT, "Rear")])
        self.assert_virtual(cmds[0], 2, "front-left,front-right")
        self.assertEqual([k for k, _ in cmds],
                         ["virtual", "loopback", "loopback"])
        rear = opts(cmds[2][1])
        # The whole point: normal stereo has no rear channels, so the
        # rear gets the full stereo monitor, not an empty extraction.
        self.assertEqual(rear["source"], core.VIRTUAL + ".monitor")
        self.assertEqual(rear["sink"], BT)
        self.assertNotIn("rear-left", " ".join(a for _, argv in cmds
                                               for a in argv))

    def test_movie_left_right_center_remaps(self):
        cmds = core.plan_commands("movie", [
            SpeakerSetup("s_left", "Left"), SpeakerSetup("s_right", "Right"),
            SpeakerSetup("s_center", "Center")])
        self.assertEqual([k for k, _ in cmds],
                         ["virtual", "remap", "loopback", "remap", "loopback",
                          "remap", "loopback"])
        left, right, center = (opts(cmds[i][1]) for i in (1, 3, 5))
        for o in (left, right, center):
            self.assertEqual(o["master"], core.VIRTUAL + ".monitor")
            self.assertEqual(o["channel_map"], "mono")
            self.assertEqual(o["channels"], "1")
        self.assertEqual((left["master_channel_map"], left["remix"]),
                         ("front-left", "no"))
        self.assertEqual((right["master_channel_map"], right["remix"]),
                         ("front-right", "no"))
        # Center from stereo = left+right mixed: remix yes, no channel pick.
        self.assertEqual(center["remix"], "yes")
        self.assertNotIn("master_channel_map", center)
        # Each loopback reads its own remap, in order.
        for remap_at, loop_at in ((1, 2), (3, 4), (5, 6)):
            self.assertEqual(opts(cmds[loop_at][1])["source"],
                             opts(cmds[remap_at][1])["source_name"])

    def test_surround_six_channels_and_rear_extraction(self):
        cmds = core.plan_commands("surround", [
            SpeakerSetup(ALSA, "Front"), SpeakerSetup(BT, "Rear"),
            SpeakerSetup("s_center", "Center"),
            SpeakerSetup("s_same", "Same sound")])
        self.assert_virtual(
            cmds[0], 6,
            "front-left,front-right,front-center,lfe,rear-left,rear-right")
        front, rear, center, same = (opts(cmds[i][1]) for i in (1, 3, 5, 7))
        self.assertEqual((front["channel_map"], front["master_channel_map"],
                          front["remix"], front["channels"]),
                         ("front-left,front-right", "front-left,front-right",
                          "no", "2"))
        # Rear really is the rear pair, presented as a stereo pair.
        self.assertEqual((rear["channel_map"], rear["master_channel_map"],
                          rear["remix"]),
                         ("front-left,front-right", "rear-left,rear-right", "no"))
        self.assertEqual((center["channel_map"], center["master_channel_map"]),
                         ("mono", "front-center"))
        self.assertEqual(same["remix"], "yes")       # downmix
        self.assertNotIn("master_channel_map", same)

    def test_surround_left_right(self):
        cmds = core.plan_commands("surround", [
            SpeakerSetup("a", "Left"), SpeakerSetup("b", "Right")])
        self.assertEqual(opts(cmds[1][1])["master_channel_map"], "front-left")
        self.assertEqual(opts(cmds[3][1])["master_channel_map"], "front-right")

    def test_latency_is_base_plus_delay_and_dont_move(self):
        cmds = core.plan_commands("movie", [
            SpeakerSetup(ALSA, "Front", delay_ms=180),
            SpeakerSetup(BT, "Rear", delay_ms=0),
            SpeakerSetup(BT2, "Left", delay_ms=1000)])
        loops = [opts(a) for k, a in cmds if k == "loopback"]
        self.assertEqual([o["latency_msec"] for o in loops],
                         [str(20 + 180), "20", str(20 + 1000)])
        self.assertEqual(core.BASE_LATENCY_MS, 20)
        for o in loops:
            self.assertEqual(o["source_dont_move"], "true")
            self.assertEqual(o["sink_dont_move"], "true")

    def test_validation_errors(self):
        one = [SpeakerSetup(ALSA, "Front")]
        for mode, setups, words in [
                ("", one, "Pick how"),            # no mode picked
                (None, one, "Pick how"),
                ("bogus", one, "Pick how"),
                ("movie", [], "at least one speaker"),
                ("movie", [SpeakerSetup(ALSA, "")], "Pick a job"),
                ("movie", [SpeakerSetup(ALSA, "Ceiling")], "Pick a job"),
                ("movie", [SpeakerSetup(ALSA, "Front", delay_ms=-1)], "Delay"),
                ("movie", [SpeakerSetup(ALSA, "Front", delay_ms=1001)], "Delay"),
                ("movie", [SpeakerSetup(ALSA, "Front", volume=101)], "Volume"),
                ("movie", [SpeakerSetup(ALSA, "Front", volume=0)], "volume 0")]:
            with self.subTest(mode=mode, setups=setups):
                with self.assertRaises(AudioError) as caught:
                    core.plan_commands(mode, setups)
                self.assertIn(words, caught.exception.plain)


# -------------------------------------------------------------- start/stop
class StartStopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name

    def make(self, **kw):
        runner = FakeRunner(**kw)
        return core.Audio(runner=runner, config_dir=self.dir), runner

    def test_start_saves_modules_moves_existing_streams(self):
        audio, r = self.make()
        result = audio.start("movie", [
            SpeakerSetup(ALSA, "Front", volume=80, delay_ms=150),
            SpeakerSetup(BT, "Rear", volume=55)])
        self.assertEqual(result, {"modules": ["41", "42", "43"],
                                  "previous_default": ALSA,
                                  "moved_streams": 2})
        with open(os.path.join(self.dir, "state.json")) as f:
            self.assertEqual(json.load(f), {"modules": ["41", "42", "43"],
                                            "previous_default": ALSA})
        # Pre-existing streams noted BEFORE the first module load, so our
        # own loopbacks can never be moved into the virtual sink.
        listed = r.calls.index(["pactl", "list", "short", "sink-inputs"])
        first_load = next(i for i, c in enumerate(r.calls)
                          if c[:2] == ["pactl", "load-module"])
        self.assertLess(listed, first_load)
        self.assertIn(["pactl", "set-sink-volume", ALSA, "80%"], r.calls)
        self.assertIn(["pactl", "set-sink-volume", BT, "55%"], r.calls)
        self.assertIn(["pactl", "set-sink-mute", BT, "0"], r.calls)
        self.assertIn(["pactl", "set-default-sink", core.VIRTUAL], r.calls)
        self.assertEqual(r.find("pactl", "move-sink-input"),
                         [["pactl", "move-sink-input", "7", core.VIRTUAL],
                          ["pactl", "move-sink-input", "9", core.VIRTUAL]])
        self.assertLess(r.calls.index(["pactl", "set-default-sink",
                                       core.VIRTUAL]),
                        r.calls.index(["pactl", "move-sink-input", "7",
                                       core.VIRTUAL]))

    def test_stop_restores_previous_and_unloads_in_reverse(self):
        audio, r = self.make()
        audio.start("movie", [SpeakerSetup(ALSA, "Front"),
                              SpeakerSetup(BT, "Left")])  # virtual+loop+remap+loop
        r.calls.clear()
        self.assertEqual(audio.stop(), [])
        self.assertEqual(r.calls, [
            ["pactl", "set-default-sink", ALSA],          # previous first
            ["pactl", "unload-module", "44"],             # loopbacks first
            ["pactl", "unload-module", "43"],
            ["pactl", "unload-module", "42"],
            ["pactl", "unload-module", "41"],             # virtual last
        ])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "state.json")))
        self.assertEqual(audio.stop(), [])                # stopping again: no-op

    def test_failure_mid_start_tears_down_what_was_made(self):
        audio, r = self.make(fail_load=3)   # virtual ok, front ok, rear fails
        with self.assertRaises(AudioError) as caught:
            audio.start("movie", [SpeakerSetup(ALSA, "Front"),
                                  SpeakerSetup(BT, "Rear"),
                                  SpeakerSetup(BT2, "Left")])
        self.assertIn("Nothing was left half-done", caught.exception.plain)
        self.assertIn("Module initialization failed", caught.exception.detail)
        # Only the two modules actually made are unloaded, in reverse.
        self.assertEqual(r.find("pactl", "unload-module"),
                         [["pactl", "unload-module", "42"],
                          ["pactl", "unload-module", "41"]])
        self.assertIn(["pactl", "set-default-sink", ALSA], r.calls)
        self.assertNotIn(["pactl", "set-default-sink", core.VIRTUAL], r.calls)
        self.assertEqual(r.find("pactl", "move-sink-input"), [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "state.json")))

    def test_non_numeric_module_index_is_a_failure(self):
        def extra(cmd):
            if cmd[:2] == ["pactl", "load-module"]:
                return 0, "not-a-number\n", ""
            return None
        audio, r = self.make(extra=extra)
        with self.assertRaises(AudioError):
            audio.start("same", [SpeakerSetup(ALSA, "Front")])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "state.json")))

    def test_previous_default_never_the_virtual_sink_itself(self):
        audio, r = self.make(default=core.VIRTUAL)
        result = audio.start("same", [SpeakerSetup(ALSA, "Front")])
        self.assertEqual(result["previous_default"], "")
        r.calls.clear()
        audio.stop()
        self.assertEqual(r.find("pactl", "set-default-sink"), [])

    def test_cleanup_leftovers(self):
        audio, r = self.make()
        self.assertFalse(audio.cleanup_leftovers())      # nothing left over
        self.assertEqual(r.calls, [])
        # Simulate a crash: state file on disk, fresh Audio object.
        with open(os.path.join(self.dir, "state.json"), "w") as f:
            json.dump({"modules": ["41", "42"], "previous_default": ALSA}, f)
        fresh, r2 = self.make()
        self.assertTrue(fresh.cleanup_leftovers())
        self.assertEqual(r2.calls, [["pactl", "set-default-sink", ALSA],
                                    ["pactl", "unload-module", "42"],
                                    ["pactl", "unload-module", "41"]])
        self.assertFalse(fresh.cleanup_leftovers())


# ------------------------------------------------------------------- config
class ConfigAndSoundTests(unittest.TestCase):
    def test_first_run_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(core.load_config(os.path.join(d, "never-made")))
            self.assertIsNone(core.load_config(d))

    def test_save_load_roundtrip_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as d:
            config = {"mode": "movie", "speakers": [
                {"sink": ALSA, "role": "Front", "volume": 80, "delay_ms": 150},
                {"sink": BT, "role": "Rear", "volume": 55, "delay_ms": 0}]}
            core.save_config(config, d)
            self.assertEqual(core.load_config(d),
                             dict(config, version=core.CONFIG_VERSION))
            with open(os.path.join(d, "config.json"), "w") as f:
                f.write("{ not json")
            self.assertIsNone(core.load_config(d))       # selects nothing

    def check_wav(self, path, frames):
        with wave.open(path, "rb") as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(),
                              w.getframerate(), w.getnframes()),
                             (2, 2, 48000, frames))
            both = struct.unpack("<%dh" % (frames * 2),
                                 w.readframes(frames))
            samples = both[::2]
            self.assertEqual(samples, both[1::2])     # real stereo, both ears
        self.assertGreater(max(samples), 1000)          # not silence
        return samples

    def test_tone_wav_valid(self):
        with tempfile.TemporaryDirectory() as d:
            path = core.make_tone_wav(os.path.join(d, "tone.wav"))
            samples = self.check_wav(
                path, int(48000 * 0.35) + int(48000 * 0.7) * 2
                + int(48000 * 0.2))
            # Wake-up silence first, then two loud beeps a sleeping
            # Bluetooth speaker cannot swallow whole.
            self.assertEqual(set(samples[:int(48000 * 0.3)]), {0})
            self.assertGreater(max(samples), 15000)
            second = samples[int(48000 * 1.3):]
            self.assertGreater(max(second), 15000)

    def test_click_wav_valid_with_quiet_gaps(self):
        with tempfile.TemporaryDirectory() as d:
            path = core.make_click_wav(os.path.join(d, "clicks.wav"))
            lead = int(48000 * 0.4)
            samples = self.check_wav(path, lead + int(48000 * 0.6 * 6))
            for c in range(6):                            # a click each gap
                start = lead + int(c * 0.6 * 48000)
                self.assertGreater(max(samples[start:start + 960]), 1000)
                # ... and real quiet after it, so a double click stands out
                self.assertEqual(set(samples[start + 2000:start + 20000]), {0})


class RealPcFixTests(unittest.TestCase):
    def test_plain_names_and_real_volumes_json_and_text(self):
        sinks = core.parse_sinks_json(json.dumps([
            {"name": "alsa_output.pci-0000_04_00.6.analog-stereo",
             "description": "Family 17h/19h HD Audio Controller Analog Stereo",
             "mute": False,
             "volume": {"front-left": {"value_percent": "65%"},
                        "front-right": {"value_percent": "65%"}}},
            {"name": BT, "description": "SoundBox Pro+", "mute": True,
             "volume": {"front-left": {"value_percent": "40%"}}},
            {"name": "alsa_output.pci-1.hdmi-stereo",
             "description": "HDMI Audio"},
            {"name": "alsa_output.usb-thing.analog-stereo",
             "description": "USB Thing"}]))
        self.assertEqual([s.plain_name for s in sinks],
                         ["Computer speakers", "SoundBox Pro+",
                          "TV or monitor", "USB speakers"])
        self.assertEqual([(s.volume, s.muted) for s in sinks[:2]],
                         [(65, False), (40, True)])
        text = core.parse_sinks_text(
            "Sink #0\n\tName: %s\n\tDescription: Built-in Audio\n"
            "\tMute: yes\n"
            "\tVolume: front-left: 40000 /  61%% / -13 dB,   "
            "front-right: 40000 /  61%% / -13 dB\n"
            "\tBase Volume: 65536 / 100%%\n" % ALSA)
        self.assertEqual((text[0].volume, text[0].muted,
                          text[0].plain_name), (61, True, "Computer speakers"))

    def test_test_sound_unmutes_sets_level_then_plays(self):
        with tempfile.TemporaryDirectory() as d:
            r = FakeRunner()
            core.Audio(runner=r, config_dir=d).play_test("/tmp/t.wav", BT, 60)
            self.assertEqual(r.calls, [
                ["pactl", "set-sink-mute", BT, "0"],
                ["pactl", "set-sink-volume", BT, "60%"],
                ["paplay", "--client-name=MultiTooth",
                 "--property=application.name=MultiTooth",
                 "--device=" + BT, "/tmp/t.wav"]])

    def test_start_pins_combined_output_and_checks_volume_commands(self):
        with tempfile.TemporaryDirectory() as d:
            r = FakeRunner()
            core.Audio(runner=r, config_dir=d).start(
                "movie", [SpeakerSetup(ALSA, "Front", volume=65),
                          SpeakerSetup(BT, "Rear", volume=55)])
            self.assertIn(["pactl", "set-sink-mute", core.VIRTUAL, "0"],
                          r.calls)
            self.assertIn(["pactl", "set-sink-volume", core.VIRTUAL, "100%"],
                          r.calls)
        with tempfile.TemporaryDirectory() as d:
            def extra(cmd):
                if cmd[:3] == ["pactl", "set-sink-volume", BT]:
                    return 1, "", "No such entity"
                return None
            r = FakeRunner(extra=extra)
            with self.assertRaises(AudioError) as caught:
                core.Audio(runner=r, config_dir=d).start(
                    "movie", [SpeakerSetup(ALSA, "Front"),
                              SpeakerSetup(BT, "Rear")])
            self.assertIn("would not set", caught.exception.plain)
            self.assertIn("No such entity", caught.exception.detail)
            self.assertTrue(r.find("pactl", "unload-module"))  # torn down

class WatcherTests(unittest.TestCase):
    SINKS = [{"index": 49, "name": ALSA}, {"index": 70, "name": BT},
             {"index": 90, "name": core.VIRTUAL}]

    def streams_json(self):
        return json.dumps([
            # The real-PC bypass: browser restored straight to Bluetooth.
            {"index": 101, "driver": "PipeWire", "owner_module": 4294967295,
             "client": 88, "sink": 70,
             "properties": {"application.name": "Firefox",
                            "media.name": "YouTube",
                            "application.process.binary": "firefox"}},
            # Already where it belongs.
            {"index": 102, "driver": "PipeWire", "sink": 90,
             "properties": {"application.name": "VLC media player"}},
            # Our loopbacks: tagged, dont-move, and module-owned shapes.
            {"index": 103, "driver": "PipeWire", "sink": 70,
             "flags": ["DONT_MOVE"],
             "properties": {"application.name": "MultiTooth"}},
            {"index": 104, "driver": "PipeWire", "sink": 49,
             "owner_module": 42,
             "properties": {"application.name": "Something"}},
            {"index": 105, "driver": "PipeWire", "sink": 49,
             "properties": {"media.name": "Loopback to Computer"}},
            # Our test beeps on the chosen speaker: never hijacked.
            {"index": 106, "driver": "PipeWire", "sink": 70,
             "properties": {"application.name": "MultiTooth",
                            "application.process.binary": "paplay"}},
            # Unknown system plumbing with no application: left alone.
            {"index": 107, "driver": "PipeWire", "sink": 49,
             "properties": {"media.name": "bell-window-system"}},
        ])

    def make(self, d, json_mode=True):
        def extra(cmd):
            if json_mode and cmd == ["pactl", "--format=json", "list", "sinks"]:
                return 0, json.dumps(self.SINKS), ""
            if json_mode and cmd == ["pactl", "--format=json", "list", "sink-inputs"]:
                return 0, self.streams_json(), ""
            if not json_mode and cmd[:2] == ["pactl", "--format=json"]:
                return 1, "", "old pactl"
            if not json_mode and cmd == ["pactl", "list", "sinks"]:
                return 0, ("Sink #49\n\tName: %s\nSink #70\n\tName: %s\n"
                           "Sink #90\n\tName: %s\n" % (ALSA, BT, core.VIRTUAL)), ""
            if not json_mode and cmd == ["pactl", "list", "sink-inputs"]:
                return 0, (
                    "Sink Input #101\n\tDriver: PipeWire\n"
                    "\tOwner Module: 4294967295\n\tClient: 88\n\tSink: 70\n"
                    "\tProperties:\n\t\tapplication.name = \"Firefox\"\n"
                    "Sink Input #103\n\tDriver: PipeWire\n\tSink: 70\n"
                    "\tFlags: DONT_MOVE\n\tProperties:\n"
                    "\t\tapplication.name = \"MultiTooth\"\n"), ""
            return None
        r = FakeRunner(extra=extra)
        audio = core.Audio(runner=r, config_dir=d)
        with open(os.path.join(d, "state.json"), "w") as f:
            json.dump({"modules": ["41", "42", "43"],
                       "previous_default": ALSA}, f)
        return audio, r

    def test_watcher_catches_browser_never_loopbacks_or_test_sound(self):
        with tempfile.TemporaryDirectory() as d:
            audio, r = self.make(d)
            result = audio.catch_streams()
            self.assertEqual(r.find("pactl", "move-sink-input"),
                             [["pactl", "move-sink-input", "101",
                               core.VIRTUAL]])
            self.assertEqual(result["caught"], ["Firefox"])
            self.assertIn("VLC", result["playing"])
            self.assertIn("Firefox", result["playing"])
            self.assertEqual(result["failed"], [])

    def test_watcher_text_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            audio, r = self.make(d, json_mode=False)
            result = audio.catch_streams()
            self.assertEqual(result["caught"], ["Firefox"])
            self.assertEqual(len(r.find("pactl", "move-sink-input")), 1)

    def test_now_playing_plain_words(self):
        self.assertIn("Caught Firefox and moved it into MultiTooth",
                      core.now_playing_text({"playing": ["Firefox"],
                                             "caught": ["Firefox"],
                                             "failed": []}))
        self.assertEqual(core.now_playing_text(
            {"playing": ["Firefox"], "caught": [], "failed": []}),
            "Playing through MultiTooth: Firefox.")
        self.assertIn("Nothing is playing yet. Start your movie.",
                      core.now_playing_text({"playing": [], "caught": [],
                                             "failed": []}))

    def test_loopbacks_tagged_and_dont_move(self):
        cmds = core.plan_commands("movie", [SpeakerSetup(ALSA, "Front"),
                                            SpeakerSetup(BT, "Rear")])
        for kind, argv in cmds:
            if kind == "loopback":
                self.assertIn("sink_input_properties="
                              "application.name=MultiTooth", argv)
                self.assertEqual(opts(argv)["sink_dont_move"], "true")


import installer  # noqa: E402
from unittest import mock  # noqa: E402


class FakeInstallRunner:
    """A stock Mint in miniature: ensurepip may be missing, one
    pkexec call installs it, a venv made without it has python
    but no pip (exactly what v1.0 left on a real PC)."""

    def __init__(self, ensurepip=True, pkexec_heals=True):
        self.calls = []
        self.ensurepip = ensurepip
        self.pkexec_heals = pkexec_heals
        self.pip_pythons = set()

    def __call__(self, cmd):
        cmd = list(cmd)
        self.calls.append(cmd)
        if cmd[1:3] == ["-m", "ensurepip"]:
            return (0, "pip 24.0") if self.ensurepip else (1, "No module named ensurepip")
        if cmd[0] == "pkexec":
            if self.pkexec_heals:
                self.ensurepip = True
            return 0, ""
        if cmd[1:3] == ["-m", "venv"]:
            python = os.path.join(cmd[-1], "bin", "python")
            os.makedirs(os.path.dirname(python), exist_ok=True)
            pathlib.Path(python).write_text("")
            if self.ensurepip:
                self.pip_pythons.add(python)
                return 0, ""
            self.pip_pythons.discard(python)
            return 1, "Error: ensurepip is not available"
        if cmd[1:3] == ["-m", "pip"]:
            return (0, "pip 24.0") if cmd[0] in self.pip_pythons else (1, "No module named pip")
        return 0, ""


import pathlib  # noqa: E402


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.venv = os.path.join(self.tmp.name, "venv")
        self.python = os.path.join(self.venv, "bin", "python")
        patcher = mock.patch.object(installer.shutil, "which",
                                    return_value="/usr/bin/pkexec")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def broken_venv(self):
        os.makedirs(os.path.dirname(self.python))
        pathlib.Path(self.python).write_text("broken")

    def ensure(self, runner, missing=()):
        return installer.ensure_venv(self.venv, missing, runner=runner,
                                     say_fn=lambda *a, **k: None)

    def test_venv_package_computed_never_hardcoded(self):
        self.assertEqual(installer.venv_package(12), "python3.12-venv")
        self.assertEqual(installer.venv_package(13), "python3.13-venv")
        self.assertEqual(installer.venv_package(),
                         "python3.%d-venv" % sys.version_info.minor)

    def test_ensurepip_checked_for_real_not_venv_help(self):
        r = FakeInstallRunner(ensurepip=False)
        self.assertFalse(installer.ensurepip_ok(runner=r))
        self.assertNotIn("--help", [a for c in r.calls for a in c])

    def test_broken_venv_and_missing_ensurepip_heal_in_one_pkexec(self):
        self.broken_venv()
        r = FakeInstallRunner(ensurepip=False)
        self.assertIsNone(self.ensure(r, ["pulseaudio-utils"]))
        pk = [c for c in r.calls if c[0] == "pkexec"]
        self.assertEqual(len(pk), 1)
        cmd = pk[0][-1]
        self.assertTrue(cmd.startswith("apt-get update && "))
        self.assertIn("DEBIAN_FRONTEND=noninteractive", cmd)
        self.assertIn("pulseaudio-utils", cmd)
        self.assertIn(installer.venv_package(), cmd)
        self.assertIn("python3-venv", cmd)  # fallback name, same call
        self.assertTrue(installer.venv_has_pip(self.python, runner=r))

    def test_broken_venv_recreated_even_when_ensurepip_present(self):
        self.broken_venv()
        r = FakeInstallRunner(ensurepip=True)
        self.assertIsNone(self.ensure(r))
        self.assertEqual([c for c in r.calls if c[0] == "pkexec"], [])
        self.assertTrue(installer.venv_has_pip(self.python, runner=r))

    def test_good_venv_is_kept(self):
        self.broken_venv()
        r = FakeInstallRunner()
        r.pip_pythons.add(self.python)
        self.assertIsNone(self.ensure(r))
        self.assertEqual([c for c in r.calls if c[1:3] == ["-m", "venv"]], [])

    def test_missing_piece_error_never_blames_the_internet(self):
        self.broken_venv()
        r = FakeInstallRunner(ensurepip=False, pkexec_heals=False)
        err = self.ensure(r)
        self.assertIn("not an internet problem", err)
        self.assertIn(installer.venv_package(), err)
        self.assertNotIn("Check the internet", err)

    def test_download_failure_is_its_own_message(self):
        src = pathlib.Path(installer.__file__).read_text()
        self.assertIn("did not download. Check the internet", src)
        self.assertIn("PySide6-Essentials", src)


if __name__ == "__main__":
    unittest.main()
