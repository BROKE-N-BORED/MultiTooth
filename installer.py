"""Click-only installer for MultiTooth.

Checks what the computer already has, asks for the password in the
normal system window only if system pieces are missing, installs the
app for this user, and says plainly whether it worked.
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PREFIX = os.path.expanduser("~/.local/share/multitooth")
SKIP = os.environ.get("MULTITOOTH_SKIP_DEPS") == "1"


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
    p = subprocess.run(cmd, capture_output=True, text=True)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main():
    missing = []
    if not shutil.which("pactl") or not shutil.which("paplay"):
        missing.append("pulseaudio-utils")
    if not shutil.which("bluetoothctl"):
        missing.append("bluez")
    rc, _ = run([sys.executable, "-m", "venv", "--help"])
    if rc != 0:
        missing += ["python3-venv", "python3-pip"]
    if missing and not SKIP:
        if not shutil.which("pkexec"):
            say("Some system pieces are missing (%s) and this computer "
                "has no password window to install them with. Install "
                "them in Software Manager, then run this installer again."
                % ", ".join(missing), error=True)
            return 1
        say("MultiTooth needs a few free system pieces: %s. "
            "The computer will ask for your password next."
            % ", ".join(missing))
        rc, out = run(["pkexec", "apt-get", "install", "-y"] + missing)
        if rc != 0:
            say("The system pieces did not install, so "
                "MultiTooth was not installed.\n\n" + out[-800:], error=True)
            return 1

    os.makedirs(PREFIX, exist_ok=True)
    venv = os.path.join(PREFIX, "venv")
    python = os.path.join(venv, "bin", "python")
    if not os.path.exists(python):
        rc, out = run([sys.executable, "-m", "venv", venv])
        if rc != 0:
            say("Could not set up the app folder.\n\n" + out[-800:], error=True)
            return 1
    if not SKIP:
        rc, out = run([python, "-m", "pip", "install", "--quiet", "PySide6"])
        if rc != 0:
            say("Could not download the window toolkit. Check the "
                "internet connection and run this installer again. "
                "Nothing half-installed will get in the way.\n\n"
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
