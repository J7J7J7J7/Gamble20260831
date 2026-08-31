import math
from dataclasses import dataclass

from .config import HOUSE_EDGE, MAX_ODDS, MIN_ODDS, STEPS_BOUNDARIES


def clamp(value: float, low: float = MIN_ODDS, high: float = MAX_ODDS) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class BeatsCell:
    price_low: float
    price_high: float
    start_offset: int
    end_offset: int
    odds: float
    range_key: str = "up_0_1"
    range_label: str = "0%—+1%"
    direction: str = "UP"
    low_pct: float = 0.0
    high_pct: float = 0.01
    probability: float = 0.0
    fair_odds: float = 0.0


@dataclass(frozen=True)
class OddsBreakdown:
    product_type: str
    probability: float
    fair_odds: float
    offered_odds: float
    house_edge: float
    volatility_pct_per_sqrt_second: float
    drift_pct_per_second: float
    horizon_seconds: float
    formula: str

    def as_dict(self) -> dict:
        return {
            "product_type": self.product_type,
            "probability": self.probability,
            "probability_pct": self.probability * 100,
            "fair_odds": self.fair_odds,
            "offered_odds": self.offered_odds,
            "house_edge": self.house_edge,
            "house_edge_pct": self.house_edge * 100,
            "volatility_pct_per_sqrt_second": self.volatility_pct_per_sqrt_second,
            "drift_pct_per_second": self.drift_pct_per_second,
            "horizon_seconds": self.horizon_seconds,
            "formula": self.formula,
        }


class OddsEngine:
    """Transparent pricing model; replaceable without changing product/order code."""

    @staticmethod
    def _stat(stats: dict | None, key: str, default: float) -> float:
        value = stats.get(key, default) if stats else default
        return float(value)

    @staticmethod
    def _normal_cdf(value: float) -> float:
        return 0.5 * (1 + math.erf(value / math.sqrt(2)))

    def _interval_probability(self, low: float, high: float | None, mean: float, sigma: float) -> float:
        sigma = max(sigma, 1e-7)
        lower = self._normal_cdf((low - mean) / sigma)
        upper = 1.0 if high is None else self._normal_cdf((high - mean) / sigma)
        return max(0.0001, upper - lower)

    def _breakdown(self, product_type: str, probability: float, horizon: float,
                   stats: dict | None, formula: str) -> OddsBreakdown:
        probability = max(0.009, min(0.92, probability))
        fair_odds = 1 / probability
        offered = round(clamp(fair_odds * (1 - HOUSE_EDGE)), 2)
        return OddsBreakdown(product_type, probability, fair_odds, offered, HOUSE_EDGE,
                             self._stat(stats, "realized_volatility_pct_per_sqrt_second", 0.08),
                             self._stat(stats, "drift_pct_per_second", 0.0), horizon, formula)

    def calculate_beats_breakdown(self, current_price: float, price_low: float, price_high: float,
                                  start_offset: int, end_offset: int, stats: dict | None = None) -> OddsBreakdown:
        volatility = self._stat(stats, "realized_volatility", 0.0008)
        drift = self._stat(stats, "drift_per_second", 0.0)
        low_move = price_low / current_price - 1
        high_move = price_high / current_price - 1
        start_sigma = volatility * math.sqrt(max(1, start_offset))
        end_sigma = volatility * math.sqrt(max(1, end_offset))
        start_probability = self._interval_probability(low_move, high_move, drift * start_offset, start_sigma)
        end_probability = self._interval_probability(low_move, high_move, drift * end_offset, end_sigma)
        # Approximate a touch during the window as the union of start/end occupancy,
        # plus a small Brownian-bridge correction for paths crossing the band between them.
        width = max(0.0001, high_move - low_move)
        bridge_correction = min(0.18, width / max(4 * end_sigma, 0.0001) * 0.06)
        probability = min(0.92, start_probability + end_probability - start_probability * end_probability + bridge_correction)
        return self._breakdown("BEATS", probability, end_offset - start_offset, stats,
                               "P_touch = P_start + P_end - P_start*P_end + BrownianBridgeCorrection; odds = (1-P_house_edge)/P_touch")

    def calculate_beats_odds(self, current_price: float, price_low: float, price_high: float,
                             start_offset: int, end_offset: int, step: float,
                             stats: dict | None = None) -> float:
        del step
        return self.calculate_beats_breakdown(current_price, price_low, price_high,
                                              start_offset, end_offset, stats).offered_odds

    def calculate_steps_odds(self, expiry: int, stats: dict | None = None,
                             direction: str = "UP") -> list[float]:
        # Higher return thresholds carry lower model probability and therefore higher odds.
        horizon_factor = math.sqrt(expiry / 120)
        volatility = self._stat(stats, "realized_volatility", 0.0008)
        volatility_factor = max(0.45, min(2.75, volatility / 0.0008))
        drift = self._stat(stats, "drift_per_second", 0.0)
        direction_factor = max(0.65, min(1.35, 1 + (drift if direction == "UP" else -drift) * expiry * 18))
        return [round(clamp(1.28 + (740 * boundary * horizon_factor) / volatility_factor / direction_factor + index * 0.08), 2)
                for index, boundary in enumerate(STEPS_BOUNDARIES)]

    def steps_options(self, expiry: int, stats: dict | None = None, direction: str = "UP") -> list[dict]:
        odds = self.calculate_steps_odds(expiry, stats, direction)
        return [{"index": index, "boundary": boundary, "boundary_pct": boundary * 100,
                 "upper_boundary": STEPS_BOUNDARIES[index + 1] if index + 1 < len(STEPS_BOUNDARIES) else None,
                 "upper_boundary_pct": STEPS_BOUNDARIES[index + 1] * 100 if index + 1 < len(STEPS_BOUNDARIES) else None,
                 "odds": value,
                 "probability_pct": round((1 - HOUSE_EDGE) / value * 100, 3)}
                for index, (boundary, value) in enumerate(zip(STEPS_BOUNDARIES, odds))]
