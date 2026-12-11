"""MultiTooth core: Bluetooth (BlueZ) and audio routing
(PipeWire-Pulse or PulseAudio, both through pactl). No GUI code here,
so everything can be tested without sound hardware.
"""
import json
import math
import os
import re
import struct
import subprocess
import wave
from dataclasses import dataclass, field, asdict

VIRTUAL = "multitooth"
BASE_LATENCY_MS = 20
ROLES = ["Front", "Rear", "Left", "Right", "Center", "Same sound"]
MODES = {
    "same": "Same sound everywhere",
    "movie": "Movie front + rear (works with normal stereo)",
    "surround": "True surround (the movie itself must have surround sound)",
}
CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    "multitooth")


class AudioError(Exception):
    def __init__(self, plain, detail=""):
        super().__init__(plain)
        self.plain = plain
        self.detail = detail


def default_runner(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise AudioError("A program this app needs is missing: " + cmd[0],
                         " ".join(cmd))
    except subprocess.TimeoutExpired:
        raise AudioError("That took too long and was stopped.",
                         "Timed out: " + " ".join(cmd))
    return p.returncode, p.stdout or "", p.stderr or ""


# ---------------------------------------------------------------- Bluetooth
@dataclass
class BTDevice:
    address: str
    name: str
    paired: bool = False
    connected: bool = False
    audio: bool = False

    @property
    def unnamed(self):
        return is_unnamed(self.name, self.address)

    @property
    def display_name(self):
        if not self.unnamed:
            return self.name.strip()
        return "Unnamed speaker" if self.audio else "Unnamed device"

    @property
    def visible_by_default(self):
        # A speaker he might need is never hidden, named or not.
        return (not self.unnamed or self.audio or self.paired
                or self.connected)


_MAC = r"([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})"
_MAC_ANY = r"[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}"


def is_unnamed(name, address=""):
    """True when a device broadcasts no human name.

    BlueZ fills the gap with the device address, usually with dashes
    (22-4D-7E-E6-97-8F on Joshua's PC). That is not a name, and no
    scan can turn it into one: the device simply does not send one.
    """
    text = (name or "").strip()
    if not text:
        return True
    if re.fullmatch(_MAC_ANY, text):
        return True
    if address:
        squash = lambda v: re.sub(r"[^0-9A-Fa-f]", "", v).lower()  # noqa: E731
        if squash(text) == squash(address):
            return True
    return False


def real_device_name(address, *candidates):
    """First candidate that is an actual name, else empty."""
    for candidate in candidates:
        if candidate and not is_unnamed(candidate, address):
            return candidate.strip()
    return ""


def split_devices(devices):
    """(shown by default, unnamed junk kept out of the way)."""
    shown = [d for d in devices if d.visible_by_default]
    hidden = [d for d in devices if not d.visible_by_default]
    return shown, hidden


def parse_devices(text):
    """`bluetoothctl devices` lines: Device AA:BB:.. Name here"""
    out = []
    for line in text.splitlines():
        m = re.match(r"\s*Device\s+" + _MAC + r"\s*(.*)$", line)
        if m:
            address = m.group(1).upper()
            out.append(BTDevice(address,
                                real_device_name(address, m.group(2))))
    return out


def parse_device_info(text):
    """`bluetoothctl info MAC` -> dict. Audio = speaker/headset icon or
    an Audio Sink / A2DP service line."""
    info = {"paired": False, "connected": False, "audio": False,
            "name": "", "alias": ""}
    for line in text.splitlines():
        s = line.strip()
        low = s.lower()
        if low.startswith("paired:"):
            info["paired"] = low.endswith("yes")
        elif low.startswith("connected:"):
            info["connected"] = low.endswith("yes")
        elif low.startswith("name:"):
            info["name"] = s[5:].strip()
        elif low.startswith("alias:"):
            info["alias"] = s[6:].strip()
        elif low.startswith("icon:"):
            if any(k in low for k in ("audio", "speaker", "headset", "headphone")):
                info["audio"] = True
        elif "audio sink" in low or "a2dp" in low or "0000110b" in low:
            info["audio"] = True
    return info


class Bluetooth:
    def __init__(self, runner=default_runner):
        self.run = runner

    def _ctl(self, *args, timeout=20):
        return self.run(["bluetoothctl", *args], timeout=timeout)

    def available(self):
        rc, out, err = self._ctl("list")
        return rc == 0 and "Controller" in out, (out + err).strip()

    def scan(self, seconds=8):
        # --timeout makes bluetoothctl stop the scan by itself.
        self.run(["bluetoothctl", "--timeout", str(seconds), "scan", "on"],
                 timeout=seconds + 10)
        return self.devices()

    def devices(self):
        rc, out, err = self._ctl("devices")
        if rc != 0:
            raise AudioError("Could not list Bluetooth devices. "
                             "Is Bluetooth turned on?", (out + err).strip())
        devices = parse_devices(out)
        for d in devices:
            rc, info_text, _ = self._ctl("info", d.address)
            if rc == 0:
                i = parse_device_info(info_text)
                d.paired, d.connected, d.audio = i["paired"], i["connected"], i["audio"]
                # Alias is the name a person set or saw in Mint settings,
                # then the broadcast Name, then the list line. An address
                # in any of those places is still no name at all.
                d.name = real_device_name(d.address, i["alias"],
                                          i["name"], d.name)
        # Audio devices first. The window keeps unnamed non-audio junk
        # collapsed; core returns everything so the count is real.
        return sorted(devices,
                      key=lambda d: (not d.audio, d.display_name.lower()))

    def pair(self, address):
        # NoInputNoOutput = "just works" pairing, which is what speakers
        # use; no PIN typing in a terminal. Then trust, then connect.
        rc, out, err = self.run(
            ["bluetoothctl", "--timeout", "30", "--agent", "NoInputNoOutput",
             "pair", address], timeout=45)
        text = out + err
        if "Pairing successful" not in text and "already" not in text.lower():
            raise AudioError(
                "Pairing did not work. Put the speaker in pairing mode, "
                "keep it close, and try again.", text.strip())
        self._ctl("trust", address)
        return self.connect(address)

    def connect(self, address):
        rc, out, err = self.run(["bluetoothctl", "--timeout", "20",
                                 "connect", address], timeout=35)
        text = out + err
        if "Connection successful" not in text and rc != 0:
            raise AudioError(
                "Could not connect. The speaker may be off, connected to "
                "something else, or the Bluetooth adapter may not handle "
                "this many speakers at once.", text.strip())
        return text.strip()

    def disconnect(self, address):
        rc, out, err = self._ctl("disconnect", address)
        if rc != 0:
            raise AudioError("Could not disconnect that device.",
                             (out + err).strip())
        return (out + err).strip()


# ------------------------------------------------------------------- sinks
@dataclass
class Sink:
    name: str
    description: str
    bluetooth: bool = False


def _is_bt(name, desc=""):
    return name.startswith(("bluez_", "bluez-")) or "bluetooth" in desc.lower()


def parse_sinks_json(text):
    data = json.loads(text)
    out = []
    for s in data:
        name = s.get("name", "")
        if not name or name == VIRTUAL or name.startswith(VIRTUAL + "_"):
            continue
        desc = s.get("description") or name
        out.append(Sink(name, desc, _is_bt(name, desc)))
    return out


def parse_sinks_text(text):
    out, name, desc = [], None, None

    def flush():
        if name and name != VIRTUAL and not name.startswith(VIRTUAL + "_"):
            out.append(Sink(name, desc or name, _is_bt(name, desc or "")))
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"Sink #\d+$", s):
            flush(); name = desc = None
        elif s.startswith("Name:"):
            name = s[5:].strip()
        elif s.startswith("Description:"):
            desc = s[12:].strip()
    flush()
    return out


