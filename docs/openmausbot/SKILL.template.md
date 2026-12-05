---
name: loop-roster
description: "Manage Allocate Loop / EmployeeOnlineHealth shifts, leave balances, duty requests, bank shifts, shift swaps, notices, iCal exports, and strict draft-first mutations via loopctl --json."
---

# Loop — `loopctl` Command Playbook

Run all commands from `{{WORKSPACE_DIR}}` with `--json` so responses follow the machine-readable envelope (`{"ok": true, "data": ...}` or `{"ok": false, "error_code": "...", "message": "...", "hint": "..."}`).

```bash
PYTHONPATH={{WORKSPACE_DIR}} LOOP_DATA_DIR={{WORKSPACE_DIR}}/data python3 -m loopctl <command> --json
```

If any command returns `"error_code": "AUTH_REQUIRED"`, **stop immediately** and instruct the user to run `loopctl auth login` to authenticate in the headed browser window.

## 1. Authentication & Sync
- Check session status: `loopctl auth status --json`
- Interactive login (headed browser): `loopctl auth login --json`
- Clear saved browser session: `loopctl auth logout --json`
- Sync all or a single scope: `loopctl sync [--scope all|roster|leave|requests|bank|swaps|notices] --json`

## 2. Read-Only Queries & Briefings
- List shifts: `loopctl roster list [--from YYYY-MM-DD --to YYYY-MM-DD] --json`
- Show shift details: `loopctl roster show <SHIFT_ID> --json`
- View recent roster changes: `loopctl roster diff --json`
- Export shifts to iCal: `loopctl roster export --format ics [--out ./shifts.ics] --json`
- Leave balance & requests: `loopctl leave balance --json`, `loopctl leave list --json`
- Duty & unavailability requests: `loopctl requests list --json`
- Available bank shifts: `loopctl bank list [--from YYYY-MM-DD --to YYYY-MM-DD] --json`
- Shift swaps: `loopctl swaps list --json`
- Notices: `loopctl notices list [--unread] --json`, `loopctl notices show <NOTICE_ID> --json`
- Briefings: `loopctl briefing morning|weekly|watch --json`
- Audit log: `loopctl audit list [--limit 20] --json`

## 3. Two-Step Preview-Then-Approve Flow (Mutations)
Never mutate portal state directly. Always follow this exact two-step flow:

### Step 1: Create Local Draft & Preview
- Request leave: `loopctl leave draft-request --start YYYY-MM-DD --end YYYY-MM-DD [--notes "..."] --json`
- Cancel leave: `loopctl leave draft-cancel <LEAVE_ID> --json`
- Request preferred shift: `loopctl requests draft-shift --date YYYY-MM-DD --preference "..." [--notes "..."] --json`
- Request unavailability: `loopctl requests draft-unavailability --start YYYY-MM-DD --end YYYY-MM-DD [--notes "..."] --json`
- Book bank shift: `loopctl bank draft-book <BANK_SHIFT_ID> --json`
- Request shift swap: `loopctl swaps draft-request --my-shift <SHIFT_ID> --target <TARGET_ID> [--notes "..."] --json`
- Respond to swap: `loopctl swaps draft-respond <SWAP_ID> --decision accept|decline --json`

Present the returned Draft ID (`A-xxx`, `R-xxx`, `B-xxx`, `S-xxx`) and human-readable `preview` to the user and wait for explicit confirmation.

### Step 2: Approve & Execute (Only After Explicit User Confirmation)
```bash
loopctl drafts approve <DRAFT_ID> --json
loopctl drafts execute <DRAFT_ID> --json
```
If the user declines, run:
```bash
loopctl drafts reject <DRAFT_ID> --reason "..." --json
```
