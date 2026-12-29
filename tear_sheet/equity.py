"""Flow-adjusted daily diagnostics using the supplied fictional USD equity path."""
from datetime import date
from decimal import Decimal as D, ROUND_CEILING
from statistics import median

from common import Metrics, array, decimal, fields, fixed, require

FLOW = ("USD signed cash. Positive deposit, negative withdrawal. Start before early flows, "
        "close after late flows. All fees already reflected in closing equity.")
CALENDAR = "calendar days, UTC, no omitted dates"


def rate(data, key):
    raw = data.get(key)
    if raw is None:
        return None
    require(type(raw) in (float, int) and D("-1") < D(str(raw)) <= 10,
            f"{key} must be a JSON number above −1 and at most 10.")
    result = D(str(raw))
    require(result == 0 or abs(result) >= D("1e-12"), "Use rates of at least 1e-12 or explicit zero.")
    return result


def mean(series):
    return sum(series) / len(series)


def centered(series):
    if min(series) == max(series):
        return [D(0)] * len(series)
    center = mean(series)
    return [r-center for r in series]


def path(data):
    records = array(data, "rows", 2500)
    require(len(records) >= 2, "Supply at least two consecutive daily equity observations.")
    wealth = peak = D(1)
    worst = D(0)
    high = bottom = top = recovered = None
    prev_day = prior = None
    daily, series, drawdowns = [], [], []
    for i, row in enumerate(records):
        fields(row, "date start close early late", place=f"day {i+1}")
        try:
            day = date.fromisoformat(row["date"])
        except (TypeError, ValueError):
            require(False, f"Day {i+1} needs a valid YYYY-MM-DD date.")
        require(day.isoformat() == row["date"] and
                (prev_day is None or (day-prev_day).days == 1),
                f"Day {i+1} needs the next UTC calendar date. No gaps or duplicates.")
        keys = ("start", "early", "late", "close")
        for k in keys:
            decimal(row[k], f"{day} {k}")
        start, early, late, close = (D(row[k]) for k in keys)
        require(prior is None or start == prior, f"{day} opening must equal the prior close.")
        require(start > 0 and close > 0 and start+early > 0 and close-late > 0,
                f"{day} has nonpositive equity or adjusted value. Cannot link across exhaustion.")
        ratio = (close-late)/(start+early)
        r = ratio-1
        wealth *= ratio
        require(D("1e-18") <= wealth <= D("1e18"), f"{day} wealth outside supported scale.")
        # Neutralize only compounding noise at an otherwise identical high.
        if abs(wealth/peak-1) < D("1e-54"):
            wealth = peak
        if high is None:
            high = f"Open {day}"
        if wealth >= peak:
            high, peak = str(day), wealth
            if bottom and not recovered:
                recovered = str(day)
        drawdown = 1-wealth/peak
        if drawdown-worst > D("1e-54"):
            top, bottom, worst, recovered = high, str(day), drawdown, None
        daily.append({"date": str(day), "start": row["start"], "early": row["early"],
                      "late": row["late"], "close": row["close"], "return": fixed(r,18),
                      "index": fixed(wealth,18), "drawdown": fixed(drawdown,18)})
        series.append(r)
        drawdowns.append(drawdown)
        prev_day, prior = day, close
    return daily, series, wealth, worst, -drawdown, top, bottom, recovered, drawdowns


