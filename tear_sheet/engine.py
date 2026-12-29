"""Import analyze(input_dict), or run python3 -B engine.py examples/statement.json."""
import argparse
from decimal import Decimal, localcontext, DecimalException
import hashlib
import json
from pathlib import Path
import sys

from common import MAX_BYTES, SCHEMA, Invalid, require
from equity import analyze_equity
from fills import analyze_fills

MAX_FILE = 6*1024*1024
TABLES = {"positions": "Matched positions", "segments": "FIFO allocations",
          "flows": "External movements", "states": "Exposure and cash states",
          "daily": "Daily equity and returns", "rolling": "Trailing 252-day Sharpe",
          "campaign_records": "Completed campaigns by exit time", "tickets": "Opening fills",
          "symbols": "Top entry symbols by turnover", "replay": "Hypothetical capped cash path",
          "proxy_marks": "Hypothetical latest-fill prices and exposure"}
NOTICE = ("Fictional evidence • USD • local illustration only. This supplement is separate "
          "from the three-pair ledger reviewer. No verified performance or investment advice.")


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"),
                      allow_nan=False).encode("ascii")


def parse(raw):
    """Strict UTF-8 JSON. Reject duplicate keys, nonfinite values and float underflow."""
    def unique(items):
        out = {}
        for key, value in items:
            require(key not in out, "Duplicate JSON key. Keep only one value.")
            out[key] = value
        return out

    def finite(s):
        v = float(s)
        require(Decimal(s) == Decimal(str(v)), "Unsupported numeric precision. Check rates.")
        return v

    def reject(_):
        raise Invalid("Only finite numbers are supported.")

    require(len(raw) <= MAX_FILE, "File too large. Limit saved reports to 6 MiB.")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_float=finite,
                          parse_constant=reject)
    except Invalid:
        raise
    except json.JSONDecodeError as exc:
        raise Invalid(f"Check JSON at line {exc.lineno}, column {exc.colno}.") from None
    except (ValueError, RecursionError, DecimalException, OverflowError):
        raise Invalid("Check UTF-8 encoding, nesting and numeric limits.") from None


LEGACY = "kpb-fictional-tear-sheet/1"
V2 = "kpb-fictional-tear-sheet/2"
V3_FILLS = "kpb-fictional-tear-sheet/3"
# Project a fresh calculation onto the entire previous export schema. Never use
# the submitted field list as the authority for which fields to verify.
V1_METRICS = {
    "equity": frozenset("""
        days annual_periods start close early late wealth cumulative max_drawdown current_drawdown
        peak trough recovery volatility annual_volatility annual_geometric calmar annual_rf rf
        sharpe annual_sharpe annual_target target downside below omega sortino annual_sortino
        mean median best worst up down flat hit_rate gain_to_pain lag_1 lag_5 skew kurtosis
        jb jb_p var_95 cvar_95 var_99 cvar_99 benchmark mar source_rf positions
    """.split()),
    "fills": frozenset("""
        opening gross commission fee swap net external known_subtotal closing explained residual
        trade_count wins losses flat gain loss win_rate average_win average_loss expectancy payoff
        profit_factor fills duplicates segments campaigns episodes time_exposed one_way two_way
        peak_gross peak_leverage net_on_opening debits stress_net cap scale scaled_net mae mfe risk_r
        marked slippage capacity sustainable periodic
    """.split())
}


def legacy_result(result):
    require("accept_latest_fill_proxy" not in result["input"], "Unsupported v1 assumption.")
    old = {k: v for k, v in result.items() if k not in
           ("campaign_records", "tickets", "symbols", "proxy_marks", "replay", "rolling")}
    old["schema"] = LEGACY
    old["metrics"] = {k:v for k,v in result["metrics"].items() if k in V1_METRICS[result["kind"]]}
    if "cost_multiple" not in result["input"]:
        old["metrics"].pop("stress_net", None)
    return old


def saved_view(result, schema):
    """Validate older saves against their entire layout, then return the updated result."""
    if schema == LEGACY:
        return legacy_result(result)
    if schema == V2 or (schema == V3_FILLS and result["kind"] == "fills"):
        additions = {"linked_event_cash", "tail_ratio"}
        if schema == V2:
            additions.update(("exit_fills", "campaign_average_loss_magnitude"))
        metrics = {k: v for k, v in result["metrics"].items() if k not in additions}
        return result | {"schema": schema, "metrics": metrics}
    return result


