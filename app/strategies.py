"""10 Challenge-20%-CAGR Investment Strategies, Live Tracking, and Bi-Weekly Review Ledger."""

from __future__ import annotations

import json
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from app.market_data import _fetch_yahoo_chart_raw, fetch_stock_snapshot
from app.smart_money import get_cached_smart_money

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
REVIEWS_FILE = DATA_DIR / "strategy_reviews.json"

STRATEGY_DEFINITIONS: list[dict[str, Any]] = [
    {
        "id": "S01",
        "code": "AI-COMPUTE",
        "name": "方案 01｜AI 算力與記憶體週期突擊",
        "style": "高彈性成長進攻",
        "risk_level": "高波動 (進取型)",
        "target_cagr": "25%–40%",
        "market_direction": "看多 AI 算力資本支出延續，押注 GPU/ASIC 與 HBM 記憶體在庫存消化後迎來第二波主升段。",
        "logic": (
            "本方案鎖定全球 AI 算力供應鏈最核心的『晶片設計 + 先進製程 + 高速記憶體 + 網通介面』。"
            "雖然過去一年部分算力權值股因市場擔憂資本支出見頂而大幅回調（如 NVDA -30%、AVGO -23%），"
            "但多數標的預估本益比已壓縮至 8x–24x，且機構目標價上行空間高達 55%–120%。"
            "一旦市場確認 AI 推論需求接棒訓練需求，這組高 Beta 資產反彈彈性最大。"
        ),
        "strengths": [
            "產業護城河極深（TSMC 先進封裝、NVDA/AVGO/MU 寡佔），上行爆發力為 10 套方案最高等級。",
            "經過近期回調後估值大幅去泡沫化（NVDA/MU 預估 PE 僅個位數至十幾倍），具備估值修復空間。",
            "結合 TSM（Form 4 內部人 2 買 0 賣）與 AMD（13F 機構 8 加 2 減）提供籌碼支撐。",
        ],
        "weaknesses": [
            "產業高度單一集中於半導體，若雲端巨頭削減 CapEx 或美國祭出新出口禁令，組合將同步重挫。",
            "年化波動率高達 ~46%，歷史最大回撤近 -39%，不適合無法承受短期劇烈震盪的資金。",
            "目前多檔標的技術面仍處於右側確認前（RSI 偏低或 MACD 偏弱），進場過早可能承受磨底風險。",
        ],
        "rebalance_rule": "每 2 週檢查半導體設備與雲端 CapEx 指引；若單檔跌破年線且 13F 轉淨減碼則降倉 5%。",
        "holdings": [
            {"symbol": "NVDA", "weight": 20, "reason": "AI GPU 絕對龍頭，預估 PE 壓低至 ~8x，目標價潛在空間 >80%"},
            {"symbol": "AVGO", "weight": 20, "reason": "客製化 AI ASIC 與高速網通核心，13F 機構 6 加 3 減偏多"},
            {"symbol": "TSM", "weight": 20, "reason": "先進製程與 CoWoS 獨佔，少見出現 Form 4 內部人淨買進"},
            {"symbol": "MU", "weight": 15, "reason": "HBM 高頻寬記憶體高彈性週期股，3 年年化報酬破百"},
            {"symbol": "AMD", "weight": 15, "reason": "資料中心 GPU 第二供應商，13F 機構 8 加 2 減高度加碼"},
            {"symbol": "MRVL", "weight": 10, "reason": "光通訊 DSP 與客製化晶片衛星部位，放大週期彈性"},
        ],
    },
    {
        "id": "S02",
        "code": "13F-WHALE",
        "name": "方案 02｜SEC 13F 機構共識重倉追蹤",
        "style": "聰明錢跟單",
        "risk_level": "中高波動 (積極型)",
        "target_cagr": "25%–35%",
        "market_direction": "順應華爾街大型機構資金流向，押注『機構連續增持 + 跨產業基本面共振』的強勢板塊。",
        "logic": (
            "大型機構（如 BlackRock、Vanguard、Fidelity、對沖基金）擁有產業第一手調研優勢。"
            "本方案嚴格篩選『前十大 13F 機構淨加碼家數 ≥ 5 家』且機構總持股達 66%–86% 的標的，"
            "橫跨資安（CRWD 10 加 0 減）、AI 散熱（VRT 8 加 2 減）、AI 企業軟體（PLTR 7 加 1 減）、"
            "醫療（LLY 7 加 2 減）、核電（CEG 7 加 2 減）與晶片（AMD 8 加 2 減），實現聰明錢跨產業分散。"
        ),
        "strengths": [
            "歷史 3 年年化報酬高達 ~70%，近 1 年仍維持 +40% 強勁正報酬，動能與共識兼具。",
            "籌碼結構極為紮實，前十大機構一致性買盤能有效緩衝中小型股的流動性風險。",
            "橫跨科技、工業、醫療與公用事業四個板塊，避免純押單一題材。",
        ],
        "weaknesses": [
            "13F 申報有 45 天季度延遲，當市場風格急轉時，機構可能已在季中悄悄減倉但尚未揭露。",
            "CRWD、PLTR 預估本益比偏高（70x–158x），對利率反彈或成長放緩極為敏感。",
            "歷史最大回撤約 -34.5%，需要配合移動停利或季度調倉紀律。",
        ],
        "rebalance_rule": "每季 13F 公布日與每 2 週檢視一次；若任何持股出現 13F 前十大轉為淨減碼（減 > 加），立即替換。",
        "holdings": [
            {"symbol": "CRWD", "weight": 20, "reason": "前十大 13F 機構 10 家全數加碼（10+/0-），機構共識度全場第一"},
            {"symbol": "VRT", "weight": 20, "reason": "13F 機構 8 加 2 減，機構持股 83.9%，目標價空間逾 80%"},
            {"symbol": "PLTR", "weight": 15, "reason": "AI 企業作業系統龍頭，13F 機構 7 加 1 減且技術面突破 R1"},
            {"symbol": "LLY", "weight": 15, "reason": "代謝/減肥藥護城河，13F 機構 7 加 2 減，提供醫療防禦成長"},
            {"symbol": "AMD", "weight": 15, "reason": "13F 機構 8 加 2 減大舉建倉，近 1 年漲幅領先同業"},
            {"symbol": "CEG", "weight": 15, "reason": "AI 核電基載電力龍頭，13F 機構 7 加 2 減逢低吸納"},
        ],
    },
    {
        "id": "S03",
        "code": "AI-POWER",
        "name": "方案 03｜AI 電力、電網與散熱實體基建",
        "style": "硬體瓶頸紅利",
        "risk_level": "中高波動 (主題進取型)",
        "target_cagr": "22%–32%",
        "market_direction": "看多『算力盡頭是電力』結構性缺口，預測未來 1–3 年電網變壓器、液冷散熱與核電定價權持續上升。",
        "logic": (
            "當晶片供給逐步緩解後，資料中心真正的物理瓶頸轉向『電力供給、變電配電與高密度散熱』。"
            "本方案配置美國核能與獨立發電龍頭（CEG、VST）、資料中心熱管理龍頭（VRT）、"
            "電網配電設備龍頭（ETN，近期出現 Form 4 內部人 5 買 0 賣）及燃氣渦輪發電（GE），"
            "目前多數電力股正處於估值回調後 13x–19x 區間，具備長線補漲條件。"
        ),
        "strengths": [
            "切中 AI 建置中週期最長、訂單能見度最高的實體基建環節，受單一晶片架構迭代影響較小。",
            "ETN 出現罕見的 Form 4 內部人 5 筆公開買進（0 賣出），VRT/CEG/VST 亦獲 13F 機構普遍加碼。",
            "除 GE 外多數標的預估 P/E 落於 13x–19x，安全邊際優於高估值 SaaS 軟體股。",
        ],
        "weaknesses": [
            "公用事業與工業基建股在利率走高或景氣衰退預期升溫時，短線容易面臨殺估值（近 1 年 VST/CEG 回檔較深）。",
            "歷史最大回撤約 -44%，波動度高於一般人對傳統電力股的印象。",
            "高度依賴美國能源政策、核能審批進度與科技巨頭購電協議 (PPA) 簽署節奏。",
        ],
        "rebalance_rule": "追蹤每 2 週的美國十年期公債殖利率與資料中心 PPA 簽約新聞，若跌破關鍵支撐則分批接回。",
        "holdings": [
            {"symbol": "VRT", "weight": 25, "reason": "資料中心液冷與電源管理核心，13F 機構 8+/2- 重倉"},
            {"symbol": "VST", "weight": 20, "reason": "電力供應高彈性標的，預估 PE 僅 13.2x 且機構 6+/2-"},
            {"symbol": "CEG", "weight": 20, "reason": "美國最大無碳核電營運商，受惠科技巨頭長期購電合約"},
            {"symbol": "GE", "weight": 20, "reason": "航太與電氣化渦輪雙引擎，技術評分 77 強力偏多、低回撤"},
            {"symbol": "ETN", "weight": 15, "reason": "電網設備關鍵供應商，出現罕見 Form 4 內部人 5 買 0 賣訊號"},
        ],
    },
    {
        "id": "S04",
        "code": "FORM4-INSIDER",
        "name": "方案 04｜Form 4 內部人買進與折價價值",
        "style": "內部人籌碼＋價值成長",
        "risk_level": "中度波動 (穩健進取型)",
        "target_cagr": "20%–28%",
        "market_direction": "當市場分歧加劇時，跟隨最了解公司真實訂單的內部人『自掏腰包公開買進』訊號布局。",
        "logic": (
            "高管賣股可能有稅務、多元資產配置或 10b5-1 計畫等雜訊，但內部人自掏腰包在公開市場買股往往只有一個理由：認為股價被低估。"
            "我們從全市場篩選出近 90 日真正有 Form 4 買進紀錄的優質龍頭（ETN 5 買 0 賣、TSM 2 買 0 賣、BRK-B、PLTR、UBER），"
            "搭配基本面現金流極強且估值僅 18x 的 GOOGL，形成高勝率的聰明錢組合。"
        ),
        "strengths": [
            "3 年回測最大回撤僅 -21.5%（遠低於純科技策略），夏普比率達 1.31，風險報酬比極佳。",
            "結合了波克夏（BRK-B）的防禦現金流與 TSM/PLTR/ETN 的實質成長動能。",
            "預估本益比整體偏低（TSM 14.5x、UBER 14.1x、GOOGL 18.7x、ETN 19.5x），不易受估值下修重創。",
        ],
        "weaknesses": [
            "在純題材狂飆牛市中，因配置了 BRK-B 與工業/平台股，爆發力不如全押 AI 算力的方案。",
            "UBER 過去一年股價表現疲弱，需觀察自動駕駛競爭格局是否壓抑估值。",
            "Form 4 買進標的數量稀少，每 2 週須重新掃描全市場是否有新的高管買進訊號可替換。",
        ],
        "rebalance_rule": "每 2 週掃描 SEC Form 4 買進榜單；若有新龍頭出現高管 Cluster Buy（多位高管集體買進）即納入替換弱勢股。",
        "holdings": [
            {"symbol": "TSM", "weight": 25, "reason": "Form 4 內部人 2 買 0 賣、預估 PE 14.5x，3 年 CAGR 50%"},
            {"symbol": "ETN", "weight": 20, "reason": "Form 4 內部人 5 買 0 賣，工業電氣化龍頭、目標價空間 >40%"},
            {"symbol": "BRK-B", "weight": 20, "reason": "波克夏穩健底座，Form 4 有買進且 13F 機構 8+/1-，最大回撤僅 -15%"},
            {"symbol": "PLTR", "weight": 15, "reason": "少數兼具 Form 4 買進與 13F 7+/1- 的高成長 AI 軟體股"},
            {"symbol": "UBER", "weight": 10, "reason": "高管買進、自由現金流轉強且預估 PE 僅 14x 的低估平台股"},
            {"symbol": "GOOGL", "weight": 10, "reason": "預估 PE 18.7x、機構偏加碼，雲端與 AI 搜尋現金牛"},
        ],
    },
    {
        "id": "S05",
        "code": "LOW-DD-COMPOUNDER",
        "name": "方案 05｜低回撤穩健 20%+ 複利核心",
        "style": "高品質低波動複利",
        "risk_level": "低中波動 (核心防禦成長)",
        "target_cagr": "20%–26%",
        "market_direction": "假設未來一年市場震盪加劇、類股輪動加快，優先保護本金回撤以換取長期穩健複利。",
        "logic": (
            "挑戰年化 20% 最大的敵人不是賺太慢，而是『大跌 40% 後需要漲 67% 才能回本』。"
            "本方案精選跨金融、零售、醫療、航太國防的護城河巨頭（BRK-B、COST、LLY、JPM、GE、LMT），"
            "歷史 3 年年化報酬達 29.4%、近 1 年仍達 +24.0%，最驚人的是波動率僅 15.5%、最大回撤僅 -14.0%——比 SPY 大盤還要穩！"
        ),
        "strengths": [
            "10 套方案中唯一歷史最大回撤（-14.0%）與波動率（15.5%）雙雙優於 S&P 500（-19.0% / 16.0%）的組合。",
            "近 1 年大盤僅漲 +5.6% 的環境下仍逆勢創造 +24.0% 報酬，抗跌與輪動適應力極強。",
            "完全不受單一科技週期綁架，適合作為核心主力資金長期持有。",
        ],
        "weaknesses": [
            "在科技股單邊狂牛市（如 2023/2024 年式漲勢）中，報酬會落後給純 AI 半導體或高動能組合。",
            "COST（43x）與 GE（35x）當前估值不低，若消費或航太訂單稍有雜音可能出現估值消化。",
            "國防股 LMT 受美國聯邦預算與地緣政治談判消息影響較大。",
        ],
        "rebalance_rule": "每 2 週檢視相對 SPY 的 Beta 與回撤控制；適合設定為投資人的核心底倉（Core）。",
        "holdings": [
            {"symbol": "BRK-B", "weight": 20, "reason": "坐擁龐大現金與保險浮存金，13F 8+/1-，最大回撤僅 -15%"},
            {"symbol": "COST", "weight": 20, "reason": "會員制零售絕對護城河，13F 7+/2-，3 年 CAGR 21% 且低波動"},
            {"symbol": "LLY", "weight": 20, "reason": "全球藥王級創新動能，13F 7+/2-，近 1 年 +43.9%"},
            {"symbol": "JPM", "weight": 15, "reason": "美國銀行業龍頭，預估 PE 12.1x、殖利率與資本充足率兼具"},
            {"symbol": "GE", "weight": 15, "reason": "航太發動機獨佔優勢，3 年 CAGR 50.8% 且最大回撤僅 -25%"},
            {"symbol": "LMT", "weight": 10, "reason": "國防軍工低相關性對沖部位，技術評分 83 且 13F 7+/2-"},
        ],
    },
    {
        "id": "S06",
        "code": "MOMENTUM-BREAKOUT",
        "name": "方案 06｜右側強勢突破動能追蹤",
        "style": "純右側趨勢動能",
        "risk_level": "中度波動 (動能交易型)",
        "target_cagr": "25%–40%",
        "market_direction": "遵循『強者恆強』量化動能效應，只買已經獲得市場資金確認、站上均線且技術評分 ≥ 60 的領頭羊。",
        "logic": (
            "本方案完全順應 Stock Pulse 即時技術訊號引擎，剔除所有仍在均線下築底的弱勢股，"
            "僅挑選技術評分 ≥ 63 分（偏多至強力偏多）、RSI 位於健康強勢區（53–62）、"
            "且處於突破 R1 或逼近 R1 壓力位的跨產業強勢股（GE 77 分、LMT 83 分、LLY 69 分、PLTR/CRWD/META 63 分）。"
        ),
        "strengths": [
            "3 年回測夏普比率高達 1.81（10 套方案最高！），近 1 年報酬達 +38.6%，最大回撤僅 -22.0%。",
            "避免『接刀子』耗費時間成本，資金全數配置在有實質買盤推升的強勢趨勢上。",
            "選股天然跨足航太、國防、醫療、資安、AI 軟體與數位廣告，分散效果出眾。",
        ],
        "weaknesses": [
            "若市場發生突發性『風格反轉』（資金從強勢股獲利了結轉進超跌股），動能策略短期容易同時回吐。",
            "必須嚴格執行 2 週檢討與動態換股，一旦個股跌破 50 日均線或技術評分掉到 40 以下必須果斷汰換。",
            "交易換手率在 10 套方案中相對較高。",
        ],
        "rebalance_rule": "嚴格每 2 週依據 Stock Pulse 技術評分換股：評分 < 45 且跌破 SMA50 者汰除，補入評分 ≥ 65 新突破股。",
        "holdings": [
            {"symbol": "GE", "weight": 20, "reason": "技術評分 77（強力偏多），50 日均線強勢多頭排列"},
            {"symbol": "LLY", "weight": 20, "reason": "技術評分 69（偏多）逼近 R1，13F 機構 7+/2- 同步支持"},
            {"symbol": "LMT", "weight": 15, "reason": "技術評分 83 全場最高之一，防禦性順勢領漲"},
            {"symbol": "PLTR", "weight": 15, "reason": "技術評分 63 突破 R1 壓力位，AI 企業應用趨勢最強代表"},
            {"symbol": "CRWD", "weight": 15, "reason": "技術評分 63 突破 R1，近 1 年 +103.8% 且 13F 10+/0-"},
            {"symbol": "META", "weight": 15, "reason": "技術評分 63 突破 R1，預估 PE 僅 18.7x 兼具估值保護"},
        ],
    },
    {
        "id": "S07",
        "code": "GARP-ALPHA",
        "name": "方案 07｜GARP 合理估值成長精選",
        "style": "合理價格買成長",
        "risk_level": "中度波動 (均衡成長型)",
        "target_cagr": "20%–30%",
        "market_direction": "看好獲利持續雙位數成長、但估值已消化完畢（Forward P/E 11x–24x）的大型龍頭穩步重估。",
        "logic": (
            "當大盤處於高檔震盪時，高本益比泡沫股容易遭遇雙殺，而高成長低估值的 GARP 標的進可攻退可守。"
            "本方案嚴格限制預估本益比落於 10x–24x 之間，且華爾街分析師平均目標價尚有 +25%～+74% 上行空間，"
            "涵蓋 GOOGL (18.7x)、META (18.7x)、TSM (14.5x)、AVGO (15.9x)、GS (10.7x)、AMZN (23.8x)。"
        ),
        "strengths": [
            "估值極具紀律，全組合加權預估本益比低於大盤 SPY，卻擁有接近 39% 的歷史 3 年年化成長動能。",
            "全數為市值數千億至數兆美元的超大型流動性龍頭，財務體質與自由現金流極為充沛。",
            "兼具投行併購回溫紅利（GS）與 AI 雲端/廣告/晶片變現能力（GOOGL、META、AMZN、TSM、AVGO）。",
        ],
        "weaknesses": [
            "近 1 年橫盤整理期間報酬偏平（+0.9%），需要耐心等待市場重新定價（Re-rating）。",
            "部分大型科技股正面臨反壟斷監管與巨額 AI 資本支出折舊壓力的市場質疑。",
            "內部人賣股紀錄在 META/AMZN 較頻繁（多為高管既定計畫），需搭配 13F 機構持股確認支撐。",
        ],
        "rebalance_rule": "每 2 週檢視預估本益比與分析師盈餘預期 (EPS Revision) 變化，若 EPS 下修則減碼。",
        "holdings": [
            {"symbol": "GOOGL", "weight": 20, "reason": "預估 PE 18.7x、目標價空間 +37.8%，AI 雲端變現加速"},
            {"symbol": "META", "weight": 20, "reason": "預估 PE 18.7x、目標價空間 +27.1%，13F 機構 7+/2-"},
            {"symbol": "TSM", "weight": 20, "reason": "預估 PE 14.5x、目標價空間 +73.6%，Form 4 內部人買進"},
            {"symbol": "AVGO", "weight": 15, "reason": "預估 PE 15.9x、目標價空間 +68.3%，現金流極強"},
            {"symbol": "GS", "weight": 15, "reason": "預估 PE 僅 10.7x，受益 IPO 與併購投行週期復甦"},
            {"symbol": "AMZN", "weight": 10, "reason": "AWS 雲端與零售利潤率創高，預估 PE 23.8x 歷史偏低區間"},
        ],
    },
    {
        "id": "S08",
        "code": "CONTRARIAN-DIP",
        "name": "方案 08｜高折價超跌反彈逆向佈局",
        "style": "左側均值回歸",
        "risk_level": "高波動 (逆向佈局型)",
        "target_cagr": "24%–38%",
        "market_direction": "賭市場對 AI 硬體與串流媒體修正過度，預期未來幾季超跌龍頭將出現劇烈的估值修復反彈。",
        "logic": (
            "所有標的過去 1 年皆經歷了 -7% 至 -39% 的深幅回調（例如 NVDA -30%、AVGO -23%、CEG -33%、VST -22%、NFLX -39%），"
            "但分析師一致目標價卻仍有 +41%～+86% 上行空間，且 13F 機構趁低點多數加碼（VRT 8+/2-、CEG 7+/2-、VST 6+/2-、AVGO 6+/3-）。"
            "適合採取『左側分批低接、等待 RSI 黃金交叉與 MACD 翻正』的逆向超額報酬策略。"
        ),
        "strengths": [
            "進場點位避開追高風險，多數標的 RSI 已回落至 30–43 低檔區，具備極高盈虧比（賠率優勢）。",
            "3 年長期產業成長率仍高達 48%（歷史 CAGR），一旦反轉向上彈力驚人。",
            "13F 大機構已在回調期間逢低吸納，顯示長線基本面並未毀壞。",
        ],
        "weaknesses": [
            "近 1 年帳面回測呈現負報酬（-18.9%），屬於典型『左側挨打後等反彈』策略，非常考驗心理承受度。",
            "最大回撤可達 -44%，若基本面真的發生結構性轉壞，存在『價值陷阱／越跌越深』風險。",
            "切忌一次滿倉，建議等 Stock Pulse 出現 MACD 黃金交叉或站上 SMA20 後再加碼。",
        ],
        "rebalance_rule": "嚴格監控每 2 週 RSI 與 MACD 是否完成底部翻多；若 6 週內持續破底且 13F 轉減碼則停損換股。",
        "holdings": [
            {"symbol": "NVDA", "weight": 20, "reason": "RSI 31.4 接近超賣區，預估 PE 7.8x、目標價空間 +82.2%"},
            {"symbol": "AVGO", "weight": 20, "reason": "近 1 年回檔 -23.4%，13F 機構 6+/3- 逢低加碼"},
            {"symbol": "VRT", "weight": 20, "reason": "回測 S1 支撐、目標價空間 +86%，13F 機構 8+/2-"},
            {"symbol": "CEG", "weight": 15, "reason": "近 1 年回調 -33%，13F 7+/2- 佈局核電折價買點"},
            {"symbol": "VST", "weight": 15, "reason": "預估 PE 13.2x、目標價空間 +52%，13F 6+/2-"},
            {"symbol": "NFLX", "weight": 10, "reason": "近 1 年回檔 -39%，預估 PE 15.7x、目標價空間 +43.2%"},
        ],
    },
    {
        "id": "S09",
        "code": "REAL-ECONOMY",
        "name": "方案 09｜非科技實業、醫療與金融 Alpha",
        "style": "去科技化週期輪動",
        "risk_level": "中低波動 (抗科技泡沫配置)",
        "target_cagr": "20%–28%",
        "market_direction": "看多美國製造業回流、電網升級、金融併購週期與生技醫療創新，對沖科技權值股集中風險。",
        "logic": (
            "當投資人手中已持有大量科技股或大盤 ETF（SPY/QQQ 科技權重極高）時，這套『零純科技股』方案能提供最強的分散效果。"
            "組合囊括全球減肥藥龍頭 LLY、航太電氣 GE、投行與商業銀行雙雄 GS/JPM、國防 LMT 與電氣化基建 ETN（Form 4 5 買 0 賣），"
            "歷史 3 年年化報酬達 33.4%、近 1 年 +19.5%，最大回撤僅 -18.3%。"
        ),
        "strengths": [
            "完全不依賴半導體與軟體估值，與 QQQ 相關性明顯降低，具備極佳避險與輪動價值。",
            "最大回撤僅 -18.3%（優於大盤 SPY），夏普比率 1.37，兼具低波動與 30%+ 歷史 CAGR。",
            "金融股（GS 10.7x、JPM 12.1x）與工業股（ETN 19.5x）估值扎實、現金回饋穩定。",
        ],
        "weaknesses": [
            "若市場全面進入『純 AI 科技瘋牛』行情，本方案可能因缺少晶片／軟體股而跑輸納斯達克指數。",
            "對美國宏觀經濟軟著陸與降息／殖利率曲線正常化假設有高度依賴（若硬著陸，銀行與工業股將承壓）。",
            "單一醫療股 LLY 權重 25%，需關注其臨床試驗與競爭對手減肥藥新聞。",
        ],
        "rebalance_rule": "每 2 週觀察美國製造業 PMI、美債殖利率利差（10Y-2Y）與醫療板塊資金輪動。",
        "holdings": [
            {"symbol": "LLY", "weight": 25, "reason": "醫療創新核心引擎，13F 7+/2-，技術評分 69 偏多"},
            {"symbol": "GE", "weight": 20, "reason": "航太工業王牌，技術評分 77、3 年 CAGR 50.8%"},
            {"symbol": "GS", "weight": 15, "reason": "預估 PE 10.7x，直接受惠資本市場與併購交易回暖"},
            {"symbol": "JPM", "weight": 15, "reason": "金融業定海神針，預估 PE 12.1x、最大回撤僅 -24.9%"},
            {"symbol": "LMT", "weight": 15, "reason": "技術評分 83 強力偏多，地緣政治與國防預算保護傘"},
            {"symbol": "ETN", "weight": 10, "reason": "Form 4 內部人 5 買 0 賣，工業自動化與電力基建受益者"},
        ],
    },
    {
        "id": "S10",
        "code": "FLAGSHIP-6FACTOR",
        "name": "方案 10｜六維度多因子旗艦總冠軍",
        "style": "全天候平衡旗艦",
        "risk_level": "中高波動 (旗艦主推型)",
        "target_cagr": "25%–38%",
        "market_direction": "均衡佈局『AI 軟體變現 + 先進半導體 + 電力散熱基建 + 醫療護城河 + 通訊現金牛』，應對多變市況。",
        "logic": (
            "這是 Stock Pulse 六維度評分系統（技術動能、3 年成長與 Sharpe、預估估值與上行空間、新聞情緒、SEC 13F 機構、Form 4 內部人）的集大成旗艦配置。"
            "我們刻意限制單一產業不超過 2 檔，最終選出：AI 軟體 PLTR、AI 網通 ANET、Form 4 買進半導體 TSM、醫療護城河 LLY、AI 散熱基建 VRT 與低估值廣告現金牛 META。"
            "3 年年化報酬高達 63.6%、近 1 年 +27.0%、夏普比率 1.54！"
        ),
        "strengths": [
            "同時在 3 年長線（+63.6% CAGR）與近 1 年震盪市（+27.0%）都大幅跑贏 SPY（+16.2% / +5.6%）與 QQQ。",
            "兼顧進攻（PLTR、ANET、VRT）與防禦／低估值（LLY、TSM 14.5x、META 18.7x），結構最完整。",
            "全部 6 檔標的在 SEC 13F 前十大機構皆呈現『加碼家數 > 減碼家數』，籌碼共識極高。",
        ],
        "weaknesses": [
            "歷史最大回撤仍達 -34.2%，在市場系統性恐慌下仍會面臨約三成左右的淨值回調。",
            "PLTR 估值倍數（72x）較高，若財報季成長率稍遜預期容易引發單日劇烈波動。",
            "與其他方案一樣高度依賴每 2 週的動態風控檢討，不可買後完全不管。",
        ],
        "rebalance_rule": "作為雙週檢討的基準旗艦組合：若欲更穩健，可配置 75% 本組合 + 25% S05（或短債/現金）把最大回撤壓在 -25% 內。",
        "holdings": [
            {"symbol": "TSM", "weight": 20, "reason": "Form 4 內部人買進 + 預估 PE 14.5x + 目標價空間 +73.6%"},
            {"symbol": "LLY", "weight": 20, "reason": "跨產業醫療防禦引擎，技術面偏多且 13F 7+/2-"},
            {"symbol": "PLTR", "weight": 15, "reason": "AI 軟體龍頭，突破 R1 且 13F 7+/1- + Form 4 買進"},
            {"symbol": "ANET", "weight": 15, "reason": "AI 資料中心高速交換器龍頭，近 1 年仍大漲 +51%"},
            {"symbol": "VRT", "weight": 15, "reason": "AI 散熱電力核心，13F 8+/2- 且目標價上行空間 +86%"},
            {"symbol": "META", "weight": 15, "reason": "預估 PE 18.7x、突破 R1 且 13F 7+/2-"},
        ],
    },
]

