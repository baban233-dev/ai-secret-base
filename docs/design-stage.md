# 設計書ステージ（2026-12-11）

コード生成前に設計書を凍結するための型と機械照合。
設計書の中身は社員（企画ノア、Gemini優先）が書き、
Museは型と照合だけを担う。本人は承認要約を見て承認してから
コード生成に入る。

## ファイル
- design_stage.py: 型（DESIGN_SCHEMA / design_template）、
  照合（validate_design）、差し戻し文（build_rejection_message）、
  承認要約（build_approval_summary）、
  社員向け依頼文（build_design_prompt。送信はしない）、
  承認記録とゲート状態（save_design / approve_design / gate_state）
- design_stage_test.py / design_gate_test.py + fixtures/:
  ローカル検証用フィクスチャ。
  フィクスチャは型の検証用であり、個別ゲームの設計ではない。

## 設計書JSONの必須セクション
layout / hit_rules / input_map / timing / state / transitions /
functions / rules（任意: invariants）

## 照合で落とすもの（項目名指し）
必須セクション・フィールド欠け、全ルールの担当関数と具体例、
全入力の処理関数、全関数の戻り値（束ね役も必須）、
状態の書き手、宣言に無い名前の参照、呼ぶ相手の存在、
1関数へのルール過半集中、時間の秒統一（ミリ秒疑い）、
当たり判定の具体性（距離/重なり・閾値・境界・ガード/回避）、
具体例の期待値、不変条件と具体例前提の矛盾、
終了・リセット遷移の有無。

## 承認ゲート（2026-12-11組み込み）
正本は成果物フォルダの2ファイル:
- artifacts/task-<id>/design.json（設計書）
- artifacts/task-<id>/design_approval.json（承認記録:
  design_hash / approved_by / approved_at）
design_hash は正規化JSON（sort_keys）の sha256 で、interface /
contracts のハッシュ方式と同一。承認後に設計書を書き換えると
ハッシュ不一致になり、ゲートは自動で閉じる（再承認が必要）。

対象: kind=artifact のゲーム生成タスク（既存の _is_game 判定、
または verify=true。「ゲーム」の語が無い依頼の素通り防止）と
resume_from タスク。verify なしの非ゲーム成果物・テキストは対象外。
内部パッチタスク（patch_of あり。生成過程で機械的に作られる
修正タスクを含む）は親の承認を継承し、個別には止めない。
免除は design_exempt + 理由必須で、tasks テーブルの
design_exempt / design_exempt_reason に記録される。
理由なし免除では開かない。黙って素通りする経路は無い。

効かせ方: 生成入口 run_task と POST /resume、枠回復ループの
手前で照合し、閉じていれば status=waiting_design で待機する
（枠待ち waiting とは別状態なので自動再開ループに拾われない）。
result 文面と design-check の gate_reason で理由が分かる:
no_design / invalid_design / not_approved / approval_stale /
exempt_reason_missing。

## API
- GET /api/tasks/<id>/design-check
  present / valid / approved / hash_match / gate_open /
  gate_reason 等を返す。設計書が無ければ present=false、
  valid=null（従来通り）。
- POST /api/tasks/<id>/design  body: {"design": {...}}
  設計書を保存し照合結果・差し戻し文・承認要約・ゲート状態を
  返す。不合格でも保存可（直し途中を置ける）。
- POST /api/tasks/<id>/design/approve
  body: {"approved_by": "user", "start": true}
  照合合格の場合のみ承認を記録する。不合格・設計書なしは409。
  待機中タスクは承認と同時に生成開始。start=false なら
  承認記録のみで開始しない。
- POST /api/tasks/<id>/design/exempt
  body: {"reason": "...", "start": true}
  理由必須の免除を記録する。start=false なら開始しない。
- POST /api/tasks/<id>/start
  start=false で作ったタスクや承認済み待機タスクの開始。
  ゲートが閉じていれば409で waiting_design に戻す。
- POST /api/tasks（作成時）
  design 同梱可（保存されるが承認は別途必要）、
  design_exempt + design_exempt_reason で免除作成、
  start=false で生成を開始せずに作れる。
  応答に status と design_gate を含む。
- POST /api/design/validate  body: {"design": {...}}
  照合結果・承認要約・差し戻し文を返す。保存しない。
- POST /api/design/prompt  body: {"spec": "...", "rules": [...]}
  社員へ渡す設計依頼文を返す。AI呼び出しはしない。

## 次に社員へ設計書を書かせる手順
1. ゲームタスクを作成する（設計書が無ければ waiting_design で
   待機し、生成は始まらない）。
2. 仕様とルール一覧を用意し、POST /api/design/prompt に
   section を指定してセクション単位の依頼文を作り、ノア
   （Gemini優先）に1セクションずつ書かせる（layout→state→
   functions→rules。functionsが大きければ複数チャンク）。
3. POST /api/tasks/<id>/design/sections/<section> に保存する。
   全て揃うと自動で組み立て・照合される。不合格なら差し戻し
   文をそのままノアへ返し、欠けた項目のセクションだけ
   直させる。
4. 合格したら承認要約を本人へ出し、承認を得る。
5. POST /api/tasks/<id>/design/approve で承認すると生成が始まる。

## 注意
生成が既に走っている最中に設計書を書き換えても、その実行は
途中では止まらない（ゲートは生成開始時点の門番）。次回開始時に
ハッシュ不一致で止まる。


## セクション分割受け取り（2026-12-11追加）
タスク127で、設計書全体を1回の応答で受け取る形が出力上限
（約2,600字でJSONが途中で切れる）に当たったため、4分割で
受け取る方式を追加した。
- layout: title + layout + hit_rules + input_map
- state: timing + state + transitions + invariants
- functions: functions（大きい場合は functions_1〜functions_8
  の複数チャンクで受け取り連結する）
