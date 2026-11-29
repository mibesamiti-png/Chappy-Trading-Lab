# Work引き継ぎ・現在の実行境界 (2026-11-29 16:02 JST)

**最初に読むこと:** [UX-01](USER_AUTOMATION_CONTRACT.md)、[開発ロードマップ](DEVELOPMENT_ROADMAP.md)、[開発仕様](DEVELOPMENT_SPEC.md)。この指示書は新たな研究・権限・実行枠・スケジュールの承認ではない。

## 1. 取得・照合すべきGitHubの基準
- リポジトリ: https://github.com/mibesamiti-png/Chappy-Trading-Lab
- main: a2f16d770c0334a5165a62bf7695eee5adca3108（研究ガバナンス。勝手に書き換えない）。
- 開発管理: Draft [PR #68](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/68)、branch chat/development-roadmap-20261129。このファイルを含む最新HEADを取得。mainの旧HANDOFFだけで再開しない。UX-01は[Issue #73](https://github.com/mibesamiti-png/Chappy-Trading-Lab/issues/73)にも記録。
- 実行ソフト更新チャンネル: chat/runner-source-releases-20261128、HEAD 2adb96886bd01b1b2011dcd74ea621f11f18db4a、manifest正式版 v0.8.46（PR #75）。署名valid・オーナー一致・テスト済み候補のGit tree一致を確認。実機適用は未観測。
- 統合済み候補: [PR #75](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/75)、HEAD f6691298254107fce303285dc828a406749891cc、base 5f57981a9f69add6a60a24c7068b99e96b9ee386、v0.8.46。push/PR CI両方成功、[PR CI 46234709603](https://github.com/mibesamiti-png/Chappy-Trading-Lab/actions/runs/46234709603) 278/278×2 OS=556/556。2026-11-29 Workで必要なCI・差分・署名・manifestを確認して正式更新チャンネルへ統合済み。候補の再試験・再統合は不要。実機適用は未確認。
- Hub接続は [Hub Issue #10](https://github.com/mibesamiti-png/Chappy-Hub/issues/10)。Hub開発は別担当が進めているので勝手に競合編集しない。

## 2. 確認済み成果（やり直さない）
- 実機通信 [PR #47](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/47): 3バッチ、計12/12人工計算、全一意な結果。最終結果コメント 7251846177（15:25:28 JST）。命令SHA256・前結果SHA256の連鎖と独立期待値を照合済み。第2バッチ平均13.25秒、第3バッチ平均4.5秒（GitHub投稿から返信まで）。初回許可後の8件は追加操作要求0、ユーザーからの結果貼付なし。v0.8.45の固定起動報告2件も受信済み（7251711121/7251713685）。自動待受からの第3バッチ移行は実機観測済み。再起動・更新後の許可保持、ローカル最終取消/封印は独立実機未確認。
- **現行許可は12/12消費済み。PR47へ新しい命令を投稿しない。** 旧許可を再作成・上限をリセット・既存結果を消去しない。次枠の追加は別途権限確認。普通のジョブのためにユーザーへ操作を求めない。
- [PR #74](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/74) 統合済み、[CI 46234263291](https://github.com/mibesamiti-png/Chappy-Trading-Lab/actions/runs/46234263291) 548/548。既存12件＋最大24件追加の有限枠・制御側結合（同一の固定PR47、模擬通信、36人工計算）。旧履歴保持、重複許可拒否、期限・取消、容量制限。operations/runner_job_windows.py と runner_job_controller.py はリポジトリ側のみ。正式Runner/Hubへの組み込み、次世代通信先・私有成果経路、実機追加枠は未完成・未承認。
- D5の計画/批評/1回改訂/再評価/人工試験/結果評価の個別部品は既存。全部作り直さない。2研究サイクルの受入は未完了。
- mainのTASK_QUEUE revision 2: CTL-001 blocked、CTL-002〜005 completed（私有ローカル報告）、CTL-006 approval_required。2026封印。予測モデル分岐no-go。市場読取0・2026未評価は今回の固定返信報告。詳細科学成果の独立検証は未実施。

## 3. 次の作業順
1. 最新main・開発PR68/76・更新チャンネル・共有lease・PR47の最新状態を照合。既存の開発claim・他担当の作業と競合しない。PR75は正式配信済み。PR76は下記のリポジトリ側接続候補で、実機導入済みではない。新機能を増やし続けない。
2. D3 (CTL-001) 最優先。**Workのクラウド環境とユーザーPCのTrading Lab、元のWindows Work研究環境が同じファイルを参照すると仮定しない。** [PR #4](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/4)、[PR #5](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/5)、[PR #6](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/6)、[PR #43](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/43)を必要範囲で確認。実際の意図した新規主体で既存私有registry/入力/成果/チェックポイント/共通DB・通常権限を照合できるか限定的に検証。共有CAS+共通RunGuardの条件を維持。元環境の私有パスを推定・探索したり、代わりのDBを新設して成功扱いしない。元環境の接続がなければその部分はBLOCKED/UNVERIFIEDとして、独立可能な開発だけ続ける。
3. v0.8.45実機報告: SQLite/NumPy/pandas、選択済みDB、人工チェックポイント、完了済みCTL ID 4件 PASS。起動PythonのPyArrow/exchange_calendars NOT_INSTALLED。既存の専用PyArrow 26.0.1と保存済み索引の検査証拠をv0.8.46で再利用する。ただしRECORDED_PASSは現在の新規実行ではない。索引証拠はexchange_calendarsの動作証明ではない。再インストールや市場データ再取得を先行しない。既存公開許可は使い切ったため、新しい報告を勝手に公開しない。
4. D4: PR74の有限枠モジュールを再利用し、実行権・認証・停止・予算が結合した正式Runner接続の残りを実装/人工検証。次世代通信先の必要性を確認してから設計する。ユーザーに手動の枠更新を繰り返させない。新たな実行枠を実機で有効化する前に必要な承認を取得する。新規人工操作メニューは増やさない。
5. D5: 既存部品で人工2サイクルを統合し、保存・評価・停止の受入を行う。D2 Hub接続は並行の最終受入条件で、D3/D4/D5人工開発を待たせない。D1の残り実機再起動/更新復元確認。D7のGUIは基盤を阻害しない限り後回し。D6はロック維持し、条件を満たすまで実市場研究を開始しない。
6. 研究実行なし、2026封印開封なし、新規データ取得・完了研究の再実行・スケジュール作成なし。公開GitHubに私有情報を置かない。何を実測し何が未確認か区別する。新規研究・追加許可・外部公開・権限変更を「続けて」の一言で承認されたと解釈しない。

## 4. UX-01の運用
ユーザー操作ゼロを通常経路の合格条件にする。PCソフトの署名付き自動更新、既存認証・有限許可・チェックポイントの安全な再利用を優先。新しい担当になったからといってファイル添付、ログ貼付、PC操作、同じ設定の繰り返しを求めない。先にGitHub・許可済み環境の情報を確認。真にアクセス不能/失効/必要な承認の場合だけ最小限の理由と必要条件を伝える。今回の引き継ぎ自体は新しい許可を与えない。Workが実際にPCへ接続できるとは未確認。完了済み試験は必要な場合を除き繰り返さない。GitHubへ安全な結果と次のゲートを保存する。異常・予算上限・権限喪失・目的達成時は停止する。

## 5. 2026-11-29 Work実施結果・次の境界
- 引き継ぎ元PR68 HEAD 8c63b0708f33fe55a2cf66c9e3d2bf504fb69211、main a2f16d770c0334a5165a62bf7695eee5adca3108を照合。共有研究leaseはidle。新しい研究実行権の取得や代替私有DB作成なし。新規の元Work私有registry/成果/共通DBへの認可済み接続はこのセッションでは確認できず、探索・推測・移設をせずD3 BLOCKED/UNVERIFIEDを維持。PR47は最終7251846177から追加結果なし、命令未投稿、12/12消費済みを維持。
- PR75統合: 2adb96886bd01b1b2011dcd74ea621f11f18db4a、GitHub署名valid・author mibesamiti-png。tree 16677dcefc75f4c815b4f41e8bb6242cc410c5feは候補f6691298254107fce303285dc828a406749891ccと完全一致。push 46234704203 / PR 46234709603 success、Windows/Linuxのmanifest・人工Parquet・Tkを確認。v0.8.46利用可能、PC適用は未確認。追加公開許可は作成せず。
- [Draft PR #76](https://github.com/mibesamiti-png/Chappy-Trading-Lab/pull/76)、branch work/runner-continuation-adapter-20261129、HEAD ca21da7c8e5ab2ecd462936dd3cd0575bcef6265。既存有限枠と実V2関数を使うrunner_continuation_runtime.pyを追加。保存済み許可復元、ホスト排他、通信直前の認証/権限確認、固定通信先、RunnerからのCOMMAND投稿拒否。新しい許可・認証・タイマー・計算メニューなし。ローカル5件PASS、PR CI 46235938287 Windows/Linux各283件=566件PASS（264+6+11+2）、manifest検証成功。push CI 46235935994も同一HEADでsuccess、Windows/Linux両ジョブ成功。既存の成功済み検証をやり直さない。
- **PR76は配布未組込み。** 現行の署名付き6ファイル更新にこの新モジュールは含まれない。実ホストの既存排他・保存済み認証/同意との結合、署名付き配布への組込みが次の独立可能なD4作業。手動インストール・個別ジョブ操作を要求せず、実機枠の追加有効化前には本当に必要な追加範囲の承認のみ確認する。PR76だけでD4を完了扱いしない。
- UX-01: 今回のユーザーへの通常操作要求0件、許可設定要求0件。新コードの許可・通信・復帰は人工模擬検証で、実機やGUI/プロセス再起動の受入ではない。D1残条件/D2/D3/D4/D5/D7は未完、D6ロック。研究キュー・2026封印・スケジュール変更なし。
