"""Instrument specifications for the supported index CFDs.

Prices are index points. `point_value` is the account-currency P&L of 1 unit
moving 1 point (CFD convention: 1 unit = $1 per point). Broker contract specs
differ; these defaults are editable through configuration (execution section).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    dukascopy_code: str
    price_divisor: float          # Dukascopy integer price -> points
    sane_range: tuple             # sanity bounds used by data validation
    point_value: float = 1.0
    min_size: float = 0.01
    size_step: float = 0.01
    default_spread: float = 1.0   # points
    default_slippage: float = 0.5  # points per market fill
    leverage: float = 20.0        # retail index CFD leverage (ESMA major index 20:1)


INSTRUMENTS = {
    "NAS100": Instrument("NAS100", "Nasdaq 100 CFD", "USATECHIDXUSD", 1000.0, (3000, 60000),
                         default_spread=1.5, default_slippage=0.75),
    "US30": Instrument("US30", "Dow Jones 30 CFD", "USA30IDXUSD", 1000.0, (10000, 90000),
                       default_spread=2.5, default_slippage=1.0),
    "US500": Instrument("US500", "S&P 500 CFD", "USA500IDXUSD", 1000.0, (1000, 15000),
                        default_spread=0.5, default_slippage=0.25),
}


def get(symbol: str) -> Instrument:
    if symbol not in INSTRUMENTS:
        raise ValueError(f"unsupported instrument {symbol!r}; supported: {sorted(INSTRUMENTS)}")
    return INSTRUMENTS[symbol]
