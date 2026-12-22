"""Export dashboard JSON/HTML, CSV summaries, and automated Japanese Markdown report."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

import pandas as pd

from .config import (
    DASHBOARD_DIR,
    MODELS_DIR,
    PROCESSED_DIR,
    REPORTS_DIR,
    SCENARIOS,
)
from .db import utc_now_iso

PREF_TO_REGION = {
    "北海道": "北海道",
    "青森県": "東北", "岩手県": "東北", "宮城県": "東北", "秋田県": "東北", "山形県": "東北", "福島県": "東北",
    "茨城県": "関東", "栃木県": "関東", "群馬県": "関東", "埼玉県": "関東", "千葉県": "関東", "東京都": "関東", "神奈川県": "関東",
    "新潟県": "中部", "富山県": "中部", "石川県": "中部", "福井県": "中部", "山梨県": "中部", "長野県": "中部", "岐阜県": "中部", "静岡県": "中部", "愛知県": "中部",
    "三重県": "近畿", "滋賀県": "近畿", "京都府": "近畿", "大阪府": "近畿", "兵庫県": "近畿", "奈良県": "近畿", "和歌山県": "近畿",
    "鳥取県": "中国", "島根県": "中国", "岡山県": "中国", "広島県": "中国", "山口県": "中国",
    "徳島県": "四国", "香川県": "四国", "愛媛県": "四国", "高知県": "四国",
    "福岡県": "九州・沖縄", "佐賀県": "九州・沖縄", "長崎県": "九州・沖縄", "熊本県": "九州・沖縄", "大分県": "九州・沖縄", "宮崎県": "九州・沖縄", "鹿児島県": "九州・沖縄", "沖縄県": "九州・沖縄",
}

REGION_ORDER = ["北海道", "東北", "関東", "中部", "近畿", "中国", "四国", "九州・沖縄", "未分類"]


def _build_dashboard_html(embedded_data_js: str | None = None) -> str:
    data_loader = (
        f"window.__DAM_AI_DATA__ = {embedded_data_js};"
        if embedded_data_js is not None
        else "window.__DAM_AI_DATA__ = null;"
    )
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <meta name="description" content="全国ダム貯水池堆砂量・完全自律予測システム DAM-AI ダッシュボード（国土交通省公開資料ベース・実測値と予測値を明確区別）" />
  <title>DAM-AI｜全国ダム貯水池堆砂量 予測ダッシュボード</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@400;500;600;700&display=swap" rel="stylesheet" />
  <style>
    :root {{
      --bg: #F4F6F8;
      --surface: #FFFFFF;
      --surface-alt: #EDF1F5;
      --text: #16242E;
      --text-muted: #526575;
      --border: #D7DFE6;
      --primary: #0E5A6D;
      --primary-soft: #E5F1F4;
      --primary-dark: #093F4D;
      --ok: #1E7A56;
      --warn: #B87212;
      --warn-soft: #FDF4E6;
      --danger: #B33A3A;
      --danger-soft: #FCECEC;
      --forecast: #2B6CB0;
      --forecast-soft: rgba(43, 108, 176, 0.14);
      --radius: 12px;
      --shadow: 0 2px 10px rgba(22, 36, 46, 0.06);
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      font-family: 'Noto Sans JP', -apple-system, BlinkMacSystemFont, 'Hiragino Kaku Gothic ProN', 'Yu Gothic', sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }}
    header {{
      background: var(--primary-dark);
      color: #fff;
      padding: 16px 16px 14px;
      position: sticky;
      top: 0;
      z-index: 40;
      box-shadow: 0 2px 12px rgba(9, 63, 77, 0.22);
    }}
    .header-inner {{
      max-width: 1200px;
      margin: 0 auto;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }}
    .brand h1 {{
      margin: 0;
      font-size: 1.15rem;
      font-weight: 700;
      letter-spacing: 0.03em;
    }}
    .brand p {{
      margin: 2px 0 0;
      font-size: 0.74rem;
      color: #C4DCE2;
    }}
    .meta-updated {{
      font-size: 0.73rem;
      color: #D7E8EC;
      background: rgba(255,255,255,0.10);
      padding: 4px 10px;
      border-radius: 999px;
      white-space: nowrap;
    }}
    nav.tabs {{
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      position: sticky;
      top: 66px;
      z-index: 35;
    }}
    .tabs-inner {{
      max-width: 1200px;
      margin: 0 auto;
      display: flex;
      gap: 4px;
      padding: 0 12px;
      overflow-x: auto;
    }}
    .tab-btn {{
      appearance: none;
      background: none;
      border: none;
      border-bottom: 3px solid transparent;
      padding: 12px 14px 10px;
      font-size: 0.9rem;
      font-weight: 600;
      color: var(--text-muted);
      cursor: pointer;
      white-space: nowrap;
      font-family: inherit;
      transition: color 0.15s, border-color 0.15s;
    }}
    .tab-btn:hover {{ color: var(--primary); }}
    .tab-btn.active {{
      color: var(--primary);
      border-bottom-color: var(--primary);
    }}
    main {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 16px 14px 48px;
    }}
    .notice {{
      background: var(--primary-soft);
      border: 1px solid #C2DCE3;
      color: var(--primary-dark);
      border-radius: var(--radius);
      padding: 10px 14px;
      font-size: 0.8rem;
      margin-bottom: 14px;
    }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 10px;
      margin-bottom: 16px;
    }}
    @media (min-width: 720px) {{
      .kpi-grid {{ grid-template-columns: repeat(4, 1fr); gap: 12px; }}
    }}
    .kpi {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 13px 14px;
      box-shadow: var(--shadow);
    }}
    .kpi .label {{
      font-size: 0.74rem;
      color: var(--text-muted);
      font-weight: 500;
    }}
    .kpi .value {{
      font-size: 1.45rem;
      font-weight: 700;
      margin-top: 3px;
      color: var(--text);
      font-variant-numeric: tabular-nums;
    }}
    .kpi .sub {{
      font-size: 0.71rem;
      color: var(--text-muted);
      margin-top: 2px;
    }}
    .panel {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px;
      margin-bottom: 14px;
      box-shadow: var(--shadow);
    }}
    .panel h2 {{
      margin: 0 0 12px;
      font-size: 1rem;
      font-weight: 700;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }}
    .panel h3 {{
      margin: 14px 0 8px;
      font-size: 0.88rem;
      font-weight: 700;
      color: var(--primary-dark);
    }}
    .two-col {{
      display: grid;
      grid-template-columns: 1fr;
      gap: 14px;
    }}
    @media (min-width: 860px) {{
      .two-col {{ grid-template-columns: 1fr 1fr; }}
    }}
    .bar-row {{
      display: grid;
      grid-template-columns: 112px 1fr 68px;
      align-items: center;
      gap: 8px;
      margin-bottom: 8px;
      font-size: 0.8rem;
    }}
    .bar-row.rank {{
      grid-template-columns: 124px 1fr 96px;
      cursor: pointer;
      padding: 3px 4px;
      border-radius: 6px;
    }}
    .bar-row.rank:hover {{ background: var(--surface-alt); }}
    .bar-label {{
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      font-weight: 500;
    }}
    .bar-track {{
      background: var(--surface-alt);
      height: 12px;
      border-radius: 999px;
      overflow: hidden;
    }}
    .bar-fill {{
      height: 100%;
      background: var(--primary);
      border-radius: 999px;
      transition: width 0.3s ease;
    }}
    .bar-fill.warn {{ background: var(--warn); }}
    .bar-fill.danger {{ background: var(--danger); }}
    .bar-val {{
      text-align: right;
      font-variant-numeric: tabular-nums;
      color: var(--text-muted);
      font-weight: 600;
      font-size: 0.76rem;
      white-space: nowrap;
    }}
    .controls {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
      margin-bottom: 12px;
    }}
    .controls #searchInput {{ grid-column: 1 / -1; }}
    @media (min-width: 720px) {{
      .controls {{ grid-template-columns: 2fr 1fr 1fr 1fr 1fr; }}
      .controls #searchInput {{ grid-column: auto; }}
    }}
    input, select {{
      width: 100%;
      padding: 9px 10px;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--surface);
      color: var(--text);
      font-family: inherit;
      font-size: 0.85rem;
    }}
    .table-wrap {{
      overflow-x: auto;
      -webkit-overflow-scrolling: touch;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.82rem;
    }}
    th, td {{
      padding: 9px 8px;
      text-align: left;
      border-bottom: 1px solid var(--border);
      white-space: nowrap;
    }}
    th {{
      background: var(--surface-alt);
      font-weight: 600;
      color: var(--text-muted);
      font-size: 0.75rem;
      position: sticky;
      top: 0;
    }}
    td.num, th.num {{
      text-align: right;
      font-variant-numeric: tabular-nums;
    }}
    tbody tr.dam-row {{
      cursor: pointer;
      transition: background 0.12s;
    }}
    tbody tr.dam-row:hover {{ background: var(--primary-soft); }}
    .badge {{
      display: inline-block;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 0.7rem;
      font-weight: 600;
      white-space: nowrap;
    }}
    .badge.ok {{ background: #E4F4ED; color: var(--ok); }}
    .badge.warn {{ background: var(--warn-soft); color: var(--warn); }}
    .badge.danger {{ background: var(--danger-soft); color: var(--danger); }}
    .badge.muted {{ background: var(--surface-alt); color: var(--text-muted); }}
    .badge.adopted {{ background: var(--primary-soft); color: var(--primary); }}
    .dam-cards {{
      display: grid;
      grid-template-columns: 1fr;
      gap: 10px;
    }}
    @media (min-width: 720px) {{
      .dam-cards {{ display: none; }}
    }}
    .desktop-table {{ display: none; }}
    @media (min-width: 720px) {{
      .desktop-table {{ display: block; }}
    }}
    .dam-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 12px 13px;
      cursor: pointer;
      box-shadow: var(--shadow);
    }}
    .dam-card-head {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 8px;
      margin-bottom: 6px;
    }}
    .dam-card-title {{ font-weight: 700; font-size: 0.96rem; }}
    .dam-card-sub {{ font-size: 0.75rem; color: var(--text-muted); }}
    .dam-card-metrics {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 8px;
      margin-top: 8px;
      padding-top: 8px;
      border-top: 1px solid var(--surface-alt);
      font-size: 0.74rem;
    }}
    .dam-card-metrics strong {{
      display: block;
      font-size: 0.86rem;
      color: var(--text);
      font-variant-numeric: tabular-nums;
    }}
    .pager {{
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 10px;
      margin-top: 14px;
      font-size: 0.82rem;
    }}
    .btn {{
      padding: 7px 14px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-family: inherit;
      font-size: 0.82rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .btn:disabled {{ opacity: 0.45; cursor: not-allowed; }}
    .btn.primary {{ background: var(--primary); color: #fff; border-color: var(--primary); }}
    .modal-backdrop {{
      position: fixed;
      inset: 0;
      background: rgba(15, 29, 38, 0.56);
      z-index: 100;
      display: none;
      align-items: flex-end;
      justify-content: center;
      padding: 0;
    }}
    .modal-backdrop.open {{ display: flex; }}
    @media (min-width: 760px) {{
      .modal-backdrop {{ align-items: center; padding: 20px; }}
    }}
    .modal {{
      background: var(--surface);
      width: 100%;
      max-width: 820px;
      max-height: 92vh;
      overflow-y: auto;
      border-radius: 16px 16px 0 0;
      padding: 18px 16px 28px;
      box-shadow: 0 -4px 28px rgba(0,0,0,0.18);
    }}
    @media (min-width: 760px) {{
      .modal {{ border-radius: 16px; padding: 22px 24px 28px; }}
    }}
    .modal-header {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 12px;
      border-bottom: 1px solid var(--border);
      padding-bottom: 12px;
      margin-bottom: 14px;
    }}
    .close-btn {{
      border: 1px solid var(--border);
      background: var(--surface-alt);
      border-radius: 8px;
      width: 34px;
      height: 34px;
      font-size: 1.1rem;
      cursor: pointer;
      color: var(--text);
      flex-shrink: 0;
    }}
    .scenario-pills {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 10px;
    }}
    .pill {{
      padding: 5px 11px;
      border-radius: 999px;
      border: 1px solid var(--border);
      background: var(--surface);
      font-size: 0.76rem;
      font-weight: 600;
      color: var(--text-muted);
      cursor: pointer;
      font-family: inherit;
    }}
    .pill.active {{
      background: var(--primary);
      border-color: var(--primary);
      color: #fff;
    }}
    .chart-box {{
      width: 100%;
      border: 1px solid var(--border);
      border-radius: 10px;
      background: #FAFCFD;
      padding: 10px;
      margin-bottom: 12px;
    }}
    .legend {{
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      font-size: 0.73rem;
      color: var(--text-muted);
      margin-top: 4px;
    }}
    .legend span {{
      display: inline-flex;
      align-items: center;
      gap: 5px;
    }}
    .swatch {{
      display: inline-block;
      width: 16px;
      height: 3px;
      border-radius: 2px;
    }}
    .swatch.dashed {{
      background: repeating-linear-gradient(90deg, var(--forecast) 0 5px, transparent 5px 8px);
    }}
    .swatch.band {{
      height: 10px;
      background: var(--forecast-soft);
      border: 1px solid rgba(43,108,176,0.3);
    }}
    .detail-grid {{
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 8px;
      margin-bottom: 12px;
      font-size: 0.79rem;
    }}
    @media (min-width: 600px) {{
      .detail-grid {{ grid-template-columns: repeat(4, 1fr); }}
    }}
    .detail-item {{
      background: var(--surface-alt);
      border-radius: 8px;
      padding: 8px 10px;
    }}
    .detail-item .k {{ font-size: 0.7rem; color: var(--text-muted); }}
    .detail-item .v {{ font-weight: 700; margin-top: 2px; font-variant-numeric: tabular-nums; }}
    .hidden {{ display: none !important; }}
    a {{ color: var(--primary); }}
    .footnote {{
      font-size: 0.73rem;
      color: var(--text-muted);
      margin-top: 8px;
    }}
    .loading {{
      text-align: center;
      padding: 48px 16px;
      color: var(--text-muted);
    }}
  </style>
</head>
<body>
  <header>
    <div class="header-inner">
      <div class="brand">
        <h1>DAM-AI 全国ダム堆砂予測</h1>
        <p>公開公的資料に基づく自律データ収集・時系列機械学習システム（実測値／転記値と予測値を厳密区別）</p>
      </div>
      <div class="meta-updated" id="metaUpdated">読込中...</div>
    </div>
  </header>

  <nav class="tabs" aria-label="主要ビュー">
    <div class="tabs-inner">
      <button class="tab-btn active" data-tab="national" id="tabNational">全国分析</button>
      <button class="tab-btn" data-tab="list" id="tabList">全国ダム一覧</button>
      <button class="tab-btn" data-tab="models" id="tabModels">モデル検証・品質</button>
    </div>
  </nav>

  <main>
    <div id="loadingBox" class="loading">全国ダムデータを読み込んでいます...</div>

    <div id="appContent" class="hidden">
      <div class="notice">
        <strong>データ区分に関する注記：</strong>
        累積堆砂量の過去値は<strong>国土交通省「全国のダムの堆砂状況」公表資料からの転記値</strong>です（実測測量結果を原典とする）。
        将来値（1/5/10/20/30年後）は機械学習モデルによる<strong>予測値（推定）</strong>であり、90%予測区間と信頼度を併記しています。
        データ不足のダムは数値を捏造せず<strong>「予測不可」</strong>と表示します。
      </div>

      <!-- TAB 1: 全国分析 -->
      <section id="viewNational">
        <div class="kpi-grid" id="kpiGrid"></div>

        <div class="two-col">
          <div class="panel">
            <h2>全国の堆砂率分布 <span class="badge muted" id="distCount"></span></h2>
            <div id="rateDistChart"></div>
            <p class="footnote">※計画堆砂容量に対する最新累積堆砂量の比率（堆砂容量が未設定・0のダムは除外）。</p>
          </div>
          <div class="panel">
            <h2>地域別の堆砂状況（平均堆砂率）</h2>
            <div id="regionChart"></div>
            <p class="footnote">※国土数値情報W01-14の所在地から分類。棒は地域平均堆砂率（右にダム数）。</p>
          </div>
        </div>

        <div class="two-col">
          <div class="panel">
            <h2>累積堆砂量 上位10ダム</h2>
            <div id="topVolumeChart"></div>
            <p class="footnote">タップすると個別ダムの推移・将来予測を表示します。</p>
          </div>
          <div class="panel">
            <h2>推定進行速度 上位10ダム（m³/年）</h2>
            <div id="topSpeedChart"></div>
            <p class="footnote">※過去傾向継続シナリオにおける年間予測堆砂増加量。</p>
          </div>
        </div>

        <div class="panel">
          <h2>全国の将来累積堆砂量 合計推移（予測可能ダム集計）</h2>
          <div id="nationalTrendChart" class="chart-box"></div>
          <p class="footnote" id="scenarioNote"></p>
        </div>
      </section>

      <!-- TAB 2: 全国ダム一覧 -->
      <section id="viewList" class="hidden">
        <div class="panel">
          <div class="controls">
            <input type="search" id="searchInput" placeholder="ダム名・河川名・水系名で検索..." />
            <select id="prefFilter"><option value="">すべての都道府県</option></select>
            <select id="mgrFilter"><option value="">すべての管理者区分</option></select>
            <select id="confFilter">
              <option value="">すべての状態</option>
              <option value="over100">堆砂率100%以上</option>
              <option value="over80">堆砂率80%以上</option>
              <option value="high">信頼度：高</option>
              <option value="med">信頼度：中</option>
              <option value="low">信頼度：低</option>
              <option value="unpred">予測不可のみ</option>
              <option value="warn">品質注意フラグあり</option>
            </select>
            <select id="sortSelect">
              <option value="rate_desc">堆砂率が高い順</option>
              <option value="vol_desc">現在堆砂量が多い順</option>
              <option value="p30_desc">30年後予測が大きい順</option>
              <option value="speed_desc">進行速度が速い順</option>
              <option value="name_asc">ダム名順</option>
            </select>
          </div>
          <div style="font-size:0.78rem;color:var(--text-muted);margin-bottom:10px;" id="listCount"></div>

          <div class="desktop-table table-wrap">
            <table>
              <thead>
                <tr>
                  <th>ダム名称</th>
                  <th>所在地</th>
                  <th class="num">現在堆砂量</th>
                  <th class="num">堆砂率</th>
                  <th class="num">10年後予測</th>
                  <th class="num">30年後予測</th>
                  <th>信頼度</th>
                  <th>最終公表</th>
                </tr>
              </thead>
              <tbody id="damTableBody"></tbody>
            </table>
          </div>

          <div class="dam-cards" id="damCards"></div>

          <div class="pager">
            <button class="btn" id="prevPage">前へ</button>
            <span id="pageInfo"></span>
            <button class="btn" id="nextPage">次へ</button>
          </div>
        </div>
      </section>

      <!-- TAB 3: モデル検証・品質 -->
      <section id="viewModels" class="hidden">
        <div class="panel">
          <h2>機械学習モデル精度比較（時系列ホールドアウト検証・リーク防止）</h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>モデル</th>
                  <th>状態</th>
                  <th class="num">MAE (千m³)</th>
                  <th class="num">RMSE (千m³)</th>
                  <th class="num">R²</th>
                  <th class="num">Bias (千m³)</th>
                  <th class="num">90%区間被覆率</th>
                </tr>
              </thead>
              <tbody id="modelTableBody"></tbody>
            </table>
          </div>
          <p class="footnote" id="modelMetaNote"></p>
        </div>

        <div class="two-col">
          <div class="panel">
            <h2>データ収集・品質検査サマリー</h2>
            <div id="qualitySummary"></div>
          </div>
          <div class="panel">
            <h2>予測シナリオの仮定条件</h2>
            <div id="scenarioCards"></div>
          </div>
        </div>

        <div class="panel">
          <h2>主な出典資料（追跡可能ソースレジストリ）</h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>資料名</th>
                  <th>発行元</th>
                  <th>種別</th>
                  <th>状態</th>
                  <th>出典URL</th>
                </tr>
              </thead>
              <tbody id="sourceTableBody"></tbody>
            </table>
          </div>
        </div>
      </section>
    </div>
  </main>

  <!-- 個別ダム詳細モーダル -->
  <div class="modal-backdrop" id="damModal" role="dialog" aria-modal="true" aria-labelledby="modalTitle">
    <div class="modal">
      <div class="modal-header">
        <div>
          <h2 id="modalTitle" style="margin:0;font-size:1.2rem;"></h2>
          <div id="modalSubtitle" style="font-size:0.8rem;color:var(--text-muted);margin-top:2px;"></div>
        </div>
        <button class="close-btn" id="closeModal" aria-label="閉じる">×</button>
      </div>

      <div class="detail-grid" id="modalSpecs"></div>

      <h3 style="margin:10px 0 6px;font-size:0.9rem;">年度別累積堆砂量の推移と将来予測</h3>
      <div class="scenario-pills" id="scenarioPills">
        <button class="pill active" data-sc="baseline">過去傾向継続</button>
        <button class="pill" data-sc="high_inflow">降雨・流入量増加</button>
        <button class="pill" data-sc="low_inflow">降雨・流入量減少</button>
      </div>
      <div class="chart-box" id="damDetailChart"></div>
      <div class="legend">
        <span><i class="swatch" style="background:var(--primary)"></i>公表転記値（実測原典）</span>
        <span><i class="swatch dashed"></i>将来予測値</span>
        <span><i class="swatch band"></i>90%予測区間</span>
        <span><i class="swatch" style="background:var(--danger);opacity:0.7"></i>計画堆砂容量</span>
      </div>

      <div class="table-wrap" style="margin-top:12px;">
        <table id="modalPredTable"></table>
      </div>

      <div id="modalDiagnostics" style="margin-top:14px;font-size:0.8rem;"></div>
    </div>
  </div>

  <script>{data_loader}</script>
  <script>
  (() => {{
    let SUMMARY = null;
    let DAMS = [];
    let filtered = [];
    let page = 1;
    const PAGE_SIZE = 40;
    let activeDam = null;
    let activeScenario = 'baseline';

    const fmtNum = (v, d=0) => v == null || isNaN(v) ? '—' : Number(v).toLocaleString('ja-JP', {{maximumFractionDigits: d, minimumFractionDigits: d}});
    const fmtKm3 = (m3) => m3 == null || isNaN(m3) ? '—' : fmtNum(m3 / 1000, 0) + ' 千m³';
    const fmtMm3 = (m3) => m3 == null || isNaN(m3) ? '—' : fmtNum(m3 / 1e6, 2) + ' 百万m³';
    const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));

    const confBadge = (c) => {{
      if (c === '高') return '<span class="badge ok">信頼度: 高</span>';
      if (c === '中') return '<span class="badge warn">信頼度: 中</span>';
      if (c === '低') return '<span class="badge muted">信頼度: 低</span>';
      return '<span class="badge danger">予測不可</span>';
    }};

    const rateBadge = (r) => {{
      if (r == null) return '<span class="badge muted">—</span>';
      if (r >= 100) return `<span class="badge danger">${{fmtNum(r,1)}}%</span>`;
      if (r >= 80) return `<span class="badge warn">${{fmtNum(r,1)}}%</span>`;
      return `<span class="badge ok">${{fmtNum(r,1)}}%</span>`;
    }};

    async function loadData() {{
      if (window.__DAM_AI_DATA__) {{
        SUMMARY = window.__DAM_AI_DATA__.summary;
        DAMS = window.__DAM_AI_DATA__.dams;
      }} else {{
        const [sRes, dRes] = await Promise.all([
          fetch('data/summary.json'),
          fetch('data/dams.json'),
        ]);
        SUMMARY = await sRes.json();
        DAMS = await dRes.json();
      }}
      document.getElementById('loadingBox').classList.add('hidden');
      document.getElementById('appContent').classList.remove('hidden');
      renderAll();
    }}

    function renderAll() {{
      const up = (SUMMARY.generated_at || '').slice(0, 10);
      document.getElementById('metaUpdated').textContent = `最終更新: ${{up}}`;
      renderNational();
      populateFilters();
      applyFilters();
      renderModelsAndQuality();
    }}

    function renderNational() {{
      const st = SUMMARY.stats;
      const kpis = [
        {{ label: '管理対象ダム（マスタ）', value: fmtNum(st.total_master_dams) + ' 基', sub: `堆砂データ保有: ${{fmtNum(st.dams_with_sediment)}} 基` }},
        {{ label: '予測可能ダム', value: fmtNum(st.dams_predictable) + ' 基', sub: `予測不可（データ不足）: ${{fmtNum(st.dams_unpredictable)}} 基` }},
        {{ label: '計画堆砂量超過（≥100%）', value: fmtNum(st.dams_over_100) + ' 基', sub: `80%以上警戒: ${{fmtNum(st.dams_over_80)}} 基` }},
        {{ label: '採用モデル', value: st.adopted_model_short || '—', sub: `検証RMSE: ${{fmtNum((st.adopted_rmse||0)/1000,0)}} 千m³` }},
      ];
      document.getElementById('kpiGrid').innerHTML = kpis.map(k =>
        `<div class="kpi"><div class="label">${{esc(k.label)}}</div><div class="value">${{esc(k.value)}}</div><div class="sub">${{esc(k.sub)}}</div></div>`
      ).join('');

      // Rate distribution
      const dist = SUMMARY.rate_distribution || [];
      const maxD = Math.max(1, ...dist.map(d => d.count));
      const totalD = dist.reduce((a,b) => a + b.count, 0);
      document.getElementById('distCount').textContent = `${{totalD}} 基`;
      document.getElementById('rateDistChart').innerHTML = dist.map(d => {{
        const cls = d.bucket.includes('100') ? 'danger' : (d.bucket.includes('80') ? 'warn' : '');
        return `<div class="bar-row"><div class="bar-label">${{esc(d.bucket)}}</div><div class="bar-track"><div class="bar-fill ${{cls}}" style="width:${{(d.count/maxD*100).toFixed(1)}}%"></div></div><div class="bar-val">${{d.count}} 基</div></div>`;
      }}).join('');

      // Regions
      const regs = SUMMARY.regional_stats || [];
      const maxR = Math.max(1, ...regs.map(r => r.mean_rate_pct || 0));
      document.getElementById('regionChart').innerHTML = regs.map(r => {{
        const val = r.mean_rate_pct || 0;
        const cls = val >= 70 ? 'danger' : (val >= 50 ? 'warn' : '');
        return `<div class="bar-row"><div class="bar-label">${{esc(r.region)}} (${{r.count}})</div><div class="bar-track"><div class="bar-fill ${{cls}}" style="width:${{(val/maxR*100).toFixed(1)}}%"></div></div><div class="bar-val">${{fmtNum(val,1)}}%</div></div>`;
      }}).join('');

      // Top 10 volume
      const topVol = [...DAMS].filter(d => d.latest_cum_m3 != null).sort((a,b) => b.latest_cum_m3 - a.latest_cum_m3).slice(0, 10);
      const maxV = Math.max(1, ...topVol.map(d => d.latest_cum_m3));
      document.getElementById('topVolumeChart').innerHTML = topVol.map(d =>
        `<div class="bar-row rank" data-id="${{esc(d.dam_id)}}"><div class="bar-label">${{esc(d.dam_name)}}</div><div class="bar-track"><div class="bar-fill" style="width:${{(d.latest_cum_m3/maxV*100).toFixed(1)}}%"></div></div><div class="bar-val">${{fmtMm3(d.latest_cum_m3)}}</div></div>`
      ).join('');

      // Top 10 speed
      const topSpd = [...DAMS].filter(d => d.annual_pred_rate_m3 != null && d.annual_pred_rate_m3 > 0).sort((a,b) => b.annual_pred_rate_m3 - a.annual_pred_rate_m3).slice(0, 10);
      const maxS = Math.max(1, ...topSpd.map(d => d.annual_pred_rate_m3));
      document.getElementById('topSpeedChart').innerHTML = topSpd.map(d =>
        `<div class="bar-row rank" data-id="${{esc(d.dam_id)}}"><div class="bar-label">${{esc(d.dam_name)}}</div><div class="bar-track"><div class="bar-fill warn" style="width:${{(d.annual_pred_rate_m3/maxS*100).toFixed(1)}}%"></div></div><div class="bar-val">${{fmtNum(d.annual_pred_rate_m3/1000,0)}}千</div></div>`
      ).join('');

      document.querySelectorAll('.bar-row.rank').forEach(el => {{
        el.addEventListener('click', () => openDamModal(el.dataset.id));
      }});

      renderNationalProjectionChart();
    }}

    function renderNationalProjectionChart() {{
      const proj = SUMMARY.national_projection || [];
      if (!proj.length) return;
      const W = 760, H = 220, pad = {{l: 64, r: 22, t: 18, b: 32}};
      const xs = proj.map(p => p.horizon);
      const maxY = Math.max(...proj.map(p => p.high_inflow_m3)) * 1.06;
      const minY = Math.min(...proj.map(p => p.low_inflow_m3)) * 0.94;
      const sx = x => pad.l + (x / 30) * (W - pad.l - pad.r);
      const sy = y => H - pad.b - ((y - minY) / Math.max(1, maxY - minY)) * (H - pad.t - pad.b);
      const line = (key) => proj.map((p,i) => `${{i===0?'M':'L'}}${{sx(p.horizon).toFixed(1)}},${{sy(p[key]).toFixed(1)}}`).join(' ');
      let svg = `<svg viewBox="0 0 ${{W}} ${{H}}" style="width:100%;height:auto;display:block;">`;
      // Grid
      for (let i=0; i<=4; i++) {{
        const yv = minY + (maxY - minY) * i / 4;
        const yy = sy(yv);
        svg += `<line x1="${{pad.l}}" x2="${{W-pad.r}}" y1="${{yy}}" y2="${{yy}}" stroke="#E2E8EE" stroke-width="1"/>`;
        svg += `<text x="${{pad.l-8}}" y="${{yy+4}}" text-anchor="end" font-size="11" fill="#526575">${{fmtNum(yv/1e8, 2)}}億m³</text>`;
      }}
      xs.forEach(h => {{
        if (h === 1) return;
        const xx = sx(h);
        svg += `<text x="${{xx}}" y="${{H-10}}" text-anchor="middle" font-size="11" fill="#526575">${{h===0?'現在':h+'年後'}}</text>`;
      }});
      svg += `<path d="${{line('high_inflow_m3')}}" fill="none" stroke="#B33A3A" stroke-width="2" stroke-dasharray="5,4"/>`;
      svg += `<path d="${{line('baseline_m3')}}" fill="none" stroke="#0E5A6D" stroke-width="2.5"/>`;
      svg += `<path d="${{line('low_inflow_m3')}}" fill="none" stroke="#1E7A56" stroke-width="2" stroke-dasharray="5,4"/>`;
      proj.forEach(p => {{
        svg += `<circle cx="${{sx(p.horizon)}}" cy="${{sy(p.baseline_m3)}}" r="3.5" fill="#0E5A6D"/>`;
      }});
      svg += `</svg>`;
      svg += `<div class="legend"><span><i class="swatch" style="background:#0E5A6D"></i>過去傾向継続</span><span><i class="swatch" style="background:#B33A3A"></i>降雨・流入量増加（+25%）</span><span><i class="swatch" style="background:#1E7A56"></i>降雨・流入量減少（-15%）</span></div>`;
      document.getElementById('nationalTrendChart').innerHTML = svg;
      const b0 = proj[0]?.baseline_m3 || 0;
      const b30 = proj[proj.length-1]?.baseline_m3 || 0;
      document.getElementById('scenarioNote').textContent =
        `予測可能ダム合計の現在累積堆砂量: ${{fmtNum(b0/1e8,2)}} 億m³ → 30年後（過去傾向継続）予測: ${{fmtNum(b30/1e8,2)}} 億m³（+${{fmtNum((b30-b0)/1e8,2)}} 億m³）。`;
    }}

    function populateFilters() {{
      const prefs = [...new Set(DAMS.map(d => d.prefecture).filter(Boolean))].sort();
      const pf = document.getElementById('prefFilter');
      prefs.forEach(p => pf.insertAdjacentHTML('beforeend', `<option value="${{esc(p)}}">${{esc(p)}}</option>`));

      const mgrs = [...new Set(DAMS.map(d => d.manager_category).filter(Boolean))].sort();
      const mf = document.getElementById('mgrFilter');
      mgrs.forEach(m => mf.insertAdjacentHTML('beforeend', `<option value="${{esc(m)}}">${{esc(m)}}</option>`));
    }}

    function applyFilters() {{
      const q = document.getElementById('searchInput').value.trim().toLowerCase();
      const pref = document.getElementById('prefFilter').value;
      const mgr = document.getElementById('mgrFilter').value;
      const conf = document.getElementById('confFilter').value;
      const sort = document.getElementById('sortSelect').value;

      filtered = DAMS.filter(d => {{
        if (q) {{
          const hay = `${{d.dam_name}} ${{d.river_system||''}} ${{d.river_name||''}} ${{d.prefecture||''}} ${{d.manager_name||''}}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }}
        if (pref && d.prefecture !== pref) return false;
        if (mgr && d.manager_category !== mgr) return false;
        if (conf === 'over100' && !(d.latest_rate_pct >= 100)) return false;
        if (conf === 'over80' && !(d.latest_rate_pct >= 80)) return false;
        if (conf === 'high' && d.confidence_10 !== '高') return false;
        if (conf === 'med' && d.confidence_10 !== '中') return false;
        if (conf === 'low' && d.confidence_10 !== '低') return false;
        if (conf === 'unpred' && d.status !== 'UNPREDICTABLE') return false;
        if (conf === 'warn' && !d.has_quality_warning) return false;
        return true;
      }});

      filtered.sort((a, b) => {{
        if (sort === 'vol_desc') return (b.latest_cum_m3 ?? -1) - (a.latest_cum_m3 ?? -1);
        if (sort === 'p30_desc') return (b.pred30_m3 ?? -1) - (a.pred30_m3 ?? -1);
        if (sort === 'speed_desc') return (b.annual_pred_rate_m3 ?? -1) - (a.annual_pred_rate_m3 ?? -1);
        if (sort === 'name_asc') return (a.dam_name || '').localeCompare(b.dam_name || '', 'ja');
        return (b.latest_rate_pct ?? -1) - (a.latest_rate_pct ?? -1);
      }});

      page = 1;
      renderListPage();
    }}

    function renderListPage() {{
      const total = filtered.length;
      const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
      page = Math.min(Math.max(1, page), pages);
      const slice = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
      document.getElementById('listCount').textContent = `表示中: ${{total}} 基（${{page}} / ${{pages}} ページ）`;

      const pText = (d, v) => d.status === 'UNPREDICTABLE' ? '<span class="badge danger">予測不可</span>' : fmtKm3(v);

      document.getElementById('damTableBody').innerHTML = slice.map(d => `
        <tr class="dam-row" data-id="${{esc(d.dam_id)}}">
          <td><strong>${{esc(d.dam_name)}}</strong>${{d.has_quality_warning?' <span class="badge warn">注</span>':''}}</td>
          <td>${{esc(d.prefecture || '未照合')}}</td>
          <td class="num">${{fmtKm3(d.latest_cum_m3)}}</td>
          <td class="num">${{rateBadge(d.latest_rate_pct)}}</td>
          <td class="num">${{pText(d, d.pred10_m3)}}</td>
          <td class="num">${{pText(d, d.pred30_m3)}}</td>
          <td>${{confBadge(d.confidence_10)}}</td>
          <td>FY${{esc(d.latest_year)}}</td>
        </tr>
      `).join('');

      document.getElementById('damCards').innerHTML = slice.map(d => `
        <div class="dam-card" data-id="${{esc(d.dam_id)}}">
          <div class="dam-card-head">
            <div>
              <div class="dam-card-title">${{esc(d.dam_name)}}</div>
              <div class="dam-card-sub">${{esc(d.prefecture || '所在地未照合')}} ・ ${{esc(d.river_system || '')}}</div>
            </div>
            ${{rateBadge(d.latest_rate_pct)}}
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">${{confBadge(d.confidence_10)}}${{d.has_quality_warning?'<span class="badge warn">品質注意</span>':''}}${{d.countermeasures?.length?'<span class="badge adopted">対策対象</span>':''}}</div>
          <div class="dam-card-metrics">
            <div>現在堆砂量<strong>${{fmtKm3(d.latest_cum_m3)}}</strong></div>
            <div>10年後予測<strong>${{d.status==='UNPREDICTABLE'?'予測不可':fmtKm3(d.pred10_m3)}}</strong></div>
            <div>30年後予測<strong>${{d.status==='UNPREDICTABLE'?'予測不可':fmtKm3(d.pred30_m3)}}</strong></div>
          </div>
        </div>
      `).join('');

      document.querySelectorAll('.dam-row, .dam-card').forEach(el => {{
        el.addEventListener('click', () => openDamModal(el.dataset.id));
      }});
      document.getElementById('pageInfo').textContent = `${{page}} / ${{pages}}`;
      document.getElementById('prevPage').disabled = page <= 1;
      document.getElementById('nextPage').disabled = page >= pages;
    }}

    function renderModelsAndQuality() {{
      const models = SUMMARY.models || [];
      document.getElementById('modelTableBody').innerHTML = models.map(m => `
        <tr>
          <td><strong>${{esc(m.model_name)}}</strong></td>
          <td>${{m.is_adopted ? '<span class="badge adopted">採用中</span>' : '<span class="badge muted">比較</span>'}}</td>
          <td class="num">${{fmtNum(m.mae/1000, 1)}}</td>
          <td class="num">${{fmtNum(m.rmse/1000, 1)}}</td>
          <td class="num">${{m.r2 != null ? fmtNum(m.r2, 4) : '—'}}</td>
          <td class="num">${{fmtNum(m.bias/1000, 1)}}</td>
          <td class="num">${{fmtNum(m.interval_coverage*100, 1)}}%</td>
        </tr>
      `).join('');
      const meta = models[0];
      document.getElementById('modelMetaNote').textContent = meta
        ? `検証方式: ${{meta.cv_strategy}}（学習 ${{meta.n_train_rows}} 件 / 検証 ${{meta.n_val_rows}} 件 / 対象 ${{meta.n_dams}} ダム）。※精度がベースラインや旧モデルを上回らない場合は採用しない方針。`
        : '';

      const q = SUMMARY.quality_counts || {{}};
      document.getElementById('qualitySummary').innerHTML = `
        <div class="detail-grid" style="grid-template-columns:repeat(2,1fr);">
          <div class="detail-item"><div class="k">OK レコード</div><div class="v">${{fmtNum(q.OK || 0)}}</div></div>
          <div class="detail-item"><div class="k">CARRYOVER（最新再掲）</div><div class="v">${{fmtNum(q.CARRYOVER || 0)}}</div></div>
          <div class="detail-item"><div class="k">WARN（減少・容量変更等）</div><div class="v">${{fmtNum(q.WARN || 0)}}</div></div>
          <div class="detail-item"><div class="k">ANOMALY（除外フラグ）</div><div class="v">${{fmtNum(q.ANOMALY || 0)}}</div></div>
        </div>
        <p class="footnote">異常値・減少・容量変更は自動上書きせず、元値を保持したままフラグ管理し、予測学習からは適切に除外しています。</p>
      `;

      const sc = SUMMARY.scenarios || {{}};
      document.getElementById('scenarioCards').innerHTML = Object.entries(sc).map(([k,v]) => `
        <div style="padding:8px 10px;border:1px solid var(--border);border-radius:8px;margin-bottom:8px;font-size:0.8rem;">
          <strong>${{esc(v.label)}}</strong>（係数 ×${{v.inflow_multiplier}}）<br/>
          <span style="color:var(--text-muted);">${{esc(v.assumption)}}</span>
        </div>
      `).join('');

      const srcs = SUMMARY.sources || [];
      document.getElementById('sourceTableBody').innerHTML = srcs.map(s => `
        <tr>
          <td>${{esc(s.source_name)}}</td>
          <td>${{esc(s.publisher || '')}}</td>
          <td><span class="badge muted">${{esc(s.source_type)}}</span></td>
          <td><span class="badge ${{s.status==='OK'||s.status==='UPDATED'?'ok':'warn'}}">${{esc(s.status)}}</span></td>
          <td><a href="${{esc(s.source_url)}}" target="_blank" rel="noopener">リンク</a></td>
        </tr>
      `).join('');
    }}

    function openDamModal(damId) {{
      const d = DAMS.find(x => x.dam_id === damId);
      if (!d) return;
      activeDam = d;
      activeScenario = 'baseline';
      document.querySelectorAll('#scenarioPills .pill').forEach(p => p.classList.toggle('active', p.dataset.sc === 'baseline'));
      document.getElementById('modalTitle').textContent = d.dam_name;
      document.getElementById('modalSubtitle').textContent =
        `${{d.prefecture || '所在地未照合'}} / 水系: ${{d.river_system || '—'}} / 河川: ${{d.river_name || '—'}} / 管理者: ${{d.manager_name || d.manager_category || '—'}}`;

      document.getElementById('modalSpecs').innerHTML = `
        <div class="detail-item"><div class="k">最新累積堆砂量 (FY${{d.latest_year}})</div><div class="v">${{fmtKm3(d.latest_cum_m3)}}</div></div>
        <div class="detail-item"><div class="k">計画堆砂容量</div><div class="v">${{fmtKm3(d.design_sediment_m3)}}</div></div>
        <div class="detail-item"><div class="k">総貯水容量</div><div class="v">${{fmtKm3(d.total_capacity_m3)}}</div></div>
        <div class="detail-item"><div class="k">流域面積 / 堤高</div><div class="v">${{d.catchment_area_km2?fmtNum(d.catchment_area_km2,1)+' km²':'—'}} / ${{d.dam_height_m?fmtNum(d.dam_height_m,1)+' m':'—'}}</div></div>
      `;
      renderDamDetailContent();
      document.getElementById('damModal').classList.add('open');
    }}

    function renderDamDetailContent() {{
      const d = activeDam;
      if (!d) return;
      const hist = (d.history || []).map(h => Array.isArray(h) ? {{year: h[0], cum_m3: h[1], rate_pct: h[2]}} : h).filter(h => h.cum_m3 != null);
      const rawPreds = (d.predictions || {{}})[activeScenario] || [];
      const preds = rawPreds.map(p => Array.isArray(p) ? {{
        horizon: p[0], target_year: p[1], pred_m3: p[2], annual_m3: p[3],
        rate_pct: p[4], pi_low_m3: p[5], pi_high_m3: p[6], confidence: p[7]
      }} : p);
      const predTable = document.getElementById('modalPredTable');

      if (d.status === 'UNPREDICTABLE' || !preds.length) {{
        document.getElementById('damDetailChart').innerHTML =
          `<div style="padding:26px;text-align:center;color:var(--danger);font-weight:700;">データ不足のため将来予測は「予測不可」です</div><div style="text-align:center;font-size:0.78rem;color:var(--text-muted);">${{esc(d.unpredictable_reason || '')}}</div>`;
        predTable.innerHTML = '';
      }} else {{
        renderDamSvg(hist, preds, d.design_sediment_m3);
        predTable.innerHTML = `
          <thead><tr><th>予測期間</th><th>対象年</th><th class="num">予測累積堆砂量</th><th class="num">90%予測区間</th><th class="num">予測堆砂率</th><th>信頼度</th></tr></thead>
          <tbody>${{preds.map(p => `
            <tr>
              <td>${{p.horizon}}年後</td>
              <td>FY${{p.target_year}}</td>
              <td class="num"><strong>${{fmtKm3(p.pred_m3)}}</strong></td>
              <td class="num">${{fmtKm3(p.pi_low_m3)}} 〜 ${{fmtKm3(p.pi_high_m3)}}</td>
              <td class="num">${{p.rate_pct != null ? rateBadge(p.rate_pct) : '—'}}</td>
              <td>${{confBadge(p.confidence)}}</td>
            </tr>
          `).join('')}}</tbody>`;
      }}

      const cm = (d.countermeasures || []).map(c => `<span class="badge adopted">${{esc(c)}}</span>`).join(' ');
      const bt = d.backtest
        ? `過去検証（ホールドアウト ${{d.backtest.n}}件）: MAE ${{fmtNum(d.backtest.mae/1000,1)}} 千m³ / RMSE ${{fmtNum(d.backtest.rmse/1000,1)}} 千m³ / Bias ${{fmtNum(d.backtest.bias/1000,1)}} 千m³`
        : '過去検証: 当該ダムはホールドアウト対象期間に更新測量データなし（全国パネル指標を参照）';
      const warnList = (d.quality_notes || []).slice(-3).map(n => `<li>${{esc(n)}}</li>`).join('');
      const srcMap = Object.fromEntries((SUMMARY.sources || []).map(s => [s.source_id, s.source_url]));
      const urls = d.source_urls || (d.source_ids || []).map(id => srcMap[id]).filter(Boolean);
      const srcLinks = urls.map(u => `<a href="${{esc(u)}}" target="_blank" rel="noopener">${{esc(u.split('/').pop())}}</a>`).join(' / ');

      document.getElementById('modalDiagnostics').innerHTML = `
        <div style="margin-bottom:6px;"><strong>データ区分：</strong>公表資料からの転記値（過去） / 機械学習予測値（将来）</div>
        <div style="margin-bottom:6px;"><strong>対策状況：</strong>${{cm || '特記なし'}}</div>
        <div style="margin-bottom:6px;"><strong>${{esc(bt)}}</strong></div>
        <div style="margin-bottom:6px;"><strong>主な説明変数：</strong>過去累積堆砂量・堆砂率・過去進行速度・流域面積・総貯水容量・計画堆砂容量・堤高・経過年数・型式・管理者・緯度経度・対策フラグ${{d.has_weather?'・ERA5降水量（再解析推定値）':''}}</div>
        ${{warnList ? `<div style="margin-top:8px;padding:8px 10px;background:var(--warn-soft);border-radius:8px;color:var(--warn);"><strong>データ品質・不足状況メモ：</strong><ul style="margin:4px 0 0 18px;padding:0;">${{warnList}}</ul></div>` : ''}}
        <div style="margin-top:8px;color:var(--text-muted);font-size:0.74rem;">出典URL: ${{srcLinks || '—'}}</div>
      `;
    }}

    function renderDamSvg(hist, preds, designCap) {{
      const W = 740, H = 250, pad = {{l: 64, r: 22, t: 18, b: 32}};
      const allPts = [
        ...hist.map(h => ({{x: h.year, y: h.cum_m3}})),
        ...preds.map(p => ({{x: p.target_year, y: p.pred_m3, lo: p.pi_low_m3, hi: p.pi_high_m3}})),
      ];
      const minX = Math.min(...allPts.map(p => p.x));
      const maxX = Math.max(...allPts.map(p => p.x));
      const maxVal = Math.max(
        designCap || 0,
        ...hist.map(h => h.cum_m3),
        ...preds.map(p => p.pi_high_m3 || p.pred_m3)
      ) * 1.08 || 1000;
      const sx = x => pad.l + ((x - minX) / Math.max(1, maxX - minX)) * (W - pad.l - pad.r);
      const sy = y => H - pad.b - (y / maxVal) * (H - pad.t - pad.b);

      let svg = `<svg viewBox="0 0 ${{W}} ${{H}}" style="width:100%;height:auto;display:block;">`;
      for (let i=0; i<=4; i++) {{
        const yv = maxVal * i / 4;
        const yy = sy(yv);
        svg += `<line x1="${{pad.l}}" x2="${{W-pad.r}}" y1="${{yy}}" y2="${{yy}}" stroke="#E2E8EE"/>`;
        svg += `<text x="${{pad.l-8}}" y="${{yy+4}}" text-anchor="end" font-size="10.5" fill="#526575">${{fmtNum(yv/1000,0)}}千</text>`;
      }}
      const xTicks = 5;
      for (let i=0; i<=xTicks; i++) {{
        const xv = Math.round(minX + (maxX - minX) * i / xTicks);
        svg += `<text x="${{sx(xv)}}" y="${{H-10}}" text-anchor="middle" font-size="10.5" fill="#526575">${{xv}}</text>`;
      }}
      if (designCap && designCap > 0) {{
        const yd = sy(designCap);
        svg += `<line x1="${{pad.l}}" x2="${{W-pad.r}}" y1="${{yd}}" y2="${{yd}}" stroke="#B33A3A" stroke-width="1.4" stroke-dasharray="4,4" opacity="0.8"/>`;
        svg += `<text x="${{W-pad.r-4}}" y="${{Math.max(14, yd-5)}}" text-anchor="end" font-size="10" fill="#B33A3A">計画堆砂容量 ${{fmtNum(designCap/1000,0)}}千m³</text>`;
      }}
      // Prediction interval band
      if (hist.length && preds.length) {{
        const lastH = hist[hist.length - 1];
        const bandPts = [
          [sx(lastH.year), sy(lastH.cum_m3)],
          ...preds.map(p => [sx(p.target_year), sy(p.pi_high_m3)]),
          ...[...preds].reverse().map(p => [sx(p.target_year), sy(p.pi_low_m3)]),
        ];
        svg += `<polygon points="${{bandPts.map(pt => pt[0].toFixed(1)+','+pt[1].toFixed(1)).join(' ')}}" fill="rgba(43,108,176,0.16)"/>`;
        // Forecast line
        const fPath = [`M${{sx(lastH.year).toFixed(1)}},${{sy(lastH.cum_m3).toFixed(1)}}`, ...preds.map(p => `L${{sx(p.target_year).toFixed(1)}},${{sy(p.pred_m3).toFixed(1)}}`)].join(' ');
        svg += `<path d="${{fPath}}" fill="none" stroke="#2B6CB0" stroke-width="2.4" stroke-dasharray="6,4"/>`;
        preds.forEach(p => {{ svg += `<circle cx="${{sx(p.target_year)}}" cy="${{sy(p.pred_m3)}}" r="3.2" fill="#2B6CB0"/>`; }});
      }}
      // Historical line
      if (hist.length) {{
        const hPath = hist.map((h,i) => `${{i===0?'M':'L'}}${{sx(h.year).toFixed(1)}},${{sy(h.cum_m3).toFixed(1)}}`).join(' ');
        svg += `<path d="${{hPath}}" fill="none" stroke="#0E5A6D" stroke-width="2.6"/>`;
        hist.forEach(h => {{ svg += `<circle cx="${{sx(h.year)}}" cy="${{sy(h.cum_m3)}}" r="3.2" fill="#0E5A6D"/>`; }});
      }}
      svg += `</svg>`;
      document.getElementById('damDetailChart').innerHTML = svg;
    }}

    // Tabs
    document.querySelectorAll('.tab-btn').forEach(btn => {{
      btn.addEventListener('click', () => {{
        document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        const tab = btn.dataset.tab;
        document.getElementById('viewNational').classList.toggle('hidden', tab !== 'national');
        document.getElementById('viewList').classList.toggle('hidden', tab !== 'list');
        document.getElementById('viewModels').classList.toggle('hidden', tab !== 'models');
      }});
    }});

    ['searchInput','prefFilter','mgrFilter','confFilter','sortSelect'].forEach(id => {{
      document.getElementById(id).addEventListener('input', applyFilters);
      document.getElementById(id).addEventListener('change', applyFilters);
    }});
    document.getElementById('prevPage').addEventListener('click', () => {{ page--; renderListPage(); }});
    document.getElementById('nextPage').addEventListener('click', () => {{ page++; renderListPage(); }});
    document.getElementById('closeModal').addEventListener('click', () => document.getElementById('damModal').classList.remove('open'));
    document.getElementById('damModal').addEventListener('click', (e) => {{
      if (e.target.id === 'damModal') document.getElementById('damModal').classList.remove('open');
    }});
    document.querySelectorAll('#scenarioPills .pill').forEach(p => {{
      p.addEventListener('click', () => {{
        activeScenario = p.dataset.sc;
        document.querySelectorAll('#scenarioPills .pill').forEach(x => x.classList.toggle('active', x === p));
        renderDamDetailContent();
      }});
    }});

    loadData().catch(err => {{
      document.getElementById('loadingBox').innerHTML = `データの読み込みに失敗しました: ${{esc(err)}}`;
    }});
  }})();
  </script>
</body>
</html>
"""


