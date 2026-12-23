"""Runs Firefox for one persona, then cleans up after it."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import paths, persona as personas, profile as profiles, runtime

READY = "You are "  # printed once the browser is up; control.py waits for it


# Without a file to import, Firefox would add its own promotional bookmarks. (Its
# NoDefaultBookmarks policy is no help: it blocks importing ours as well.)
EMPTY_BOOKMARKS = b"""<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks Menu</H1>
<DL><p>
</DL>
"""


def _alive(pid):
    if sys.platform == "win32":
        # os.kill(pid, 0) would END the process on Windows, so ask the system.
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def in_use(profile):
    """True while the launcher or the Firefox that owns the profile is running."""
    try:
        pids = (profile / "passerby.pids").read_text("utf-8").split()
    except FileNotFoundError:
        return False
    return any(_alive(int(pid)) for pid in pids)


def _delete(folder):
    for _ in range(20):  # helper processes may hold files for a moment
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.25)
    print(f"Could not fully delete {folder}. The next launch will try again.", file=sys.stderr)


def clean_leftovers():
    """Delete sessions left by a crash or power cut. Returns True if none run."""
    idle = True
    for folder in (paths.SESSIONS, paths.PROFILES):
        for profile in folder.iterdir() if folder.exists() else ():
            if in_use(profile):
                idle = False
            elif folder == paths.SESSIONS:
                _delete(profile)
    return idle


def environment(persona):
    env = {**os.environ, "MOZ_CRASHREPORTER_DISABLE": "1"}
    if persona["timezone"]:
        env["TZ"] = persona["timezone"]
    if sys.platform != "win32":
        # A stand-in home keeps Passerby apart from any normal Firefox install.
        (paths.HOME / "Library/Application Support").mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(paths.HOME)
        if sys.platform == "darwin":
            env["CFFIXED_USER_HOME"] = str(paths.HOME)
    return env


def command(version, profile, arguments=()):
    cmd = [str(runtime.firefox_binary(version)), "--profile", str(profile), "--new-instance"]
    if sys.platform == "win32":
        cmd.append("--wait-for-browser")  # firefox.exe otherwise returns at once
    return cmd + list(arguments)


def _save_bookmarks(exported, original):
    """Keep this session's bookmarks without overwriting another session's."""
    if not exported.exists():
        return
    data = exported.read_bytes()
    if data == original:
        return
    current = paths.BOOKMARKS.read_bytes() if paths.BOOKMARKS.exists() else None
    dated = paths.BOOKMARKS.with_name(f"bookmarks-{time.strftime('%Y%m%d-%H%M%S')}.html")
    if current and b"<A HREF" in current and b"<A HREF" not in data:
        dated.write_bytes(current)  # all gone: deleted on purpose, or a failed import
        print(f"This session ended with no bookmarks. The earlier ones are in {dated}")
        paths.BOOKMARKS.write_bytes(data)
        return
    if current != original:  # another session saved while this one was open
        target = dated
        print(f"Bookmarks also changed in another session. Saved separately: {target}")
    else:
        target = paths.BOOKMARKS
        if current is not None:
            paths.BOOKMARKS.with_suffix(".backup.html").write_bytes(current)
    target.write_bytes(data)


def saved_profiles():
    """{name: persona} for every saved profile."""
    if not paths.PROFILES.exists():
        return {}
    return {p.name: json.loads((p / "persona.json").read_text("utf-8"))
            for p in sorted(paths.PROFILES.iterdir()) if (p / "persona.json").exists()}


def name_problem(name):
    """Why a new profile cannot have this name, or None."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
        return "Profile names may use letters, digits, - and _ only."
    if (paths.PROFILES / name).exists():
        return f"There is already a profile named {name}."
    return None


def _claim(name):
    """The folder and persona of a saved profile. The persona is None if it is new."""
    folder = paths.PROFILES / name
    if not folder.exists():
        problem = name_problem(name)
        if problem:
            raise ValueError(problem)
    if in_use(folder):
        raise ValueError(f"The profile {name} is already open.")
    return folder, saved_profiles().get(name)