def analyze(data):
    """Compute a new result, or verify every field of a previously saved result."""
    require(type(data) is dict, "Supply a single JSON object.")
    previous = data if "schema" in data else None
    if previous is not None:
        require(data.get("schema") in (SCHEMA, V3_FILLS, V2, LEGACY), "Check the version of the saved report.")
        data = data.get("input")
        require(type(data) is dict, "Saved report lacks its input.")
    try:
        canonical = encode(data)
        require(len(canonical) <= MAX_BYTES, "Limit the evidence input to 512 KiB.")
        # Detach caller-owned lists and dicts. The replay hash covers submitted facts,
        # never a previous result or a rounded display value.
        facts = parse(canonical)
        with localcontext() as ctx:
            ctx.prec = 70
            result = analyze_equity(facts) if "rows" in facts else analyze_fills(facts)
        result.update(schema=SCHEMA, input=facts,
                      input_sha256=hashlib.sha256(canonical).hexdigest(), notice=NOTICE)
        if previous is not None:
            expected = saved_view(result, previous["schema"])
            require(encode(expected) == encode(previous),
                    "Saved report differs from recalculation. Load original evidence instead.")
        return result
    except Invalid:
        raise
    except (ValueError, RecursionError, TypeError, DecimalException, OverflowError):
        raise Invalid("Check JSON value types, finite numbers and supported ranges.") from None


def report(result):
    """Portable UTF-8 report. All numbers come from the same result as the browser."""
    facts = result["input"]
    lines = ["KPB Quant Tear Sheet", result["notice"], "",
             result["kind"].upper()+" | "+result["status"].upper(), result["summary"],
             "Input SHA-256  "+result["input_sha256"],
             "Format  "+result["schema"], ""]
    if result["kind"] == "fills":
        lines.extend([facts["conventions"], "Single USD account. Position FIFO. "
                      "Entry exposure at fill boundaries. Signed costs in USD."])
    else:
        lines.extend([facts["calendar"], facts["flow_convention"],
                      "Daily return = (close − late) / (start + early) − 1. "
                      "Decimal returns, so 0.01 means 1%. No intraday inference."])
    groups = list(dict.fromkeys(item["group"] for item in result["metrics"].values()))
    for title in groups:
        lines.extend(["", title.upper(), "-"*len(title)])
        for key, item in result["metrics"].items():
            if item["group"] != title:
                continue
            display = "Unavailable" if item["value"] is None else f"{item['value']} {item['unit']}"
            if "exact" in item:
                display += "  ("+item["exact"]+" exact)"
            lines.extend([f"{item['label']}  |  {display}  |  {item['status']}  [{key}]",
                          "    "+" ".join(s for s in [item["basis"], item["reason"]] if s)])
    for key, title in TABLES.items():
        if key not in result:
            continue
        rows = result[key]
        lines.extend(["", f"{title.upper()}  ({len(rows)})", "-"*len(title)])
        if rows:
            columns = list(rows[0])
            lines.append("  |  ".join(columns))
            lines.extend("  |  ".join("Unavailable" if r[k] is None else str(r[k])
                                       for k in columns) for r in rows)
        else:
            lines.append("No records in this input.")
    return "\n".join(lines)+"\n"


def main():
    parser = argparse.ArgumentParser(description="KPB Quant Tear Sheet • offline fictional analysis")
    parser.add_argument("case", type=Path, help="UTF-8 JSON facts or a saved result")
    parser.add_argument("--report", action="store_true", help="write a human-readable report")
    args = parser.parse_args()
    try:
        with args.case.open("rb") as handle:
            result = analyze(parse(handle.read(MAX_FILE+1)))
        rendered = report(result) if args.report else json.dumps(result, indent=2)+"\n"
        sys.stdout.buffer.write(rendered.encode("utf-8"))
    except (OSError, Invalid) as exc:
        parser.exit(2, f"Cannot analyze. {exc}\n")


if __name__ == "__main__":
    main()
