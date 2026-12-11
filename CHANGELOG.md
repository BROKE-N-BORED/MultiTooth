# MultiTooth Changelog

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
