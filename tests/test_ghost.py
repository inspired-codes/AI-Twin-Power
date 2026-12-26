#!/usr/bin/env python3
"""Ghost Bus v2 test suite. Run: python3 -m unittest discover -s tests -v

Every test uses its own temporary bus (GHOST_DIR); the live bus is never touched.
Remote hosts are simulated with tests/fake_ssh.py, which runs the real SSH gateway
(`ghost remote --host <h>`) the same way sshd's forced command would.
"""
import http.server
import io
import json
import os
import pwd
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GHOST = ROOT / "bin" / "ghost"
CLIENT = ROOT / "clients" / "ghost-client"
RUNNER = ROOT / "clients" / "ghost-runner"
FAKE_SSH = ROOT / "tests" / "fake_ssh.py"
PY = sys.executable
PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHk1c2VjcmV0a2V5Zm9ydGVzdGluZ29ubHkxMjM0NTY3 user@winbox"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ghost-test-"))
        self.gh = self.tmp / ".ghosts"
        self.repos = self.tmp / "repos"
        self.repos.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GHOST_")}
        self.env.update(GHOST_DIR=str(self.gh), GHOST_SETTLE="0.2", GHOST_POLL="0.05", GHOST_PROJECT="proj",
                        GHOST_AUTHORIZED_KEYS=str(self.tmp / "authorized_keys"))
        self.procs = []
        self.g("init", code=0)
        self.config(repos_root=str(self.repos))

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
                p.wait()
            for s in (p.stdout, p.stderr):
                if s:
                    s.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers
    def config(self, **kw):
        f = self.gh / "config.json"
        cfg = json.loads(f.read_text()) if f.exists() else {}
        cfg.update(kw)
        f.write_text(json.dumps(cfg))

    def run_(self, argv, env, code=None, input=None, timeout=90):
        p = subprocess.run([str(a) for a in argv], env=env, capture_output=True, text=True, input=input, timeout=timeout)
        if code is not None:
            self.assertEqual(p.returncode, code, f"{argv[1:]} → rc {p.returncode}\nOUT:{p.stdout}\nERR:{p.stderr}")
        return p

    def g(self, *args, code=None, env=None, input=None):
        return self.run_([PY, GHOST, *args], env or self.env, code, input)

    def bg(self, *args, env=None):
        p = subprocess.Popen([PY, str(GHOST), *map(str, args)], env=env or self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(p)
        return p

    def events(self):
        out = []
        for f in sorted((self.gh / "archive").glob("*.jsonl")) + [self.gh / "bus.jsonl"]:
            for ln in f.read_text().splitlines():
                try:
                    out.append(json.loads(ln))
                except ValueError:
                    pass
        return out

    def last(self):
        return self.events()[-1]

    def append_raw(self, ev):
        """Write a crafted (e.g. backdated) event straight into the bus."""
        seq = max([e["seq"] for e in self.events()] + [0]) + 1
        ev = dict({"seq": seq, "v": 2, "project": "proj", "text": "x"}, **ev)
        with open(self.gh / "bus.jsonl", "a") as f:
            f.write(json.dumps(ev) + "\n")
        (self.gh / "seq").write_text(f"{seq}\n")
        return seq

    @staticmethod
    def ts(ago_s):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago_s))

    def tasks(self):
        return {t["seq"]: t for t in json.loads(self.g("tasks", "--all", "--json", code=0).stdout)}

    # remote helpers
    def setup_remote(self, host="winbox", repos=(), creators="run,llm,claude,agy"):
        args = ["worker", "add", host, "--bus-host", "bus.local", "--creators", creators, "--out", self.tmp / "bundle.zip"]
        if repos:
            args += ["--repos", ",".join(repos)]
        self.g(*args, code=0)
        cdir = self.tmp / f"client-{host}"
        cdir.mkdir(exist_ok=True)
        (cdir / "id_ed25519").write_text("dummy")
        (cdir / "config.json").write_text(json.dumps({"host": host, "bus_host": "bus.local", "bus_user": "human",
                                                      "port": 22, "key": str(cdir / "id_ed25519"),
                                                      "known_hosts": str(cdir / "known_hosts")}))
        self.cenv = dict(self.env, GHOST_CLIENT_CONFIG=str(cdir / "config.json"), GHOST_SSH=f"{PY} {FAKE_SSH}",
                         FAKE_GHOST_BIN=str(GHOST), FAKE_HOST=host)
        for k in ("GHOST_PROJECT",):
            self.cenv.pop(k, None)
        return self.cenv

    def c(self, *args, code=None, input=None, env=None):
        return self.run_([PY, CLIENT, *args], env or self.cenv, code, input)

    def gateway(self, argv_json: bytes, host="winbox", orig="ghost-rpc", code=None):
        env = dict(self.env, SSH_ORIGINAL_COMMAND=orig)
        env.pop("GHOST_PROJECT")
        p = subprocess.run([PY, str(GHOST), "remote", "--host", host], env=env, input=argv_json, capture_output=True, timeout=30)
        if code is not None:
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p


# ───────────────────────────── core bus ─────────────────────────────

