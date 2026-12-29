"""Single-account USD linear round trips. Exact rational FIFO allocations."""
from collections import deque
from datetime import datetime
from fractions import Fraction as Q
import re

from activity import Activity
from common import Metrics, array, decimal, exact, fields, fixed, require

CONVENTIONS = (
    "Signed USD cash impacts. Commission and fee debits are negative. Swap credits positive, "
    "debits negative. Commission, fees and swap are incremental to execution prices. "
    "USD 1 per price point per unit. Positions start and end flat. One unique position ID "
    "is one economic round trip. No other cash events, tax, interest, FX or mark-to-market "
    "items. No periodic equity series."
)
COSTS = ("commission", "fee", "swap")


def timestamp(value):
    require(type(value) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value),
        "Use a UTC timestamp like 2025-01-01T00:00:00Z.")
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        require(False, "Check the UTC calendar date and time.")


def identifier(item, key):
    name = item[key]
    require(type(name) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}", name),
            f"Use a short ASCII {key} with letters, digits, dot, underscore or dash.")
    return name


def ordered(data):
    start, end = map(timestamp, [data["start_utc"], data["end_utc"]])
    require(start < end, "The closing cutoff must follow the opening cutoff.")
    events, seen, duplicates = [], {}, []
    for kind, schema in [("fills", "id position symbol side units price commission fee swap utc"),
                         ("external_movements", "id utc amount")]:
        last = None
        for row in array(data, kind, 1000):
            fields(row, schema, "" if kind == "fills" else "classification", kind)
            name = identifier(row, "id")
            if name in seen:
                require(seen[name] == (kind, row) and
                        (kind != "fills" or type(row["units"]) is int),
                        f"{name} has conflicting records. Resolve the ID.")
                duplicates.append(name)
                continue
            seen[name] = kind, row
            when = timestamp(row["utc"])
            require(start <= when <= end, f"{name} is outside statement coverage.")
            require(last is None or when > last, f"Order {kind} by distinct increasing UTC instants.")
            last = when
            events.append((when, kind, row))
    events.sort(key=lambda e: e[0])
    require(len({e[0] for e in events}) == len(events),
            "Movement and fill at the same instant. Resolve their order before replay.")
    return events, duplicates


def trades(metrics, results, campaigns=False):
    g = "Completed campaigns" if campaigns else "Closed positions"
    prefix = "campaign_" if campaigns else ""
    population = "campaigns" if campaigns else "positions"
    scope = ("Completed symbol-direction campaigns, after costs" if campaigns else
             "Completed position IDs, after costs")
    n, w, d = len(results), sum(x > 0 for x in results), sum(x < 0 for x in results)
    gain = sum((x for x in results if x > 0), Q())
    loss = -sum((x for x in results if x < 0), Q())
    for key, label, value in [("trade_count", "Round trips", n), ("wins", "Winners", w),
                              ("losses", "Losers", d), ("flat", "Flat", n-w-d)]:
        metrics.add(prefix+key, label, value, population, scope,
                    group=g, digits=0)
    metrics.add(prefix+"gain", "Total gain", gain, "USD", "Sum of positive net outcomes", group=g)
    metrics.add(prefix+"loss", "Loss magnitude", loss, "USD", "Absolute sum of negative net outcomes", group=g)
    if campaigns:
        metrics.add("campaign_signed_loss", "Signed losses", -loss, "USD",
                    "Sum of negative campaign net outcomes", group=g)
        label = "Average loss magnitude"
        basis = "Absolute sum of negative campaign net outcomes / losing campaigns."
        if d:
            metrics.add("campaign_average_loss_magnitude", label, loss/d, "USD", basis,
                        group=g, digits=8, fraction=True)
        else:
            metrics.hold("campaign_average_loss_magnitude", label,
                         "No losing campaigns." if n else "No completed campaigns.",
                         "USD", basis, group=g, status="inapplicable")
    elif gain:
        metrics.add("largest_win_share", "Largest winning position", max(results)/gain, "share",
                    "Largest net win / total positive net outcomes", group=g, digits=8, fraction=True)
    else:
        metrics.hold("largest_win_share", "Largest winning position", "No positive position outcomes.",
                     "share", group=g, status="inapplicable")
    for key, label, num, den, unit, basis in (
            ("win_rate", "Win rate", Q(100*w), n, "%", "Winners / all positions including flats"),
            ("average_win", "Average win", gain, w, "USD", "Gain / winners"),
            ("average_loss", "Average loss", -loss, d, "USD", "Signed loss / losers"),
            ("expectancy", "Expectancy", gain-loss, n, "USD", "Net / all positions including flats"),
            ("payoff", "Payoff", gain*d, loss*w, "ratio", "Average win / absolute average loss"),
            ("profit_factor", "Profit factor", gain, loss, "ratio", "Gain / loss magnitude")):
        basis = basis.replace("positions", population)
        if den:
            metrics.add(prefix+key, label, num/den, unit, basis, group=g, digits=8, fraction=True)
        else:
            reason = (f"No completed {population}." if not n else
                      "Requires both winners and losers." if key == "payoff" else
                      "No winners." if key == "average_win" else "No losses. Zero denominator.")
            metrics.hold(prefix+key, label, reason, unit, basis, group=g, status="inapplicable")


