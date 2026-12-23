"""Command line: `python3 -m passerby`. Run with --help for usage."""
import argparse
import json
import os
import shlex
import shutil
import signal
import stat
import sys
import time

from . import paths, persona as personas, runtime, session, vpn

TERMS = "https://www.mozilla.org/about/legal/terms/firefox/"
PRIVACY = "https://www.mozilla.org/privacy/firefox/"


def _yes(question):
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _log(message):
    with open(paths.DATA / "passerby.log", "a", encoding="utf-8") as log:
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")


def setup():
    """First run: download Firefox and ask about its terms, once."""
    if not paths.load_state()["firefox"]:
        print("Passerby runs on official Firefox (about 170 MB) and uBlock Origin (about 5 MB).")
        if not _yes("Download both from Mozilla now?"):
            return False
        runtime.update()
    if not paths.load_state()["terms_accepted"]:
        print(f"\nFirefox has terms of use:  {TERMS}\nand a privacy notice:      {PRIVACY}")
        print("If you accept here, Firefox will not ask again in every new session.")
        if _yes("Do you accept Firefox's terms of use?"):
            paths.save_state(terms_accepted=True)
        else:
            print("Not accepted. Firefox itself will ask each time it opens.")
    return True


def _background_update(state):
    """Runs after Firefox has opened. A new version is used from the next launch."""
    if runtime.update_due(state):
        try:
            runtime.update(say=_log)
        except Exception as error:  # offline is fine: try again next launch
            _log(f"Update check failed: {error}")


