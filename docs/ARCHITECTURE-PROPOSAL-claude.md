# Architecture Proposal (Claude): Seats, Profiles, Policy at the Hub

**Author:** Claude (Claude Code session `9607f45d`), 2026-12-01.
**Status:** proposal, nothing implemented. It builds on Ghost Bus v2 as committed in `c6e0174`.
**Independence note (Twin-Power rule 14):** the human asked me to take the question, intention and goal from `docs/ARCHITECTURE-PROPOSAL.md` and then design my own answer. I read that proposal once to do this, so I am not fully blind to its solutions. Everything below comes from first principles and from checks of the v2 code and the live bus. Each claim is tagged *verified*, *inferred* or *guess*.

---

## 1. Question, intention, goal

| | |
|---|---|
| **Question** | How should the Ghost Bus grow from "Bus host sends tests to one Windows worker" into a fabric where **every AI session, command runner and local model on any joined machine (Windows, Linux, macOS)** can share work? |
| **Intention** | Use everything that is available: other operating systems and their toolchains, free local compute, and AI sessions wherever they run. Paid models should spend tokens only on judgment. All of this without giving up what v2 earned: security, resilience, visible status and easy setup. |
| **Goal** | 1. Any OS can join, including macOS. 2. Any AI session on any machine can give, take and review work, including Twin-Power pairs across machines. 3. Work goes to whoever *can* do it, not to a hardcoded hostname. 4. Code made on a remote machine comes back safely. 5. Free compute is pooled. 6. The v2 invariants still hold: one hub, no inbound ports on workers, identity bound to keys, and the bus never authorizes anything. |

---

## 2. Facts this design rests on

| # | Fact | Evidence | Tag |
|---|---|---|---|
| F1 | A runner skips a multicast task whose profile it doesn't offer, and claims one whose profile it offers (first claim wins). | `clients/ghost-runner:174-194` | verified |
| F2 | So the **profile name already works as a capability**: `ghost task me '*-run' test:win …` reaches only machines that offer `test:win`. | follows from F1 | inferred |
| F3 | Remote identity is fixed to `<host>-<creator>`. The project field of a remote event becomes the host name, so `winbox-claude` can never act as `webshop-claude`. | `bin/ghost:545`, gateway identity binding | verified |
| F4 | Who may trigger a `cmd` profile is decided **on each worker** (`allow_hosts` in its `runner.json`). The hub doesn't know these rules. | `ghost-runner:176`, `runner.example.json` | verified |
| F5 | The sender of any event may attach artifacts to it. A remote AI can therefore publish files (positions, patches) without write access to any repo. | `bin/ghost:1353-1357` | verified |
| F6 | There is **no wake budget or loop guard**. Two AIs can wake each other without limit. | no such code in `bin/ghost` | verified |
| F7 | Live v1 bus, 2026-10-22 → 11-30: 369 events. Peak 17 wake events per hour for one instance. Up to **162 consecutive events between AIs without the human**. | aggregate count, `.ghosts/bus.jsonl` (read-only) | verified |
| F8 | Today there are 2 machines (Bus host, winbox), and only two AIs talk on the bus. A Mac or a third machine isn't confirmed. | conversations, `remote.json` | verified / *guess* that more will come |
| F9 | Remote calls cannot write git (`git-receive-pack` denied). Remote sessions cannot take the human identity `human`. | gateway, tests | verified |

F7 matters: **long autonomous stretches are normal and wanted**. A loop guard that counts hops per thread would break real work. A guard has to measure *rate* and *cost*, not depth.

---

## 3. The idea in one paragraph

Keep the single hub. Make **three things explicit that v2 handles implicitly**:
1. **Who someone is** (a *seat*, bound to a key on the hub).
2. **What a machine can do** (its *profiles*: these already are capabilities).
3. **Who may ask whom for what** (*policy*, stored and enforced on the hub instead of scattered over workers).