def ask_to_quit(process):
    """Quit Firefox the way a person would, so that it saves its tabs."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/PID", str(process.pid)], capture_output=True)
    elif sys.platform == "darwin":
        # Same as Quit in the Dock. A plain signal would end it without saving.
        import ctypes
        objc = ctypes.CDLL("/usr/lib/libobjc.dylib")
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        for function in (objc.objc_getClass, objc.sel_registerName):
            function.restype, function.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
        send = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        pointer = ctypes.c_void_p
        app = ctypes.CFUNCTYPE(pointer, pointer, pointer, ctypes.c_int)(send)(
            objc.objc_getClass(b"NSRunningApplication"),
            objc.sel_registerName(b"runningApplicationWithProcessIdentifier:"), process.pid)
        if app:
            ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer)(send)(app, objc.sel_registerName(b"terminate"))
    else:
        process.terminate()


class Change:
    """What the person chose on the start page: go on as `persona`, through `tunnel`.
    `profile` names a saved profile to open instead, or is None to stay in this one."""

    def __init__(self, persona, tunnel, profile=None):
        self.persona, self.tunnel, self.profile = persona, tunnel, profile


def run(region="auto", name=None, vpn=None, urls=(), agent=None, extra=None, arguments=(), started=None, ask=False):
    """Open the browser and wait for it to quit. Returns Firefox's exit code.

    name     a saved profile, created if new; None means Passerby mode (throwaway)
    vpn      VPN Gate country code. A profile remembers its latest one
    agent    {"marionette": port, "bidi": port} lets the MCP server control it
    extra    additional Firefox settings
    started  callback that receives (persona, profile folder) each time Firefox starts
    ask      first show the saved profiles to choose from, if there are any
    """
    persona = tunnel = None
    if name:
        _, persona = _claim(name)
        if persona and vpn and vpn != persona.get("vpn"):
            if agent:  # only the person may move a saved profile
                raise ValueError(f"The profile {name} does not use that country.")
            persona = personas.relocate(persona, vpn=vpn)
    if clean_leftovers():
        runtime.remove_old_versions()
        runtime.refresh_branding()
    persona = persona or personas.create(region, vpn)
    ask = ask and bool(saved_profiles())
    while True:
        result = _session(name, persona, tunnel, region, urls, agent, extra, arguments, started, ask)
        if not isinstance(result, Change):
            return result
        name, persona, tunnel, urls, ask = result.profile, result.persona, result.tunnel, (), False


def _session(name, persona, tunnel, region, urls, agent, extra, arguments, started, ask):
    """One profile folder from start to finish. Firefox restarts inside it when the
    country changes. Returns an exit code, or the Change to another profile."""
    from .control import Control  # these two import this module
    from .vpn import Tunnel

    state = paths.load_state()
    runtime.write_policies(state["firefox"], state["terms_accepted"])
    control = process = None
    bookmarks = original = None
    try:
        # Connect first: a session that needs the VPN must never start without it.
        if persona.get("vpn") and not tunnel:
            tunnel = Tunnel(persona["vpn"]).start()
        if name:
            profile, _ = _claim(name)
            profile.mkdir(parents=True, exist_ok=True)
        else:
            paths.SESSIONS.mkdir(parents=True, exist_ok=True)
            profile = Path(tempfile.mkdtemp(dir=paths.SESSIONS))
        # Claim the folder, so a parallel launch does not take it for a leftover.
        pids = profile / "passerby.pids"
        pids.write_text(str(os.getpid()), "utf-8")

        # Saved profiles keep their own bookmarks. Passerby sessions share a file,
        # except an agent's: those start empty and leave the person's alone.
        if not name:
            bookmarks = profile / "bookmarks.html"
            if paths.BOOKMARKS.exists() and not agent:
                original = paths.BOOKMARKS.read_bytes()
            bookmarks.write_bytes(original or EMPTY_BOOKMARKS)

        settings, options = dict(extra or {}), list(arguments)
        if agent:
            settings.update({
                "marionette.port": agent["marionette"],
                "remote.prefs.recommended": False,  # keep our settings, not a test browser's
                "dom.file.createInChild": True,     # needed for file uploads
            })
            options += ["--marionette", "--remote-debugging-port", str(agent["bidi"])]
            (profile / "agent.json").write_text(json.dumps(agent), "utf-8")
        else:  # an agent must not reach the page that opens other profiles
            control = Control(persona, name, tunnel, region, ask)

        restart = False
        while True:
            env = environment(persona)
            if agent:
                env["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"  # for the visible cursor and screenshots
                # Keep working while other windows cover this one. Otherwise macOS has Firefox
                # treat the page as hidden, and scrolling stops.
                env.setdefault("MOZ_WINDOW_OCCLUSION", "0")
            profiles.write(profile, persona, bookmarks, control.url if control else "about:blank",
                           bool(name), tunnel and tunnel.port, settings, restart)
            process = subprocess.Popen(
                command(state["firefox"], profile, [*options, *([] if restart else urls)]), env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            pids.write_text(f"{os.getpid()} {process.pid}", "utf-8")
            if control:
                control.running(process, persona, tunnel)
            if started:
                started(persona, profile)
            code = process.wait()
            change = control and control.take_change()
            if not change:
                return code
            if tunnel:
                tunnel.stop()
            tunnel = None
            if change.profile:
                return change
            persona, tunnel, restart = change.persona, change.tunnel, True
    finally:
        if process and process.poll() is None:  # Ctrl+C or an error: leave nothing running
            process.terminate()
            process.wait()
        if control:
            control.close()
        if tunnel:
            tunnel.stop()
        if process or bookmarks:
            _finish(profile, name or (control and control.save_as), bool(name),
                    None if agent else bookmarks, original)


def _finish(profile, name, was_saved, bookmarks, original):
    for leftover in ("passerby.pids", "agent.json"):
        if name or was_saved:
            (profile / leftover).unlink(missing_ok=True)
    if was_saved:
        return
    if bookmarks:
        _save_bookmarks(bookmarks, original)
    if name and not (paths.PROFILES / name).exists():
        paths.PROFILES.mkdir(parents=True, exist_ok=True)
        profile.rename(paths.PROFILES / name)
    elif name:  # the name was taken meanwhile: keep it under another
        profile.rename(paths.PROFILES / f"{name}-{int(time.time())}")
    else:
        _delete(profile)