def scaling(m, data, states, bridge_ok, net):
    """Find the largest attained scale. Never round a binding scale up."""
    g = "Hypothetical exposure cap"
    if "exposure_cap" not in data:
        require("accept_linear_scaling" not in data, "Specify the exposure cap.")
        m.hold("scale", "Exposure cap scale", "Requires a cap and explicit linear scaling consent.")
        return
    c = decimal(data["exposure_cap"], "exposure_cap", 8)
    require(c > 0 and data.get("accept_linear_scaling") is True,
            "A positive exposure cap requires accept_linear_scaling set to true.")
    m.add("cap", "Declared cap", c, "× balance", "Illustration only. Entry basis, fixed fills, "
          "proportional quantities and costs, no lot rounding.", group=g, status="assumed", digits=8)
    if not bridge_ok:
        m.hold("scale", "Exposure cap scale", "Resolve the observed cash bridge first.", group=g)
        return
    upper, binding = Q(1), "Unscaled upper bound"
    for event, b, p, gross in states:
        slope = gross - c*p
        if slope > 0 and c*b/slope <= upper:
            upper, binding = c*b/slope, event
        if p < 0:
            upper = min(upper, -b/p)
    scale = Q(exact(upper))
    if not (0 < scale <= 1 and all(
            b+scale*p > 0 and scale*gross <= c*(b+scale*p)
            for event, b, p, gross in states)):
        m.hold("scale", "Exposure cap scale", "No attained positive maximum satisfies all states.",
               group=g, status="inapplicable")
        return
    m.add("scale", "Exposure cap scale", scale, "×", "Use exact fraction. Bound at " + binding,
          group=g, digits=12, fraction=True, status="hypothetical")
    m.add("scaled_net", "Scaled net", scale*net, "USD", "Fixed external flows. Execution assumed.",
          group=g, fraction=True, status="hypothetical")
    return scale


def linked_cash(m, states, reconciled):
    key, label = "linked_event_cash", "Reconstructed linked realized cash return"
    basis = ("Synthetic event cash. Link post / pre cash at fills, neutral at isolated external movements. "
             "Reconstructed from signed events. No broker observation, equity or daily risk inference.")
    if not reconciled:
        m.hold(key, label, "Reconcile all movements and the observed closing balance.", "%", basis,
               group="Ledger")
        return
    if any(b+p <= 0 for _, b, p, _ in states):
        m.hold(key, label, "Opening and every event balance must be positive.", "%", basis,
               group="Ledger", status="inapplicable")
        return
    if len(states) < 2:
        m.hold(key, label, "No events to link.", "%", basis, group="Ledger", status="inapplicable")
        return
    # Fixed cash changes only at isolated, validated nonzero external events.
    # Keep exact ratios across each transfer, with no intermediate rounding.
    index = Q(1)
    for (_, fixed0, pnl0, _), (_, fixed1, pnl1, _) in zip(states, states[1:]):
        if fixed0 == fixed1:
            index *= (fixed1+pnl1)/(fixed0+pnl0)
    m.add(key, label, 100*(index-1), "%", basis, digits=12)


