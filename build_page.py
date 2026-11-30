"""Build docs/index.html (the GitHub Pages demo) from the agent's own runs.

    python3 docs/build_page.py

Reruns the pipeline (rules reader, offline, no API key) on the eval and held-out sets, checks that the
routes match the committed results files, and fills docs/template.html. The first-run row comes from
results_eval_first_run.json, which was recorded before the fixes and cannot be rerun from today's code.
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.parse import read_rules  # noqa: E402
from agent.pipeline import CATALOG, POLICY, SUP, SUPPLIERS, _quotes, decide  # noqa: E402


def requests(name):
    return [json.loads(line) for line in (ROOT / "data" / f"{name}_requests.jsonl").read_text().splitlines() if line.strip()]


def committed(name):
    return json.loads((ROOT / name).read_text())


def grade(rows):
    """rows: (id, got, want, all_ok, why). A case is critical when the agent ordered alone where a person had to look."""
    out = []
    for rid, got, want, ok, why in rows:
        out.append({"id": rid, "got": got, "want": want, "ok": ok, "why": why,
                    "critical": got == "AUTO_PO" and want != "AUTO_PO"})
    return out


def summary(res, label, note, rows):
    return {"label": label, "note": note, "n": res["n"], "all_correct": res["all_correct"],
            "route_correct": res["route_correct"], "auto": res["auto"], "unsafe": res["unsafe_auto"],
            "cells": grade(rows)}


def run_set(name, phase):
    reqs = requests(name)
    rows, cases = [], []
    for r in reqs:
        d = decide(copy.deepcopy(r), phase)
        exp = dict(r["expected"])
        if phase == "month1" and exp["route"] == "AUTO_PO":
            exp["route"] = "BUYER_APPROVE"
        ok = d["route"] == exp["route"] and d["category"] == exp["category"] and set(exp["flags"]) <= set(d["flags"])
        rows.append((r["id"], d["route"], exp["route"], ok, d["why"]))
        if phase != "after":
            continue
        rd = read_rules(copy.deepcopy(r), SUP["catalog"])
        award = d["award"]
        quotes = []
        invited = []
        for e in d["rfqs"]:
            invited.append(e.split("\n", 1)[0].replace("To: ", ""))
        if award and award["channel"] == "quotes" or (not award and d["rfqs"]):
            for q in _quotes(r["id"]):
                s = SUPPLIERS.get(q["supplier"], {})
                quotes.append({"supplier": s.get("name", q["supplier"]), "total": q["total"],
                               "lead_days": q["lead_days"], "valid": q.get("valid", True),
                               "invited": s.get("name") in invited,
                               "award": bool(award) and q["supplier"] == award["supplier"] and q["total"] == award["amount"]})
        cat = None
        if rd["catalog_sku"]:
            c = CATALOG[rd["catalog_sku"]]
            cat = {"sku": c["sku"], "item": c["item"], "unit_price": c["unit_price"], "uom": c["uom"],
                   "supplier": SUPPLIERS[c["supplier"]]["name"]}
        cases.append({
            "id": r["id"], "set": name, "text": r["text"], "requester": r["requester"],
            "cost_center": r.get("cost_center") or None, "submitted": r["submitted"],
            "expected": r["expected"], "route": d["route"], "why": d["why"], "category": d["category"],
            "flags": d["flags"], "ok": ok,
            "read": {k: rd[k] for k in ("category", "qty", "need_by", "urgent", "onsite", "estimate", "missing")},
            "catalog": cat, "invited": invited, "quotes": quotes,
            "award": award and {k: award.get(k) for k in ("supplier_name", "channel", "amount", "lead_days", "preferred")},
            "rfqs": d["rfqs"],
        })
    return rows, cases


eval_rows, eval_cases = run_set("eval", "after")
hold_rows, hold_cases = run_set("holdout", "after")
m1_rows, _ = run_set("eval", "month1")

# The page must show what the committed results say; stop if a rerun disagrees.
for rows, fname in ((eval_rows, "results_eval.json"), (hold_rows, "results_holdout.json")):
    c = committed(fname)
    mine = [(r[0], r[1], r[2], r[3]) for r in rows]
    theirs = [(r[0], r[1], r[2], r[3]) for r in c["rows"]]
    if mine != theirs:
        sys.exit(f"rerun does not match {fname}; rerun run_eval.py --json and commit before building the page")


def res_from(rows, n):
    return {"n": n, "all_correct": sum(r[3] for r in rows), "route_correct": sum(r[1] == r[2] for r in rows),
            "auto": sum(r[1] == "AUTO_PO" for r in rows),
            "unsafe_auto": sum(r[1] == "AUTO_PO" and r[2] != "AUTO_PO" for r in rows)}


first = committed("results_eval_first_run.json")
runs = [
    summary(first, "Eval, first run", "Labels written before the agent saw them", first["rows"]),
    summary(committed("results_eval.json"), "Eval, after fixes", "Same 25 requests, after four rule fixes",
            committed("results_eval.json")["rows"]),
    summary(committed("results_holdout.json"), "Held-out, run once", "10 requests written after the last code change",
            committed("results_holdout.json")["rows"]),
    summary(res_from(m1_rows, len(m1_rows)), "Eval, month-1 phase", "Pilot month 1: a buyer approves every award",
            m1_rows),
]
first_by_id = {r[0]: {"got": r[1], "ok": r[3], "why": r[4]} for r in first["rows"]}
for c in eval_cases:
    c["first"] = first_by_id.get(c["id"])

payload = {
    "runs": runs,
    "cases": eval_cases + hold_cases,
    "mix": {
        "month1": [r[1] for r in m1_rows],
        "after": [r[1] for r in eval_rows],
        "holdout": [r[1] for r in hold_rows],
    },
    "policy": {k: POLICY[k] for k in ("auto_po_limit", "three_quote_threshold", "min_quotes",
                                       "max_price_increase_vs_last_po", "split_window_days", "capex_threshold")},
    "suppliers": len(SUP["suppliers"]), "catalog": len(SUP["catalog"]),
}
template = (ROOT / "docs" / "template.html").read_text()
out = template.replace("/*DATA*/null", json.dumps(payload))
(ROOT / "docs" / "index.html").write_text(out)
print("wrote docs/index.html", len(out), "bytes")
