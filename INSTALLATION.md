# 🔧 安裝指南

本文檔詳細說明如何安裝並配置 Futu 自動投資系統。

---

## 📋 系統要求

| 項目 | 最低要求 | 建議 |
|------|---------|------|
| **作業系統** | macOS 12+、Ubuntu 20.04+、Windows 10+ | macOS 或 Linux |
| **Python** | 3.11 | 3.11 或 3.12 |
| **記憶體** | 4GB | 8GB（60 隻股票同時掃描） |
| **硬碟** | 500MB | 1GB（含歷史數據緩存） |
| **網絡** | 穩定寬頻 | 有線連接（減少 API 延遲） |
| **FutuOpenD** | 最新版 | 持續運行 |
| **富途帳戶** | 模擬盤（免費） | 真實帳戶（進階） |

---

## 🚀 快速安裝（3 分鐘）

```bash
# 1. 安裝 uv（Python 套件管理器）
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. 進入項目目錄
cd Futu-Auto-Investor

# 3. 安裝所有依賴
uv sync

# 4. 運行
uv run python auto_investor.py
```

---

## 📝 詳細安裝步驟

### 第一步：安裝 uv

uv 是一個極速 Python 套件管理器，替代 pip + venv。

**macOS / Linux：**
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh

# 重新載入 shell
source ~/.bashrc   # 或 source ~/.zshrc
```

**Windows（PowerShell）：**
```powershell
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
```

**驗證安裝：**
```bash
uv --version
# 應顯示類似：uv 0.6.x
```

### 第二步：獲取項目代碼

```bash
# 方式一：Git 克隆
git clone <your-repo-url>
cd Futu-Auto-Investor

# 方式二：直接下載 ZIP 並解壓
# 然後進入解壓後的資料夾
cd Futu-Auto-Investor
```

### 第三步：安裝 Python 依賴

```bash
# uv 會自動讀取 pyproject.toml + uv.lock，建立虛擬環境並安裝所有套件
uv sync
```

安裝完成後，項目目錄下會出現 `.venv` 資料夾。

**主要依賴包括：**
- `futu-api` — 富途 OpenD 交易 API
- `pandas` — 數據處理
- `numpy` — 數值計算
- `pytz` — 時區處理
- `requests` — Telegram 告警（可選）
- `yfinance` — 財報日曆數據（可選）

### 第四步：安裝並啟動 FutuOpenD

FutuOpenD 是富途提供的本地 API 網關，負責連接富途伺服器。

1. **下載 FutuOpenD**
   - 官方地址：https://openapi.futunn.com/futu-api-doc/opend/opend-cmd.html
   - 選擇對應作業系統的版本

2. **啟動 FutuOpenD**
   - 雙擊運行（Windows/macOS）
   - 或命令行啟動：
     ```bash
     ./FutuOpenD
     ```

3. **確認設定**
   - 監聽地址：`127.0.0.1`
   - 監聽端口：`11111`
   - 交易環境：模擬盤（初期測試）

4. **驗證連接**
   ```bash
   # macOS / Linux
   lsof -i :11111

   # Windows
   netstat -an | findstr 11111
   ```
   應看到 `LISTEN` 狀態。

### 第五步：配置系統參數

編輯 `config.py`，根據你的需求調整：

```python
# ==========================================
# 基本設定
# ==========================================
OPEND_HOST = "127.0.0.1"     # FutuOpenD 地址（通常無需修改）
OPEND_PORT = 11111           # FutuOpenD 端口
USE_SIMULATE = True          # ⚠️ 初期務必保持 True（模擬盤）

# ==========================================
# 股票池（可自訂）
# ==========================================
US_WATCHLIST = [
    "US.AAPL", "US.MSFT", "US.NVDA", ...
]
HK_WATCHLIST = [
    "HK.00700", "HK.09988", "HK.03690", ...
]