def parse_short_ids(text):
    ids = []
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            ids.append(parts[0])
    return ids


# ------------------------------------------------------------------ routing
@dataclass
class SpeakerSetup:
    sink: str
    role: str
    volume: int = 80
    delay_ms: int = 0


# What each role takes from the virtual output.
# (remap channel_map, master_channel_map, remix) or None = plain copy.
_STEREO_ROLES = {
    "Front": None, "Rear": None, "Same sound": None,
    "Left": ("mono", "front-left", "no"),
    "Right": ("mono", "front-right", "no"),
    "Center": ("mono", None, "yes"),          # left+right mixed to mono
}
_SURROUND_ROLES = {
    "Front": ("front-left,front-right", "front-left,front-right", "no"),
    "Rear": ("front-left,front-right", "rear-left,rear-right", "no"),
    "Left": ("mono", "front-left", "no"),
    "Right": ("mono", "front-right", "no"),
    "Center": ("mono", "front-center", "no"),
    "Same sound": ("front-left,front-right", None, "yes"),  # downmix
}


def plan_commands(mode, setups):
    """Pure function: the exact pactl module loads for a setup.
    Returns list of (kind, argv). kind: 'virtual' | 'remap' | 'loopback'.
    Order matters: virtual sink first, then per speaker remap+loopback.
    """
    if mode not in MODES:
        raise AudioError("Pick how you want the sound split first.")
    if len(setups) < 1:
        raise AudioError("Pick at least one speaker first.")
    for s in setups:
        if s.role not in ROLES:
            raise AudioError("Pick a job (Front, Rear, ...) for every "
                             "speaker you ticked.")
        if not 0 <= s.delay_ms <= 1000:
            raise AudioError("Delay must be between 0 and 1000 ms.")
        if not 0 <= s.volume <= 100:
            raise AudioError("Volume must be between 0 and 100.")
    if mode == "surround":
        cmap, channels, roles = ("front-left,front-right,front-center,lfe,"
                                 "rear-left,rear-right"), 6, _SURROUND_ROLES
    else:
        cmap, channels, roles = "front-left,front-right", 2, _STEREO_ROLES
    cmds = [("virtual", ["pactl", "load-module", "module-null-sink",
                         "sink_name=" + VIRTUAL,
                         "channels=%d" % channels, "channel_map=" + cmap,
                         "rate=48000",
                         "sink_properties=device.description=MultiTooth"])]
    for i, s in enumerate(setups):
        source = VIRTUAL + ".monitor"
        spec = roles[s.role]
        if mode == "same":
            spec = None          # party mode: everybody gets plain stereo
        if spec:
            ch_map, master_map, remix = spec
            src = "%s_spk%d" % (VIRTUAL, i)
            argv = ["pactl", "load-module", "module-remap-source",
                    "source_name=" + src, "master=" + source,
                    "channels=%d" % (ch_map.count(",") + 1),
                    "channel_map=" + ch_map, "remix=" + remix]
            if master_map:
                argv.append("master_channel_map=" + master_map)
            cmds.append(("remap", argv))
            source = src
        cmds.append(("loopback",
                     ["pactl", "load-module", "module-loopback",
                      "source=" + source, "sink=" + s.sink,
                      "latency_msec=%d" % (BASE_LATENCY_MS + s.delay_ms),
                      "source_dont_move=true", "sink_dont_move=true"]))
    return cmds


