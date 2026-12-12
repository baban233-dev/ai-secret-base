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

## 意味検査＋仕様段階（2026-12-12、本人決定）
タスク127の設計書が照合36→0で合格したのに、初期距離約165px＞
射程150pxで当たらない・回避がキーだけでスマホ不可・誰も呼ばない
判定関数・タイマー状態なし・リセット担当なし、という意味の穴が
残った対策。存在・整合の検査に「遊べるか」の意味検査を足した。
- 対象デバイス: 設計書の target_device。既定は smartphone
  （スマホ・縦画面480×800・タップ操作）。固定ではなく既定で、
  PCキー操作のゲームは依頼時に keyboard（pc可）と宣言する。
  未宣言はsmartphone扱い、不正値は不合格。smartphoneでは
  input_map全件にタップ領域area必須、keyboardでは全件にkey必須。
- 配置と射程: 初期配置が射程外の距離型判定は、近づく手段
  approach{function,state,description}（担当関数/状態への参照を
  検証）が無ければ不合格。重なり不合格・射程内警告は従来通り。
- 到達可能性: input_map参照関数・入口役割（init/state_public）・
  遷移担当関数・メインループ宣言を起点にcallsをたどり、到達
  できない関数は不合格（rules/hit_rules/状態の書き手に名前が
  あるだけでは到達扱いしない。orchestrator/drawはloop宣言か
  呼び出し元必須。詳細は末尾の節）。
- 時間: timing各項目に timer_state（宣言済み状態で書き手あり）
  必須。時間を数える者がいない時間定義は不合格。
- リセット: kind=reset遷移に担当関数functionと、対応する
  input_map（遷移のinput名、または担当関数へつながる入力）必須。
  条件文にタップと書くだけでは通らない。
- 具体例: 距離の前提が全射程の外なのに当たる期待値の具体例は
  不合格（判定関数・kind=hitに限定した決定的検査）。
- エラーは従来通りセクション別差し戻し文で名指しされる。
  良い例フィクスチャは新しい型（target_device/assumptions/
  timer_state/リセット入力つき）に更新済み。

仕様段階の空白発見（型はMuse、案と仮定はノア、決定は本人）:
- POST /api/design/prompt body: {"stage":"spec","idea":"案の自由文",
  "target_device":"smartphone"|"keyboard"}（ideaだけでも可）で、
  ノア向け仕様依頼文を返す。AI呼び出しはしない。
- 依頼文は観点（勝敗・操作・配置と距離・移動・時間・状態・
  終了とリセット・画面の反応・難易度）を渡し、decided（案で
  決まっていたこと）と assumptions（仕様に無く推奨案を採用した
  こと [{item,assumed,reason,kind,value,refs}]）を分けて
  書かせる（kind/refsの詳細は末尾の節）。空白はほぼ
  ノアの推奨で進め、途中で本人へ質問させない。仮定は承認要約の
  [仮定一覧] で最後にまとめて本人へ見せる。
- 設計書は target_device と assumptions を持ち、layoutセクション
  で受け取る。セクション依頼文へ対象デバイスと仮定を引き継ぎ
  （POST /api/design/prompt の target_device / assumptions、
  または保存済みlayoutセクションから）、承認要約にも
  [対象デバイス] と [仮定一覧] を表示する。
- セクション依頼文の厳守事項も意味検査に合わせて更新済み
  （射程内か近づく手段、スマホでは全アクションにタップ、
  timingにはタイマー状態、リセットには入力と担当関数、
  到達できない関数を作らない）。

## 差分形式の受け取り（2026-12-12、本人決定）
セクション全体を書き直させると、直すたびに別の場所が壊れた
（タスク127: 意味検査13件→セクション書き直しで36件。宣言に無い
状態名の発明・timing形式破損など）。直し方は差分形式に変える。
- 形式: {"ops":[{op,section,collection,key,field,value}]}
  opは replace（既存項目のフィールド変更・同key項目の置換）/
  add（新しい項目の追加）/remove（項目・フィールド削除）。
  collectionは top（title/target_deviceのみ）/assumptions/
  layout.screen/loop/layout.entities/hit_rules/input_map/timing/state/
  transitions（keyは "from->to"）/invariants/functions/rules。
  セクション全体・設計書全体の置換は受け付けない。
  上限: ops24件・全体2,400字・1つのvalue900字。
