"""QuantLab: AI quantitative research and PAPER-ONLY trading engine.

Safety guarantee: this package contains no broker connectivity and no order
placement code. Every "execution" is a simulation against stored candles.
See tests/test_safety.py.
"""

ENGINE_VERSION = "1.0.0"
PAPER_ONLY = True
