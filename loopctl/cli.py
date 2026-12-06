"""Command-line interface for loopctl."""

from __future__ import annotations

import argparse
import json
import signal
import sys
from typing import Any, Sequence

from loopctl.models import LoopError, TransportTimeoutError
from loopctl.service import LoopService


def _build_parser() -> argparse.ArgumentParser:
    json_parent = argparse.ArgumentParser(add_help=False)
    json_parent.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Emit machine-readable JSON output.",
    )

    parser = argparse.ArgumentParser(
        prog="loopctl",
        description="Safe, draft-first Allocate Loop CLI.",
        parents=[json_parent],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # auth
    auth_p = sub.add_parser("auth", parents=[json_parent], help="Manage Loop authentication.")
    auth_sub = auth_p.add_subparsers(dest="auth_cmd", required=True)
    auth_login_p = auth_sub.add_parser("login", parents=[json_parent], help="Interactive login.")
    auth_login_p.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Login timeout in seconds (default: 300).",
    )
    auth_login_p.add_argument(
        "--channel",
        default=None,
        help="channel used to verify the session; sign-in always uses Google Chrome",
    )
    auth_sub.add_parser("status", parents=[json_parent], help="Check auth status.")
    auth_sub.add_parser("logout", parents=[json_parent], help="Clear auth session.")

    # sync
    sync_p = sub.add_parser("sync", parents=[json_parent], help="Sync Allocate Loop state.")
    sync_p.add_argument(
        "--scope",
        default="all",
        choices=["all", "roster", "leave", "requests", "bank", "swaps", "notices"],
    )

    # roster
    roster_p = sub.add_parser("roster", parents=[json_parent], help="Roster queries and export.")
    roster_sub = roster_p.add_subparsers(dest="roster_cmd", required=True)
    r_list = roster_sub.add_parser("list", parents=[json_parent])
    r_list.add_argument("--from", dest="date_from", default=None)
    r_list.add_argument("--to", dest="date_to", default=None)
    r_show = roster_sub.add_parser("show", parents=[json_parent])
    r_show.add_argument("shift_id")
    roster_sub.add_parser("diff", parents=[json_parent])
    roster_sub.add_parser("next", parents=[json_parent])
    r_exp = roster_sub.add_parser("export", parents=[json_parent])
    r_exp.add_argument("--format", choices=["ics"], default="ics")
    r_exp.add_argument("--out", default=None)

    # leave
    leave_p = sub.add_parser("leave", parents=[json_parent], help="Annual leave & drafts.")
    leave_sub = leave_p.add_subparsers(dest="leave_cmd", required=True)
    leave_sub.add_parser("balance", parents=[json_parent])
    leave_sub.add_parser("list", parents=[json_parent])
    l_req = leave_sub.add_parser("draft-request", parents=[json_parent])
    l_req.add_argument("--start", required=True)
    l_req.add_argument("--end", required=True)
    l_req.add_argument("--notes", default="")
    l_req.add_argument("--type", dest="leave_type", default="Annual Leave")
    l_can = leave_sub.add_parser("draft-cancel", parents=[json_parent])
    l_can.add_argument("leave_id")

    # requests
    req_p = sub.add_parser("requests", parents=[json_parent], help="Duty requests & unavailability.")
    req_sub = req_p.add_subparsers(dest="requests_cmd", required=True)
    req_sub.add_parser("list", parents=[json_parent])
    rq_shift = req_sub.add_parser("draft-shift", parents=[json_parent])
    rq_shift.add_argument("--date", required=True)
    rq_shift.add_argument("--preference", required=True)
    rq_shift.add_argument("--notes", default="")
    rq_unavail = req_sub.add_parser("draft-unavailability", parents=[json_parent])
    rq_unavail.add_argument("--start", required=True)
    rq_unavail.add_argument("--end", required=True)
    rq_unavail.add_argument("--notes", default="")

    # bank
    bank_p = sub.add_parser("bank", parents=[json_parent], help="Bank shifts & booking drafts.")
    bank_sub = bank_p.add_subparsers(dest="bank_cmd", required=True)
    b_list = bank_sub.add_parser("list", parents=[json_parent])
    b_list.add_argument("--from", dest="date_from", default=None)
    b_list.add_argument("--to", dest="date_to", default=None)
    b_book = bank_sub.add_parser("draft-book", parents=[json_parent])
    b_book.add_argument("bank_shift_id")

    # swaps
    swaps_p = sub.add_parser("swaps", parents=[json_parent], help="Shift swaps & drafts.")
    swaps_sub = swaps_p.add_subparsers(dest="swaps_cmd", required=True)
    swaps_sub.add_parser("list", parents=[json_parent])
    sw_req = swaps_sub.add_parser("draft-request", parents=[json_parent])
    sw_req.add_argument("--my-shift", required=True)
    sw_req.add_argument("--target", required=True)
    sw_req.add_argument("--notes", default="")
    sw_resp = swaps_sub.add_parser("draft-respond", parents=[json_parent])
    sw_resp.add_argument("swap_id")
    sw_resp.add_argument("--decision", choices=["accept", "decline"], required=True)

    # notices
    not_p = sub.add_parser("notices", parents=[json_parent], help="Ward & system notices.")
    not_sub = not_p.add_subparsers(dest="notices_cmd", required=True)
    n_list = not_sub.add_parser("list", parents=[json_parent])
    n_list.add_argument("--unread", action="store_true", default=False)
    n_show = not_sub.add_parser("show", parents=[json_parent])
    n_show.add_argument("notice_id")

    # drafts
    dr_p = sub.add_parser("drafts", parents=[json_parent], help="Manage action drafts.")
    dr_sub = dr_p.add_subparsers(dest="drafts_cmd", required=True)
    d_list = dr_sub.add_parser("list", parents=[json_parent])
    d_list.add_argument("--status", default=None)
    d_show = dr_sub.add_parser("show", parents=[json_parent])
    d_show.add_argument("draft_id")
    d_app = dr_sub.add_parser("approve", parents=[json_parent])
    d_app.add_argument("draft_id")
    d_rej = dr_sub.add_parser("reject", parents=[json_parent])
    d_rej.add_argument("draft_id")
    d_rej.add_argument("--reason", default="")
    d_exec = dr_sub.add_parser("execute", parents=[json_parent])
    d_exec.add_argument("draft_id")

    # briefing
    br_p = sub.add_parser("briefing", parents=[json_parent], help="Generate briefings.")
    br_p.add_argument("kind", choices=["morning", "weekly", "watch"])

    # audit
    au_p = sub.add_parser("audit", parents=[json_parent], help="Inspect append-only audit log.")
    au_sub = au_p.add_subparsers(dest="audit_cmd", required=True)
    au_list = au_sub.add_parser("list", parents=[json_parent])
    au_list.add_argument("--limit", type=int, default=20)

    # inspect
    in_p = sub.add_parser("inspect", parents=[json_parent], help="Capture redacted DOM/XHR snapshots.")
    in_p.add_argument("--pages", default="all")
    in_p.add_argument("--out", default="./inspect_output")

    return parser