- 適用: 機械が現在の設計書のコピーへ適用し、触っていない項目は
  一切変えない。受理時は design.json を保存し、セクション
  ファイルも機械的に同期する（内容は変えない）。
- 差分ゲート: 適用前後で照合し、不合格件数が増える差分と、
  新しい種類の不合格コードが出る差分は不受理（design.jsonは
  無変更のまま差し戻す）。両方見る理由: 件数だけだと古い不合格
  5件を新しい不合格5件と交換でき、新コードだけだと同じ不合格の
  増殖を止められない。依存する変更（タイマー状態のaddとtiming
  へのtimer_state設定など）は同じ差分にまとめる。
- 記録: 受理・不受理とも artifacts/task-<id>/design_diffs/ に
  ops・前後件数・前後ハッシュを残す。
- 名前一覧の保護（2026-12-12）: 差分依頼文の前半に、差分で
  参照しうる全識別子（assumptions/layout.entities/hit_rules/
  input_map/timing/state/transitions/invariants/functions/rules
  のkeyそのまま）を独立した保護ブロックで置く。「一覧に無い
  名前を発明しない。新しい名前が必要なら宣言のaddも同じ差分に
  入れる」と明記する。依頼文上限3,900字を超える場合は、詳細な
  関係項目→仮定の詳細文の順にだけ削り、名前一覧・不合格項目・
  出力形式は切らない。生成時に上限内・名前一覧が省略なく全て
  含まれていることを機械確認し、保護ブロックだけで上限を超える
  場合は途切れた依頼文を返さず、scopeを分けるようエラーにする
  （APIは400）。不明keyの差し戻し文にも、そのcollectionの
  既存key一覧を付ける。
- API:
  - POST /api/design/prompt body: {"stage":"diff","task_id":N,
    "scope":["layout"|"state"|"functions"|"rules",...],
    "assumptions":[...],"target_device":...}
    現在の不合格（scope分）と関係する現在の項目・仮定一覧・
    対象デバイスを含む差分依頼文を返す。AI呼び出しはしない。
  - POST /api/tasks/<id>/design/diff
    body: {"ops":[...]} または {"text":"<AI応答の生テキスト>"}。
    accepted / before_errors / after_errors / new_error_codes と
    通常の照合結果・承認要約を返す。不受理でも200で
    accepted=false（形式不正は400）。承認は別途必要で、
    このAPIで生成は始まらない。

## section対応表・差し戻し余白・状態role検査（2026-12-12、本人決定）
タスク127の差分試行4回（13→6件）で残った失敗への対策。
失敗は section と collection の混同（例 section:"timing"、
正しくは "state"）と応答上限超過で、依頼文が上限3,900字
ちょうどまで埋まるscopeでは前回の差し戻し理由を添える
余地がなかった。また受理された差分の approach 宣言が状態に
playerHp（体力）を使っており、名前が存在するので機械照合を
通ったが意味が合わなかった（仮定「初期距離は射程内で直接
届く」とも食い違う）。本人の指示は意味違いをなるべく消すこと。

- section対応表: 差分依頼文の出力形式（保護ブロック、切られない
  位置）に collection→section の対応表を明記する
  （layout: top/assumptions/layout.screen/layout.entities/
  hit_rules/input_map | state: timing/state/transitions/
  invariants | functions: functions | rules: rules）。
  不明section/collectionのエラー文にも同じ対応表を付ける。