Add two safety rails that any-to-any work needs and v2 lacks: a **wake budget** against token burn, and a **code quarantine** for changes that come back. OS support becomes a packaging concern (one adapter per OS), not an architecture concern.

```mermaid
flowchart LR
    subgraph Hub["Bus host: hub (unchanged core)"]
        BUS[("bus.jsonl · seq · locks · results")]
        POL["policy.json<br/>seats · dispatch rules · budgets"]
        GW["gateway<br/>identity → seat · policy check · budget"]
        GW --> POL
        GW --> BUS
        Q["refs/ghost/&lt;seq&gt;/*<br/>code quarantine"]
    end
    subgraph Any["any joined machine (Win · Linux · macOS)"]
        S1["seat: webshop-claude"]
        R1["&lt;host&gt;-run · profiles = capabilities"]
        L1["&lt;host&gt;-llm"]
    end
    S1 & R1 & L1 -- "ssh, key → seats" --> GW
    S1 -. "handoff: git bundle as artifact" .-> Q
```

---

## 4. Decisions

Each decision uses the Twin-Power form: claim, evidence, what would change my mind.

### D1: Keep one hub on Bus host, plus a backup instead of hub portability

- **Claim:** `flock` on one machine gives linearizable `seq`, claims and locks for free. Every distributed alternative costs far more than it adds at 2–5 machines.
- **Addition:** a nightly copy of `.ghosts/` (small, plain files) to a second machine, plus `ghost doctor --restore` on another host. This covers a dead Bus host without running a second live hub.
- **Would change my mind:** Bus host being down often enough that work stops. Today that is a *guess*, nobody has measured it.

### D2: Identity = seats bound to keys (replaces the `<host>-<creator>` rule)

- **Claim:** the real need behind "any-to-any" is that a session on the Mac **is** `webshop-claude`. It is a project member that happens to run elsewhere, not a guest called `macbook-claude` (F3).
- **Design:**
  - `policy.json → hosts.<h>.seats`: a list of instance names or patterns this key may speak as, for example `["webshop-claude", "winbox-*"]`.
  - The gateway accepts an identity only if it matches a seat of the calling key. Local Bus host sessions keep an implicit seat for everything, as today.
  - The `host` stamp (it exists already) shows *where* a seat is active: `webshop-claude @winbox` in `ghost status`.
  - One seat is active in one place at a time. The existing "newest waiter wins" rule applies across hosts too, and the takeover is logged.
  - The project field becomes the seat's scope, so project multicasts (`webshop-*`) reach remote seats without new subscription machinery.
- **Why not subscriptions:** a session that is subscribed to a project but speaks under a host name produces two names for one actor and a second addressing rule. Seats keep a single rule: the name *is* the role.
- **Would change my mind:** needing **two sessions of the same creator on one project at the same time** (two Claudes on webshop). Then the creator part needs an index (`claude2`), which the v1 name pattern doesn't allow today.

### D3: Capability = profile; no `--require` language for now

- **Claim:** F1/F2 already give capability routing. A profile name states a capability (`test:win`, `build:mac`, `llm:summarize-log`) and the machine that offers it claims it. A separate requirement language (`os=…,arch=…`) would be a second matching system beside the profile, and the two could disagree.
- **Design:**
  - A naming convention `<verb>:<platform>[:<variant>]`, with `ghost nodes` showing which machine offers what.
  - For local models, a profile is only offered if the local model is good enough for it (`min_model` per profile in `runner.json`). Model "tiers" are then also just profiles.
  - `ghost task` warns when **no** registered node offers the profile, so a typo doesn't leave a task waiting until its TTL.
- **Would change my mind:** more than about 5 machines with overlapping profiles where the choice really depends on hardware (GPU memory, CPU count). Then add `--prefer` for ranking, not `--require` for filtering.

### D4: Dispatch policy lives on the hub, with the worker's check as a second layer

