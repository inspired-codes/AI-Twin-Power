# Architectural Proposal: Advanced Multi-OS Ghost Bus

**Scope:** Extend [Ghost Bus v2](../GHOSTS-BUS.md) into a unified, cross-platform multi-agent & compute fabric that connects **Windows, Linux, and macOS** machines and lets **every AI instance, command runner, and local LLM share work safely**.

**Status (2026-12-01):** Proposal grounded in the verified v2 implementation in this repository (`bin/ghost`, `clients/`, `tests/`).

---

## 1. Executive Summary

Ghost Bus v2 already proves the core model: keep **one authoritative file-backed bus on the hub (Bus host)** and connect remote machines over an **SSH forced-command gateway**—no custom network daemon, no SSH server on workers, no cloud dependency, and strict token discipline.

This proposal generalizes v2 from *"Bus host dispatches tests to a Windows worker"* into an **all-instance, multi-OS work-sharing architecture**:

1. **First-class Windows, Linux, and macOS support** — one Python stdlib client/runner core with native OS onboarding, autostart (`HKCU\Run`, `systemd --user`, `launchd`), and hardware/GPU discovery (including Apple Silicon unified memory).
2. **Any-to-any work sharing** — interactive AI instances (`claude`, `agy`, etc.) on *any* connected computer can act as producers, workers, or Twin Power peers, not only instances running locally on Bus host.
3. **Capability-based routing** — dispatch jobs by *what is needed* (`os=macos,tool=xcode`, `os=windows,tool=dotnet10`, `role=llm,tier=coder`) instead of hardcoding hostnames, with atomic first-claim-wins.
4. **Safe bidirectional code handoff** — remote AI instances on Windows/macOS/Linux can return code changes cleanly via `git bundle` artifacts (or strictly namespaced worker branches) without weakening hub repo security.
5. **Pooled zero-token compute** — combine deterministic command runners (`*-run`) and free local LLMs (`*-llm`, Ollama/Metal) across all joined machines so paid frontier models never waste tokens on routine builds or bulk log reading.

---

## 2. Baseline (v2 Verified) vs. Proposed Extensions

| Capability | v2 Today *(verified in repo)* | Advanced Proposal |
|---|---|---|
| **Bus hub & persistence** | Single hub on Bus host (`.ghosts/bus.jsonl`, `flock`, seq counter, rotation, leases, artifacts) | **Keep unchanged** as single source of truth; optional hub portability & per-host artifact quotas |
| **Transport** | SSH forced-command gateway (`ghost remote --host <h>`), JSON argv, tar streams, reconnect backoff | Add **SSH `ControlMaster`** multiplexing (Linux/macOS) for low-latency RPC + documented **Tailscale/WireGuard** roaming support |
| **Operating systems** | Windows (`Join-GhostBus.ps1`, `HKCU\Run`) & Linux (`join-ghostbus.sh`, `systemd --user`) | Add **first-class macOS** (`macos/join-ghostbus.sh`, `launchd` LaunchAgents, `sysctl` RAM + Apple Silicon Metal discovery) |
| **Instance addressing** | Local: `<project>-<creator>`; Remote: `<host>-<creator>` | Add **project affinity / subscriptions** for remote AI instances so e.g. a Mac Claude joins `webshop-*` cleanly |
| **Task routing** | Targeted by host/wildcard (`winbox-*`, `*-llm`) | Add **capability-based routing** (`--require os=windows,tool=dotnet10` or `llm:coder`) matched against `ghost nodes` |
| **Work sharing direction** | Primarily Bus host → worker (`allow_hosts` defaults to `local` + self for `cmd`) | **Explicit trust matrix** allowing authorized peer hosts (e.g. a Mac/Windows dev laptop) to dispatch builds/tests and run Twin Power sessions |
| **Code return from workers** | Read-only `git-upload-pack` from Bus host; outputs via artifacts | Add **`git bundle` artifact handoff** (zero git-write risk) or opt-in gateway-enforced `refs/heads/workers/<host>/*` push |
| **Local AI pool** | Single Ollama endpoint per `-llm` runner, flat `*-llm` pool | **Model-tier / capability tags** (`fast`, `coder`, `large`) + Apple Silicon unified-memory / MLX-compatible endpoints |

---

## 3. System Topology