_BACKTEST_CACHE: dict[str, Any] = {}
_PRICE_CACHE: dict[str, tuple[float, float]] = {}  # symbol -> (ts, price)
_PRICE_TTL = 120.0


def _calc_series_metrics(close: pd.Series) -> dict[str, float]:
    c = close.dropna().astype(float)
    rets = c.pct_change().dropna()
    years = max(0.25, (c.index[-1] - c.index[0]).days / 365.25)
    cagr_3y = ((c.iloc[-1] / c.iloc[0]) ** (1.0 / years) - 1.0) * 100.0
    ret_1y = ((c.iloc[-1] / c.iloc[-252]) - 1.0) * 100.0 if len(c) >= 252 else 0.0
    ret_2w = ((c.iloc[-1] / c.iloc[-11]) - 1.0) * 100.0 if len(c) >= 11 else 0.0
    vol = float(rets.std() * math.sqrt(252) * 100.0)
    ann_ret = float(rets.mean() * 252 * 100.0)
    sharpe = (ann_ret - 4.0) / vol if vol > 0 else 0.0
    max_dd = float(((c / c.cummax()) - 1.0).min() * 100.0)
    return {
        "cagr_3y": round(float(cagr_3y), 2),
        "ret_1y": round(float(ret_1y), 2),
        "ret_2w": round(float(ret_2w), 2),
        "vol": round(vol, 2),
        "sharpe": round(sharpe, 2),
        "max_dd": round(max_dd, 2),
    }


