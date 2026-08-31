from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
DATABASE_URL = f"sqlite:///{BASE_DIR / 'market.db'}"

INITIAL_BALANCE = 100_000.0
BEATS_PRICE_BANDS = [
    {"key": "up_4_5", "label": "+4%—+5%", "low_pct": 0.04, "high_pct": 0.05, "direction": "UP"},
    {"key": "up_3_4", "label": "+3%—+4%", "low_pct": 0.03, "high_pct": 0.04, "direction": "UP"},
    {"key": "up_2_3", "label": "+2%—+3%", "low_pct": 0.02, "high_pct": 0.03, "direction": "UP"},
    {"key": "up_1_2", "label": "+1%—+2%", "low_pct": 0.01, "high_pct": 0.02, "direction": "UP"},
    {"key": "up_0_1", "label": "0%—+1%", "low_pct": 0.00, "high_pct": 0.01, "direction": "UP"},
    {"key": "down_0_1", "label": "0%—−1%", "low_pct": -0.01, "high_pct": 0.00, "direction": "DOWN"},
    {"key": "down_1_2", "label": "−1%—−2%", "low_pct": -0.02, "high_pct": -0.01, "direction": "DOWN"},
    {"key": "down_2_3", "label": "−2%—−3%", "low_pct": -0.03, "high_pct": -0.02, "direction": "DOWN"},
    {"key": "down_3_4", "label": "−3%—−4%", "low_pct": -0.04, "high_pct": -0.03, "direction": "DOWN"},
    {"key": "down_4_5", "label": "−4%—−5%", "low_pct": -0.05, "high_pct": -0.04, "direction": "DOWN"},
]
BEATS_TIME_WINDOWS = [(5, 10), (10, 15), (15, 20), (20, 30), (30, 50)]
STEPS_EXPIRIES = [120, 180, 300]
STEPS_BOUNDARIES = [0.0005, 0.0012, 0.0025, 0.0050]
HOUSE_EDGE = 0.08
MIN_ODDS = 1.01
MAX_ODDS = 100.0
DEFAULT_REPLAY_SPEED = 12.0

SYMBOL_META = {
    "BTCUSD": {"name": "Bitcoin / USD", "step": 0.10, "decimals": 2, "accent": "#f7931a"},
    "ETHUSD": {"name": "Ethereum / USD", "step": 0.01, "decimals": 2, "accent": "#8b9bff"},
    "NOVAUSD": {"name": "Nova / USD", "step": 0.10, "decimals": 2, "accent": "#f26f63"},
}
