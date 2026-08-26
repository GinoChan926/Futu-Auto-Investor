```markdown
# 🐮 Futu Auto Investor — Professional 24/7 Quantitative Trading System

An institutional-grade, fully automated stock and options quantitative trading engine built on Python and the **Futu OpenAPI (Moomoo OpenD)** gateway. It features a 7-indicator multi-factor scoring model, adaptive risk management with ATR trailing stops, free options chain parsing via Yahoo Finance, and a timezone-aware 24/7 market scheduler.

---

## 📑 Table of Contents

- [Features](#-features)
- [Project Architecture](#-project-architecture)
- [Prerequisites](#-prerequisites)
- [Installation](#-installation)
- [Quick Start](#-quick-start)
- [Operation Modes](#-operation-modes)
- [Configuration Reference (`config.py`)](#-configuration-reference-configpy)
- [Strategy Engine (7-Factor Scoring)](#-strategy-engine-7-factor-scoring)
- [Risk Management Framework](#-risk-management-framework)
- [Running 24/7 in Production](#-running-247-in-production)
- [Troubleshooting](#-troubleshooting)
- [Disclaimer & License](#-disclaimer--license)

---

## ✨ Features

- **Institutional 7-Factor Model:** Aggregates EMA Triple-Cross, MACD Histogram, RSI, Bollinger Bands, ATR, ADX Trend Strength, and Volume profile into a unified 0–100 score.
- **Free Options Integration:** Bypasses proprietary exchange fees by utilizing an intelligent fallback to Yahoo Finance for option chains while executing trades through Futu OpenD.
- **Adaptive Risk Management:** Dynamic ATR-based stop-losses, high-watermark trailing stops (+8% trigger, 4% pullback), and fractional Kelly Criterion position sizing.
- **24/7 Session Awareness:** Automatically classifies market status (Pre-market, Regular, After-hours, Closed, Weekend, Holiday) and adjusts loop frequencies.
- **Failsafe Paper Trading:** Defaults to paper trading (`USE_SIMULATE = True`) backed by Futu's $1,000,000 virtual account.

---

## 📂 Project Architecture

```
Futu-Auto-Investor/
├── config.py              # Central configuration (Strategy, Risk, Watchlist, Modes)
├── main.py                # Main entry point (CLI Menu & Execution Engine)
├── market_data.py         # OpenD market data interface & connection check
├── trading.py             # Stock trade execution, position & order query
├── utils.py               # Safe data casting, formatted output, trade logging
├── pro_strategy.py        # 7-factor weighted scoring technical model
├── market_scheduler.py    # 24/7 timezone-aware market session scheduler
├── risk_manager.py        # Dynamic ATR stop-loss, trailing stop & Kelly sizing
├── options_data.py        # Free option chain scraper (Yahoo Finance)
├── options_trading.py     # Futu options order execution adapter
├── requirements.txt       # Python package dependencies
└── README.md              # Project documentation
```

---

## 📦 Prerequisites

1. **Python:** Version `3.9` to `3.12`
2. **Futu Brokerage Account:** Moomoo / Futu Securities account
3. **Futu OpenD Gateway:** Download from [Futu Open Platform](https://www.futunn.com/download/openAPI)

---

## 💻 Installation

### 1. Download and Start Futu OpenD

```bash
# macOS Example:
cd ~/Downloads
tar -xzf Futu_OpenD_*_Mac.tar.gz
mkdir -p ~/FutuOpenD
cp -r Futu_OpenD*/* ~/FutuOpenD/
cd ~/FutuOpenD

# Remove macOS Gatekeeper quarantine tag
xattr -rd com.apple.quarantine ~/FutuOpenD

# Make binary executable and run
chmod +x FutuOpenD
./FutuOpenD
```

*Ensure OpenD is running and logged in with your Futu/Moomoo account before starting the Python script.*

### 2. Set Up Virtual Environment & Dependencies

```bash
cd /path/to/Futu-Auto-Investor

# Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### `requirements.txt`
```text
futu-api>=6.0.0
yfinance>=0.2.30
pytz>=2023.3
pandas>=2.0.0
numpy>=1.24.0
```

---

## 🚀 Quick Start

```bash
# Activate virtual environment
source .venv/bin/activate

# Launch the system
python main.py
```

---

## 🎮 Operation Modes

When you execute `main.py`, you will see the interactive CLI menu:

| Mode | Name | Description | Loop Type | Trades? |
| :--- | :--- | :--- | :--- | :---: |
| **1** | `Auto Trading Loop` | Stock auto-trading loop using 7-factor scoring. | Continuous | ✅ |
| **2** | `Fetch Prices Only` | Real-time live quote monitor without trading. | Continuous | ❌ |
| **3** | `Show Portfolio` | Displays equity, cash, unrealized P/L, and open positions. | Single Query | ❌ |
| **4** | `One-time Analysis` | Runs technical diagnostic on all watchlist tickers. | Single Pass | ❌ |
| **5** | `View Option Chain` | Fetches and displays free near-the-money Call & Put options. | Single Query | ❌ |
| **6** | `Options Manual Trade` | Manual option order placement via terminal. | Single Order | ✅ |
| **9** | `24/7 Pro Mode` | Full autonomous institutional mode with dynamic risk control. | 24/7 Daemon | ✅ |
| **0** | `Exit` | Disconnects sockets and exits cleanly. | Termination | ❌ |

---

## ⚙️ Configuration Reference (`config.py`)

```python
# 1. GATEWAY & ENVIRONMENT
OPEND_HOST = "127.0.0.1"
OPEND_PORT = 11111
USE_SIMULATE = True          # True = Paper Trading ($1M virtual cash); False = REAL MONEY
MARKET = "US"

# 2. WATCHLIST
WATCHLIST = [
    "US.AAPL", "US.MSFT", "US.GOOGL",
    "US.AMZN", "US.TSLA", "US.NVDA",
    "US.META", "US.AMD",
]

# 3. STRATEGY METRICS
EMA_FAST = 9
EMA_MID = 21
EMA_SLOW = 55
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
RSI_PERIOD = 14
RSI_OVERSOLD = 25
RSI_OVERBOUGHT = 75
BB_PERIOD = 20
BB_STD = 2.0
ATR_PERIOD = 14
ADX_PERIOD = 14
ADX_TREND_THRESHOLD = 25
STRATEGY_SCORE_THRESHOLD = 70  # Min aggregate score (out of 100) to trigger buy

# 4. RISK MANAGEMENT
ATR_STOP_MULTIPLIER = 2.0       # Stop-loss = Current Price - (2.0 * ATR)
TRAILING_STOP_ACTIVATION = 0.08 # Activate trailing profit guard at +8% gain
TRAILING_STOP_DISTANCE = 0.04   # Exit if price drops 4% from peak profit
STOCK_TAKE_PROFIT = 0.12        # Hard take-profit (+12%)
STOCK_STOP_LOSS = 0.05          # Hard stop-loss (-5%)

KELLY_FRACTION = 0.25           # Fractional Kelly allocation
MAX_POSITION_PCT = 0.10         # Max 10% of total capital in any single ticker
MAX_TOTAL_INVESTMENT = 100000   # Max capital allocated across all tickers
MAX_POSITION_SIZE = 200         # Maximum shares per single order

# 5. OPTIONS ENGINE
UNDERLYING_STOCK = "US.AAPL"
OPTION_TYPE = "CALL"            # "CALL" or "PUT"
MAX_PREMIUM_PER_CONTRACT = 800  # Max acceptable cost per contract ($8.00/share)
MAX_CONTRACTS = 5               # Max contracts per trade
OPTION_TAKE_PROFIT = 0.50       # Exit options at +50% gain
OPTION_STOP_LOSS = 0.35         # Exit options at -35% loss
OPTION_MIN_DTE = 7              # Liquidate option if DTE <= 7 days (avoid theta burn)
```

---

## 🧠 Strategy Engine (7-Factor Scoring)

The `pro_strategy.py` module evaluates technical indicators and outputs an aggregate weighted score ($0 - 100$).

$$\text{Final Score} = \sum_{i=1}^{n} (w_i \times S_i)$$

| Indicator | Weight ($w_i$) | Bullish Criteria ($S_i \ge 75$) | Bearish Criteria ($S_i \le 25$) |
| :--- | :---: | :--- | :--- |
| **EMA Tri-Cross** | **25%** | $EMA_9 > EMA_{21} > EMA_{55}$ | $EMA_9 < EMA_{21} < EMA_{55}$ |
| **MACD Histogram** | **20%** | Hist $> 0$ & Expanding / Cross Up | Hist $< 0$ & Contracting / Cross Down |
| **RSI (14)** | **15%** | Oversold Recovery ($RSI < 25$) | Overbought Reversal ($RSI > 75$) |
| **Bollinger Bands** | **15%** | Lower Band Touch / Volatility Squeeze | Upper Band Rejection |
| **ADX (14)** | **10%** | $ADX > 25$ with $+DI > -DI$ | $ADX > 25$ with $-DI > +DI$ |
| **Volume Ratio** | **10%** | Current Volume $> 2.0\times$ 20-day SMA | Current Volume $< 0.5\times$ 20-day SMA |
| **Stochastic RSI** | **5%** | Stoch $< 20$ (Oversold Cross Up) | Stoch $> 80$ (Overbought Cross Down) |

### Signal Mapping
- **$\ge 80$**: `STRONG BUY`
- **$\ge 70$**: `BUY` (Default Execution Threshold)
- **$40 - 69$**: `HOLD`
- **$\le 30$**: `SELL`
- **$\le 20$**: `STRONG SELL`

---

## 🛡️ Risk Management Framework

The `risk_manager.py` engine enforces 4 distinct defensive layers:

1. **ATR Dynamic Stop-Loss:**
   $$\text{Stop Price} = \text{Entry Price} - (\text{ATR}_{14} \times 2.0)$$
   *Automatically expands during high volatility and tightens during low volatility.*

2. **High-Watermark Trailing Stop:**
   Activates once unrealized profit exceeds `+8%`. If the asset drops $\ge 4\%$ from its subsequent peak, a market exit order is triggered.

3. **Fractional Kelly Position Sizing:**
   $$\text{Shares} = \min\left(\left\lfloor \frac{\text{Capital} \times 0.25 \times 0.10}{\text{ATR} \times 2.0} \right\rfloor, \text{MAX\_POSITION\_SIZE}\right)$$

4. **Options Theta Protection:**
   Contracts within $\le 7$ Days to Expiration (DTE) are liquidated automatically to prevent theta decay collapse.

---

## 🌐 Running 24/7 in Production

### Method A: `screen` (Recommended)

```bash
# Start a detached screen session
screen -S futu_trader

# Activate venv and run
source .venv/bin/activate
python main.py

# Select Mode 9, then detach: Press Ctrl + A, then press D
# To re-attach:
screen -r futu_trader
```

### Method B: Background Process (`nohup`)

```bash
nohup python -u main.py > trading.log 2>&1 &
echo $! > trader.pid

# Stream logs
tail -f trading.log

# Stop daemon
kill $(cat trader.pid)
```

---

## ❓ Troubleshooting

| Error | Root Cause | Fix |
| :--- | :--- | :--- |
| `ECONNREFUSED` | OpenD daemon is not running on port 11111. | Launch Futu OpenD and verify connection with `lsof -i :11111`. |
| `AttributeError: MOVING_AVERAGE_SHORT` | Old strategy files present. | Remove legacy files: `rm -f strategy.py position_guard.py options_strategy.py`. |
| `無權限獲取美股期權報價` | OPRA Level 1 quote subscription missing. | The system automatically uses Yahoo Finance (`options_data.py`) to fetch option chains for free. |
| `ValueError: Unknown format code 'f'` | API returned `'N/A'` string for uninitialized metrics. | Handled automatically by `safe_float()` in `utils.py`. |

---

## ⚖️ Disclaimer & License

- **Educational Purpose Only:** This project is provided for educational and research purposes.
- **Financial Risk:** Quantitative trading and options involve substantial risk of capital loss. Options can expire worthless.
- **Simulation First:** Keep `USE_SIMULATE = True` for at least 60 trading days before considering live execution.
- **No Financial Advice:** The authors do not provide investment advice. Use entirely at your own risk.

Licensed under the **MIT License**.
```