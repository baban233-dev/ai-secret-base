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
            t.pop("input", None)
    d["input_map"] = [m for m in d["input_map"]
                      if m["action"] != "reset"]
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

    # --- semantic checks (2026-12-12, task-127 type holes) ---
    # out of range + key-only dodge + orphan + no timer + no reset
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300  # vertical_gap 170 > range 150
    d["input_map"].append(
        {"input": "key:KeyYLeft", "action": "dodge",
         "function": "checkDefense", "key": "KeyYLeft"})
    orphan = copy.deepcopy(
        [f for f in d["functions"] if f["name"] == "enemyAttack"][0])
    orphan["name"] = "checkEnemyAttackHit"
    orphan["rules"] = []
    d["functions"].append(orphan)
    for t in d["timing"]:
        if t["name"] == "dodge_duration":
            t.pop("timer_state", None)
    for t in d["transitions"]:
        if t["kind"] == "reset":
            t.pop("function", None)
            t.pop("input", None)
    d["input_map"] = [m for m in d["input_map"]
                      if m["action"] != "reset"]
    r = ds.validate_design(d)
    for code in ("hit_out_of_range_no_approach",
                 "input_no_tap_area",
                 "function_unreachable",
                 "timing_no_timer_state",
                 "transition_reset_no_function"):
        check("semantic bad: " + code, code in codes(r),
              str(codes(r)))
    check("semantic bad: orphan named",
          any("checkEnemyAttackHit" in e["message"]
              for e in r["errors"]
              if e["code"] == "function_unreachable"))
    rejection = ds.build_rejection_message(d, r)
    check("semantic rejection grouped",
          "[layoutセクション]" in rejection
          and "[stateセクション]" in rejection
          and "[functionsセクション]" in rejection)

    # keyboard declaration: key-only inputs pass
    d = copy.deepcopy(good)
    d["target_device"] = "keyboard"
    d["input_map"] = [m for m in d["input_map"] if m.get("key")]
    for m in d["input_map"]:
        m.pop("area", None)
    d["input_map"].append(
        {"input": "key:KeyR", "action": "reset",
         "function": "resetGame", "key": "KeyR"})
    for t in d["transitions"]:
        if t["kind"] == "reset":
            t["input"] = "key:KeyR"
    # The device assumption must follow the declaration too
    # (traceability: assumption vs design mismatch is an error).
    d["assumptions"] = [{
        "item": "対象デバイス", "assumed": "keyboardでキー操作",
        "reason": "依頼時に例外宣言", "kind": "input_device",
        "value": "keyboard",
        "refs": ["target_device"] + [
            "input_map:" + m["input"] for m in d["input_map"]]}]
    r = ds.validate_design(d)
    check("keyboard declaration passes key-only", r["ok"],
          str(r["errors"]))

    # approach declaration: out of range passes only with a
    # position/distance-role state written by the approach fn
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    d["state"].append(
        {"name": "enemyDistance", "type": "number",
         "initial": 170, "kind": "normal", "role": "distance",
         "writers": ["update"], "readers": ["update"]})
    for f in d["functions"]:
        if f["name"] == "update":
            f["writes"] = list(f.get("writes") or []) \
                + ["enemyDistance"]
    for h in d["hit_rules"]:
        h["approach"] = {
            "function": "update", "state": "enemyDistance",
            "description": "相手が前進して射程内に入る"}
    r = ds.validate_design(d)
    check("approach declaration passes out-of-range", r["ok"],
          str(r["errors"]))

    # invalid device named; undeclared defaults to smartphone
    d = copy.deepcopy(good)
    d["target_device"] = "gamepad"
    r = ds.validate_design(d)
    check("invalid target_device named",
          "target_device_invalid" in codes(r), str(codes(r)))
    d = copy.deepcopy(good)
    d.pop("target_device", None)
    for m in d["input_map"]:
        m.pop("area", None)
    r = ds.validate_design(d)
    check("undeclared device defaults to smartphone",
          "input_no_tap_area" in codes(r), str(codes(r)))

    # spec-stage blank-finding prompt
    prompt = ds.build_spec_prompt("ボクシングゲームを作りたい")
    check("spec prompt separates decided/assumptions",
          "decided" in prompt and "assumptions" in prompt
          and "推奨案を採用" in prompt
          and "途中で質問せず" in prompt)
    check("spec prompt defaults smartphone + viewpoints",
          "smartphone" in prompt and "480×800" in prompt
          and all(v.split("（")[0] in prompt
                  for v in ds.SPEC_VIEWPOINTS))
    prompt = ds.build_spec_prompt("案", target_device="pc")
    check("spec prompt keyboard exception",
          "keyboard" in prompt and "キー" in prompt)
    try:
        ds.build_spec_prompt("案", target_device="gamepad")
        check("spec prompt invalid device raises", False)
    except ValueError:
        check("spec prompt invalid device raises", True)

    # approval summary shows device + assumptions
    summary = ds.build_approval_summary(good)
    check("summary shows device + assumptions",
          "[対象デバイス]" in summary and "smartphone" in summary
          and "[仮定一覧" in summary
          and "全アクションにタップ領域" in summary)

    # section prompts carry device/assumptions, stay in limit
    for sec in ("layout", "state", "functions_1", "rules"):
        prompt = ds.build_design_section_prompt(
            "仕様", rules14, sec, target_device="smartphone",
            assumptions=good["assumptions"])
        check("section prompt %s in limit" % sec,
              len(prompt) <= ds.DESIGN_PROMPT_LIMIT,
              "%d chars" % len(prompt))
    prompt = ds.build_design_section_prompt(
        "仕様", rules14, "layout", target_device="smartphone",
        assumptions=good["assumptions"])
    check("layout prompt carries device/assumptions/approach",
          "target_device" in prompt and "assumptions" in prompt
          and "approach" in prompt and "tap:入力＋area" in prompt)



    # ---- design diff intake (2026-12-12) ----
    # break the good fixture the task-127 way, then diff-fix it
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    before = ds.validate_design(d, spec_numbers=SPEC_NUMBERS)
    check("diff fixture starts broken",
          "hit_out_of_range_no_approach" in codes(before),
          str(codes(before)))
    untouched_before = copy.deepcopy(d["functions"])
    res = ds.apply_design_diff(d, {"ops": [{
        "op": "replace", "section": "layout",
        "collection": "layout.entities", "key": "opponent",
        "field": "y", "value": 420}]},
        spec_numbers=SPEC_NUMBERS)
    check("good diff accepted + validation improves",
          res["accepted"]
          and len(res["after"]["errors"])
          < len(res["before"]["errors"]),
          res["reason"])
    check("diff leaves untouched entries identical",
          res["design"]["functions"] == untouched_before
          and res["design"]["rules"] == d["rules"]
          and res["design"]["state"] == d["state"])
    check("diff does not mutate the original design",
          [e for e in d["layout"]["entities"]
           if e["name"] == "opponent"][0]["y"] == 300)
    # worsening diff (move opponent back out of range) is rejected
    res2 = ds.apply_design_diff(res["design"], {"ops": [{
        "op": "replace", "section": "layout",
        "collection": "layout.entities", "key": "opponent",
        "field": "y", "value": 200}]},
        spec_numbers=SPEC_NUMBERS)
    check("worsening diff rejected by diff gate",
          not res2["accepted"] and res2["design"] is res["design"],
          res2["reason"])
    # whole-section replacement is not a diff
    for bad in ({"layout": {}}, {"ops": [], "layout": {}},
                {"ops": [{"op": "replace", "section": "layout",
                          "collection": "layout",
                          "value": {}}]},
                {"ops": [{"op": "replace", "section": "layout",
                          "collection": "top", "field": "layout",
                          "value": {}}]}):
        try:
            ds.parse_design_diff(bad)
            check("section replacement rejected %s" % list(bad),
                  False)
        except ValueError:
            check("section replacement rejected %s" % list(bad),
                  True)
    # too many ops / unknown key / duplicate add
    try:
        ds.parse_design_diff({"ops": [{
            "op": "remove", "section": "layout",
            "collection": "input_map", "key": "x"}]
            * (ds.DIFF_MAX_OPS + 1)})
        check("diff op cap enforced", False)
    except ValueError:
        check("diff op cap enforced", True)
    try:
        ds.apply_design_diff_ops(good, [{
            "op": "replace", "section": "state",
            "collection": "state", "key": "noSuchState",
            "field": "initial", "value": 1}])
        check("diff unknown key named", False)
    except ValueError as e:
        check("diff unknown key named",
              "DESIGN_DIFF_KEY_UNKNOWN" in str(e), str(e))
    # add + dependent replace in one diff (timer state pattern)
    d = copy.deepcopy(good)
    for t in d["timing"]:
        t.pop("timer_state", None)
    r0 = ds.validate_design(d)
    check("timer_state missing before diff",
          "timing_no_timer_state" in codes(r0), str(codes(r0)))
    # One dedicated timer state per timing (a single shared
    # state across different seconds is now rejected).
    ops = []
    for t in d["timing"]:
        ops.append({"op": "add", "section": "state",
                    "collection": "state",
                    "value": {"name": "diffTimer_" + t["name"],
                              "type": "number", "initial": 0,
                              "role": "timer",
                              "writers": ["update"],
                              "readers": ["update"]}})
    # update must declare the write, else writer_mismatch (new code)
    upd = [f for f in d["functions"] if f["name"] == "update"][0]
    ops.append({"op": "replace", "section": "functions",
                "collection": "functions", "key": "update",
                "field": "writes",
                "value": list(upd.get("writes") or [])
                + ["diffTimer_" + t["name"]
                   for t in d["timing"]]})
    for t in d["timing"]:
        ops.append({"op": "replace", "section": "state",
                    "collection": "timing", "key": t["name"],
                    "field": "timer_state",
                    "value": "diffTimer_" + t["name"]})
    res = ds.apply_design_diff(d, {"ops": ops})
    check("dependent diff accepted (add state + timing refs)",
          res["accepted"]
          and "timing_no_timer_state" not in codes(res["after"]),
          res["reason"] + str(codes(res["after"])))
    # diff prompt: errors + current entries + form, within limit
    prompt = ds.build_design_diff_prompt(
        d, result=r0, scope=["state"],
        assumptions=good["assumptions"])
    check("diff prompt carries errors/form/assumptions",
          "timing_no_timer_state" not in prompt
          and "timer_state" in prompt and '"ops"' in prompt
          and "セクション全体の書き直しは禁止" in prompt
          and "仮定一覧" in prompt
          and len(prompt) <= ds.DESIGN_PROMPT_LIMIT,
          "%d chars" % len(prompt))

    # ---- diff prompt name registry protection (2026-12-12) ----
    # Every diff-addressable identifier must appear verbatim in
    # the protected registry block, in every scope, untruncated.
    registry = ds._diff_name_registry(good)
    registry_text = ds._diff_name_registry_text(registry)
    check("name registry covers all collections",
          set(registry) == {
              "assumptions", "layout.entities", "hit_rules",
              "input_map", "timing", "state", "transitions",
              "invariants", "functions", "rules"}
          and "key:KeyA" in registry["input_map"]
          and "playerHp" in registry["state"]
          and "update" in registry["functions"],
          str({k: len(v) for k, v in registry.items()}))
    for scope in (["layout"], ["state"], ["functions"],
                  ["rules"], None):
        p = ds.build_design_diff_prompt(
            good, scope=scope,
            assumptions=good.get("assumptions"))
        block = p.split("[仮定一覧")[0].split(
            "[直す不合格")[0]
        missing = [key for keys in registry.values()
                   for key in keys
                   if json.dumps(key, ensure_ascii=False)
                   not in block]
        check("diff prompt registry intact scope=%s" % (scope,),
              len(p) <= ds.DESIGN_PROMPT_LIMIT
              and registry_text in p
              and "省略" not in registry_text
              and not missing
              and p.index("[名前一覧")
              < len(p) // 2,
              "%d chars missing=%s" % (len(p), missing))
    # Long trimmable detail must not push the registry out:
    # assumptions detail is dropped before protected blocks.
    bloated = copy.deepcopy(good)
    bloated["assumptions"] = [{
        "item": "長い仮定", "assumed": "あ" * 6000,
        "reason": "テスト"}]
    p = ds.build_design_diff_prompt(
        bloated, scope=["layout"],
        assumptions=bloated["assumptions"])
    check("diff prompt trims detail, never registry",
          len(p) <= ds.DESIGN_PROMPT_LIMIT
          and ds._diff_name_registry_text(
              ds._diff_name_registry(bloated)) in p
          and '"key:KeyA"' in p,
          "%d chars" % len(p))
    # Pre-send verification refuses a cut registry / over-limit
    # prompt instead of returning it.
    for bad_prompt, bad_registry_text in (
            ("x" * (ds.DESIGN_PROMPT_LIMIT + 1), registry_text),
            ("名前一覧なし", registry_text),
            (registry_text + "…（省略）",
             registry_text + "…（省略）")):
        try:
            ds._verify_diff_prompt(
                bad_prompt, registry, bad_registry_text)
            check("diff prompt verification rejects cut prompt",
                  False)
        except ValueError:
            check("diff prompt verification rejects cut prompt",
                  True)
    # Unknown-key rejection names the existing keys (the exact
    # list the planner should have used).
    try:
        ds.apply_design_diff_ops(good, [{
            "op": "replace", "section": "layout",
            "collection": "input_map", "key": "KeyA",
            "field": "area",
            "value": {"x": 0, "y": 0, "w": 10, "h": 10}}])
        check("diff unknown input key lists existing keys",
              False)
    except ValueError as e:
        check("diff unknown input key lists existing keys",
              "既存のkey:" in str(e)
              and "key:KeyA" in str(e), str(e))
    legacy = copy.deepcopy(good)
    legacy["timing"] = {"punch_cooldown": 0.3}
    try:
        ds.apply_design_diff_ops(legacy, [{
            "op": "replace", "section": "state",
            "collection": "timing", "key": "noSuchTiming",
            "field": "seconds", "value": 1}])
        check("diff unknown timing key lists existing keys",
              False)
    except ValueError as e:
        check("diff unknown timing key lists existing keys",
              "既存のkey:" in str(e)
              and "punch_cooldown" in str(e), str(e))


    # ---- state role checks + section mapping (2026-12-12) ----
    # playerHp-type approach: existing name, wrong meaning.
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    for h in d["hit_rules"]:
        h["approach"] = {
            "function": "update", "state": "playerHp",
            "description": "敵に近づく"}
    r = ds.validate_design(d)
    check("approach state role mismatch named (playerHp)",
          codes(r).count(
              "hit_approach_state_role_mismatch") == 2
          and any("playerHp" in e["message"]
                  and "role=hp" in e["message"]
                  for e in r["errors"]),
          str(codes(r)))
    # approach state without a role: no name inference.
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    for st in d["state"]:
        if st["name"] == "enemyAttackTimer":
            st.pop("role", None)
    for h in d["hit_rules"]:
        h["approach"] = {
            "function": "update", "state": "enemyAttackTimer",
            "description": "敵に近づく"}
    r = ds.validate_design(d)
    check("approach state role missing named",
          "hit_approach_state_role_missing" in codes(r),
          str(codes(r)))
    # approach function must write the approach state.
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    d["state"].append(
        {"name": "enemyDistance", "type": "number",
         "initial": 170, "kind": "normal", "role": "distance",
         "writers": ["update"], "readers": ["update"]})
    for f in d["functions"]:
        if f["name"] == "update":
            f["writes"] = list(f.get("writes") or []) \
                + ["enemyDistance"]
    for h in d["hit_rules"]:
        h["approach"] = {
            "function": "draw", "state": "enemyDistance",
            "description": "敵に近づく"}
    r = ds.validate_design(d)
    check("approach function not writer named",
          "hit_approach_function_not_writer" in codes(r),
          str(codes(r)))
    # approach declared while already in range: contradiction.
    d = copy.deepcopy(good)
    d["state"].append(
        {"name": "enemyDistance", "type": "number",
         "initial": 120, "kind": "normal", "role": "distance",
         "writers": ["update"], "readers": ["update"]})
    for f in d["functions"]:
        if f["name"] == "update":
            f["writes"] = list(f.get("writes") or []) \
                + ["enemyDistance"]
    for h in d["hit_rules"]:
        h["approach"] = {
            "function": "update", "state": "enemyDistance",
            "description": "敵に近づく"}
    r = ds.validate_design(d)
    check("approach in-range contradiction named",
          codes(r).count(
              "hit_approach_in_range_contradiction") == 2,
          str(codes(r)))
    # timer_state with a wrong / missing role.
    d = copy.deepcopy(good)
    for t in d["timing"]:
        t["timer_state"] = "playerHp"
    r = ds.validate_design(d)
    check("timer state role mismatch named",
          "timing_timer_state_role_mismatch" in codes(r),
          str(codes(r)))
    d = copy.deepcopy(good)
    for st in d["state"]:
        st.pop("role", None)
    r = ds.validate_design(d)
    check("timer state role missing named",
          "timing_timer_state_role_missing" in codes(r),
          str(codes(r)))
    # Shared timer_state: different seconds on one state is an
    # error (task 127: 60s match timer reusing the enemy
    # attack interval state passed every other check).
    d = copy.deepcopy(good)
    d["timing"].append({"name": "match_time_limit",
                        "seconds": 60,
                        "timer_state": "enemyAttackTimer"})
    r = ds.validate_design(d)
    check("shared timer_state different seconds named",
          codes(r).count("timing_timer_state_shared") == 1
          and not r["ok"], str(codes(r)))
    # Same seconds sharing may be intentional: warning only,
    # shown in the approval summary, not an error.
    d = copy.deepcopy(good)
    d["timing"].append({"name": "punch_cooldown_echo",
                        "seconds": 0.3,
                        "timer_state": "punchCooldown"})
    r = ds.validate_design(d)
    check("shared timer_state same seconds warns only",
          "timing_timer_state_shared" not in codes(r)
          and any(w["code"]
                  == "timing_timer_state_shared_same_seconds"
                  for w in r["warnings"]),
          str(codes(r)) + str(r["warnings"]))
    # Range vs fixed on one state also counts as different.
    d = copy.deepcopy(good)
    for t in d["timing"]:
        if t["name"] == "dodge_duration":
            t["timer_state"] = "enemyAttackTimer"
    r = ds.validate_design(d)
    check("shared timer_state range vs fixed named",
          "timing_timer_state_shared" in codes(r),
          str(codes(r)))
    # Diff prompt candidates exclude timer states already
    # counting another timing, so reuse is not offered.
    d = copy.deepcopy(good)
    d["timing"].append({"name": "match_time_limit",
                        "seconds": 60,
                        "timer_state": "enemyAttackTimer"})
    p = ds.build_design_diff_prompt(
        d, scope=["state"],
        assumptions=d.get("assumptions"))
    check("diff prompt timer candidates exclude used states",
          "timing.timer_stateに使える候補" in p
          and "enemyAttackTimer" not in
          p.split("timing.timer_stateに使える候補")[1]
           .split("\n")[0]
          and "流用不可" in p,
          p[:400])
    # Key-only action on smartphone: a key: row carrying an
    # area is not a tap button (task 127 dodge).  The rule the
    # key performs must also be performable by a tap: input.
    d = copy.deepcopy(good)
    d["input_map"].append(
        {"input": "key:KeyYLeft", "action": "左避け(R5)",
         "function": "checkDefense", "key": "KeyYLeft",
         "area": {"x": 20, "y": 260, "w": 100, "h": 100}})
    r = ds.validate_design(d)
    check("key-only action with area named",
          codes(r).count("input_key_only_action") == 1
          and "input_no_tap_area" not in codes(r),
          str(codes(r)))
    # Adding a tap: input for the same rule fixes it; the key
    # may stay as an extra.
    d["input_map"].append(
        {"input": "tap:dodge_left", "action": "左避け(R5)",
         "function": "checkDefense",
         "area": {"x": 20, "y": 560, "w": 90, "h": 90}})
    r = ds.validate_design(d)
    check("tap covering same rule passes, key may stay",
          "input_key_only_action" not in codes(r) and r["ok"],
          str(r["errors"]))
    # No rule ids in the action: same handler reachable from a
    # tap input is enough (the good fixture pairs key/tap).
    r = ds.validate_design(good)
    check("key+tap same handler passes",
          "input_key_only_action" not in codes(r), str(codes(r)))
    # Diff prompt for this error carries the lesson/part tags.
    d = copy.deepcopy(good)
    d["input_map"].append(
        {"input": "key:KeyYLeft", "action": "左避け(R5)",
         "function": "checkDefense", "key": "KeyYLeft",
         "area": {"x": 20, "y": 260, "w": 100, "h": 100}})
    p = ds.build_design_diff_prompt(
        d, scope=["layout"], assumptions=d.get("assumptions"))
    check("diff prompt key-only lesson/part present",
          "キー入力しかないアクション" in p
          and "タップボタン配置" in p
          and len(p) <= ds.DESIGN_PROMPT_LIMIT
          - ds.DIFF_PROMPT_FEEDBACK_RESERVE,
          "%d chars" % len(p))
    # invalid role word; unreferenced missing role only warns.
    d = copy.deepcopy(good)
    for st in d["state"]:
        if st["name"] == "guardActive":
            st["role"] = "banana"
    r = ds.validate_design(d)
    check("invalid state role named",
          "state_role_invalid" in codes(r), str(codes(r)))
    d = copy.deepcopy(good)
    for st in d["state"]:
        if st["name"] == "guardActive":
            st.pop("role", None)
    r = ds.validate_design(d)
    check("unreferenced missing role warns, not errors",
          r["ok"] and any(
              w["code"] == "state_role_missing"
              for w in r["warnings"]),
          str(r["errors"]))
    # section is no longer asked for at all (machine fills it
    # from collection); the mapping table left the prompt, the
    # feedback reserve stays.
    mapping = ds._diff_section_mapping_text()
    for scope in (["layout"], ["state"], ["functions"],
                  ["rules"], None):
        p = ds.build_design_diff_prompt(
            good, scope=scope,
            assumptions=good.get("assumptions"))
        check("diff prompt no-section + reserve scope=%s"
              % (scope,),
              mapping not in p
              and "sectionは書かない" in p
              and '"section"' not in p
              and len(p) <= ds.DESIGN_PROMPT_LIMIT
              - ds.DIFF_PROMPT_FEEDBACK_RESERVE
              and "role=position/distance" in p,
              "%d chars" % len(p))
    # feedback attaches as a protected block within the limit.
    p = ds.build_design_diff_prompt(
        good, scope=["state"],
        assumptions=good.get("assumptions"),
        feedback="前回はinput_mapのvalueが文字列でした")
    check("diff prompt carries feedback within limit",
          "前回の差し戻し理由" in p
          and "valueが文字列" in p
          and len(p) <= ds.DESIGN_PROMPT_LIMIT,
          "%d chars" % len(p))
    # unknown collection errors still carry the mapping.
    try:
        ds.parse_design_diff({"ops": [
            {"op": "replace", "collection": "timers",
             "key": "x", "field": "seconds", "value": 1}]})
        check("diff unknown collection error has mapping", False)
    except ValueError as e:
        check("diff unknown collection error has mapping",
              mapping in str(e), str(e)[:120])
    # section prompts state the role rules.
    p = ds.build_design_section_prompt(
        "仕様", rules14, "state")
    check("state prompt demands roles",
          "role=timer" in p and "hp/position/distance" in p)
    p = ds.build_design_section_prompt(
        "仕様", rules14, "layout")
    check("layout prompt demands approach role",
          "role=position/distance" in p)


    # ---- diff partial acceptance (2026-12-12) ----
    # One malformed op must not discard the good ops around it
    # (task 127: a diff fixing 9 of 10 errors was lost whole
    # because the last input_map add had a string value).
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "add", "section": "layout",
         "collection": "input_map", "value": "tap:Reset"},
        {"op": "replace", "section": "layout",
         "collection": "layout.entities", "key": "opponent",
         "field": "y", "value": 420},
        {"op": "replace", "collection": "timers",
         "key": "punch_cooldown",
         "field": "seconds", "value": 0.3}]},
        spec_numbers=SPEC_NUMBERS)
    check("partial diff accepted, good ops kept",
          res["accepted"] and res["partial"]
          and len(res["applied_ops"]) == 1
          and res["after_errors"] < res["before_errors"],
          res["reason"])
    check("dropped ops carry index + reason + code",
          [x["index"] for x in res["dropped_ops"]] == [0, 2]
          and res["dropped_ops"][0]["code"]
          == "DESIGN_DIFF_ADD_ENTRY"
          and res["dropped_ops"][1]["code"]
          == "DESIGN_DIFF_COLLECTION_UNKNOWN"
          and "ops[0]" in res["feedback"]
          and "ops[2]" in res["feedback"],
          str(res["dropped_ops"]))
    # Partial acceptance still stops a worsening diff.
    res = ds.apply_design_diff(good, {"ops": [
        {"op": "replace", "section": "layout",
         "collection": "layout.entities", "key": "opponent",
         "field": "y", "value": 200},
        {"op": "add", "section": "layout",
         "collection": "input_map", "value": "tap:Reset"}]},
        spec_numbers=SPEC_NUMBERS)
    check("partial diff gate still rejects worsening",
          not res["accepted"] and res["design"] is good
          and len(res["dropped_ops"]) == 1
          and res["after_errors"] > res["before_errors"],
          res["reason"])
    # Every op malformed: rejected, design unchanged, all
    # reasons returned for feedback.
    res = ds.apply_design_diff(good, {"ops": [
        {"op": "add", "section": "layout",
         "collection": "input_map", "value": "tap:Reset"},
        {"op": "replace", "collection": "timers",
         "key": "punch_cooldown",
         "field": "seconds", "value": 0.3}]})
    check("all-malformed diff rejected with reasons",
          not res["accepted"] and res["design"] is good
          and len(res["dropped_ops"]) == 2
          and res["before_errors"] == res["after_errors"],
          res["reason"])
    # Apply-level dependency: replacing an entry whose add was
    # dropped fails on its own and is dropped too; the good op
    # around them still lands.
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "add", "section": "layout",
         "collection": "input_map", "value": "tap:Reset"},
        {"op": "replace", "section": "layout",
         "collection": "input_map", "key": "tap:Reset",
         "field": "area",
         "value": {"x": 0, "y": 0, "w": 10, "h": 10}},
        {"op": "replace", "section": "layout",
         "collection": "layout.entities", "key": "opponent",
         "field": "y", "value": 420}]},
        spec_numbers=SPEC_NUMBERS)
    check("dependent op dropped with its prerequisite",
          res["accepted"]
          and [x["index"] for x in res["dropped_ops"]] == [0, 1]
          and res["dropped_ops"][1]["code"]
          == "DESIGN_DIFF_KEY_UNKNOWN"
          and res["after_errors"] < res["before_errors"],
          res["reason"])
    # Semantic dependency: the timer_state reference applies
    # mechanically but the state declaration was dropped, so
    # validation worsens and the whole remaining diff is
    # rejected (safe side), design unchanged.
    d = copy.deepcopy(good)
    for t in d["timing"]:
        t.pop("timer_state", None)
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "add", "section": "state",
         "collection": "state", "value": "diffTimer"},
        {"op": "replace", "section": "state",
         "collection": "timing",
         "key": d["timing"][0]["name"],
         "field": "timer_state", "value": "diffTimer"}]})
    check("semantic dependency rejects whole diff",
          not res["accepted"] and res["design"] is d
          and len(res["dropped_ops"]) == 1
          and "timing_timer_state_unknown"
          in res["new_error_codes"],
          res["reason"] + str(res["new_error_codes"]))
    # No-progress diffs stay accepted (preparatory steps), with
    # the count transition visible in the result.
    res = ds.apply_design_diff(good, {"ops": [
        {"op": "replace", "section": "layout",
         "collection": "top", "field": "title",
         "value": good.get("title")}]})
    check("no-progress diff accepted with counts",
          res["accepted"]
          and res["before_errors"] == res["after_errors"],
          res["reason"])


    # ---- no-section diffs + role candidates (2026-12-12) ----
    # section omitted: accepted, machine fills it in.
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "replace", "collection": "layout.entities",
         "key": "opponent", "field": "y", "value": 420}]},
        spec_numbers=SPEC_NUMBERS)
    check("section-less diff accepted + filled",
          res["accepted"] and not res["dropped_ops"]
          and res["applied_ops"][0]["section"] == "layout"
          and res["after_errors"] < res["before_errors"],
          res["reason"])
    # section present but wrong: corrected, not an error.
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "replace", "section": "timing",
         "collection": "layout.entities",
         "key": "opponent", "field": "y", "value": 420}]},
        spec_numbers=SPEC_NUMBERS)
    check("wrong section auto-corrected",
          res["accepted"] and not res["dropped_ops"]
          and res["applied_ops"][0]["section"] == "layout",
          res["reason"])
    # Role candidates: timer errors list only role=timer states.
    d = copy.deepcopy(good)
    for t in d["timing"]:
        t.pop("timer_state", None)
    r0 = ds.validate_design(d)
    p = ds.build_design_diff_prompt(
        d, result=r0, scope=["state"],
        assumptions=good.get("assumptions"))
    check("diff prompt lists timer candidates only",
          "[参照候補" in p
          and "timing.timer_stateに使える候補" in p
          and '"punchCooldown"' in p.split("[参照候補")[1]
          .split("[仮定一覧")[0]
          and "playerHp" not in p.split("[参照候補")[1]
          .split("[仮定一覧")[0]
          and len(p) <= ds.DESIGN_PROMPT_LIMIT
          - ds.DIFF_PROMPT_FEEDBACK_RESERVE,
          "%d chars" % len(p))
    # No candidate: explicit no-candidate line + unresolved path.
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 300
    r0 = ds.validate_design(d, spec_numbers=SPEC_NUMBERS)
    p = ds.build_design_diff_prompt(
        d, result=r0, scope=["layout"],
        assumptions=good.get("assumptions"))
    check("diff prompt says no approach candidate",
          "approach.stateに使える候補" in p
          and "候補なし" in p
          and "別の意味の名前で代用しない" in p
          and "unresolved" in p,
          p[p.find("[参照候補"):p.find("[参照候補") + 300])
    # With a distance state declared, it becomes the candidate.
    d["state"].append(
        {"name": "enemyDistance", "type": "number",
         "initial": 170, "kind": "normal", "role": "distance",
         "writers": ["update"], "readers": ["update"]})
    p = ds.build_design_diff_prompt(
        d, result=r0, scope=["layout"],
        assumptions=good.get("assumptions"))
    check("diff prompt lists distance candidate",
          '"enemyDistance"' in p.split("[参照候補")[1]
          .split("[仮定一覧")[0]
          and "候補なし" not in p.split("[参照候補")[1]
          .split("[仮定一覧")[0])
    # unresolved return is a valid answer, not a format error.
    res = ds.apply_design_diff(good, {
        "ops": [],
        "unresolved": "role=distanceの状態が無いため先に宣言が必要"})
    check("unresolved diff recorded, not an error",
          not res["accepted"] and res["design"] is good
          and res["unresolved"]
          and "未解決" in res["reason"]
          and not res["dropped_ops"],
          res["reason"])



    # ---- access declaration auto-sync (2026-12-12) ----
    # State-side only: add a timer state declaring writers, set
    # timer_state, do NOT touch function writes.  Sync must fill
    # the function side instead of writer_mismatch rejecting it.
    d = copy.deepcopy(good)
    for t in d["timing"]:
        t.pop("timer_state", None)
    # One dedicated timer state per timing (sharing one state
    # across different seconds is timing_timer_state_shared).
    ops = []
    for t in d["timing"]:
        ops.append({"op": "add", "collection": "state",
                    "value": {"name": "syncTimer_" + t["name"],
                              "type": "number", "initial": 0,
                              "role": "timer",
                              "writers": ["update"],
                              "readers": ["update"]}})
        ops.append({"op": "replace", "collection": "timing",
                    "key": t["name"], "field": "timer_state",
                    "value": "syncTimer_" + t["name"]})
    res = ds.apply_design_diff(d, {"ops": ops})
    upd = [f for f in res["design"]["functions"]
           if f["name"] == "update"][0]
    check("state-side-only access diff accepted via sync",
          res["accepted"]
          and "writer_mismatch" not in codes(res["after"])
          and "syncTimer_punch_cooldown" in (upd.get("writes") or [])
          and "syncTimer_punch_cooldown" in (upd.get("reads") or [])
          and res["synced_access"],
          res["reason"] + str(codes(res["after"])))
    # Function-side only, with the misspelled field name the
    # planner actually used (writers on a function).
    d = copy.deepcopy(good)
    for t in d["timing"]:
        t.pop("timer_state", None)
    ops = [{"op": "replace", "collection": "functions",
            "key": "update", "field": "writers",
            "value": ["syncTimer2_" + t["name"]
                      for t in d["timing"]]}]
    for t in d["timing"]:
        ops.append({"op": "add", "collection": "state",
                    "value": {"name": "syncTimer2_" + t["name"],
                              "type": "number", "initial": 0,
                              "role": "timer",
                              "writers": [], "readers": []}})
        ops.append({"op": "replace", "collection": "timing",
                    "key": t["name"], "field": "timer_state",
                    "value": "syncTimer2_" + t["name"]})
    res = ds.apply_design_diff(d, {"ops": ops})
    st = [x for x in res["design"]["state"]
          if x["name"] == "syncTimer2_punch_cooldown"][0]
    upd = [f for f in res["design"]["functions"]
           if f["name"] == "update"][0]
    check("function-side alias writers folded + synced",
          res["accepted"]
          and "update" in (st.get("writers") or [])
          and "writers" not in upd
          and "syncTimer2_punch_cooldown" in (upd.get("writes") or []),
          res["reason"] + str(codes(res["after"])))
    # Sync does not rescue a worsening diff: unknown writer name
    # stays an error and the gate still rejects new codes.
    d = copy.deepcopy(good)
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "add", "collection": "state",
         "value": {"name": "badTimer", "type": "number",
                   "initial": 0, "role": "timer",
                   "writers": ["noSuchFunction"],
                   "readers": []}}]})
    check("sync keeps unknown writer an error, gate rejects",
          not res["accepted"]
          and "state_writer_unknown" in res["new_error_codes"],
          res["reason"])
    # Already-synced design is untouched by sync.
    synced, changes = ds.sync_access_declarations(good)
    check("sync leaves consistent design identical",
          synced == good and not changes, str(changes))
    # Prompt says one side is enough.
    d = copy.deepcopy(good)
    for t in d["timing"]:
        t.pop("timer_state", None)
    p = ds.build_design_diff_prompt(
        d, result=ds.validate_design(d), scope=["state"],
        assumptions=good.get("assumptions"))
    check("diff prompt says one access side is enough",
          "片方だけでよい" in p
          and "writesにもその名前を入れる" not in p)

    # ---- traceability + loop + warnings (2026-12-12) ----
    # Warnings are visible in the approval summary.
    summary = ds.build_approval_summary(good)
    check("summary shows warnings section",
          "未確認・警告 2件" in summary
          and "hit_initial_in_range" not in summary
          and "既に射程" in summary, summary[:400])
    check("summary shows loop + assumption refs",
          "[メインループ] caller=frame_loop update=update "
          "draw=draw" in summary
          and "kind=input_device" in summary)
    # No loop declaration: update/draw named, not silently roots.
    d = copy.deepcopy(good)
    d.pop("loop", None)
    r = ds.validate_design(d)
    check("missing loop names update and draw",
          codes(r).count("loop_not_declared") == 2,
          str(codes(r)))
    # Loop pointing at the wrong kind.
    d = copy.deepcopy(good)
    d["loop"] = {"caller": "frame_loop", "update": "draw",
                 "draw": "update"}
    r = ds.validate_design(d)
    check("loop kind mismatch named",
          "loop_update_kind_mismatch" in codes(r)
          and "loop_draw_kind_mismatch" in codes(r),
          str(codes(r)))
    # A real caller also satisfies draw (no loop needed for it).
    d = copy.deepcopy(good)
    d.pop("loop", None)
    for f in d["functions"]:
        if f["name"] == "update":
            f["calls"].append("draw")
    r = ds.validate_design(d)
    check("caller satisfies draw, update still needs loop",
          codes(r).count("loop_not_declared") == 1,
          str(codes(r)))
    # Assumption without kind / refs is an error, not silent.
    d = copy.deepcopy(good)
    d["assumptions"] = [{"item": "制限時間",
                         "assumed": "60秒", "reason": "短時間"}]
    r = ds.validate_design(d)
    check("assumption without kind named",
          "assumption_no_kind" in codes(r), str(codes(r)))
    d["assumptions"] = [{
        "item": "制限時間", "assumed": "60秒", "reason": "短時間",
        "kind": "time_limit", "value": 60}]
    r = ds.validate_design(d)
    check("assumption without refs named",
          "assumption_no_refs" in codes(r), str(codes(r)))
    # Ref to a missing element / wrong value.
    d["assumptions"][0]["refs"] = ["timing:match_time"]
    r = ds.validate_design(d)
    check("assumption ref to missing timing named",
          "assumption_ref_unknown" in codes(r), str(codes(r)))
    d["assumptions"][0]["refs"] = ["timing:punch_cooldown"]
    r = ds.validate_design(d)
    check("assumption value mismatch named",
          "assumption_value_mismatch" in codes(r), str(codes(r)))
    # Correct traceability passes: add the 60s timing + state.
    d["state"].append({
        "name": "matchTimer", "type": "number", "initial": 60,
        "role": "timer", "writers": ["update"],
        "readers": ["update", "draw"]})
    for f in d["functions"]:
        if f["name"] == "update":
            f["writes"].append("matchTimer")
            f["reads"].append("matchTimer")
        if f["name"] == "draw":
            f["reads"].append("matchTimer")
    d["timing"].append({"name": "match_time", "seconds": 60,
                        "timer_state": "matchTimer"})
    d["assumptions"][0]["refs"] = ["timing:match_time"]
    r = ds.validate_design(d)
    check("time_limit assumption traced to timing passes",
          r["ok"], str(r["errors"]))
    # initial_in_range vs out-of-range placement.
    d = copy.deepcopy(good)
    d["assumptions"].append({
        "item": "初期距離", "assumed": "射程150以内で直接届く",
        "reason": "開始直後から攻防", "kind": "initial_in_range",
        "value": 150, "refs": ["hit_rules:H1", "hit_rules:H2"]})
    r = ds.validate_design(d)
    check("initial_in_range assumption passes in range",
          r["ok"], str(r["errors"]))
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 200
    r = ds.validate_design(d)
    check("initial_in_range assumption catches out of range",
          "assumption_value_mismatch" in codes(r),
          str(codes(r)))
    # damage assumption vs hit_rules damage field.
    d = copy.deepcopy(good)
    d["assumptions"].append({
        "item": "ダメージ量", "assumed": "1発1", "reason": "体力10",
        "kind": "damage", "value": 2,
        "refs": ["hit_rules:H1"]})
    r = ds.validate_design(d)
    check("damage assumption mismatch named",
          "assumption_value_mismatch" in codes(r),
          str(codes(r)))
    d["assumptions"][-1]["value"] = 1
    r = ds.validate_design(d)
    check("damage assumption traced passes", r["ok"],
          str(r["errors"]))
    # value must appear in assumed itself: reason numbers and
    # existing design values do not count (task 127 damage=10
    # borrowed from reason "初期体力10", assumed "1発あたり1").
    d = copy.deepcopy(good)
    for h in d["hit_rules"]:
        h["damage"] = 10
    d["assumptions"].append({
        "item": "体力およびダメージ量",
        "assumed": "ダメージ量は1発あたり1とする",
        "reason": "初期体力10に対して妥当なため",
        "kind": "damage", "value": 10,
        "refs": ["hit_rules:H1"]})
    r = ds.validate_design(d)
    check("value borrowed from reason named",
          "assumption_value_not_in_text" in codes(r)
          and "assumption_value_mismatch" not in codes(r),
          str(codes(r)))
    # No number in assumed at all is an error, not a silent pass.
    d["assumptions"][-1]["assumed"] = "ダメージ量は控えめにする"
    d["assumptions"][-1]["value"] = 1
    for h in d["hit_rules"]:
        h["damage"] = 1
    r = ds.validate_design(d)
    check("numeric value without text number named",
          "assumption_value_not_in_text" in codes(r),
          str(codes(r)))
    # Several distinct numbers in assumed: value among them
    # passes the check but warns about ambiguity.
    d["assumptions"][-1]["assumed"] = "体力10に対して1発1"
    r = ds.validate_design(d)
    check("ambiguous text numbers warn",
          r["ok"] and "assumption_value_ambiguous"
          in [w["code"] for w in r["warnings"]],
          str(r["errors"]) + str(r["warnings"]))
    # Hint candidates come from assumed only (reason excluded).
    check("hint numbers exclude reason",
          ds._assumption_number_candidates(
              {"assumed": "1発あたり1", "reason": "初期体力10"})
          == [1])
    # reset_input area must overlap the named target entity.
    d = copy.deepcopy(good)
    d["layout"]["entities"].append(
        {"name": "ui_result", "x": 90, "y": 300,
         "w": 300, "h": 200})
    d["assumptions"].append({
        "item": "リセット", "assumed": "結果画面タップ",
        "reason": "再開手順", "kind": "reset_input",
        "refs": ["input_map:tap:reset_button",
                 "layout.entities:ui_result"]})
    r = ds.validate_design(d)
    check("reset area off target entity named",
          "assumption_value_mismatch" in codes(r),
          str(codes(r)))
    for m in d["input_map"]:
        if m["input"] == "tap:reset_button":
            m["area"] = {"x": 190, "y": 350, "w": 100, "h": 100}
    r = ds.validate_design(d)
    check("reset area on target entity passes", r["ok"],
          str(r["errors"]))
    # unchecked: passes only with warning + visible mark.
    d = copy.deepcopy(good)
    d["assumptions"].append({
        "item": "演出", "assumed": "派手にする", "reason": "好み",
        "kind": "unchecked"})
    r = ds.validate_design(d)
    summary = ds.build_approval_summary(d, result=r)
    check("unchecked assumption warns and is marked",
          r["ok"]
          and "assumption_unchecked"
          in [w["code"] for w in r["warnings"]]
          and "【未照合・目視確認】" in summary,
          str(r["warnings"]))
    # Unknown kind is an error (must say unchecked explicitly).
    d["assumptions"][-1]["kind"] = "vibes"
    r = ds.validate_design(d)
    check("unknown assumption kind named",
          "assumption_kind_unknown" in codes(r), str(codes(r)))
    # Approach distance-state initial vs placement distance.
    d = copy.deepcopy(good)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 200
    d["state"].append({
        "name": "distanceState", "type": "number",
        "initial": 150, "role": "distance",
        "writers": ["update"], "readers": ["update"]})
    for f in d["functions"]:
        if f["name"] == "update":
            f["writes"].append("distanceState")
            f["reads"].append("distanceState")
    for h in d["hit_rules"]:
        h["approach"] = {"function": "update",
                         "state": "distanceState",
                         "description": "近づく"}
    r = ds.validate_design(d)
    check("distance initial mismatch named",
          "hit_approach_distance_initial_mismatch"
          in codes(r), str(codes(r)))
    for st in d["state"]:
        if st["name"] == "distanceState":
            st["initial"] = 270
    r = ds.validate_design(d)
    check("distance initial matching placement passes",
          "hit_approach_distance_initial_mismatch"
          not in codes(r), str(codes(r)))
    # Diff can fix loop + assumption refs; prompt lists candidates.
    d = copy.deepcopy(good)
    d.pop("loop", None)
    d["assumptions"] = [{"item": "制限時間", "assumed": "60秒",
                         "reason": "短時間"}]
    p = ds.build_design_diff_prompt(
        d, result=ds.validate_design(d), scope=["layout"],
        assumptions=d["assumptions"])
    check("diff prompt lists assumption ref candidates",
          "仮定のkindは" in p
          and "punch_cooldown" in p
          and "loop.update候補" in p, p[:200])
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "replace", "collection": "loop",
         "field": "caller", "value": "frame_loop"},
        {"op": "replace", "collection": "loop",
         "field": "update", "value": "update"},
        {"op": "replace", "collection": "loop",
         "field": "draw", "value": "draw"},
        {"op": "replace", "collection": "assumptions",
         "key": "制限時間", "field": "kind",
         "value": "unchecked"}]})
    check("diff fixes loop and assumption kind",
          res["accepted"]
          and "loop_not_declared" not in codes(res["after"])
          and "assumption_no_kind" not in codes(res["after"]),
          res["reason"] + str(codes(res["after"])))
    # Diff prompt examples + assumption hints (2026-12-12):
    # op shapes per error kind, numbers/kind candidates per
    # assumption, both protected and within the reserve.
    d = copy.deepcopy(good)
    d.pop("loop", None)
    for e in d["layout"]["entities"]:
        if e["name"] == "opponent":
            e["y"] = 200
    d["state"].append({
        "name": "distanceState", "type": "number",
        "initial": 150, "role": "distance",
        "writers": ["update"], "readers": ["update"]})
    for h in d["hit_rules"]:
        h["approach"] = {"function": "update",
                         "state": "distanceState",
                         "description": "近づく"}
    d["assumptions"] = [
        {"item": "射程", "assumed": "初期配置と射程150pxは"
         "直接届く距離", "reason": "開始直後から"},
        {"item": "制限時間", "assumed": "試合の制限時間は60秒",
         "reason": "短時間"},
        {"item": "リセット", "assumed": "リセット操作は"
         "結果画面でのタップ", "reason": "再開"},
        {"item": "ダメージ量", "assumed": "1発あたり1",
         "reason": "初期体力10"}]
    r = ds.validate_design(d)
    p = ds.build_design_diff_prompt(
        d, result=r, scope=["layout"],
        assumptions=d["assumptions"])
    check("diff prompt examples+hints within reserve",
          len(p) <= ds.DESIGN_PROMPT_LIMIT
          - ds.DIFF_PROMPT_FEEDBACK_RESERVE
          and "[差分の具体例（保護" in p
          and "[仮定の値・kind候補（保護）]" in p,
          "%d chars" % len(p))
    check("diff prompt distance/loop/assumption op shapes",
          '"collection":"state","key":"<距離状態名>",'
          '"field":"initial"' in p
          and "hit_rules.approach.stateでは直らない" in p
          and '"collection":"loop","field":"caller"' in p
          and "add不可" in p
          and '"collection":"assumptions","key":"<仮定item>",'
          '"field":"kind"' in p)
    check("diff prompt dependency op shapes",
          '"collection":"timing","value":{"name":'
          '"<新timing名>","seconds":0,"timer_state":' in p
          and '"field":"damage"' in p
          and '"collection":"input_map","key":"<入力名>",'
          '"field":"area"' in p)
    check("assumption numbers extracted, not invented",
          "射程: 数字[150] kind候補initial_in_range/"
          "hit_threshold" in p
          and "制限時間: 数字[60] kind候補time_limit/"
          "timing_value" in p
          and "ダメージ量: 数字[1] kind候補damage/"
          "state_initial" in p
          and "理由文の数字・既存値は" in p)
    check("assumption kind candidates narrowed per assumption",
          "リセット: 数字なし kind候補reset_input" in p
          and ds._assumption_kind_candidates(
              {"item": "操作", "assumed": "スマートフォン向けに"
               "全アクション（リセット含む）をタップ操作",
               "reason": "スマホ"}) == ["input_device"])
    # Protected blocks are verified untruncated pre-send.
    hints = ds._diff_assumption_hints_text(
        d["assumptions"], r["errors"])
    examples = ds._diff_example_text(d["assumptions"],
                                     r["errors"])
    check("hints/examples blocks ride whole in prompt",
          hints in p and examples in p)
    try:
        ds._verify_diff_prompt(
            "名前一覧なし", {}, "",
            protected_texts=(("差分の具体例", examples),))
        check("verify rejects cut examples block", False)
    except ValueError as e:
        check("verify rejects cut examples block",
              "DESIGN_DIFF_PROMPT_PROTECTED_CUT" in str(e),
              str(e))
    # No relevant errors -> no example/hint blocks (prompt
    # shape unchanged for other fixes).
    p = ds.build_design_diff_prompt(
        good, scope=["layout"],
        assumptions=good.get("assumptions"))
    check("no examples/hints without matching errors",
          "[差分の具体例" not in p
          and "[仮定の値・kind候補" not in p)
    # Spec prompt asks for kind/value/refs.
    p = ds.build_spec_prompt("ボクシング")
    check("spec prompt asks assumption kind/value/refs",
          '"kind"' in p and '"refs"' in p
          and "unchecked" in p)

    # Mechanical diff scope ("allowed", 2026-12-12): telling the
    # planner "only these" in prose did not stop it spreading
    # over every assumption; out-of-scope ops are now dropped
    # with reasons and the in-scope rest is still evaluated.
    d = copy.deepcopy(good)
    d["assumptions"] = [
        {"item": "制限時間", "assumed": "60秒", "reason": "短時間"},
        {"item": "ダメージ量", "assumed": "1発1", "reason": "体力10"}]
    allowed = {"max_ops": 3, "allow": [{
        "collection": "assumptions", "key": "制限時間",
        "fields": ["kind", "value", "refs"]}]}
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "replace", "collection": "assumptions",
         "key": "制限時間", "field": "kind",
         "value": "unchecked"},
        {"op": "replace", "collection": "assumptions",
         "key": "ダメージ量", "field": "kind",
         "value": "damage"},
        {"op": "replace", "collection": "assumptions",
         "key": "制限時間", "field": "assumed",
         "value": "書き換え"}]}, allowed=allowed)
    check("out-of-scope ops dropped, in-scope accepted",
          res["accepted"] and res["partial"]
          and len(res["ops"]) == 1
          and [x["code"] for x in res["dropped_ops"]]
          == ["DESIGN_DIFF_OUT_OF_SCOPE"] * 2
          and "範囲外" in res["feedback"],
          res["reason"])
    check("scope drop leaves other assumption untouched",
          "kind" not in res["design"]["assumptions"][1]
          and res["design"]["assumptions"][0]["assumed"]
          == "60秒")
    # Ops cap: excess in-scope ops drop, earlier ones apply.
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "replace", "collection": "assumptions",
         "key": "制限時間", "field": "kind",
         "value": "unchecked"},
        {"op": "replace", "collection": "assumptions",
         "key": "制限時間", "field": "value", "value": 60}]},
        allowed={"max_ops": 1, "allow": [{
            "collection": "assumptions", "key": "制限時間"}]})
    check("max_ops cap drops excess in-scope op",
          res["accepted"] and len(res["ops"]) == 1
          and res["dropped_ops"][0]["code"]
          == "DESIGN_DIFF_SCOPE_MAX_OPS", res["reason"])
    # Dependency add allowed by collection+op (new key unknown
    # in advance); a replace on another key stays out of scope.
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "add", "collection": "timing",
         "value": {"name": "match_time", "seconds": 60,
                   "timer_state": "punchCooldown"}},
        {"op": "replace", "collection": "timing",
         "key": "punch_cooldown", "field": "seconds",
         "value": 9}]},
        allowed={"allow": [{"collection": "timing",
                            "ops": ["add"]}]})
    check("dependency add in scope, other timing op dropped",
          len(res["ops"]) == 1
          and res["dropped_ops"][0]["code"]
          == "DESIGN_DIFF_OUT_OF_SCOPE", res["reason"])
    # No declaration = legacy behaviour (nothing dropped).
    res = ds.apply_design_diff(d, {"ops": [
        {"op": "replace", "collection": "assumptions",
         "key": "ダメージ量", "field": "kind",
         "value": "unchecked"}]})
    check("no allowed declaration keeps legacy behaviour",
          res["accepted"] and not res["dropped_ops"]
          and res["allowed"] is None, res["reason"])
    # Malformed scope declarations raise instead of silently
    # becoming "everything allowed".
    for bad in ({"allow": []}, {"max_ops": 0},
                {"allow": [{"collection": "nope"}]},
                {"allow": [{"collection": "state",
                            "ops": ["explode"]}]},
                {"bogus": 1}):
        try:
            ds.normalize_diff_allow(bad)
            check("malformed allowed rejected %r" % (bad,), False)
        except ValueError as e:
            check("malformed allowed rejected %r" % (bad,),
                  "DESIGN_DIFF_ALLOW" in str(e), str(e))
    # Prompt carries the enforced scope as a protected block.
    p = ds.build_design_diff_prompt(
        d, result=ds.validate_design(d), scope=["layout"],
        assumptions=d["assumptions"], allowed=allowed)
    check("diff prompt states enforced scope",
          "[今回触ってよい範囲（保護" in p
          and "opsは3件まで" in p
          and "assumptions key=制限時間 "
              "field=kind/value/refs" in p
          and len(p) <= ds.DESIGN_PROMPT_LIMIT
          - ds.DIFF_PROMPT_FEEDBACK_RESERVE,
          "%d chars" % len(p))

    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        return 1
    print("ALL STRENGTH TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
