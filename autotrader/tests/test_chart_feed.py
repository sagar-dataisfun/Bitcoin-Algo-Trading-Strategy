import unittest
from unittest.mock import patch
from server import Service
from market import Candle, Snapshot


class ChartFeed(unittest.TestCase):
    def setUp(self):
        self.service = Service(":memory:")

    @patch("market.live_snapshot")
    def test_read_only_timeframes(self, fetch):
        before = self.service.status()
        bars = [Candle(i*60000, 4, 6, 3, 5, 1) for i in range(101)]
        fetch.return_value = Snapshot(bars[:-1], bars[-1], 5)
        data = self.service.chart("1m")
        self.assertEqual(len(data), 100)
        self.assertTrue(data[-1]["forming"])
        self.assertFalse(any(b["forming"] for b in data[:-1]))
        self.assertEqual(self.service.chart("1m"), data)
        fetch.assert_called_once_with("1m", 100)
        self.service.chart("4h")
        self.assertEqual(fetch.call_count, 2)
        after = self.service.status()
        for key in ("running", "summary", "interval", "trades", "candles"):
            self.assertEqual(before[key], after[key])

    @patch("market.live_snapshot", side_effect=TimeoutError)
    def test_invalid_and_unavailable(self, fetch):
        with self.assertRaises(ValueError):
            self.service.chart("3m")
        fetch.assert_not_called()
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                self.service.chart("1h")
        fetch.assert_called_once()