- 差し戻し余白: 差分依頼文は通常、差し戻し理由を添える余白
  500字（DIFF_PROMPT_FEEDBACK_RESERVE）を残して生成する
  （上限3,900字のうち3,400字まで。詳細項目・仮定詳細の順に
  削り、名前一覧・対応表・不合格・出力形式は切らない）。
  POST /api/design/prompt の stage=diff に feedback（または
  rejection_reason）を渡すと、差し戻し理由が保護ブロックとして
  依頼文に入る（長すぎる理由は余白内に収まるよう末尾省略）。
  応答に feedback_reserve_chars を含む。送信前チェックは
  上限（余白込み）・名前一覧全件・対応表の有無を見る。
  保護ブロックだけで余白を確保できない場合は、途切れた
  依頼文を返さず scope を分けるようエラーにする（APIは400）。
- 状態role: state各項目に role（意味の役割）を宣言させる。
  語彙は hp（体力）/ position（位置）/ distance（距離）/
  timer（タイマー）/ flag（フラグ）/ score（スコア）/
  phase（局面）/ other（その他）。kind（normal/end）とは
  別フィールドで、kindがrole語彙の場合のみ互換として読む。
  名前からの役割推測はしない（推測で通すと意味違いが残る）。
- 役割検査: approach.state は role=position/distance で
  なければ不合格（playerHp型を名指し。role未宣言も不合格）。
  approach.function がその状態の書き手（writers）でなければ
  不合格。timing.timer_state は role=timer でなければ不合格
  （未宣言も不合格）。初期配置が射程内なのに approach が
  宣言されていたら矛盾として不合格（配置を離すか宣言を消す
  よう差し戻す。仮定文の自然言語解析はしない）。
- 要求範囲: role必須（不合格）は approach/timer から参照
  される状態に限定する。全状態に必須にすると既存設計書が
  参照されない状態のrole欠けで大量に不合格になり、差分の
  対象がぼやけるため。未参照状態のrole欠けは警告
  （state_role_missing）、語彙外のroleは不合格
  （state_role_invalid）。依頼文（全体・セクション・差分）は
  全状態へのrole記入を求める。

## 差分ゲートの部分受理（2026-12-12、本人決定）
タスク127の差分試行で、良いopsが混ざった差分が最後の1opの
形式エラー（input_map addのvalueが文字列）で全体不受理になり、
内容が台帳に残らなかった。ノアは前回を覚えていないため、
捨てられた良い内容は次回に残らない。対策として部分受理にする。

- 適用: opsを1件ずつコピーへ適用する。形式エラー
  （section/collection混同・value形状など）のopと、適用できない
  op（不明key・重複add・項目オブジェクトでないvalueなど）は、
  番号（index）・理由・コード付きで落とし、残りのopsを評価する。
  落としたopは応答の dropped_ops と記録
  （design_diffs/）に残り、diff_feedback として次回依頼文の
  feedback にそのまま使える。
- ゲートは従来どおり: 部分適用後も、不合格件数が増える差分と
  新しい種類の不合格コードが出る差分は全体不受理で、
  design.jsonは無変更。部分受理でも悪化は止める。
- 依存の扱いは安全側の2段: 適用レベルの依存（落としたaddの
  項目を後続opが置換する等）は後続opも適用できず理由付きで
  落ちる。意味レベルの依存（落とした宣言を後続opが参照し、
  機械的には適用できるが照合が悪化する）はゲートが全体を
  不受理にする。
- 全opsが形式エラーの場合は不受理で、全理由を返す。
  JSON自体が読めない・ops上限/文字数上限の超過・セクション
  全体置換は従来どおり全体エラー（APIは400）。
- 不合格件数が減らない差分は従来どおり受理する（準備段階の
  差分を止めないため）。応答・記録に before_errors /
  after_errors / partial / ops_applied / ops_dropped を含め、
  件数推移が見えるようにする。
- 注意: 部分受理でも、残りのopsが新しい不合格を作れば全体
  不受理になる。タスク127の保存済み3回目応答で確認したところ、
  形式エラー1件を落としても、追加した状態のwriters宣言と
  関数側writes宣言の不一致（writer_mismatch）9件が新たに
  出るため、10件→11件で全体不受理だった（コピー上で確認、
  本体には未適用）。

