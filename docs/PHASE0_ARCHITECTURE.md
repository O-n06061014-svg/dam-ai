# DAM-AI Phase 0：実行環境調査・アーキテクチャ確定レポート

作成日: 2026-12-22  
対象要件: **初期費用・月額費用・API利用料 0円 / PC不要 / 完全自律運用**

---

## 1. 調査結果サマリー

### 1.1 Google Antigravity 利用可能機能と無料枠の制約（公式ドキュメント確認済み）

参照元:
- `https://antigravity.google/docs/plans.md`
- `https://antigravity.google/docs/remote-agents.md`
- `https://antigravity.google/docs/commands/automation.md`

| 機能 | 無料プラン（Free）での利用可否 | 備考 |
| --- | --- | --- |
| **Remote Agents**（クラウド実行） | 利用可（個人Googleアカウント全プラン） | PC電源OFFでも独立してクラウド上で実行可能 |
| **クラウド定期自動化 (`/automation` on Web)** | **利用不可**（Pro / Ultra / 対象Workプラン限定） | 0円要件を満たすため、定期スケジューリングには**使用しない** |
| **ローカル定期自動化** | ユーザーPC常時起動が必要 | 「PC不要」要件に反するため**使用しない** |

> **結論**: 開発・初期構築・高度な自律改善は Antigravity Remote Agents を活用しつつ、**定期的な自動実行（cron）と結果公開（Webホスティング）は GitHub Free の無料機能に委ねる構成**が、0円・PC不要を完全に両立する最適解である。

### 1.2 無料クラウド定期実行・保存・公開環境

| 役割 | 採用技術 | 無料枠・制約 | 選定理由 |
| --- | --- | --- | --- |
| **定期自動実行 (Scheduler)** | **GitHub Actions**（Public リポジトリ） | Public リポジトリの標準 Linux ランナーは無料（Private は月2,000分・500MBストレージ） | クレジットカード登録不要。週次差分チェック＋月次再学習で余裕を持って運用可能 |
| **コード・データ保存** | **GitHub Repository** + SQLite | 推奨リポジトリサイズ < 1GB（DAM-AI本体は数十MB想定）。大容量原本はGitHub Releasesに退避可能 | 差分管理・履歴バックアップ・ロールバックが標準で可能 |
| **結果表示 (Dashboard)** | **GitHub Pages**（静的 HTML/JS/CSS） | サイトサイズ最大1GB、月間帯域幅100GB目安（商用ビジネス利用不可・研究/公開情報用途に適合） | サーバー常駐不要・スマホ対応・URLを開くだけで最新結果を確認可能 |
| **気象データ補完 API** | **Open-Meteo Archive API** | 非商用利用は無料・APIキー不要 | ダム緯度経度に基づく過去降水量（ERA5再解析）の自動補完が可能 |
| **機械学習基盤** | Python OSS（scikit-learn / LightGBM / XGBoost / CatBoost） | 完全無料・CPU実行 | クラウド無料ランナーで数秒〜数分で学習・検証が完了 |

### 1.3 更新頻度設計（現実的な無料運用サイクル）

国土交通省の「全国のダムの堆砂状況」は**年1回更新**される公的統計である。24時間連続稼働は不要かつサーバー負荷になるため、以下の方針とする。

- **週次チェック（毎週月曜 03:00 JST / GitHub Actions cron）**: 公開ページのHTML・PDF URL・ETag/Last-Modified/SHA256ハッシュの差分検知のみ（実行時間 約1分）。新資料がない場合は即終了し、相手先サイトへのアクセスを最小化する。
- **月次フルパイプライン（毎月1日 04:00 JST）**: 差分取り込み・品質検査・モデル再学習・精度比較（改善時のみ採用）・予測更新・バックアップ・スマホ向けダッシュボード再生成。
- **手動実行 (`workflow_dispatch`)**: いつでもオンデマンド実行可能。

---

## 2. 確認済み一次公開データソース（すべて HTTP 200 応答確認済み）