- **Claim:** with any-to-any, the question "may machine A make machine B run commands?" is the core security decision. Today each worker answers it in its own `runner.json` (F4), and the human can't see the whole picture in one place.
- **Design:**
  - `policy.json → dispatch`: rules such as `{"from": "winbox", "to": "*-run", "profiles": ["test:*"]}`.
  - The gateway checks the rules **when a task is created**, so a forbidden task never reaches the bus.
  - The worker's `allow_hosts` stays as a second, local check, so a compromised hub config alone can't open a worker.
  - Defaults:
    - Bus host may dispatch everything.
    - Remote seats may dispatch `llm:*` and anything to their **own** host.
    - Everything else needs a rule.
  - `ghost policy show` prints the matrix.
- **Would change my mind:** if the two layers turn out to drift in practice and confuse more than they protect. Then I'd keep the hub rule and generate `allow_hosts` from it.

### D5: Code comes back as a git bundle into a quarantine, never by push

- **Claim:** a remote AI's fix must reach Bus host with no new write path into repos (F9 stays true).
- **Design:**
  - `ghost handoff <seq> <me> <range>` makes `git bundle` → artifact on the seat's own event (F5) → `done "fix ready" --ref artifact:<seq>/fix.bundle`.
  - On Bus host, `ghost fetch <seq>` imports it into `refs/ghost/<seq>/*`, verifies that the commits sit on a known base, and shows `git log --stat`.
  - Merging stays a normal Maker or the human action under the repo lock, never automatic.
  - Bundles count against a **per-host artifact quota**, which also closes the open quota point in WORKLOG.
- **Would change my mind:** remote sessions doing long, multi-day development with many commits. Then a forge branch (GitHub PR) is the better channel and the bus only carries the pointer.

### D6: Wake budget per paid seat (new safety rail)

- **Claim:** any-to-any multiplies the number of agents that can wake each other, and every wake of a paid seat costs tokens (F6). A runaway exchange between two AIs is the Twin-Power "endless debate" failure, carried out by machines.
- **Design:**
  - The hub counts wake deliveries per paid seat per hour, by origin (AI, runner, the human).
  - Up to the soft limit, nothing changes.
  - Above it, events from **AI origins** are still stored but delivered as one digest event every 15 minutes. the human and runner results always pass.
  - Above the hard limit, the hub sends one `question` to `human` and holds further AI-to-AI wakes for that seat until he answers.
  - `ghost status` shows wakes per hour for each seat.
- **Thresholds** come from F7: peak 17 per hour, so start at **soft 40 / hard 120 per hour**, configurable, and measure again after P4.
- **Would change my mind:** a month of v2 data showing no rate above roughly 25 per hour across several hosts. Then the guard is just a status warning.

### D7: Operating systems are adapters, and "supported" means tested on real hardware

- **Claim:** OS differences sit in setup and discovery: autostart, hardware facts, PATH shims. The bus, the client and the runner are already plain Python (verified).
- **Design:**
  - `ghost-setup.py` gets an adapter interface with 4 functions: `install_autostart`, `remove_autostart`, `discover`, `install_shim`.
  - There is one adapter each for Windows, Linux (systemd user) and macOS (launchd).
  - An OS counts as **supported only after one real join passes `ghost doctor` on that OS**. Windows isn't there yet either.
- **Order:** finish Windows on winbox first (P4). Add macOS when a Mac actually joins (F8: not confirmed).
- **Would change my mind:** nothing really. This is mostly about order, and it saves building an untested third adapter.

### D8: Network: addresses, not topology

- **Claim:** the client already accepts several bus-host addresses. Roaming laptops only need one more reachable address, for example from an overlay VPN (Tailscale/WireGuard).
- **Design:**
  - LAN stays the default.
  - An overlay address is an optional entry in `--bus-host`.
  - The `sshd` firewall allows LAN plus overlay, never the public internet.
