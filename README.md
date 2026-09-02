# 🏛️ Futu 自動投資系統 — 機構級量化交易機器人

> 24/7 美股 + 港股雙市場自動交易 | 多策略引擎 | 三層防禦風控 | 自我優化

[![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Status](https://img.shields.io/badge/Status-Paper%20Trading-yellow.svg)]()

---

## ⚠️ 風險聲明

**本系統僅供研究與學習用途。** 量化交易涉及重大財務風險，過去表現不代表未來收益。
請務必先以模擬帳戶運行至少 3 個月，確認策略穩定後再考慮小額真金測試。
作者不對任何投資損失負責。

---

## 📖 項目簡介

本系統是一個基於 **富途 OpenD API** 的全自動股票投資機器人，支援美股同港股 24/7 不間斷交易。

系統採用**三層金字塔式決策架構**：

```
              ▲
             / \      第三層：精確入場（12+ 技術指標 × 3 策略）
            /   \     Momentum / Contrarian / Breakout
           /─────\
          /       \   第二層：事件防雷（財報黑窗 + 流動性 + Spread 過濾）
         /         \
        /───────────\ 第一層：大市環境（牛熊判斷 + 波動率 + 倉位縮放）
```

### 核心特色

| 功能 | 說明 |
|------|------|
| 🌍 **雙市場 24/7** | 美股（晚間）+ 港股（日間）自動切換，全日無休 |
| 🧠 **三策略引擎** | 順勢追漲（Momentum）、逆勢抄底（Contrarian）、放量突破（Breakout） |
| 🛡️ **三層風控** | 大市環境濾網 → 財報/事件避雷 → 技術指標入場 |
| 💸 **真實成本模擬** | 印花稅、佣金、平台費、滑點全部計入，避免「贏價位輸手續費」 |
| 📊 **板塊分散** | 同行業最多 2 隻，防止同板塊一齊暴跌 |
| 🔴 **多層熔斷** | 個股連蝕 3 次停、策略連蝕 5 次停、日蝕 3% 停、月蝕 8% 全面停 |
| 🧪 **回測 + 壓力測試** | Walk-Forward 驗證 + Monte Carlo 1,000 次模擬最壞情況 |
| 🔄 **自我優化** | 休市期間自動回測並微調參數（安全範圍內） |
| 📱 **Telegram 告警** | 成交、止蝕、熔斷即時推送到手機 |
| 📈 **績效追蹤** | 真實 Sharpe Ratio、勝率、最大回撤、連續虧損次數 |

---

## 🏗️ 系統架構

```
auto_investor.py            ← 主入口 + 24/7 交易循環
├── futu_market_data.py     ← 富途行情數據（K線、快照、Bid/Ask）
├── futu_trader.py          ← 訂單執行（狀態機 + 重試 + 對賬）
├── dual_market_scheduler.py← 美港股時段判斷 + 假期日曆
├── advanced_strategy.py    ← 12+ 指標 × 3 策略 + 流動性過濾
├── cost_engine.py          ← 統一交易成本計算（回測/實盤共用）
├── risk_manager.py         ← 板塊限制 + 多層熔斷 + 倉位計算
├── event_guard.py          ← 財報黑窗 + 事件避雷
├── market_regime.py        ← 大市牛熊判斷 + 倉位縮放
├── monte_carlo.py          ← 蒙特卡羅壓力測試
├── backtest_engine.py      ← 歷史回測 + Walk-Forward 驗證
├── strategy_optimizer.py   ← 自動參數優化
├── performance_tracker.py  ← 績效統計（Sharpe / DD / 勝率）
├── alert_manager.py        ← Telegram 即時告警
├── config.py               ← 所有參數設定
└── utils.py                ← 日誌、格式化、交易日誌
```

---

## 🚀 快速開始

詳細安裝步驟請參閱 [INSTALLATION.md](INSTALLATION.md)。

```bash
# 安裝依賴
uv sync

# 確保 FutuOpenD 已啟動（端口 11111）

# 運行
uv run python auto_investor.py
```

---

## 📋 使用模式

啟動後會顯示主選單：

```
1. 🤖 啟動 24/7 自動交易（美股 + 港股）
2. 💼 查看持倉組合
3. 🔍 分析單隻股票
4. 🧪 歷史回測 + Walk-Forward 驗證
5. 📈 績效報告
6. 🎲 蒙特卡羅壓力測試
7. 🧠 手動優化參數
0. 🚪 退出
```

### 模式 1：24/7 自動交易

系統會自動：
1. 判斷當前活躍市場（美股/港股）
2. 檢查大市環境（牛市/熊市/震盪）
3. 過濾財報黑窗期股票
4. 掃描所有股票，運行三策略分析
5. 通過風控檢查後自動下單
6. 持續監控持倉，觸發止盈/止蝕/追蹤止盈
7. 休市期間自動回測優化參數

### 模式 4：歷史回測

- 下載過去 1 年真實 K 線數據
- 模擬交易（含手續費 + 滑點）
- 計算 Sharpe Ratio、最大回撤、勝率
- Walk-Forward 驗證防止過擬合

### 模式 6：壓力測試

- 1,000 次蒙特卡羅模擬
- 計算最壞情況回撤
- 評估爆倉概率

---

## ⚙️ 關鍵配置

編輯 `config.py` 調整參數：

```python
# 模擬/真金模式
USE_SIMULATE = True          # ⚠️ 初期務必保持 True

# 風險參數（保守建議）
KELLY_FRACTION = 0.06        # 每筆風險比例
MAX_POSITION_PCT = 0.06      # 單隻最多 6% 資金
MAX_DAILY_LOSS_PCT = 0.03    # 日蝕 3% 停止
MAX_MONTHLY_DRAWDOWN_PCT = 0.08  # 月蝕 8% 全面停

# Telegram 告警（可選）
TELEGRAM_BOT_TOKEN = ""
TELEGRAM_CHAT_ID = ""
TELEGRAM_ENABLED = False
```

---

## 📁 自動生成的檔案

| 檔案 | 說明 |
|------|------|
| `trading.log` | 完整交易日誌 |
| `trade_log.json` | 成交記錄 |
| `performance_log.json` | 績效數據 |
| `param_history.json` | 參數優化歷史 |
| `alert_log.json` | 告警記錄 |

---

## 📜 授權

MIT License — 自由使用、修改、分發，風險自負。

---

> **記住：量化交易唔等於穩賺。最重要嘅永遠係止損同資金管理。** 💰