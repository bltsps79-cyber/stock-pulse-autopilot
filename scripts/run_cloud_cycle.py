"""Cloud headless runner for GitHub Actions 24/7 Autonomous AI Trading & GitHub Pages export."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.autopilot import AutonomousTrader
from app.smart_money import fetch_smart_money
from app.strategies import compute_backtests_and_prices

DOCS_DIR = ROOT / "docs"
DOCS_DATA_DIR = DOCS_DIR / "data"
STATIC_DIR = ROOT / "static"

PUBLIC_URL = os.environ.get(
    "PUBLIC_APP_URL", "https://bltsps79-cyber.github.io/stock-pulse-autopilot"
).rstrip("/")


async def main() -> None:
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Warm 3Y backtest benchmarks
    print("[cloud_cycle] Computing 3Y strategy backtests...", flush=True)
    await asyncio.to_thread(compute_backtests_and_prices)

    # 2. Run one full autonomous cycle (live quotes + live news reading + BUY/SELL decisions)
    trader = AutonomousTrader()
    print("[cloud_cycle] Running autonomous news-reading & trading cycle...", flush=True)
    result = await trader.run_cycle()
    print(f"[cloud_cycle] Cycle result: {result}", flush=True)

    # 3. Export dashboard JSON & .ics calendar reminder
    payload = trader.get_dashboard_payload()
    payload["status"]["storage"] = "GitHub 24/7 雲端永久保存 (每 10 分鐘自動執行)"
    payload["status"]["public_url"] = PUBLIC_URL

    (DOCS_DATA_DIR / "autopilot.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    ics_content = trader.generate_ics_reminder(PUBLIC_URL)
    (DOCS_DATA_DIR / "reminder.ics").write_text(ics_content, encoding="utf-8")

    # 4. Export SEC Form 4 & 13F smart money cache for core symbols (top 12 most weighted)
    sm_path = DOCS_DATA_DIR / "smart_money.json"
    sm_data: dict = {}
    if sm_path.exists():
        try:
            sm_data = json.loads(sm_path.read_text(encoding="utf-8"))
        except Exception:
            sm_data = {}

    core_syms = ["NVDA", "TSM", "PLTR", "LLY", "VRT", "META", "CRWD", "GOOGL", "AVGO", "GE", "ETN", "BRK-B"]
    for sym in core_syms:
        if sym not in sm_data:
            try:
                sm_data[sym] = await asyncio.to_thread(fetch_smart_money, sym)
            except Exception as exc:
                print(f"[cloud_cycle] Smart money skip {sym}: {exc}")

    sm_path.write_text(json.dumps(sm_data, ensure_ascii=False), encoding="utf-8")

    # 5. Copy static UI files to docs/ with relative paths for GitHub Pages compatibility
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/static/styles.css', 'href="./styles.css')
    html = html.replace('src="/static/app.js', 'src="./app.js')
    html = html.replace('href="/api/autopilot/reminder.ics"', 'href="./data/reminder.ics"')
    (DOCS_DIR / "index.html").write_text(html, encoding="utf-8")
    shutil.copy2(STATIC_DIR / "styles.css", DOCS_DIR / "styles.css")
    shutil.copy2(STATIC_DIR / "app.js", DOCS_DIR / "app.js")
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    # 6. Write review_due marker for GitHub Actions Day-14 auto-issue reminder
    rev = payload.get("review_schedule") or {}
    if rev.get("is_review_due"):
        aud = payload.get("audit") or {}
        ov = payload.get("overview") or {}
        md = (
            f"## ⏰ Stock Pulse 2 星期 AI 操盤檢討報告（{rev.get('review_due_date')}）\n\n"
            f"- **一鍵檢視完整介面**：{PUBLIC_URL}\n"
            f"- **10 套方案總淨值**：`${ov.get('total_equity', 0):,.2f}`（累計報酬 `{ov.get('total_return_pct', 0):+.2f}%`，同期 SPY `{ov.get('spy_return_pct', 0):+.2f}%`）\n"
            f"- **AI 決策事後勝率**：`{aud.get('win_rate_pct')}%`（好決策 `{aud.get('good_count')}` 筆 / 待檢討 `{aud.get('bad_count')}` 筆）\n"
            f"- **領先方案**：`{(ov.get('leader') or {}).get('name')}` (`{(ov.get('leader') or {}).get('return_pct')}%`)\n"
            f"- **落後方案**：`{(ov.get('laggard') or {}).get('name')}` (`{(ov.get('laggard') or {}).get('return_pct')}%`)\n\n"
            f"請回到對話中告訴我「開始檢討 2 星期績效」，我們一起逐筆分析每個 Action 的好與壞並調整下一輪策略！\n"
        )
        (DOCS_DATA_DIR / "review_due.md").write_text(md, encoding="utf-8")

    print(
        f"[cloud_cycle] Exported docs/data/autopilot.json "
        f"(cycles={payload['status']['cycle_count']}, "
        f"news={payload['status']['news_read_total']}, "
        f"actions={payload['status']['total_actions']})",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
