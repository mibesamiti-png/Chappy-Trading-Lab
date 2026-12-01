# AI間通信品質・制約監査 / Lab Rev.1
2026-11-30 JST / AUDIT_COMPLETE_STATIC / PROPOSAL_NOT_AGREED
ユーザー指示：判断品質と情報伝達精度優先。QA-01資産を再利用し、Hubとの共通仕様合意後にのみ実装。独自符号化対象外。
Lab正式 v0.8.61 0ca14075bb3c1c818d6d17c1b8190429a72624df、QA-01候補 v0.8.62 a610b44b0643dd7e2a81d18cee47e01915528ee2 (PR93, CI46435624503両OS SUCCESS 773 pass/1skip)。Hub H06候補 3f8a7453bef773b9c7dd763cb9705383104078fe (PR39)。本書の根拠はこの固定候補。JI-01 309/300文字停止の既存報告を再利用、実AI再実験なし。
## A. 制約一覧・目的・影響
目的は実装からの推定であり、導入時の明示根拠・300の最適性は未確認。
| 層・根拠 | 現行 | 分類・判断 |
|---|---|---|
| START_GUI.pyw 4043–4075 PLAN | raw Python文字数4096、5文章各300、printable/strip、参照CTL002–005最大4、kind/scope/予算30分・3比較 | 文字上限は要再設計、schema/ID/scope/予算/参照制約は維持。no_proposalの空欄契約維持 |
| 同4167–4184,4273–4307 CRITIQUE | 6軸status+evidence各300、improvement300、raw8192文字 | 判定enum維持、自然文品質制約は再設計、独立レビュー未証明のprovenance維持 |
| 同4429–4470 REVISION | 各response300、proposalもPLAN契約、raw8192文字 | 旧proposal/critique digest・予算非増加・変更要件維持 |
| 同4598–4634 REASSESS | 6軸根拠+conclusion各300、raw8192文字 | failed/uncertain停止、追加revision禁止維持 |
| 同4901–4949 ANALYSIS | 6文章各300、raw8192文字、observed完全一致かつint、decision/予算 | 固定7観測・receipt照合・次の仮説拘束は維持、自然文は改善 |
| runner_synthetic_cycles.py 93–202 | json.dumps既定ensure_ascii=Trueを各validatorへ渡す。判断をraw/evaluated wrapperで_once、再開時再検証。cycle2の4項目は前回と完全一致 | 同じ文章でもHub ensure_ascii=False preflightと文字数単位不一致。旧ファイルdigest/replay維持。重複コンテキストは将来の参照候補 |
| runner_job_controller.py _read/_once | 8192 bytes、ensure_ascii=True、wrapper込み、exclusive write+fsync | 容量境界必要だが、共有helperを一括拡大すると旧経路にも波及。HLT専用versioned codec/decision readerで隔離を提案 |
| START_GUI.pyw resume_read 2896–2906、旧mail scan 4108等 | 8192 bytes/コメント8192文字 | legacy経路。今回のHLT専用変更から除外、既存record読取維持。market PLAN_LIMIT=8192(802)も別 |
| runner_hlt_wire.py LIMIT, decode, verify_request, sign_response / runner_hlt_http.py | rawとcanonical双方65536 bytes、ASCII JSON、HMAC、exact fields、duplicate key/nonfinite拒否、loopback、10s socket timeout、4worker | 安全な資源境界。現時点拡大根拠なし。signed tickとreceipt wrapperの両方を計測 |
| runner_hlt_rpc.py dispatch | fresh/replay確認、mutating claimがsemantic transitionより前。例外はTRANSITION_UNCERTAIN/pending、再実行なし | 文章サイズ不適合を重大異常と区別するにはmutation前の同一validatorで拒否。競合時の再確認必要。受理後の不確定状態は従来通り安全停止 |
| runner_hlt_journal.py | canonical receipt <=65536 bytes、最大40 mutation rows、digest/sequence/identity照合、全ledger検査。seen_requestはsession内保持、固定件数上限は確認できず | 40*65536=2,621,440 bytesはreceiptのみの理論上限でDB全体ではない。署名/再送防止維持、実測する |
| runner_research_store.py 27–29,335–448 | event64、raw1024; terminal15、raw2048、固定終端schemaのみ | 自然文を保存する層ではない。拡張不要、容量事前拒否・既存QA-01保持 |
| runner_hlt_desktop.py evidence_summary/capture_final_evidence | 1試行1 immutable snapshot、固定集計、local envelopeにprivate session/digest | 生回答追加しない、保存済み証拠の再生成/公開なし。GUIは現状集計を表示 |
| Hub app/hlt_local.py 565,588–590,603–635,752–754,780,819–882 | prompt30000文字、raw出力8192文字、DeepSeek max_output4096 tokens、決定canonical <=64512 bytes (436)、PLAN4096/その他8192 ensure_ascii=False、各300、目標180/120、CRITIQUE/REASSESSの数値glyph拒否 | provider上限と契約別。180/120目標は品質評価を欠くため再検討。全数値文字拒否は型番・版・既存条件まで失う可能性、自然文の未検証ラベルと型付き事実参照を比較。旧wire/replayに新制約を遡及しない |
| Hub app/hlt_local.py provision 950–952, foundation_runtime.py 77–151 | 最大40tick/10decision/1800秒、設定tokens1–100000、usage欠落停止、JI01承認30000 tokens | 既存承認枠を増やさない。個別リクエストの予約/上限・報告値の事後精算・不足時送信しない設計を検証。GPT個別出力上限/Store全体容量/圧縮性能は未確定 |
## B. 定量的な人工容量比較（実行済み、validator試験ではない）
JS上で {"fields":[7個の同一長文字列]} のJSONを作り、UTF-8 bytesとPython ensure_ascii相当のUnicode escape bytesを数えた。各セル UTF8/ASCII、ASCII英字a・日本語「判」・補助面絵文字。固定33 bytes overheadの簡略形で実stage envelopeではない。文字数はUnicode code point、絵文字はJS UTF16 lengthではなくrepeat数。実データ・AI不使用。
| 各項目文字数 | ASCII英字 | 日本語 | 絵文字 |
|---:|---:|---:|---:|
|120|873/873|2553/5073|3393/10113|
|180|1293/1293|3813/7593|5073/15153|
|299|2126/2126|6312/12591|8405/25149|
|300|2133/2133|6333/12633|8433/25233|
|301|2140/2140|6354/12675|8461/25317|
|309|2196/2196|6522/13011|8685/25989|
|600|4233/4233|12633/25233|16833/50433|
|1000|7033/7033|21033/42033|28033/84033|
結論: 300以内でも現行8192 bytesを超え得る。PLANの5*300日本語エスケープだけで9000 bytes、4096 raw文字制約を超える。Hub/Labのserializer差は実コード根拠あり、実fixtureでの再現は次段階。単に300→1000にする案は絵文字ケースでwire ceilingさえ越える。tokenizer実測ではなくbytesのみ。実provider token品質比較は未実施。
## C. 共通仕様の提案（未合意・上限未決定）
1. 安全制約と品質/容量制約の分類。状態・次行動・予算・評価軸・測定値と単位・検証結果・証拠参照は厳密型。自由文は根拠/批評/反論/提案/懸念/仮説/例外/不確実性を保持。数値文字の一律禁止は撤廃候補だが、未検証自由文を事実扱いしない。測定値は既存7項目receipt照合、事実引用は同一セッション/対象receipt/field/unit/digest照合、未解決参照を拒否。参照先をAIが利用できない場合は省略しない。科学的正しさは別評価。
2. HLT v1旧契約の読取・digest・replay保持。新規明示契約の識別方法をHubと合意するまで実装しない。旧保存済み判断を新validatorで失効させない。mixed-versionは事前検出、明示的停止、silent downgrade・自動grantなし。legacy PR47ルート変更なし。
3. 比較する候補: (A) 300維持＋短い目標（基準）、(B) field600/1000を比較する実験用設定、(C) 一律文字上限なし＋stage全体のcanonical byte budget/残りtoken budget。B/Cは上限を決めたものではない。実stageの最大直列化・保存wrapper・次コンテキスト・receipt再包絡の最小余裕から決める。既存65536 bytes ceiling維持候補。Unicodeをそのまま保存する案も新contractのみに隔離、旧HMAC/shaは変更しない。長文拒否は専用reason、構文/不正値/権限/破損を別分類。無断切詰め/修復/再送なし。サイズ検証はclaim前に実施、受理済みclaimは従来の不確定停止。
4. 実行全体tokens/時間/回数を維持。残量不足は新要求前に停止、provider usage欠落も停止。入力予測と最大出力予約の合計・実測差を記録、予約精度未証明なら安全側。DeepSeek4096は既存上限であり新しい必要量の測定前に増やさない。参照・固定情報再利用・重複削減を優先。圧縮は必要性確認後の可逆ローカル保管のみ、署名対象と監査可能性を維持。独自AI言語なし。
## D. 合意後の人工検証計画
既存 tests/test_runner_zip_synthetic_cycles.py drive/answer（8判断、18tick、計算1、2cycle）、test_runner_zip_plan_proposals.py、test_runner_zip_hlt_wire.py / rpc / journal / desktop、test_runner_layout.py、Hub dev_hlt_cross_test.py/dev_hlt_local_test.pyを再利用。旧fixture/hash/CIを比較し、追加は変更した層だけ。固定長299/300/301/309/600/1000、ASCII/日本語/補助面/結合文字/escape/許可された改行の扱いを同一文字列で確認。長文の保存・再読込・receipt取得・次stageの完全一致を検査。全軸で必要情報が維持されるか、固定人工の根拠/反例/条件/具体案/不確実性/参照の独立assert（意味の完全なAI品質評価とは区別）。invalid JSON/duplicate key/非有限/数値bool/値違い/単位違い/参照欠落/権限失効/replay/上限超過/旧新mixed/旧record読取/エラー時DB/journal不変と再送0。測定: Unicode codepoints、raw UTF8、canonical bytes、signed request/response/receipt bytes、decision wrapper bytes、全journal/Store/増分、実行時間、固定tokenizerが利用可能ならモデル名/版付き推定token、実provider報告は別承認まで未検証。短縮による欠落は人工の事実チェックリストで比較、実AI判断品質は未検証。CI合格≠実機合格。
## E. 引継ぎ教訓・停止
文章長を品質指標にしない。容量制約は適用場所/単位/理由/互換性/実測/停止影響を仕様に明示し、複数serializerを横断して限界を測る。構造化できる事実と意味のある自然文を区別。許可・予算・整合性を弱めず、未知は未知のまま。既存QA-01 PR93を保持、別監査branchの文書のみ。Hubが共通仕様を固定した後に共同実装へ。新CI/製品変更/実AI/新grant/市場/2026/PR47/lease/cutover/私有公開/scheduleなし。ユーザー転記不要。
