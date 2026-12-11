"""Local tests for the strengthened design validation
(2026-12-11): required function roles, placement vs hit rules,
end state / reset trigger, spec-number comparison, rules-section
prompt completeness, section-grouped rejection. No AI calls.
Fixtures are validation samples only -- not any game's design.
Run: venv/bin/python design_strength_test.py
"""
import copy
import json
import os
import sys

import design_stage as ds

HERE = os.path.dirname(os.path.abspath(__file__))

SPEC_NUMBERS = {
    "screen": {"w": 480, "h": 800},
    "timing_ranges": [{
        "name": "enemy_attack_interval",
        "match": ["enemyattack", "attackinterval"],
        "min": 1.6, "max": 2.4}],
    "timing_values": [
        {"name": "punch_cooldown", "match": ["cooldown"],
         "value": 0.3},
        {"name": "dodge_duration", "match": ["dodge"],
         "value": 0.35},
        {"name": "enemy_windup", "match": ["windup", "telegraph"],
         "value": 0.6}],
    "hit_thresholds": [{"name": "punch_range", "value": 150}],
    "state_initials": [
        {"name": "playerHp", "match": ["playerhp"], "value": 10},
        {"name": "enemyHp", "match": ["enemyhp"], "value": 10}],
    "entity_sizes": [
        {"name": "player", "match": ["player"], "w": 60, "h": 120},
        {"name": "enemy", "match": ["enemy", "opponent"],
         "w": 55, "h": 110}],
}


def load_good():
    with open(os.path.join(
            HERE, "fixtures",
            "good_fixture_boxing_minimal_NOT_A_REAL_DESIGN.json"),
            encoding="utf-8") as f:
        return json.load(f)


def codes(result):
    return [e["code"] for e in result["errors"]]


def main():
    failures = []

    def check(label, cond, extra=""):
        print("%s %s %s" % ("OK " if cond else "NG ", label, extra))
        if not cond:
            failures.append(label)

    good = load_good()
    r = ds.validate_design(good, spec_numbers=SPEC_NUMBERS)
    check("good fixture passes incl. spec numbers", r["ok"],
          str(r["errors"]))

    # required roles missing
    d = copy.deepcopy(good)
    d["functions"] = [f for f in d["functions"]
                      if f["name"] not in ("update", "draw",
                                           "init", "__gameState")]
    r = ds.validate_design(d)
    check("missing required roles named x4",
          codes(r).count("required_function_role_missing") == 4,
          str(codes(r)))

    # placement overlapping hit pair
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 530
    r = ds.validate_design(d)
    check("initial overlap detected",
          "hit_initial_overlap" in codes(r), str(codes(r)))

    # unreadable metric
    d = copy.deepcopy(good)
    d["hit_rules"][0]["metric"] = "なんとなくの距離"
    r = ds.validate_design(d)
    check("unreadable metric named",
          "hit_metric_unreadable" in codes(r), str(codes(r)))

    # end state missing (strip gameOver everywhere)
    d = copy.deepcopy(good)
    d["state"] = [s for s in d["state"] if s["name"] != "gameOver"]
    for f in d["functions"]:
        f["reads"] = [x for x in f["reads"] if x != "gameOver"]
        f["writes"] = [x for x in f["writes"] if x != "gameOver"]
    r = ds.validate_design(d)
    check("end state missing detected",
          "end_state_missing" in codes(r), str(codes(r)))

    # reset defined only as a state condition
    d = copy.deepcopy(good)
    for t in d["transitions"]:
        if t["kind"] == "reset":
            t["condition"] = "playerHp > 0 && enemyHp > 0"
    r = ds.validate_design(d)
    check("reset without trigger detected",
          "transition_reset_no_trigger" in codes(r), str(codes(r)))

    # spec range written as a fixed value
    d = copy.deepcopy(good)
    d["timing"] = [t for t in d["timing"]
                   if t["name"] != "enemy_attack_interval"]
    d["timing"].append({"name": "enemyAttackTimer",
                        "seconds": 1.6})
    r = ds.validate_design(d, spec_numbers=SPEC_NUMBERS)
    check("spec range fixed detected",
          "spec_timing_range_fixed" in codes(r), str(codes(r)))

    # spec threshold / initial mismatch
    d = copy.deepcopy(good)
    d["hit_rules"][0]["threshold"] = 100
    for s in d["state"]:
        if s["name"] == "playerHp":
            s["initial"] = 5
    r = ds.validate_design(d, spec_numbers=SPEC_NUMBERS)
    check("spec threshold mismatch detected",
          "spec_hit_threshold_mismatch" in codes(r), str(codes(r)))
    check("spec initial mismatch detected",
          "spec_state_initial_mismatch" in codes(r), str(codes(r)))

    # rules-section prompt states count + every ID
    rules14 = [{"id": "R%d" % i, "description": "ルール%d" % i}
               for i in range(1, 15)]
    prompt = ds.build_design_section_prompt(
        "仕様", rules14, "rules")
    check("rules prompt states total count",
          "全部で14件" in prompt and "1件も欠かさず" in prompt)
    check("rules prompt lists every ID",
          all(("R%d" % i) in prompt for i in range(1, 15)))
    check("rules prompt within limit",
          len(prompt) <= ds.DESIGN_PROMPT_LIMIT,
          "%d chars" % len(prompt))

    # functions prompt demands kind + required roles
    prompt = ds.build_design_section_prompt(
        "仕様", rules14, "functions_1")
    check("functions prompt demands kind/roles",
          "kind" in prompt and "state_public" in prompt
          and "必須4役割" in prompt)

    # rejection grouped by section
    d = copy.deepcopy(good)
    d["rules"] = d["rules"][:1]
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 530
    r = ds.validate_design(d)
    rejection = ds.build_rejection_message(d, r)
    check("rejection grouped by section",
          "[layoutセクション]" in rejection
          and "[functionsセクション]" in rejection,
          rejection.split("\n")[0])

    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        return 1
    print("ALL STRENGTH TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
