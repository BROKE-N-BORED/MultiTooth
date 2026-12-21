# Build notes (dev, not the user README)

## Research, what the stack actually supports

- Linux Mint 22 moved to PipeWire with pipewire-pulse and WirePlumber
  (Mint release notes, quoted on the Mint forums); Mint 21 and older
  use PulseAudio. pactl works on both, so pactl is the one interface.
- PipeWire docs (docs.pipewire.org, pipewire-pulse-modules): the Pulse
  emulation implements its own built-in modules, loadable with
  `pactl load-module`, including module-combine-sink,
  module-null-sink, module-loopback, module-remap-sink and
  module-remap-source. External PulseAudio modules cannot load.
- PipeWire module-loopback options (man page): source, sink,
  latency_msec, rate, channels, channel_map, source_dont_move,
  sink_dont_move, remix. Module-remap-sink/source: master,
  master_channel_map, channels, channel_map, remix.
- BlueZ bluetoothctl (man page): scan on/off, devices, info, pair
  (agent must be selected first), trust, connect, disconnect;
  --timeout and --agent capability flags exist.

## Architecture chosen and why

Not module-combine-sink: it copies the same sound to every sink with
no per-speaker channels and no per-speaker delay. Instead:

1. One module-null-sink named multitooth (stereo, or 6
   channels in true surround), made the default sink. Pre-existing
   sink-inputs are listed BEFORE any module loads and moved over, so
   our own loopbacks can never be moved into the virtual sink.
2. Per speaker, when the role needs specific channels, one
   module-remap-source on the virtual monitor (Left = front-left mono,
   Right = front-right mono, Center = mono downmix in stereo modes or
   front-center in surround, surround Rear = rear-left,rear-right,
   Same sound in surround = stereo downmix).
3. Per speaker, one module-loopback to the real sink with
   latency_msec = 20 + the user's delay, dont_move both ends.
4. Volume is the real sink volume. Test sounds are generated WAVs
   played with paplay --device.

Delay honesty: latency_msec is the loopback buffer latency. On
PulseAudio that is close to a true added delay; on PipeWire-Pulse the
exact realised delay can differ from the number. The app therefore
treats ms as a dial to tune by ear with the sync clicks, and says
"holds this speaker back", not "exact". set-port-latency-offset was
rejected: it changes reported latency for sync compensation, needs
card/port names, persists outside the app, and is not a reliable
audible delay on PipeWire. pw-loopback --delay is PipeWire-only and
would break PulseAudio Mint and complicate cleanup.

Movie front + rear: rear gets the full stereo at the user's rear
volume. No fake DSP upmix is claimed; the requirement (rear never
silent with stereo, rear level adjustable) is met plainly.

True surround: 6-channel virtual sink, discrete extraction. LFE is
not routed, stated in the UI. Real 5.1 source behaviour (whether a
given player sends 6 channels to the default sink) is unproven here.

Bluetooth: bluetoothctl, NoInputNoOutput agent (just-works pairing
speakers use), 30 s pair timeout, then trust and connect. Devices
already paired in Mint list normally. No device is hidden; audio
(icon or Audio Sink/A2DP UUID) sorts first.

Cleanup: state.json written after every module load (module indexes
plus previous default); Stop, close, mid-start failure and next
launch all tear down in reverse order and restore the default.

## Design audit (BNB UI Design Source File Library)

Read in full: repo design-rules.md (578 lines, philosophy, U1 to U39,
D1 to D3, techniques), INDEX.md, verdicts.md, and the entries below.
The current master copy's U3 also carries the 2026-11-18
no-terminal-by-default extension (honored: click-only install, run
and check). Skills read: ui-ux-pro-max, taste-skill (web
focused; took plain copy, one system, real visual, quiet feedback),
design-md-library (inspiration only; no brand file used, own identity
kept). Joshua's rules won every conflict.

An earlier one-window Tk draft was thrown out under U1 and U2 and
rebuilt as native Qt (PySide6) with dedicated tabs.

Rules applied, and where they show:
- Core rule, U1, U34, U19: Room / Bluetooth / Speakers tabs, one job
  per screen, room picture instead of routing jargon.
- U2 native Qt; U3 double-click installer, icon, menu and desktop
  entry, no terminal; U4 menu entry bakes in real installed paths
  (the %k pattern is only in the zip's installer launcher, where it
  resolves its own folder); U5 1020x680, geometry remembered.
- U6 nothing selected by default (test-guarded); U7 no speaker count
  limit (delay 0 to 600 ms in the UI, 0 to 1000 in core, concrete
  reason: past that lip sync is unusable); U9 plain facts copy;
  U10 no third-party brands in docs; U11 no bare ampersand labels;
  U33 no em-dashes in visible text (both test-guarded).
- U12 debug log layer (rotating file, 200-line ring, tracebacks,
  Help > Debug report); U15 own identity: dark movie room, screen
  glow, couch, speakers where you put them; U16 light plus state word
  plus status line, always; U17 real limits in the UI (5.1 needed,
  bass channel not sent, adapter stutter, pause and replay).
- U18 one dialog at a time by construction; U20 every field explains
  itself underneath; U21 minimum up front (checklist order);
  U22 Help > How to Use; U27 single instance lock; U28 refresh keeps
  current picks; U29 and U32 plain errors with Details, nothing
  silent; U30 Bluetooth and routing work in worker threads;
  U35/U36 backend picks rate, channels, modules, base latency; the
  user only sees speakers, jobs, volume, delay; U38 real menu bar
  (File, Go to, Help).

