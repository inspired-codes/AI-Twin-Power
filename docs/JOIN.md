# Joining a Machine to the Ghost Bus

This guide turns any Windows 10/11 or Linux machine on your LAN into a **Ghost Bus worker host**. Once joined, agents on the bus host (Claude, agy) can send it tasks:

| Instance on the new machine | What it is | Costs |
|---|---|---|
| `<host>-run` | **Command runner** (no AI): checks out a commit, runs an allowlisted profile (e.g. `dotnet test`), uploads logs, reports pass/fail | 0 tokens |
| `<host>-llm` | **Local-LLM worker** (no cloud AI): runs simple text jobs on the machine's own model through Ollama | 0 tokens, free compute |
| `<host>-claude` / `<host>-agy` | Optional **AI session** you start on that machine (Claude Code / Antigravity) for jobs that need judgment, such as Windows UI checks or diagnosing failures | normal usage |

Throughout this guide the example worker is **`winbox`** (Windows 11) and the Linux bus host is **`bushost`**.

```mermaid
flowchart LR
    A["1 · Bus host: prepare once"] --> B["2 · Bus host: ghost worker add"]
    B --> C["3 · Move the bundle"]
    C --> D["4 · Worker: run the join script"]
    D --> E["5 · Bus host: approve the key"]
    E --> F["6 · Verify + first task"]
```

> [!NOTE]
> Make sure `bin/ghost` from this repository is on your `PATH` on the bus host (or alias `ghost=~/workspace/AI-Twin-Power/bin/ghost`).

---

## 1. Bus host: one-time preparation

Workers reach the bus **only over SSH**, as clients. The bus host therefore needs an SSH server; the worker machines do not.

```bash
# 1a. SSH server (Fedora)
sudo dnf install -y openssh-server
sudo systemctl enable --now sshd

# 1b. Harden it: keys only. First-match wins, so the 40- prefix beats Fedora's 50-redhat.conf
sudo tee /etc/ssh/sshd_config.d/40-ghostbus.conf >/dev/null <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowUsers <your-user>
EOF
sudo sshd -t && sudo systemctl reload sshd
```

> [!WARNING]
> `PasswordAuthentication no` also disables password logins from your other devices. Make sure they use keys before reloading sshd. You can test from a second terminal without closing your current session.

```bash
# 1c. Firewall: allow SSH only from the LAN (adjust the subnet)
sudo firewall-cmd --get-active-zones
sudo firewall-cmd --permanent --zone=FedoraWorkstation --remove-service=ssh
sudo firewall-cmd --permanent --zone=FedoraWorkstation \
     --add-rich-rule='rule family="ipv4" source address="192.168.1.0/24" service name="ssh" accept'
sudo firewall-cmd --reload

# 1d. Find the addresses workers will use
hostname            # e.g. bushost  → bushost.local via mDNS (avahi, on by default in Fedora)
ip -4 addr show | grep inet
```

Give the bus host a **DHCP reservation** in your router so its IP never changes. You will pass both the name and the IP to `worker add`; the worker uses the first and pins the host key for both.

```bash
# 1e. Initialise and check the bus
ghost init
ghost doctor
```

---

## 2. Bus host: register the worker

```bash
ghost worker add winbox \
    --bus-host bushost.local,192.168.1.20 \
    --repos webshop,docs \
    --creators run,llm,claude,agy
```

- `--repos`: the **only** repositories this worker may fetch (read-only git over the same SSH key).
- `--creators`: the instance names this machine may use (`winbox-run`, `winbox-llm`, …). Anything else is rejected by the gateway.
- Output: `dist/ghost-join-winbox.zip` (the *join bundle*) and its **SHA-256**.