class Audio:
    def __init__(self, runner=default_runner, config_dir=CONFIG_DIR):
        self.run = runner
        self.dir = config_dir
        self.state_path = os.path.join(config_dir, "state.json")

    def _pactl(self, *args, timeout=20):
        return self.run(["pactl", *args], timeout=timeout)

    def server_name(self):
        rc, out, err = self._pactl("info")
        if rc != 0:
            raise AudioError("The sound system is not answering.",
                             (out + err).strip())
        for line in out.splitlines():
            if line.startswith("Server Name:"):
                return line.split(":", 1)[1].strip()
        return "unknown"

    def sinks(self):
        rc, out, err = self._pactl("--format=json", "list", "sinks")
        if rc == 0 and out.strip().startswith("["):
            try:
                return parse_sinks_json(out)
            except (ValueError, KeyError, TypeError):
                pass
        rc, out, err = self._pactl("list", "sinks")
        if rc != 0:
            raise AudioError("Could not list speakers. Is sound working "
                             "on this computer?", (out + err).strip())
        return parse_sinks_text(out)

    def default_sink(self):
        rc, out, _ = self._pactl("get-default-sink")
        return out.strip() if rc == 0 else ""

    # -- state file: what we created, so a crash can be cleaned up later
    def _save_state(self, state):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, self.state_path)

    def load_state(self):
        try:
            with open(self.state_path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def start(self, mode, setups):
        cmds = plan_commands(mode, setups)
        previous = self.default_sink()
        if previous == VIRTUAL:
            previous = ""
        # Streams already playing, noted BEFORE we make our own, so we
        # never move our own loopbacks into the virtual sink (feedback).
        rc, out, _ = self._pactl("list", "short", "sink-inputs")
        existing = parse_short_ids(out) if rc == 0 else []
        modules = []
        try:
            for kind, argv in cmds:
                rc, out, err = self.run(argv)
                index = out.strip()
                if rc != 0 or not index.isdigit():
                    raise AudioError(
                        "The sound system would not set up the %s step. "
                        "Nothing was left half-done." % kind,
                        " ".join(argv) + "\n" + (out + err).strip())
                modules.append(index)
                self._save_state({"modules": modules,
                                  "previous_default": previous})
            for s in setups:
                self._pactl("set-sink-volume", s.sink, "%d%%" % s.volume)
                self._pactl("set-sink-mute", s.sink, "0")
            rc, out, err = self._pactl("set-default-sink", VIRTUAL)
            if rc != 0:
                raise AudioError("Made the combined output but could not "
                                 "make it the main output.",
                                 (out + err).strip())
            moved = 0
            for sid in existing:
                rc, _, _ = self._pactl("move-sink-input", sid, VIRTUAL)
                moved += (rc == 0)
            return {"modules": modules, "previous_default": previous,
                    "moved_streams": moved}
        except Exception:
            self._teardown(modules, previous)
            raise

    def _teardown(self, modules, previous):
        errors = []
        if previous:
            rc, out, err = self._pactl("set-default-sink", previous)
            if rc != 0:
                errors.append((out + err).strip())
        for index in reversed(modules):   # loopbacks first, virtual last
            rc, out, err = self._pactl("unload-module", str(index))
            if rc != 0:
                errors.append((out + err).strip())
        try:
            os.remove(self.state_path)
        except OSError:
            pass
        return errors

    def stop(self):
        state = self.load_state()
        if not state:
            return []
        return self._teardown(state.get("modules", []),
                              state.get("previous_default", ""))

    def cleanup_leftovers(self):
        """Leftovers from a crash or a forced close. True if any found."""
        if self.load_state():
            self.stop()
            return True
        return False

    def set_volume(self, sink, percent):
        self._pactl("set-sink-volume", sink, "%d%%" % int(percent))

    def play_file(self, path, sink):
        rc, out, err = self.run(["paplay", "--device=" + sink, path],
                                timeout=30)
        if rc != 0:
            raise AudioError("Could not play the test sound on that speaker.",
                             (out + err).strip())


# --------------------------------------------------------------- test sounds
def make_tone_wav(path, freq=660, seconds=0.7):
    rate = 48000
    frames = b"".join(
        struct.pack("<h", int(12000 * math.sin(2 * math.pi * freq * i / rate)
                              * min(1, i / 2000, (rate * seconds - i) / 2000)))
        for i in range(int(rate * seconds)))
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(frames)
    return path


def make_click_wav(path, clicks=6, gap=0.6):
    """Sharp clicks, one every 0.6 s: if two speakers are out of sync
    you hear a double click instead of one."""
    rate = 48000
    samples = [0] * int(rate * gap * clicks)
    for c in range(clicks):
        start = int(c * gap * rate)
        for i in range(int(rate * 0.02)):
            samples[start + i] = int(16000 * math.sin(2 * math.pi * 1500 * i / rate)
                                     * (1 - i / (rate * 0.02)))
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", s) for s in samples))
    return path


# -------------------------------------------------------------------- config
def save_config(config, config_dir=CONFIG_DIR):
    os.makedirs(config_dir, exist_ok=True)
    path = os.path.join(config_dir, "config.json")
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(config, f, indent=1)
    os.replace(tmp, path)


def load_config(config_dir=CONFIG_DIR):
    """None on first run: the app then selects nothing at all."""
    try:
        with open(os.path.join(config_dir, "config.json")) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None