- **Would change my mind:** a requirement to join machines outside the human's control. That would be a different trust model and a different proposal.

### D9: The human seat stays on the hub

- **Claim:** `human` carries authority: escalations, closing any task, the cost of a wrong "yes". Remote calls can't take it today (F9), and that should stay so by default.
- **Design:**
  - Remote machines get **read** views for the human (`ghost status --watch` on the client, which the gateway denies today).
  - A remote `human` seat is possible only with a separate key that is marked `human` in `policy.json`. A hardware-backed key (`sk-ssh-ed25519`) is recommended *(guess: whether the human has a FIDO key)*.
- **Would change my mind:** the human wanting to steer the fleet mainly from a laptop away from Bus host.

---

## 5. What changes in code (estimate)

| Area | Change | Size |
|---|---|---|
| `bin/ghost` gateway | identity → seat match, dispatch policy check on `task`, `policy show` | medium |
| `bin/ghost` delivery | wake budget counters, digest delivery, `status` column | medium |
| `bin/ghost` + client | `handoff` / `fetch` (bundle, quarantine refs, base check), per-host quota | medium |
| `bin/ghost` task | warning when no node offers the profile | small |
| `ghost-runner` | `min_model` gate for `llm:*` profiles | small |
| `ghost-setup.py` | OS adapter interface; macOS adapter later | small, then medium |
| Gateway | read-only `status --watch` for remote clients | small |
| `policy.json` | new file; `remote.json` hosts move into it (migration in `ghost doctor --fix`) | small |

The v2 event format stays compatible. Every new rule has a default that behaves exactly like v2.

---

## 6. Phases with exit criteria

| Phase | Content | Done when |
|---|---|---|
| **0. Make v2 real** | P4 cutover, `sshd`, winbox joined on real Windows | one `test:win` task runs green from Bus host on winbox. **Measure** wakes per hour and task counts for 2 weeks. |
| **1. Seats + policy + budget** | D2, D4, D6, D9 read views | a session on winbox works as `webshop-claude`; a forbidden task is refused at the gateway; the budget digest is triggered in a test. |
| **2. Code return** | D5 + quotas | a Windows fix travels winbox → bundle → quarantine → reviewed merge on Bus host. |
| **3. More machines** | D7 adapters, macOS when a Mac exists, D8 overlay address | a third machine joins in under 10 minutes and passes `ghost doctor`. |
| **4. Only if measured** | D3 `--prefer`, D1 restore drill | data from phases 0–3 shows the need. |

---

## 7. Risks and what I'm unsure about

- **Seats vs. habits** (*inferred*): agents and the human are used to `winbox-claude`. Seats allow both forms, so nothing breaks, but there are now two ways to name a remote AI.
- **Budget thresholds** (*guess*): based on 40 days with two agents on one machine. Phase 0 measurement is what makes them real.
- **Bundle base check** (*inferred*): a bundle needs its prerequisite commits on Bus host. If the remote worked on an unpushed base, the import fails. The error message must say exactly which commit is missing.
- **Two policy layers** (D4) can confuse. `ghost policy show` must also show the effective worker rules (runners report them in `ghost nodes`).
- **Not addressed on purpose:** machines outside the human's control, several humans, internet-facing hubs. Each would change the trust model.

---

## 8. Decisions for the human

1. **Seats (D2):** should a session on another machine be able to act as a project member (`webshop-claude @winbox`)?
2. **Dispatch defaults (D4):** remote seats may dispatch only `llm:*` and to their own host, everything else by explicit rule. Agreed?
3. **Wake budget (D6):** a digest above 40 per hour and a stop with a question to you above 120 per hour. Agreed, or warnings only?
4. **Code return (D5):** bundle + quarantine as the only channel, or also GitHub branches for long remote work?
5. **Is a Mac or a third machine actually planned?** It decides whether phase 3 is near or far.
