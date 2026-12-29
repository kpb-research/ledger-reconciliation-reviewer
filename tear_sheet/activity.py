"""Summarize validated FIFO transitions without matching fills a second time."""
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction as Q

from common import exact, fixed, require


def percentile(values, pct):
    ordered = sorted(values)
    i, remainder = divmod((len(ordered)-1)*pct, 100)
    delta = ordered[i+1]-ordered[i] if remainder else 0
    return ordered[i]+delta*Q(remainder, 100)


def distribution(m, key, label, values, unit, group, stats, basis, problem=None):
    """All inputs are integers or exact fractions. Never interpolate loss tails here."""
    for suffix in stats:
        name = key+"_"+suffix
        title = label+" · "+suffix
        method = basis
        if suffix in ("median", "p95", "p99"):
            method += " Linear interpolation at (N−1)p."
        if not values or problem:
            m.hold(name, title, problem or "Empty population.", unit, method, group=group,
                   status="blocked" if problem else "inapplicable")
            continue
        if suffix == "mean":
            value = sum(values, Q())/len(values)
        elif suffix == "max":
            value = max(values)
        else:
            value = percentile(values, {"median":50, "p95":95, "p99":99}[suffix])
        m.add(name, title, value, unit, method, group=group, fraction=True, digits=8)


@dataclass
class Campaign:
    symbol: str
    direction: str
    opened: datetime
    units: int = 0
    entries: int = 0
    outstanding: Q = Q()
    peak: Q = Q()
    gross: Q = Q()
    charges: Q = Q()
    seconds: int = 0
    closed: str = ""

    @property
    def net(self):
        return self.gross + self.charges

    def record(self):
        start = self.opened.isoformat().replace("+00:00", "Z")
        return dict(symbol=self.symbol, direction=self.direction, first_entry_utc=start,
                    last_exit_utc=self.closed, seconds=self.seconds, opening_fills=self.entries,
                    peak_entry_usd=fixed(self.peak), gross_usd=fixed(self.gross),
                    signed_charges_usd=fixed(self.charges), net_usd=fixed(self.net))


