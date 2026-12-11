"""Instrument specifications: index CFDs, forex majors and spot gold.

Prices are in the instrument's quote units (index points, FX rate, USD per ounce).
`point_value` is the account-currency (USD) P&L of 1 unit (1 CFD / 1 lot) moving 1.0 in price:
  index CFD   1 unit = $1 per point
  EURUSD/GBPUSD  1 standard lot = 100,000 base -> $100,000 per 1.0 move ($10 per pip)
  XAUUSD      1 lot = 100 oz -> $100 per $1 move
Broker contract specs differ; spreads/slippage are editable through configuration (execution section).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    dukascopy_code: str
    price_divisor: float          # Dukascopy integer price -> price units
    sane_range: tuple             # sanity bounds used by data validation
    point_value: float = 1.0
    min_size: float = 0.01
    size_step: float = 0.01
    default_spread: float = 1.0   # price units
    default_slippage: float = 0.5  # price units per market fill
    leverage: float = 20.0
    hours: str = "cfd"            # "cfd" (~23h/5d index CFD), "fx" (24h/5d), used for data gap checks
    decimals: int = 2


INSTRUMENTS = {
    "NAS100": Instrument("NAS100", "Nasdaq 100 CFD", "USATECHIDXUSD", 1000.0, (3000, 60000),
                         default_spread=1.5, default_slippage=0.75),
    "US30": Instrument("US30", "Dow Jones 30 CFD", "USA30IDXUSD", 1000.0, (10000, 90000),
                       default_spread=2.5, default_slippage=1.0),
    "US500": Instrument("US500", "S&P 500 CFD", "USA500IDXUSD", 1000.0, (1000, 15000),
                        default_spread=0.5, default_slippage=0.25),
    "EURUSD": Instrument("EURUSD", "Euro / US Dollar", "EURUSD", 100000.0, (0.5, 2.5), point_value=100000.0,
                         default_spread=0.0001, default_slippage=0.00002, hours="fx", decimals=5),
    "GBPUSD": Instrument("GBPUSD", "British Pound / US Dollar", "GBPUSD", 100000.0, (0.7, 3.0), point_value=100000.0,
                         default_spread=0.00015, default_slippage=0.00003, hours="fx", decimals=5),
    "XAUUSD": Instrument("XAUUSD", "Gold spot / US Dollar", "XAUUSD", 1000.0, (500, 20000), point_value=100.0,
                         default_spread=0.3, default_slippage=0.05, hours="fx", decimals=2),
}


def get(symbol: str) -> Instrument:
    if symbol not in INSTRUMENTS:
        raise ValueError(f"unsupported instrument {symbol!r}; supported: {sorted(INSTRUMENTS)}")
    return INSTRUMENTS[symbol]
