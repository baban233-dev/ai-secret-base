"""Local approval-gate tests for design_stage.py. No AI calls.

Uses a scratch task id and removes its artifact dir afterwards.
Fixtures are validation samples only -- not any game's design.
Run: venv/bin/python design_gate_test.py
"""
import copy
import json
import os
import shutil

import design_stage as ds

HERE = os.path.dirname(os.path.abspath(__file__))
TASK_ID = 999001


def load(name):
    with open(os.path.join(HERE, "fixtures", name),
              encoding="utf-8") as f:
        return json.load(f)


def main():
    failures = []

    def check(label, cond):
        print("%s %s" % ("OK " if cond else "NG ", label))
        if not cond:
            failures.append(label)

    d = ds._artifact_dir(TASK_ID)
    shutil.rmtree(d, ignore_errors=True)
    try:
        g = ds.gate_state(TASK_ID)
        check("no design: gate closed/no_design",
              not g["gate_open"]
              and g["gate_reason_code"] == "no_design"
              and g["present"] is False and g["valid"] is None)

        bad = load("bad_fixture_task118_type_NOT_A_REAL_DESIGN.json")
        ds.save_design(TASK_ID, bad)
        g = ds.gate_state(TASK_ID)
        check("bad design saved but invalid, gate closed",
              g["present"] and g["valid"] is False
              and not g["gate_open"]
              and g["gate_reason_code"] == "invalid_design")
        try:
            ds.approve_design(TASK_ID, "test", "2026-12-11T00:00:00")
            check("bad design cannot be approved", False)
        except ValueError as e:
            check("bad design cannot be approved",
                  str(e) == "DESIGN_INVALID")

        good = load("good_fixture_boxing_minimal_NOT_A_REAL_DESIGN.json")
        ds.save_design(TASK_ID, good)
        g = ds.gate_state(TASK_ID)
        check("good design valid but unapproved, gate closed",
              g["valid"] is True and not g["approved"]
              and not g["gate_open"]
              and g["gate_reason_code"] == "not_approved")

        rec = ds.approve_design(TASK_ID, "test",
                                "2026-12-11T00:00:00")
        g = ds.gate_state(TASK_ID)
        check("approved: gate open, hash matches",
              g["gate_open"] and g["approved"] and g["hash_match"]
              and rec["design_hash"] == ds.design_hash(good)
              and rec["approved_by"] == "test")

        changed = copy.deepcopy(good)
        changed["title"] = "changed after approval"
        ds.save_design(TASK_ID, changed)
        g = ds.gate_state(TASK_ID)
        check("changed after approval: gate closed/stale",
              not g["gate_open"] and g["approval_stale"]
              and not g["hash_match"]
              and g["gate_reason_code"] == "approval_stale")

        g = ds.gate_state(TASK_ID, exempt=True, exempt_reason="")
        check("exempt without reason stays closed",
              not g["gate_open"]
              and g["gate_reason_code"]
              == "exempt_reason_missing")
        g = ds.gate_state(TASK_ID, exempt=True,
                          exempt_reason="test reason")
        check("exempt with reason opens gate",
              g["gate_open"]
              and g["gate_reason_code"] == "exempt")
        g = ds.gate_state(TASK_ID, inherit_from=65)
        check("patch task inherits parent approval",
              g["gate_open"]
              and g["gate_reason_code"] == "inherited")
        g = ds.gate_state(TASK_ID, gated=False)
        check("non-gated task is open",
              g["gate_open"]
              and g["gate_reason_code"] == "not_gated")
    finally:
        shutil.rmtree(d, ignore_errors=True)

    if failures:
        print("FAILURES:", failures)
        raise SystemExit(1)
    print("ALL GATE TESTS PASSED")


if __name__ == "__main__":
    main()
