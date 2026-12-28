"""Unit tests for Northstar Options Desk. No network."""

import importlib.util
import os
import unittest
from datetime import datetime, timezone


def load(name, relative):
    path = os.path.join(os.path.dirname(__file__), "..", "python", relative)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bot = load("options_bot", "main.py")
bind = load("options_bind", "bind.py")


def chain(prefix="BTC_USDC", expiry="8JAN27", side="P"):
    rows = []
    quotes = {
        42000: (255, 275), 44000: (455, 480), 46000: (835, 865),
        49000: (1905, 1945), 52000: (960, 995), 55000: (385, 410),
        56000: (285, 305), 57000: (215, 240), 58000: (155, 175),
        59000: (110, 130),
    }
    for strike, (bid, ask) in quotes.items():
        rows.append({
            "instrument_name": f"{prefix}-{expiry}-{strike}-{side}",
            "bid_price": bid, "ask_price": ask, "mark_price": (bid + ask) / 2,
        })
    return rows


class SymbolTests(unittest.TestCase):
    def test_parse_symbol(self):
        info = bot.parse_symbol("BTC_USDC-8JAN27-44000-P")
        self.assertEqual(info["prefix"], "BTC_USDC")
        self.assertEqual(info["strike"], 44000)
        self.assertEqual(info["option_type"], "put")
        self.assertEqual(info["expiry"].year, 2027)

    def test_parse_symbol_decimal_strike(self):
        info = bot.parse_symbol("ETH_USDC-29JAN27-1575d5-C")
        self.assertEqual(info["strike"], 1575.5)
        self.assertEqual(info["option_type"], "call")

    def test_parse_symbol_rejects_spot(self):
        self.assertIsNone(bot.parse_symbol("BTC-USD"))
        self.assertIsNone(bot.parse_symbol("SPY261221C00550000"))


class ExpiryTests(unittest.TestCase):
    def test_choose_nearest_in_window(self):
        now = datetime(2026, 12, 28, tzinfo=timezone.utc)
        book = chain(expiry="1JAN27") + chain(expiry="8JAN27") \
            + chain(expiry="29JAN27")
        self.assertEqual(bot.choose_expiry(book, "BTC_USDC", now), "8JAN27")

    def test_choose_expiry_none_when_too_far(self):
        now = datetime(2026, 12, 28, tzinfo=timezone.utc)
        self.assertIsNone(
            bot.choose_expiry(chain(expiry="26MAR27"), "BTC_USDC", now))


class PlanTests(unittest.TestCase):
    def test_put_spread_plan(self):
        book = chain(side="P")
        quotes = bot.quotes_for(book, "BTC_USDC", "8JAN27", "put")
        plan = bot.plan_spread(quotes, 49183, "put", 0.05)
        self.assertIsNotNone(plan)
        self.assertLess(plan["long_strike"], plan["short_strike"])
        self.assertGreater(plan["credit"], 0)
        self.assertLessEqual(plan["max_loss"], bot.MAX_LOSS_PER_SPREAD + 1)
        self.assertLessEqual(plan["qty"], 0.05)

    def test_call_spread_plan(self):
        book = chain(side="C")
        quotes = bot.quotes_for(book, "BTC_USDC", "8JAN27", "call")
        plan = bot.plan_spread(quotes, 49183, "call", 0.05)
        self.assertIsNotNone(plan)
        self.assertGreater(plan["long_strike"], plan["short_strike"])
        self.assertGreaterEqual(plan["short_strike"], 49183 * 1.10)

    def test_plan_rejects_thin_credit(self):
        quotes = {100: (1, 2, 1.5, "X-8JAN27-100-P"),
                  110: (1, 2, 1.5, "X-8JAN27-110-P"),
                  120: (1, 2, 1.5, "X-8JAN27-120-P"),
                  130: (1, 2, 1.5, "X-8JAN27-130-P")}
        self.assertIsNone(bot.plan_spread(quotes, 130, "put", 1.0))

    def test_plan_rejects_bad_spot(self):
        self.assertIsNone(bot.plan_spread({}, 0, "put", 1.0))


class TagTests(unittest.TestCase):
    def test_next_counter_from_orders_and_state(self):
        orders = [{"client_order_id": "mf1.abcd1234.7"},
                  {"client_order_id": "mf1:bindnonce"},
                  {"client_order_id": "mf1.ffff0000.99"}]
        self.assertEqual(bot.next_counter(orders, "abcd1234", 3), 8)
        self.assertEqual(bot.next_counter(orders, "abcd1234", 12), 13)
        self.assertEqual(bot.next_counter([], "abcd1234", 0), 1)

    def test_tag_format(self):
        self.assertEqual(bot.tag("abcd1234", 5), "mf1.abcd1234.5")


class BindTests(unittest.TestCase):
    def test_nonce_shape_and_determinism(self):
        nonce = bind.bind_nonce("predicted-options-all-week-01",
                                "account-1", "agt_example")
        self.assertTrue(nonce.startswith("mf1:"))
        self.assertEqual(len(nonce), 44)
        self.assertEqual(nonce, bind.bind_nonce(
            "predicted-options-all-week-01", "account-1", "agt_example"))
        self.assertNotEqual(nonce, bind.bind_nonce(
            "predicted-options-all-week-01", "account-1", "agt_other"))


if __name__ == "__main__":
    unittest.main()
