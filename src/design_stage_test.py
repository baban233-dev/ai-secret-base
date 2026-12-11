"""Local fixture tests for design_stage.py. No AI calls.

Fixtures are validation samples only -- not any individual game's
design. Run: venv/bin/python design_stage_test.py
"""
import json
import os
import sys

import design_stage as ds

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    with open(os.path.join(HERE, "fixtures", name),
              encoding="utf-8") as f:
        return json.load(f)


def codes(result):
    return set(e["code"] for e in result["errors"])


def main():
    failures = []

    good = load("good_fixture_boxing_minimal_NOT_A_REAL_DESIGN.json")
    r = ds.validate_design(good)
    print("good fixture ok=%s errors=%d warnings=%d"
          % (r["ok"], len(r["errors"]), len(r["warnings"])))
    for e in r["errors"]:
        print("  ERROR", e["code"], e["path"], e["message"])
    if not r["ok"]:
        failures.append("good fixture should pass")

    summary = ds.build_approval_summary(good)
    for needle in ("配置", "当たり判定", "入力", "時間",
                   "状態遷移", "関数の割り振り"):
        if needle not in summary:
            failures.append("summary missing %s" % needle)
    if ds.build_rejection_message(good, r) != "":
        failures.append("rejection for passing design should be empty")

    bad = load("bad_fixture_task118_type_NOT_A_REAL_DESIGN.json")
    rb = ds.validate_design(bad)
    print("bad fixture ok=%s errors=%d" % (rb["ok"], len(rb["errors"])))
    for e in rb["errors"]:
        print("  ERROR", e["code"], e["path"], e["message"])
    expected = {
        "rule_concentration",      # update owns all rules
        "function_no_return",      # update returns nothing
        "input_no_function",       # tap not wired to a function
        "timing_ms_suspect",       # 300 in a seconds field
        "hit_kind", "hit_boundary",
        "hit_guard_effect", "hit_dodge_effect",
        "state_no_writer",         # enemyHp has no writer
        "function_state_unknown",  # undeclaredVar
        "function_call_unknown",   # noSuchFunction
        "example_no_expectation",  # then: {}
        "invariant_violated_by_example",  # enemies=[] setup
        "rule_no_function",        # R6 unassigned
        "rule_no_example",
        "transition_no_terminal", "transition_no_reset",
        "function_no_example",     # checkPunch
    }
    missing = expected - codes(rb)
    if rb["ok"]:
        failures.append("bad fixture should fail")
    if missing:
        failures.append("bad fixture missing codes: %s"
                        % ",".join(sorted(missing)))

    rejection = ds.build_rejection_message(bad, rb)
    if "update" not in rejection or "300" not in rejection:
        failures.append("rejection should name update and 300")

    prompt = ds.build_design_prompt("仕様サンプル",
                                    [{"id": "R1",
                                      "description": "ルール1"}])
    for needle in ("設計書JSONだけ", "戻り値なしは不合格",
                   "秒単位に統一", "R1"):
        if needle not in prompt:
            failures.append("prompt missing %s" % needle)

    tmpl = ds.design_template()
    for sec in ds.REQUIRED_SECTIONS:
        if sec not in tmpl:
            failures.append("template missing section %s" % sec)

    # Existing tasks without design.json must be untouched.
    chk = ds.check_task_design(65)
    print("task65 design check present=%s ok=%s"
          % (chk["present"], chk["ok"]))
    if chk["present"] is not False or chk["ok"] is not None:
        failures.append("task65 without design.json should be "
                        "present=False, ok=None")

    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        return 1
    print("ALL FIXTURE TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