def drawdown_profile(m, daily, drawdowns, wealth, worst, high, bottom, recovered):
    """Use unrounded closing drawdowns. Opening precedes the first full daily interval."""
    group = "Drawdown profile"
    n = len(drawdowns)
    basis = f"All {n} UTC closes including highs. Opening index 1 excluded from the average."
    for key, label, value in (
            ("ulcer", "Ulcer index", mean([d*d for d in drawdowns]).sqrt()),
            ("pain", "Pain index", mean(drawdowns)),
            ("underwater_share", "Underwater closes", D(sum(d > 0 for d in drawdowns))/n)):
        m.add(key, label, 100*value, "%", basis, group=group, digits=14)
    # Every adjacent pair has passed the one-calendar-day check in path().
    high_index = -1
    longest = 0
    for i, d in enumerate(drawdowns):
        if d or (i > 0 and drawdowns[i-1]):
            longest = max(longest, i-high_index)
        if not d:
            high_index = i
    m.add("longest_underwater", "Longest underwater duration", longest, "calendar days",
          "High to first recovery or cutoff. Equal highs reset the clock. First open to close counts as one day.",
          group=group, digits=0)
    if worst:
        origin = date.fromisoformat(high.removeprefix("Open "))
        trough = date.fromisoformat(bottom)
        elapsed = (trough-origin).days + int(high.startswith("Open "))
        m.add("decline_days", "Peak to trough", elapsed, "calendar days",
              f"{high} to {bottom}. Includes the first daily interval if measured from opening.",
              group=group, digits=0)
        m.add("recovery_multiple", "Recovery multiple", (wealth-1)/worst, "ratio",
              "Linked cumulative return / positive maximum drawdown", group=group, digits=16)
    else:
        m.hold("decline_days", "Peak to trough", "No drawdown.", "calendar days",
               group=group, status="inapplicable")
        m.hold("recovery_multiple", "Recovery multiple", "Zero maximum drawdown.",
               group=group, status="inapplicable")
    if recovered:
        elapsed = (date.fromisoformat(recovered)-trough).days
        m.add("recovery_days", "Trough to recovery", elapsed, "calendar days",
              f"{bottom} to {recovered}, first return to the preceding high.", group=group, digits=0)
    else:
        m.hold("recovery_days", "Trough to recovery",
               f"Unrecovered at {daily[-1]['date']}. Later closes required." if bottom else "No drawdown.",
               "calendar days", group=group, status="blocked" if bottom else "inapplicable")


def sign_profile(m, series):
    group = "Daily signs"
    up = [r for r in series if r > 0]
    down = [r for r in series if r < 0]
    if up or down:
        m.add("hit_nonflat", "Positive days / nonflat", D(len(up))/(len(up)+len(down)),
              "share", "Excludes all zero returns", group=group, digits=16)
    else:
        m.hold("hit_nonflat", "Positive days / nonflat", "All days flat.", "share",
               group=group, status="inapplicable")
    for sign, label, sample in [(1, "positive", up), (-1, "negative", down)]:
        run = longest = 0
        for r in series:
            run = run+1 if r*sign > 0 else 0
            longest = max(longest, run)
        m.add("longest_"+label, f"Longest {label} run", longest, "days",
              "Strict sign. Flat days break runs.", group=group, digits=0)
        if sample:
            m.add("mean_"+label, f"Mean {label} return", mean(sample), "daily return",
                  f"Signed mean on {len(sample)} {label} days", group=group, digits=16)
        else:
            m.hold("mean_"+label, f"Mean {label} return", f"No {label} days.",
                   "daily return", group=group, status="inapplicable")
    if up and down:
        m.add("daily_payoff", "Daily payoff", mean(up)/-mean(down), "ratio",
              "Mean positive return / absolute mean negative return", group=group, digits=16)
    else:
        m.hold("daily_payoff", "Daily payoff", "Requires both positive and negative days.",
               group=group, status="inapplicable")


def newey_west(m, series):
    group = "Technical sensitivity"
    n = len(series)
    if n < 3:
        m.hold("newey_west", "Newey–West mean statistic", "Requires at least 3 days.",
               "statistic", group=group)
        return
    x = centered(series)
    lags = min(3, n-1)
    variance = sum(v*v for v in x)/n
    for k in range(1, lags+1):
        covariance = sum(a*b for a, b in zip(x, x[k:]))/n
        variance += 2*(1-D(k)/(lags+1))*covariance
    if variance <= 0:
        m.hold("newey_west", "Newey–West mean statistic", "Requires positive long-run variance.",
               "statistic", group=group, status="inapplicable")
    else:
        m.add("newey_west", "Newey–West mean statistic", mean(series)/(variance/n).sqrt(),
              "statistic", f"Mean daily return / HAC standard error. Bartlett weights, {lags} lags, "
              "covariances divided by N. Descriptive only.", group=group, digits=16)


