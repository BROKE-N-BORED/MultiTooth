# MultiTooth Changelog

## v1.0.4, 2026-12-10

The browser can no longer sneak around MultiTooth. On the first real
Mint PC, sound came out of the computer and the Bluetooth speaker,
but the browser was playing straight to the Bluetooth speaker, not
through the app, so the app controls and delay did not govern it and
the speakers were badly out of sync. Start only moved what was
already playing; a browser started later, or restored by the sound
system to the speaker it remembers, bypassed everything.

Now, while started, MultiTooth checks every 1.5 seconds and moves
any clear application stream into itself. Its own loopbacks and test
sounds are tagged and never touched, and unknown system plumbing is
left alone. The Room tab says in plain words what is playing through
MultiTooth, or that nothing is playing yet. Stop and closing the app
stop the watcher for good.

Delay is simple now: while playing, the Room tab has one hold-back
slider for the computer speakers, a Use 180 ms starting point, Apply
delay (the app re-applies the routing for you), and Sync clicks next
to it. No tab hunting, no Stop and Start by hand. Per speaker delay
stays on the Speakers tab.

## v1.0.3, 2026-12-10

Speakers tab fix from the first real Mint PC, where none of it
worked. The tick boxes were invisible: the app stylesheet had no
indicator rules, so Qt drew no box at all for an unchecked checkbox
or radio button. Now every speaker has a big amber Use this speaker
box, filled when on, and the Room choices have big circles. Checked
by rendered pixels in the tests, not just widget state.

Volume can no longer be silently zeroed by scrolling. The sliders
used to eat the mouse wheel and move while the page sat still; now
the wheel scrolls the page and never changes a slider or a job.
Volumes start at each speaker's real current level, broken zero
volumes saved by v1.0 are ignored once, and moving a volume slider
changes the real speaker right away.

Test sound actually tests: it unmutes that speaker, sets the slider
level, then plays two clear stereo beeps after a short wake-up
silence, instead of one short quiet tone a sleeping Bluetooth
speaker could swallow. A zero slider is set to 60 and the app says
so. Start unmutes and pins its own combined output, checks every
volume command instead of ignoring failures, and says exactly what
is still missing instead of one vague error. Computer speakers are
called Computer speakers, with the hardware name small underneath.

## v1.0.2, 2026-12-10

Device list fix from the first real Mint PC, plus the v1.0.1
installer fix. v1.0.1 was pushed but never released; this version
supersedes it, so install this one.

The Bluetooth tab showed rows of numbers like 22-4D-7E-E6-97-8F.
Those devices do not broadcast a name at all, so nobody can tell
what they are; the numbers were just their addresses. Now the list
shows devices a person can recognize: anything with a real name,
plus any speaker or paired device even if it has no name, labeled
plainly. The unnamed rest are collapsed into one line with a real
count and a Show them anyway button. Addresses are never shown as
a name.

## v1.0.1, 2026-12-10 (pushed, not released, superseded by v1.0.2)

Installer fix from the first real Mint PC. v1.0 checked the wrong
thing, so on a stock Mint it made an app folder with no pip in it,
then blamed the internet, and running it again hit the same broken
folder. Now the installer checks for real, installs the one free
system piece it needs with the normal password window, and removes
and recreates a broken folder by itself. If v1.0 failed with
"No module named pip", just run this installer. The window toolkit
download is also smaller now. The app itself is unchanged.

## v1.0, 2026-12-10

First version. Play one movie or song through more than one speaker
at the same time, for example the computer speakers in front of you
and a Bluetooth speaker behind you.

- Room, Bluetooth and Speakers tabs. The room shows the screen, the
  couch, and your speakers where you put them.
- Scan, pair, connect and disconnect Bluetooth speakers inside the
  app. Speakers already paired in Mint settings show up too.
- Every real output can be ticked, Bluetooth and computer or wired,
  with a job (Front, Rear, Left, Right, Center or Same sound), its
  own volume, its own delay, and a test sound. Nothing is picked
  for you on the first run.
- Same sound everywhere; Movie front + rear, which works with normal
  stereo movies so the rear speaker is never silent; and True
  surround, real separate channels only when the movie itself has
  surround sound (5.1). The separate bass channel is not sent.
- Start makes the combined output the system output and moves what
  is already playing. Stop, or closing the app, puts sound back the
  way it was. Sync clicks help line up Bluetooth lag by ear.
- Click-only install: double-click the installer in the Release
  zip. No terminal.

Honest note: this was built and tested with mocked Bluetooth and
audio routing (34 tests), because the build machine has no Bluetooth
or PipeWire. Real pairing, real routing, two speakers at once, and
the exact delay numbers are unproven until it runs on a real Mint PC.
