"""
Futu Auto Investor — Professional Institutional Edition
60 Stocks watchlists + Complete Sector Guardrails + Real Costs
"""

# ==============================================================================
# 1. OpenD Connection
# ==============================================================================
OPEND_HOST = "127.0.0.1"
OPEND_PORT = 11111
USE_SIMULATE = True  # 🎯 Set to False only after paper trading verification

# ==============================================================================
# 2. Dual-Market Watchlist (60 Stocks Total)
# ==============================================================================
ENABLE_US_MARKET = True
ENABLE_HK_MARKET = True

# 30 US Stocks (Tech, Semiconductor, Biotech, Finance, Retail, Energy)
US_WATCHLIST = [
    "US.AAPL", "US.MSFT", "US.NVDA", "US.AMZN", "US.GOOGL",
    "US.META", "US.TSLA", "US.AMD", "US.NFLX", "US.ORCL",
    "US.PYPL", "US.SHOP", "US.SQ", "US.COIN", "US.UBER",
    "US.ROKU", "US.PLTR", "US.SNOW", "US.NET", "US.CRWD",
    "US.JPM", "US.BAC", "US.V", "US.MA", "US.GS",
    "US.WMT", "US.COST", "US.HD", "US.NKE", "US.SBUX",
]

# 30 HK Stocks (Tech, E-commerce, EVs, Finance, Property, Energy, Telecom)
HK_WATCHLIST = [
    "HK.00700", "HK.09988", "HK.03690", "HK.09618", "HK.01024",
    "HK.09999", "HK.01810", "HK.09888", "HK.02015", "HK.02382",
    "HK.00005", "HK.00939", "HK.03988", "HK.02318", "HK.00388",
    "HK.01211", "HK.09868", "HK.00175", "HK.01958", "HK.02333",
    "HK.00016", "HK.00001", "HK.00688", "HK.00883", "HK.00941",
    "HK.06690", "HK.08282", "HK.02800", "HK.03968", "HK.02269",
]

WATCHLIST = US_WATCHLIST + HK_WATCHLIST

# ==============================================================================
# 3. Sector Classification (Protects against 100% vehicle/tech concentration)
# ==============================================================================
SECTOR_MAP = {
    # --- US SECTORS ---
    "US.AAPL": "TECH",
    "US.MSFT": "TECH",
    "US.GOOGL": "TECH",
    "US.META": "TECH",
    "US.ORCL": "TECH",
    "US.PLTR": "TECH",
    "US.SNOW": "TECH",
    "US.NET": "TECH",
    "US.NVDA": "SEMICONDUCTOR",
    "US.AMD": "SEMICONDUCTOR",
    "US.CRWD": "CYBERSECURITY",
    "US.AMZN": "ECOMMERCE",
    "US.SHOP": "ECOMMERCE",
    "US.TSLA": "EV",
    "US.UBER": "TRANSPORTATION",
    "US.NFLX": "ENTERTAINMENT",
    "US.ROKU": "ENTERTAINMENT",
    "US.PYPL": "FINTECH",
    "US.SQ": "FINTECH",
    "US.COIN": "CRYPTO",
    "US.JPM": "FINANCE",
    "US.BAC": "FINANCE",
    "US.GS": "FINANCE",
    "US.V": "FINANCE",
    "US.MA": "FINANCE",
    "US.WMT": "CONSUMER",
    "US.COST": "CONSUMER",
    "US.HD": "CONSUMER",
    "US.NKE": "CONSUMER",
    "US.SBUX": "CONSUMER",
    "US.UNH": "HEALTHCARE",
    "US.XOM": "ENERGY",
    "US.GLD": "COMMODITY",

    # --- HK SECTORS ---
    "HK.00700": "TECH",
    "HK.01024": "TECH",
    "HK.09999": "TECH",
    "HK.01810": "TECH",
    "HK.09888": "TECH",
    "HK.09988": "ECOMMERCE",
    "HK.03690": "ECOMMERCE",
    "HK.09618": "ECOMMERCE",
    "HK.02015": "EV",
    "HK.01211": "EV",
    "HK.09868": "EV",
    "HK.00175": "EV",
    "HK.01958": "EV",
    "HK.02333": "EV",
    "HK.02382": "HARDWARE",
    "HK.00005": "FINANCE",
    "HK.00939": "FINANCE",
    "HK.03988": "FINANCE",
    "HK.03968": "FINANCE",
    "HK.02318": "INSURANCE",
    "HK.00388": "EXCHANGE",
    "HK.00016": "PROPERTY",
    "HK.00688": "PROPERTY",
    "HK.00001": "CONGLOMERATE",
    "HK.00883": "ENERGY",
    "HK.00941": "TELECOM",
    "HK.06690": "CONSUMER",
    "HK.08282": "CRYPTO",
    "HK.02800": "ETF",
    "HK.02269": "HEALTHCARE",
}

# Sector Limits
MAX_POSITIONS_PER_SECTOR = 2      # Max 2 stocks per industry sector (e.g., max 2 EVs, max 2 Banks)
MAX_SECTOR_EXPOSURE_PCT = 0.25    # Max 25% of portfolio capital in any single sector