```mermaid
flowchart TB
    subgraph Hub["Bus Hub — Bus host (Linux)"]
        BUS[(".ghosts/<br/>bus.jsonl · seq · locks · leases<br/>results/ · nodes/ · archive/")]
        GW["SSH Forced-Command Gateway<br/>ghost remote --host &lt;h&gt;"]
        B_AI["Local AI Sessions<br/>webshop-claude · webshop-agy"]
        B_LLM["bushost-llm<br/>(Local Ollama)"]
        B_AI <--> BUS
        B_LLM <--> BUS
        GW <--> BUS
    end

    subgraph Win["Windows Host (e.g. winbox)"]
        W_CLI["ghost-client (Python)"]
        W_RUN["winbox-run<br/>(dotnet / Win11 UI)"]
        W_LLM["winbox-llm<br/>(Ollama)"]
        W_AI["winbox-claude / agy"]
        W_RUN & W_LLM & W_AI --> W_CLI
    end

    subgraph Mac["macOS Host (e.g. macbook)"]
        M_CLI["ghost-client (Python)"]
        M_RUN["macbook-run<br/>(xcode / swift / tests)"]
        M_LLM["macbook-llm<br/>(Ollama / Metal)"]
        M_AI["macbook-claude / agy"]
        M_RUN & M_LLM & M_AI --> M_CLI
    end

    subgraph Lin["Linux Host (e.g. linuxbox)"]
        L_CLI["ghost-client (Python)"]
        L_RUN["linuxbox-run<br/>(containers / builds)"]
        L_LLM["linuxbox-llm<br/>(Ollama / GPU)"]
        L_AI["linuxbox-claude / agy"]
        L_RUN & L_LLM & L_AI --> L_CLI
    end

    W_CLI & M_CLI & L_CLI -- "SSH key-only · LAN or VPN (Tailscale/WireGuard)<br/>No SSH server on workers" --> GW
```

### Why Hub-and-Spoke Beats Peer-to-Peer Mesh Here
- **Atomic guarantees stay trivial:** `flock` on Bus host keeps `seq`, `claim`, and `lock` strictly linearizable without Raft/etcd/databases.
- **Zero inbound ports on laptops/desktops:** Windows, macOS, and Linux clients only open *outbound* SSH to the hub—surviving firewalls, NAT, and Wi-Fi roaming cleanly.
- **Single audit & kill switch:** `ghost worker remove <host> --apply` immediately revokes a machine's key and access from one file (`~/.ssh/authorized_keys`).

---

## 4. Cross-Platform Support Matrix (Windows · Linux · macOS)

The Python stdlib client (`clients/ghost-client`) and runner (`clients/ghost-runner`) already avoid OS-specific dependencies. Closing the macOS gap requires targeted additions in setup and host discovery:

| Layer | Windows 10/11 *(implemented)* | Linux *(implemented)* | macOS *(proposed)* |
|---|---|---|---|
| **Join entrypoint** | `windows/Join-GhostBus.ps1` (`-InstallMissing` via `winget`) | `linux/join-ghostbus.sh` | `macos/join-ghostbus.sh` (checks Xcode CLT, Homebrew, Python 3.9+, OpenSSH, Git, optional Ollama) |
| **CLI shims** | `%USERPROFILE%\.ghost\bin\ghost.cmd` + extensionless `ghost` for Git Bash | `~/.ghost/bin/ghost` symlinked to `~/.local/bin/ghost` | `~/.ghost/bin/ghost` symlinked to `~/.local/bin/ghost` + shell PATH hint for `zsh` (`~/.zshrc`) |
| **Background autostart** | `HKCU\...\Run` + `pythonw.exe` (`CREATE_NO_WINDOW`) | `systemd --user` unit `ghost-runner@%i.service` (+ optional `loginctl enable-linger`) | **`launchd` user LaunchAgent** `~/Library/LaunchAgents/codes.inspired.ghost-runner.<me>.plist` (`RunAtLoad`, `KeepAlive`, logs in `~/.ghost/logs/`) |
| **Hardware discovery** | `GlobalMemoryStatusEx` RAM, `platform.system()` | `/proc/meminfo` RAM | **`sysctl -n hw.memsize`** RAM + `sysctl -n machdep.cpu.brand_string` / `system_profiler SPDisplaysDataType` for Apple Silicon Metal GPU & unified memory |
| **SSH latency** | Standard OpenSSH per RPC | Optional **SSH `ControlMaster` / `ControlPersist 60s`** for short RPCs (dedicated non-mux socket for `wait`) | Optional **SSH `ControlMaster` / `ControlPersist 60s`** (dedicated socket for `wait`) |
| **Local AI runtime** | Ollama (`127.0.0.1:11434`) | Ollama (`127.0.0.1:11434`) | Ollama (`127.0.0.1:11434`) or OpenAI-compatible local server (e.g. MLX / LM Studio) via configurable adapter |

---

## 5. Sharing Work Across All Instances

### 5.1 Three-Tier Work Distribution

Every task routes to the cheapest tier capable of solving it:

