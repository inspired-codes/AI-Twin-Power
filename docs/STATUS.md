# Project Status

**Updated:** 2026-12-26

## Current State

- **Single consolidated repo:** Twin Power guide ([Twin-Power.md](../Twin-Power.md)) and Ghost Bus v2 ([GHOSTS-BUS.md](../GHOSTS-BUS.md)) are unified in `AI-Twin-Power`.
- **Ghost Bus v2 (P0–P3 implemented & tested):**
  - Bus-host CLI & SSH forced-command gateway: [bin/ghost](../bin/ghost) (Python 3.9+, stdlib only, configurable `human` / `human_actors` / `project_aliases`).
  - Worker client, zero-token command & local-LLM runners, and cross-platform setup scripts: [clients/](../clients/), [docs/JOIN.md](JOIN.md).
  - Test suite: [tests/test_ghost.py](../tests/test_ghost.py) — **67/67 tests passing** (including fake-SSH gateway round trips, lock waiter queue, safe `ghost join`, custom human actor, and mock Ollama runner).
- **Live v1 → v2 cutover (P4):** Completed on Bombus; v1 bash binary and `V1InteropTests` retired.
- **Optional local socket broker** (branch `feature/socket-broker`, not yet merged or installed): another user on the bus host joins through a systemd-activated Unix socket, identified by user ID. See [GHOSTS-BUS.md §9.4](../GHOSTS-BUS.md) and [docs/JOIN.md](JOIN.md#another-user-on-the-bus-host-optional-no-ssh).
- **Fix on the same branch:** a remote `wait` without `--ack` no longer drops an undelivered batch (also affects the SSH gateway on `main`).
- **Next-stage multi-OS architecture proposals (Blind Dual Design):**
  - [ARCHITECTURE-PROPOSAL-agy.md](ARCHITECTURE-PROPOSAL-agy.md)
  - [ARCHITECTURE-PROPOSAL-claude.md](ARCHITECTURE-PROPOSAL-claude.md)
  - Both written independently; not yet challenged or merged.

## Untested / Pending

- **Socket broker:** not reviewed; not tried with a real second user, as an installed service or under SELinux. No read filter: a registered user can read the whole bus.
- **Real Windows worker test:** `clients/windows/Join-GhostBus.ps1`, `HKCU\...\Run` autostart, `pythonw` / `CREATE_NO_WINDOW`, and Git Bash shim are untested on a real Windows machine.
- **macOS onboarding:** `macos/join-ghostbus.sh`, `launchd` LaunchAgent, and `sysctl`/Metal discovery are proposed in the architecture docs, not yet implemented.

## Resume Here Next Session

1. Review the socket broker (identity check and request reading first), merge `feature/socket-broker`, then generate the units from the permanent checkout, install them and send a first message from the second account.
2. Run a **Twin Power challenge & merge** (pattern 4.1 steps 4–5 / 4.2) on [ARCHITECTURE-PROPOSAL-agy.md](ARCHITECTURE-PROPOSAL-agy.md) and [ARCHITECTURE-PROPOSAL-claude.md](ARCHITECTURE-PROPOSAL-claude.md) to produce one unified multi-OS architecture spec.
3. Prepare the bus host (`sshd` hardening per [docs/JOIN.md §1](JOIN.md#1-bus-host-one-time-preparation)) and run the first real Windows worker join test.
4. Implement the agreed next-stage milestones (macOS support, cross-instance work sharing).