- rules: rules
保存先は artifacts/task-<id>/design_sections/<section>.json。
全グループが揃った時点で自動で design.json へ組み立てて照合
する（明示組み立ても可）。切れた・読めない応答は保存せず、
セクション名指しのエラーを返すので、そのセクションだけ
再依頼できる。承認後にセクションを書き換えると再組み立て
され、ハッシュ不一致でゲートが閉じる（approval_stale）。
依頼文は POST /api/design/prompt に section を指定して作る。
インデントなしコンパクトJSONのみ・出力2,000字以内を指示し、
先行セクションで決まった名前・数字（配置要素、状態変数、
参照関数名、時間）を後段の依頼文に含める。依頼文自体は
1メッセージ上限の安全線3,900字以内に収める（溢れる場合は
仕様文を削り、ルール・型・先行名は削らない）。
想定呼び出し回数: 基本4回（functionsが2チャンクなら5回）
＋照合差し戻し分。

## 承認済み設計書の生成への受け渡し（2026-12-11追加）
ゲート確認だけでなく、承認済み設計書の中身を生成プロンプトへ
渡す。対象は「 present＋照合合格＋承認ハッシュ一致」の設計書
があるタスクのみ。免除タスク・設計書なしの既存タスクの
プロンプトは従来通り変わらない。
- 関数単位生成・単体修復・まとめ生成: 対象関数の契約
  （引数/戻り値/読む・書く状態/呼ぶ関数/具体例）と関係する
  当たり判定・入力・時間・配置の数字
- マニフェスト生成: 設計書全体の表＋関数契約表。FUNCS/DECLS
  は設計書通りに転記するよう指示
- 全体生成（ゲーム/成果物、続き生成含む）: 同じ全体要約
- パッチ: 差し替え対象関数の契約。親タスクの承認を継承。
  resume時は設計書＋承認記録を土台（seed）へコピーし、
  パッチタスクが継承できるようにする
- 承認済み設計書がある場合、仕様シート生成のAI呼び出しは
  省略する（数字の二重決定と矛盾を避けるため）
文字数: プロンプト組み立て時に設計契約を優先し、差し戻し文・
関数一覧・宣言部・依頼文の側を削る。契約自体は予算内で
表の末尾から省略し、省略した旨を明記する（黙って切らない）。
記録: どの設計書（ハッシュ）で生成プロンプトを作ったかを
artifacts/task-<id>/design_use.json に経路別に残す。

## 追加API（2026-12-11）
- POST /api/tasks/<id>/design/sections/<section>
  body: セクションJSONそのもの、{"section_data": {...}}、
  または {"text": "<AI応答の生テキスト>"}。読めない場合は
  400でセクション名指し。全て揃うと自動組み立て・照合し、
  照合結果・差し戻し文・承認要約・セクション状況を返す。
- GET /api/tasks/<id>/design/sections
  保存済み／欠けているセクションとゲート状態。
- POST /api/tasks/<id>/design/assemble
  明示組み立て。欠けがあれば409で欠けを名指し。
- POST /api/design/prompt（拡張）
  body に section（layout/state/functions/functions_1/rules等）、
  任意で prior_sections / task_id（保存済みセクションを先行
  として使う）/ function_names（functionsチャンクの対象）。
  応答に prompt_chars と output_budget_chars を含む。
  section なしの従来応答はそのまま。
- GET /api/tasks/<id>/design-check の応答に sections を追加。

## 照合強化（2026-12-11夜）
タスク127の設計書で拾えなかった穴への対策。
- 必須役割: 全関数に kind（orchestrator/draw/init/state_public/
  logic/input/hit/other）を書かせ、必須4役割（束ね役・描画・
  初期化・状態公開）が各1つ以上あることを照合する。kindが
  無い場合は名前・役割文から推定し、警告を出す（旧設計書の
  互換のため）。推定でも必須役割が揃わなければ不合格。
- 配置と当たり判定: attacker/targetの初期配置の重なりは
  不合格（判定が常時成立）。metricは center_distance /
  vertical_gap / horizontal_gap / box_gap のいずれかで書かせ、
  読めないmetricは不合格。初期配置で既に射程内は警告、
  閾値が画面対角以上は不合格。
- 終了状態とリセット: 終了状態（gameOver相当、kind=endの
  boolean状態変数）が無いと不合格。終了遷移の担当関数が
  終了状態を書いていない場合も不合格。リセット条件が
  状態の条件式だけで操作（タップ/キー等）が無い場合は不合格。
- 仕様数字との照合: validate_design(design, spec_numbers=...)
  / POST /api/design/validate の spec_numbers /
  POST /api/tasks/<id>/design/spec-numbers で保存
  （artifacts/task-<id>/spec_numbers.json、保存後はゲート・
  承認・生成受け渡しの照合にも自動で効く）。形式:
  screen{w,h}、timing_ranges[{name,match,min,max}]、
  timing_values[{name,match,value}]、
  hit_thresholds[{name,match,value}]、
  state_initials[{name,match,value}]、
  entity_sizes[{name,match,w,h}]。matchは設計側の名前への
  部分一致トークン。数字の抽出は呼び出し側の責任で、
  照合側に決め打ちは無い。範囲の時間は設計側も
  {min_seconds,max_seconds,random} で書くこと（固定値は不合格）。
- rulesセクション依頼文にルール総件数とID一覧を明示し、
  「要素数が総件数でない応答は不合格」と伝える。
- 差し戻し文はセクション別（layout/state/functions/rules）に
  グループ化し、件数内訳を冒頭に出す。
