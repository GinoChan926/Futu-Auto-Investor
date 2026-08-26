"""
Professional 24/7 Trading System Configuration
"""

# ==============================================================================
# 1. OpenD 連線
# ==============================================================================
OPEND_HOST = "127.0.0.1"
OPEND_PORT = 11111
USE_SIMULATE = True  # ⚠️ 新手保持 True

# ==============================================================================
# 2. 市場與監察名單
# ==============================================================================
MARKET = "US"
WATCHLIST = [
    "US.AAPL", "US.MSFT", "US.GOOGL",
    "US.AMZN", "US.TSLA", "US.NVDA",
    "US.META", "US.AMD",
]

# ==============================================================================
# 3. 專業策略參數
# ==============================================================================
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

STRATEGY_SCORE_THRESHOLD = 70  # 滿分 100，超過先落盤

# ==============================================================================
# 4. 風控設定
# ==============================================================================
ATR_STOP_MULTIPLIER = 2.0
TRAILING_STOP_ACTIVATION = 0.08
TRAILING_STOP_DISTANCE = 0.04

STOCK_TAKE_PROFIT = 0.12
STOCK_STOP_LOSS = 0.05

OPTION_TAKE_PROFIT = 0.50
OPTION_STOP_LOSS = 0.35
OPTION_MIN_DTE = 7

KELLY_FRACTION = 0.25
MAX_POSITION_PCT = 0.10
MAX_TOTAL_EXPOSURE = 0.60

MAX_TOTAL_INVESTMENT = 100000
MAX_POSITION_SIZE = 200

# ==============================================================================
# 5. 24/7 排程
# ==============================================================================
SCAN_INTERVAL_ACTIVE = 30
SCAN_INTERVAL_PREMARKET = 120
SCAN_INTERVAL_CLOSED = 600
AUTO_RECONNECT = True
RECONNECT_DELAY = 30

# ==============================================================================
# 6. 期權設定
# ==============================================================================
UNDERLYING_STOCK = "US.AAPL"
OPTION_TYPE = "CALL"
EXPIRY_MONTHS_AHEAD = 1
STRIKE_OFFSET = 0
MAX_PREMIUM_PER_CONTRACT = 800
MAX_CONTRACTS = 5

# ==============================================================================
# 7. 系統
# ==============================================================================
FETCH_INTERVAL = 10