## section指定の廃止・役割候補の提示（2026-12-12、本人決定）
章/項目一覧の混同と意味違いは、プロンプトの書き方では消し
切れない（3者AIの意見も一致）。間違えようがない形に変える。

- section指定の廃止: 差分opsでsectionは任意。collectionから
  機械が補い、sectionが書いてあって間違っていてもcollectionが
  正しければ機械が直して受け付ける（形式エラーにしない）。
  collection自体が不明な場合は従来どおりエラー（部分受理の
  対象で、そのopだけ落ちる。エラー文の対応表は残す）。
  依頼文の出力形式・例からsectionを外し「sectionは書かない」
  と明記。対応表は依頼文から外した（文字数節約）。
  既存のsection付き差分も受け付ける。
- 役割候補の提示: 差分依頼文に、不合格の種類に応じて参照候補を
  絞って提示する保護ブロックを入れる。approach系の不合格なら
  role=position/distanceの状態だけ、timer_state系なら
  role=timerの状態だけを「使える候補」として明示し、候補以外を
  その欄に書かないよう指示する。名前一覧保護ブロックは維持。
- 候補が無い場合: 「候補なし。先にその役割の状態を追加する
  こと（書き手の関数のwritesにも入れる）。別の意味の名前で
  代用しない」と明記し、段階を分ける。追加できない場合は
  {"ops":[],"unresolved":"理由"} で返してよく、機械側は
  形式エラーにせず未解決として記録する（応答・記録に
  unresolvedが入る。受理はしない）。

## 書き手・読み手宣言の自動同期（2026-12-12、本人決定）
状態側 writers/readers と関数側 writes/reads は、同じ関係
（どの関数がどの状態を書く/読むか）の二重指定。タスク127では
状態追加と両側の同時更新をそろえられず、approach自体は正しい
差分が writer_mismatch だけで2回落ちた。section/collectionと
同じ構造なので、片方を正とするのではなく和集合を正として
機械が自動同期する（sync_access_declarations、差分適用後の
候補に対して実行し、同期内容は応答・記録の synced_access に残る）。
- どちらか片方に書いてあれば、もう片方へ機械が補う。
  依頼文も「片方だけでよい」と明記する。
- 意図的な不一致に意味は無い（同じ関係の2つの書き方）ため、
  和集合で意味は変わらない。アクセスを消す場合は両側から
  同じ差分で消す（片側だけ消すと他方から復活する）か、
  状態/関数自体を消す。
- 読み手側（readers/reads）も同じ二重指定なので同様に同期する
  （従来は不一致検査自体が無かった）。
- 欄名の取り違え（関数側に writers、状態側に writes 等）は
  正しい欄へ畳み込む。
- 存在しない状態/関数名は同期せず、従来通り照合エラーになる。
  差分ゲート（悪化・新コードの不受理）は同期後もそのまま効く。

## 警告表示・メインループ・仮定の対応付け（2026-12-12、本人決定）
照合0件合格でも承認要約で留保4件が出た（仮定「初期距離は
射程内」vs実際は射程外＋approach、drawを誰も呼ばない、
リセット領域が結果画面でなく左上、制限時間60秒に対応する
timingなし）。共通原因は、仮定が表示専用の自由文で設計要素への
対応付けが無く、警告が承認要約に出なかったこと。第1段階＋
第2段階を実装した（第3段階=入力の対象要素/有効局面の必須化と
role全状態必須化は未実装）。

第1段階:
- 警告表示: build_approval_summary に [⚠ 未確認・警告 N件]
  欄を追加し、警告がある限り全件表示する（無ければ「なし」）。
  ゲートは警告で止めないが、「合格=全部確認済み」という誤解を
  消す。メインループと仮定の照合宣言（kind/value/refs）も
  要約に表示する。
