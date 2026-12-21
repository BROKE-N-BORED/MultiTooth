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
    volume: object = None          # real current percent, or None
    muted: bool = False

    @property
    def plain_name(self):
        return plain_sink_name(self.name, self.description, self.bluetooth)


def _is_bt(name, desc=""):
    return name.startswith(("bluez_", "bluez-")) or "bluetooth" in desc.lower()


def plain_sink_name(name, description="", bluetooth=False):
    """A name a person can act on. The hardware description stays
    available as small secondary text, never as the headline.

    Joshua's PC, 2026-12-10: "Family 17h/19h HD Audio Controller
    Analog Stereo" is his computer speakers. Say so.
    """
    low = (name or "").lower()
    desc = (description or "").strip()
    dlow = desc.lower()
    if bluetooth:
        return desc if desc and not desc.startswith("bluez") \
            else "Bluetooth speaker"
    if "headphone" in low + dlow or "headset" in low + dlow:
        return "Headphones"
    if "hdmi" in low or "displayport" in low or "hdmi" in dlow:
        return "TV or monitor"
    if "iec958" in low or "spdif" in low + dlow or "digital" in low:
        return "Digital output"
    if "usb" in low:
        return "USB speakers"
    if (low.startswith("alsa_output") or "analog" in low
            or "built-in" in dlow or "hd audio" in dlow
            or "audio controller" in dlow):
        return "Computer speakers"
    return desc or "Speakers"


def _clamp_volume(value):
    try:
        return max(0, min(100, int(value)))
    except (TypeError, ValueError):
        return None


def _json_volume(volume):
    """pactl JSON: {"front-left": {"value_percent": "75%"}, ...}"""
    if not isinstance(volume, dict):
        return None
    percents = []
    for channel in volume.values():
        if isinstance(channel, dict):
            raw = str(channel.get("value_percent", "")).strip().rstrip("%")
            value = _clamp_volume(raw)
            if value is not None:
                percents.append(value)
    return max(percents) if percents else None


def parse_sinks_json(text):
    data = json.loads(text)
    out = []
    for s in data:
        name = s.get("name", "")
        if not name or name == VIRTUAL or name.startswith(VIRTUAL + "_"):
            continue
        desc = s.get("description") or name
        out.append(Sink(name, desc, _is_bt(name, desc),
                        _json_volume(s.get("volume")),
                        bool(s.get("mute", False))))
    return out


def parse_sinks_text(text):
    out = []
    name = desc = None
    volume, muted = None, False

    def flush():
        if name and name != VIRTUAL and not name.startswith(VIRTUAL + "_"):
            out.append(Sink(name, desc or name, _is_bt(name, desc or ""),
                            volume, muted))
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"Sink #\d+$", s):
            flush(); name = desc = None; volume, muted = None, False
        elif s.startswith("Name:"):
            name = s[5:].strip()
        elif s.startswith("Description:"):
            desc = s[12:].strip()
        elif s.startswith("Mute:"):
            muted = s[5:].strip().lower() == "yes"
        elif s.startswith("Volume:"):
            # Not "Base Volume:". Per-channel percents, loudest wins.
            found = [_clamp_volume(v) for v in re.findall(r"(\d+)%", s)]
            found = [v for v in found if v is not None]
            volume = max(found) if found else None
    flush()
    return out


def parse_short_ids(text):
    ids = []
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            ids.append(parts[0])
    return ids


# ------------------------------------------------------------------ streams
@dataclass
class Stream:
    """One playback stream (a sink-input), with who it belongs to."""
    index: str
    sink: str = ""                 # sink NAME it sits on, if known
    properties: dict = field(default_factory=dict)
    owner_module: str = ""
    driver: str = ""
    flags: str = ""

    @property
    def app_name(self):
        return str(self.properties.get("application.name", "")).strip()

    @property
    def plain_name(self):
        name = self.app_name
        low = name.lower()
        for known, plain in (("firefox", "Firefox"), ("chromium", "Chromium"),
                             ("chrome", "Chrome"), ("brave", "Brave"),
                             ("vlc", "VLC"), ("mpv", "mpv")):
            if known in low:
                return plain
        return name


