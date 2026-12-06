# loopctl

Local-first CLI, SQLite state store, and Strict Draft-First automation engine for **Allocate Loop / EmployeeOnlineHealth**, designed for both standalone terminal use and **OpenMausBot** integration.

## Architecture

```
loopctl/
├── config.py              # Environment + data/config.json loader (LOOP_PORTAL_MODE, LOOP_TENANT, paths, transport)
├── models.py              # Domain entities, enums, and LoopError hierarchy
├── store.py               # SQLite store (WAL mode, action drafts, append-only audit log)
├── guardrails.py          # Strict Draft-First validation, idempotency keys, approval gates
├── diff.py                # RosterDiff computation + morning/weekly/watch briefings
├── ical.py                # Pure-Python RFC 5545 (.ics) exporter for Shift records
├── service.py             # LoopService façade coordinating store, guardrails, diff, and transport
├── cli.py                 # Machine-readable --json CLI entrypoint
└── transport/
    ├── base.py            # LoopTransport protocol + deterministic MockLoopTransport
    ├── selectors.py       # Default Loop SPA / EmployeeOnlineHealth routes & selectors + local override merge
    ├── redactor.py        # Deterministic PII redaction for `loopctl inspect` snapshots
    └── playwright_driver.py # Lazy-imported Playwright driver with isolated persistent profile
```

- **Zero mandatory runtime dependencies**: Core domain, SQLite store, diffing, iCal export, `MockLoopTransport`, and all unit tests run on Python 3.11+ standard library only.
- **Optional browser automation**: `playwright>=1.49` is only imported lazily inside `playwright_driver.py` methods when `LOOP_TRANSPORT=playwright` is used.

## Quick Start

### 1. Run with Mock Transport (Zero Browser / Zero Credentials)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

export LOOP_TENANT=DEMO_TENANT
export LOOP_TRANSPORT=mock

loopctl sync --json
loopctl roster list --json
loopctl briefing morning --json
```

### 2. Configure for Live Allocate Loop (`playwright`)

Install the optional browser dependency:

```bash
pip install -e ".[browser]"
playwright install chromium
```

By default, `loopctl` uses `portal_mode="loop"` (the RLDatix Loop SPA at `https://web.loop.allocate-cloud.co.uk/loop`), where `LOOP_TENANT` is optional:

```bash
export LOOP_TRANSPORT=playwright
```

For legacy EmployeeOnlineHealth portals (`/EmployeeOnlineHealth/EXAMPLE_TENANT/...`), set `LOOP_PORTAL_MODE=eoh` and provide your organisation's `LOOP_TENANT`:

```bash
export LOOP_PORTAL_MODE=eoh
export LOOP_TENANT=EXAMPLE_TENANT
export LOOP_TRANSPORT=playwright
```

Or persist settings in `./data/config.json` (gitignored):

```json
{
  "portal_mode": "loop",
  "tenant": "EXAMPLE_TENANT",
  "transport_mode": "playwright"
}
```

## Calibration Workflow (`auth login` & `inspect`)

Allocate Loop / EmployeeOnlineHealth portals vary slightly across trusts and tenants. Use the two-step calibration workflow before relying on live selectors:

1. **Authenticate interactively**:
   ```bash
   loopctl auth login [--timeout SECONDS] [--channel CHROME_OR_MSEDGE] --json
   ```
   This opens a native Google Chrome window (defaulting to `https://web.loop.allocate-cloud.co.uk/loop` in `loop` mode, or `EmployeeOnlineHealth/EXAMPLE_TENANT/Roster/AnnualLeave` in `eoh` mode) using an isolated persistent profile under `./data/chrome-profile`. Sign in manually (including any SSO/2FA), then quit Chrome with `Cmd+Q` (on macOS) so `loopctl` can verify the saved session headlessly.

2. **Capture redacted DOM & XHR snapshots**:
   ```bash
   loopctl inspect --pages all --out ./inspect_output --json
   ```
   `loopctl inspect` visits the portal pages headlessly, captures DOM structure and XHR endpoint metadata, and passes all output through `redactor.py` (masking tenant slugs, emails, phone numbers, 10-digit NHS/employee numbers, cookies/tokens, and free-text notes) before writing to `./inspect_output/`.

3. **Override selectors locally (if needed)**:
   Create `./data/selectors.local.json` (or set `LOOP_SELECTORS_PATH`) to override any route or CSS/ARIA selector without modifying tracked source files.

## CLI Reference

All commands support `--json`, returning `{"ok": true, "data": ...}` on success or `{"ok": false, "error_code": "...", "message": "...", "hint": "..."}` with a non-zero exit code on error.

