"""Small arithmetic and input-contract controls, independent of the larger examples."""
import copy
import datetime
from fractions import Fraction as Q
import json
import math
import statistics
import unittest

from engine import Invalid, analyze, encode, parse, report
from equity import FLOW, CALENDAR
from fills import CONVENTIONS


def fill(i, position, side, units, price, commission="0", swap="0", symbol="X"):
    return dict(id="f"+str(i), position=position, symbol=symbol, side=side,
                price=str(price), units=units, commission=commission, fee="0", swap=swap,
                utc=f"2025-02-01T12:{i:02}:00Z")


def book():
    return dict(currency="USD", conventions=CONVENTIONS, opening="1000",
                statement_close="1012", start_utc="2025-02-01T00:00:00Z",
                end_utc="2025-02-01T23:59:59Z", external_movements=[],
                fills=[fill(1, "A", "BUY", 3, 10, "-1"),
                       fill(2, "A", "BUY", 2, 12, "-1"),
                       fill(3, "A", "SELL", 4, 14, "-1"),
                       fill(4, "A", "SELL", 1, 13)])


def equity(points, rf=0, target=0):
    first = datetime.date(2024, 2, 28)
    rows = [dict(date=str(first+datetime.timedelta(days=i)), start=str(a),
                 close=str(b), early="0", late="0")
            for i, (a, b) in enumerate(zip(points, points[1:]))]
    return dict(fictional=True, currency="USD", calendar=CALENDAR, A=365, frequency="daily",
                annual_effective_rf=rf, annual_effective_target=target, flow_convention=FLOW, rows=rows)


def values(data):
    return {k:m["value"] for k,m in analyze(data)["metrics"].items()}