class Activity:
    def __init__(self, proxy):
        self.active = {}
        self.completed = []
        self.tickets = []
        self.fills = Counter()
        self.units = Counter()
        self.positions = self.lots = self.peak_positions = self.peak_lots = 0
        self.window = deque()
        self.window_entries = self.max_entries = self.max_fills = 0
        self.window_value = self.max_window_value = Q()
        self.daily_fills = Counter()
        self.daily_entry = Counter()
        self.by_symbol = Counter()
        self.proxy = proxy
        self.latest = {}
        self.proxy_states = []

    def observe(self, when, row, direction, before, after, lot_delta, exposure_delta,
                gross_delta, signed_charges, post_cash):
        symbol = row["symbol"]
        key = symbol, direction
        side = "long" if direction > 0 else "short"
        entered = after > before
        action = "open" if not before else "increase" if entered else "reduce"
        self.fills[side, action] += 1
        self.units[side, action] += abs(after-before)
        self.positions += int(not before)-int(not after)
        self.lots += lot_delta
        self.peak_positions = max(self.positions, self.peak_positions)
        self.peak_lots = max(self.lots, self.peak_lots)

        if key not in self.active:
            self.active[key] = Campaign(symbol, side, when)
        c = self.active[key]
        c.units += after-before
        c.entries += int(entered)
        c.outstanding += exposure_delta
        c.peak = max(c.peak, c.outstanding)
        c.gross += gross_delta
        c.charges += signed_charges
        if not c.units:
            require(c.outstanding == 0, "Unallocated entry notional at campaign close.")
            c.closed = row["utc"]
            c.seconds = int((when-c.opened).total_seconds())
            self.completed.append(self.active.pop(key))

        amount = exposure_delta if entered else Q()
        day = str(when.date())
        self.daily_fills[day] += 1
        if entered:
            self.daily_entry[day] += amount
            self.by_symbol[symbol] += amount
            self.tickets.append((row, side, amount, post_cash))
        self.window.append((when, amount))
        self.window_entries += int(entered)
        self.window_value += amount
        while (when-self.window[0][0]).total_seconds() > 300:
            _, removed = self.window.popleft()
            self.window_value -= removed
            self.window_entries -= int(removed > 0)
        self.max_window_value = max(self.max_window_value, self.window_value)
        self.max_entries = max(self.max_entries, self.window_entries)
        self.max_fills = max(self.max_fills, len(self.window))
        if self.proxy:
            self.latest[symbol] = (when, Q(row["price"]))
            gross = Q()
            age = stale = 0
            for book in self.active.values():
                marked, price = self.latest[book.symbol]
                gross += book.units*price
                age = max(age, int((when-marked).total_seconds()))
                stale += int(marked < when)
            self.proxy_states.append((row, gross, post_cash, age, stale))

    def summarize(self, m, entry, reconciled):
        group = "Position activity"
        for side in ("long", "short"):
            for action, label in [("open","first entries"), ("increase","increases"), ("reduce","reductions")]:
                key = side+"_"+action
                basis = "Classified by position direction before exit. Every partial execution counts once."
                m.add(key, side.title()+" "+label, self.fills[side,action], "fills",
                      basis, group=group, digits=0)
                m.add(key+"_units", side.title()+" "+label, self.units[side,action],
                      "contract units", "Whole units on those fills. No broker lot conversion.",
                      group=group, digits=0)
            m.add(side+"_entries", side.title()+" opening fills",
                  self.fills[side,"open"]+self.fills[side,"increase"], "fills",
                  "First entries and increases in that direction.", group=group, digits=0)
        m.add("exit_fills", "Exit fills", self.fills["long","reduce"]+self.fills["short","reduce"],
              "fills", "Long plus short reductions. Every partial or final reducing execution counts once.",
              group=group, digits=0)
        for k, title, value, unit, basis in [
                ("peak_positions", "Peak simultaneous positions", self.peak_positions, "IDs",
                 "Distinct position IDs with remaining quantity at the same instant."),
                ("peak_lots", "Peak outstanding entries", self.peak_lots, "opening fills",
                 "Concurrent FIFO entries with quantity left, including partially matched fills."),
                ("open_positions", "Reconstructed closing book", self.positions, "position IDs",
                 "After final event. Flat cutoffs required."),
                ("censored_campaigns", "Censored campaigns", len(self.active), "campaigns",
                 "Flat opening and closing required."),
                ("censored_episodes", "Censored episodes", int(bool(self.active)), "episodes",
                 "Account-wide flat boundaries required.")]:
            m.add(k, title, value, unit, basis, group=group, digits=0)
        if self.completed:
            m.add("linkage", "Position linkage", "Exact position IDs", "verified in input",
                  "One symbol per ID. All execution units matched FIFO and both boundaries flat. "
                  "No independent broker authentication.", group=group)
        else:
            m.hold("linkage", "Position linkage", "No executions to link.", "grade",
                   group=group, status="inapplicable")
        g = "Completed campaign distributions"
        for key, label, unit, series in [
                ("campaign_duration", "Elapsed time", "seconds", [c.seconds for c in self.completed]),
                ("campaign_entries", "Opening fills", "fills", [c.entries for c in self.completed]),
                ("campaign_peak", "Peak concurrent entry notional", "USD", [c.peak for c in self.completed])]:
            distribution(m, key, label, series, unit, g, ["median","p95"],
                         "Completed symbol-direction campaigns, first entry through final exit.")
        distribution(m, "campaign_net", "Net after charges", [c.net for c in self.completed],
                     "USD", g, ["median"], "Completed campaigns.")
        return dict(campaign_records=[c.record() for c in self.completed],
                    tickets=self.ticket_summary(m, reconciled),
                    symbols=self.concentration(m, entry),
                    proxy_marks=self.fill_proxy(m, reconciled))

    def ticket_summary(self, m, reconciled):
        g = "Opening tickets and pace"
        amounts = [amount for _, _, amount, _ in self.tickets]
        basis = "One observation per opening or increasing fill at its execution price."
        m.add("opening_tickets", "Opening tickets", len(amounts), "fills", basis, group=g, digits=0)
        distribution(m, "ticket_notional", "Entry notional", amounts, "USD", g,
                     ["mean","median","max","p99"], basis)
        problem = None
        if amounts and not reconciled:
            problem = "Reconcile the closing cash and all signed movements first."
        elif any(cash <= 0 for _, _, _, cash in self.tickets):
            problem = "Every opening ticket needs positive post-fill cash. No subset selected."
        leverage = []
        records = []
        for row, side, amount, cash in self.tickets:
            ratio = amount/cash if reconciled and cash > 0 else None
            if ratio is not None:
                leverage.append(ratio)
            records.append(dict(id=row["id"], utc=row["utc"], symbol=row["symbol"], direction=side,
                                entry_usd=fixed(amount), post_cash_usd=fixed(cash) if reconciled else None,
                                entry_over_cash_exact=exact(ratio) if ratio is not None else None,
                                status="computed" if ratio is not None else "blocked",
                                reason="" if ratio is not None else "Requires positive reconciled post-fill cash."))
        distribution(m, "ticket_leverage", "Entry / post-fill cash", leverage, "×", g,
                     ["median","p95","max"], basis+" Post-fill cash includes that fill’s charges.", problem)
        for key, title, value, unit in [
                ("window_entry", "Peak entry notional in 300 s", self.max_window_value, "USD"),
                ("window_entries", "Most opening fills in 300 s", self.max_entries, "fills"),
                ("window_fills", "Most executions in 300 s", self.max_fills, "fills")]:
            m.add(key, title, value, unit, "Maximum across inclusive UTC windows [t−300 s, t].",
                  group=g, digits=2 if unit == "USD" else 0)
        for k, title, counts, unit in [
                ("daily_entry", "Peak daily entry notional", self.daily_entry, "USD"),
                ("busiest", "Busiest execution day", self.daily_fills, "fills")]:
            if counts:
                day = max(counts, key=counts.get)
                m.add(k, title, counts[day], unit, day+" UTC. Earliest day in a tie.",
                      group=g, digits=2 if unit == "USD" else 0)
            else:
                m.hold(k, title, "No execution days.", unit, group=g, status="inapplicable")
        return records

    def concentration(self, m, entry):
        g = "Opening tickets and pace"
        if not entry:
            m.hold("top_five_share", "Top five symbols", "No entry turnover.", "share",
                   group=g, status="inapplicable")
            return []
        top = sorted(self.by_symbol.items(), key=lambda pair: (-pair[1],pair[0]))[:5]
        m.add("top_five_share", "Top five symbols", sum(x for _,x in top)/entry, "share",
              f"Up to five largest symbols ({len(top)} here) / one-way turnover. Alphabetical tiebreak.",
              group=g, fraction=True, digits=8)
        return [dict(symbol=symbol, entry_usd=fixed(x), turnover_share=fixed(x/entry, 8),
                     share_exact=exact(x/entry)) for symbol,x in top]

    def fill_proxy(self, m, reconciled):
        g = "Latest-fill illustration"
        records = []
        if not self.proxy:
            reason = "Requires accept_latest_fill_proxy set to true. Every earlier price counts as stale."
        elif not self.proxy_states:
            reason = "No fills in this period."
        else:
            reason = "Requires positive reconciled cash after every fill."
        peak = Q()
        valid = bool(self.proxy_states)
        for row, gross, cash, age, stale in self.proxy_states:
            ratio = gross/cash if reconciled and cash > 0 else None
            if ratio is None:
                valid = False
            else:
                peak = max(peak, ratio)
            records.append(dict(id=row["id"], utc=row["utc"], gross_usd=fixed(gross),
                                oldest_price_seconds=age, stale_symbol_directions=stale,
                                price_warning="Stale earlier price" if stale else "",
                                gross_over_cash_exact=exact(ratio) if ratio is not None else None,
                                status="hypothetical" if ratio is not None else "blocked",
                                reason="" if ratio is not None else "Requires positive reconciled post-fill cash."))
        basis = ("Post-fill quantities at this execution and earlier latest fills elsewhere. "
                 "Any earlier price is stale. No independent marks.")
        for key, title, value, unit, eligible in [
                ("proxy_gross", "Peak fill-price gross", max((x[1] for x in self.proxy_states), default=None),
                 "USD", bool(records)),
                ("proxy_age", "Oldest outstanding fill price", max((x[3] for x in self.proxy_states), default=None),
                 "seconds", bool(records)),
                ("proxy_leverage", "Peak fill-price gross / cash", peak, "×", valid)]:
            if eligible:
                m.add(key, title, value, unit, basis, group=g, status="hypothetical",
                      digits={"USD":2, "seconds":0, "×":8}[unit], fraction=(unit=="×"))
            else:
                m.hold(key, title, reason, unit, basis, group=g,
                       status="inapplicable" if self.proxy and not records else "blocked")
        return records
