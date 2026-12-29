"""Arithmetic controls on consecutive daily intervals, independent of packaged inputs."""
import math
import statistics
import unittest

from engine import Invalid, analyze, legacy_result
from test_analysis import equity


class DailyProfile(unittest.TestCase):
    def test_first_open_and_tied_peak_clocks(self):
        m = analyze(equity([100, 80, 90, 100, 100, 95, 95, 95, 95]))["metrics"]
        self.assertEqual(m["peak"]["value"], "Open 2024-02-28")
        self.assertEqual(m["decline_days"]["value"], "1")
        self.assertEqual(m["recovery_days"]["value"], "2")
        self.assertEqual(m["longest_underwater"]["value"], "4")
        self.assertEqual(float(m["recovery_multiple"]["value"]), -.25)
        self.assertEqual(float(m["underwater_share"]["value"]), 75)
        self.assertAlmostEqual(float(m["pain"]["value"]), 6.25)
        self.assertAlmostEqual(float(m["ulcer"]["value"]), math.sqrt((20**2+10**2+4*5**2)/8))
        m = analyze(equity([100, 110, 110, 105, 90, 90]))["metrics"]
        self.assertEqual(m["peak"]["value"], "2024-02-29")
        self.assertEqual(m["decline_days"]["value"], "2")
        self.assertEqual(m["longest_underwater"]["value"], "3")
        self.assertIsNone(m["recovery_days"]["value"])
        self.assertIn("Unrecovered", m["recovery_days"]["reason"])

    def test_nonlinked_change_and_flow_timing(self):
        data = equity([100, 230, 188])
        data["rows"][0].update(early="100", late="10")
        data["rows"][1].update(early="-30", late="8")
        m = analyze(data)["metrics"]
        self.assertEqual(float(m["equity_change_on_opening"]["value"]), 0)
        self.assertAlmostEqual(float(m["cumulative"]["value"]), -.01)

    def test_signed_samples_target_and_hac(self):
        m = analyze(equity([100, 110, 121, 121, 110, 99, 99, 110], target=.027))["metrics"]
        r = [.1, .1, 0, -1/11, -.1, 0, 1/9]
        target = 1.027**(1/365)-1
        kappa = (statistics.mean(r)-target)/(sum(max(target-x,0)**3 for x in r)/7)**(1/3)
        self.assertAlmostEqual(float(m["kappa_3"]["value"]), kappa)
        self.assertAlmostEqual(float(m["hit_nonflat"]["value"]), 3/5)
        self.assertAlmostEqual(float(m["mean_negative"]["value"]), (-1/11-.1)/2)
        self.assertAlmostEqual(float(m["daily_payoff"]["value"]), ((.2+1/9)/3)/((1/11+.1)/2))
        for key in ("longest_positive", "longest_negative"):
            self.assertEqual(m[key]["value"], "2")
        # Equivalent quadratic form with a symmetric Bartlett weight matrix.
        x = [v-statistics.mean(r) for v in r]
        se = math.sqrt(sum(a*b*max(0, 1-abs(i-j)/4) for i,a in enumerate(x)
                           for j,b in enumerate(x)))/len(x)
        self.assertAlmostEqual(float(m["newey_west"]["value"]), statistics.mean(r)/se)

    def test_every_window_uses_daily_rate_and_sample_sd(self):
        points = [90, 99] + [100]*253 + [95]
        r = analyze(equity(points, rf=.045))
        rates = [.1, 1/99] + [0]*252 + [-.05]
        self.assertEqual(len(r["rolling"]), 4)
        for i,row in enumerate(r["rolling"]):
            self.assertEqual(row["start_utc"], r["daily"][i]["date"])
            self.assertEqual(row["end_utc"], r["daily"][i+251]["date"])
            block = rates[i:i+252]
            if i == 2:
                self.assertEqual(row["status"], "inapplicable")
                self.assertIsNone(row["daily_sharpe_ratio"])
            else:
                expected = (statistics.mean(block)-(1.045**(1/365)-1))/statistics.stdev(block)
                self.assertAlmostEqual(float(row["daily_sharpe_ratio"]),expected, places=10)
        self.assertEqual(r["metrics"]["rolling_sharpe_252"]["value"], r["rolling"][-1]["daily_sharpe_ratio"])
        gap = equity(points)
        del gap["rows"][100]
        with self.assertRaises(Invalid):
            analyze(gap)
        blocked = analyze(equity(points, rf=None, target=None))
        self.assertTrue(all(row["status"] == "blocked" for row in blocked["rolling"]))
        self.assertEqual(blocked["metrics"]["kappa_3"]["status"], "blocked")

    def test_zero_denominators_and_short_series(self):
        m = analyze(equity([12]*252))["metrics"]
        for k in ("kappa_3", "recovery_multiple", "decline_days", "recovery_days",
                  "hit_nonflat", "daily_payoff", "mean_positive", "mean_negative", "newey_west"):
            self.assertEqual(m[k]["status"], "inapplicable")
        self.assertEqual(m["rolling_sharpe_252"]["status"], "blocked")
        self.assertEqual(m["longest_underwater"]["value"], "0")
        self.assertEqual(analyze(equity([10, 11, 10]))["metrics"]["newey_west"]["status"], "blocked")

    def test_replay_checks_v1_projection_and_all_v2_windows(self):
        data = equity([100, 90]+[99]*251, rf=0.0)
        current = analyze(data)
        v1 = legacy_result(current)
        self.assertNotIn("rolling", v1)
        self.assertNotIn("kappa_3", v1["metrics"])
        self.assertEqual(analyze(v1), current)
        del v1["metrics"]["annual_rf"]
        with self.assertRaises(Invalid):
            analyze(v1)
        current["rolling"][0]["daily_sharpe_ratio"] = "0"
        with self.assertRaises(Invalid):
            analyze(current)

    def test_descriptive_interpolation_independent_of_loss_rank(self):
        # Keep equity fixed with declared late flows, giving exactly the desired daily returns.
        data = equity([100]*101)
        returns = [-16, -15, -14, -13, -12, -2] + [0]*88 + [4, 14, 15, 16, 17, 18]
        for r,row in zip(returns, data["rows"]):
            row["late"] = str(-r)
        m = analyze(data)["metrics"]
        self.assertAlmostEqual(float(m["tail_ratio"]["value"]),4.5/2.5)
        self.assertEqual(float(m["var_95"]["value"]),.02)
        self.assertEqual(float(m["cvar_95"]["value"]),.14)
        self.assertEqual(analyze(equity([100]*101))["metrics"]["tail_ratio"]["status"],"inapplicable")
        self.assertEqual(analyze(equity([100]*100))["metrics"]["tail_ratio"]["status"],"blocked")
