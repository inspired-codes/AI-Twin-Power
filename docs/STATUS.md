# Project Status

**Updated:** 2026-12-01

## Current State

- **Single consolidated repo:** Twin Power guide ([Twin-Power.md](../Twin-Power.md)) and Ghost Bus v2 ([GHOSTS-BUS.md](../GHOSTS-BUS.md)) are unified in `AI-Twin-Power`.
- **Ghost Bus v2 (P0–P3 implemented & tested):**
  - Bus-host CLI & SSH forced-command gateway: [bin/ghost](../bin/ghost) (Python 3.9+, stdlib only, configurable `human` / `human_actors` / `project_aliases`).
  - Worker client, zero-token command & local-LLM runners, and cross-platform setup scripts: [clients/](../clients/), [docs/JOIN.md](JOIN.md).
  - Test suite: [tests/test_ghost.py](../tests/test_ghost.py) — **56/56 tests passing** (including fake-SSH gateway round trips, lock waiter queue, safe `ghost join`, custom human actor, and mock Ollama runner).
- **Next-stage multi-OS architecture proposals (Blind Dual Design):**
  - [ARCHITECTURE-PROPOSAL-agy.md](ARCHITECTURE-PROPOSAL-agy.md)
  - [ARCHITECTURE-PROPOSAL-claude.md](ARCHITECTURE-PROPOSAL-claude.md)
  - Both written independently; not yet challenged or merged.

## Untested / Pending

- **Real Windows worker test:** `clients/windows/Join-GhostBus.ps1`, `HKCU\...\Run` autostart, `pythonw` / `CREATE_NO_WINDOW`, and Git Bash shim are untested on a real Windows machine.
- **macOS onboarding:** `macos/join-ghostbus.sh`, `launchd` LaunchAgent, and `sysctl`/Metal discovery are proposed in the architecture docs, not yet implemented.
- **Live v1 → v2 cutover (P4):** Deferred until the first real Windows machine is prepared and tested.

## Resume Here Next Session

1. Run a **Twin Power challenge & merge** (pattern 4.1 steps 4–5 / 4.2) on [ARCHITECTURE-PROPOSAL-agy.md](ARCHITECTURE-PROPOSAL-agy.md) and [ARCHITECTURE-PROPOSAL-claude.md](ARCHITECTURE-PROPOSAL-claude.md) to produce one unified multi-OS architecture spec.
2. Prepare the bus host (`sshd` hardening per [docs/JOIN.md §1](JOIN.md#1-bus-host-one-time-preparation)) and run the first real Windows worker join test.
3. Implement the agreed next-stage milestones (macOS support, cross-instance work sharing, cutover P4).