def is_own_stream(stream, own_modules=()):
    """True for MultiTooth's own loopbacks and test sounds, and for
    system loopbacks generally. Moving one of these into the virtual
    sink would be feedback, so the watcher is layered and cautious:

    1. our loopbacks and test sounds are tagged
       application.name=MultiTooth when created;
    2. a stream owned by a module we loaded is ours;
    3. our loopbacks carry sink_dont_move, shown as DONT_MOVE;
    4. anything calling itself a loopback is left alone.
    """
    props = stream.properties
    if stream.owner_module and str(stream.owner_module) in \
            {str(m) for m in own_modules}:
        return True
    if stream.app_name.lower() == "multitooth":
        return True
    if "dont_move" in str(stream.flags).lower():
        return True
    haystack = " ".join(str(props.get(k, "")) for k in
                        ("application.name", "media.name", "node.name",
                         "application.process.binary")).lower()
    if "loopback" in haystack or "loopback" in stream.driver.lower():
        return True
    if str(props.get("node.name", "")).startswith(VIRTUAL):
        return True
    return False


def is_app_stream(stream, own_modules=()):
    """Only streams that clearly belong to an application are ever
    moved. No application name, no move: unknown system plumbing is
    safer left exactly where it is."""
    return bool(stream.app_name) and not is_own_stream(stream, own_modules)


def parse_sink_inputs_json(text, sink_names=None):
    sink_names = sink_names or {}
    out = []
    for item in json.loads(text):
        if not isinstance(item, dict) or "index" not in item:
            continue
        sink = item.get("sink", "")
        flags = item.get("flags", "")
        out.append(Stream(
            str(item["index"]),
            sink_names.get(str(sink), str(sink) if not str(sink).isdigit() else ""),
            dict(item.get("properties") or {}),
            str(item.get("owner_module", "") or ""),
            str(item.get("driver", "") or ""),
            " ".join(flags) if isinstance(flags, list) else str(flags or "")))
    return out


def parse_sink_inputs_text(text, sink_names=None):
    sink_names = sink_names or {}
    out, cur = [], None
    for line in text.splitlines():
        m = re.match(r"Sink Input #(\d+)$", line.strip())
        if m:
            cur = Stream(m.group(1)); out.append(cur); continue
        if cur is None:
            continue
        s = line.strip()
        prop = re.match(r'([\w.]+) = "(.*)"$', s)
        if prop:
            cur.properties[prop.group(1)] = prop.group(2)
        elif s.startswith("Driver:"):
            cur.driver = s[7:].strip()
        elif s.startswith("Owner Module:"):
            cur.owner_module = s[13:].strip()
        elif s.startswith("Sink:"):
            raw = s[5:].strip()
            cur.sink = sink_names.get(raw, "" if raw.isdigit() else raw)
        elif s.startswith("Flags:"):
            cur.flags = s[6:].strip()
    return out


def parse_sink_names_json(text):
    return {str(s["index"]): s["name"] for s in json.loads(text)
            if isinstance(s, dict) and "index" in s and s.get("name")}


def parse_sink_names_text(text):
    names, index = {}, None
    for line in text.splitlines():
        m = re.match(r"Sink #(\d+)$", line.strip())
        if m:
            index = m.group(1)
        elif index and line.strip().startswith("Name:"):
            names[index] = line.strip()[5:].strip(); index = None
    return names


