"""Evaluate P4 rule engine against the labeled eligibility test set for real accuracy numbers."""
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from p4_department.rule_engine import evaluate_scheme
from p4_department.schemes import REFERENCE_DATE

TESTDATA = Path(__file__).resolve().parent / "testdata" / "eligibility_cases.json"


def run_evaluation() -> tuple[int, int]:
    cases = json.loads(TESTDATA.read_text(encoding="utf-8"))
    passed = 0
    for case in cases:
        res = evaluate_scheme(case["scheme_id"], case["applicant_details"], today=REFERENCE_DATE)
        ok_elig = res["eligible"] is case["expected_eligible"]
        ok_disc = res["discretion_needed"] is case["expected_discretion"]
        ok_other = sorted(res["other_eligible_schemes"]) == sorted(case["expected_other_eligible"])
        ok = ok_elig and ok_disc and ok_other
        passed += ok
        tag = "PASS" if ok else "FAIL"
        print(
            f"{tag}  {case['id']:44s} -> eligible={str(res['eligible']):5s} "
            f"discretion={str(res['discretion_needed']):5s} other={res['other_eligible_schemes']}"
        )
        if not ok:
            print(
                f"      expected eligible={case['expected_eligible']} "
                f"discretion={case['expected_discretion']} other={case['expected_other_eligible']}"
            )

    total = len(cases)
    print(f"\nRule-engine test-set accuracy: {passed}/{total} = {passed / total:.1%}")
    return passed, total


if __name__ == "__main__":
    p, t = run_evaluation()
    raise SystemExit(0 if p == t else 1)