class CoreTests(Base):
    def test_send_wait_compact_ack_resume(self):
        self.g("wait", "claude", "--timeout", "0.3", code=3)                 # initialises cursor
        self.g("send", "agy", "claude", "question", "Page or modal?", "--body", "A\nB\nC\nD\nE", code=0)
        p = self.g("wait", "claude", "--timeout", "5", code=0)
        self.assertIn("agy→me question: Page or modal?", p.stdout)
        self.assertIn("… +2 lines (ghost show", p.stdout)
        self.assertNotIn("====", p.stdout)
        self.assertIn("Page or modal?", self.g("resume", "claude", code=0).stdout)
        self.g("wait", "claude", "--timeout", "0.3", code=3)                 # acks the batch
        self.assertIn("nothing pending", self.g("resume", "claude", code=0).stdout)

    def test_first_wait_gets_recent_addressed_events(self):
        self.g("task", "proj-agy", "winbox", "test", "queued before worker existed", code=0)
        p = self.g("wait", "winbox-run", "--timeout", "3", code=0)
        self.assertIn("queued before worker existed", p.stdout)

    def test_backlog_delivered_after_working(self):
        self.g("wait", "claude", "--timeout", "0.3", code=3)
        for i in range(3):
            self.g("send", "agy", "claude", "message", f"m{i}", code=0)
        p = self.g("wait", "claude", "--timeout", "3", code=0)
        self.assertIn("3 event(s)", p.stdout)

    def test_filters_self_log_and_other_scopes(self):
        self.g("wait", "claude", "--timeout", "0.3", code=3)
        self.g("send", "claude", "all", "message", "from me", code=0)
        self.g("send", "agy", "log", "message", "silent", code=0)
        self.g("send", "other-agy", "other-claude", "message", "not mine", code=0)
        self.g("send", "other-agy", "*-claude", "message", "creator multicast", code=0)
        p = self.g("wait", "claude", "--timeout", "3", code=0)
        self.assertIn("creator multicast", p.stdout)
        for s in ("from me", "silent", "not mine"):
            self.assertNotIn(s, p.stdout)

    def test_json_mode(self):
        self.g("wait", "claude", "--timeout", "0.3", code=3)
        self.g("send", "agy", "claude", "spark", "idea", "--re", "1", code=0)
        p = self.g("wait", "claude", "--json", "--timeout", "3", code=0)
        meta, ev = [json.loads(x) for x in p.stdout.strip().splitlines()[:2]]
        self.assertEqual((meta["ghost"], meta["upto"]), ("batch", ev["seq"]))
        self.assertEqual((ev["type"], ev["re"], ev["v"]), ("spark", 1, 2))

    def test_concurrent_sends_unique_contiguous_seq(self):
        procs = [subprocess.Popen([PY, str(GHOST), "send", f"s{i}-agy", "log", "message", f"n{i}"], env=self.env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) for i in range(40)]
        for p in procs:
            self.assertEqual(p.wait(), 0, p.stderr.read())
            p.stderr.close()
        seqs = [e["seq"] for e in self.events()]
        self.assertEqual(sorted(seqs), list(range(1, 41)))

    def test_corrupt_and_partial_lines_tolerated(self):
        self.g("send", "agy", "claude", "message", "one", code=0)
        with open(self.gh / "bus.jsonl", "a") as f:
            f.write('{"seq": 99, "broken')                                     # partial write, no newline
        (self.gh / "seq").unlink()                                             # lost counter too
        self.g("send", "agy", "claude", "message", "two", code=0)
        evs = self.events()
        self.assertEqual([e["seq"] for e in evs], [1, 2])
        d = self.g("doctor").stdout
        self.assertIn("1 unreadable line", d)

    def test_secret_guard_ctrl_strip_limits(self):
        self.g("send", "agy", "claude", "message", "db password=hunter2secret", code=2)
        self.g("send", "agy", "claude", "message", "-----BEGIN OPENSSH PRIVATE KEY----- x", code=2)
        self.g("send", "agy", "claude", "message", "x" * 501, code=2)
        self.g("send", "agy", "claude", "message", "\x1b[31mred\x1b[0m\x07 text", code=0)
        self.assertEqual(self.last()["text"], "red text")
        self.g("send", "agy", "claude", "message", "token budget: 400 tokens", code=0)

    def test_commit_multicast_becomes_silent(self):
        self.g("send", "agy", "proj-*", "commit", "abc123 feat: x", "--ref", "abc123", code=0)
        self.assertEqual(self.last()["to"], "log")

    def test_rotation_keeps_seq_and_lookup(self):
        self.config(rotate_bytes=1500, rotate_keep=5)
        for i in range(30):
            self.g("send", "agy", "log", "message", f"event number {i}", code=0)
        self.assertTrue(list((self.gh / "archive").glob("bus-*.jsonl")))
        self.assertLessEqual(len((self.gh / "bus.jsonl").read_text().splitlines()), 10)
        self.assertEqual(sorted(e["seq"] for e in self.events()), list(range(1, 31)))
        self.assertIn("event number 0", self.g("show", "1", code=0).stdout)
        self.g("send", "agy", "log", "message", "after", code=0)
        self.assertEqual(self.last()["seq"], 31)

    def test_thread(self):
        self.g("send", "agy", "claude", "request", "root", code=0)
        self.g("send", "claude", "agy", "question", "q", "--re", "1", code=0)
        self.g("send", "agy", "claude", "answer", "a", "--re", "2", code=0)
        self.g("send", "agy", "claude", "message", "unrelated", code=0)
        out = self.g("thread", "3", code=0).stdout
        self.assertIn("root", out)
        self.assertIn("a", out)
        self.assertNotIn("unrelated", out)


class WaiterResilienceTests(Base):
    def test_newest_waiter_wins(self):
        a = self.bg("wait", "claude")
        time.sleep(0.8)
        b = self.bg("wait", "claude")
        self.assertEqual(a.wait(timeout=5), 4)
        time.sleep(0.5)
        self.g("send", "agy", "claude", "message", "for b", code=0)
        out, _ = b.communicate(timeout=10)
        self.assertEqual(b.returncode, 0)
        self.assertIn("for b", out)

    def test_waiter_exits_when_parent_dies(self):
        sh = subprocess.Popen(["bash", "-c", f'"{PY}" "{GHOST}" wait claude & echo $!; wait'], env=self.env,
                              stdout=subprocess.PIPE, text=True)
        self.procs.append(sh)
        pid = int(sh.stdout.readline())
        time.sleep(0.8)
        sh.kill()
        sh.wait()
        sh.stdout.close()
        for _ in range(60):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            if Path(f"/proc/{pid}/stat").read_text().split()[2] == "Z":
                break
            time.sleep(0.1)
        else:
            self.fail("waiter survived its parent")

    def test_redelivery_after_session_change(self):
        s1 = subprocess.Popen(["sleep", "60"])
        s2 = subprocess.Popen(["sleep", "60"])
        self.procs += [s1, s2]
        e1 = dict(self.env, GHOST_AGENT_PID=str(s1.pid))
        e2 = dict(self.env, GHOST_AGENT_PID=str(s2.pid))
        self.g("wait", "claude", "--timeout", "0.3", env=e1, code=3)
        self.g("send", "agy", "claude", "request", "do X", code=0)
        self.g("wait", "claude", "--timeout", "3", env=e1, code=0)            # session 1 got it, then died
        p = self.g("wait", "claude", "--timeout", "3", env=e2, code=0)        # session 2 must see it again
        self.assertIn("redelivered", p.stdout)
        self.assertIn("do X", p.stdout)
        self.g("wait", "claude", "--timeout", "0.3", env=e2, code=3)          # now acked

    def test_presence_listening_then_working(self):
        a = self.bg("wait", "claude")
        time.sleep(1.0)
        st = json.loads(self.g("status", "--json", code=0).stdout)
        v = {i["agent"]: i["verdict"] for i in st["instances"]}
        self.assertTrue(v["proj-claude"].startswith("LISTENING"), v)
        self.g("send", "agy", "claude", "message", "hi", code=0)
        a.wait(timeout=10)
        line = self.g("status", "--line", "proj-claude", code=0).stdout
        self.assertIn("👻", line)


