"""Click-only installer for MultiTooth.

Checks what the computer already has, asks for the password in the
normal system window only if system pieces are missing, installs the
app for this user, and says plainly whether it worked.

v1.0.1 self-heal: on a stock Mint, `python3 -m venv --help` succeeds
even when ensurepip (the python3.<minor>-venv package) is missing, so
v1.0 made an app folder with no pip in it and then blamed the
internet. This installer checks the real condition, installs the
missing system piece with one password window, and removes and
recreates a broken app folder, so running it again always has a
clean chance to succeed. Same proven pattern as the SKULLPT
installer: one pkexec call, apt-get update first, the venv package
name computed from the system Python, never hardcoded.
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PREFIX = os.path.expanduser("~/.local/share/multitooth")
SKIP = os.environ.get("MULTITOOTH_SKIP_DEPS") == "1"
VERSION = "1.0.1"
# The app imports only QtCore, QtGui and QtWidgets, so Essentials is
# the whole toolkit it needs, at a third of the download.
TOOLKIT = "PySide6-Essentials"


def say(text, error=False):
    print(text, flush=True)
    if shutil.which("zenity"):
        subprocess.run(["zenity", "--error" if error else "--info",
                        "--title=MultiTooth", "--width=420",
                        "--text=" + text])
        return
    try:
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk(); root.withdraw()
        (messagebox.showerror if error else messagebox.showinfo)(
            "MultiTooth", text)
        root.destroy()
    except Exception:
        log = os.path.expanduser("~/multitooth-install.txt")
        with open(log, "w") as f:
            f.write(text + "\n")
        subprocess.run(["xdg-open", log])


def run(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as e:
        return 1, str(e)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def venv_package(minor=None):
    """The system package that carries ensurepip for this Python."""
    if minor is None:
        minor = sys.version_info.minor
    return "python3.%d-venv" % minor


def ensurepip_ok(runner=None):
    """The real test, not `venv --help`: --help works on Mint even
    when ensurepip is missing, which is exactly how v1.0 was fooled."""
    runner = runner or run
    rc, _ = runner([sys.executable, "-m", "ensurepip", "--version"])
    return rc == 0


def venv_has_pip(python, runner=None):
    runner = runner or run
    if not os.path.exists(python):
        return False
    rc, _ = runner([python, "-m", "pip", "--version"])
    return rc == 0


def apt_install_via_pkexec(packages, runner=None):
    """One password window for every missing system piece.

    If the computed venv package name does not exist on this system,
    the same call falls back to the plain python3-venv name, so the
    password is still asked for only once."""
    runner = runner or run
    cmd = ("apt-get update && DEBIAN_FRONTEND=noninteractive "
           "apt-get install -y " + " ".join(packages))
    pkg = venv_package()
    if pkg in packages:
        alt = ["python3-venv" if p == pkg else p for p in packages]
        cmd += (" || DEBIAN_FRONTEND=noninteractive "
                "apt-get install -y " + " ".join(alt))
    return runner(["pkexec", "sh", "-c", cmd])


def install_system_pieces(packages, runner=None, say_fn=None):
    """Returns None on success, or a plain error message."""
    say_fn = say_fn or say
    if not shutil.which("pkexec"):
        return ("Some free system pieces are missing (%s) and this "
                "computer has no password window to install them "
                "with. Install them in Software Manager, then run "
                "this installer again." % ", ".join(packages))
    say_fn("MultiTooth needs a few free system pieces: %s. "
           "The computer will ask for your password next."
           % ", ".join(packages))
    rc, out = apt_install_via_pkexec(packages, runner=runner)
    if rc != 0:
        return ("The free system pieces did not install, so "
                "MultiTooth was not installed. Run this installer "
                "again and allow it when asked.\n\n" + out[-800:])
    return None


def _create_venv(venv, runner=None):
    """Remove whatever is there and make a fresh folder with pip."""
    runner = runner or run
    if os.path.isdir(venv):
        shutil.rmtree(venv)
    rc, out = runner([sys.executable, "-m", "venv", venv])
    python = os.path.join(venv, "bin", "python")
    return rc, out, venv_has_pip(python, runner=runner)


def ensure_venv(venv, system_missing=(), skip=False, runner=None,
                say_fn=None):
    """End with a venv that really has pip, healing if needed.

    A folder left by a failed run (python but no pip) is removed and
    recreated, never trusted. Returns None on success, or a plain
    error message that names the actual problem."""
    runner = runner or run
    python = os.path.join(venv, "bin", "python")
    missing = list(system_missing)
    healed = False
    if not skip:
        if not venv_has_pip(python, runner=runner) \
                and not ensurepip_ok(runner=runner):
            missing.append(venv_package())
            healed = True
        if missing:
            err = install_system_pieces(missing, runner=runner,
                                        say_fn=say_fn)
            if err:
                return err
    if venv_has_pip(python, runner=runner):
        return None
    rc, out, has_pip = _create_venv(venv, runner=runner)
    if has_pip:
        return None
    if not skip and not healed:
        # ensurepip looked present but the folder still came out
        # without pip. Heal once and retry, the proven way.
        err = install_system_pieces([venv_package()], runner=runner,
                                    say_fn=say_fn)
        if err:
            return err
        rc, out, has_pip = _create_venv(venv, runner=runner)
        if has_pip:
            return None
    return ("This computer is still missing the free system piece "
            "that sets up the app folder (%s), so MultiTooth was "
            "not installed. This is not an internet problem. Run "
            "this installer again and allow it when asked.\n\n%s"
            % (venv_package(), out[-800:]))


def main():
    missing = []
    if not shutil.which("pactl") or not shutil.which("paplay"):
        missing.append("pulseaudio-utils")
    if not shutil.which("bluetoothctl"):
        missing.append("bluez")

    os.makedirs(PREFIX, exist_ok=True)
    venv = os.path.join(PREFIX, "venv")
    python = os.path.join(venv, "bin", "python")
    err = ensure_venv(venv, missing, skip=SKIP)
    if err:
        say(err, error=True)
        return 1
    if not SKIP:
        rc, out = run([python, "-m", "pip", "install", "--quiet",
                       TOOLKIT])
        if rc != 0:
            say("The app folder is set up, but the window toolkit "
                "did not download. Check the internet connection "
                "and run this installer again. It cleans up after "
                "itself, so a failed run never gets in the way.\n\n"
                + out[-800:], error=True)
            return 1

    app_dir = os.path.join(PREFIX, "app")
    if os.path.isdir(app_dir):
        shutil.rmtree(app_dir)
    shutil.copytree(os.path.join(HERE, "multitooth"),
                    os.path.join(app_dir, "multitooth"))
    # Icon is non-fatal: the Release zip carries it, a text-only repo
    # copy may not. A missing picture must never block the install.
    icon_src = os.path.join(HERE, "icon.png")
    if os.path.exists(icon_src):
        shutil.copy(icon_src, os.path.join(app_dir, "icon.png"))

    if not SKIP:
        rc, out = run([python, "-c", "import PySide6.QtWidgets"])
        if rc != 0:
            say("The app files are in place, but the window toolkit will "
                "not start on this computer yet. The exact error:\n\n"
                + out[-800:], error=True)
            return 1

    icon = os.path.join(app_dir, "icon.png")
    if not os.path.exists(icon):
        icon = "audio-speakers"
    entry = ("[Desktop Entry]\nType=Application\nName=MultiTooth\n"
             "Comment=Play sound through more than one speaker\n"
             "Exec=%s %s\nIcon=%s\nTerminal=false\n"
             "Categories=AudioVideo;Audio;\nStartupWMClass=MultiTooth\n"
             % (python, os.path.join(app_dir, "multitooth", "app.py"),
                icon))
    places = [os.path.expanduser("~/.local/share/applications"),
              os.path.expanduser("~/Desktop")]
    for place in places:
        try:
            os.makedirs(place, exist_ok=True)
            path = os.path.join(place, "multitooth.desktop")
            with open(path, "w") as f:
                f.write(entry)
            os.chmod(path, 0o755)
        except OSError:
            pass
    say("MultiTooth is installed.\n\nOpen it from the app menu "
        "or the icon on your desktop.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