| Group | Commands |
| :--- | :--- |
| **Auth** | `loopctl auth login [--timeout SECONDS] [--channel CHROME_OR_MSEDGE] \| status \| logout` |
| **Sync** | `loopctl sync [--scope all\|roster\|leave\|requests\|bank\|swaps\|notices]` |
| **Roster** | `loopctl roster next \| list [--from YYYY-MM-DD --to YYYY-MM-DD] \| show <id> \| diff \| export --format ics [--out file.ics]` |
| **Leave** | `loopctl leave balance \| list \| draft-request --start YYYY-MM-DD --end YYYY-MM-DD [--notes ...] \| draft-cancel <leave_id>` |
| **Requests** | `loopctl requests list \| draft-shift --date YYYY-MM-DD --preference ... [--notes ...] \| draft-unavailability --start YYYY-MM-DD --end YYYY-MM-DD [--notes ...]` |
| **Bank** | `loopctl bank list [--from YYYY-MM-DD --to YYYY-MM-DD] \| draft-book <bank_shift_id>` |
| **Swaps** | `loopctl swaps list \| draft-request --my-shift <id> --target <id> [--notes ...] \| draft-respond <swap_id> --decision accept\|decline` |
| **Notices** | `loopctl notices list [--unread] \| show <notice_id>` |
| **Drafts** | `loopctl drafts list [--status pending] \| show <draft_id> \| approve <draft_id> \| reject <draft_id> [--reason ...] \| execute <draft_id>` |
| **Briefings** | `loopctl briefing morning \| weekly \| watch` |
| **Audit** | `loopctl audit list [--limit 20]` |
| **Inspect** | `loopctl inspect [--pages all\|roster\|leave\|requests\|bank\|swaps\|notices] [--out ./inspect_output]` |

## Troubleshooting

- **Human-check / CAPTCHA box**: Because `loopctl auth login` opens your real Google Chrome binary without automation flags, you can complete any human verification checkbox normally before quitting Chrome with `Cmd+Q`.
- **Google "This browser or app may not be secure"**: Ensure you are running `loopctl auth login` (which launches native Google Chrome) rather than an automated Chromium window.
- **Custom Chrome location (`LOOP_CHROME_PATH`)**: If Google Chrome is installed in a non-standard location, set `LOOP_CHROME_PATH=/path/to/chrome` (or `"chrome_path"` in `config.json`).
- **macOS "Chrome Safe Storage" Keychain prompt**: When `loopctl` verifies or syncs headlessly after login, macOS may prompt for Keychain access to `Chrome Safe Storage`. Click **Allow** (or **Always Allow**) so headless Chrome can decrypt the saved session cookies.
- **Command timeout (`LOOP_COMMAND_TIMEOUT`)**: Set `LOOP_COMMAND_TIMEOUT` (in seconds) to override the default per-command transport timeout when portal pages are slow to respond.

### Structured Error Codes (`--json`)

When a command fails with `--json`, `loopctl` returns `"ok": false` with one of the following `error_code` values plus `message` and `hint`:

- `AUTH_REQUIRED`: No valid session; run `loopctl auth login`.
- `SCRAPE_EMPTY`: Portal page loaded but extracted no records (check selectors or run `loopctl inspect`).
- `NO_ROSTER_DATA`: Local store has no roster data; run `loopctl sync --scope roster --json`.
- `TRANSPORT_TIMEOUT`: Portal or browser operation exceeded `LOOP_COMMAND_TIMEOUT`.
- `TRANSPORT_ERROR`: Browser/network transport error.
- `INTERNAL_ERROR`: Unexpected internal failure.

## Privacy & Safety Guarantees

- **Strict Draft-First**: No portal mutation can execute without first creating a local `ActionDraft` (`PENDING_APPROVAL`), obtaining explicit approval (`loopctl drafts approve <ID>`), and passing `DraftGuardrails.assert_executable()`.
- **Local-Only Runtime State**: SQLite databases (`*.db`), browser profiles (`data/browser-profile`), `.env`, `config.local.json`, `selectors.local.json`, and `inspect_output/` are excluded in `.gitignore`.
- **Automated Hygiene Gate**: `tests/test_privacy_hygiene.py` scans the repository to ensure zero personal filesystem paths, zero real emails/phone/NHS numbers, zero database/browser-profile artifacts, and zero hardcoded non-placeholder tenant slugs.

## OpenMausBot Integration

Ready-to-use sanitized templates are provided under [`docs/openmausbot/`](docs/openmausbot/):
- [`SOUL.template.md`](docs/openmausbot/SOUL.template.md) — Bot persona, Strict Draft-First rules, and `AUTH_REQUIRED` handoff.
- [`SKILL.template.md`](docs/openmausbot/SKILL.template.md) — Intent-to-`loopctl --json` command playbook and 2-step preview-then-approve flow.
- [`routines.template.json`](docs/openmausbot/routines.template.json) — Scheduled routines for Morning Roster Briefing, Weekly Sunday Lookahead, and Shift-Change & Notice Watcher.

See [`docs/ubiquitous-language.md`](docs/ubiquitous-language.md) for the canonical domain dictionary.

## Testing

```bash
python3 -m unittest discover -s tests -v
```