| 種別 | 出典名称 | URL | 形式・内容 |
| --- | --- | --- | --- |
| 堆砂状況（全国） | 国土交通省「環境：ダムの堆砂状況」 | `https://www.mlit.go.jp/mizukokudo/river/mizukokudo04_tk_000002.html` | 平成24年度〜令和6年度（計13年度分）の全国ダム堆砂状況PDF |
| 堆砂状況（R6） | 国土交通省「全国のダムの堆砂状況（令和6年度）」 | `https://www.mlit.go.jp/mizukokudo/river/content/001975020.pdf` | 792KB PDF（最新公表分） |
| 堆砂対策（直轄） | 国土交通省「国土交通省所管ダムの堆砂状況について」 | `https://www.mlit.go.jp/river/dam/taisa/taisha_joukyouR6-2.pdf` | 231KB PDF（排砂・浚渫等の対策状況） |
| ダム基本諸元 | 国土交通省 国土数値情報 ダムデータ（W01-14） | `https://nlftp.mlit.go.jp/ksj/gml/data/W01/W01-14/W01-14_GML.zip` | 全国ダムの位置座標・形式・目的・堤高・総貯水容量・ダムコード等（GML/XML） |
| 降水量（補完） | Open-Meteo Historical Weather API (ERA5) | `https://archive-api.open-meteo.com/v1/archive` | 緯度経度別の日次・年次降水量（推定/再解析値として区分管理） |

### 重要なデータ仕様上の注意点（MLIT公式注記）
> **平成30年度以前は「当該年度に測量を実施したダム」の堆砂量を掲載。令和元年度以降は「当該年度時点における最新の堆砂量」を記載した全ダムリストを掲載。**

このため、PDFの公表年度と**実際の測量年度**を厳密に分離してデータベースに保存し、同一測量年度の重複レコードを排除する設計を必須とする。

---

## 3. リポジトリ構成

```text
dam-ai/
├── .github/workflows/       # GitHub Actions 定期自動運用（週次差分・月次再学習・Pages配信）
├── data/
│   ├── raw/                 # 取得原本（MLIT PDF / KSJ ZIP 等）※ハッシュ管理
│   ├── processed/           # 正規化SQLite DB (dam_ai.db) および CSV エクスポート
│   └── backups/             # DB自動バックアップ（世代管理）
├── docs/                    # 設計書・運用ドキュメント・GitHub Pages静的ダッシュボード出力
│   └── dashboard/           # スマホ対応Webダッシュボード（index.html + JSON）
├── models/                  # 採用済みモデル（joblib）と履歴メタデータ
├── reports/                 # 自動生成される解析・改善レポート（Markdown/JSON）
├── src/dam_ai/
│   ├── config.py            # パス・定数・出典URL・安全制限
│   ├── db.py                # SQLite 9テーブル設計・マイグレーション・バックアップ
│   ├── collector.py         # 公的資料探索・差分取得・リトライ・原本保存
│   ├── parser_ksj.py        # 国土数値情報 W01-14 GML/XML パーサ
│   ├── parser_mlit_pdf.py   # 国土交通省 全国堆砂状況PDF パーサ（年度様式差対応）
│   ├── weather.py           # Open-Meteo 降水量自動補完（区分=再解析推定値）
│   ├── quality.py           # 単位統一・不整合検知・異常値フラグ・品質ログ
│   ├── features.py          # 時系列リーク防止特徴量生成・パネルデータ構築
│   ├── modeling.py          # 6モデル比較・時系列検証・シナリオ予測・信頼区間
│   ├── exporter.py          # ダッシュボード用JSON & スマホ対応HTML生成 & レポート作成
│   └── pipeline.py          # 自律オーケストレーター（再開可能・自動ロールバック）
└── tests/                   # 単体テスト・品質テスト・リーク防止テスト
```

---

## 4. Phase 完了条件（ゲート基準）

- **Phase 0（完了）**: Antigravity・GitHub Free・公開データURLを一次情報で確認し、0円・PC不要構成とディレクトリ構造を確定。
- **Phase 1**: SQLite 9テーブル構築完了、KSJ全国ダムマスタとMLIT堆砂PDF（複数年度）を実取得し、`source_registry` に出典URL・ハッシュ・取得日を登録。
- **Phase 2**: PDF/GMLから構造化データ抽出、単位統一（すべて `m³` に統一し元単位を保持）、重複測量年度整理、品質検査ログ生成、単体テスト合格。
- **Phase 3**: 6モデル（過去傾向ベースライン・線形回帰・Random Forest・LightGBM・CatBoost・XGBoost）を時系列検証（リークゼロ）で比較し、改善時のみ採用。1/5/10/20/30年後 × 3シナリオ＋予測区間＋信頼度を出力。
- **Phase 4**: GitHub Actions ワークフロー（週次差分・月次再学習・自動バックアップ・失敗時ロールバック）を実装し、ローカルでパイプライン完全通貫テスト合格。
- **Phase 5**: スマホ対応・日本語UIの静的Webダッシュボード（全国一覧・個別ダム詳細・全国分析・実測/予測明確区別・データ不足時は「予測不可」表示）と定期レポートを生成し、レンダリング検証完了。