- メインループ宣言: 設計書に loop:{caller,update,draw} を追加
  （layoutセクションで受け取り、差分collection=loop、
  field=caller/update/drawで直せる）。到達可能性の入口は
  init/state_publicだけを無条件に認め、orchestrator/drawは
  loop宣言か、誰かのcallsに現れる呼び出し元が無ければ
  loop_not_declared で不合格（遷移担当・入力担当であることは
  毎フレーム呼ばれることにはならない）。loopの参照先が
  存在しない/kindが合わない場合も名指しで不合格。
- 距離状態の初期値: approachの距離role状態のinitialが、初期
  配置から計算した距離（metric値）と許容誤差±2px
  （APPROACH_DISTANCE_TOLERANCE_PX）を超えて食い違えば
  hit_approach_distance_initial_mismatch で不合格。
  role=positionの状態は比較対象にしない。

第2段階（仮定の対応付け）:
- 仮定の形: {item,assumed,reason,kind,value,refs}。kindの語彙は
  time_limit（制限時間）/timing_value/initial_in_range
  （初期射程内）/hit_threshold/damage（ダメージ量）/
  reset_input/input_device/state_initial/unchecked の9種。
  refsは "collection:key" 形式で設計要素を指す
  （timing:名前、hit_rules:H1、input_map:tap:Reset、
  layout.entities:ui_result、state:状態名、functions:関数名、
  transitions:id、rules:id、target_device）。
- 照合: kindなしは assumption_no_kind、語彙外は
  assumption_kind_unknown、参照なしは assumption_no_refs、
  参照先が無い/種類が合わないは assumption_ref_unknown/
  assumption_ref_type、値が無い/食い違うは
  assumption_value_missing/assumption_value_mismatch で不合格。
  種類ごとの意味照合: time_limit/timing_valueはtimingのseconds
  と一致、hit_thresholdはthresholdと一致、damageはhit_rulesの
  damage欄（新設。1発のダメージ量）と一致、state_initialは
  initialと一致、initial_in_rangeは初期配置が実際に射程内
  （valueがあればthresholdとも一致）、reset_inputは入力が
  リセット遷移につながり、layout.entitiesを併記した場合は
  タップ領域がその要素と重なること、input_deviceは
  target_deviceと一致し、input_mapを併記した場合はarea/keyが
  揃っていること。
- 未照合の扱い: 語彙に無い仮定は kind:"unchecked" と明示した
  場合だけ通す。警告 assumption_unchecked が出て、承認要約の
  仮定行に【未照合・目視確認】印が付く。明示なしに静かに
  通ることはない。
- ダメージ量の欄: hit_rules[].damage を新設した（正の数値で
  なければ hit_damage_invalid）。全判定に必須ではなく、
  kind=damageの仮定が参照した判定では値の一致が必須になる。
- 依頼文: 仕様段階・設計全体・セクション・差分の各依頼文を
  そろえた。仮定は理由・kind/value/refsごと引き継ぎ（理由が
  途中で落ちない）、差分依頼文では仮定refs/loopの参照候補を
  保護ブロックで提示する（名前一覧から選ばせる）。
- 良い例フィクスチャは新基準（loop宣言、仮定kind=input_device
  ＋refs、hit_rules damage）に更新済み。警告は初期射程内2件が
  残り、承認要約に表示される。

## 差分依頼文の具体例・仮定ヒント（2026-12-12、本人決定）
タスク127の差分試行で、距離初期値を直すのに hit_rules 側
approach.state を書き換え続け状態側 initial に進まない、
仮定対応付けで値の発明（射程100・ダメージ10等）と
kind/refs の組み合わせずれが繰り返された。loop は差分の
具体例を示したら通ったため、形の提示を仕組みにする。
- 具体例ブロック（保護）: 不合格の種類に応じた op の形を
  プレースホルダで示す（その設計の答えは書かない）。
  距離初期値=state の initial replace（approach.state では
  直らない旨と配置移動の形も明記）、loop=field単位replace
  （add不可）、仮定=kind/value/refs の field replace 3件、
  依存追加=timing add＋仮定refs（timer状態が無ければ
  role=timer の state add も）/ hit_rules damage replace＋
  仮定refs / input_map area replace＋仮定refs
  （input_map＋layout.entities、areaは対象要素と重ねる）。
  依存例は、不合格仮定の kind 候補・宣言済み kind に
  関係するものだけ入れる。