def compute_backtests_and_prices() -> tuple[dict[str, dict[str, Any]], dict[str, float]]:
    """Compute 3Y/1Y/2W backtests for all 10 strategies + SPY/QQQ and get latest closes."""
    global _BACKTEST_CACHE
    now = time.time()
    if _BACKTEST_CACHE and (now - _BACKTEST_CACHE.get("_ts", 0)) < 1800.0:
        return _BACKTEST_CACHE["metrics"], _BACKTEST_CACHE["latest_prices"]

    all_syms = sorted(
        {h["symbol"] for s in STRATEGY_DEFINITIONS for h in s["holdings"]} | {"SPY", "QQQ"}
    )
    series: dict[str, pd.Series] = {}
    latest_prices: dict[str, float] = {}

    def _fetch(sym: str) -> tuple[str, pd.Series | None, float | None]:
        meta, df = _fetch_yahoo_chart_raw(sym, range_str="3y", interval="1d")
        if df is not None and not df.empty:
            p = float(meta.get("regularMarketPrice") or df["Close"].iloc[-1]) if meta else float(df["Close"].iloc[-1])
            return sym, df["Close"], p
        return sym, None, None

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_fetch, sym) for sym in all_syms]
        for f in as_completed(futs):
            sym, close_s, p = f.result()
            if close_s is not None:
                series[sym] = close_s
            if p is not None:
                latest_prices[sym] = round(p, 2)
                _PRICE_CACHE[sym] = (now, round(p, 2))

    df_all = pd.DataFrame(series).dropna()
    rets_all = df_all.pct_change().dropna()

    metrics: dict[str, dict[str, Any]] = {}
    if "SPY" in df_all:
        metrics["SPY"] = _calc_series_metrics(df_all["SPY"])
    if "QQQ" in df_all:
        metrics["QQQ"] = _calc_series_metrics(df_all["QQQ"])

    for s in STRATEGY_DEFINITIONS:
        available = [(h["symbol"], h["weight"]) for h in s["holdings"] if h["symbol"] in rets_all]
        total_w = sum(w for _, w in available) or 100.0
        w_ret = sum(rets_all[sym] * (w / total_w) for sym, w in available)
        curve = (1.0 + w_ret).cumprod() * 100.0
        metrics[s["id"]] = _calc_series_metrics(curve)

    _BACKTEST_CACHE = {"_ts": now, "metrics": metrics, "latest_prices": latest_prices}
    return metrics, latest_prices


