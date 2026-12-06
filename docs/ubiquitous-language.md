# Ubiquitous Language

Canonical domain dictionary for **loopctl** (Allocate Loop / EmployeeOnlineHealth local-first CLI and OpenMausBot integration).

## Core Entities

| Term | Definition |
| :--- | :--- |
| **Portal Mode** | Selects the target portal architecture: `loop` (default, RLDatix Loop SPA at `https://web.loop.allocate-cloud.co.uk/loop`, where `LOOP_TENANT` is optional) or `eoh` (legacy `LOOP_PORTAL_MODE=eoh` at `/EmployeeOnlineHealth/EXAMPLE_TENANT/...`, where `LOOP_TENANT` is required). |
| **Tenant** | The healthcare organisation slug in legacy EmployeeOnlineHealth URLs (`EmployeeOnlineHealth/EXAMPLE_TENANT/...`). Optional in default `portal_mode="loop"`; required when `LOOP_PORTAL_MODE=eoh`. Configured via `LOOP_TENANT` or `data/config.json`. Never hardcoded in source control; docs and tests use `EXAMPLE_TENANT` or `DEMO_TENANT`. |
| **Shift** | A rostered duty on the user's schedule (e.g. Early, Late, Night, Long Day) with start/end timestamps, ward/location, role, and shift identifier. |
| **RosterDiff** | A computed comparison between previously synced `Shift` records and newly synced `Shift` records, classified by `DiffKind` (`ADDED`, `REMOVED`, `MODIFIED`). |
| **LeaveBalance** | Annual leave entitlement summary (total allowance, booked, pending, remaining hours/days) for a leave year. |
| **LeaveRequest** | A booked, pending, cancelled, or rejected annual leave entry (`LeaveStatus`: `BOOKED`, `PENDING`, `CANCELLED`, `REJECTED`). |
| **DutyRequest** | A roster preference or unavailability submission (`DutyRequestKind`: `PREFERRED_SHIFT`, `DAY_OFF`, `UNAVAILABILITY`). |
| **BankShift** | An available extra/bank shift advertised on the portal that can be requested or booked. |
| **ShiftSwap** | A peer-to-peer shift exchange proposal (`SwapStatus`: `OPEN`, `ACCEPTED`, `DECLINED`, `CANCELLED`). |
| **Notice** | An operational message, roster publication alert, or announcement published in the portal's notices feed. |
| **ActionDraft** | A locally queued, unexecuted mutation (`DraftActionType`: `LEAVE_REQUEST`, `LEAVE_CANCEL`, `DUTY_REQUEST`, `BANK_BOOK`, `SWAP_REQUEST`, `SWAP_RESPOND`). Enforces Strict Draft-First guardrails (`DraftStatus`: `PENDING_APPROVAL`, `APPROVED`, `EXECUTED`, `REJECTED`, `FAILED`) with a deterministic idempotency key and human-readable preview. |
| **AuditEntry** | An append-only log record in SQLite (`audit_log`) capturing every sync, draft creation, approval, rejection, execution, and auth event. |

## Draft ID Prefixes

| Prefix | Action Types |
| :--- | :--- |
| `A-xxx` | `LEAVE_REQUEST`, `LEAVE_CANCEL` |
| `R-xxx` | `DUTY_REQUEST` |
| `B-xxx` | `BANK_BOOK` |
| `S-xxx` | `SWAP_REQUEST`, `SWAP_RESPOND` |

## Error Codes

| Code | Meaning |
| :--- | :--- |
| `AUTH_REQUIRED` | Browser session is missing or expired; user must run `loopctl auth login`. |
| `CONFIG_REQUIRED` | Required configuration (such as `LOOP_TENANT` when `LOOP_PORTAL_MODE=eoh`) is missing. |
| `GUARDRAIL_VIOLATION` | Draft validation or execution guardrail failed (e.g. duplicate pending draft, invalid dates, or executing an unapproved draft). |
| `TRANSPORT_ERROR` | Portal navigation, selector lookup, or network transport failed. |