def now_playing_text(result):
    """The Room line that tells him his controls govern the sound."""
    playing = result.get("playing", [])
    caught = result.get("caught", [])
    if caught:
        who = ", ".join(caught)
        return ("Caught %s and moved it into MultiTooth. "
                "Your volume and delay control it now." % who)
    if playing:
        return "Playing through MultiTooth: " + ", ".join(playing) + "."
    if result.get("failed"):
        return ("A program would not move into MultiTooth: "
                + ", ".join(result["failed"])
                + ". Pause it and play it again.")
    return "Nothing is playing yet. Start your movie."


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
        if s.volume == 0:
            raise AudioError("A ticked speaker has volume 0, so Start "
                             "would be silent. Turn it up first.")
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
                      "source_dont_move=true", "sink_dont_move=true",
                      # Tag our own streams so the watcher can
                      # never mistake a loopback for a movie.
                      # PipeWire and PulseAudio both document
                      # sink_input_properties for module-loopback.
                      "sink_input_properties=application.name=MultiTooth"]))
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
            # The combined output itself can come back muted or at 0
            # from a remembered state, and then every speaker is
            # silent while Start claims success. Pin it, and check
            # every command instead of ignoring failures.
            self.prepare_sink(VIRTUAL, 100)
            for s in setups:
                self.prepare_sink(s.sink, s.volume)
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


    def streams(self):
        """Every playback stream, with properties and sink names."""
        rc, out, _ = self._pactl("--format=json", "list", "sinks")
        if rc == 0 and out.strip().startswith("["):
            try:
                names = parse_sink_names_json(out)
                rc, out, err = self._pactl("--format=json", "list",
                                           "sink-inputs")
                if rc == 0 and out.strip().startswith("["):
                    return parse_sink_inputs_json(out, names)
            except (ValueError, KeyError, TypeError):
                pass
        rc, out, err = self._pactl("list", "sinks")
        names = parse_sink_names_text(out) if rc == 0 else {}
        rc, out, err = self._pactl("list", "sink-inputs")
        if rc != 0:
            raise AudioError("Could not see what is playing.",
                             (out + err).strip())
        return parse_sink_inputs_text(out, names)

    def catch_streams(self):
        """One watcher pass while running.

        Start only moves what was already playing. A browser started
        later, or restored by WirePlumber to the Bluetooth speaker it
        remembers, used to sneak straight past MultiTooth: sound came
        out, but no app control or delay governed it (real PC,
        2026-12-10). This moves any clear application stream that is
        not on the virtual sink onto it, and never touches our own
        loopbacks or test sounds (see is_own_stream).
        """
        state = self.load_state() or {}
        own = state.get("modules", [])
        playing, caught, failed = [], [], []
        for stream in self.streams():
            if not is_app_stream(stream, own):
                continue
            if stream.sink == VIRTUAL:
                if stream.plain_name not in playing:
                    playing.append(stream.plain_name)
                continue
            if not stream.sink:
                continue        # cannot tell where it is: leave it alone
            rc, _out, _err = self._pactl("move-sink-input", stream.index,
                                         VIRTUAL)
            bucket = caught if rc == 0 else failed
            if stream.plain_name not in bucket:
                bucket.append(stream.plain_name)
            if rc == 0 and stream.plain_name not in playing:
                playing.append(stream.plain_name)
        return {"playing": playing, "caught": caught, "failed": failed}

    def _must(self, argv, plain):
        rc, out, err = self.run(argv)
        if rc != 0:
            raise AudioError(plain, " ".join(argv) + "\n"
                             + (out + err).strip())
        return out

    def prepare_sink(self, sink, percent):
        """Unmute and set a real level, or say exactly what failed."""
        self._must(["pactl", "set-sink-mute", sink, "0"],
                   "The sound system would not unmute that speaker.")
        self._must(["pactl", "set-sink-volume", sink,
                    "%d%%" % int(percent)],
                   "The sound system would not set that speaker volume.")

    def set_volume(self, sink, percent):
        self.prepare_sink(sink, percent)

    def play_file(self, path, sink):
        argv = ["paplay", "--client-name=MultiTooth",
                "--property=application.name=MultiTooth",
                "--device=" + sink, path]
        rc, out, err = self.run(argv, timeout=30)
        if rc != 0:
            raise AudioError("Could not play the test sound on that speaker.",
                             " ".join(argv) + "\n" + (out + err).strip())

    def play_test(self, path, sink, percent):
        """A test that proves something: that speaker, unmuted, at the
        slider level, then the sound. v1.0 just ran paplay, so a muted
        or zero speaker tested as silence with a success message."""
        self.prepare_sink(sink, percent)
        self.play_file(path, sink)


# --------------------------------------------------------------- test sounds
def _write_stereo(path, samples, rate=48000):
    with wave.open(path, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<hh", s, s) for s in samples))
    return path


def make_tone_wav(path, freq=660):
    """Two clear stereo beeps after a short silence. The silence opens
    the stream first: a sleeping Bluetooth speaker can eat most of a
    0.7 second mono tone just waking up, which is what v1.0 shipped."""
    rate = 48000
    samples = [0] * int(rate * 0.35)
    for beep in range(2):
        n = int(rate * 0.7)
        samples += [int(20000 * math.sin(2 * math.pi * freq * i / rate)
                        * min(1, i / 2000, (n - i) / 2000))
                    for i in range(n)]
        if beep == 0:
            samples += [0] * int(rate * 0.2)
    return _write_stereo(path, samples, rate)


def make_click_wav(path, clicks=6, gap=0.6):
    """Sharp stereo clicks, one every 0.6 s, after a wake-up silence:
    if two speakers are out of sync you hear a double click."""
    rate = 48000
    lead = int(rate * 0.4)
    samples = [0] * (lead + int(rate * gap * clicks))
    for c in range(clicks):
        start = lead + int(c * gap * rate)
        for i in range(int(rate * 0.02)):
            samples[start + i] = int(20000 * math.sin(2 * math.pi * 1500 * i / rate)
                                     * (1 - i / (rate * 0.02)))
    return _write_stereo(path, samples, rate)


# -------------------------------------------------------------------- config
CONFIG_VERSION = 2     # 1 (unversioned) could save wheel-zeroed volumes


def save_config(config, config_dir=CONFIG_DIR):
    config = dict(config, version=CONFIG_VERSION)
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
