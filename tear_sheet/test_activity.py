"""Cases with overlapping positions, signed charges, ticket windows and cash holds."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from fractions import Fraction as Q
import unittest

from engine import Invalid, analyze, parse, legacy_result
from test_analysis import book, fill


def mixed():
    return book() | dict(statement_close="1004.90", cost_multiple="1.5",
                         exposure_cap="0.06", accept_linear_scaling=True,
                         accept_latest_fill_proxy=True, fills=[
        fill(1, "A", "BUY", 2, 20, commission="-1"),
        fill(2, "A", "SELL", 1, 15, swap="0.20") | {"fee":"-0.30"},
        fill(3, "B", "BUY", 1, 10, swap="-2"),
        fill(4, "S", "SELL", 2, 30, symbol="Y"),
        fill(5, "A", "BUY", 3, 9),
        fill(6, "B", "SELL", 1, 14),
        fill(7, "S", "BUY", 2, 32, symbol="Y"),
        fill(8, "A", "SELL", 4, 15)])


class ActivityTests(unittest.TestCase):
    def test_positions_merge_into_one_long_campaign(self):
        data = mixed()
        data["fills"].append(data["fills"][1].copy())
        r = analyze(data)
        self.assertEqual(r["status"], "reconciled")
        m = r["metrics"]
        for k, expected in dict(events=8, fills=8, duplicates=1, campaigns=2, episodes=1,
                                trade_count=3, peak_lots=4, peak_positions=3, open_positions=0,
                                long_entries=3, long_increase=1, long_reduce=3, short_entries=1,
                                short_reduce=1, long_open_units=3, long_increase_units=3,
                                long_reduce_units=6, short_reduce_units=2,
                                censored_campaigns=0, censored_episodes=0).items():
            self.assertEqual(int(m[k]["value"]),expected, k)
        short, long = r["campaign_records"]
        self.assertEqual([long[k] for k in ("opening_fills","peak_entry_usd","gross_usd",
                                            "signed_charges_usd","net_usd","seconds")],
                         [3,"57.00","12.00","-3.10","8.90",420])
        self.assertEqual(short["net_usd"], "-4.00")
        self.assertEqual(short["seconds"], 180)
        self.assertEqual(m["fifo_net"]["value"], "4.90")
        self.assertEqual(m["campaign_profit_factor"]["exact"], "89/40")
        self.assertEqual(m["campaign_win_rate"]["exact"], "50/1")
        self.assertEqual(m["win_rate"]["exact"], "200/3")
        self.assertEqual(m["campaign_payoff"]["exact"], "89/40")
        self.assertEqual(m["payoff"]["exact"], "89/80")
        self.assertEqual(m["campaign_signed_loss"]["value"], "-4.00")
        self.assertEqual(m["campaign_expectancy"]["exact"], "49/20")
        self.assertEqual(m["campaign_net_median"]["exact"], "49/20")
        self.assertEqual(m["campaign_entries_p95"]["exact"], "29/10")
        self.assertEqual(m["campaign_peak_median"]["exact"], "117/2")
        self.assertEqual(m["campaign_duration_p95"]["exact"], "408/1")
        self.assertEqual(m["largest_win_share"]["exact"], "69/89")

    def test_hedges_stay_separate_and_positions_can_offset_within_campaign(self):
        rows = [fill(1,"a","BUY",1,12),fill(2,"b","BUY",1,22),fill(3,"c","SELL",1,15),
                fill(4,"b","SELL",1,16),fill(5,"a","SELL",1,20),fill(6,"c","BUY",1,16),
                fill(7,"d","BUY",2,5),fill(8,"d","SELL",2,5)]
        r = analyze(book() | {"fills":rows,"statement_close":"1001","accept_latest_fill_proxy":True})
        m = r["metrics"]
        self.assertEqual(m["campaign_profit_factor"]["exact"],"2/1")
        self.assertEqual(m["profit_factor"]["exact"],"8/7")
        self.assertEqual(m["campaign_win_rate"]["exact"],"100/3")
        self.assertEqual(m["campaign_flat"]["value"],"1")
        self.assertEqual(m["episodes"]["value"],"2")
        self.assertEqual(r["proxy_marks"][2]["gross_usd"],"45.00")
        self.assertEqual(r["proxy_marks"][2]["stale_symbol_directions"],0)

    def test_debits_credits_and_gross_gain_denominator(self):
        m = analyze(mixed())["metrics"]
        for key,value in dict(gross=8, gross_gains=12, gain=8.9, charges=-3.10, credits=.2,
                              commission_debits=1, financing_debits=2, debits=3.30,
                              cost_multiple=1.5, stress_drag=1.65, stress_net=3.25,
                              stress_on_opening=.325).items():
            self.assertEqual(float(m[key]["value"]),value,key)
        self.assertEqual(m["cost_ratio"]["exact"], "11/40")
        self.assertEqual(m["commission_bps"]["exact"], "10000/137")
        zero = analyze(mixed() | {"opening":"0"})["metrics"]
        self.assertEqual(zero["stress_on_opening"]["status"],"inapplicable")

    def test_ticket_distribution_and_concurrent_proxy(self):
        r = analyze(mixed())
        m = r["metrics"]
        for key, value in dict(window_fills=6, window_entries=4, window_entry=137, busiest=8,
                               daily_entry=137, one_way=137, ticket_notional_median=33.5,
                               ticket_notional_mean=34.25, ticket_notional_p99=59.4,
                               proxy_age=120, proxy_gross=116, peak_gross=117).items():
            self.assertEqual(float(m[key]["value"]),value,key)
        self.assertEqual(m["ticket_leverage_max"]["exact"],"600/9919")
        ordered = [Q(10)/Q("991.90"),Q(27)/Q("991.90"),Q(40,999),Q(60)/Q("991.90")]
        self.assertEqual(Q(m["ticket_leverage_p95"]["exact"]), (3*ordered[2]+17*ordered[3])/20)
        self.assertEqual(m["proxy_leverage"]["exact"],"1160/9959")
        self.assertEqual(r["proxy_marks"][5]["stale_symbol_directions"],1)
        self.assertEqual(m["marked"]["status"], "blocked")
        self.assertEqual(r["symbols"][0]["share_exact"],"77/137")
        self.assertEqual(m["top_five_share"]["exact"],"1/1")
        self.assertEqual(analyze(book())["proxy_marks"],[])
        with self.assertRaises(Invalid):
            analyze(mixed() | {"accept_latest_fill_proxy":"true"})

    def test_300_second_boundary_and_six_symbols(self):
        data = book() | {"statement_close":"1000", "fills":[]}
        for n, symbol in enumerate("ZYXWVU"):
            for i,side in enumerate(("BUY","SELL")):
                data["fills"].append(fill(n*2+1+i, symbol, side, 1, n+1, symbol=symbol))
        r = analyze(data)
        self.assertEqual(len(r["symbols"]), 5)
        self.assertEqual(r["metrics"]["top_five_share"]["exact"],"20/21")
        self.assertEqual(r["metrics"]["window_fills"]["value"],"6")
        self.assertEqual(r["metrics"]["window_entry"]["value"],"15.00")
        data["fills"][-1]["utc"] = "2025-02-01T12:12:01Z"
        self.assertEqual(analyze(data)["metrics"]["window_fills"]["value"],"6")

    def test_hypothetical_path_and_flow_invariance(self):
        data = mixed()
        r = analyze(data)
        m = r["metrics"]
        scale = Q(60)/Q("117.486")
        self.assertEqual(Q(m["scale"]["exact"]),scale)
        self.assertEqual(Q(m["scaled_drawdown"]["exact"]),scale*Q("0.81"))
        self.assertEqual(Q(m["scaled_return"]["exact"]),scale*Q("0.49"))
        self.assertEqual(len(r["replay"]),9)
        for observed, simulated in zip(r["states"], r["replay"]):
            cash = Q(observed["fixed_usd"]) + scale*Q(observed["trading_usd"])
            self.assertEqual(Q(simulated["cash_usd_exact"]),cash)
        data["external_movements"] = [
            dict(id="d",utc="2025-02-01T10:00:00Z",amount="200",classification="deposit"),
            dict(id="w",utc="2025-02-01T10:01:00Z",amount="-200",classification="withdrawal")]
        r = analyze(data)
        self.assertEqual(r["metrics"]["scaled_return"]["status"],"inapplicable")
        self.assertEqual(Q(r["metrics"]["scaled_drawdown_usd"]["exact"]),200+scale*Q("8.10"))
        self.assertEqual(r["metrics"]["net"],m["net"])
        del data["external_movements"][0]["classification"]
        r = analyze(data)
        self.assertEqual(r["status"], "blocked")
        self.assertEqual(r["metrics"]["events"]["value"],"9")
        self.assertEqual(r["replay"],[])
        for k in ("ticket_leverage_max", "scaled_drawdown", "proxy_leverage"):
            self.assertEqual(r["metrics"][k]["status"], "blocked")
        self.assertEqual(r["metrics"]["campaign_profit_factor"],m["campaign_profit_factor"])
        self.assertTrue(all(row["post_cash_usd"] is None for row in r["tickets"]))

    def test_no_positions_and_unprofitable_campaigns(self):
        r = analyze(book() | {"fills":[], "statement_close":"1000"})
        for k in ("campaign_profit_factor","commission_bps","largest_win_share",
                  "cost_ratio","ticket_leverage_max","top_five_share"):
            self.assertEqual(r["metrics"][k]["status"],"inapplicable")
        for k in ("cost_multiple","stress_net","scaled_return","proxy_gross"):
            self.assertEqual(r["metrics"][k]["status"],"blocked")
        self.assertEqual(analyze(book())["metrics"]["campaign_profit_factor"]["status"],"inapplicable")
        d = mixed()
        d["fills"][-1]["price"] = "1"
        m = analyze(d)["metrics"]
        self.assertEqual(m["campaign_profit_factor"]["exact"],"0/1")
        self.assertEqual(m["campaign_payoff"]["status"],"inapplicable")
        self.assertEqual(m["ticket_leverage_max"]["status"],"blocked")

    def test_replay_refuses_modified_new_evidence(self):
        r = analyze(mixed())
        for key in ("campaign_records","tickets","symbols","replay","proxy_marks"):
            changed = deepcopy(r)
            changed[key].pop()
            with self.assertRaises(Invalid):
                analyze(changed)

    def test_max_event_counts_save_and_reopen_with_both_assumptions(self):
        data = mixed() | {"fills":[],"external_movements":[],"statement_close":"2000"}
        for i in range(1000):
            when = datetime(2025,2,1)+timedelta(seconds=i*2)
            row = fill(i,"p"+str(i//2),"BUY" if i%2 == 0 else "SELL",10000,"123456.76",
                       symbol="X"+str(i//2))
            row["utc"] = when.isoformat()+"Z"
            data["fills"].append(row)
            data["external_movements"].append(dict(id="e"+str(i),classification="deposit",amount="1",
                                                utc=(when+timedelta(seconds=1)).isoformat()+"Z"))
        result = analyze(data)
        self.assertEqual(result["status"],"reconciled")
        self.assertEqual(len(result["campaign_records"]),500)
        self.assertEqual(len(result["replay"]),2001)
        self.assertEqual(analyze(parse(json.dumps(result,indent=2).encode())),result)

    def test_partial_exits_and_signed_campaign_loss_denominator(self):
        data = mixed()
        data["fills"].extend([fill(10, "D", "BUY", 1, 18), fill(11, "D", "SELL", 1, "15.75")])
        data["statement_close"] = "1002.65"
        r = analyze(data)
        m = r["metrics"]
        self.assertEqual(r["status"], "reconciled")
        self.assertEqual(m["exit_fills"]["value"], "5")
        self.assertEqual(m["segments"]["value"], "6")
        self.assertEqual(m["campaign_average_loss"]["exact"], "-25/8")
        self.assertEqual(m["campaign_average_loss_magnitude"]["exact"], "25/8")
        self.assertEqual(m["campaign_average_loss_magnitude"]["unit"], "USD")
        for case, count in [(book(), "2"), (book() | {"fills":[], "statement_close":"1000"}, "0")]:
            metrics = analyze(case)["metrics"]
            self.assertEqual(metrics["exit_fills"]["value"], count)
            self.assertEqual(metrics["campaign_average_loss_magnitude"]["status"], "inapplicable")
            self.assertIsNone(metrics["campaign_average_loss_magnitude"]["value"])

    def test_previous_fill_formats_verify_every_original_field(self):
        current = analyze(book())
        old = deepcopy(current)
        del old["metrics"]["linked_event_cash"]
        interim = deepcopy(old)
        interim["schema"] = "kpb-fictional-tear-sheet/3"
        old["schema"] = "kpb-fictional-tear-sheet/2"
        del old["metrics"]["exit_fills"]
        del old["metrics"]["campaign_average_loss_magnitude"]
        self.assertEqual(current["schema"], "kpb-fictional-tear-sheet/4")
        for saved in [deepcopy(legacy_result(current)), old, interim, deepcopy(current)]:
            self.assertEqual(analyze(saved), current)
            saved["metrics"]["average_loss"]["reason"] = "edited"
            with self.assertRaises(Invalid):
                analyze(saved)
        for key in ("exit_fills", "campaign_average_loss_magnitude"):
            partial = deepcopy(current)
            del partial["metrics"][key]
            with self.assertRaises(Invalid):
                analyze(partial)

    def test_linked_event_cash_with_flow_between_entry_and_exit(self):
        data = book() | {"opening":"100","statement_close":"139",
                         "fills":[fill(1,"P","BUY",1,20,commission="-1"),fill(4,"P","SELL",1,30)],
                         "external_movements":[dict(id="in",amount="50",classification="deposit",
                                                    utc="2025-02-01T12:02:00Z"),
                                               dict(id="out",amount="-20",classification="withdrawal",
                                                    utc="2025-02-01T12:05:00Z")]}
        m = analyze(data)["metrics"]
        self.assertAlmostEqual(float(m["linked_event_cash"]["value"]),100*(.99*159/149-1))
        self.assertEqual(m["linked_event_cash"]["unit"], "%")
        self.assertEqual(float(m["net_on_opening"]["value"]),9)
        self.assertEqual(m["periodic"]["status"],"blocked")
        self.assertEqual(analyze(data | {"statement_close":"138"})["metrics"]["linked_event_cash"]["status"], "blocked")
        empty = book() | {"fills":[],"statement_close":"1000"}
        self.assertIsNone(analyze(empty)["metrics"]["linked_event_cash"]["value"])
        flows = data | {"fills":[],"statement_close":"130"}
        self.assertEqual(float(analyze(flows)["metrics"]["linked_event_cash"]["value"]),0)
        nonpositive = data | {"opening":"1","statement_close":"40"}
        self.assertEqual(analyze(nonpositive)["metrics"]["linked_event_cash"]["status"], "inapplicable")
        del data["external_movements"][0]["classification"]
        self.assertEqual(analyze(data)["metrics"]["linked_event_cash"]["status"], "blocked")