- 仮定ヒント（保護）: 不合格仮定ごとに、仮定文
  （item/assumed/reason）から機械抽出した数字と、キーワード
  で絞った kind 候補を提示する。「valueの数値は仮定文
  （assumed）の数字だけから選ぶ（理由文の数字・既存値は
  不可）。input_deviceはtarget_device既存値」と明記。
  数字候補もassumedだけから抽出する（下の節）。候補は目安で、合わなければ
  他kind、語彙外は unchecked 明示が許される。リセット/
  デバイスの判定は item+assumed のみで行い、理由文の
  「スマホ」やアクション列挙中の「リセット」で誤判定しない。
- 上限3900字・名前一覧保護・差し戻し余白500字は維持。
  具体例/ヒントが入る場合は、同じ不合格コードの2件目以降
  は path のみ（同上）にして全 path は残し、汎用出力例は
  具体例への参照に替える。送信前チェック
  （_verify_diff_prompt の protected_texts）で具体例・
  ヒントが途切れていないことを検証し、途切れた依頼文は
  返さず scope 分割を促すエラーにする。

## 差分の範囲の機械強制（2026-12-12、本人決定）
タスク127の差分試行で、「今回はこの2件だけ」と指示しても
ノアが仮定全部に手を広げ、範囲外の形の誤りで差分全体が
落ち続けた。距離は「ops1件だけ」限定で閉じたため、範囲の
限定を指示文ではなく機械強制にする。
- 宣言: allowed = {"max_ops": N, "allow": [{"collection": ...,
  "key"/"keys": ..., "field"/"fields": ..., "op"/"ops": ...}]}
  （リスト単体は {"allow": [...]} の省略形）。entryは
  collectionが一致し、指定された制限（key/field/op）が全て
  一致したopだけを許可する。"*"または省略はその軸で無制限。
  add opの対象keyは追加する項目の識別子から読むので、依存
  要素の追加は collection+op だけで許可できる（新しい名前を
  事前に決めなくてよい）。
- 依頼文: POST /api/design/prompt stage=diff に allowed を
  渡すと、許可範囲が保護ブロックとして依頼文に入る
  （途切れた依頼文は返さずscope分割を促すエラー）。
- 適用: POST /api/tasks/<id>/design/diff に同じ allowed を
  渡すと、範囲外opsと件数上限を超えたopsは理由付き
  （DESIGN_DIFF_OUT_OF_SCOPE / DESIGN_DIFF_SCOPE_MAX_OPS）で
  落とし、残りを部分受理の仕組みで評価する。件数上限は
  範囲内opsに対して数える（範囲外opsが枠を食わない）。
  落とした記録は dropped_ops / diff_feedback / design_diffs/
  の記録（allowed含む）に残り、次回依頼のfeedbackに使える。
  悪化ゲート（件数増加・新コードで全体不受理）は従来通り。
- allowed指定なしは従来通り（後方互換）。形式不正な宣言は
  DESIGN_DIFF_ALLOW_* エラーで、黙って「全部許可」には
  ならない。

## 失敗台帳（2026-12-12、本人決定）
ノアは毎回まっさらな状態で依頼を受けるため、失敗の記憶は
仕組み側が持つ。差分の不受理・落としたops・新しい照合
不合格のたびに、design_lessons.py が design_lessons.json
（bug_patterns.json と同じJSONファイル方式）へ自動記録する。
- 記録: 各教訓に機械が付箋を付ける（不合格コード／触って
  いたcollection・field／作業種類）。「何を間違えたか」と
  「正しい形」を一般形で持ち（その設計の名前・数値は入れ
  ない）、同じ失敗の繰り返し回数を数える。全体形式エラー
  （JSONが読めない等）も記録する。