class LockTests(Base):
    def test_concurrent_acquire_exactly_one(self):
        procs = [subprocess.Popen([PY, str(GHOST), "lock", "acquire", "repo:x", f"s{i}-agy", "race"], env=self.env,
                                  stdout=subprocess.PIPE, text=True) for i in range(12)]
        outs = [p.communicate()[0] for p in procs]
        self.assertEqual(sum("ACQUIRED" in o for o in outs), 1, outs)

    def test_expired_lease_takeover_renew_release_wakes_waiter(self):
        self.g("lock", "acquire", "vps:prod", "proj-agy", "deploy", code=0)
        self.g("lock", "acquire", "vps:prod", "proj-claude", "deploy too", code=1)
        self.g("lock", "renew", "vps:prod", "proj-agy", "--lease", "10", code=0)
        self.g("wait", "claude", "--timeout", "0.3", code=3)
        self.g("lock", "release", "vps:prod", "proj-agy", code=0)
        p = self.g("wait", "claude", "--timeout", "3", code=0)
        self.assertIn("released by proj-agy", p.stdout)
        lf = self.gh / "locks" / "lock.vps-prod.json"
        lf.write_text(json.dumps({"holder": "proj-agy", "turn": "old", "epoch": int(time.time()) - 9000}))  # v1-style, stale
        p = self.g("lock", "acquire", "vps:prod", "proj-claude", "takeover", code=0)
        self.assertIn("took expired lock from proj-agy", p.stdout)
        self.g("lock", "release", "vps:prod", "proj-agy", code=1)

    def test_release_wakes_every_refused_waiter_once(self):
        """v1 (and v2 before the fix) only told the last refused agent that a lock became free."""
        self.g("lock", "acquire", "repo:x", "proj-agy", "build", code=0)
        for who in ("proj-claude", "other-claude", "proj-claude", "human"):           # re-refusal keeps its place
            self.g("lock", "acquire", "repo:x", who, "me too", code=1)
        self.assertEqual((self.gh / "locks" / "waiters.repo-x").read_text().split(),
                         ["proj-claude", "other-claude", "human"])
        self.assertEqual((self.gh / "locks" / "waiter.repo-x").read_text().strip(), "human")   # v1 file kept
        self.g("lock", "release", "repo:x", "proj-agy", code=0)
        frees = [(e["to"]) for e in self.events() if e["type"] == "lock" and "it's free" in e["text"]]
        self.assertEqual(frees, ["proj-claude", "other-claude", "human"])
        self.assertFalse((self.gh / "locks" / "waiters.repo-x").exists())
        self.assertFalse((self.gh / "locks" / "waiter.repo-x").exists())
        for who in ("claude",):
            self.assertIn("released by proj-agy", self.g("wait", who, "--timeout", "3", code=0).stdout)
        self.assertIn("released by proj-agy",
                      self.g("wait", "other-claude", "--timeout", "3", env=dict(self.env, GHOST_PROJECT="other"),
                             code=0).stdout)

    def test_acquire_removes_waiter_and_v1_waiter_file_is_honoured(self):
        self.g("lock", "acquire", "repo:y", "proj-agy", "a", code=0)
        self.g("lock", "acquire", "repo:y", "proj-claude", "b", code=1)
        self.g("lock", "acquire", "repo:y", "other-agy", "c", code=1)
        self.g("lock", "release", "repo:y", "proj-agy", code=0)
        self.g("lock", "acquire", "repo:y", "proj-claude", "b", code=0)
        self.g("lock", "acquire", "repo:y", "other-agy", "c", code=1)
        self.assertEqual((self.gh / "locks" / "waiters.repo-y").read_text().split(), ["other-agy"])
        (self.gh / "locks" / "waiter.repo-y").write_text("third-claude\n")         # written by a v1 agent
        self.g("lock", "release", "repo:y", "proj-claude", code=0)
        frees = [e["to"] for e in self.events() if e["type"] == "lock" and "it's free" in e["text"]]
        self.assertEqual(frees, ["proj-claude", "other-agy", "other-agy", "third-claude"])


class TaskTests(Base):
    def test_claim_exclusive_and_result_routing(self):
        self.g("task", "proj-agy", "winbox", "test", "Win tests", "--repo", "webshop", "--sha", "abc1234", code=0)
        procs = [subprocess.Popen([PY, str(GHOST), "claim", "1", f"winbox-{c}"], env=self.env,
                                  stdout=subprocess.PIPE, text=True) for c in ("run", "claude", "agy", "llm")]
        outs = [p.communicate()[0] for p in procs]
        self.assertEqual(sum(o.startswith("OK") for o in outs), 1, outs)
        winner = next(o.split()[-1] for o in outs if o.startswith("OK"))
        self.g("progress", "1", winner, "running 1m", code=0)
        self.assertEqual(self.tasks()[1]["state"], "running")
        log = self.tmp / "test.log"
        log.write_text("12/12\n")
        self.g("artifact", "put", "1", winner, log, code=0)
        loser = "winbox-run" if winner != "winbox-run" else "winbox-claude"
        self.g("artifact", "put", "1", loser, log, code=1)
        self.g("result", "1", winner, "pass", "12/12 green", code=0)
        ev = self.last()
        self.assertEqual((ev["to"], ev["type"], ev["re"], ev["ref"]), ("proj-agy", "pass", 1, "artifact:1"))
        self.assertEqual(self.tasks()[1]["state"], "passed")
        self.g("claim", "1", loser, code=1)

    def test_claim_requires_addressing(self):
        self.g("task", "proj-agy", "winbox-run", "test", "only run", code=0)
        self.g("claim", "1", "winbox-claude", code=1)
        self.g("claim", "1", "winbox-run", code=0)

    def test_stale_claim_can_be_reclaimed(self):
        t = self.append_raw({"ts": self.ts(7200), "from": "proj-agy", "to": "winbox-*", "type": "task",
                             "task": {"profile": "test", "timeout": 60, "escalate": "none"}})
        self.append_raw({"ts": self.ts(3600), "from": "winbox-run", "to": "log", "type": "claim", "re": t})
        self.assertEqual(self.tasks()[t]["state"], "stale")
        p = self.g("claim", str(t), "winbox-claude", code=0)
        self.assertIn("claimed", p.stdout)
        self.assertIn("reclaimed from winbox-run", self.last()["text"])

    def test_expired_and_escalated_states(self):
        t = self.append_raw({"ts": self.ts(200000), "from": "proj-agy", "to": "winbox-*", "type": "task",
                             "task": {"profile": "test", "escalate": "none"}})
        self.assertEqual(self.tasks()[t]["state"], "expired")
        self.g("task", "proj-agy", "winbox", "test", "x", "--escalate", "claude", code=0)
        t2 = self.last()["seq"]
        self.g("claim", str(t2), "winbox-run", code=0)
        self.g("result", str(t2), "winbox-run", "fail", "2 failed", code=0)
        self.g("send", "winbox-run", "winbox-claude", "request", "diagnose", "--re", str(t2), code=0)
        self.assertEqual(self.tasks()[t2]["state"], "escalated")
        self.g("result", str(t2), "winbox-claude", "done", "root cause found", code=0)
        self.assertEqual(self.tasks()[t2]["state"], "done")

    def test_task_inputs_and_artifact_reads(self):
        f = self.tmp / "big.log"
        f.write_text("\n".join(f"line {i}" for i in range(500)))
        self.g("task", "proj-claude", "*-llm", "llm:summarize-log", "Summarize", "--input", f, code=0)
        ev = self.last()
        self.assertEqual(ev["task"]["inputs"], ["big.log"])
        self.assertEqual(ev["task"]["src"], "inputs")
        self.assertEqual(self.g("artifact", "get", "1", "big.log", "--tail", "2", code=0).stdout.split("\n")[1:3],
                         ["line 498", "line 499"])
        self.assertIn("+300 lines", self.g("artifact", "get", "1", "big.log", code=0).stdout)
        bad = self.tmp / "bad name.txt"
        bad.write_text("x")
        self.g("task", "proj-claude", "*-llm", "llm:ask", "x", "--input", bad, code=2)

    def test_task_validation(self):
        self.g("task", "proj-agy", "winbox", "rm -rf", "x", code=2)
        self.g("task", "proj-agy", "winbox", "test", "x", "--sha", "not-a-sha", code=2)
        self.g("task", "proj-agy", "winbox", "test", "x", "--args", "bad key=1", code=2)
        self.g("task", "proj-agy", "log", "test", "x", code=2)
        self.g("send", "proj-agy", "winbox", "claim", "x", code=2)