def rolling_sharpe(m, daily, series, rf):
    group = "Trailing estimates"
    label = "Latest daily Sharpe, 252 days"
    basis = "Trailing 252 adjacent UTC returns. Daily mean excess over assumed RF / sample SD, unannualized."
    missing_rate = "Supply annual_effective_rf. No implicit zero."
    rows = []
    for end in range(252, len(series)+1):
        window = series[end-252:end]
        row = dict(start_utc=daily[end-252]["date"], end_utc=daily[end-1]["date"],
                   daily_sharpe_ratio=None, status="blocked", reason=missing_rate)
        if rf is not None:
            sd = (sum(x*x for x in centered(window))/251).sqrt()
            if sd:
                row.update(daily_sharpe_ratio=fixed((mean(window)-rf)/sd, 16),
                           status="hypothetical", reason="")
            else:
                row.update(status="inapplicable", reason="Zero sample SD in this window.")
        rows.append(row)
    if rows:
        last = rows[-1]
        m.add("rolling_sharpe_252", label, last["daily_sharpe_ratio"], "ratio", basis,
              group=group, status=last["status"], reason=last["reason"])
    else:
        m.hold("rolling_sharpe_252", label, "Requires 252 consecutive days." +
               (" "+missing_rate if rf is None else ""), "ratio", basis, group=group)
    return rows


def tail_ratio(m, series):
    n = len(series)
    group, label = "Distribution", "Descriptive daily tail ratio"
    basis = ("Daily returns p95 / |p05|. Linear interpolation at (N−1)p, minimum 100 days. "
             "Separate from signed-loss VaR and CVaR.")
    if n < 100:
        m.hold("tail_ratio", label, "Requires at least 100 consecutive daily returns.",
               "ratio", basis, group=group)
        return
    ordered = sorted(series)

    def quantile(percent):
        i, remainder = divmod((n-1)*percent, 100)
        return ordered[i]+(ordered[i+1]-ordered[i])*remainder/100

    denominator = abs(quantile(5))
    if denominator:
        m.add("tail_ratio", label, quantile(95)/denominator, "ratio", basis, group=group, digits=16)
    else:
        m.hold("tail_ratio", label, "The interpolated fifth percentile is zero.", "ratio", basis,
               group=group, status="inapplicable")


def diagnostics(m, series):
    group = "Distribution"
    n = len(series)
    for k, title, value in (("mean", "Mean", mean(series)), ("median", "Median", median(series)),
                            ("best", "Best day", max(series)), ("worst", "Worst day", min(series))):
        m.add(k, title, value, "daily return", "Simple flow-adjusted returns", group=group, digits=16)
    wins = sum(r > 0 for r in series)
    losses = sum(r < 0 for r in series)
    for key, title, count in [("up", "Positive days", wins), ("down", "Negative days", losses),
                              ("flat", "Flat days", n-wins-losses)]:
        m.add(key, title, count, "days", "Compared with zero", group=group, digits=0)
    m.add("hit_rate", "Positive days / all", D(wins)/n, "share", "Flat days included", group=group, digits=16)
    pain = -sum(min(r, D(0)) for r in series)
    if pain:
        m.add("gain_to_pain", "Gain to pain", sum(series)/pain, "ratio",
              "Sum of all returns / absolute sum of losses", group=group, digits=16)
    else:
        m.hold("gain_to_pain", "Gain to pain", "No negative days.", group=group, status="inapplicable")
    for lag in (1, 5):
        label, key = f"Lag {lag} autocorrelation", f"lag_{lag}"
        if n < lag+2:
            m.hold(key, label, f"Requires at least {lag+2} observations.", group=group)
            continue
        a, b = centered(series[lag:]), centered(series[:-lag])
        den = (sum(x*x for x in a)*sum(y*y for y in b)).sqrt()
        if den:
            corr = sum(x*y for x,y in zip(a,b))/den
            m.add(key, label, corr, "correlation", f"Pearson on {n-lag} pairs", group=group, digits=16)
        else:
            m.hold(key, label, "Both paired samples require variation.", group=group, status="inapplicable")
    diffs = centered(series)
    m2 = mean([x*x for x in diffs])
    for key, title, minimum in [("skew", "Adjusted skewness", 3), ("kurtosis", "Adjusted excess kurtosis", 4),
                                ("jb", "Jarque–Bera", 8), ("jb_p", "JB p-value", 8)]:
        if n < minimum or not m2:
            m.hold(key, title, f"Requires {minimum} days and positive variance.", group=group,
                   status="blocked" if n < minimum else "inapplicable")
            continue
        if key == "skew":
            skew = D(n*(n-1)).sqrt()/(n-2)*mean([x**3 for x in diffs])/(m2*m2.sqrt())
            value = skew
        elif key == "kurtosis":
            kurt = (n-1)*((n+1)*(mean([x**4 for x in diffs])/m2**2-3)+6)/((n-2)*(n-3))
            value = kurt
        else:
            jb = n*(skew**2+kurt**2/4)/6
            value = jb if key == "jb" else (-jb/2).exp()
        if key == "jb_p" and value < D("1e-15"):
            value = "<0.000000000000001"
        m.add(key, title, value, "statistic" if key != "jb_p" else "probability",
              "Adjusted sample moments. Descriptive only.", group=group, digits=16)
    losses = sorted(-r for r in series)
    for pct, minimum in [(95,100), (99,500)]:
        for kind in ("VaR", "CVaR"):
            key, title = f"{kind.lower()}_{pct}", f"{kind} {pct}%"
            if n < minimum:
                m.hold(key, title, f"Requires at least {minimum} daily observations.",
                       "daily loss", group=group)
                continue
            mass = D(n*(100-pct))/100
            if kind == "VaR":
                rank = int((n-mass).to_integral_value(rounding=ROUND_CEILING))
                value, basis = losses[rank-1], f"Signed loss −r, ascending rank {rank}"
            else:
                # Boundary ties all have identical loss. Their total allocated mass is exact.
                j = int(mass)
                value = (sum(losses[-j:]) + (mass-j)*losses[-j-1])/mass
                basis = f"Mean worst {mass} observation equivalents. Boundary ties prorated."
            m.add(key, title, value, "daily loss", basis, group=group, digits=16)