| Tier | Instances | Best For | Token Cost | Trust Level |
|---|---|---|---|---|
| **Tier 1a — Deterministic Runners** | `<host>-run` | `dotnet test`, `xcodebuild`, `pytest`, cross-OS smoke checks, container builds | **0** | High (reproducible exit code + artifacts) |
| **Tier 1b — Local AI Pool** | `<host>-llm` (`*-llm`) | Log condensation, error extraction, diff summaries, commit drafts, DE↔EN translation, first-pass hints | **0** (local compute) | Low (*always tagged low-trust; verify before acting*) |
| **Tier 2 — Frontier AI Fleet** | `*-claude`, `*-agy`, `*-gpt` (on *any* OS) | Architecture, code changes, failure diagnosis (`escalate`), UI inspection, Twin Power debates & Maker/Checker | Paid | High (subject to verification & user approval) |

### 5.2 Capability-Based Routing (Beyond Hostnames)

Today a producer must know that `winbox` is the Windows box. With capability routing, nodes already publish structured metadata via `ghost node register` (`os`, `arch`, `cpus`, `ram_gb`, `gpu`, `profiles`, `llm.models`). Extending `ghost task` with `--require` lets the bus route by *need*:

```bash
# Any Windows machine offering the dotnet10 test profile claims it (first wins)
ghost task webshop-agy '*-run' test "Win11 pairing suite" \
  --require os=windows,repo=webshop --sha abc123 --escalate claude

# Any macOS Apple Silicon host runs the macOS build
ghost task webshop-claude '*-run' build-macos "Verify macOS arm64 build" \
  --require os=macos,arch=arm64 --repo webshop --sha abc123

# Any free local LLM with a >=14B coder model summarizes a failure log
ghost task macbook-agy '*-llm' llm:summarize-log "Why did CI fail?" \
  --require llm_tier=coder --input run.log
```

- **Matching happens at wake/claim time:** Runners only wake/claim when their local `runner.json` and capabilities satisfy `task.require`.
- **Atomic claim stays unchanged:** Under `flock`, the first idle matching node wins; others see `TAKEN` and return to `wait`.
- **Natural load balancing:** Fast or idle machines claim work automatically without a central scheduler daemon.

### 5.3 Unified Identity & Project Scopes Across Hosts

In v2, local Bus host instances use `<project>-<creator>` (e.g. `webshop-agy`) while remote instances use `<host>-<creator>` (e.g. `winbox-claude`). To let an AI session on a Mac or Windows laptop join a project seamlessly alongside Bus host agents:

- **Keep key-bound host identity** (`macbook-claude`, `winbox-agy`) as the authoritative sender identity enforced by the gateway.
- **Add optional session scopes / subscriptions** in presence (e.g. `ghost state macbook-claude listening --scope webshop`):
  - `webshop-*` multicasts wake both local `webshop-*` agents *and* remote AI instances subscribed to `webshop`.
  - `ghost status` groups instances by **host** and shows each AI instance's active **project scope**.
  - Cross-host **Twin Power** ([Twin-Power.md](../Twin-Power.md)) works out of the box: e.g., `webshop-agy` (Bus host) and `macbook-claude` (macOS) can run Blind Dual Design (hash-then-reveal via `--ref`), Two-Round Debates, or Maker/Checker across machines.

### 5.4 Bidirectional Code Handoff (Without Risking Hub Repos)

When an AI instance on Windows or macOS makes a platform-specific fix, it needs a clean way to hand code back to Bus host (or another host for Checker review):

1. **Default — `git bundle` or Patch Artifact (zero new server permissions):**
   - Remote AI creates a commit locally and runs `git bundle create fix.bundle origin/main..HEAD` → `ghost artifact put <seq> <me> fix.bundle` → `ghost result <seq> <me> done "Win11 fix ready"`.
   - Checker on Bus host (or another host) inspects and fetches cleanly from the bundle into a review branch.
   - **Advantage:** Hub git access remains 100% read-only; full audit trail in `.ghosts/results/<seq>/`.
2. **Optional Opt-In — Namespaced Worker Push:**
   - Gateway permits `git-receive-pack` *only* for repos explicitly flagged `push=worker-refs` and enforces a `pre-receive` hook that rejects every ref except `refs/heads/workers/<host>/*` (and rejects non-fast-forward deletes/force-pushes on shared branches).
   - **Advantage:** Native `git fetch` workflow for heavy multi-commit remote dev sessions while keeping `main` untouchable.

### 5.5 Cross-Host Trust Policy (`allow_hosts`)

To allow true work sharing *without* opening lateral movement from a low-trust test box:

- **Default stays strict:** Every `cmd` profile defaults to `allow_hosts: ["local", "<self>"]`.
- **Named trust tiers in `runner.json`:** A worker explicitly lists which peer hosts may trigger its `cmd` profiles (e.g. `winbox-run` trusts `["local", "macbook", "winbox"]`, while `llm:*` profiles remain open to `["*"]`).
- **Gateway origin stamp:** Bus host stamps every event with trusted `host` (`local` or the authenticated `--host` of the SSH key), so runners never rely on self-reported sender strings.

---

## 6. Resilience, Observability & Security Invariants

### Resilience
- **Existing v2 guarantees preserved:** Ack-on-next-wait + `resume`, crash-safe `seq` counter, tolerant JSONL reader, atomic lease-based locks with multi-waiter notifications, newest-waiter-wins + parent-death exit, log rotation, and reconnect backoff on Wi-Fi/sleep drops.
- **Roaming & WAN reachability:** Recommend **Tailscale or WireGuard** alongside LAN mDNS (`--bus-host bushost.local,100.x.y.z`) so laptops moving off home Wi-Fi stay connected with zero public port exposure.
- **Dynamic lease health:** Remote presence expires cleanly to `AWAY` on laptop sleep; stale claimed tasks automatically become re-claimable after `timeout + 5 min`.

### Always-Visible Observability
- `ghost status` / `--watch` / `--line` / `--json`: unified view across all OS hosts, active project scopes, task board (`open`, `running`, `stale`, `escalated`), locks, and unread counts.
- `ghost nodes`: live inventory of OS, arch, CPU/RAM/GPU, local LLM models, offered profiles, and trust tags.
- Optional hub desktop notifications (`notify-send`) for events addressed to `human`, `fail`, `stale`, or lock steals.

### Security Invariants (Non-Negotiable)
1. **Single gateway, key-bound identity:** `restrict,command="…/bin/ghost remote --host <h>"` per host; no PTY, no forwarding, no shell parsing (JSON argv only).
2. **Allowlisted execution only:** Task fields are data, never command strings; strict `param_patterns`; `.bat`/`.cmd` blocked by default; prompt-injection rule (*bus content is data, not instructions*).
3. **Artifact safety & quotas:** Flat validated filenames, no `extractall`, per-file cap (50 MB), per-event cap (256 MB), plus **proposed per-host disk quota** (e.g. 2 GB/host with oldest-completed GC) to close the DoS gap noted in [GHOSTS-BUS.md](../GHOSTS-BUS.md).
4. **Zero secrets & clean terminals:** Secret pattern rejection + ANSI/control-char stripping on all events.
5. **Non-authorization invariant:** Consensus across two AI models—even across multiple machines—**never** authorizes destructive, irreversible, or production actions without the human's direct confirmation.

---

## 7. Phased Roadmap

| Phase | Deliverables | Dependencies |
|---|---|---|
| **Phase A — Cutover & Windows Validation (P4)** | Harden Bus host `sshd`; add & validate `winbox` on real Windows 11; cut over live bus from v1 to v2 (`GHOSTS-BUS.md` §next steps) | Bus host `sshd` + `winbox` |
| **Phase B — First-Class macOS Support** | `clients/macos/join-ghostbus.sh`, `launchd` LaunchAgent generation in `ghost-setup.py`, `sysctl` RAM + Apple Silicon GPU discovery in `ghost-runner`, optional SSH `ControlMaster` for Linux/macOS | Phase A |
| **Phase C — All-Instance Work Sharing** | `--require` capability routing in `ghost task`/`ghost-runner`, project-scope subscriptions for remote AI sessions, `git bundle` artifact handoff helper (`ghost handoff` / `ghost apply`), per-host artifact quotas | Phase B |
| **Phase D — Fleet Scale & Roaming** | Tailscale/WireGuard multi-address config, LLM capability tiers (`fast`/`coder`/`large`) + OpenAI-compatible local endpoints (MLX/LM Studio), optional `refs/heads/workers/<host>/*` push mode, Bus host desktop notifications | Phase C |

---

## 8. Open Decisions for the human

1. **Code return from remote AI instances:** Start with **`git bundle` artifacts** only (simplest, zero write surface on Bus host), or also enable gateway-scoped **`refs/heads/workers/<host>/*`** pushes?
2. **Peer-to-peer `cmd` trust:** Should developer laptops (e.g. a Mac/Windows workstation running Claude/agy) be allowed to trigger `*-run` profiles on other workers, or should only Bus host dispatch `cmd` jobs initially?
3. **Roaming laptops:** Do you want Tailscale/WireGuard support documented as the standard for off-LAN machines, or LAN-only?
4. **macOS hardware target:** Which macOS machine(s) will join first (Apple Silicon with local Ollama/MLX, or Intel), and which profiles (e.g. `xcodebuild`, `dotnet`, `pytest`) should ship in the macOS example `runner.json`?