def _dispatch(args: argparse.Namespace, svc: LoopService) -> Any:
    cmd = args.command
    if cmd == "auth":
        if args.auth_cmd == "login":
            return svc.auth_login(timeout_seconds=args.timeout, channel=args.channel)
        if args.auth_cmd == "status":
            return svc.auth_status()
        if args.auth_cmd == "logout":
            return svc.auth_logout()

    if cmd == "sync":
        return svc.sync(args.scope)

    if cmd == "roster":
        if args.roster_cmd == "list":
            return svc.roster_list(date_from=args.date_from, date_to=args.date_to)
        if args.roster_cmd == "show":
            return svc.roster_show(args.shift_id)
        if args.roster_cmd == "diff":
            return svc.roster_diff()
        if args.roster_cmd == "next":
            return svc.roster_next()
        if args.roster_cmd == "export":
            return svc.roster_export_ics(out_path=args.out)

    if cmd == "leave":
        if args.leave_cmd == "balance":
            return svc.leave_balance()
        if args.leave_cmd == "list":
            return svc.leave_list()
        if args.leave_cmd == "draft-request":
            return svc.draft_leave_request(
                args.start, args.end, notes=args.notes, leave_type=args.leave_type
            )
        if args.leave_cmd == "draft-cancel":
            return svc.draft_leave_cancel(args.leave_id)

    if cmd == "requests":
        if args.requests_cmd == "list":
            return svc.requests_list()
        if args.requests_cmd == "draft-shift":
            return svc.draft_shift_request(args.date, args.preference, notes=args.notes)
        if args.requests_cmd == "draft-unavailability":
            return svc.draft_unavailability(args.start, args.end, notes=args.notes)

    if cmd == "bank":
        if args.bank_cmd == "list":
            return svc.bank_list(date_from=args.date_from, date_to=args.date_to)
        if args.bank_cmd == "draft-book":
            return svc.draft_bank_book(args.bank_shift_id)

    if cmd == "swaps":
        if args.swaps_cmd == "list":
            return svc.swaps_list()
        if args.swaps_cmd == "draft-request":
            return svc.draft_swap_request(args.my_shift, args.target, notes=args.notes)
        if args.swaps_cmd == "draft-respond":
            return svc.draft_swap_respond(args.swap_id, args.decision)

    if cmd == "notices":
        if args.notices_cmd == "list":
            return svc.notices_list(unread_only=args.unread)
        if args.notices_cmd == "show":
            return svc.notices_show(args.notice_id)

    if cmd == "drafts":
        if args.drafts_cmd == "list":
            return svc.drafts_list(status=args.status)
        if args.drafts_cmd == "show":
            return svc.drafts_show(args.draft_id)
        if args.drafts_cmd == "approve":
            return svc.drafts_approve(args.draft_id)
        if args.drafts_cmd == "reject":
            return svc.drafts_reject(args.draft_id, reason=args.reason)
        if args.drafts_cmd == "execute":
            return svc.drafts_execute(args.draft_id)

    if cmd == "briefing":
        return svc.briefing(args.kind)

    if cmd == "audit" and args.audit_cmd == "list":
        return svc.audit_list(limit=args.limit)

    if cmd == "inspect":
        return svc.inspect_pages(pages=args.pages, out_dir=args.out)

    raise LoopError(f"Unsupported command: {cmd}", error_code="INVALID_COMMAND")


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        if payload.get("ok"):
            print(json.dumps(payload["data"], indent=2))
        else:
            msg = f"[{payload.get('error_code', 'ERROR')}] {payload.get('message', '')}"
            if payload.get("hint"):
                msg += f"\nHint: {payload['hint']}"
            print(msg, file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    as_json = bool(getattr(args, "json", False))

    is_auth_login = args.command == "auth" and getattr(args, "auth_cmd", None) == "login"
    use_alarm = hasattr(signal, "SIGALRM") and not is_auth_login
    prev_handler = None

    def _on_timeout(_signum: int, _frame: Any) -> None:
        raise TransportTimeoutError(
            f"Command timed out after {svc.config.command_timeout}s.",
            hint="Retry the command or increase LOOP_COMMAND_TIMEOUT.",
        )

    try:
        with LoopService() as svc:
            if use_alarm:
                prev_handler = signal.signal(signal.SIGALRM, _on_timeout)
                signal.alarm(svc.config.command_timeout)
            try:
                data = _dispatch(args, svc)
            finally:
                if use_alarm:
                    signal.alarm(0)
                    if prev_handler is not None:
                        signal.signal(signal.SIGALRM, prev_handler)
        _emit({"ok": True, "data": data}, as_json=as_json)
        return 0
    except LoopError as exc:
        _emit(exc.to_dict(), as_json=as_json)
        return 1
    except Exception as exc:
        _emit(
            {
                "ok": False,
                "error_code": "INTERNAL_ERROR",
                "message": str(exc),
                "hint": "Report this error to the user.",
            },
            as_json=as_json,
        )
        return 1