# ==============================================================================
# 4. Realistic Trading Costs (Commission + Stamp Duty + Slippage)
# ==============================================================================
# Hong Kong Fees
HK_STAMP_DUTY = 0.001       # 0.1% Stamp duty per side
HK_COMMISSION = 0.0003      # 0.03% Futu Broker commission
HK_PLATFORM_FEE = 15.0      # HK$15 platform fee per order
HK_EXCHANGE_FEE = 0.00005   # 0.005% Exchange fee
HK_SETTLEMENT_FEE = 0.00002 # 0.002% Clearing fee

# US Fees
US_COMMISSION = 0.0         # Zero commission
US_PLATFORM_FEE = 1.0       # US$1 platform fee per order
US_SEC_FEE = 0.000008       # SEC sell-side fee

# Slippage Simulation
SLIPPAGE_PCT_HK = 0.001     # 0.10% estimated HK slippage
SLIPPAGE_PCT_US = 0.0005    # 0.05% estimated US slippage

SIMULATE_TRADING_COSTS = True

# ==============================================================================
# 5. Technical Indicators (12+ Factors)
# ==============================================================================
EMA_FAST = 9
EMA_MID = 21
EMA_SLOW = 55
SMA_200 = 200

MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9

RSI_PERIOD = 14
RSI_OVERSOLD = 30
RSI_OVERBOUGHT = 70
RSI_EXTREME_OVERSOLD = 20

BB_PERIOD = 20
BB_STD = 2.0
ATR_PERIOD = 14
KELTNER_PERIOD = 20
KELTNER_MULT = 2.0

ADX_PERIOD = 14
ADX_TREND_THRESHOLD = 25
STOCH_K = 14
STOCH_D = 3
VOLUME_SMA = 20
OBV_PERIOD = 20
PIVOT_LOOKBACK = 20
FIBONACCI_LOOKBACK = 30

# ==============================================================================
# 6. Multi-Strategy Thresholds
# ==============================================================================
# Momentum Strategy
MOMENTUM_ENTRY_SCORE = 68
MOMENTUM_EXIT_SCORE = 40
MIN_CONFIDENCE_MOMENTUM = 55

# Contrarian Strategy (Mean-Reversion Dips)
CONTRARIAN_RSI_MAX = 30
CONTRARIAN_BB_MAX = 0.15
CONTRARIAN_MIN_SCORE = 35
MIN_CONFIDENCE_CONTRARIAN = 50

# Breakout Strategy
BREAKOUT_VOLUME_MULT = 2.0
BREAKOUT_PRICE_CHANGE = 0.02
MIN_CONFIDENCE_BREAKOUT = 60

ENTRY_CONFIRMATION_SCORE = 65
EXIT_CONFIRMATION_SCORE = 45

# ==============================================================================
# REPLACE Section 7 (Risk Management) with:
# ==============================================================================
# 7. Risk Management & Circuit Breakers
# ==============================================================================
KELLY_FRACTION = 0.06          # ⬇️ LOWERED from 0.15 to 0.06 (conservative)
MAX_POSITION_PCT = 0.06        # ⬇️ Max 6% per stock (was 8%)
MAX_TOTAL_EXPOSURE = 0.70      # ⬇️ Max 70% invested (was 75%)
MAX_TOTAL_INVESTMENT = 100000
MAX_POSITION_SIZE = 600        # ⬇️ Reduced from 800
MAX_CONCURRENT_POSITIONS = 12

STOCK_TAKE_PROFIT = 0.06
STOCK_STOP_LOSS = 0.03
CONTRARIAN_TAKE_PROFIT = 0.10
CONTRARIAN_STOP_LOSS = 0.05
ATR_STOP_MULTIPLIER = 1.8

TRAILING_STOP_ACTIVATION = 0.04
TRAILING_STOP_DISTANCE = 0.02

MAX_DAILY_LOSS_PCT = 0.03      # ⬇️ Tighter: 3% daily halt (was 5%)
MAX_DAILY_TRADES = 20          # ⬇️ Fewer trades (was 30)
MAX_MONTHLY_DRAWDOWN_PCT = 0.08  # ⬇️ 8% monthly halt (was 10%)

# ==============================================================================
# NEW: Liquidity Filter Settings
# ==============================================================================
MIN_DAILY_TURNOVER_HK = 50_000_000    # Min HK$50M daily turnover (HK stocks)
MIN_DAILY_TURNOVER_US = 20_000_000    # Min US$20M daily turnover (US stocks)
MAX_BID_ASK_SPREAD_PCT = 0.02         # Max 2% bid-ask spread
MIN_VOLUME_RATIO_FOR_ENTRY = 0.8      # Volume must be >= 80% of 20d avg
AVOID_AFTERHOURS_TRADING = True       # Block trades in thin after-hours liquidity
# ==============================================================================
# 8. Scheduler & Rate Limits
# ==============================================================================
SCAN_INTERVAL_ACTIVE = 10      # 10s cycle during market hours
SCAN_INTERVAL_PREMARKET = 20
SCAN_INTERVAL_CLOSED = 60
TRADE_COOLDOWN_SEC = 30        # 30s per-stock cooldown
ANALYSIS_DELAY_SEC = 0.4       # Rate-limit safety pause between stocks

