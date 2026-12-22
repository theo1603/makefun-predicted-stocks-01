"""Offline unit tests: no network, no orders, no secrets."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import bot

HERE = Path(__file__).resolve().parent


class ParsePositionsTest(unittest.TestCase):
    def test_items_shape(self):
        raw = {"items": [
            {"symbol": "SPY", "qty": "2.5", "mark_price": "600.10"},
            {"symbol": "AAPL", "qty": 4, "mark_price": None},
            {"symbol": "", "qty": "9"},
            "junk",
        ]}
        positions, marks = bot.parse_positions(raw)
        self.assertEqual(positions, {"SPY": 2.5, "AAPL": 4.0})
        self.assertEqual(marks, {"SPY": 600.10})

    def test_bare_list_still_parses(self):
        positions, _ = bot.parse_positions([{"symbol": "NVDA", "qty": "1"}])
        self.assertEqual(positions, {"NVDA": 1.0})


class PayloadTest(unittest.TestCase):
    def test_buy_uses_notional_not_qty(self):
        payload = bot.build_payload(
            "mf1.deadbeef.1",
            {"symbol": "SPY", "side": "buy", "qty": 2.6667, "est_usd": 1600.0})
        self.assertEqual(payload["notional"], "1600.00")
        self.assertNotIn("qty", payload)
        self.assertEqual(payload["asset_class"], "stock")
        self.assertEqual(payload["client_order_id"], "mf1.deadbeef.1")

    def test_sell_uses_qty_not_notional(self):
        payload = bot.build_payload(
            "mf1.deadbeef.2",
            {"symbol": "SPY", "side": "sell", "qty": 1.5, "est_usd": 900.0})
        self.assertEqual(payload["qty"], "1.500000")
        self.assertNotIn("notional", payload)


class PlanTest(unittest.TestCase):
    def test_universe_is_starter_verified_only(self):
        self.assertEqual(set(bot.UNIVERSE), {"SPY", "AAPL", "NVDA"})

    def test_targets_within_caps(self):
        weights = bot.target_weights()
        self.assertLessEqual(sum(weights.values()), bot.MAX_GROSS_FRAC + 1e-9)
        self.assertTrue(all(w <= bot.MAX_SYMBOL_FRAC + 1e-9
                            for w in weights.values()))

    def test_sell_never_exceeds_holding(self):
        orders = bot.plan_orders(1000.0, {"SPY": 10.0},
                                 {"SPY": 600.0, "AAPL": 250.0, "NVDA": 180.0})
        sells = [o for o in orders if o["side"] == "sell"]
        self.assertTrue(all(o["qty"] <= 10.0 for o in sells))


class StateTest(unittest.TestCase):
    def test_counter_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            bot.save_state(path, {"counter": 7, "pending_tag": "mf1.deadbeef.7"})
            self.assertEqual(bot.load_state(path)["counter"], 7)
            self.assertFalse(path.with_suffix(".json.tmp").exists())


class EntrypointTest(unittest.TestCase):
    def test_main_copies_byte_identical_twice(self):
        source = (HERE / "PREDICTED.json").read_bytes()
        json.loads(source)  # fixture itself must be valid JSON
        with tempfile.TemporaryDirectory() as td:
            env = {**os.environ, "MAKEFUN_BOT_DIR": str(HERE),
                   "MAKEFUN_OUTPUT_DIR": td}
            for _ in range(2):
                subprocess.run([sys.executable, str(HERE / "main.py")],
                               check=True, env=env)
                self.assertEqual((Path(td) / "PREDICTED.json").read_bytes(),
                                 source)


if __name__ == "__main__":
    unittest.main()