def replay(m, scale, states, has_flows):
    g = "Hypothetical exposure cap"
    basis = "Opening and every event. Fixed external flows affect raw cash. No daily equity inference."
    if scale is None:
        cause = m["scale"]["reason"]
        for k, label, unit in (
                ("scaled_drawdown", "Maximum raw cash drawdown", "%"),
                ("scaled_drawdown_usd", "Largest cash decline", "USD"),
                ("scaled_return", "Flow-free closing / opening − 1", "%")):
            m.hold(k, label, cause, unit, basis, group=g, status=m["scale"]["status"])
        return []
    rows = []
    peak = opening = states[0][1]
    worst = amount = Q()
    for event, b, p, _ in states:
        cash = b+scale*p
        peak = max(peak, cash)
        loss = peak-cash
        worst = max(worst, loss/peak)
        amount = max(amount, loss)
        rows.append(dict(event=event, scaled_cash_usd=fixed(cash, 8), cash_usd_exact=exact(cash),
                         drawdown_share=fixed(loss/peak, 12), drawdown_exact=exact(loss/peak)))
    m.add("scaled_drawdown", "Maximum raw cash drawdown", 100*worst, "%", basis,
          group=g, fraction=True, digits=8, status="hypothetical")
    m.add("scaled_drawdown_usd", "Largest cash decline", amount, "USD", basis,
          group=g, fraction=True, digits=8, status="hypothetical")
    if has_flows:
        m.hold("scaled_return", "Flow-free closing / opening − 1",
               "External movements affect raw closing cash, even when they sum to zero.",
               "%", basis, group=g, status="inapplicable")
    else:
        m.add("scaled_return", "Flow-free closing / opening − 1", 100*(cash/opening-1), "%",
              "Simulated event cash return without external movements. No annualization.",
              group=g, fraction=True, digits=8, status="hypothetical")
    return rows


def costs(m, data, net, opening, totals, debits, entry, results):
    g = "Costs and assumptions"
    gross_gains = sum((max(Q(), x) for x in results), Q())
    m.add("gross_gains", "Pre-cost gross gains", gross_gains, "USD",
          "Sum of positive gross outcomes across completed positions.", group=g)
    m.add("charges", "Signed charges", sum(totals.values()), "USD",
          "Commission + fees + swap, including credits.", group=g)
    burden = sum(debits.values())
    commission, financing = debits["commission"], debits["swap"]
    m.add("commission_debits", "Commission debits", commission, "USD", "Positive magnitude.", group=g)
    m.add("financing_debits", "Financing debits", financing, "USD", "Only negative swaps, absolute value.", group=g)
    m.add("credits", "Financing credits", financing+totals["swap"], "USD",
          "Sum of positive swaps. Excluded from the debit burden.", group=g)
    for key, label, numerator, denominator, unit, basis in [
            ("commission_bps", "Commission / entries", 10000*commission, entry, "bp",
             "Debit commission × 10,000 / positive one-way turnover."),
            ("cost_ratio", "Debit burden / gross gains", burden, gross_gains, "ratio",
             "All debit costs / sum of positive pre-cost position outcomes.")]:
        if denominator:
            m.add(key, label, numerator/denominator, unit, basis, group=g, fraction=True, digits=8)
        else:
            m.hold(key, label, "Zero denominator.", unit, basis, group=g, status="inapplicable")
    if "cost_multiple" not in data:
        for key, label, unit in [("cost_multiple","Declared cost multiple","×"),
                                 ("stress_drag","Incremental cost drag","USD"),
                                 ("stress_net","Cost sensitivity","USD"),
                                 ("stress_on_opening","Stressed net / opening","%")]:
            m.hold(key, label, "Supply cost_multiple to scale explicit debits only.", unit, group=g)
        return
    multiple = decimal(data["cost_multiple"], "cost_multiple", 4)
    require(multiple >= 0, "A cost multiplier must be nonnegative.")
    drag = (multiple-1)*burden
    m.add("cost_multiple", "Declared cost multiple", multiple, "×", "Fixed fills and credits.",
          status="assumed", group=g, digits=4)
    m.add("stress_drag", "Incremental cost drag", drag, "USD", "(Multiple − 1) × debit burden.",
          status="hypothetical", group=g, digits=6)
    m.add("stress_net", "Cost sensitivity", net-drag, "USD",
          f"{fixed(multiple,4)}× explicit debits, unchanged fills and credits.",
          status="hypothetical", group="Activity and exposure", digits=6)
    if opening > 0:
        m.add("stress_on_opening", "Stressed net / opening", 100*(net-drag)/opening, "%",
              "After incremental cost drag. Cash diagnostic only. External flows excluded from net.",
              status="hypothetical", group=g, digits=8, fraction=True)
    else:
        m.hold("stress_on_opening", "Stressed net / opening", "Opening cash must be positive.",
               "%", group=g, status="inapplicable")