def analyze_equity(data):
    fields(data, "fictional frequency calendar currency A flow_convention rows",
           "annual_effective_rf annual_effective_target approve_same_window")
    require(data["fictional"] is True and data["frequency"] == "daily" and
            data["calendar"] == CALENDAR and data["currency"] == "USD" and
            data["flow_convention"] == FLOW, "Use the fictional daily UTC equity convention exactly.")
    a = data["A"]
    require(type(a) is int and a in (365, 366), "Declare 365 or 366 periods per calendar year.")
    approved = data.get("approve_same_window", False)
    require(type(approved) is bool, "Use true or false for approve_same_window.")
    annual_rf = rate(data, "annual_effective_rf")
    annual_target = rate(data, "annual_effective_target")
    daily, series, wealth, worst, current, high, bottom, recovered, drawdowns = path(data)
    n = len(series)
    first, last = daily[0]["date"], daily[-1]["date"]
    m = Metrics()

    def add(k, title, value, unit, basis, *, group="Equity path", status="computed", digits=16):
        m.add(k, title, value, unit, basis, group=group, digits=digits, status=status)

    add("days", "Daily observations", n, "days", f"{first} to {last}, UTC calendar days",
        digits=0)
    add("annual_periods", "Annualization", a, "days/year", "Declared regular calendar", status="assumed", digits=0)
    add("start", "Opening equity", daily[0]["start"], "USD", "Before early flow")
    add("close", "Closing equity", daily[-1]["close"], "USD", "After late flow. Fees embedded.")
    for k in ("early", "late"):
        add(k, k.capitalize()+" flows", sum(D(row[k]) for row in daily), "USD",
            "Signed contributions and withdrawals", digits=2)
    opening = D(daily[0]["start"])
    signed_flows = sum(D(row["early"])+D(row["late"]) for row in daily)
    cash_change = D(daily[-1]["close"])-opening-signed_flows
    add("equity_change_on_opening", "Net change / opening equity", 100*cash_change/opening, "%",
        "Closing less opening and all signed flows, divided by opening before flows. "
        "Unlinked cash diagnostic. Ignores flow timing.")
    add("wealth", "Ending index", wealth, "×", "Linked simple returns, opening index 1")
    add("cumulative", "Cumulative return", wealth-1, "return", "Ending index − 1")
    add("max_drawdown", "Maximum drawdown", worst, "magnitude", "Positive peak-to-trough loss, includes opening")
    add("current_drawdown", "Current drawdown", current, "return", "Ending index / peak − 1")
    if worst:
        add("peak", "Peak", high, "UTC", "Most recent high before first deepest trough")
        add("trough", "Trough", bottom, "UTC", "First deepest closing observation")
        add("recovery", "Recovery", recovered or "Unrecovered", "UTC", "First later close at or above that peak")
    else:
        m.hold("trough", "Peak, trough and recovery", "No drawdown.", "UTC",
               group="Equity path", status="inapplicable")
    group = "Risk and sensitivities"
    root = D(a).sqrt()
    sigma = (sum(x*x for x in centered(series))/(n-1)).sqrt()
    add("volatility", "Daily volatility", sigma, "daily σ", "Sample SD, divisor N−1", group=group)
    add("annual_volatility", "Annual volatility", sigma*root, "annual σ", "Daily volatility × √A",
        group=group, status="hypothetical")
    annual = wealth**(D(a)/n)-1
    add("annual_geometric", "Annual geometric return", annual, "return", "Ending index ^ (A/N) − 1",
        group=group, status="hypothetical")
    if not worst or not approved:
        m.hold("calmar", "Calmar", "Zero maximum drawdown." if not worst else
               "Requires explicit approval of this same path and window (approve_same_window).",
               group=group, status="inapplicable" if not worst else "blocked")
    else:
        add("calmar", "Calmar", annual/worst, "ratio", "Approved same-window geometric return / positive maximum drawdown",
            group=group, status="hypothetical")
    daily_rf = None
    for key, title, annual_rate in [("rf", "Risk-free rate", annual_rf), ("target", "Target", annual_target)]:
        variable = "sharpe" if key == "rf" else "sortino"
        if annual_rate is None:
            for k in ([variable, "annual_"+variable] + (["downside", "omega", "kappa_3"] if key == "target" else [])):
                m.hold(k, k.replace("_"," ").title(), f"Supply annual_effective_{key}. No implicit zero.",
                       group=group)
            continue
        periodic = (1+annual_rate)**(D(1)/a)-1
        add("annual_"+key, title, annual_rate, "annual effective",
            f"Fictional input. Scenario anchor {first}, no market rate verified.",
            group=group, status="assumed")
        add(key, "Daily "+title.lower(), periodic, "daily rate", "(1 + annual effective) ^ (1/A) − 1",
            group=group, status="assumed")
        excess = [r-periodic for r in series]
        den = sigma
        if key == "rf":
            daily_rf = periodic
        else:
            den = (sum(min(x, D(0))**2 for x in excess)/n).sqrt()
            add("downside", "Downside deviation", den, "daily", "Root mean squared shortfall across all dates",
                group=group, status="hypothetical")
            add("below", "Below target", sum(x < 0 for x in excess), "days", "Versus daily target",
                group=group, digits=0, status="hypothetical")
            if den:
                shortfall = (sum(max(-x, D(0))**3 for x in excess)/n)**(D(1)/3)
                add("kappa_3", "Kappa three", mean(excess)/shortfall, "ratio",
                    "Mean daily excess over target / cube root of mean cubed shortfall across all days.",
                    group=group, status="hypothetical")
                omega = sum(max(x,D(0)) for x in excess)/-sum(min(x,D(0)) for x in excess)
                add("omega", "Omega", omega, "ratio", "Positive excess / total shortfall. Unannualized.",
                    group=group, status="hypothetical")
            else:
                m.hold("kappa_3", "Kappa three", "No sub-target days. Zero cubic shortfall.",
                       group=group, status="inapplicable")
                m.hold("omega", "Omega", "No sub-target days.", group=group, status="inapplicable")
        for k, label, factor in [(variable, "Daily ", D(1)), ("annual_"+variable, "Annual ", root)]:
            if not den:
                m.hold(k, label+variable.title(), "Zero sample SD." if key == "rf" else "No downside.",
                       group=group, status="inapplicable")
            else:
                basis = ("Mean excess over constant daily RF / sample SD" if key == "rf"
                         else "Mean excess over daily target / downside deviation")
                add(k, label+variable.title(), mean(excess)/den*factor, "ratio",
                    basis+(" × √A" if factor != 1 else ""), group=group, status="hypothetical")
    rolling = rolling_sharpe(m, daily, series, daily_rf)
    drawdown_profile(m, daily, drawdowns, wealth, worst, high, bottom, recovered)
    diagnostics(m, series)
    tail_ratio(m, series)
    sign_profile(m, series)
    newey_west(m, series)
    m.hold("benchmark", "Tracking error, information ratio, beta and correlation",
           "Requires an approved named benchmark with matched dates and adequate variation.")
    m.hold("mar", "MAR ratio", "Requires a separate authorized definition.")
    m.hold("source_rf", "Verified risk-free rate", "No dated market source. Rates are fictional assumptions.")
    m.hold("positions", "Trade statistics, MAE/MFE and exposure", "Requires fills, position paths and conventions.",
           "—", status="inapplicable")
    return dict(kind="equity", status="calculated", metrics=m, daily=daily, rolling=rolling,
                summary=f"{n} consecutive UTC days. Linked equity after signed flows. "
                        "Ratios use fictional assumptions. Inspect each metric for limits.")
