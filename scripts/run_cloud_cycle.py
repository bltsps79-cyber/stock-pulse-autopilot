"""Cloud headless runner for GitHub Actions 24/7 Autopilot v2.0 ($7,200 Low-Frequency Sniper)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.autopilot import AutonomousTrader, CORE_PORTFOLIO_DEF, compute_v2_backtest
from app.smart_money import fetch_smart_money

DOCS_DIR = ROOT / "docs"
DOCS_DATA_DIR = DOCS_DIR / "data"
STATIC_DIR = ROOT / "static"

PUBLIC_URL = os.environ.get(
    "PUBLIC_APP_URL", "https://stephen0002-stock-pulse-autopilot.static.hf.space"
).rstrip("/")


async def main() -> None:
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Compute 3Y backtest for the $7,200 portfolio vs SPY/QQQ
    print("[cloud_cycle.v2] Computing 3Y backtest for $7,200 portfolio...", flush=True)
    await asyncio.to_thread(compute_v2_backtest)

    # 2. Run one autonomous news-reading & low-frequency sniper cycle
    trader = AutonomousTrader()
    print("[cloud_cycle.v2] Running v2.0 news-reading & low-frequency sniper cycle...", flush=True)
    result = await trader.run_cycle()
    print(f"[cloud_cycle.v2] Cycle result: {result}", flush=True)

    # 3. Export dashboard JSON & .ics calendar reminder
    payload = trader.get_dashboard_payload()
    payload["status"]["public_url"] = PUBLIC_URL

    (DOCS_DATA_DIR / "autopilot.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    ics_content = trader.generate_ics_reminder(PUBLIC_URL)
    (DOCS_DATA_DIR / "reminder.ics").write_text(ics_content, encoding="utf-8")

    # 4. Refresh SEC Form 4 & 13F smart money cache for the 8 core+bench symbols
    sm_path = DOCS_DATA_DIR / "smart_money.json"
    sm_data: dict = {}
    if sm_path.exists():
        try:
            sm_data = json.loads(sm_path.read_text(encoding="utf-8"))
        except Exception:
            sm_data = {}

    syms = [h["symbol"] for h in CORE_PORTFOLIO_DEF["holdings"]] + [
        b["symbol"] for b in CORE_PORTFOLIO_DEF["sniper_bench"]
    ]
    for sym in syms:
        if sym not in sm_data:
            try:
                sm_data[sym] = await asyncio.to_thread(fetch_smart_money, sym)
            except Exception as exc:
                print(f"[cloud_cycle.v2] Smart money skip {sym}: {exc}")

    sm_path.write_text(json.dumps(sm_data, ensure_ascii=False), encoding="utf-8")

    # 5. Copy static UI files to docs/
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/static/styles.css', 'href="./styles.css')
    html = html.replace('src="/static/app.js', 'src="./app.js')
    html = html.replace('href="/api/autopilot/reminder.ics"', 'href="./data/reminder.ics"')
    (DOCS_DIR / "index.html").write_text(html, encoding="utf-8")
    shutil.copy2(STATIC_DIR / "styles.css", DOCS_DIR / "styles.css")
    shutil.copy2(STATIC_DIR / "app.js", DOCS_DIR / "app.js")
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    # 6. Write review_due marker for Day-14 auto-issue reminder (2027-01-05)
    rev = payload.get("review_schedule") or {}
    due_marker = DOCS_DATA_DIR / "review_due.md"
    if rev.get("is_review_due"):
        aud = payload.get("audit") or {}
        ov = payload.get("overview") or {}
        md = (
            f"## ⏰ Stock Pulse $7,200 低頻狙擊版 — 雙週檢討報告（{rev.get('review_due_date')}）\n\n"
            f"- **一鍵檢視介面**：{PUBLIC_URL}\n"
            f"- **帳戶總淨值**：`${ov.get('total_equity', 0):,.2f}`（初始 `$7,200.00`，累計報酬 `{ov.get('total_return_pct', 0):+.2f}%`，同期 SPY `{ov.get('spy_return_pct', 0):+.2f}%`）\n"
            f"- **AI 買賣勝率**：`{aud.get('win_rate_pct')}%`（好決策 `{aud.get('good_count')}` 筆 / 待檢討 `{aud.get('bad_count')}` 筆）\n\n"
            f"請回到對話中告訴我「請檢討」，我們一起檢視這兩星期極低頻操作的每一筆好與壞！\n"
        )
        due_marker.write_text(md, encoding="utf-8")
    elif due_marker.exists():
        due_marker.unlink()

    print(
        f"[cloud_cycle.v2] Exported docs/data/autopilot.json "
        f"(equity=${payload['overview']['total_equity']:,.2f}, "
        f"cycles={payload['status']['cycle_count']}, "
        f"news={payload['status']['news_read_total']}, "
        f"actions={payload['status']['total_actions']})",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