def export_dashboard_and_report(conn: sqlite3.Connection, pipeline_summary: dict | None = None) -> dict:
    """Generate dashboard JSON + HTML, CSV exports, and Japanese Markdown report."""
    DASHBOARD_DIR.mkdir(parents=True, exist_ok=True)
    (DASHBOARD_DIR / "data").mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)

    now = utc_now_iso()

    # Load master & latest sediment & sources
    total_master = conn.execute("SELECT COUNT(*) FROM dam_master").fetchone()[0]
    models_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM model_registry ORDER BY trained_at DESC, rmse ASC LIMIT 12"
        ).fetchall()
    ]
    adopted = next((m for m in models_rows if m["is_adopted"] == 1), models_rows[0] if models_rows else None)
    adopted_id = adopted["model_id"] if adopted else None

    sources = [
        dict(r)
        for r in conn.execute(
            "SELECT source_id, source_name, publisher, source_url, source_type, publication_year, status, last_checked_at "
            "FROM source_registry ORDER BY source_type, publication_year DESC"
        ).fetchall()
    ]
    src_url_map = {s["source_id"]: s["source_url"] for s in sources}

    quality_counts = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT quality_flag, COUNT(*) FROM sediment_data GROUP BY quality_flag"
        ).fetchall()
    }

    # Backtest per-dam lookup
    bt_map: Dict[str, dict] = {}
    bt_path = MODELS_DIR / "latest_per_dam_metrics.json"
    if bt_path.exists():
        for item in json.loads(bt_path.read_text(encoding="utf-8")):
            bt_map[item["dam_id"]] = item

    # Countermeasures lookup
    ops_map: Dict[str, List[str]] = defaultdict(list)
    for r in conn.execute("SELECT dam_id, operation_type FROM operation_data"):
        if r["operation_type"] not in ops_map[r["dam_id"]]:
            ops_map[r["dam_id"]].append(r["operation_type"])

    # Weather coverage lookup
    weather_set = {
        r[0] for r in conn.execute("SELECT DISTINCT dam_id FROM rainfall_data").fetchall()
    }

    # History lookup
    hist_map: Dict[str, List[dict]] = defaultdict(list)
    qnotes_map: Dict[str, List[str]] = defaultdict(list)
    qwarn_set = set()
    dam_srcs: Dict[str, set] = defaultdict(set)

    for r in conn.execute(
        """
        SELECT dam_id, publication_year, cumulative_sediment_m3, sediment_rate_pct,
               design_sediment_m3, total_capacity_m3, quality_flag, quality_note, source_id
          FROM sediment_data
         ORDER BY dam_id, publication_year ASC
        """
    ):
        did = r["dam_id"]
        dam_srcs[did].add(src_url_map.get(r["source_id"], ""))
        if r["quality_flag"] in ("WARN", "ANOMALY"):
            qwarn_set.add(did)
            if r["quality_note"]:
                qnotes_map[did].append(f"FY{r['publication_year']}: {r['quality_note']}")
        if r["quality_flag"] != "ANOMALY":
            hist_map[did].append([
                int(r["publication_year"]),
                round(r["cumulative_sediment_m3"], 1) if r["cumulative_sediment_m3"] is not None else None,
                r["sediment_rate_pct"],
                r["design_sediment_m3"],
                r["total_capacity_m3"],
                r["source_id"],
            ])

    # Predictions lookup for adopted model
    pred_map: Dict[str, Dict[str, List[list]]] = defaultdict(lambda: defaultdict(list))
    pred_meta_map: Dict[str, tuple[str, str | None]] = {}
    if adopted_id:
        for r in conn.execute(
            """
            SELECT dam_id, scenario, horizon_years, target_year,
                   predicted_cumulative_m3, predicted_annual_m3, predicted_rate_pct,
                   pi_low_m3, pi_high_m3, confidence_level, status, reason
              FROM prediction_results
             WHERE model_id = ?
             ORDER BY dam_id, scenario, horizon_years ASC
            """,
            (adopted_id,),
        ):
            if r["dam_id"] not in pred_meta_map and r["scenario"] == "baseline":
                pred_meta_map[r["dam_id"]] = (r["status"], r["reason"] if r["status"] == "UNPREDICTABLE" else None)
            if r["status"] == "OK":
                pred_map[r["dam_id"]][r["scenario"]].append([
                    int(r["horizon_years"]),
                    int(r["target_year"]),
                    round(r["predicted_cumulative_m3"], 0) if r["predicted_cumulative_m3"] is not None else None,
                    round(r["predicted_annual_m3"], 0) if r["predicted_annual_m3"] is not None else None,
                    r["predicted_rate_pct"],
                    round(r["pi_low_m3"], 0) if r["pi_low_m3"] is not None else None,
                    round(r["pi_high_m3"], 0) if r["pi_high_m3"] is not None else None,
                    r["confidence_level"],
                ])

    # Build dam list JSON
    dam_rows = conn.execute(
        """
        SELECT dm.dam_id, dm.dam_name, dm.prefecture, dm.river_system, dm.river_name,
               dm.dam_type, dm.manager_category, dm.manager_name,
               dm.catchment_area_km2, dm.dam_height_m, dm.completion_year,
               dm.total_capacity_m3, dm.design_sediment_m3
          FROM dam_master dm
         WHERE dm.dam_id IN (SELECT DISTINCT dam_id FROM sediment_data WHERE quality_flag != 'ANOMALY')
         ORDER BY dm.dam_id
        """
    ).fetchall()

    dams_out = []
    rate_buckets = {
        "0〜20%": 0,
        "20〜40%": 0,
        "40〜60%": 0,
        "60〜80%": 0,
        "80〜100%": 0,
        "100%以上": 0,
    }
    region_rates: Dict[str, List[float]] = defaultdict(list)
    region_counts: Dict[str, int] = defaultdict(int)
    dams_over_100 = 0
    dams_over_80 = 0
    dams_predictable = 0
    dams_unpred = 0

    nat_proj = {
        h: {"baseline_m3": 0.0, "high_inflow_m3": 0.0, "low_inflow_m3": 0.0}
        for h in (0, 1, 5, 10, 20, 30)
    }

    for r in dam_rows:
        did = r["dam_id"]
        hist_full = hist_map.get(did, [])
        if not hist_full:
            continue
        latest_h = hist_full[-1]
        latest_year, latest_cum, rate_pct, latest_des, latest_tot, _ = latest_h
        hist_compact = [[h[0], h[1], h[2]] for h in hist_full]
        src_ids_compact = sorted({h[5] for h in hist_full if h[5]})

        preds_sc = pred_map.get(did, {})
        base_preds = preds_sc.get("baseline", [])
        status, unpred_reason = pred_meta_map.get(did, ("UNPREDICTABLE", "予測未実行"))

        p10 = next((p for p in base_preds if p[0] == 10), None)
        p30 = next((p for p in base_preds if p[0] == 30), None)

        if rate_pct is not None:
            if rate_pct >= 100:
                rate_buckets["100%以上"] += 1
                dams_over_100 += 1
                dams_over_80 += 1
            elif rate_pct >= 80:
                rate_buckets["80〜100%"] += 1
                dams_over_80 += 1
            elif rate_pct >= 60:
                rate_buckets["60〜80%"] += 1
            elif rate_pct >= 40:
                rate_buckets["40〜60%"] += 1
            elif rate_pct >= 20:
                rate_buckets["20〜40%"] += 1
            else:
                rate_buckets["0〜20%"] += 1

        region = PREF_TO_REGION.get(r["prefecture"] or "", "未分類")
        region_counts[region] += 1
        if rate_pct is not None and rate_pct <= 500:  # avoid single extreme legacy ratio skewing mean
            region_rates[region].append(rate_pct)

        if status == "OK":
            dams_predictable += 1
            nat_proj[0]["baseline_m3"] += latest_cum or 0.0
            nat_proj[0]["high_inflow_m3"] += latest_cum or 0.0
            nat_proj[0]["low_inflow_m3"] += latest_cum or 0.0
            for sc_key in ("baseline", "high_inflow", "low_inflow"):
                for p in preds_sc.get(sc_key, []):
                    h = p[0]
                    if h in nat_proj and p[2] is not None:
                        nat_proj[h][f"{sc_key}_m3"] += p[2]
        else:
            dams_unpred += 1

        dams_out.append({
            "dam_id": did,
            "dam_name": r["dam_name"],
            "prefecture": r["prefecture"],
            "river_system": r["river_system"],
            "river_name": r["river_name"],
            "dam_type": r["dam_type"],
            "manager_category": r["manager_category"],
            "manager_name": r["manager_name"],
            "catchment_area_km2": r["catchment_area_km2"],
            "dam_height_m": r["dam_height_m"],
            "completion_year": r["completion_year"],
            "total_capacity_m3": latest_tot or r["total_capacity_m3"],
            "design_sediment_m3": latest_des or r["design_sediment_m3"],
            "latest_year": latest_year,
            "latest_cum_m3": latest_cum,
            "latest_rate_pct": rate_pct,
            "pred10_m3": p10[2] if p10 else None,
            "pred30_m3": p30[2] if p30 else None,
            "annual_pred_rate_m3": p10[3] if p10 else None,
            "confidence_10": p10[7] if p10 else "予測不可",
            "status": status,
            "unpredictable_reason": unpred_reason,
            "has_quality_warning": did in qwarn_set,
            "quality_notes": qnotes_map.get(did, [])[-5:],
            "countermeasures": ops_map.get(did, []),
            "has_weather": did in weather_set,
            "backtest": bt_map.get(did),
            "source_ids": src_ids_compact,
            "history": hist_compact,
            "predictions": dict(preds_sc),
        })

    short_map = {
        "baseline": "過去傾向",
        "linear": "線形回帰",
        "rf": "RF",
        "lightgbm": "LightGBM",
        "xgboost": "XGBoost",
        "catboost": "CatBoost",
    }
    summary = {
        "generated_at": now,
        "stats": {
            "total_master_dams": total_master,
            "dams_with_sediment": len(dams_out),
            "dams_predictable": dams_predictable,
            "dams_unpredictable": dams_unpred,
            "dams_over_100": dams_over_100,
            "dams_over_80": dams_over_80,
            "adopted_model_name": adopted["model_name"] if adopted else None,
            "adopted_model_short": short_map.get(adopted["model_family"], adopted["model_family"]) if adopted else None,
            "adopted_rmse": adopted["rmse"] if adopted else None,
            "weather_dams": len(weather_set),
        },
        "rate_distribution": [{"bucket": k, "count": v} for k, v in rate_buckets.items()],
        "regional_stats": [
            {
                "region": reg,
                "count": region_counts[reg],
                "mean_rate_pct": round(sum(region_rates[reg]) / len(region_rates[reg]), 2) if region_rates[reg] else 0.0,
            }
            for reg in REGION_ORDER
            if region_counts[reg] > 0
        ],
        "national_projection": [
            {"horizon": h, **nat_proj[h]} for h in (0, 1, 5, 10, 20, 30)
        ],
        "models": [m for m in models_rows[:6]],
        "quality_counts": quality_counts,
        "scenarios": SCENARIOS,
        "sources": sources,
    }

    # Write JSON & HTML for GitHub Pages
    (DASHBOARD_DIR / "data" / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    (DASHBOARD_DIR / "data" / "dams.json").write_text(
        json.dumps(dams_out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    (DASHBOARD_DIR / "index.html").write_text(_build_dashboard_html(None), encoding="utf-8")

    # Also write CSV exports
    pd.read_sql_query("SELECT * FROM dam_master", conn).to_csv(PROCESSED_DIR / "dam_master.csv", index=False)
    pd.read_sql_query("SELECT * FROM model_registry ORDER BY trained_at DESC", conn).to_csv(
        PROCESSED_DIR / "model_comparison.csv", index=False
    )
    if adopted_id:
        pd.read_sql_query(
            """
            SELECT dm.dam_name, dm.prefecture, dm.river_system, pr.*
              FROM prediction_results pr
              JOIN dam_master dm ON dm.dam_id = pr.dam_id
             WHERE pr.model_id = ? AND pr.scenario = 'baseline' AND pr.horizon_years IN (10, 30)
            """,
            conn,
            params=(adopted_id,),
        ).to_csv(PROCESSED_DIR / "latest_predictions.csv", index=False)

    # Write Markdown Report
    top10_rate = sorted(
        [d for d in dams_out if d["latest_rate_pct"] is not None],
        key=lambda x: x["latest_rate_pct"],
        reverse=True,
    )[:10]
    report_lines = [
        f"# DAM-AI 定期解析レポート ({now[:10]})",
        "",
        "## 1. 全国サマリー",
        f"- 全国ダムマスタ登録数（国土数値情報 W01-14）: **{total_master:,} 基**",
        f"- 堆砂データ保有ダム数（国交省公表PDF）: **{len(dams_out):,} 基**",
        f"- 予測可能ダム数: **{dams_predictable:,} 基** / 予測不可（データ不足）: **{dams_unpred:,} 基**",
        f"- 計画堆砂量超過（堆砂率 100% 以上）: **{dams_over_100:,} 基** / 警戒（80% 以上）: **{dams_over_80:,} 基**",
        f"- 降水量補完済みダム（ERA5再解析・推定値区分）: **{len(weather_set):,} 基**",
        "",
        "## 2. モデル精度比較（時系列ホールドアウト検証・リークゼロ）",
        "| モデル | 採用 | MAE (千m³) | RMSE (千m³) | R² | Bias (千m³) | 90%区間被覆率 |",
        "| --- | :---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for m in models_rows[:6]:
        r2_s = f"{m['r2']:.4f}" if m["r2"] is not None else "—"
        report_lines.append(
            f"| {m['model_name']} | {'✅' if m['is_adopted'] else ''} | {m['mae']/1000:,.1f} | {m['rmse']/1000:,.1f} | {r2_s} | {m['bias']/1000:,.1f} | {m['interval_coverage']*100:.1f}% |"
        )
    report_lines.extend([
        "",
        "## 3. 堆砂率 上位10ダム（最新公表転記値）",
        "| ダム名 | 所在地 | 累積堆砂量 (千m³) | 堆砂率 (%) | 10年後予測 (千m³) | 30年後予測 (千m³) | 信頼度 |",
        "| --- | --- | ---: | ---: | ---: | ---: | :---: |",
    ])
    for d in top10_rate:
        p10s = f"{d['pred10_m3']/1000:,.0f}" if d["pred10_m3"] is not None else "予測不可"
        p30s = f"{d['pred30_m3']/1000:,.0f}" if d["pred30_m3"] is not None else "予測不可"
        report_lines.append(
            f"| {d['dam_name']} | {d['prefecture'] or '未照合'} | {d['latest_cum_m3']/1000:,.0f} | {d['latest_rate_pct']:.1f}% | {p10s} | {p30s} | {d['confidence_10']} |"
        )
    report_lines.extend([
        "",
        "## 4. データ品質・精度解釈上の注記",
        f"- 品質検査フラグ内訳: `{json.dumps(quality_counts, ensure_ascii=False)}`",
        "- 累積堆砂量に対する R² が高い値（0.998前後）を示すのは、直前の累積堆砂量を基準状態として入力しているためです。実運用上の予測スキル評価は **単純過去傾向ベースラインとの MAE / RMSE 改善幅** を重視してください。",
        "- 累積堆砂量の単純差分は、排砂・浚渫・掘削や測量基準変更の影響を含むため、そのまま土砂流入量と断定していません。",
        "- 平成30年度以前と令和元年度以降では公表様式が異なるため（R1以降は最新測量値の再掲を含む全ダムリスト）、再掲重複は自動検知・除外して学習しています。",
    ])
    report_path = REPORTS_DIR / "LATEST_REPORT.md"
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    return {
        "dashboard_html": str(DASHBOARD_DIR / "index.html"),
        "summary_json": str(DASHBOARD_DIR / "data" / "summary.json"),
        "dams_json": str(DASHBOARD_DIR / "data" / "dams.json"),
        "report_md": str(report_path),
        "dams_exported": len(dams_out),
    }


def write_standalone_html(artifact_path: Path) -> None:
    """Write a fully self-contained single-file HTML dashboard artifact (embedded JSON)."""
    s_txt = (DASHBOARD_DIR / "data" / "summary.json").read_text(encoding="utf-8")
    d_txt = (DASHBOARD_DIR / "data" / "dams.json").read_text(encoding="utf-8")
    embedded = f'{{"summary":{s_txt},"dams":{d_txt}}}'
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text(_build_dashboard_html(embedded), encoding="utf-8")