def analyze_fills(data):
    fields(data, "conventions currency start_utc end_utc opening statement_close fills "
           "external_movements", "exposure_cap accept_linear_scaling cost_multiple accept_latest_fill_proxy")
    require(data["currency"] == "USD" and data["conventions"] == CONVENTIONS,
            "Use the example USD convention exactly. Only flat boundaries and one USD per point are supported.")
    opening = decimal(data["opening"], "opening")
    closing = decimal(data["statement_close"], "statement_close")
    events, duplicates = ordered(data)
    positions, segments, completed, flows, unresolved = {}, [], [], [], []
    totals = dict.fromkeys(COSTS, Q())
    debits = dict.fromkeys(COSTS, Q())
    running = gross = entry = exit_value = flows_sum = Q()
    states = [("opening", opening, Q(), Q())]
    proxy_enabled = data.get("accept_latest_fill_proxy", False)
    require(type(proxy_enabled) is bool, "Use true or false for accept_latest_fill_proxy.")
    activity = Activity(proxy_enabled)
    episodes = fill_count = 0
    active_since = None
    seconds = 0
    for when, kind, r in events:
        name = r["id"]
        if kind == "external_movements":
            amount = decimal(r["amount"], name+" amount")
            label = r.get("classification")
            require(label is None or (type(label) is str and len(label) <= 48),
                    f"Check {name} classification.")
            admitted = (label == "deposit" and amount > 0) or (label == "withdrawal" and amount < 0)
            if admitted:
                flows_sum += amount
            else:
                unresolved.append(name)
            flows.append({"id": name, "utc": r["utc"], "amount": fixed(amount),
                          "classification": label if admitted else "unresolved"})
        else:
            fill_count += 1
            pos = identifier(r, "position")
            symbol = identifier(r, "symbol")
            qty = r["units"]
            require(type(qty) is int and 0 < qty <= 10**6, f"{name} needs 1–1000000 whole units.")
            price = decimal(r["price"], name+" price")
            require(price > 0 and r["side"] in ("BUY", "SELL"),
                    f"{name} needs a positive price and BUY or SELL.")
            side = 1 if r["side"] == "BUY" else -1
            charges = {k: decimal(r[k], name+" "+k) for k in COSTS}
            require(charges["commission"] <= 0 and charges["fee"] <= 0,
                    f"{name} commission and fees are signed debits.")
            for k, x in charges.items():
                totals[k] += x
                debits[k] += max(Q(), -x)
            if pos not in positions:
                positions[pos] = dict(symbol=symbol, direction=side, utc=r["utc"], lots=deque(),
                                      qty=0, volume=0, entry=Q(), exit=Q(), gross=Q(), net_cost=Q())
            p = positions[pos]
            require(p["symbol"] == symbol and "closed" not in p,
                    f"{pos} must identify a single round trip on one symbol.")
            p["net_cost"] += sum(charges.values())
            before, lot_count = p["qty"], len(p["lots"])
            old_running, old_gross = running, gross
            if p["direction"] == side:
                if not activity.active:
                    active_since = when
                p["lots"].append([name, qty, price, {k: x/qty for k, x in charges.items()}])
                p["qty"] += qty
                p["volume"] += qty
                p["entry"] += price*qty
                entry += price*qty
                running += price*qty
            else:
                require(qty <= p["qty"], f"{name} crosses flat. Split any reversal into distinct round trips.")
                p["qty"] -= qty
                p["exit"] += price*qty
                exit_value += price*qty
                remaining = qty
                while remaining:
                    lot = p["lots"][0]
                    size = min(lot[1], remaining)
                    diff = p["direction"] * (price-lot[2]) * size
                    allocated = {k: size*(lot[3][k]+charges[k]/qty) for k in COSTS}
                    segments.append({"position": pos, "entry": lot[0], "exit": name, "units": size,
                                     "entry_usd": fixed(lot[2]), "exit_usd": fixed(price),
                                     "gross_usd": fixed(diff),
                                     **{k+"_usd_exact": exact(x) for k, x in allocated.items()},
                                     "net_usd_exact": exact(diff+sum(allocated.values()))})
                    p["gross"] += diff
                    gross += diff
                    running -= size*lot[2]
                    remaining -= size
                    lot[1] -= size
                    if not lot[1]:
                        p["lots"].popleft()
                if not p["qty"]:
                    p["closed"] = r["utc"]
                    completed.append({"id": pos, "symbol": symbol,
                                      "side": "long" if p["direction"] == 1 else "short",
                                      "opened": p["utc"], "closed": p["closed"], "units": p["volume"],
                                      "entry_vwap": fixed(p["entry"]/p["volume"], 6),
                                      "exit_vwap": fixed(p["exit"]/p["volume"], 6),
                                      "gross_usd": fixed(p["gross"]), "costs_usd": fixed(p["net_cost"]),
                                      "net_usd": fixed(p["gross"]+p["net_cost"])})
            activity.observe(when, r, p["direction"], before, p["qty"], len(p["lots"])-lot_count,
                             running-old_running, gross-old_gross, sum(charges.values()),
                             opening+flows_sum+gross+sum(totals.values()))
            if not activity.active:
                episodes += 1
                seconds += int((when-active_since).total_seconds())
        states.append((name, opening+flows_sum, gross+sum(totals.values()), running))
    require(not activity.active, "Open inventory contradicts flat boundaries. Supply the missing exits or a complete period.")
    net = gross+sum(totals.values())
    results = [p["gross"]+p["net_cost"] for p in positions.values()]
    fifo_net = sum((Q(s["net_usd_exact"]) for s in segments), Q())
    campaign_results = [c.net for c in activity.completed]
    require(sum(campaign_results) == net and sum(c.gross for c in activity.completed) == gross
            and sum(activity.by_symbol.values()) == entry and activity.positions == activity.lots == 0,
            "Campaigns, activity and FIFO ledger disagree.")
    require(running == 0 and sum(results) == net and fifo_net == net and all(
        sum(Q(s[k+"_usd_exact"]) for s in segments) == totals[k] for k in COSTS),
        "Allocation failed. Check fill and position identity.")
    m = Metrics()
    m.add("opening", "Opening cash", opening, "USD", data["start_utc"]+" before events")
    m.add("gross", "Gross P&L", gross, "USD", "Signed FIFO realized price change × units")
    for k in COSTS:
        m.add(k, k.capitalize(), totals[k], "USD", "Signed cash effect, counted once")
    m.add("net", "Net P&L", net, "USD", "Gross + commission + fee + swap")
    if unresolved:
        m.hold("external", "Classified movements", "Confirm sign and classification of every movement.",
               "USD", group="Ledger")
        m.add("known_subtotal", "Admitted subtotal", flows_sum, "USD",
              "Partial sum only. Excludes unresolved events.")
    else:
        m.add("external", "Classified movements", flows_sum, "USD",
              "Admitted deposits and withdrawals.")
    m.add("closing", "Statement close", closing, "USD", data["end_utc"]+" after events")
    explained = opening+net+flows_sum
    residual = closing-explained
    if unresolved:
        reason = "Confirm deposit or withdrawal and sign for " + ", ".join(unresolved)
        for k, title in [("explained", "Explained close"), ("residual", "Unexplained residual")]:
            m.hold(k, title, reason, "USD", group="Ledger")
        status, summary = "blocked", reason
    else:
        m.add("explained", "Explained close", explained, "USD", "Opening + net + classified movements")
        m.add("residual", "Unexplained residual", residual, "USD",
              "Statement close − explained close. Positive means statement is higher.")
        status = "reconciled" if not residual else "unresolved"
        summary = ("Cash reconciles to the cent. Review position outcomes separately." if not residual else
                   f"Statement is USD {fixed(abs(residual))} {'above' if residual > 0 else 'below'} "
                   "explained cash. Inspect the original events before changing the balance.")
    m.add("fifo_net", "Aggregate FIFO net", fifo_net, "USD",
          "Exact allocated net across all matched segments. Reconciles to positions and campaigns.")
    trades(m, results)
    trades(m, campaign_results, campaigns=True)
    group = "Activity and exposure"
    for k, title, value, basis in (
        ("events", "Admitted events", len(events)-len(unresolved), "Executions and classified movements after deduplication"),
        ("unresolved_movements", "Unclassified movements", len(unresolved), "Excluded from admitted count. Cash bridge on hold if present."),
        ("fills", "Fills", fill_count, "Admitted executions"),
        ("duplicates", "Duplicate deliveries", len(duplicates), "Identical event IDs counted once"),
        ("segments", "FIFO segments", len(segments), "Matched entry and exit portions"),
        ("campaigns", "Campaigns", len(activity.completed), "Symbol and direction, flat to flat"),
        ("episodes", "Episodes", episodes, "Account across symbols, flat to flat")):
        m.add(k, title, value, "count", basis, group=group, digits=0)
    span = int((timestamp(data["end_utc"])-timestamp(data["start_utc"])).total_seconds())
    m.add("time_exposed", "Time in market", Q(seconds*100, span), "%", "Any open position / UTC span",
          group=group, digits=6)
    m.add("one_way", "Entry turnover", entry, "USD", "Entry notional", group=group)
    m.add("two_way", "Two-way turnover", entry+exit_value, "USD", "Entry + exit notional", group=group)
    m.add("peak_gross", "Peak entry exposure", max(s[3] for s in states), "USD",
          "Maximum concurrent gross entry notional at event boundaries", group=group)
    if unresolved or residual or any(b+p <= 0 for _, b, p, _ in states):
        m.hold("peak_leverage", "Peak gross / balance", "Requires reconciled positive balances at each event.",
               group=group)
    else:
        proxy, event = max(((g/(b+p), e) for e,b,p,g in states), key=lambda x: x[0])
        m.add("peak_leverage", "Peak gross / balance", proxy, "×", "Concurrent entry basis at "+event+
              ". Charges booked at fill, gains on exit. Proxy only.", group=group, digits=8, fraction=True)
    if opening > 0:
        m.add("net_on_opening", "Net / opening", 100*net/opening, "%", "Cash diagnostic only",
              group=group, digits=8)
    else:
        m.hold("net_on_opening", "Net / opening", "Opening cash must be positive.", "%", group=group,
               status="inapplicable")
    m.add("debits", "Explicit debits", sum(debits.values()), "USD", "Absolute debit costs. Excludes credits.", group=group)
    reconciled = status == "reconciled"
    linked_cash(m, states, reconciled)
    details = activity.summarize(m, entry, reconciled)
    costs(m, data, net, opening, totals, debits, entry, [p["gross"] for p in positions.values()])
    scale = scaling(m, data, states, reconciled, net)
    details["replay"] = replay(m, scale, states, bool(flows))
    for key, title, why in [
            ("broker_lots", "Broker lot conversion", "Requires instrument-specific units per broker lot."),
            ("native", "Broker-native sections", "Requires original broker statement sections and field definitions."),
            ("submission", "Order submissions", "Requires order records and submission timestamps."),
            ("reference", "Reference leverage normalization", "Requires a declared reference leverage and sizing convention."),
            ("cash_path", "Daily balance distribution", "Dated consecutive balance closes required. Irregular events cannot substitute.")]:
        m.hold(key, title, why, "—")
    for k, title, reason in [
        ("mae", "MAE", "Requires an intraposition price path and a side, size and cost convention."),
        ("mfe", "MFE", "Requires an intraposition price path and a side, size and cost convention."),
        ("risk_r", "Initial-risk multiple", "Requires pre-entry stop and documented sizing risk."),
        ("marked", "Marked exposure", "Requires contemporaneous marks and a staleness policy."),
        ("slippage", "Slippage", "Requires contemporaneous decision prices."),
        ("capacity", "Liquidity capacity and maximum AUM", "Requires liquidity, execution limits and stress evidence."),
        ("sustainable", "Sustainable leverage", "Requires contract, margin, stress and forward evidence."),
        ("periodic", "Sharpe, Sortino, drawdown, Calmar, tails and autocorrelation",
         "Requires dated periodic equity. Cash balances and individual trades cannot establish returns.")]:
        m.hold(k, title, reason, unit="—")
    return dict(kind="fills", status=status, summary=summary, metrics=m, positions=completed,
                segments=segments, flows=flows, duplicate_ids=duplicates, **details,
                states=[dict(event=e, fixed_usd=None if unresolved else fixed(b), trading_usd=fixed(p),
                             exposure_usd=fixed(g)) for e,b,p,g in states])
