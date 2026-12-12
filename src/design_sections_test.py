"""Local tests for section-split design intake + approved-design
context in generation prompts (2026-12-11). No AI calls: only
prompt builders and design_stage functions are exercised, with
BASE_DIR redirected to a temp dir so real artifacts are untouched.
Fixtures are validation samples only -- not any game's design.
Run: venv/bin/python design_sections_test.py
"""
import copy
import json
import os
import shutil
import sys
import tempfile

import design_stage as ds

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    with open(os.path.join(HERE, "fixtures", name),
              encoding="utf-8") as f:
        return json.load(f)


def split_sections(design):
    return {
        "layout": {k: design[k] for k in
                   ("title", "target_device", "assumptions",
                    "loop", "layout", "hit_rules", "input_map")
                   if k in design},
        "state": {k: design[k] for k in
                  ("timing", "state", "transitions", "invariants")
                  if k in design},
        "functions": {"functions": design["functions"]},
        "rules": {"rules": design["rules"]},
    }


def main():
    failures = []

    def check(label, cond, extra=""):
        print("%s %s %s" % ("OK " if cond else "NG ", label, extra))
        if not cond:
            failures.append(label)

    tmp = tempfile.mkdtemp(prefix="design-sections-test-")
    ds.BASE_DIR = tmp
    good = load("good_fixture_boxing_minimal_NOT_A_REAL_DESIGN.json")
    secs = split_sections(good)
    try:
        # (a) 4 sections -> assemble -> valid + summary
        tid = 910001
        saved = None
        for name in ("layout", "state", "functions"):
            saved = ds.save_design_section(tid, name, secs[name])
            check("a: %s saved, not yet assembled" % name,
                  not saved["assembled"])
        # last section as raw compact AI-style text
        saved = ds.save_design_section(
            tid, "rules",
            json.dumps(secs["rules"], ensure_ascii=False,
                       separators=(",", ":")))
        check("a: complete set auto-assembles", saved["assembled"])
        gate = saved["gate"]
        check("a: assembled design valid", gate["valid"] is True,
              "errors=%s" % gate["errors"])
        check("a: approval summary present",
              "当たり判定" in gate["summary"]
              and "checkPunch" in gate["summary"])
        check("a: unapproved gate closed",
              not gate["gate_open"]
              and gate["gate_reason_code"] == "not_approved")

        # (b) missing sections named; no assembly / approval
        tid2 = 910002
        ds.save_design_section(tid2, "layout", secs["layout"])
        st = ds.design_sections_status(tid2)
        check("b: missing named",
              st["missing_sections"] == ["state", "functions",
                                         "rules"],
              str(st["missing_sections"]))
        try:
            ds.assemble_design(tid2)
            check("b: assemble blocked", False)
        except ValueError as e:
            check("b: assemble blocked naming missing",
                  "DESIGN_SECTIONS_MISSING" in str(e)
                  and "functions" in str(e), str(e))
        try:
            ds.approve_design(tid2, "test", "2026-12-11T00:00:00")
            check("b: approve blocked", False)
        except ValueError as e:
            check("b: approve blocked",
                  str(e) == "DESIGN_NOT_PRESENT")

        # (c) truncated JSON section rejected, not stored
        truncated = json.dumps(secs["state"], ensure_ascii=False)[:400]
        try:
            ds.save_design_section(tid2, "state", truncated)
            check("c: truncated rejected", False)
        except ValueError as e:
            check("c: truncated rejected naming section",
                  str(e).startswith("SECTION_JSON_UNREADABLE:state"),
                  str(e)[:90])
        st = ds.design_sections_status(tid2)
        check("c: truncated not stored",
              "state" not in st["present_sections"]
              and "state" in st["missing_sections"])

        # (d) functions in 2 chunks
        tid3 = 910003
        funcs = secs["functions"]["functions"]
        ds.save_design_section(tid3, "layout", secs["layout"])
        ds.save_design_section(tid3, "state", secs["state"])
        ds.save_design_section(tid3, "functions_1",
                               {"functions": funcs[:4]})
        ds.save_design_section(tid3, "functions_2",
                               {"functions": funcs[4:]})
        saved = ds.save_design_section(tid3, "rules", secs["rules"])
        check("d: chunked functions assemble valid",
              saved["assembled"] and saved["gate"]["valid"] is True,
              "errors=%s" % saved["gate"]["errors"])
        check("d: chunks recorded",
              saved["sections"]["function_chunks"]
              == ["functions_1", "functions_2"])

        # (e) section prompts: size + prior names + compact order
        rules14 = [{"id": "R%d" % i,
                    "description": "ルール%dの説明文です" % i}
                   for i in range(1, 15)]
        long_spec = "仕様の文章。" * 900
        prior = {"layout": secs["layout"], "state": secs["state"]}
        for name in ("layout", "state", "functions_1", "rules"):
            prompt = ds.build_design_section_prompt(
                long_spec, rules14, name, prior_sections=prior,
                function_names=["checkPunch", "update"])
            check("e: prompt %s within limit" % name,
                  len(prompt) <= ds.DESIGN_PROMPT_LIMIT,
                  "%d chars" % len(prompt))
            check("e: prompt %s compact-json order" % name,
                  "インデントなしのコンパクトJSON" in prompt
                  and "%d字以内" % ds.SECTION_OUTPUT_BUDGET
                  in prompt)
        prompt = ds.build_design_section_prompt(
            "仕様", rules14, "functions_1", prior_sections=prior,
            function_names=["checkPunch"])
        for needle in ("opponent", "enemyHp", "checkPunch",
                       "punch_cooldown=0.3"):
            check("e: prior name %s in functions prompt" % needle,
                  needle in prompt)

        # generation prompt context (f) and legacy prompts (g)
        import app as sb
        sb.BASE_DIR = tmp
        ds.approve_design(tid, "test", "2026-12-11T00:00:00")
        task = {"id": tid, "title": "テストゲーム",
                "content": "依頼文", "patch_of": None,
                "design_exempt": 0, "design_exempt_reason": ""}
        decls = "let playerHp = 10;\nlet enemyHp = 10;"
        sig = "checkPunch(action): パンチ\nupdate(dt): 更新"
        prompt = sb._single_function_prompt(
            task, "checkPunch", "action", "パンチ判定", decls, sig,
            feedback="前回不合格")
        check("f: function prompt has contract",
              "対象関数の契約: checkPunch(action)" in prompt
              and "damage" in prompt)
        check("f: function prompt has example + numbers",
              "具体例" in prompt and "punch_cooldown=0.3" in prompt
              and "tap:left_punch_button" in prompt)
        check("f: function prompt within limit",
              len(prompt) <= 3900, "%d chars" % len(prompt))
        ctx = sb._design_ctx_overview(task, "manifest")
        check("f: overview has tables + contracts",
              "閾値=150" in ctx and "- update(dt)" in ctx
              and "enemyHp" in ctx, "%d chars" % len(ctx))
        fitted = sb._fit_design_prompt("見出し", ctx,
                                       ["依頼：" + "あ" * 5000])
        check("f: fitted prompt keeps contract, within limit",
              len(fitted) <= 3850 and "- update(dt)" in fitted,
              "%d chars" % len(fitted))
        code = ("let playerHp = 10;\n"
                "function checkPunch(action) { return 1; }\n"
                "function update(dt) { return []; }\n")
        funcs_map = sb._extract_functions(code)
        patch_task = {"id": 910010, "title": "修正",
                      "content": "checkPunch を直して",
                      "patch_of": tid, "design_exempt": 0,
                      "design_exempt_reason": ""}
        pprompt = sb._patch_prompt(patch_task, code, funcs_map)
        check("f: patch prompt inherits parent contract",
              "対象関数の契約: checkPunch(action)" in pprompt,
              "%d chars" % len(pprompt))
        check("f: patch prompt within limit",
              len(pprompt) <= 3850, "%d chars" % len(pprompt))
        use_path = os.path.join(tmp, "artifacts", "task-%d" % tid,
                                "design_use.json")
        rows = json.load(open(use_path, encoding="utf-8"))
        check("f: design use recorded with hash",
              any(r["route"] == "function"
                  and r["design_hash"] == ds.design_hash(
                      ds.load_design(tid)) for r in rows),
              str(rows)[:160])

        # (g) no design / exempt: legacy prompt unchanged
        plain = {"id": 910020, "title": "テストゲーム",
                 "content": "依頼文", "patch_of": None,
                 "design_exempt": 0, "design_exempt_reason": ""}
        legacy = sb._single_function_prompt(
            plain, "checkPunch", "action", "パンチ判定", decls, sig)
        expected = (
            "次の関数のコードだけを出力してください（この関数以外は書かない。前置き・説明・コードフェンス禁止）。\n"
            "関数：checkPunch(action) — パンチ判定\n40行以内・1,700字以内（上限1,900字。超えると静的チェックP6で不合格になり、分割して作り直しになる）、コメントなし。宣言部にある名前だけを使い、新しい名前を発明しないこと。\n\n"
            "宣言部：\n%s\n\n関数一覧：\n%s\n\n依頼：テストゲーム"
            % (decls, sig))
        check("g: no-design prompt is legacy text",
              legacy == expected)
        exempt = dict(task, design_exempt=1,
                      design_exempt_reason="test")
        check("g: exempt task gets no design context",
              sb._design_ctx_overview(exempt, "whole") == ""
              and sb._design_ctx_for_function(
                  exempt, "checkPunch", "function") == "")
        pprompt_plain = sb._patch_prompt(
            dict(patch_task, patch_of=910020), code, funcs_map)
        check("g: patch without design has no contract block",
              "承認済み設計書" not in pprompt_plain)

        # section change after approval closes the gate visibly
        changed = copy.deepcopy(secs["layout"])
        changed["layout"]["entities"][0]["y"] = 560
        saved = ds.save_design_section(tid, "layout", changed)
        check("stale: reassembly after section change",
              saved["assembled"]
              and saved["gate"]["approval_stale"]
              and not saved["gate"]["gate_open"]
              and saved["gate"]["gate_reason_code"]
              == "approval_stale")
        check("stale: approved_design now withheld",
              ds.approved_design(tid) == (None, None))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        print("FAILURES:", failures)
        return 1
    print("ALL SECTION TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
