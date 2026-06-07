#!/usr/bin/env python3
"""
capital_gains_cad.py

Calculate Canadian capital gains (or losses) in CAD on the sale of a USD-denominated
security, following the CRA-required method:

    gain_CAD = (proceeds_USD * FX_on_sale_date) - (book_value_USD * FX_on_acquisition_date)

Each leg is converted at the USD->CAD rate that applied on ITS OWN transaction date.
The foreign-exchange movement between the two dates is therefore part of the gain/loss.
You may NOT just compute the USD gain and convert it at a single rate.

Sources
-------
- FX rate: Bank of Canada Valet API (series FXUSDCAD). This is the authoritative daily
  USD->CAD rate the CRA accepts. Published on business days only; for weekends/holidays
  this script uses the most recent published rate on or before the requested date.
- Prices: yfinance (Yahoo Finance). Used ONLY to estimate book value / proceeds when you
  don't supply them. These are daily CLOSING prices and are NOT a substitute for your
  broker's trade confirmations. See the warnings printed at runtime.

LIMITATIONS (read before relying on output for a tax filing)
------------------------------------------------------------
- Fetched book value / proceeds = close_price * shares. They ignore commissions, the
  actual intraday fill price, return of capital, and corporate actions. Supply your real
  numbers from your trade confirmations for an accurate result.
- Assumes a single acquisition lot. If you hold the same security from multiple purchases,
  your ACB is the AVERAGE cost across all units of that security, not a single lot.
- Does not handle the superficial loss rule, partial dispositions of an averaged pool,
  splits/mergers, or non-USD components.
- This is a calculator, not tax advice.

Dependencies:  pip install yfinance requests

Batch mode: pass --csv PATH with headers
    symbol,shares,acquired,sold,book_usd,proceeds_usd
(book_usd and proceeds_usd may be blank to infer them from closing prices).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import sys
from dataclasses import dataclass
from typing import Optional, Tuple

import requests

BOC_VALET_URL = "https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json"
LOOKBACK_DAYS = 10  # how far back to search for a published rate / trading day


# --------------------------------------------------------------------------- #
# Data fetching
# --------------------------------------------------------------------------- #
def get_usdcad_rate(date: dt.date) -> Tuple[float, dt.date]:
    """
    Return (rate, effective_date) for the Bank of Canada USD->CAD noon/indicative rate
    on `date`, or the most recent published rate on or before `date`.

    The rate is "CAD per 1 USD", so multiply a USD amount by it to get CAD.
    """
    start = (date - dt.timedelta(days=LOOKBACK_DAYS)).isoformat()
    end = date.isoformat()
    params = {"start_date": start, "end_date": end}

    try:
        resp = requests.get(BOC_VALET_URL, params=params, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"Bank of Canada API request failed: {exc}") from exc

    observations = resp.json().get("observations", [])
    if not observations:
        raise RuntimeError(
            f"No USD/CAD rate published by Bank of Canada in the window "
            f"{start}..{end}. Try a wider range or a different date."
        )

    # Observations are ascending by date; take the last one <= requested date.
    chosen = None
    for obs in observations:
        obs_date = dt.date.fromisoformat(obs["d"])
        if obs_date <= date and obs.get("FXUSDCAD", {}).get("v") is not None:
            chosen = (float(obs["FXUSDCAD"]["v"]), obs_date)

    if chosen is None:
        raise RuntimeError(f"Could not find a usable USD/CAD rate on or before {date}.")
    return chosen


def get_close_price_usd(symbol: str, date: dt.date) -> Tuple[float, dt.date]:
    """
    Return (close_price_usd, effective_date) for `symbol` on `date`, or the most recent
    trading day's close on or before `date`. Requires yfinance.
    """
    try:
        import yfinance as yf
    except ImportError as exc:
        raise RuntimeError(
            "yfinance is not installed. Run `pip install yfinance`, or supply the "
            "book value / proceeds directly so no price lookup is needed."
        ) from exc

    start = date - dt.timedelta(days=LOOKBACK_DAYS)
    end = date + dt.timedelta(days=1)  # yfinance `end` is exclusive
    hist = yf.Ticker(symbol).history(start=start.isoformat(), end=end.isoformat())

    if hist.empty:
        raise RuntimeError(
            f"No price data for '{symbol}' in {start}..{date}. "
            f"Check the symbol, or supply the USD value directly."
        )

    hist = hist[hist.index.date <= date]
    if hist.empty:
        raise RuntimeError(f"No trading day on or before {date} for '{symbol}'.")

    last = hist.iloc[-1]
    return float(last["Close"]), hist.index[-1].date()


# --------------------------------------------------------------------------- #
# Calculation
# --------------------------------------------------------------------------- #
@dataclass
class Result:
    symbol: str
    shares: float
    acquired: dt.date
    sold: dt.date
    book_usd: float
    book_usd_estimated: bool
    book_rate: float
    book_rate_date: dt.date
    acb_cad: float
    proceeds_usd: float
    proceeds_usd_estimated: bool
    proceeds_rate: float
    proceeds_rate_date: dt.date
    proceeds_cad: float
    gain_cad: float


def compute(
    symbol: str,
    shares: float,
    acquired: dt.date,
    sold: dt.date,
    book_usd: Optional[float],
    proceeds_usd: Optional[float],
) -> Result:
    if shares <= 0:
        raise ValueError("Number of shares must be positive.")
    if sold < acquired:
        raise ValueError("Sale date is before acquisition date.")

    # Book value (ACB) in USD
    book_estimated = book_usd is None
    if book_estimated:
        price, _ = get_close_price_usd(symbol, acquired)
        book_usd = price * shares

    # Proceeds in USD
    proceeds_estimated = proceeds_usd is None
    if proceeds_estimated:
        price, _ = get_close_price_usd(symbol, sold)
        proceeds_usd = price * shares

    # FX legs converted at their own transaction-date rates
    book_rate, book_rate_date = get_usdcad_rate(acquired)
    proceeds_rate, proceeds_rate_date = get_usdcad_rate(sold)

    acb_cad = book_usd * book_rate
    proceeds_cad = proceeds_usd * proceeds_rate
    gain_cad = proceeds_cad - acb_cad

    return Result(
        symbol=symbol,
        shares=shares,
        acquired=acquired,
        sold=sold,
        book_usd=book_usd,
        book_usd_estimated=book_estimated,
        book_rate=book_rate,
        book_rate_date=book_rate_date,
        acb_cad=acb_cad,
        proceeds_usd=proceeds_usd,
        proceeds_usd_estimated=proceeds_estimated,
        proceeds_rate=proceeds_rate,
        proceeds_rate_date=proceeds_rate_date,
        proceeds_cad=proceeds_cad,
        gain_cad=gain_cad,
    )


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
def print_report(r: Result) -> None:
    def money(x: float) -> str:
        return f"{x:,.2f}"

    est = " (ESTIMATED from closing price - not filing-grade)"
    print()
    print(f"  Capital gains report for {r.shares:g} share(s) of {r.symbol}")
    print("  " + "-" * 64)
    print(f"  Acquired:            {r.acquired}")
    print(f"  Sold:                {r.sold}")
    print()
    print("  COST BASE (ACB)")
    print(f"    Book value (USD):  ${money(r.book_usd)}"
          f"{est if r.book_usd_estimated else ''}")
    print(f"    USD/CAD rate:      {r.book_rate:.4f}  (BoC {r.book_rate_date})")
    print(f"    ACB (CAD):         ${money(r.acb_cad)}")
    print()
    print("  PROCEEDS")
    print(f"    Proceeds (USD):    ${money(r.proceeds_usd)}"
          f"{est if r.proceeds_usd_estimated else ''}")
    print(f"    USD/CAD rate:      {r.proceeds_rate:.4f}  (BoC {r.proceeds_rate_date})")
    print(f"    Proceeds (CAD):    ${money(r.proceeds_cad)}")
    print()
    label = "CAPITAL GAIN" if r.gain_cad >= 0 else "CAPITAL LOSS"
    print(f"  {label} (CAD):  ${money(r.gain_cad)}")
    print()
    # 50% inclusion rate has been the standard rule. The 2024 proposal to raise it to
    # 66.67% above $250k was not enacted; verify the current rate for your tax year.
    print(f"  Note: at a 50% inclusion rate, taxable amount = ${money(r.gain_cad * 0.5)}.")
    print("        Verify the current inclusion rate for your tax year. Not tax advice.")
    print()

    if r.book_usd_estimated or r.proceeds_usd_estimated:
        inferred = []
        if r.book_usd_estimated:
            inferred.append("book value (ACB)")
        if r.proceeds_usd_estimated:
            inferred.append("proceeds")
        print("  " + "!" * 64)
        print(f"  WARNING: This capital gain/loss is an ESTIMATE.")
        print(f"  The {' and '.join(inferred)} was inferred from daily closing "
              f"price(s),")
        print("  not your actual trade confirmations, so it ignores your real fill")
        print("  price, commissions, and any corporate actions. Do not use this")
        print("  figure for a tax filing. Re-run with --book-usd / --proceeds-usd.")
        print("  " + "!" * 64)
        print()


# --------------------------------------------------------------------------- #
# CSV batch processing
# --------------------------------------------------------------------------- #
CSV_COLUMNS = ["symbol", "shares", "acquired", "sold", "book_usd", "proceeds_usd"]


def _opt_float(value: Optional[str]) -> Optional[float]:
    """Parse an optional numeric CSV cell; blank/missing -> None."""
    if value is None:
        return None
    value = value.strip()
    if value == "":
        return None
    return float(value)


OUTPUT_COLUMNS = [
    "symbol", "shares", "acquired", "sold",
    "book_usd", "proceeds_usd",
    "book_rate", "acb_cad", "proceeds_rate", "proceeds_cad",
    "gain_cad", "estimated", "error",
]


def default_out_path(in_path: str) -> str:
    stem, _ = os.path.splitext(in_path)
    return f"{stem}_cad.csv"


def _result_to_row(input_row: dict, r: Optional[Result], error: str) -> dict:
    """Build one output-CSV row, preserving input cells and adding computed ones."""
    if r is not None:
        return {
            "symbol": r.symbol,
            "shares": f"{r.shares:g}",
            "acquired": r.acquired.isoformat(),
            "sold": r.sold.isoformat(),
            "book_usd": f"{r.book_usd:.2f}",
            "proceeds_usd": f"{r.proceeds_usd:.2f}",
            "book_rate": f"{r.book_rate:.4f}",
            "acb_cad": f"{r.acb_cad:.2f}",
            "proceeds_rate": f"{r.proceeds_rate:.4f}",
            "proceeds_cad": f"{r.proceeds_cad:.2f}",
            "gain_cad": f"{r.gain_cad:.2f}",
            "estimated": "yes" if (r.book_usd_estimated or r.proceeds_usd_estimated)
                         else "no",
            "error": "",
        }
    # Failed row: echo back whatever input we have, leave computed blank, note error.
    return {
        "symbol": (input_row.get("symbol") or "").strip(),
        "shares": (input_row.get("shares") or "").strip(),
        "acquired": (input_row.get("acquired") or "").strip(),
        "sold": (input_row.get("sold") or "").strip(),
        "book_usd": (input_row.get("book_usd") or "").strip(),
        "proceeds_usd": (input_row.get("proceeds_usd") or "").strip(),
        "book_rate": "", "acb_cad": "", "proceeds_rate": "",
        "proceeds_cad": "", "gain_cad": "", "estimated": "", "error": error,
    }


def write_output_csv(out_path: str, out_rows: list) -> None:
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(out_rows)


def process_csv(path: str, out_path: Optional[str] = None) -> int:
    """
    Read a CSV of transactions, print a report per row plus a portfolio total, and
    write an output CSV that repeats the input columns and adds:
      book_rate, acb_cad, proceeds_rate, proceeds_cad, gain_cad, estimated, error

    Required headers: symbol, shares, acquired, sold.
    Optional headers:  book_usd, proceeds_usd  (blank cells are inferred from price).
    A failing row is reported, skipped in the totals, and written to the output CSV
    with its computed fields blank and the reason in the `error` column.
    """
    if out_path is None:
        out_path = default_out_path(path)

    try:
        f = open(path, newline="", encoding="utf-8-sig")
    except OSError as exc:
        print(f"Error: cannot open CSV '{path}': {exc}", file=sys.stderr)
        return 1

    with f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            print("Error: CSV is empty.", file=sys.stderr)
            return 1

        # Normalize headers (lowercase, stripped) so minor variations still work.
        field_map = {name: name.strip().lower() for name in reader.fieldnames}
        normalized = set(field_map.values())
        missing = [c for c in ("symbol", "shares", "acquired", "sold")
                   if c not in normalized]
        if missing:
            print(f"Error: CSV is missing required column(s): {', '.join(missing)}.",
                  file=sys.stderr)
            print(f"Expected headers: {', '.join(CSV_COLUMNS)}", file=sys.stderr)
            return 1

        results = []
        errors = []
        out_rows = []
        for line_no, raw in enumerate(reader, start=2):  # row 1 is the header
            row = {field_map[k]: v for k, v in raw.items() if k in field_map}
            try:
                r = compute(
                    symbol=row["symbol"].strip().upper(),
                    shares=float(row["shares"]),
                    acquired=parse_date(row["acquired"].strip()),
                    sold=parse_date(row["sold"].strip()),
                    book_usd=_opt_float(row.get("book_usd")),
                    proceeds_usd=_opt_float(row.get("proceeds_usd")),
                )
            except (RuntimeError, ValueError, KeyError, AttributeError,
                    argparse.ArgumentTypeError) as exc:
                errors.append((line_no, str(exc)))
                out_rows.append(_result_to_row(row, None, str(exc)))
                continue
            results.append(r)
            out_rows.append(_result_to_row(row, r, ""))
            print_report(r)

    print_portfolio_summary(results, errors)

    try:
        write_output_csv(out_path, out_rows)
        print(f"  Wrote {len(out_rows)} row(s) with gain_cad to: {out_path}")
        print()
    except OSError as exc:
        print(f"Error: could not write output CSV '{out_path}': {exc}", file=sys.stderr)
        return 1

    return 0 if results else 1


def print_portfolio_summary(results, errors) -> None:
    def money(x: float) -> str:
        return f"{x:,.2f}"

    print()
    print("=" * 72)
    print("  PORTFOLIO SUMMARY")
    print("=" * 72)
    if not results:
        print("  No transactions processed successfully.")
    else:
        print(f"  {'Symbol':<8}{'Shares':>9}  {'Acquired':<11}{'Sold':<11}"
              f"{'Gain/Loss CAD':>16}  Est?")
        print("  " + "-" * 70)
        total = 0.0
        any_est = False
        for r in results:
            est = r.book_usd_estimated or r.proceeds_usd_estimated
            any_est = any_est or est
            total += r.gain_cad
            print(f"  {r.symbol:<8}{r.shares:>9g}  {str(r.acquired):<11}"
                  f"{str(r.sold):<11}{money(r.gain_cad):>16}  {'yes' if est else 'no'}")
        print("  " + "-" * 70)
        label = "NET CAPITAL GAIN" if total >= 0 else "NET CAPITAL LOSS"
        print(f"  {label} (CAD): ${money(total)}")
        print(f"  At a 50% inclusion rate, taxable amount = ${money(total * 0.5)}.")
        if any_est:
            print()
            print("  WARNING: rows marked Est?=yes had book value and/or proceeds")
            print("  inferred from closing prices. Those gains - and therefore the")
            print("  net total - are ESTIMATES, not filing-grade. Supply book_usd and")
            print("  proceeds_usd for those rows from your trade confirmations.")
    if errors:
        print()
        print(f"  {len(errors)} row(s) skipped due to errors:")
        for line_no, msg in errors:
            print(f"    line {line_no}: {msg}")
    print("=" * 72)
    print()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def parse_date(s: str) -> dt.date:
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Date must be YYYY-MM-DD, got '{s}'.")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description="Calculate Canadian capital gains in CAD on USD security sales. "
                    "Use --csv for a batch, or the single-transaction flags.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        epilog="CSV headers: symbol,shares,acquired,sold,book_usd,proceeds_usd "
               "(book_usd and proceeds_usd may be left blank to infer them).",
    )
    p.add_argument("--csv", help="Path to a CSV of transactions (one per row). "
                                 "When given, the single-transaction flags are ignored.")
    p.add_argument("--out-csv", help="Where to write the results CSV in --csv mode. "
                                     "Default: <input>_cad.csv next to the input.")
    p.add_argument("--symbol", help="Ticker, e.g. MSFT")
    p.add_argument("--shares", type=float, help="Number of shares sold")
    p.add_argument("--acquired", type=parse_date, help="Acquisition date, YYYY-MM-DD")
    p.add_argument("--sold", type=parse_date, help="Sale date, YYYY-MM-DD")
    p.add_argument("--book-usd", type=float, default=None,
                   help="Total book value (ACB) in USD for the shares sold. "
                        "If omitted, estimated from the closing price on --acquired.")
    p.add_argument("--proceeds-usd", type=float, default=None,
                   help="Total proceeds in USD. "
                        "If omitted, estimated from the closing price on --sold.")
    args = p.parse_args(argv)

    if args.csv:
        return process_csv(args.csv, args.out_csv)

    # Single-transaction mode: these four are required.
    required = {"--symbol": args.symbol, "--shares": args.shares,
                "--acquired": args.acquired, "--sold": args.sold}
    missing = [name for name, val in required.items() if val is None]
    if missing:
        p.error(f"the following arguments are required (or use --csv): "
                f"{', '.join(missing)}")

    try:
        r = compute(
            symbol=args.symbol.upper(),
            shares=args.shares,
            acquired=args.acquired,
            sold=args.sold,
            book_usd=args.book_usd,
            proceeds_usd=args.proceeds_usd,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print_report(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