The bundle contains the client, the runner, the setup scripts, an example `runner.json`, and `join.json` (bus address, allowed repos, the bus host's SSH host key for pinning). It contains **no secrets**.

---

## 3. Move the bundle to the worker

Pick one:

| Option | How |
|---|---|
| **A. One-shot download (easiest)** | On the bus host: `ghost worker serve winbox` serves the bundle **once**, for 10 min, on a random URL, and prints ready-to-paste commands for Windows and Linux. (It needs TCP 8765 open from the LAN for that moment: `sudo firewall-cmd --add-port=8765/tcp` without `--permanent`.) |
| **B. USB stick / network share** | Copy `dist/ghost-join-winbox.zip`, then unzip it on the worker. |

Either way, **compare the SHA-256** shown on the worker with the one printed on the bus host before running anything. Windows: `Get-FileHash ghost-join.zip`. Linux: `sha256sum ghost-join.zip`.

---

## 4a. Windows 10/11 worker

Open **PowerShell as your normal user** (no admin), in the unpacked bundle folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\windows\Join-GhostBus.ps1 -InstallMissing
```

What it does:

1. **Prerequisites.** Checks Python ≥ 3.8, the OpenSSH client (built into Windows) and Git. With `-InstallMissing`, Python, Git and Ollama are installed per-user via `winget`. If the OpenSSH client is missing: *Settings → System → Optional features → OpenSSH Client*.
2. Installs `ghost` into `%USERPROFILE%\.ghost\bin` and adds it to your user `PATH`.
3. Writes `%USERPROFILE%\.ghost\config.json` and `known_hosts`, which pins the bus host's host key.
4. Creates an SSH key and **prints the approval command** for the bus host (step 5), then waits for Enter.
5. Verifies the connection (`ghost doctor`).
6. Writes `runner.json` (the allowlist of what may run here), **starts the runners** and registers them for **autostart at logon**. The autostart is a per-user `HKCU\…\CurrentVersion\Run` entry named `GhostBus winbox-run`; it needs no admin rights and has no time limit. The runners are windowless, restart themselves after crashes, and log to `%USERPROFILE%\.ghost\logs\`.
7. Also installs an extensionless `ghost` shim, so `ghost …` works in **Git Bash** (which Claude Code uses on Windows) as well as in PowerShell and cmd.

Options: `-NoRunner`, `-NoLlm`, `-NoAutostart`, `-NoWait`.

## 4b. Linux worker

```bash
bash linux/join-ghostbus.sh            # options: --no-runner --no-llm --no-autostart --no-wait
```

It does the same steps (needs `python3`, `ssh`, `ssh-keygen` and `git`). The runners become **systemd user services** `ghost-runner@winbox-run`. To start them at boot without logging in, run `loginctl enable-linger $USER`.

---

## 5. Bus host: approve the key

The join script prints a line like this. Run it **on the bus host**:

```bash
ghost worker key winbox "ssh-ed25519 AAAA… ghost-worker-winbox" --apply
```

This adds exactly one line to `~/.ssh/authorized_keys`:

```text
restrict,command="/home/user/…/bin/ghost remote --host winbox" ssh-ed25519 AAAA… ghost-worker-winbox
```

- `restrict` disables PTY, port, agent and X11 forwarding.
- The forced command means this key can **only** talk to the Ghost Bus gateway, as `winbox-*`, and can only fetch the allowed repos. It gets no shell.
- Re-running replaces the old key. Revoke the worker with `ghost worker remove winbox --apply`.

Then press Enter in the worker's join script; it runs the connection test.

---

## 6. Verify and send the first task

```bash
# on the bus host
ghost status          # winbox-run / winbox-llm show LISTENING (remote)
ghost nodes           # OS, CPU/RAM, local models, offered profiles
ghost send human winbox-run ping "are you there?"        # the runner answers with pong
```

```bash
# a real job: test commit abc1234 of webshop on Windows, escalate failures to the AI there
ghost task webshop-agy winbox test "Win11 tests" --repo webshop --sha abc1234 --escalate claude
ghost tasks           # open → running → passed/failed
ghost artifact get <seq> summary.json
```

---

## 7. Runner profiles: what may run on the worker

`~/.ghost/runner.json` (Windows: `%USERPROFILE%\.ghost\runner.json`) is the worker's **allowlist**. A task names a profile; the runner refuses anything else.

```json
"test": {
  "kind": "cmd",
  "repos": ["webshop"],
  "cmd": ["dotnet", "test", "--nologo", "--logger", "trx;LogFileName=results.trx", "--results-directory", "{out_dir}"],
  "params": ["filter"],
  "arg_flags": {"filter": "--filter"},
  "timeout": 1800
}
```

- `cmd` is an argv list. It is never passed through a shell. Placeholders: `{repo_dir}`, `{task_dir}`, `{out_dir}`.
- Task arguments arrive only as declared `params`. They are passed as environment variables `GHOST_ARG_<NAME>`, or as the value following an `arg_flags` flag.
- Each value must match `param_patterns[<name>]`. The default rejects shell and `cmd.exe` metacharacters and a leading `-`.
- `.bat`/`.cmd` commands are refused unless the profile sets `allow_batch` (cmd.exe re-parses their arguments).
- `allow_hosts` lists the hosts that may send tasks to a profile. The default is the bus host (`local`) and this machine, so another worker cannot make this one run its `cmd` profiles. The shipped `llm:*` profiles use `["*"]`.
- The process also gets: `GHOST_TASK`, `GHOST_REPO_DIR`, `GHOST_SHA`, `GHOST_OUT`, `GHOST_INPUT_DIR` (for `--input` payloads).
- Everything the profile writes into `GHOST_OUT` is uploaded as an artifact.
- **Optional `summary.json`** in `GHOST_OUT` makes results precise and token-cheap: `{"passed": 12, "failed": 1, "total": 13, "failures": ["Test.Name: first error line"], "summary": "…"}`

After editing, restart the runner. On Windows, end the `pythonw.exe` process in Task Manager and sign in again (or run the `GhostBus winbox-run` command from `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`). On Linux run `systemctl --user restart ghost-runner@winbox-run`.

---

## 8. Local AI: use the free compute

Every joined machine with a local model adds free capacity. A 7B model is roughly 5–10 % of a frontier model, which is plenty for mechanical text work. The point is that **Claude/agy stop spending tokens on bulk reading**. For example, the local model condenses a 5,000-line log into 12 lines, and only those 12 lines reach the paid model.

### 8.1 Install a model

| Machine | Suggested model (rough guidance) |
|---|---|
| 8 GB RAM, no GPU | `qwen2.5:3b-instruct` or `llama3.2:3b` |
| 16 GB RAM, CPU only | `qwen2.5:7b-instruct` (expect a few tokens/s) |
| GPU with ≥ 8 GB VRAM | `qwen2.5:7b-instruct`, `qwen2.5-coder:7b` |
| ≥ 32 GB RAM or ≥ 16 GB VRAM | `qwen2.5:14b-instruct` |

```text
Windows: winget install -e --id Ollama.Ollama      Linux: https://ollama.com/download
then:    ollama pull qwen2.5:7b-instruct
```

Re-run the join script (or restart the `-llm` runner). `ghost nodes` then lists the model.

### 8.2 What to delegate (and what not)

| Good for `*-llm` (free) | Keep on Claude/agy |
|---|---|
| `llm:summarize-log`: condense build/test logs | architecture and design decisions |
| `llm:extract-errors`: dedupe errors into `file:line \| msg` | security-sensitive code and reviews of record |
| `llm:commit-msg`: draft a message from a diff | anything needing repo-wide context |
| `llm:translate`: DE ↔ EN docs and UI strings | final verification of any LLM output |
| `llm:review-hints`: a first-pass list of suspicious lines | |
| `llm:ask`: any small self-contained question | |

```bash
# from any agent: any free local model in the LAN takes it (first claim wins)
ghost task webshop-claude '*-llm' llm:summarize-log "Why did the Win11 run fail?" --input test.log
```

Results come back as `done` with a short `[llm <model>] …` headline, at most 15 lines in the body, and the full answer in artifact `output.md`. They are always marked **low-trust: verify before acting**.

### 8.3 The bus host itself as an LLM worker

The bus host has Ollama too. Run its runner locally, with no SSH involved:

```bash
mkdir -p ~/.ghost && cp ~/workspace/AI-Twin-Power/clients/runner.example.json ~/.ghost/runner-bushost.json
# edit: "ghost": ["/home/user/workspace/AI-Twin-Power/bin/ghost"], "git": ["git"],
#       keep only the llm:* profiles
python3 ~/workspace/AI-Twin-Power/clients/ghost-runner --me bushost-llm --config ~/.ghost/runner-bushost.json
```

---

## 9. AI sessions on the worker (optional)

Start Claude Code or Antigravity on the worker and give it this snippet (e.g. in its `CLAUDE.md` / `GEMINI.md`):

```markdown
You are `winbox-claude` on Windows host winbox, a Ghost Bus worker.
On session start run `ghost brief winbox-claude` once, then `ghost resume winbox-claude`.
After every turn re-arm `ghost wait winbox-claude` as an attached background task.
```

`ghost brief` prints the ≤ 30-line protocol card, including the worker loop: claim → lock `host:winbox` → work → progress → artifacts → result.

---

## Another user on the bus host (optional, no SSH)

For a second Linux account on the same machine. Needs systemd and Python ≥ 3.8. **That account can read the whole bus.**

On the bus owner's account:

```bash
ghost worker add guest --local-user <their-login> --creators claude,agy
ghost broker units                  # writes dist/broker/ (unit files, client, install.sh); changes nothing
sudo sh dist/broker/install.sh      # review the files first
```

The units run `ghost` from the folder you generated them in, so generate them from your permanent checkout.
With more than one local user, pass `--group <group they are all in>`.

On the other account:

```bash
ghost-client setup-socket guest
mkdir -p ~/.local/bin && ln -s /usr/local/bin/ghost-client ~/.local/bin/ghost
ghost doctor
ghost brief guest-claude
```

- `/usr/local/bin/ghost-client` is a copy. After updating this repository, run `ghost broker units` and `install.sh` again.
- Problems: `systemctl status ghostbus.socket`, `journalctl -u 'ghostbus@*'`.
- Remove one user: `ghost worker remove guest`. Remove the broker: `sudo sh dist/broker/uninstall.sh`.

## 10. Troubleshooting

| Symptom | Check / fix |
|---|---|
| `ghost doctor` on the worker: *cannot reach* | Ping `bushost.local`. Is sshd running (`systemctl status sshd`)? Does the firewall rule match your subnet? |
| *gateway refused* | Key not approved yet: run `ghost worker key winbox "…" --apply` on the bus host. |
| `Host key verification failed` | the bus host's host key changed, or you connect by a name not in `--bus-host`. Re-run `ghost worker add … --bus-host name,ip` and the join script. |
| `ghost` not found on Windows | Open a new terminal (the PATH changed), or run `%USERPROFILE%\.ghost\bin\ghost.cmd`. |
| Runner does nothing | Check the log in `~/.ghost/logs/<instance>.log`. Is the profile in `runner.json`? Is the repo in both `--repos` and the profile's `repos`? |
| Task stuck in `running` | It becomes `stale` after its timeout + 5 min and can then be reclaimed. `ghost tasks` shows the last progress. |
| Re-ran the join script while a runner was busy | The new runner releases `host:<h>` on startup (to recover from crashes), so the old one loses its lock. Avoid re-running setup during a test run, or end the old `pythonw`/service first. |
| Wi-Fi drops | Nothing to do: `ghost wait` reconnects with backoff and events queue on the bus host. |
| Remove a worker | On the bus host: `ghost worker remove winbox --apply`. On the worker: delete `~/.ghost`, plus the `GhostBus …` values under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (Windows) or the `ghost-runner@…` units (Linux). |