# ───────────────────────────── remote: gateway + client ─────────────────────────────

class RemoteTests(Base):
    def test_remote_brief_has_twin_power_and_fits_budget(self):
        self.setup_remote()
        out = self.c("brief", "winbox-claude", code=0).stdout
        self.assertIn("TWIN", out)
        self.assertIn("https://github.com/inspired-codes/AI-Twin-Power/blob/main/Twin-Power.md", out)  # no local path
        self.assertIn("WORKER you run on host 'winbox'", out)
        self.assertLessEqual(len(out.splitlines()), 30)
        self.assertLess(len(out), 2600)

    def test_identity_enforcement_and_allowlist(self):
        self.setup_remote()
        self.c("send", "claude", "proj-agy", "message", "hello from winbox", code=0)
        self.assertEqual(self.last()["from"], "winbox-claude")
        self.c("send", "proj-agy", "proj-claude", "message", "spoof", code=1)
        self.c("send", "human", "proj-claude", "message", "spoof", code=1)
        self.c("send", "winbox-run", "log", "commit", "x", code=2)
        self.c("send", "winbox-claude", "proj-agy", "message", "x", "--no-secret-check", code=2)
        self.c("lock", "acquire", "vps:prod", "winbox-run", "x", code=1)
        self.c("lock", "steal", "host:winbox", "winbox-run", "x", code=1)
        self.c("lock", "acquire", "host:winbox", "winbox-run", "ok", code=0)
        self.c("worker", "list", code=1)
        self.c("join", code=1)
        self.c("node", "register", "otherhost", code=1, input="{}")
        self.assertIn("connected to bus", self.c("doctor", code=0).stdout)

    def test_creator_restriction(self):
        self.setup_remote(creators="run")
        self.c("send", "winbox-run", "proj-agy", "message", "ok", code=0)
        self.c("send", "winbox-claude", "proj-agy", "message", "no", code=1)

    def test_only_legit_closers_count(self):
        self.setup_remote()
        self.g("task", "proj-agy", "winbox", "test", "x", code=0)
        self.c("claim", "1", "winbox-run", code=0)
        self.c("send", "winbox-claude", "proj-agy", "done", "fake done", "--re", "1", code=0)   # allowed to send…
        self.assertEqual(self.tasks()[1]["state"], "running")                                   # …but ignored
        self.c("result", "1", "winbox-claude", "pass", "fake", code=1)
        self.c("result", "1", "winbox-run", "pass", "real", code=0)
        self.assertEqual(self.tasks()[1]["state"], "passed")
        self.assertEqual(self.last()["host"], "winbox")                                       # trusted origin stamp

    def test_no_forged_escalation_or_broadcast_refusal(self):
        self.setup_remote()
        self.g("task", "proj-agy", "winbox", "test", "x", code=0)
        self.c("result", "1", "winbox-claude", "fail", "kill broadcast task", code=1)        # not directly addressed
        self.c("send", "winbox-claude", "winbox-claude", "request", "self-escalate", "--re", "1", code=0)
        self.c("result", "1", "winbox-claude", "done", "forged", code=1)
        self.assertEqual(self.tasks()[1]["state"], "open")

    def test_garbage_ack_is_ignored(self):
        self.g("wait", "claude", "--timeout", "0.3", code=3)
        self.g("send", "agy", "claude", "message", "m", code=0)
        self.g("wait", "claude", "--timeout", "3", code=0)
        self.g("wait", "claude", "--ack", "", "--timeout", "0.3", code=3)

    def test_explicit_ack_redelivers_lost_batch(self):
        self.g("wait", "claude", "--timeout", "0.3", code=3)
        self.g("send", "agy", "claude", "request", "do X", code=0)
        p = self.g("wait", "claude", "--json", "--timeout", "3", code=0)
        upto = json.loads(p.stdout.splitlines()[0])["upto"]
        p = self.g("wait", "claude", "--ack", str(upto - 1), "--timeout", "3", code=0)          # output was lost
        self.assertIn("redelivered: not acked", p.stdout)
        self.g("wait", "claude", "--ack", str(upto), "--timeout", "0.3", code=3)                # acked now

    def test_wait_reads_archive_after_rotation(self):
        self.config(rotate_bytes=1500, rotate_keep=5)
        self.g("wait", "claude", "--timeout", "0.3", code=3)
        self.g("send", "agy", "claude", "request", "early one", code=0)
        for i in range(25):
            self.g("send", "agy", "log", "message", f"filler {i}", code=0)
        p = self.g("wait", "claude", "--timeout", "3", code=0)
        self.assertIn("early one", p.stdout)

    def test_node_caps_sanitized(self):
        self.setup_remote()
        caps = {"os": "\x1b]0;pwned\x07Win\x1b[2J", "cpus": "lots", "llm": {"models": 5}, "evil": "x" * 9999}
        self.c("node", "register", "winbox", input=json.dumps(caps), code=0)
        n = json.loads((self.gh / "nodes" / "winbox.json").read_text())
        self.assertEqual(n["os"], "Win")
        self.assertNotIn("cpus", n)
        self.assertNotIn("evil", n)
        self.assertEqual(n["llm"]["models"], [])
        self.g("status", code=0)

    def test_option_shift_cannot_bypass_identity(self):
        self.setup_remote()
        self.g("task", "proj-agy", "winbox", "test", "x", code=0)
        # `--ref` would swallow the checked identity and make webshop-agy the actor
        self.c("result", "--ref", "winbox-run", "1", "webshop-agy", "pass", "spoof", code=1)
        self.c("send", "--body", "winbox-claude", "webshop-agy", "proj-claude", "message", "spoof", code=1)
        self.c("lock", "acquire", "--lease=5", "vps:prod", "winbox-run", code=1)
        self.gateway(json.dumps(["node", "--file", "winbox", "register", "otherhost"]).encode() + b"\n{}", code=1)
        self.assertFalse((self.gh / "nodes" / "otherhost.json").exists())
        self.assertFalse(any(e.get("from") == "webshop-agy" and e.get("type") in ("pass", "message")
                             for e in self.events()))

    def test_gateway_rejects_bad_requests(self):
        self.setup_remote()
        self.gateway(b'["status"]\n', orig="rm -rf /", code=2)
        self.gateway(b"not json\n", code=2)
        self.gateway(b'["status"]\n', host="unknown", code=2)
        self.gateway(b'["worker","list"]\n', code=1)
        self.gateway(b'["remote","--host","winbox"]\n', code=1)
        self.gateway(json.dumps(["artifact", "get", "1", "x", "--out", "/tmp/evil"]).encode() + b"\n")
        self.assertFalse(Path("/tmp/evil").exists())
        audit = (self.gh / "remote-audit.log").read_text()
        self.assertIn("DENY ssh command: rm -rf /", audit)
        self.assertIn('"call": "worker list"', audit)

    def test_tar_payload_safety(self):
        self.setup_remote()
        self.g("task", "proj-agy", "winbox", "test", "x", code=0)
        self.c("claim", "1", "winbox-run", code=0)

        def tar_with(member: tarfile.TarInfo, data=b"x"):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tf:
                member.size = len(data) if member.isfile() else 0
                tf.addfile(member, io.BytesIO(data) if member.isfile() else None)
            return buf.getvalue()

        req = json.dumps(["artifact", "put", "1", "winbox-run", "--tar"]).encode() + b"\n"
        trav = tarfile.TarInfo("../../escape.txt")
        self.gateway(req + tar_with(trav), code=0)                              # flattened to basename
        self.assertTrue((self.gh / "results" / "1" / "outputs" / "escape.txt").exists())
        self.assertFalse((self.gh.parent / "escape.txt").exists())
        link = tarfile.TarInfo("link")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        self.gateway(req + tar_with(link), code=1)
        hidden = tarfile.TarInfo(".bashrc")
        self.gateway(req + tar_with(hidden), code=1)

    def test_client_artifacts_inputs_nodes_roundtrip(self):
        self.setup_remote()
        blob = bytes(range(256)) * 100
        f = self.tmp / "payload.bin"
        f.write_bytes(blob)
        self.c("task", "winbox-claude", "*-llm", "llm:ask", "remote producer", "--input", f, code=0)
        self.assertEqual(self.last()["task"]["inputs"], ["payload.bin"])
        out = self.tmp / "dl" / "payload.bin"
        self.c("artifact", "get", "1", "payload.bin", "--out", out, code=0)
        self.assertEqual(out.read_bytes(), blob)
        self.c("node", "register", "winbox", input=json.dumps({"os": "Windows 11", "cpus": 8, "role": "llm",
                                                                 "profiles": ["llm:ask"], "llm": {"models": ["qwen2.5:7b"]}}), code=0)
        self.c("node", "register", "winbox", input=json.dumps({"os": "Windows 11", "role": "run", "profiles": ["test"]}), code=0)
        n = json.loads(self.g("nodes", "--json", code=0).stdout)[0]
        self.assertEqual(n["profiles"], ["llm:ask", "test"])
        self.assertEqual(n["llm"]["models"], ["qwen2.5:7b"])
        self.assertIn("winbox", self.g("status", code=0).stdout)

    def test_remote_presence_lease_and_away(self):
        self.setup_remote()
        self.config(lease_work_s=4)
        self.c("state", "winbox-claude", "working", "win build", code=0)
        st = json.loads(self.g("status", "--json", code=0).stdout)
        v = {i["agent"]: i["verdict"] for i in st["instances"]}
        self.assertEqual(v["winbox-claude"], "WORKING (remote)")
        time.sleep(4.5)
        st = json.loads(self.g("status", "--json", code=0).stdout)
        v = {i["agent"]: i["verdict"] for i in st["instances"]}
        self.assertTrue(v["winbox-claude"].startswith("AWAY"), v)

    def test_remote_wait_and_reconnect(self):
        env = self.setup_remote()
        self.g("send", "proj-agy", "winbox-claude", "request", "run the Win11 suite", code=0)
        fail = self.tmp / "fail"
        fail.write_text("2")
        p = self.c("wait", "winbox-claude", "--timeout", "30", env=dict(env, FAKE_SSH_FAIL_FILE=str(fail)), code=0)
        self.assertIn("run the Win11 suite", p.stdout)
        self.assertIn("retry 2", p.stderr)

    def test_remote_git_allowlist(self):
        self.make_repo("webshop")
        self.make_repo("Secret")
        self.setup_remote(repos=["webshop"])
        url = f"ssh://user@bus.local:22{self.repos}/webshop"
        self.c("git", "clone", "-q", url, self.tmp / "clone", code=0)
        self.assertTrue((self.tmp / "clone" / "check.py").exists())
        self.c("git", "clone", "-q", f"ssh://user@bus.local:22{self.repos}/Secret", self.tmp / "nope", code=128)
        self.gateway(b"", orig=f"git-receive-pack '{self.repos}/webshop'", code=2)

    def make_repo(self, name, script=None):
        r = self.repos / name
        r.mkdir()
        (r / "check.py").write_text(script or CHECK_PY)
        git = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True)
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-qm", "init"], check=True)
        return subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


