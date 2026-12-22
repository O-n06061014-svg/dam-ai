# DAM-AI｜全国ダム貯水池堆砂量・完全自律予測システム

国土交通省などの公的公開資料から全国のダム諸元・年度別堆砂量を自動収集・品質検査・構造化し、時系列リークを排除した機械学習モデルで **1 / 5 / 10 / 20 / 30年後** の累積堆砂量を予測・可視化する、**費用0円・PC不要・オープンソース** の自律予測システムです。

## 特徴

- **費用0円・クレジットカード不要**: Python OSS + GitHub Free（Actions / Pages）+ 無料公開データ（国交省・国土数値情報・Open-Meteo ERA5 非商用枠）のみを使用。
- **PC不要の自律運用**: GitHub Actions により毎週の差分検知と毎月の再学習・予測更新・Pages配信を完全自動化。
- **データの厳密なトレーサビリティ**: すべての数値に出典URL・取得日・元単位・SHA256ハッシュ・データ区分（`実測値` / `公表資料からの転記値` / `推定値` / `補間値` / `不明値`）を紐付け。
- **非破壊の品質管理**: 異常値（総貯水容量超過など）・減少（排砂/浚渫/基準変更）・容量変更（再開発）・最新測量値の再掲重複を自動フラグ化し、元値を勝手に上書きしない。
- **6モデルの厳格な時系列検証**: 単純過去傾向ベースライン・線形回帰(Ridge)・Random Forest・LightGBM・XGBoost・CatBoost を未来漏洩ゼロで比較し、**精度が改善したモデルのみ採用**。
- **スマホ対応ダッシュボード**: 全国分析・全国ダム一覧・個別ダム詳細（実測値=実線、予測値=破線＋90%予測区間＋3シナリオ切替、データ不足時は **「予測不可」** 表示）・モデル検証/品質タブを完備。

## 主なディレクトリ

```text
dam-ai/
├── .github/workflows/       # 週次差分チェック & 月次フル更新・Pages配信
├── data/
│   ├── raw/                 # 取得原本（MLIT PDF 13年度分 / KSJ W01-14 ZIP）
│   ├── processed/           # SQLite DB (dam_ai.db) & CSV出力
│   └── backups/             # DB自動世代バックアップ
├── docs/
│   ├── PHASE0_ARCHITECTURE.md
│   └── dashboard/           # スマホ対応静的Webダッシュボード（GitHub Pages配信対象）
├── models/                  # 採用済みモデル（joblib）とダム別検証結果
├── reports/LATEST_REPORT.md # 自動生成レポート
├── src/dam_ai/              # パイプライン本体
└── tests/                   # 単体・品質・時系列リーク防止テスト
```

## ローカル実行コマンド

```bash
pip install -r requirements.txt
PYTHONPATH=src python -m dam_ai.pipeline --mode full --fetch-weather --weather-max-dams 150
PYTHONPATH=src pytest -q
```

サブモード:
- `--mode check`: 公開サイトの差分URL・更新検知のみ（低負荷）
- `--mode parse`: 原本PDF/GMLからのDB再構築と品質検査
- `--mode weather`: Open-Meteo ERA5 降水データの追加補完（推定値区分）
- `--mode train`: 6モデル比較・採用判定・予測更新
- `--mode export`: ダッシュボードHTML/JSON・CSV・Markdownレポート再生成

## 自動更新・スマホ閲覧を有効化する手順（1回のみ・0円）

1. **Public** の GitHub リポジトリに本プロジェクトを Push します（Public なら GitHub Actions の標準 Linux ランナーが無料）。
2. リポジトリの **Settings → Pages → Source** を **GitHub Actions** に変更します。
3. 以降は毎週月曜に差分チェック、毎月1日にフル更新＋Pages自動デプロイが実行され、発行された `https://<user>.github.io/<repo>/` をスマートフォンのブックマークに登録するだけで最新結果を閲覧できます。

## 免責・データ利用注記

- 累積堆砂量の単純差分は、排砂・浚渫・掘削や測量基準変更の影響を含むため、土砂流入量と断定していません。
- 長期予測（20〜30年後）は気候変動・洪水発生・対策工事等による不確実性が大きいため、3つのシナリオ（過去傾向継続／増加／減少）および90%予測区間と併せて参照してください。
