#!/usr/bin/env python3
"""Stand-in for `ssh` in tests: drops ssh options and runs the gateway locally,
exactly like sshd would with `command="… ghost remote --host <h>"` in authorized_keys.

Env: FAKE_GHOST_BIN (bus-host ghost), FAKE_HOST (worker host),
     FAKE_SSH_FAIL_FILE (optional: file holding N → fail the next N calls with 255).
"""
import os
import sys

fail = os.environ.get("FAKE_SSH_FAIL_FILE")
if fail and os.path.exists(fail):
    n = int(open(fail).read().strip() or 0)
    if n > 0:
        open(fail, "w").write(str(n - 1))
        print("ssh: connect to host bus port 22: Network is unreachable", file=sys.stderr)
        sys.exit(255)

args, rest, i = sys.argv[1:], [], 0
while i < len(args):
    a = args[i]
    if a in ("-i", "-o", "-p", "-l", "-F"):
        i += 2
        continue
    if a.startswith("-"):
        i += 1
        continue
    rest.append(a)
    i += 1
env = dict(os.environ, SSH_ORIGINAL_COMMAND=" ".join(rest[1:]))
os.execve(sys.executable, [sys.executable, os.environ["FAKE_GHOST_BIN"], "remote", "--host", os.environ["FAKE_HOST"]], env)