- 成功例: 受理された差分の形も台帳に残す。key・名前・数値は
  プレースホルダ化し、refsはcollectionだけ残すので、前の
  設計の答えそのものは出ない。
- 選択: 差分依頼文を作るとき、今の不合格の付箋と一致する
  教訓だけを拾う。優先順位は①不合格コード完全一致
  ②触るcollection一致 ③作業種類一致、同順位内は繰り返し
  回数の多い順。上限は失敗4件＋成功例1件・700字で、依頼文
  3900字・名前一覧保護・差し戻し余白500字を維持するため、
  収まらない場合は小さい上限の組を順に試す（教訓ブロック
  自体は途中で切らない）。保護ブロックとして送信前チェック
  （_verify_diff_prompt）で途切れを検証する。feedback中の
  不合格コードとallowed宣言（diff_scope）も付箋に加える。
- 初期教訓: 観測済みの代表的失敗14件（距離初期値は状態側を
  直す、値に仮定文に無い数字を発明しない、範囲外に手を
  広げない、refsに自仮定を入れない、state追加時は必須欄を
  そろえる、op直下に欄を発明しない、等）を一般形で登録。
  既存の design_diffs 記録は import_diff_records() で取り
  込める（記録パスで冪等。2026-12-12に22件取り込み済みで、
  種教訓へ合流して回数が増えた）。
- 安全側: 台帳ファイルが無い場合は種教訓をメモリ上で使う。
  壊れている場合も依頼文生成は止まらず種教訓で進み、記録は
  ファイルを壊さないようスキップする。記録の失敗で差分受付
  自体は止まらない（応答の lessons に状態が入る）。

## 設計部品の目録（2026-12-12、本人決定）
既存の部品棚 library/ はコード部品のみだった（2026-12-12
棚卸し: index.json 9件、全てcandidate、formal 0件。踏みつけ
判定はパラメータ化＋単体プローブ通過済みだが別ゲーム再合格
待ち。盾の被弾処理はタスク65/102で重複、踏みつけは生切り
出しとパラメータ化版が併存）。候補→正式の方針（切り出し
直後は候補、別ゲームで再合格したら正式）は維持する。
- 目録: 設計段階の部品を同じ library/index.json に
  kind="design" で登録する（design_parts.py）。初期部品8件:
  メインループ宣言／タップボタン配置／タイマーの持ち方／
  制限時間の対応付け／敵に近づく動き（approach＋距離状態）／
  結果画面とリセット／ダメージ量の対応付け／仮定対応付け
  の型。各部品に名前・用途・付箋（失敗台帳と同じ体系）・
  前提（要求する状態・欄）・数値として決める部分・設計書
  への入れ方（差分の一般形）・段階（候補/正式）・実績
  （どのタスクで合格したか）を持つ。初期部品は一般形で、
  個別タスクの答えは書かない。全て候補から始める（別ゲーム
  再合格がまだ無いため）。
- 選択: 差分依頼文で、今の不合格の付箋と一致する部品だけを
  拾う（教訓と同じ優先順位。同順位内は具体的な部品・正式・
  実績数の順）。上限3件・520字、教訓と合わせた組で依頼文
  上限と余白に収まる組を選ぶ。保護ブロックで、前提も一緒に
  提示する。送信前チェック対象。
- 登録経路: 受理されて不合格が減った差分は、関係する候補
  部品の実績に自動で記録される（昇格はしない）。合格した
  設計書に含まれる部品型は register_from_valid_design() で
  実績に記録され、合格設計が2つ以上の異なるタスクで確認
  できた部品だけ正式へ昇格する（受理差分だけでは昇格
  しない）。新規部品の手登録 register_candidate_part() は
  候補固定で、正式指定は受け付けない。