# ==========================================
# 風險參數（保守建議）
# ==========================================
KELLY_FRACTION = 0.06        # 每筆風險比例
MAX_POSITION_PCT = 0.06      # 單隻最多 6% 資金
MAX_TOTAL_EXPOSURE = 0.70    # 總倉位最多 70%
MAX_DAILY_LOSS_PCT = 0.03    # 日蝕 3% 停止交易
MAX_MONTHLY_DRAWDOWN_PCT = 0.08  # 月蝕 8% 全面停止
```

### 第六步：運行系統

```bash
uv run python auto_investor.py
```

首次運行建議先選擇 **模式 4（回測）** 驗證策略，再選擇 **模式 1（自動交易）**。

---

## 📱 可選：Telegram 告警設定

1. 在 Telegram 搜尋 `@BotFather`
2. 發送 `/newbot`，按提示建立機器人
3. 複製 Bot Token
4. 向你的 Bot 發送任意一條訊息
5. 在瀏覽器訪問：
   ```
   https://api.telegram.org/bot<你的TOKEN>/getUpdates
   ```
6. 在返回的 JSON 中找到 `chat.id`
7. 填入 `config.py`：
   ```python
   TELEGRAM_BOT_TOKEN = "7123456789:AAH..."
   TELEGRAM_CHAT_ID = "123456789"
   TELEGRAM_ENABLED = True
   ```

---

## ⚠️ 從模擬盤切換到真金

> **必須滿足以下所有條件：**

- [ ] 模擬盤連續運行 ≥ 3 個月
- [ ] Sharpe Ratio ≥ 0.8
- [ ] 最大回撤 < 15%
- [ ] 勝率 ≥ 45%
- [ ] 連續虧損次數 ≤ 5
- [ ] 已理解所有風控機制

確認後修改 `config.py`：

```python
USE_SIMULATE = False  # ⚠️ 真金模式
```

**建議上線流程：**
1. 10% 資金真金測試 2 個月
2. 確認穩定後放大至 30%
3. 再確認後放大至目標倉位

---

## 🔧 常見問題

### Q1: 連接 FutuOpenD 失敗

```
❌ FutuOpenD not running at 127.0.0.1:11111
```

**解決方法：**
- 確認 FutuOpenD 已啟動
- 確認端口為 `11111`
- 檢查防火牆是否阻擋本地連接
- 嘗試重啟 FutuOpenD

### Q2: 美股市場無法連接

```
❌ US connection failed
```

**解決方法：**
- 確認富途帳戶已開通美股權限（模擬盤預設已開通）
- 確認 FutuOpenD 的交易環境設定正確

### Q3: 所有股票顯示 UNTRADABLE

```
🚫 UNTRADABLE: No earnings data available
```

**解決方法：**
- 安裝 yfinance：`uv add yfinance`
- 如果仍然失敗，可能是網絡問題或 yfinance 被限制
- 可臨時關閉事件護衛：在 `config.py` 設定 `EVENT_GUARD_ENABLED = False`

### Q4: 回測速度很慢

**原因：** 60 隻股票 × 365 天數據需要大量 API 請求。

**解決方法：**
- 首次回測耐心等待（約 2-5 分鐘）
- 可減少 `BACKTEST_LOOKBACK_DAYS` 至 180
- 或減少回測股票數量

### Q5: uv 命令找不到

```
command not found: uv
```

**解決方法：**
```bash
# macOS / Linux
export PATH="$HOME/.local/bin:$PATH"
source ~/.bashrc

# 或直接用 pip 安裝
pip install uv
```

### Q6: 不用 uv，可以用 pip 嗎？

可以。手動安裝方式：

```bash
python3 -m venv .venv
source .venv/bin/activate    # macOS/Linux
# .venv\Scripts\activate     # Windows

pip install futu-api pandas numpy pytz requests yfinance
python auto_investor.py
```

---

## 📞 獲取幫助

- 富途 OpenAPI 文檔：https://openapi.futunn.com/futu-api-doc/
- FutuOpenD 下載：https://openapi.futunn.com/futu-api-doc/opend/opend-cmd.html
- 項目 Issues：在 GitHub 提交問題

---

> **安全提醒：永遠唔好用你輸唔起嘅錢做交易。** 🛡️