class Fills(unittest.TestCase):
    def test_partial_fifo(self):
        r = analyze(book())
        self.assertEqual(r["status"], "reconciled")
        self.assertEqual([e["units"] for e in r["segments"]], [3,1,1])
        self.assertEqual([e["gross_usd"] for e in r["segments"]], ["12.00","2.00","1.00"])
        self.assertEqual([Q(e["commission_usd_exact"]) for e in r["segments"]],
                         [Q(-7,4),Q(-3,4),Q(-1,2)])
        self.assertEqual(values(book())["net"], "12.00")
        self.assertIsNone(values(book())["profit_factor"])

    def test_overlapping_long_short_flat(self):
        data = book()
        # A and B overlap on the same side. C is a second symbol.
        data["fills"][2]["utc"] = "2025-02-01T12:08:00Z"
        data["fills"][3]["utc"] = "2025-02-01T12:09:00Z"
        data["fills"][2:2] = [fill(3,"B","BUY",1,2),fill(4,"C","SELL",2,30,symbol="Y"),
                             fill(5,"B","SELL",1,2),fill(6,"C","BUY",2,32,symbol="Y")]
        for i,row in enumerate(data["fills"]):
            row["id"] = f"q{i}"
        data["statement_close"] = "1008"
        m = values(data)
        self.assertEqual([m[k] for k in ("trade_count","wins","losses","flat","campaigns","episodes")],
                         ["3","1","1","1","2","1"])
        self.assertEqual(m["average_loss"], "-4.00000000")
        self.assertEqual(m["expectancy"], "2.66666667")
        self.assertEqual(m["win_rate"], "33.33333333")
        self.assertEqual(m["payoff"], "3.00000000")
        self.assertEqual(analyze(data)["metrics"]["profit_factor"]["exact"], "3/1")

    def test_cost_vs_cash(self):
        data = book()
        data["fills"][-1]["swap"] = "0.40"
        data["fills"][-1]["fee"] = "-0.90"
        data["cost_multiple"] = "2"
        v = values(data)
        self.assertEqual(v["residual"], "0.50")
        self.assertEqual(v["net"], "11.50")
        self.assertEqual(v["stress_net"], "7.600000")
        row = dict(id="x",utc="2025-02-01T10:00:00Z",amount="0.50",classification="deposit")
        data["external_movements"].append(row)
        self.assertEqual(values(data)["residual"], "0.00")
        self.assertEqual(values(data)["net"], v["net"])
        row["classification"] = "withdrawal"
        self.assertEqual(analyze(data)["status"], "blocked")
        self.assertIsNone(values(data)["external"])
        del row["classification"]
        self.assertIsNone(values(data)["residual"])
        self.assertEqual(values(data)["net"], v["net"])

    def test_zero_and_all_loss(self):
        data = book()
        data["fills"] = []
        data["statement_close"] = "1000"
        v = values(data)
        for k in ("win_rate","payoff","average_loss","average_win","expectancy","profit_factor"):
            self.assertIsNone(v[k])
        data["fills"] = [fill(1,"q","SELL",1,8),fill(2,"q","BUY",1,9)]
        data["statement_close"] = "999"
        self.assertEqual(values(data)["profit_factor"], "0.00000000")
        self.assertIsNone(values(data)["payoff"])

    def test_exact_duplicate_and_conflict(self):
        data = book()
        data["fills"].append(data["fills"][0].copy())
        self.assertEqual(values(data)["duplicates"], "1")
        self.assertEqual(values(data)["residual"], "0.00")
        data["fills"][-1]["price"] = "7"
        with self.assertRaises(Invalid):
            analyze(data)

    def test_invalid_fills(self):
        for key, value in [("price","nan"),("commission","1"),("fee",None),("swap","1.0001"),
                           ("units",True),("symbol","Z"),("units",0),("units",2),("side","BUY"),
                           ("id","<unsafe>"),("utc","2025-02-01T11:59:00Z")]:
            data = book()
            data["fills"][-1][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(Invalid):
                analyze(data)
        for key in ("commission","fee","swap"):
            data = book()
            del data["fills"][1][key]
            with self.assertRaises(Invalid):
                analyze(data)

    def test_cap_consents_and_binding_quantity(self):
        data = book() | {"exposure_cap":"0.02"}
        with self.assertRaises(Invalid):
            analyze(data)
        data["accept_linear_scaling"] = True
        r = analyze(data)
        q = Q(r["metrics"]["scale"]["exact"])
        self.assertEqual(q,Q(20)/Q("54.04"))
        self.assertEqual(r["metrics"]["peak_leverage"]["exact"], "27/499")
        for s in r["states"]:
            capital = Q(s["fixed_usd"])+q*Q(s["trading_usd"])
            self.assertGreater(capital,0)
            self.assertLessEqual(q*Q(s["exposure_usd"]), Q("0.02")*capital)
        data["statement_close"] = "1011"
        self.assertIsNone(values(data)["scale"])


class Equity(unittest.TestCase):
    def test_flow_timing_and_boundary_recovery(self):
        data = equity([100,110,99,110,110])
        data["rows"][0].update(early="20",late="-10")
        v = values(data)
        self.assertEqual([float(r["return"]) for r in analyze(data)["daily"]], [0,-.1,1/9,0])
        self.assertAlmostEqual(float(v["max_drawdown"]),.1)
        self.assertEqual(v["peak"],"2024-02-28")
        self.assertEqual(v["trough"],"2024-02-29")
        self.assertEqual(v["recovery"],"2024-03-01")
        self.assertIsNone(v["calmar"])
        data["approve_same_window"] = True
        self.assertEqual(float(values(data)["calmar"]),0.0)

    def test_sample_sd_and_all_day_downside(self):
        returns = [-.1, .1, -.1, .0]
        data = equity([100,90,99,"89.10","89.10"],.04,.01)
        v = values(data)
        rf, target = 1.04**(1/365)-1, 1.01**(1/365)-1
        sd = statistics.stdev(returns)
        downside = math.sqrt(sum(min(x-target,0)**2 for x in returns)/4)
        self.assertAlmostEqual(float(v["sharpe"]), (statistics.mean(returns)-rf)/sd)
        self.assertAlmostEqual(float(v["annual_sortino"]),
                               math.sqrt(365)*(statistics.mean(returns)-target)/downside)
        self.assertAlmostEqual(float(v["omega"]), (.1-target)/(.2+3*target))
        self.assertAlmostEqual(float(v["annual_volatility"]), math.sqrt(365)*sd)
        self.assertAlmostEqual(float(v["lag_1"]), statistics.correlation(returns[1:],returns[:-1]))
        self.assertIsNone(v["lag_5"])
        self.assertIsNone(v["var_95"])

    def test_tail_mass_and_rank(self):
        points = [100]*96 + [90,81,"72.9","65.61","59.049"]
        # Whole-cent boundaries are required. Five consecutive 10% losses.
        data = equity([str(int(round(float(p)*1000))) for p in points]+["59049"])
        v = values(data)
        self.assertEqual(float(v["var_95"]), 0)
        self.assertAlmostEqual(float(v["cvar_95"]),.50/5.05)
        self.assertIsNone(v["cvar_99"])

    def test_no_market_source_or_variation(self):
        data = equity([100,100,100])
        v = values(data)
        for k in ("sharpe","omega","sortino","calmar","gain_to_pain"):
            self.assertIsNone(v[k])
        data = equity([100,98,100],None,None)
        self.assertIsNone(values(data)["sharpe"])
        self.assertIsNone(values(data)["sortino"])
        self.assertGreater(float(values(data)["max_drawdown"]),0)

    def test_refuse_gaps_exhaustion_or_ambiguous_inputs(self):
        for key,val in (("date","2024-03-01"),("start","99"),("early","-100"),("late","105"),
                        ("early",None),("late",False),("intraday","5")):
            data = equity([100,100,105])
            data["rows"][1][key] = val
            with self.subTest(key=key), self.assertRaises(Invalid):
                analyze(data)
        for key,val in (("frequency","weekly"),("A",252),("annual_effective_rf",False),
                        ("annual_effective_target",-1),("fictional",1),("approve_same_window","true")):
            with self.subTest(key=key), self.assertRaises(Invalid):
                analyze(equity([100,100,105]) | {key:val})


class Replay(unittest.TestCase):
    def test_stale_report_and_mutation(self):
        data = book()
        r = analyze(data)
        data["opening"] = "300"
        self.assertEqual(analyze(parse(encode(r))),r)
        self.assertIn("Profit factor",report(r))
        for key in ("input_sha256","positions","metrics","notice","input"):
            changed = copy.deepcopy(r)
            changed[key] = {}
            with self.assertRaises(Invalid):
                analyze(changed)

    def test_strict_json(self):
        for raw in (b'{"n":NaN}',b'{"n":1e-999}',b'{"n":1,"n":2}',b'\xff',b'['*1500):
            with self.assertRaises(Invalid):
                parse(raw)
        for data in (False,[],{},book() | {"token":"x"},book() | {"currency":"EUR"}):
            with self.assertRaises(Invalid):
                analyze(data)
