#!/usr/bin/env python3
"""Ghost Bus worker setup (cross-platform part of the join scripts).

Run from an unpacked join bundle (it reads ./join.json):
  python ghost-setup.py [--no-runner] [--no-llm] [--no-wait] [--no-autostart] [--home DIR]

Steps: install client + runner into ~/.ghost, write config + pinned bus host key, create an SSH key,
print it for approval on the bus host, verify the connection, write runner.json, register autostart.
Re-running is safe: existing keys and runner.json are kept.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"


def say(msg=""):
    print(msg, flush=True)


def write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:     # no BOM, LF: ssh + json friendly
        f.write(text)


def ollama_models(endpoint="http://127.0.0.1:11434"):
    try:
        with urllib.request.urlopen(endpoint + "/api/tags", timeout=3) as r:
            return [m["name"] for m in json.load(r).get("models", []) if m.get("name")]
    except Exception:
        return []


def add_to_user_path_windows(d: Path):
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
        try:
            cur, typ = winreg.QueryValueEx(k, "Path")
        except FileNotFoundError:
            cur, typ = "", winreg.REG_EXPAND_SZ
        parts = [p for p in cur.split(";") if p]
        if any(os.path.normcase(os.path.expandvars(p)) == os.path.normcase(str(d)) for p in parts):
            return False
        winreg.SetValueEx(k, "Path", 0, typ, ";".join(parts + [str(d)]))
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    return True


def start_detached(argv):
    flags = 0x00000008 | 0x00000200 | 0x08000000 if IS_WIN else 0   # DETACHED | NEW_GROUP | NO_WINDOW
    kw = {"creationflags": flags} if IS_WIN else {"start_new_session": True}
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)


def set_run_key_windows(name: str, command: str):
    """Per-user autostart without admin rights, time limits or battery rules (unlike schtasks /SC ONLOGON)."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                        winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, command)


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")      # cp1252 consoles / redirected output
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--home", default=os.environ.get("GHOST_HOME", str(Path.home() / ".ghost")))
    ap.add_argument("--no-runner", action="store_true", help="do not set up the <host>-run command runner")
    ap.add_argument("--no-llm", action="store_true", help="do not set up the <host>-llm local-LLM worker")
    ap.add_argument("--no-wait", action="store_true", help="do not wait for key approval / skip the connection test")
    ap.add_argument("--no-autostart", action="store_true", help="do not register runners for autostart")
    a = ap.parse_args()

    join = json.loads((HERE / "join.json").read_text(encoding="utf-8-sig"))
    host = join["host"]
    home = Path(a.home).expanduser()
    bindir = home / "bin"
    for d in (home, bindir, home / "work", home / "logs", home / "profiles"):
        d.mkdir(parents=True, exist_ok=True)
    if not IS_WIN:
        os.chmod(home, 0o700)
    say(f"== Ghost Bus join: this machine becomes worker host '{host}' (bus {join['bus_user']}@{join['bus_host']})")

    # 1) client + runner
    for name in ("ghost-client", "ghost-runner"):
        shutil.copyfile(HERE / name, bindir / name)
        if not IS_WIN:
            os.chmod(bindir / name, 0o755)
    py = sys.executable
    if IS_WIN:
        write_text(bindir / "ghost.cmd", f'@"{py}" "%~dp0ghost-client" %*\r\n')
        # Git Bash (used by Claude Code on Windows) ignores PATHEXT: give it an extensionless shim too
        write_text(bindir / "ghost", f'#!/bin/sh\nexec "{Path(py).as_posix()}" "$(dirname "$0")/ghost-client" "$@"\n')
        if add_to_user_path_windows(bindir):
            say(f"   added {bindir} to your user PATH (open a new terminal to use `ghost`)")
    else:
        write_text(bindir / "ghost", f'#!/bin/sh\nexec "{py}" "{bindir / "ghost-client"}" "$@"\n')
        os.chmod(bindir / "ghost", 0o755)
        local_bin = Path.home() / ".local" / "bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        link = local_bin / "ghost"
        if link.is_symlink() or not link.exists():
            if link.is_symlink():
                link.unlink()
            link.symlink_to(bindir / "ghost")
        if str(local_bin) not in os.environ.get("PATH", "").split(os.pathsep):
            say(f"   note: add {local_bin} to PATH to use `ghost` directly")
    say(f"1) client installed in {bindir}")

    # 2) config + pinned host key
    cfg = {"host": host, "bus_host": join["bus_host"], "bus_user": join["bus_user"], "port": join.get("port", 22),
           "key": str(home / "id_ed25519"), "known_hosts": str(home / "known_hosts")}
    write_text(home / "config.json", json.dumps(cfg, indent=2) + "\n")
    kh = join.get("known_hosts") or []
    write_text(home / "known_hosts", "\n".join(kh) + ("\n" if kh else ""))
    say("2) config written; bus host key " + ("pinned" if kh else "NOT pinned (first connection will be trusted)"))

    # 3) SSH key
    key = home / "id_ed25519"
    if not key.exists():
        kg = shutil.which("ssh-keygen") or sys.exit("ssh-keygen not found: install the OpenSSH client first")
        subprocess.run([kg, "-q", "-t", "ed25519", "-N", "", "-C", f"ghost-worker-{host}", "-f", str(key)], check=True)
    pub = Path(str(key) + ".pub").read_text().strip()
    say("3) SSH key ready. Approve it ON THE BUS HOST with:")
    say("")
    say(f'   ghost worker key {host} "{pub}" --apply')
    say("")

    # 4) connection test
    client = [py, str(bindir / "ghost-client")]
    env = dict(os.environ, GHOST_CLIENT_CONFIG=str(home / "config.json"))
    if not a.no_wait:
        for attempt in range(1, 4):
            try:
                input("   Press Enter once the key is approved (Ctrl-C to finish later)... ")
            except EOFError:
                pass
            r = subprocess.run(client + ["doctor"], env=env)
            if r.returncode == 0:
                say("4) connection to the bus verified")
                break
            say(f"   connection test failed (attempt {attempt}/3); check the key approval and the network")
        else:
            say("4) not connected yet: run `ghost doctor` later, after approving the key")

    # 5) runner config
    models = [] if a.no_llm else ollama_models()
    rj = home / "runner.json"
    if not rj.exists():
        ex = json.loads((HERE / "runner.example.json").read_text(encoding="utf-8-sig"))
        ex.pop("_comment", None)
        ex["work_dir"] = str(home / "work")
        ex["ghost"] = client
        ex["git"] = client + ["git"]
        ex["repo_urls"] = {r["name"]: r["url"] for r in join.get("repos", [])}
        ex.pop("repo_url", None)
        if models:
            ex["llm"]["default_model"] = models[0]
        for p in ex["profiles"].values():
            p.pop("_comment", None)
            if "repos" in p:
                p["repos"] = [r for r in p["repos"] if r in ex["repo_urls"]] or list(ex["repo_urls"])
        write_text(rj, json.dumps(ex, indent=2) + "\n")
        say(f"5) runner profiles written to {rj} (edit them: only these can ever run here)")
    else:
        say(f"5) keeping existing {rj}")

    # 6) autostart
    roles = []
    creators = join.get("creators", [])
    if not a.no_runner and "run" in creators:
        roles.append(f"{host}-run")
    if not a.no_llm and "llm" in creators:
        if models:
            roles.append(f"{host}-llm")
        else:
            say("   no local LLM detected (Ollama on 127.0.0.1:11434); skipping the -llm worker. Install Ollama + pull a model, then re-run.")
    if roles and not a.no_autostart:
        if IS_WIN:
            pyw = Path(py).with_name("pythonw.exe")
            exe = str(pyw if pyw.exists() else py)
            ok = []
            for me in roles:
                argv = [exe, str(bindir / "ghost-runner"), "--me", me, "--log", str(home / "logs" / (me + ".log"))]
                try:
                    set_run_key_windows(f"GhostBus {me}", subprocess.list2cmdline(argv))
                    start_detached(argv)
                    ok.append(me)
                except OSError as e:
                    say(f"   could not register {me}: {e}")
            if ok:
                say("6) runners started and set to autostart at logon: " + ", ".join(ok)
                    + "  (HKCU\\...\\Run 'GhostBus ...'; logs in " + str(home / "logs") + ")")
        else:
            unit = Path.home() / ".config" / "systemd" / "user" / "ghost-runner@.service"
            write_text(unit, "[Unit]\nDescription=Ghost Bus runner %i\nAfter=network-online.target\n\n[Service]\n"
                             f"ExecStart=\"{py}\" \"{bindir / 'ghost-runner'}\" --me %i --log \"{home / 'logs'}/%i.log\"\n"
                             "Restart=always\nRestartSec=10\n\n[Install]\nWantedBy=default.target\n")
            if shutil.which("systemctl"):
                subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
                for me in roles:
                    subprocess.run(["systemctl", "--user", "enable", "--now", f"ghost-runner@{me}"], check=False)
                say("6) runners enabled as systemd user services: " + ", ".join(roles)
                    + "  (for start at boot without login: `loginctl enable-linger $USER`)")
            else:
                say(f"6) wrote {unit}; no systemctl found, start runners manually")
    elif roles:
        say("6) autostart skipped; start manually: " + "; ".join(f"ghost-runner --me {m}" for m in roles))

    say("")
    say("Done. Next:")
    say("  · on the bus host: `ghost status` and `ghost nodes` should list this host")
    say(f"  · AI sessions here: start Claude Code / agy and tell them: You are {host}-claude (or {host}-agy).")
    say(f"    Run `ghost brief {host}-claude` once, then keep `ghost wait {host}-claude` armed as a background task.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
