# Bybit demo bot: strategy #1 on autopilot (paper only)

Trades strategy #1 (Bollinger breakout long + RSI(2) rally-fade short, 4h candles) on your **Bybit Demo
Trading** account, automatically, on BTCUSDT, ETHUSDT, SOLUSDT and XRPUSDT. Each coin uses 25% of the
demo account. It can only reach `api-demo.bybit.com` (fake money); there is no setting that points it at
real money.

Files: `bot.py` (the bot), `test_bot.py` (offline checks), `.env.example` (key template).
Rules and backtest numbers: `strategies/tradingview/bb_breakout_bybit_forward_test.md`.

## 1. Install Python

- Windows: install Python 3 from python.org and tick "Add python.exe to PATH".
- Mac: Python 3 is usually there already (`python3 --version` in Terminal).

No extra packages are needed.

## 2. Get the bot onto your computer

Download this repository (GitHub, green "Code" button, "Download ZIP") and unzip it, or `git clone` it.
The bot is in `bots/bybit_demo`.

## 3. Create Bybit DEMO API keys

1. Log in to Bybit and switch to **Demo Trading** (top of the page).
2. While in Demo Trading, open API management and create a new key: system-generated, read-write,
   permissions for contract trading (orders and positions). No withdrawal permission.
3. Copy `.env.example` to `.env` in `bots/bybit_demo` and paste the key and secret after the `=` signs.

Keep `.env` private. Do not paste the keys into chats or commit them.

## 4. Check it

In a terminal, inside `bots/bybit_demo`:

```bash
python3 test_bot.py
```

```bash
python3 bot.py --dry-run
```

On Windows use `python` instead of `python3`. The dry run prints the decision for each coin and places
nothing. If you get a 403 "block access from your country" error, Bybit is blocking your location.

## 5. Run it every hour

The bot acts once per completed 4h candle and ignores candles it has already handled, so running it every
hour is safe and catches up quickly after the computer wakes.

**Windows** (Command Prompt, replace the two paths):

```bash
schtasks /Create /SC HOURLY /MO 1 /ST 00:02 /TN "BybitDemoBot" /TR "\"C:\Path\To\python.exe\" \"C:\Path\To\bots\bybit_demo\bot.py\""
```

**Mac or Linux** (`crontab -e`, then add this line with your path):

```bash
2 * * * * cd /path/to/bots/bybit_demo && /usr/bin/python3 bot.py
```

To stop it: Windows `schtasks /Delete /TN "BybitDemoBot"`; Mac/Linux remove the line from `crontab -e`.

## What it writes

- `bot.log`: every decision, with indicator values, and any errors.
- `trades.jsonl`: one line per order.
- `state.json`: last candle handled and the current long stop per coin.

## Limits to know

- It only runs while your computer is on and online. Stops for open longs sit on Bybit, so they still
  work while the computer is off. Exits and entries due at a missed candle are acted on at the next run.
- Short positions have no stop loss, exactly as backtested.
- Fees and funding on the demo account are real-style, so results will differ a little from the backtest.
- Paper only. Do not change `DEMO_HOST`.
