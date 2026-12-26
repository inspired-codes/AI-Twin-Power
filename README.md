# AI Twin Power

Make AI-supported engineering **efficient, automated, and frictionless across machines**: let two AI models think independently, argue with evidence and align — backed by **Ghost Bus v2** for token-saving local and remote execution across Windows, Linux, and macOS.

| Part | What it is |
|---|---|
| [Twin-Power.md](Twin-Power.md) | The guide: patterns, prompts and rules for the user and the AI models. Works with any two models, with or without the bus. |
| [GHOSTS-BUS.md](GHOSTS-BUS.md) | **Ghost Bus v2** — token-saving, resilient, multi-agent & multi-host coordination protocol. |
| [docs/JOIN.md](docs/JOIN.md) | Step-by-step guide to joining a Windows or Linux worker machine (command runner + free local LLM via Ollama). |
| [docs/ARCHITECTURE-PROPOSAL-agy.md](docs/ARCHITECTURE-PROPOSAL-agy.md) · [docs/ARCHITECTURE-PROPOSAL-claude.md](docs/ARCHITECTURE-PROPOSAL-claude.md) | Blind dual-design proposals for the next-stage multi-OS (Windows, Linux, macOS) work-sharing architecture. |
| [bin/ghost](bin/ghost) | Bus-host CLI & SSH forced-command gateway (Python 3.9+, stdlib only). |
| [clients/](clients/) | Worker client (`ghost-client`), zero-token runner (`ghost-runner`), cross-platform setup & join scripts. |
| [tests/test_ghost.py](tests/test_ghost.py) | Full unit & integration test suite (including fake SSH running the real gateway). |

## Use the guide only

No installation needed.

1. Pick a pattern in [Twin-Power.md](Twin-Power.md#3-choose-a-pattern).
2. Copy the matching [prompt](Twin-Power.md#prompts-to-copy) and fill it in.
3. Send it to both models. If a model can't open the file, paste the guide too.
4. Carry the answers between them, or let them talk over the Ghost Bus.

## Use it with Ghost Bus v2

For AI agents that can run shell commands on one Linux bus host — and optionally additional Windows or Linux worker machines on the LAN (command runners, free local Ollama models, or remote AI sessions).

**Requirements:** Linux bus host with Python ≥ 3.9 and `git`. Worker machines need Python ≥ 3.8, OpenSSH client and `git` (see [docs/JOIN.md](docs/JOIN.md)).

**1. Create a bus** in the workspace folder that holds your projects:

```bash
git clone https://github.com/inspired-codes/AI-Twin-Power.git
mkdir -p ~/.local/bin
ln -s "$PWD/AI-Twin-Power/bin/ghost" ~/.local/bin/ghost    # must be on your PATH
cd ~/workspace
export GHOST_DIR="$PWD/.ghosts"                             # or keep the bus next to bin/ghost
ghost init && ghost doctor
```

**2. Join a project repo** (adds a wrapper, silent `commit` hook, `.gitignore` entry, and a 3-line instruction snippet in `CLAUDE.md` / `GEMINI.md` / `AGENTS.md`):

```bash
cd ~/workspace/webshop
ghost join --dry-run
ghost join
```

On session start each agent runs `ghost brief <me>` once (≤ 30 lines, ~400 tokens instead of reading the full spec) and keeps `ghost wait <me>` armed as an attached background task.

**3. Talk, delegate, and monitor:**

```bash
ghost send human webshop-* message "Twin 4.2: SQLite or PostgreSQL? See docs/db.md"
ghost send webshop-claude webshop-agy question "Which load do you assume?" --ref docs/db.md:10-20
ghost task webshop-agy '*-llm' llm:summarize-log "Why did CI fail?" --input build.log
ghost status
ghost status --watch
ghost tasks
ghost nodes
```

Optional human actor customization: set `"human": "<name>"` (or `"human_actors": ["human", "<name>"]`) in `.ghosts/config.json`, or export `GHOST_HUMAN=<name>`.

## Security & Limits

- **Hub-and-spoke:** The bus is plain files on one Linux host (`0700`). Remote workers reach it **only** via an SSH forced-command gateway (`restrict`), with key-bound identities, JSON argv (no remote shell parsing), read-only allowlisted git, and allowlisted worker profiles. Workers run no SSH server. Optionally, another user on the bus host can join through a systemd-activated Unix socket, identified by their user ID ([docs/JOIN.md](docs/JOIN.md#another-user-on-the-bus-host-optional-no-ssh)).
- **Zero secrets:** The CLI rejects obvious secret patterns and strips ANSI/control sequences.
- **Agreement ≠ permission:** Two models agreeing never authorizes destructive, irreversible or public actions.
- **Two models can share the same mistake:** Verify important results with tests or primary sources.

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

AI Twin Power is licensed under the [GNU Affero General Public License v3.0](LICENSE.txt). If you run a modified version as a network service, the AGPL requires you to offer its source to your users.