def _get_live_prices(engine_stocks: dict[str, dict[str, Any]], fallback_prices: dict[str, float]) -> dict[str, float]:
    """Merge live MarketEngine prices with cached prices for strategy-only symbols."""
    prices = dict(fallback_prices)
    for sym, snap in engine_stocks.items():
        if snap.get("price") is not None:
            prices[sym] = float(snap["price"])
    return prices


def _load_review_ledger() -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if REVIEWS_FILE.exists():
        try:
            return json.loads(REVIEWS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"baseline": None, "reviews": []}


def _save_review_ledger(ledger: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REVIEWS_FILE.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")


def _ensure_baseline(ledger: dict[str, Any], prices: dict[str, float]) -> dict[str, Any]:
    if not ledger.get("baseline") and prices:
        now_dt = datetime.now(timezone.utc)
        next_review = (now_dt + timedelta(days=14)).strftime("%Y-%m-%d")
        ledger["baseline"] = {
            "created_at": now_dt.isoformat(),
            "date_label": now_dt.strftime("%Y-%m-%d"),
            "next_review_date": next_review,
            "prices": prices,
        }
        _save_review_ledger(ledger)
    return ledger


def _compute_live_portfolio_return(
    holdings: list[dict[str, Any]], base_prices: dict[str, float], live_prices: dict[str, float]
) -> float | None:
    total_w = 0.0
    weighted_ret = 0.0
    for h in holdings:
        sym = h["symbol"]
        w = h["weight"]
        bp = base_prices.get(sym)
        lp = live_prices.get(sym)
        if bp and lp and bp > 0:
            weighted_ret += ((lp - bp) / bp) * 100.0 * w
            total_w += w
    if total_w <= 0:
        return None
    return round(weighted_ret / total_w, 2)


def get_strategies_payload(engine_stocks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Assemble full 10-strategy overview, live tracking, backtests, and bi-weekly reviews."""
    bt_metrics, fallback_prices = compute_backtests_and_prices()
    live_prices = _get_live_prices(engine_stocks, fallback_prices)

    ledger = _ensure_baseline(_load_review_ledger(), live_prices)
    baseline = ledger.get("baseline") or {}
    base_prices = baseline.get("prices") or live_prices

    spy_live_ret = None
    if base_prices.get("SPY") and live_prices.get("SPY"):
        spy_live_ret = round(
            (live_prices["SPY"] - base_prices["SPY"]) / base_prices["SPY"] * 100.0, 2
        )
    qqq_live_ret = None
    if base_prices.get("QQQ") and live_prices.get("QQQ"):
        qqq_live_ret = round(
            (live_prices["QQQ"] - base_prices["QQQ"]) / base_prices["QQQ"] * 100.0, 2
        )

    strategies_out = []
    for s in STRATEGY_DEFINITIONS:
        sid = s["id"]
        bt = bt_metrics.get(sid, {})
        live_ret = _compute_live_portfolio_return(s["holdings"], base_prices, live_prices)
        alpha_vs_spy = (
            round(live_ret - spy_live_ret, 2)
            if (live_ret is not None and spy_live_ret is not None)
            else None
        )

        # Daily live change from engine_stocks where available
        day_chg_sum = 0.0
        day_w_sum = 0.0
        enriched_holdings = []
        for h in s["holdings"]:
            sym = h["symbol"]
            snap = engine_stocks.get(sym) or {}
            sm = get_cached_smart_money(sym) or {}
            lp = live_prices.get(sym)
            bp = base_prices.get(sym)
            since_base = round(((lp - bp) / bp) * 100.0, 2) if (lp and bp and bp > 0) else None
            chg_pct = snap.get("change_pct")
            if chg_pct is not None:
                day_chg_sum += float(chg_pct) * h["weight"]
                day_w_sum += h["weight"]

            tech = snap.get("technical") or {}
            f4_sum = (sm.get("form4") or {}).get("summary") or {}
            h13_sum = (sm.get("holdings_13f") or {}).get("summary") or {}

            enriched_holdings.append(
                {
                    **h,
                    "base_price": bp,
                    "live_price": lp,
                    "day_change_pct": chg_pct,
                    "since_baseline_pct": since_base,
                    "tech_signal": tech.get("signal"),
                    "tech_score": tech.get("score"),
                    "form4_signal": f4_sum.get("signal"),
                    "inst_signal": h13_sum.get("signal"),
                }
            )

        day_return = round(day_chg_sum / day_w_sum, 2) if day_w_sum > 0 else None

        strategies_out.append(
            {
                **s,
                "holdings": enriched_holdings,
                "backtest": bt,
                "live": {
                    "since_baseline_pct": live_ret,
                    "alpha_vs_spy_pct": alpha_vs_spy,
                    "day_change_pct": day_return,
                    "beats_20_cagr_3y": (bt.get("cagr_3y") or 0) >= 20.0,
                },
            }
        )

    # Calculate days until next bi-weekly review
    days_until_review = 14
    if baseline.get("created_at"):
        try:
            created = datetime.fromisoformat(baseline["created_at"])
            last_rev_dt = (
                datetime.fromisoformat(ledger["reviews"][0]["created_at"])
                if ledger.get("reviews")
                else created
            )
            elapsed_days = (datetime.now(timezone.utc) - last_rev_dt).days
            days_until_review = max(0, 14 - elapsed_days)
        except Exception:
            pass

    return {
        "market_regime": {
            "as_of": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "headline": "高波動分化市：AI 硬體回調去泡沫，電力基建、資安與醫療防禦接棒領漲",
            "summary": (
                "目前市場呈現顯著的『風格分化』：過去漲多的半導體／核電權值股（NVDA、AVGO、CEG）近一年出現 -20% 至 -33% 修正，"
                "預估本益比已回落至具吸引力的 8x–18x，13F 機構也開始逢低吸納；同時資金轉向高確定性的 AI 軟體（PLTR）、資安（CRWD）、"
                "醫療減肥藥（LLY）與國防航太（GE、LMT）。在此環境下，同時保有『右側強勢股 + 折價聰明錢加碼股 + 低波動護城河』是挑戰年化 20% 的關鍵。"
            ),
            "spy_benchmark": bt_metrics.get("SPY", {}),
            "qqq_benchmark": bt_metrics.get("QQQ", {}),
            "spy_live_pct": spy_live_ret,
            "qqq_live_pct": qqq_live_ret,
        },
        "biweekly_cycle": {
            "baseline_date": baseline.get("date_label"),
            "next_review_date": baseline.get("next_review_date"),
            "days_remaining": days_until_review,
            "review_count": len(ledger.get("reviews", [])),
        },
        "strategies": strategies_out,
        "reviews": ledger.get("reviews", []),
    }


def record_biweekly_review(
    engine_stocks: dict[str, dict[str, Any]], user_note: str = ""
) -> dict[str, Any]:
    """Snapshot current 10-strategy performance vs SPY/QQQ and generate auto pros/cons critique."""
    payload = get_strategies_payload(engine_stocks)
    strategies = payload["strategies"]
    spy_ret = payload["market_regime"].get("spy_live_pct") or 0.0
    qqq_ret = payload["market_regime"].get("qqq_live_pct") or 0.0

    ranked = sorted(
        strategies,
        key=lambda x: (
            x["live"]["since_baseline_pct"]
            if x["live"]["since_baseline_pct"] is not None
            else -999
        ),
        reverse=True,
    )

    leader = ranked[0] if ranked else None
    laggard = ranked[-1] if ranked else None

    pros_list = []
    cons_list = []
    for s in ranked:
        ret = s["live"]["since_baseline_pct"]
        if ret is None:
            continue
        if ret > spy_ret:
            pros_list.append(f"{s['id']} ({s['style']}) 領先大盤 {ret - spy_ret:+.2f}%")
        else:
            cons_list.append(f"{s['id']} ({s['style']}) 落後大盤 {ret - spy_ret:+.2f}%")

    now_dt = datetime.now(timezone.utc)
    ledger = _load_review_ledger()
    review_entry = {
        "review_number": len(ledger.get("reviews", [])) + 1,
        "created_at": now_dt.isoformat(),
        "date_label": now_dt.strftime("%Y-%m-%d %H:%M UTC"),
        "spy_pct": spy_ret,
        "qqq_pct": qqq_ret,
        "leader": {
            "id": leader["id"],
            "name": leader["name"],
            "ret_pct": leader["live"]["since_baseline_pct"],
        }
        if leader
        else None,
        "laggard": {
            "id": laggard["id"],
            "name": laggard["name"],
            "ret_pct": laggard["live"]["since_baseline_pct"],
        }
        if laggard
        else None,
        "auto_pros": pros_list[:4] or ["剛完成基準建倉，正等待 2 週區間數據累積。"],
        "auto_cons": cons_list[:4] or ["目前無顯著落後方案。"],
        "user_note": user_note.strip(),
        "snapshots": [
            {
                "id": s["id"],
                "name": s["name"],
                "ret_pct": s["live"]["since_baseline_pct"],
                "alpha_vs_spy": s["live"]["alpha_vs_spy_pct"],
            }
            for s in ranked
        ],
    }

    ledger.setdefault("reviews", []).insert(0, review_entry)
    if ledger.get("baseline"):
        ledger["baseline"]["next_review_date"] = (now_dt + timedelta(days=14)).strftime("%Y-%m-%d")
    _save_review_ledger(ledger)
    return review_entry