# ==============================================================================
# 9. Data & Backtesting
# ==============================================================================
KLINE_LOOKBACK = 150
BACKTEST_LOOKBACK_DAYS = 365
BACKTEST_INITIAL_CAPITAL = 100000
BACKTEST_WALK_FORWARD_MONTHS = 3

# ==============================================================================
# 10. Console Display
# ==============================================================================
SHOW_PORTFOLIO_EVERY_SCAN = True
SHOW_TOP_OPPORTUNITIES = 5

# ==============================================================================
# 11. Auto-Optimizer Settings (Self-Tuning Strategy)
# ==============================================================================
# When to run optimization (during market downtime)
AUTO_OPTIMIZE_ENABLED = True
OPTIMIZE_INTERVAL_HOURS = 12       # Re-optimize every 12 hours
OPTIMIZE_LOOKBACK_DAYS = 180       # Use 6 months of data for optimization
OPTIMIZE_MIN_TRADES = 10           # Need at least 10 trades to evaluate

# Parameter bounds for safe auto-tuning (prevents crazy values)
PARAM_BOUNDS = {
    "ENTRY_CONFIRMATION_SCORE": (55, 80),
    "EXIT_CONFIRMATION_SCORE": (30, 50),
    "MOMENTUM_ENTRY_SCORE": (60, 78),
    "MOMENTUM_EXIT_SCORE": (30, 48),
    "MIN_CONFIDENCE_MOMENTUM": (45, 70),
    "MIN_CONFIDENCE_CONTRARIAN": (40, 65),
    "MIN_CONFIDENCE_BREAKOUT": (50, 75),
    "STOCK_TAKE_PROFIT": (0.04, 0.12),
    "STOCK_STOP_LOSS": (0.02, 0.06),
    "CONTRARIAN_TAKE_PROFIT": (0.06, 0.15),
    "CONTRARIAN_STOP_LOSS": (0.03, 0.08),
    "TRAILING_STOP_ACTIVATION": (0.03, 0.08),
    "TRAILING_STOP_DISTANCE": (0.01, 0.04),
    "KELLY_FRACTION": (0.03, 0.10),
    "RSI_OVERSOLD": (20, 35),
    "RSI_OVERBOUGHT": (65, 80),
}

# Minimum performance to keep current parameters (otherwise revert)
MIN_ACCEPTABLE_SHARPE = 0.3
MIN_ACCEPTABLE_WIN_RATE = 0.40
MAX_ACCEPTABLE_DRAWDOWN = 0.20

# Parameter change log file
PARAM_LOG_FILE = "param_history.json"

# ==============================================================================
# 12. Market Regime Filter (Layer 1 Defense)
# ==============================================================================
REGIME_CHECK_INTERVAL_SEC = 1800   # Recheck regime every 30 minutes
REGIME_BLOCK_BEAR = True           # Block all buys during BEAR/CRISIS
REGIME_SCALE_POSITIONS = True      # Scale position sizes by regime

# ==============================================================================
# 13. Event Guard (Layer 2 Defense)
# ==============================================================================
EARNINGS_BLACKOUT_DAYS_BEFORE = 3  # No new positions 3 days before earnings
EARNINGS_BLACKOUT_DAYS_AFTER = 1   # No new positions 1 day after earnings
EVENT_GUARD_ENABLED = True

# ==============================================================================
# 14. Monte Carlo Stress Test (Layer 3 Defense)
# ==============================================================================
MONTE_CARLO_SIMULATIONS = 1000
MONTE_CARLO_DAYS = 252             # Simulate 1 year forward
STRESS_TEST_INTERVAL_HOURS = 24    # Run stress test daily

# ==============================================================================
# 15. Order Execution (Phase 1)
# ==============================================================================
ORDER_TIMEOUT_SEC = 10         # Max wait for order confirmation
ORDER_MAX_RETRIES = 2          # Retry failed orders

# ==============================================================================
# 16. Telegram Alerts (Phase 2)
# ==============================================================================
# Setup: 1) Message @BotFather on Telegram → /newbot → get token
#        2) Message your bot, then visit:
#           https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates
#        3) Copy your chat_id from the response
TELEGRAM_BOT_TOKEN = ""        # e.g. "7123456789:AAH..."
TELEGRAM_CHAT_ID = ""          # e.g. "123456789"
TELEGRAM_ENABLED = False       # Set True after configuring

# ==============================================================================
# 17. Multi-Layer Circuit Breakers (Phase 2)
# ==============================================================================
SYMBOL_BREAKER_LOSSES = 3      # Block symbol after N consecutive losses
STRATEGY_BREAKER_LOSSES = 5    # Block strategy after N consecutive losses