def open_browser(args):
    if not paths.load_state()["firefox"] and not setup():
        return 1
    state = paths.load_state()
    if args.vpn and args.region:
        print("Use --vpn or --region, not both: the VPN's country sets the region.", file=sys.stderr)
        return 2

    def started(persona, profile):
        kind = f"saved profile {profile.name}" if profile.parent == paths.PROFILES else "throwaway session"
        route = f", through a VPN in {persona['place']}" if persona.get("vpn") else ""
        print(f"{session.READY}{persona['name']} ({kind}{route}). Quit the browser to finish.", flush=True)
        _background_update(state)

    agent = None
    if args.agent:
        from .agent.browser import free_port
        agent = {"marionette": free_port(), "bidi": free_port()}
        print("Agents connected through MCP can control this window. Websites can tell it allows automation.")
    if args.vpn:
        print("Connecting to VPN Gate...", flush=True)
    try:
        return session.run(args.region or state["region"], name=args.profile, vpn=args.vpn,
                           urls=args.urls, agent=agent, started=started,
                           ask=not (args.new or args.profile or args.vpn or args.region or args.urls or agent))
    except (ValueError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def set_region(args):
    paths.save_state(region=args.region)
    print(f"New sessions will use region: {args.region}")


def list_profiles(_args):
    for name, persona in session.saved_profiles().items():
        print(f"{name}: {persona['name']}, {'VPN in ' if persona.get('vpn') else ''}{persona['place']}")
    if not session.saved_profiles():
        print("No saved profiles. Create one with: open --profile NAME")


def forget(args):
    if args.name not in session.saved_profiles():
        print(f"There is no profile named {args.name}.", file=sys.stderr)
        return 2
    folder = paths.PROFILES / args.name
    if session.in_use(folder):
        print("That profile is open. Quit its browser first.", file=sys.stderr)
        return 2
    if _yes(f"Permanently delete {args.name} with its cookies, sign-ins, passwords and bookmarks?"):
        shutil.rmtree(folder)
        print("Deleted.")


def list_countries(_args):
    for code, (name, count) in vpn.countries().items():
        print(f"{code}  {name} ({count} servers)")


def _code_folder():
    """Where other programs should run Passerby from. On macOS that is a copy in the
    data folder, because apps may be kept out of Desktop, Documents and Downloads."""
    if sys.platform != "darwin" or paths.ROOT == paths.CODE:
        return paths.ROOT
    for name in ("passerby", "settings", "ui", "tunnel"):
        shutil.rmtree(paths.CODE / name, ignore_errors=True)
        shutil.copytree(paths.ROOT / name, paths.CODE / name,
                        ignore=shutil.ignore_patterns("__pycache__", "target"))
    shutil.copyfile(paths.ROOT / "__main__.py", paths.CODE / "__main__.py")
    return paths.CODE


def connect(_args):
    """Explain how to add the MCP server to an agent."""
    command = [sys.executable, str(_code_folder()), "mcp"]
    print("For Claude Code, run:\n")
    print("  claude mcp add --scope user passerby -- " + " ".join(shlex.quote(c) for c in command))
    print("\nFor other apps, add this to their MCP settings:\n")
    print(json.dumps({"mcpServers": {"passerby": {"command": command[0], "args": command[1:]}}}, indent=2))
    print("\nAgents get throwaway sessions only. To let them use a saved profile and its\n"
          "sign-ins, add:  --allow-profile NAME")


def serve_agents(args):
    from .agent import server
    if not paths.load_state()["firefox"]:
        print("Run setup first.", file=sys.stderr)
        return 1
    try:
        server.serve(None if args.allow_all_profiles else args.allow_profile)
    except KeyboardInterrupt:
        return 130


def run_script(args):
    """Run a Python script that uses passerby.script."""
    import runpy
    from .agent.browser import ToolError
    script = os.path.abspath(args.script)
    if not os.path.isfile(script):
        print(f"There is no script {args.script}.", file=sys.stderr)
        return 2
    sys.argv = [script, *args.arguments]
    sys.path[:0] = [os.path.dirname(script), str(paths.ROOT)]
    try:
        runpy.run_path(script, run_name="__main__")
    except ToolError as error:
        import traceback
        line = [f.lineno for f in traceback.extract_tb(error.__traceback__) if os.path.abspath(f.filename) == script]
        print(f"Stopped at line {line[-1] if line else '?'}: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def shortcut(_args):
    """Create something to double-click, in the project folder."""
    python = sys.executable
    if sys.platform == "darwin":
        code = _code_folder()
        target = paths.ROOT / "Passerby.app"
        script = target / "Contents/MacOS/Passerby"
        script.parent.mkdir(parents=True, exist_ok=True)
        icon = target / "Contents/Resources/passerby.icns"
        icon.parent.mkdir(exist_ok=True)
        shutil.copyfile(paths.UI / "icon/passerby.icns", icon)
        (target / "Contents/Info.plist").write_text("""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Passerby</string>
<key>CFBundleIdentifier</key><string>local.passerby.launcher</string>
<key>CFBundleExecutable</key><string>Passerby</string>
<key>CFBundleIconFile</key><string>passerby.icns</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSUIElement</key><true/>
</dict></plist>
""", "utf-8")
        script.write_text(f"#!/bin/sh\ncd {shlex.quote(str(code))} && "
                          f"exec {shlex.quote(python)} -m passerby\n", "utf-8")
    elif sys.platform == "win32":
        target = script = paths.ROOT / "Passerby.cmd"
        windowed = os.path.join(os.path.dirname(python), "pythonw.exe")
        script.write_text(f'@cd /d "{paths.ROOT}"\r\n@start "" "{windowed}" -m passerby\r\n', "utf-8")
    else:
        target = script = paths.ROOT / "passerby.desktop"
        script.write_text(f"[Desktop Entry]\nType=Application\nName=Passerby\nPath={paths.ROOT}\n"
                          f'Exec="{python}" -m passerby\nIcon={paths.UI}/icon/passerby.svg\nCategories=Network;WebBrowser;\n', "utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    print(f"Created {target}")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="passerby", description="A browser that is a different ordinary person each time.")
    commands = parser.add_subparsers(dest="command")
    choices = ["auto", *personas.regions()]

    opener = commands.add_parser("open", help="open the browser (default)")
    opener.add_argument("urls", nargs="*")
    opener.add_argument("--profile", "--keep", metavar="NAME",
                        help="use a saved profile: the same person each time, staying signed in")
    opener.add_argument("--new", action="store_true", help="be someone new without asking about saved profiles")
    opener.add_argument("--vpn", metavar="COUNTRY", type=str.lower, choices=choices[1:],
                        help="connect through a VPN Gate volunteer, such as jp")
    opener.add_argument("--region", metavar="COUNTRY", choices=choices, help="region for a new persona, to match your own VPN")
    opener.add_argument("--agent", action="store_true", help="let MCP agents control this window")
    opener.set_defaults(run=open_browser)

    commands.add_parser("setup", help="download Firefox and answer its terms").set_defaults(
        run=lambda _args: 0 if setup() else 1)
    commands.add_parser("update", help="update Firefox and uBlock Origin now").set_defaults(
        run=lambda _args: print("Updated." if runtime.update() else "Already up to date."))
    region = commands.add_parser("region", help="set the default region")
    region.add_argument("region", choices=choices)
    region.set_defaults(run=set_region)
    commands.add_parser("profiles", help="list saved profiles").set_defaults(run=list_profiles)
    commands.add_parser("countries", help="list VPN Gate countries").set_defaults(run=list_countries)
    commands.add_parser("connect", help="show how to connect an AI agent").set_defaults(run=connect)
    agents = commands.add_parser("mcp", help="run the MCP server (started by the agent's app)")
    agents.add_argument("--allow-profile", metavar="NAME", action="append", default=[],
                        help="let agents open this saved profile (repeatable)")
    agents.add_argument("--allow-all-profiles", action="store_true")
    agents.set_defaults(run=serve_agents)
    script = commands.add_parser("run", help="run an automation script (see docs/SCRIPTS.md)")
    script.add_argument("script")
    script.add_argument("arguments", nargs=argparse.REMAINDER, help="passed on to the script")
    script.set_defaults(run=run_script)
    gone = commands.add_parser("forget", help="delete a saved profile")
    gone.add_argument("name")
    gone.set_defaults(run=forget)
    commands.add_parser("shortcut", help="create a double-click launcher").set_defaults(run=shortcut)

    # Being told to stop should clean up like Ctrl+C does.
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
    args = parser.parse_args(argv if argv is not None else (sys.argv[1:] or ["open"]))
    if not args.command:
        parser.error("choose a command")
    return args.run(args) or 0
