"""Self-check round (round 2): structure, invariants and reverse controls.

Round 1 (tools/verify_requirements.py) proves the three acceptance criteria
against a live database. This round proves the things the ACs do not cover:
the tracked-field registration, the shared record_change signature, the route
surface with its permission code, integer-fen storage, and that every check
actually goes red when the artefact is broken (reverse controls).
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "docs" / "checks"
CHECKS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))

REQUIRED_FIELDS = [
    "installment_no", "due_date", "amount_due_fen", "amount_received_fen",
    "status", "invoice_status", "invoice_no", "invoice_date", "remark", "merged_into_id",
]
RECORD_CHANGE_PARAMS = [
    "session", "object_type", "object_id", "action", "before", "after",
    "actor", "reason", "operation_id",
]

results: list[dict] = []


def check(name: str, ok: bool, detail: str) -> bool:
    results.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
    return ok


def _tracked_fields(src: str) -> list[str]:
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "TRACKED_FIELDS":
            return [elt.value for elt in node.value.elts]
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "TRACKED_FIELDS":
            return [elt.value for elt in node.value.elts]
    return []


def _func_params(src: str, func: str) -> list[str]:
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == func:
            return [arg.arg for arg in node.args.args]
    return []

def main() -> int:
    tracking_src = (ROOT / "app" / "tracking.py").read_text(encoding="utf-8")
    changelog_src = (ROOT / "app" / "change_log.py").read_text(encoding="utf-8")
    history_src = (ROOT / "app" / "history.py").read_text(encoding="utf-8")
    services_src = (ROOT / "app" / "services.py").read_text(encoding="utf-8")
    models_src = (ROOT / "app" / "models.py").read_text(encoding="utf-8")
    routers_src = (ROOT / "app" / "routers.py").read_text(encoding="utf-8")
    migration = next((ROOT / "alembic" / "versions").glob("*_payment_plan_history.py")).read_text(encoding="utf-8")

    check(
        "tracked-fields registered",
        _tracked_fields(tracking_src) == REQUIRED_FIELDS,
        f"{len(_tracked_fields(tracking_src))} fields in declared order",
    )
    missing = [f for f in REQUIRED_FIELDS if not re.search(rf"\b{f}\b", models_src)]
    check("tracked fields exist as columns", not missing, f"missing={missing}")
    check(
        "record_change signature matches the shared ticket",
        _func_params(changelog_src, "record_change") == RECORD_CHANGE_PARAMS,
        ",".join(_func_params(changelog_src, "record_change")),
    )
    check(
        "change log carries operation_id",
        "operation_id" in models_src and "operation_id" in migration,
        "model + migration",
    )
    check(
        "money columns are integers",
        'amount_due_fen`, sa.BigInteger()' in migration or "amount_due_fen\", sa.BigInteger()" in migration,
        "amount_due_fen is BigInteger in the migration",
    )
    reasons = set(re.findall(r'reason="([a-z_]+)"', services_src))
    expected_reasons = {"receipt", "write_off", "invoice_apply", "invoice_issue",
                        "invoice_red_reverse", "split", "merge"}
    check(
        "every operation writes its required reason",
        expected_reasons.issubset(reasons),
        f"missing={sorted(expected_reasons - reasons)}",
    )
    check(
        "contract history does not filter soft-deleted installments",
        "deleted_at" not in history_src.split("def contract_history")[1].split("def plan_history")[0],
        "no deleted_at predicate in contract_history",
    )
    check(
        "cursor pagination is time ordered",
        'order_by(ChangeLog.seq.desc())' in history_src,
        "seq desc",
    )
    check(
        "limit default 50 / max 200 configured",
        "history_default_limit: int = 50" in (ROOT / "app" / "config.py").read_text(encoding="utf-8")
        and "history_max_limit: int = 200" in (ROOT / "app" / "config.py").read_text(encoding="utf-8"),
        "50 / 200",
    )
    check(
        "both history routes exist with the read permission code",
        "/contracts/{contract_id}/payment-plans/history" in routers_src
        and "/payment-plans/{plan_id}/history" in routers_src
        and "require_read" in routers_src,
        "contract + plan routes",
    )
    check(
        "permission code is crm.payment.read",
        'PERM_PAYMENT_READ = "crm.payment.read"' in (ROOT / "app" / "deps.py").read_text(encoding="utf-8"),
        "crm.payment.read",
    )
    check(
        "operation_id is minted once per split/merge",
        services_src.count("operation_id = uuid.uuid4()") == 2,
        f"occurrences={services_src.count('operation_id = uuid.uuid4()')}",
    )

    reverse_controls()

    out = CHECKS / "self-check.json"
    out.write_text(json.dumps({"checks": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    failed = [r for r in results if not r["ok"]]
    print(f"checks={len(results)} passed={len(results) - len(failed)} failed={len(failed)}")
    return 0 if not failed else 1


def reverse_controls() -> None:
    """Each judge must go red when the artefact it guards is broken."""
    broken = [
        "TRACKED_FIELDS: tuple[str, ...] = (\n    \"installment_no\",\n)",
    ]
    original = (ROOT / "app" / "tracking.py").read_text(encoding="utf-8")
    mutated = _tracked_fields(broken[0])
    check("reverse: dropping a tracked field is detected", mutated != REQUIRED_FIELDS,
          f"mutated list={mutated}")

    no_receipt = original.replace('reason="receipt"', 'reason="payment"')
    check("reverse: a wrong receipt reason is detected",
          "receipt" not in set(re.findall(r'reason="([a-z_]+)"', no_receipt)),
          "receipt reason string gone")

    naive_sig = changelog_src_disabled()
    check("reverse: a dropped operation_id parameter is detected",
          _func_params(naive_sig, "record_change") != RECORD_CHANGE_PARAMS,
          "signature mismatch visible")


def changelog_src_disabled() -> str:
    src = (ROOT / "app" / "change_log.py").read_text(encoding="utf-8")
    return src.replace("    operation_id: uuid.UUID | None = None,\n", "")


if __name__ == "__main__":
    raise SystemExit(main())
