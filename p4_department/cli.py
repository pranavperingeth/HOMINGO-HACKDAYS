"""CLI script for P4 officer status transitions, listing applications, and inspecting audit trails."""
import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from p4_department.service import DepartmentService


def main() -> int:
    parser = argparse.ArgumentParser(description="P4 Department CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List submitted applications")

    move_p = sub.add_parser("move", help="Transition application status and notify P1")
    move_p.add_argument("application_id")
    move_p.add_argument("new_status", choices=["under_review", "query_raised", "approved", "rejected"])
    move_p.add_argument("--reason", default=None)
    move_p.add_argument("--no-notify", action="store_true")

    audit_p = sub.add_parser("audit", help="Show audit trail")
    audit_p.add_argument("--application-id", default=None)

    args = parser.parse_args()
    svc = DepartmentService()
    try:
        if args.cmd == "list":
            apps = svc.list_applications()
            for a in apps:
                print(f"{a['application_id']:18s} {a['scheme_id']:12s} {a['status']:13s} {a['phone']}")
            if not apps:
                print("(no applications)")
        elif args.cmd == "move":
            res = svc.transition_status(
                args.application_id,
                args.new_status,
                reason=args.reason,
                notify_p1=not args.no_notify,
            )
            print(json.dumps(res, indent=2))
        elif args.cmd == "audit":
            print(json.dumps(svc.get_audit_log(application_id=args.application_id), indent=2))
    finally:
        svc.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