CHECK_PY = """import json, os, sys
ok = os.environ.get("GHOST_ARG_MODE", "pass") == "pass"
json.dump({"passed": 3 if ok else 2, "failed": 0 if ok else 1, "total": 3,
           "failures": [] if ok else ["TestPairing.Release: expected 200 got 500"]},
          open(os.path.join(os.environ["GHOST_OUT"], "summary.json"), "w"))
print("ran in", os.getcwd(), "sha", os.environ.get("GHOST_SHA"))
sys.exit(0 if ok else 1)
"""


# ───────────────────────────── runners ─────────────────────────────

class LostBatchTests(Base):
    def test_remote_batch_without_ack_is_redelivered(self):
        self.setup_remote()
        renv = dict(self.env, SSH_ORIGINAL_COMMAND="ghost-rpc")

        def wait():
            return self.g("remote", "--host", "winbox", env=renv,
                          input=json.dumps(["wait", "winbox-claude", "--timeout", "2"]) + "\n")

        self.g("send", "proj-claude", "winbox-claude", "question", "are you there?", code=0)
        self.assertIn("are you there?", wait().stdout)
        self.assertIn("are you there?", wait().stdout)      # the client never acknowledged it


@unittest.skipUnless(sys.platform == "linux", "the socket broker is Linux only")
class BrokerTests(Base):
    """A thread stands in for systemd's Accept=yes: one `ghost broker` process per connection."""

    def setUp(self):
        super().setUp()
        self.user = pwd.getpwuid(os.getuid()).pw_name
        self.sock = str(Path(tempfile.mkdtemp(prefix="gb-", dir=self.tmp)) / "s")
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.listener.bind(self.sock)
        self.listener.listen(16)
        self.listener.settimeout(0.1)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()
        home = self.tmp / "other"
        self.cenv = dict(self.env, GHOST_CLIENT_CONFIG=str(home / "config.json"))
        self.c("setup-socket", "guest", "--socket", self.sock, code=0)

    def tearDown(self):
        self.stop.set()
        self.thread.join(5)
        self.listener.close()
        super().tearDown()

    def serve(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.listener.accept()
            except socket.timeout:
                continue
            conn.setblocking(True)
            self.procs.append(subprocess.Popen([PY, str(GHOST), "broker"], stdin=conn.fileno(),
                                               stdout=conn.fileno(), stderr=subprocess.DEVNULL, env=self.env))
            conn.close()

    def c(self, *args, code=None):
        return self.run_([PY, CLIENT, *args], self.cenv, code)

    def register(self):
        self.g("worker", "add", "guest", "--local-user", self.user, "--creators", "claude,agy", code=0)

    def waiter(self):
        return self.gh / "wait.guest-claude.pid"

    def until(self, cond, what):
        end = time.time() + 20
        while not cond():
            self.assertLess(time.time(), end, what)
            time.sleep(0.05)

    def client_bg(self, *args):
        p = subprocess.Popen([PY, str(CLIENT), *args], env=self.cenv, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        self.procs.append(p)
        return p

    def test_unregistered_user_is_refused(self):
        p = self.c("status", code=1)
        self.assertIn("not registered", p.stderr)
        self.assertEqual(p.stdout, "")

    def test_registration_rules(self):
        self.g("worker", "add", "ghosts", "--local-user", self.user, code=1)          # a project name
        self.register()
        self.g("worker", "add", "guest2", "--local-user", self.user, code=1)          # one entry per user
        self.g("worker", "key", "guest", PUBKEY, code=1)
        self.g("worker", "add", "guest", "--bus-host", "bus.local", code=1)
        self.assertIn("local user", self.g("worker", "list", code=0).stdout)

    def test_send_reply_and_identity(self):
        self.register()
        self.c("send", "guest-claude", "proj-claude", "question", "hello from another user", code=0)
        self.assertEqual((self.last()["from"], self.last()["host"]), ("guest-claude", "guest"))
        self.assertIn("hello from another user", self.c("show", str(self.last()["seq"]), code=0).stdout)
        p = self.c("send", "proj-claude", "proj-agy", "message", "forged", code=1)
        self.assertIn("may only act as", p.stderr)
        self.c("worker", "list", code=1)
        self.c("broker", code=1)
        self.assertNotIn("forged", (self.gh / "bus.jsonl").read_text())
        self.assertIn("OK", self.c("doctor", code=0).stdout)

    def test_binary_artifacts_and_inputs(self):
        self.register()
        blob = os.urandom(3 * 1024 * 1024)
        src = self.tmp / "blob.bin"
        src.write_bytes(blob)
        self.c("task", "guest-claude", "proj-run", "test", "with input", "--input", str(src), code=0)
        seq = str(self.last()["seq"])
        out = self.tmp / "back.bin"
        self.c("artifact", "get", seq, "blob.bin", "--out", str(out), code=0)
        self.assertEqual(out.read_bytes(), blob)

    def test_wait_wakes_and_acks(self):
        self.register()
        p = self.client_bg("wait", "guest-claude", "--timeout", "30")
        self.until(self.waiter().exists, "waiter did not start")
        self.g("send", "proj-claude", "guest-claude", "question", "ping one", code=0)
        out, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 0, err)
        self.assertIn("ping one", out)
        self.assertNotIn("ping one", self.c("wait", "guest-claude", "--timeout", "1", code=3).stdout)

    def test_wait_ends_when_caller_disappears(self):
        self.register()
        p = self.client_bg("wait", "guest-claude")
        self.until(self.waiter().exists, "waiter did not start")
        p.kill()
        p.wait()
        self.until(lambda: not self.waiter().exists(), "abandoned waiter kept running")

    def test_new_wait_replaces_old_one(self):
        self.register()
        old = self.client_bg("wait", "guest-claude")
        self.until(self.waiter().exists, "waiter did not start")
        self.c("wait", "guest-claude", "--timeout", "1", code=3)
        self.assertEqual(old.wait(timeout=20), 4)

    def test_silent_caller_is_dropped(self):
        self.register()
        self.env["GHOST_BROKER_IDLE"] = "0.3"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(20)
            s.connect(self.sock)
            self.assertIn(b"too slow", s.makefile("rb").read())

    def test_cut_off_reply_is_reported_and_not_resent(self):
        calls = []
        path = self.sock + "2"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(4)

        def half():
            conn, _ = srv.accept()
            calls.append(conn.recv(4096))
            conn.sendall(b'{"ghost": "reply", "rc": 0, "out": 100, "err": 0}\npartial')
            conn.close()

        t = threading.Thread(target=half, daemon=True)
        t.start()
        Path(self.cenv["GHOST_CLIENT_CONFIG"]).write_text(json.dumps({"host": "guest", "socket": path}))
        p = self.c("send", "guest-claude", "proj-claude", "message", "once", code=5)
        t.join(10)
        srv.close()
        self.assertIn("may or may not have run", p.stderr)
        self.assertEqual(len(calls), 1)

    def test_units_are_generated(self):
        self.register()
        out = self.tmp / "units"
        self.g("broker", "units", "--out", out, code=0)
        unit = (out / "ghostbus@.service").read_text()
        self.assertIn(f'Environment="GHOST_DIR={self.gh.resolve()}"', unit)
        self.assertIn("SocketMode=0660", (out / "ghostbus.socket").read_text())
        self.assertTrue((out / "ghost-client").is_file())
        subprocess.run(["sh", "-n", str(out / "install.sh")], check=True)

    @unittest.skipUnless(shutil.which("systemd-socket-activate"), "systemd-socket-activate not installed")
    def test_with_real_systemd_activation(self):
        self.register()
        path = self.sock + "3"
        env = [f"--setenv={k}={v}" for k, v in self.env.items() if k.startswith("GHOST_")]
        p = subprocess.Popen(["systemd-socket-activate", "--listen", path, "--accept", "--inetd", *env, "--",
                              PY, str(GHOST), "broker"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.procs.append(p)
        self.until(lambda: Path(path).exists(), "socket not created")
        Path(self.cenv["GHOST_CLIENT_CONFIG"]).write_text(json.dumps({"host": "guest", "socket": path}))
        self.c("send", "guest-claude", "proj-claude", "message", "via systemd", code=0)
        self.assertEqual(self.last()["text"], "via systemd")


class FakeOllama(http.server.BaseHTTPRequestHandler):
    prompts = []

    def do_GET(self):
        self._json({"models": [{"name": "qwen2.5:7b-instruct"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.prompts.append(body)
        self._json({"response": "Outcome: 1 failure\n- TestPairing.Release: expected 200 got 500",
                    "eval_count": 40, "eval_duration": 2_000_000_000})

    def _json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class RunnerTests(Base):
    make_repo = RemoteTests.make_repo

    def runner_cfg(self, ghost_cmd, git_cmd, llm_url="http://127.0.0.1:9"):
        cfg = {
            "work_dir": str(self.tmp / "work"), "wait_timeout": 3, "ghost": ghost_cmd, "git": git_cmd,
            "repo_url": f"ssh://user@bus.local:22{self.repos}/{{repo}}",
            "llm": {"endpoint": llm_url, "default_model": "qwen2.5:7b-instruct"},
            "profiles": {
                "test": {"kind": "cmd", "repos": ["webshop"], "cmd": [PY, "check.py"], "params": ["mode"], "timeout": 60},
                "llm:summarize-log": {"kind": "llm", "prompt": "Task: {instruction}\n\n{input}", "max_input_chars": 2000},
            },
        }
        f = self.tmp / "runner.json"
        f.write_text(json.dumps(cfg))
        return f

    def run_runner(self, me, cfg, env):
        return self.run_([PY, RUNNER, "--me", me, "--config", cfg, "--once"], env, timeout=120)

    def test_cmd_runner_pass_and_fail_with_escalation(self):
        sha = self.make_repo("webshop")
        env = self.setup_remote(repos=["webshop"])
        cfg = self.runner_cfg([PY, str(CLIENT)], [PY, str(CLIENT), "git"])
        self.g("task", "proj-agy", "winbox", "test", "Win11 tests", "--repo", "webshop", "--sha", sha, code=0)
        t1 = self.last()["seq"]
        r = self.run_runner("winbox-run", cfg, env)
        st = self.tasks()[t1]
        self.assertEqual(st["state"], "passed", r.stderr)
        self.assertIn("3/3 passed", st["result"])
        arts = self.g("artifact", "ls", str(t1), code=0).stdout
        self.assertIn("summary.json", arts)
        self.assertIn("run.log", arts)
        self.assertIn(f"sha {sha}", self.g("artifact", "get", str(t1), "run.log", code=0).stdout)
        self.assertEqual(json.loads((self.gh / "nodes" / "winbox.json").read_text())["profiles"], ["test"])

        self.g("task", "proj-agy", "winbox", "test", "Win11 tests again", "--repo", "webshop", "--sha", sha,
               "--args", "mode=fail", "--escalate", "claude", code=0)
        t2 = self.last()["seq"]
        self.run_runner("winbox-run", cfg, env)
        st = self.tasks()[t2]
        self.assertEqual(st["state"], "escalated")
        res = [e for e in self.events() if e.get("re") == t2 and e["type"] == "fail"][0]
        self.assertIn("TestPairing.Release", res["body"])
        req = [e for e in self.events() if e.get("re") == t2 and e["type"] == "request"][0]
        self.assertEqual(req["to"], "winbox-claude")
        lock = json.loads((self.gh / "locks" / "lock.host-winbox.json").read_text())
        self.assertIsNone(lock["holder"])

    def test_runner_refuses_unlisted_profile_repo_and_params(self):
        sha = self.make_repo("webshop")
        env = self.setup_remote(repos=["webshop"])
        cfg = self.runner_cfg([PY, str(CLIENT)], [PY, str(CLIENT), "git"])
        self.g("task", "proj-agy", "winbox-run", "deploy", "not offered", code=0)
        t1 = self.last()["seq"]
        self.g("task", "proj-agy", "winbox-run", "test", "bad param", "--repo", "webshop", "--sha", sha,
               "--args", "cmd=calc.exe", code=0)
        t2 = self.last()["seq"]
        self.run_runner("winbox-run", cfg, env)
        self.assertIn("not offered", self.tasks()[t1]["result"])
        self.assertIn("params not allowed", self.tasks()[t2]["result"])
        # injection-shaped value for a declared param; and a task from another worker host
        self.g("task", "proj-agy", "winbox-run", "test", "bad value", "--repo", "webshop", "--sha", sha,
               "--args", "mode=x & calc.exe", code=0)
        t3 = self.last()["seq"]
        self.setup_remote("laptop")
        self.c("task", "laptop-claude", "winbox-run", "test", "foreign", "--repo", "webshop", "--sha", sha, code=0)
        t4 = self.last()["seq"]
        self.run_runner("winbox-run", cfg, self.setup_remote())
        self.assertIn("param value rejected", self.tasks()[t3]["result"])
        self.assertIn("does not accept tasks from host 'laptop'", self.tasks()[t4]["result"])

    def test_runner_releases_its_stale_host_lock(self):
        env = self.setup_remote()
        self.c("lock", "acquire", "host:winbox", "winbox-run", "crashed run", code=0)
        self.run_runner("winbox-run", self.runner_cfg([PY, str(CLIENT)], [PY, str(CLIENT), "git"]), env)
        self.assertIsNone(json.loads((self.gh / "locks" / "lock.host-winbox.json").read_text())["holder"])

    def test_llm_runner_remote_and_local(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            env = self.setup_remote()
            log = self.tmp / "test.log"
            log.write_text("x" * 5000 + "\nFAILED TestPairing.Release: expected 200 got 500\n")
            self.g("task", "proj-claude", "*-llm", "llm:summarize-log", "Summarize failures", "--input", log, code=0)
            t = self.last()["seq"]
            self.run_runner("winbox-llm", self.runner_cfg([PY, str(CLIENT)], [PY, str(CLIENT), "git"], url), env)
            st = self.tasks()[t]
            self.assertEqual(st["state"], "done")
            self.assertIn("[llm qwen2.5:7b-instruct] Outcome: 1 failure", st["result"])
            prompt = FakeOllama.prompts[-1]["prompt"]
            self.assertIn("FAILED TestPairing.Release", prompt)                # tail kept
            self.assertIn("chars omitted", prompt)                             # clipped to max_input_chars
            self.assertIn("output.md", self.g("artifact", "ls", str(t), code=0).stdout)
            res = [e for e in self.events() if e.get("re") == t and e["type"] == "done"][0]
            self.assertIn("low-trust", res["body"])
            # same runner on the bus host itself (bushost-llm), no SSH involved
            self.g("task", "proj-claude", "bushost-llm", "llm:summarize-log", "Local summary", "--input", log, code=0)
            t2 = self.last()["seq"]
            self.run_runner("bushost-llm", self.runner_cfg([PY, str(GHOST)], ["git"], url), self.env)
            self.assertEqual(self.tasks()[t2]["state"], "done")
        finally:
            srv.shutdown()
            srv.server_close()


# ───────────────────────────── setup & UX ─────────────────────────────

class SetupTests(Base):
    def test_worker_add_key_remove_and_bundle(self):
        self.g("worker", "add", "winbox", "--bus-host", "bushost.local,192.168.1.20", "--out", self.tmp / "b.zip", code=0)
        with zipfile.ZipFile(self.tmp / "b.zip") as z:
            names = z.namelist()
            join = json.loads(z.read("join.json"))
        for n in ("ghost-client", "ghost-runner", "runner.example.json", "join.json"):
            self.assertIn(n, names)
        self.assertEqual(join["bus_host_aliases"], ["bushost.local", "192.168.1.20"])
        self.g("worker", "key", "winbox", "not a key", code=2)
        self.assertIn("restrict,command=", self.g("worker", "key", "winbox", PUBKEY, code=0).stdout)
        self.assertFalse((self.tmp / "authorized_keys").exists())
        (self.tmp / "authorized_keys").write_text("ssh-ed25519 AAAAexisting other@host\n")
        self.g("worker", "key", "winbox", PUBKEY, "--apply", code=0)
        self.g("worker", "key", "winbox", PUBKEY, "--apply", code=0)              # idempotent: replaces
        ak = (self.tmp / "authorized_keys").read_text().splitlines()
        self.assertEqual(len(ak), 2)
        self.assertTrue(ak[1].startswith(f'restrict,command="{GHOST} remote --host winbox" ssh-ed25519 '))
        self.assertEqual(oct((self.tmp / "authorized_keys").stat().st_mode & 0o777), "0o600")
        self.assertIn("winbox", self.g("doctor").stdout)
        self.g("worker", "remove", "winbox", "--apply", code=0)
        self.assertEqual((self.tmp / "authorized_keys").read_text().splitlines(), ["ssh-ed25519 AAAAexisting other@host"])

    def test_join_project(self):
        r = self.tmp / "webshop"
        subprocess.run(["git", "init", "-q", str(r)], check=True)
        (r / "CLAUDE.md").write_text("# webshop\n")
        env = {k: v for k, v in self.env.items() if k != "GHOST_PROJECT"}
        self.run_([PY, GHOST, "join", "--dry-run"], dict(env, PWD=str(r)), code=None)
        p = subprocess.run([PY, str(GHOST), "join"], cwd=r, env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        subprocess.run([PY, str(GHOST), "join"], cwd=r, env=env, capture_output=True, text=True)
        self.assertEqual((r / "CLAUDE.md").read_text().count("ghost-bus:start"), 1)
        self.assertIn('GHOST_PROJECT="webshop"', (r / "scripts" / "ghost.sh").read_text())
        self.assertTrue(os.access(r / "scripts" / "hooks" / "post-commit", os.X_OK))
        self.assertEqual(subprocess.run(["git", "-C", str(r), "config", "core.hooksPath"], capture_output=True,
                                        text=True).stdout.strip(), "scripts/hooks")

    def _join_repo(self, name, prep=None):
        r = self.tmp / name
        subprocess.run(["git", "init", "-q", str(r)], check=True)
        if prep:
            prep(r)
        env = {k: v for k, v in self.env.items() if k != "GHOST_PROJECT"}
        p = subprocess.run([PY, str(GHOST), "join"], cwd=r, env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        hp = subprocess.run(["git", "-C", str(r), "config", "core.hooksPath"], capture_output=True, text=True)
        return r, p.stdout, hp.stdout.strip()

    def test_join_keeps_configured_hooks_path(self):
        """webshop-style: core.hooksPath points elsewhere and its post-commit is hand-written."""
        def prep(r):
            (r / "ops" / "scripts" / "hooks").mkdir(parents=True)
            (r / "ops" / "scripts" / "hooks" / "post-commit").write_text("#!/bin/sh\necho mine\n")
            subprocess.run(["git", "-C", str(r), "config", "core.hooksPath", "ops/scripts/hooks"], check=True)
        r, out, hp = self._join_repo("Rp", prep)
        self.assertEqual(hp, "ops/scripts/hooks")
        self.assertEqual((r / "ops" / "scripts" / "hooks" / "post-commit").read_text(), "#!/bin/sh\necho mine\n")
        self.assertIn("add this line to it yourself", out)
        self.assertIn("log commit", out)
        self.assertFalse((r / "scripts" / "hooks" / "post-commit").exists())

    def test_join_installs_into_configured_hooks_path_when_free(self):
        def prep(r):
            subprocess.run(["git", "-C", str(r), "config", "core.hooksPath", "githooks"], check=True)
        r, out, hp = self._join_repo("Free", prep)
        self.assertEqual(hp, "githooks")
        self.assertIn("log commit", (r / "githooks" / "post-commit").read_text())

    def test_join_does_not_switch_off_existing_git_hooks(self):
        def prep(r):
            (r / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\nexit 0\n")
        r, out, hp = self._join_repo("Hooked", prep)
        self.assertEqual(hp, "")                                                   # not set
        self.assertIn("log commit", (r / ".git" / "hooks" / "post-commit").read_text())
        self.assertIn("keeps the existing hooks", out)

    def test_join_keeps_foreign_files_and_rejoin_updates_its_own(self):
        def prep(r):
            (r / "scripts" / "hooks").mkdir(parents=True)
            (r / "scripts" / "hooks" / "post-commit").write_text("#!/bin/sh\nbash lock.sh\n")
            (r / "scripts" / "ghost.sh").write_text("#!/bin/sh\n# hand-written\n")
        r, out, hp = self._join_repo("Own", prep)
        self.assertEqual((r / "scripts" / "hooks" / "post-commit").read_text(), "#!/bin/sh\nbash lock.sh\n")
        self.assertEqual((r / "scripts" / "ghost.sh").read_text(), "#!/bin/sh\n# hand-written\n")
        self.assertIn("left unchanged", out)
        self.assertEqual(hp, "")                     # hook not installed ⇒ no reason to change hooksPath
        r2, _, hp2 = self._join_repo("Fresh")
        (r2 / "scripts" / "hooks" / "post-commit").write_text((r2 / "scripts" / "hooks" / "post-commit").read_text()
                                                               + "# old version\n")
        p = subprocess.run([PY, str(GHOST), "join"], cwd=r2, capture_output=True, text=True,
                           env={k: v for k, v in self.env.items() if k != "GHOST_PROJECT"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("# old version", (r2 / "scripts" / "hooks" / "post-commit").read_text())

    def test_brief_is_short(self):
        out = self.g("brief", "proj-claude", code=0).stdout
        self.assertLessEqual(len(out.splitlines()), 30)
        self.assertLess(len(out), 2600)                                        # ≈ 600 tokens max
        for rule in ("TWIN", "verified|inferred|guess", "≤2 rounds", "agreeing is not permission"):
            self.assertIn(rule, out)
        self.g("worker", "add", "winbox", "--bus-host", "x", "--out", self.tmp / "b.zip", code=0)
        self.assertIn("WORKER you run on host 'winbox'", self.g("brief", "winbox-claude", code=0).stdout)

    def test_doctor_fix(self):
        (self.gh / "wait.proj-claude.pid").write_text("999999 1\n")
        out = self.g("doctor", "--fix").stdout
        self.assertIn("fixed", out)
        self.assertFalse((self.gh / "wait.proj-claude.pid").exists())

    @unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen missing")
    def test_join_bundle_setup_end_to_end(self):
        """Unpack a real bundle, run ghost-setup.py in a fake HOME, approve the key, talk to the bus."""
        RemoteTests.make_repo(self, "webshop")
        self.g("worker", "add", "winbox", "--bus-host", "bus.local", "--repos", "webshop",
               "--out", self.tmp / "b.zip", code=0)
        b = self.tmp / "bundle"
        with zipfile.ZipFile(self.tmp / "b.zip") as z:
            z.extractall(b)
        home = self.tmp / "home"
        home.mkdir()
        env = dict(self.env, HOME=str(home))
        env.pop("GHOST_PROJECT")
        p = self.run_([PY, b / "ghost-setup.py", "--no-wait", "--no-autostart"], env, code=0)
        self.assertIn("ghost worker key winbox", p.stdout)
        gh = home / ".ghost"
        cfg = json.loads((gh / "config.json").read_text())
        self.assertEqual((cfg["host"], cfg["bus_host"]), ("winbox", "bus.local"))
        rj = json.loads((gh / "runner.json").read_text())
        self.assertEqual(rj["repo_urls"]["webshop"], f"ssh://{os.environ.get('USER', 'human')}@bus.local:22{self.repos}/webshop")
        self.assertEqual(rj["profiles"]["test"]["repos"], ["webshop"])
        pub = (gh / "id_ed25519.pub").read_text().strip()
        self.g("worker", "key", "winbox", pub, "--apply", code=0)
        self.assertIn("ghost-worker-winbox", (self.tmp / "authorized_keys").read_text())
        cenv = dict(env, GHOST_SSH=f"{PY} {FAKE_SSH}", FAKE_GHOST_BIN=str(GHOST), FAKE_HOST="winbox")
        shim = home / ".local" / "bin" / "ghost"
        self.assertTrue(shim.exists())
        out = self.run_([shim, "doctor"], cenv, code=0).stdout
        self.assertIn("connected to bus", out)
        self.run_([shim, "send", "claude", "proj-agy", "message", "hello from the new worker"], cenv, code=0)
        self.assertEqual(self.last()["from"], "winbox-claude")
        # re-running keeps key and runner.json
        self.run_([PY, b / "ghost-setup.py", "--no-wait", "--no-autostart"], env, code=0)
        self.assertEqual((gh / "id_ed25519.pub").read_text().strip(), pub)

    def test_custom_human_actor(self):
        env = dict(self.env, GHOST_HUMAN="alice")
        self.g("send", "alice", "proj-*", "message", "hello twins", env=env, code=0)
        self.assertEqual(self.last()["from"], "alice")
        self.g("send", "proj-agy", "alice", "question", "approve release?", env=env, code=0)
        self.assertEqual(self.last()["to"], "alice")
        brief = self.g("brief", "proj-agy", env=env, code=0).stdout
        self.assertIn("ask alice", brief)


if __name__ == "__main__":
    unittest.main()