- 安全側: 目録が無い/壊れている場合も依頼文生成は止まらず
  種部品で進み、記録は壊れたファイルを上書きしない。
  参照候補ブロックは今直す仮定のkindだけに絞り、既に直った
  仮定の候補で依頼文を圧迫しないようにした（教訓・部品の
  余地確保）。

## 仮定文の数字とvalueの一致照合（2026-12-12、本人決定）
タスク127でダメージ量が value=10・damage=10 で受理されたが、
仮定文は「ダメージ量は1発あたり1とする」のままだった。
照合が value と設計欄の一致しか見ておらず、10は理由文
「初期体力10」から借りた数字だった（体力10のため1発で
倒れる設計になっていた）。
- 対象: 数値valueを持つkind（time_limit/timing_value/
  hit_threshold/damage/state_initial。initial_in_rangeは
  value宣言時のみ）。input_device（デバイス名）と
  reset_input（valueなし）は対象外。
- 判定: valueが仮定文（assumed。旧表記decision/textも可）に
  現れる数字のいずれかと一致しなければ
  assumption_value_not_in_text で不合格。itemは見出し、
  reasonは根拠であり、そこの数字は数えない（理由文には
  別の数字が混ざるため）。
- assumedに数字が無い場合も不合格（静かに通さない）。
  数字をassumedへ書くか、kind:"unchecked"と明示させる。
- assumedに異なる数字が複数ある場合は、valueがその中に
  あっても assumption_value_ambiguous 警告を出す（承認
  要約に表示。対象の数字だけをassumedに書くよう促す）。
  どの数字を指すかまでは機械判定できないため警告止まり。
- 依頼文の仮定ヒントの数字候補もassumedだけから抽出し、
  「理由文の数字・既存値は不可」と明記する。失敗台帳の
  該当教訓の文面も同じ形にそろえた。

## タイマー状態の共有検出（2026-12-12、本人決定）
タスク127が照合合格した際、制限時間gameTimer（60秒）の
timer_stateが敵攻撃間隔（1.6〜2.4秒）用の
enemyAttackIntervalTimerの流用だった。role=timer・書き手あり
のため従来照合は通ったが、試合タイマーと敵攻撃間隔が同じ
状態を共有する意味違いだった。
- 秒数の違うtiming同士が同じtimer_stateを共有したら
  timing_timer_state_shared で不合格（範囲と固定値の共有も
  秒数が違うものとして扱う）。1つの状態で違う長さは数え
  られないため。
- 同じ秒数の共有は timing_timer_state_shared_same_seconds
  警告（承認要約に表示）。意図した共有カウントダウンの
  可能性はあるが、意味が違うと互いのリセットが干渉する
  ため、静かに通さず承認時に確認させる。
- 差分依頼文のtimer_state候補は、別のtimingが既に使って
  いる状態を除く（流用を候補として提示しない）。候補が
  無ければ専用状態のaddを促す。全体・セクション・差分の
  各依頼文、失敗台帳の教訓（seed-timer-state-shared）、
  設計部品（タイマーの持ち方・制限時間の対応付け）の
  文面も「専用・流用しない」にそろえた。

## キーでしかできないアクションの検出（2026-12-12、本人決定）
タスク127が照合合格した際、左右避けはkey:行にareaが付いた
形のみで、仮定「全アクションを専用タップ領域で」と食い違って
いた。smartphoneでは全入力にarea必須だったが、key:行のareaは
タップボタンとして明記されたものではないため素通りしていた。
- smartphoneでは、key:入力（key欄ありも含む）が行うアクション
  は、同じルールを担当するtap:入力（有効なarea付き）でも
  できなければ input_key_only_action で不合格。actionに
  ルールIDが無い場合は、tap:入力から同じ担当関数へ到達
  できるかで判定する。キーの併用自体は禁止しない。
- keyboard宣言では従来通りキー前提で、この検査は効かない。
- 全体・セクション依頼文、失敗台帳の教訓
  （seed-key-only-action）、設計部品（タップボタン配置）の
  文面も「key:行のareaだけでは不可、全アクションにtap:入力」
  にそろえた。
