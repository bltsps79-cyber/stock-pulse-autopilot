"""SEC Form 4 insider transactions & 13F institutional holdings analytics."""

from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pandas as pd
import yfinance as yf

SEC_HEADERS = {"User-Agent": "StockPulse/1.0 (market-research@stockpulse.local)"}

_CIK_MAP: dict[str, str] = {}
_CIK_LOADED_AT: float = 0.0

_SMART_MONEY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SMART_MONEY_TTL_SEC = 1800.0


def _safe_float(val: Any, digits: int = 2) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, digits)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int | None:
    f = _safe_float(val, 0)
    return int(f) if f is not None else None


def get_sec_cik(symbol: str) -> str | None:
    """Look up zero-padded 10-digit SEC CIK from official SEC company_tickers.json."""
    global _CIK_LOADED_AT
    sym = symbol.strip().upper()
    now = time.time()
    if not _CIK_MAP or (now - _CIK_LOADED_AT) > 86400.0:
        try:
            resp = httpx.get(
                "https://www.sec.gov/files/company_tickers.json",
                headers=SEC_HEADERS,
                timeout=8.0,
            )
            if resp.status_code == 200:
                payload = resp.json()
                for entry in payload.values():
                    ticker = str(entry.get("ticker") or "").upper()
                    cik_str = str(entry.get("cik_str") or "").zfill(10)
                    if ticker and cik_str:
                        _CIK_MAP[ticker] = cik_str
                _CIK_LOADED_AT = now
        except Exception as exc:
            print(f"[smart_money] SEC CIK map fetch failed: {exc}")
    return _CIK_MAP.get(sym)


def _classify_insider_action(tx_type: str, text: str) -> tuple[str, str]:
    combined = f"{tx_type} {text}".lower()
    if "purchase" in combined or "buy" in combined or "bought" in combined:
        return "買進", "buy"
    if "sale" in combined or "sell" in combined or "sold" in combined:
        return "賣出", "sell"
    if "gift" in combined:
        return "贈與", "other"
    if "award" in combined or "grant" in combined or "stock award" in combined:
        return "股權獎酬", "other"
    if "conversion" in combined or "exercise" in combined or "option" in combined:
        return "行權轉換", "other"
    return "申報異動", "other"


def _parse_date_str(val: Any) -> tuple[str, datetime | None]:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return "--", None
    try:
        ts = pd.Timestamp(val)
        if pd.isna(ts):
            return "--", None
        dt = ts.to_pydatetime()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%d"), dt
    except Exception:
        return str(val)[:10], None


