"""New layer. Integer-cent arithmetic over an explicitly bounded fictional ledger."""
import re
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from pathlib import Path

import verify as v

ROOT = Path(__file__).resolve().parent
SCENARIOS = ("withdrawal", "unclassified", "missing", "open", "gap", "no-loss")


class Invalid(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise Invalid(reason)


def read(name):
    return v.decode((ROOT / "cases" / f"{name}.json").read_bytes())


def scenario(name):
    require(name in SCENARIOS, "Unknown case")
    data = read("open" if name in ("open", "gap") else "withdrawal")
    if name == "unclassified":
        data["coverage"] = "partial"
    if name == "missing":
        data["opening"] = None
    if name == "gap":
        data["closing"] = "4093.37"
    if name == "no-loss":
        data["fills"][1]["exit"] = "34.00"
        data["closing"] = "3895.00"
    return data


def amount(value, label):
    require(type(value) is str and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,7})\.[0-9]{2}", value)
            and value != "-0.00", label + " needs a USD amount with two decimals (up to 8 whole digits)")
    return v.cents(value)


def usd(n):
    return None if n is None else ("-" if n < 0 else "") + f"{abs(n)//100}.{abs(n)%100:02d}"


def totals(values):
    gains = sum(max(n, 0) for n in values)
    loss = sum(max(-n, 0) for n in values)
    return dict(count=len(values), positive_cents=gains, absolute_negative_cents=loss,
                net_cents=gains-loss, pf=str(Fraction(gains, loss)) if loss else None)


def compute(data):
    require(type(data) is dict and set(data) ==
            {"currency", "opening", "closing", "coverage", "flows", "fills"},
            "Expected one synthetic ledger with six fields")
    require(data["currency"] == "USD" and data["coverage"] in ("complete", "partial"),
            "Only synthetic USD and complete or partial coverage are supported")
    opening = None if data["opening"] is None else amount(data["opening"], "Opening")
    close = amount(data["closing"], "Closing")
    flows = data["flows"]
    require(type(flows) is list and len(flows) <= 1, "At most one observed cash movement")
    observation = None
    if flows:
        item = flows[0]
        require(type(item) is dict and set(item) == {"id", "amount"} and item["id"] == "W1",
                "Expected W1 with an amount")
        observation = amount(item["amount"], "W1")
        require(observation < 0, "Only a negative posting is supported")
    complete = data["coverage"] == "complete"
    flow = (observation or 0) if complete else None
    require(type(data["fills"]) is list and len(data["fills"]) == 3, "Expected three round trips")
    trades = []
    available = opening
    for i, row in enumerate(data["fills"], 1):
        name = f"F{i}"
        require(type(row) is dict and set(row) == {"id", "entry", "exit", "units"}
                and row["id"] == name, "Keep F1 through F3 in order")
        units = row["units"]
        require(type(units) is int and 1 <= units <= 10000, name + " needs 1 to 10000 whole units")
        entry, exit_price = (amount(row[k], name+" "+k) for k in ("entry", "exit"))
        require(min(entry, exit_price) > 0, name+" prices must be positive")
        gain = units*(exit_price-entry)
        if available is not None:
            require(available >= units*entry, name+" requires more cash than available without leverage")
            available += gain
        trades.append(dict(id=name, net_cents=gain,
                           sha256=v.sha(v.canonical(row))))
    if available is not None and flow is not None:
        require(available + flow >= 0, "The withdrawal exceeds available cash")
    full = totals([t["net_cents"] for t in trades])
    net = full["net_cents"]
    change = None if opening is None else close - opening
    missing = []
    if opening is None:
        missing.append("BALANCE_ENDPOINTS")
    if flow is None:
        missing.append("FLOW_COVERAGE")
    explained = None if missing else opening + net + flow
    residual = None if missing else close - explained
    state = "UNKNOWN" if missing else ("MATCH" if residual == 0 else "UNEXPLAINED")
    rate = None
    if opening is not None and opening > 0:
        rate = str((Decimal(net*100) / opening).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    scope = None
    if observation is None:
        scope = "The saved profile requires one negative posting. No movement was entered."
    elif missing and opening is None and flow is None:
        scope = "The profile cannot combine two missing controls."
    elif missing:
        scope = ("Building a new archive requires the documented, balanced case. "
                 "No companion is inferred from incomplete input.")
    elif residual != 0:
        scope = "The saved profile rejects a nonzero residual. The closing observation was kept."
    return dict(status=state, reasons=missing, observation_cents=observation, flow_cents=flow,
                change_cents=change, explained_cents=explained, residual_cents=residual,
                opening_cents=opening, closing_cents=close, return_pct=rate, trades=trades,
                fills_sha256=v.sha(v.canonical(data["fills"])), full=full, build_limit=scope)