Entries applied:
- 003 Calm technology and 021 Glanceable surfaces: light plus one
  state word plus one status sentence; no popups for normal work.
- 006 Neo-skeuomorphism, lightly: pressable bordered buttons, big
  slider handles, real 1 px borders; no knobs (entry warns against
  rotational drag), sliders with numbers instead.
- 012 Progressive disclosure: tabs; details one click away.
- 013 Diegetic UI: the room is the interface for placement; errors
  stay plain and in sight, per its warning.
- 020 Setup checklist: four steps, honestly ticked from real state,
  first step genuinely done. Adaptation: it stays as a quiet status
  card instead of vanishing forever, because speaker state changes
  every session.
- 023 Focus-first navigation: 2 px border on :focus, never outline
  (verdicts.md: outline renders 0 pixels in this PySide6 build).
- 031 Empty and error states: empty lists say the next action; errors
  name the fix, keep the user's picks, no jokes, no blame.
- 033 Forgiving UI: Stop and close restore the previous output;
  crash leftovers cleaned next launch; nothing destructive exists.
- 042 Touch targets: buttons 44 px minimum, Start and Stop 60 px.
- 048 Sound as UI feedback: only user-pressed test sound and sync
  clicks, always paired with text; no decorative sounds.
- 061 Feedback loops: every action answers in the status line with
  state a person can interpret, not just a color.
- 071 Microcopy: buttons say what happens; errors say what to do next.
- 072 Dark mode done right: #17131d base (not pure black), lighter
  raised cards, desaturated amber, off-white text, one token set.

Verdicts.md lessons used: focus ring is border not outline; long
dialog text scrolls with the button always visible; read-only list
items have ItemIsUserCheckable cleared; feedback is text and state,
not transform animation, on Qt.

Not met, honestly:
- U13 real-PC verdict: still owed on Joshua's Mint PC. D1 ship is
  GitHub push plus Release. The connector snapshot push carries
  UTF-8 text only, so the PNG icons are not in the snapshot commit;
  they are in the Release zip (the install path, with the verified
  executable modes), and the installer treats a missing icon as
  non-fatal so a text-only repo copy still installs. D2/D3 installer
  and creative icon are in the zip.
- U24 resumable downloads: pip install is re-runnable and the
  installer says so, but a partial wheel download is not resumed.
- U26 cancel: scan is a fixed 8 seconds with visible state, no cancel
  button; bluetoothctl timeout owns it.
- U37 live measurements: no live level meters in v1; the room shows
  real placed state, not invented numbers.
- U27 focus: a second launch says the app is already open instead of
  raising the window.
- U39, U14, U23, U25, U31: no models, no web UI, no destructive
  action, no heavy parallel work in this app.

## Honest gaps

Sandbox has no pactl, PipeWire, PulseAudio or Bluetooth, so routing
and pairing are mock-tested only. Only Joshua's PC can prove: real
pairing, two A2DP speakers at once on his adapter, PipeWire-Pulse
module loads and realised delay, players sending 5.1, and stutter.

## v1.0.3 real-PC audit

Photo evidence, 2026-12-10: no visible tick box on either speaker,
both volumes 0, test sound claimed success, raw hardware name.
Proven by probe renders in this sandbox: with the app stylesheet
and no QCheckBox/QRadioButton indicator rules, Qt draws NOTHING for
an unchecked indicator (checked shows only a tick or dot). That is
the invisible selection, fully reproduced. Indicators are now
drawn in the stylesheet, 26 and 24 px amber, filled when checked,
and a GUI test counts amber pixels in the rendered widget.

Volume 0: initial 80 renders correctly, so it was not the default.
Probed mechanism: a plain QSlider accepts the mouse wheel and moves
3 points a notch, and the job combo changes one entry a notch. The
sliders span the whole card in a scroll area, so scrolling the tab
turns speakers down while the page does not move. That fits the
photo and is a real defect either way; the exact hand movement on
his PC is not claimed as proven. Wheel is now ignored by sliders
and combos and reaches the scroll area. Volumes read the real sink
level from pactl JSON or text, unversioned v1.0 zero volumes are
ignored once (config version 2 keeps a deliberate later 0), live
slider changes apply to the sink, Test sound unmutes and sets the
level before two stereo beeps with a wake-up silence, and Start
pins the virtual sink at 100 percent unmuted and checks every
pactl volume command (v1.0 ignored those return codes).

## v1.0.4 stream watcher

Real-PC report 2026-12-10 22:17: browser audio reached the Bluetooth
speaker directly, app controls did not govern it, terrible delay.
Proven in code: start() moved only pre-existing sink-inputs once;
nothing caught streams created or recreated after Start. Suspected,
not proven on his machine: WirePlumber stream-restore sent the
browser to its remembered Bluetooth sink despite the default.

Official docs checked: PipeWire module-loopback lists
sink_input_properties and sink_dont_move; PulseAudio module-loopback
lists the same; paplay has --client-name and --property. So our
loopbacks and test sounds are tagged application.name=MultiTooth.
Watcher safety is layered: tagged name, owner module in state.json,
DONT_MOVE flag, loopback in name/driver, multitooth node name; and
only streams with an application.name are ever moved. Unknown
plumbing and streams whose sink cannot be resolved are left alone.
JSON first (sink index mapped to name, virtual included), text
fallback. Test sound while running stays on the chosen speaker
because it is tagged MultiTooth; sync clicks already target the
virtual sink. Delay apply tears routing down and starts it again
behind one button, watcher stopped during the swap and restarted
after; latency_msec honesty from v1.0 still applies.