def fetch_smart_money(symbol: str, force: bool = False) -> dict[str, Any]:
    """Fetch and analyze SEC Form 4 insider trades and 13F institutional holdings."""
    sym = symbol.strip().upper()
    now = time.time()
    cached = _SMART_MONEY_CACHE.get(sym)
    if cached and not force and (now - cached[0]) < _SMART_MONEY_TTL_SEC:
        return cached[1]

    cik = get_sec_cik(sym)
    sec_form4_url = (
        f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=4&owner=include&count=40"
        if cik
        else f"https://www.sec.gov/edgar/searchedgar/companysearch"
    )
    sec_13f_url = (
        f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=13&owner=include&count=40"
        if cik
        else "https://www.sec.gov/edgar/searchedgar/companysearch"
    )

    ticker = yf.Ticker(sym)

    # 1. SEC Form 4 Insider Transactions
    insiders: list[dict[str, Any]] = []
    buy_count_90d = 0
    sell_count_90d = 0
    buy_value_90d = 0.0
    sell_value_90d = 0.0
    cutoff_90d = datetime.now(timezone.utc) - timedelta(days=90)

    try:
        ins_df = ticker.insider_transactions
        if ins_df is not None and not ins_df.empty:
            for _, row in ins_df.head(25).iterrows():
                date_str, dt = _parse_date_str(row.get("Start Date"))
                tx_raw = str(row.get("Transaction") or "")
                text_raw = str(row.get("Text") or "")
                action_label, action_code = _classify_insider_action(tx_raw, text_raw)
                shares = _safe_int(row.get("Shares"))
                value = _safe_float(row.get("Value"), 0)

                if dt and dt >= cutoff_90d:
                    if action_code == "buy":
                        buy_count_90d += 1
                        buy_value_90d += value or 0.0
                    elif action_code == "sell":
                        sell_count_90d += 1
                        sell_value_90d += value or 0.0

                if len(insiders) < 12:
                    insiders.append(
                        {
                            "date": date_str,
                            "insider": str(row.get("Insider") or "未知內部人").strip(),
                            "position": str(row.get("Position") or "").strip(),
                            "action": action_label,
                            "action_code": action_code,
                            "shares": shares,
                            "value": value,
                            "text": text_raw.strip(),
                            "ownership": str(row.get("Ownership") or "").strip(),
                        }
                    )
    except Exception as exc:
        print(f"[smart_money] Insider transactions error for {sym}: {exc}")

    net_value_90d = buy_value_90d - sell_value_90d
    if buy_count_90d > 0 and buy_value_90d >= sell_value_90d:
        insider_signal, insider_code = "內部人淨買進", "bullish"
    elif buy_count_90d >= 2:
        insider_signal, insider_code = "內部人逢低買進", "bullish"
    elif sell_count_90d >= 3 and buy_count_90d == 0:
        insider_signal, insider_code = "內部人持續減持", "bearish"
    elif sell_count_90d > 0 and buy_count_90d == 0:
        insider_signal, insider_code = "內部人偏賣出", "bearish"
    else:
        insider_signal, insider_code = "無顯著異動", "neutral"

    # 2. SEC 13F Institutional Holdings
    institutions: list[dict[str, Any]] = []
    increased_count = 0
    decreased_count = 0
    unchanged_count = 0
    total_top10_pct = 0.0
    latest_report_date = "--"

    try:
        inst_df = ticker.institutional_holders
        if inst_df is not None and not inst_df.empty:
            for _, row in inst_df.head(10).iterrows():
                rep_date, _ = _parse_date_str(row.get("Date Reported"))
                if latest_report_date == "--" and rep_date != "--":
                    latest_report_date = rep_date

                pct_held_raw = _safe_float(row.get("pctHeld"), 4)
                pct_held = round(pct_held_raw * 100.0, 2) if pct_held_raw is not None else None
                if pct_held is not None:
                    total_top10_pct += pct_held

                pct_chg_raw = _safe_float(row.get("pctChange"), 4)
                pct_chg = round(pct_chg_raw * 100.0, 2) if pct_chg_raw is not None else None

                if pct_chg is not None:
                    if pct_chg > 0.25:
                        increased_count += 1
                    elif pct_chg < -0.25:
                        decreased_count += 1
                    else:
                        unchanged_count += 1

                institutions.append(
                    {
                        "holder": str(row.get("Holder") or "未知機構").strip(),
                        "date_reported": rep_date,
                        "pct_held": pct_held,
                        "shares": _safe_int(row.get("Shares")),
                        "value": _safe_float(row.get("Value"), 0),
                        "pct_change": pct_chg,
                    }
                )
    except Exception as exc:
        print(f"[smart_money] Institutional holders error for {sym}: {exc}")

    # Major ownership percentages (institutions vs insiders)
    inst_ownership_pct = None
    insider_ownership_pct = None
    try:
        mh = ticker.major_holders
        if mh is not None and not mh.empty:
            for idx, row in mh.iterrows():
                key = str(idx).lower()
                val = _safe_float(row.iloc[0], 4)
                if val is None:
                    continue
                pct_val = round(val * 100.0, 2) if val <= 1.0 else round(val, 2)
                if "institutionspercentheld" in key:
                    inst_ownership_pct = pct_val
                elif "insiderspercentheld" in key:
                    insider_ownership_pct = pct_val
    except Exception:
        pass

    if increased_count > decreased_count and increased_count >= 3:
        inst_signal, inst_code = "機構偏加碼", "bullish"
    elif decreased_count > increased_count and decreased_count >= 3:
        inst_signal, inst_code = "機構偏減碼", "bearish"
    elif institutions:
        inst_signal, inst_code = "機構持倉穩定", "neutral"
    else:
        inst_signal, inst_code = "ETF / 無 13F 明細", "neutral"

    payload = {
        "symbol": sym,
        "cik": cik,
        "sec_form4_url": sec_form4_url,
        "sec_13f_url": sec_13f_url,
        "form4": {
            "summary": {
                "buy_count_90d": buy_count_90d,
                "sell_count_90d": sell_count_90d,
                "buy_value_90d": round(buy_value_90d, 0),
                "sell_value_90d": round(sell_value_90d, 0),
                "net_value_90d": round(net_value_90d, 0),
                "signal": insider_signal,
                "signal_code": insider_code,
            },
            "transactions": insiders,
        },
        "holdings_13f": {
            "summary": {
                "latest_report_date": latest_report_date,
                "inst_ownership_pct": inst_ownership_pct,
                "insider_ownership_pct": insider_ownership_pct,
                "top10_pct": round(total_top10_pct, 2),
                "increased_count": increased_count,
                "decreased_count": decreased_count,
                "unchanged_count": unchanged_count,
                "signal": inst_signal,
                "signal_code": inst_code,
            },
            "holders": institutions,
        },
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    _SMART_MONEY_CACHE[sym] = (time.time(), payload)
    return payload


def get_cached_smart_money(symbol: str) -> dict[str, Any] | None:
    cached = _SMART_MONEY_CACHE.get(symbol.strip().upper())
    return cached[1] if cached else None


def enrich_smart_money_batch(symbols: list[str]) -> bool:
    """Gently refresh Form 4 + 13F data for all symbols in the watchlist."""
    now = time.time()
    updated_any = False
    for sym in symbols:
        key = sym.strip().upper()
        cached = _SMART_MONEY_CACHE.get(key)
        if cached and (now - cached[0]) < _SMART_MONEY_TTL_SEC:
            continue
        try:
            fetch_smart_money(key)
            updated_any = True
        except Exception as exc:
            print(f"[smart_money] Batch enrich error for {key}: {exc}")
    return updated_any


def generate_smart_money_alerts(symbol: str, sm: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect notable SEC Form 4 insider buys/large sales and 13F institutional swings."""
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    alerts: list[dict[str, Any]] = []

    cutoff_30d = (now_dt - timedelta(days=30)).strftime("%Y-%m-%d")
    cutoff_14d = (now_dt - timedelta(days=14)).strftime("%Y-%m-%d")

    for tx in (sm.get("form4") or {}).get("transactions", [])[:6]:
        tx_date = tx.get("date", "")
        val = tx.get("value") or 0
        if tx.get("action_code") == "buy" and tx_date >= cutoff_30d:
            alerts.append(
                {
                    "id": f"{symbol}:form4:buy:{tx_date}:{tx.get('insider')}",
                    "symbol": symbol,
                    "type": "Form 4 買進",
                    "severity": "high",
                    "title": f"{symbol} 內部人公開買進（{tx.get('insider')}）",
                    "detail": f"{tx_date} · {tx.get('position') or '內部人'} 買進 {tx.get('shares') or 0:,} 股（約 ${val:,.0f}）。",
                    "timestamp": now_iso,
                }
            )
        elif tx.get("action_code") == "sell" and tx_date >= cutoff_14d and val >= 5_000_000:
            alerts.append(
                {
                    "id": f"{symbol}:form4:sell:{tx_date}:{tx.get('insider')}",
                    "symbol": symbol,
                    "type": "Form 4 大額減持",
                    "severity": "medium",
                    "title": f"{symbol} 內部人大額賣出（約 ${val / 1e6:.1f}M）",
                    "detail": f"{tx_date} · {tx.get('insider')}（{tx.get('position') or '高管'}）賣出 {tx.get('shares') or 0:,} 股。",
                    "timestamp": now_iso,
                }
            )

    for h in (sm.get("holdings_13f") or {}).get("holders", [])[:5]:
        chg = h.get("pct_change")
        if chg is not None and abs(chg) >= 10.0:
            direction = "大幅加碼" if chg > 0 else "大幅減碼"
            alerts.append(
                {
                    "id": f"{symbol}:13f:{h.get('holder')}:{h.get('date_reported')}",
                    "symbol": symbol,
                    "type": "13F 機構異動",
                    "severity": "medium" if chg > 0 else "info",
                    "title": f"{symbol} {h.get('holder')} 單季{direction} {chg:+.1f}%",
                    "detail": f"最新 13F（{h.get('date_reported')}）持股比例 {h.get('pct_held') or 0:.2f}%。",
                    "timestamp": now_iso,
                }
            )

    return alerts
