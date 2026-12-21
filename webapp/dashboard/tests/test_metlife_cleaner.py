import json
from datetime import datetime, timezone

from django.test import SimpleTestCase

from dashboard.services.metlife_forecast import (
    MAX_BODY,
    ForecastRejected,
    clean_forecast,
)

from .metlife_sample import PLACES, sample_forecast

NOW = datetime(2026, 12, 21, 23, 20, tzinfo=timezone.utc)

OUTPUT_KEYS = {
    "issue_time", "created", "model", "notes", "problems_while_reading",
    "targets", "city", "places", "forecast",
}
ROW_KEYS = {
    "station", "h", "valid_utc", "valid_new_york", "q05", "q25", "q50", "q75",
    "q95", "p30", "p60", "call30", "call60",
}


def _clean(data):
    return clean_forecast(json.dumps(data).encode("utf-8"), NOW)


class CleanForecastTests(SimpleTestCase):
    def assertRejected(self, data):
        with self.assertRaises(ForecastRejected):
            _clean(data)

    def assertRawRejected(self, raw):
        with self.assertRaises(ForecastRejected):
            clean_forecast(raw, NOW)

    def test_accepts_sample(self):
        result = _clean(sample_forecast())
        self.assertEqual(set(result), OUTPUT_KEYS)
        self.assertEqual(len(result["forecast"]), 52)
        self.assertEqual(result["places"], list(PLACES))
        self.assertEqual(result["forecast"][0]["q50"], 3.8298)
        self.assertNotIn("inputs", result)

    def test_sorts_rows_by_place_then_hour(self):
        data = sample_forecast()
        data["forecast"].reverse()
        result = _clean(data)
        self.assertEqual(result["places"], list(reversed(PLACES)))
        self.assertEqual(
            [(r["station"], r["h"]) for r in result["forecast"]],
            [(place, h) for place in reversed(PLACES) for h in range(13)],
        )

    def test_drops_unknown_fields(self):
        data = sample_forecast(secret="x")
        data["forecast"][0]["extra"] = "x"
        data["targets"]["Elsewhere"] = {"hours_with_a_monitor": 1}
        data["targets"]["Paterson"]["extra"] = "x"
        result = _clean(data)
        self.assertNotIn("secret", result)
        self.assertEqual(set(result["forecast"][0]), ROW_KEYS)
        self.assertEqual(set(result["targets"]), set(PLACES))
        self.assertEqual(
            set(result["targets"]["Paterson"]),
            {"hours_with_a_monitor", "newest_value_hours_ago"},
        )

    def test_rejects_test_true(self):
        self.assertRejected(sample_forecast(test=True))

    def test_rejects_test_missing(self):
        data = sample_forecast()
        del data["test"]
        self.assertRejected(data)

    def test_rejects_test_zero(self):
        self.assertRejected(sample_forecast(test=0))

    def test_rejects_nan(self):
        data = sample_forecast()
        data["forecast"][0]["q50"] = float("nan")
        raw = json.dumps(data).encode("utf-8")
        self.assertIn(b'"q50": NaN', raw)
        self.assertRawRejected(raw)

    def test_rejects_nan_in_dropped_field(self):
        self.assertRejected(sample_forecast(model_seconds=float("inf")))

    def test_rejects_oversize(self):
        raw = json.dumps(sample_forecast()).encode("utf-8")
        self.assertRawRejected(raw.ljust(MAX_BODY + 1))

    def test_accepts_body_at_limit(self):
        raw = json.dumps(sample_forecast()).encode("utf-8")
        clean_forecast(raw.ljust(MAX_BODY), NOW)

    def test_rejects_unreadable_bodies(self):
        for raw in (b"", b"not json", b"\xff\xfe", b"[]", b"null", b"[" * 60000):
            with self.subTest(raw=raw[:10]):
                self.assertRawRejected(raw)

    def test_rejects_bad_issue_hour(self):
        self.assertRejected(sample_forecast("2026-12-21T21:00Z"))

    def test_rejects_future_issue(self):
        self.assertRejected(sample_forecast("2026-12-22T04:00Z"))

    def test_rejects_impossible_date(self):
        self.assertRejected(sample_forecast() | {"issue_time": "2026-13-21T22:00Z"})

    def test_rejects_row_count(self):
        data = sample_forecast()
        data["forecast"].pop()
        self.assertRejected(data)

    def test_rejects_missing_hour(self):
        data = sample_forecast()
        data["forecast"][12]["h"] = 11
        self.assertEqual(len(data["forecast"]), 52)
        self.assertRejected(data)

    def test_rejects_unordered_quantiles(self):
        data = sample_forecast()
        row = data["forecast"][5]
        row["q25"] = row["q50"] + 0.1
        self.assertRejected(data)

    def test_rejects_quantile_out_of_range(self):
        data = sample_forecast()
        data["forecast"][5]["q95"] = 2001
        self.assertRejected(data)

    def test_rejects_prob_out_of_range(self):
        data = sample_forecast()
        data["forecast"][0]["p30"] = 1.2
        self.assertRejected(data)

    def test_rejects_city_key_set(self):
        data = sample_forecast()
        data["city"]["p90_within3"] = 0.1
        self.assertRejected(data)

    def test_rejects_bool_as_number(self):
        data = sample_forecast()
        row = data["forecast"][0]
        row.update(q05=0, q25=0.5, q50=True)
        self.assertRejected(data)

    def test_rejects_non_bool_call(self):
        data = sample_forecast()
        data["forecast"][0]["call30"] = 0
        self.assertRejected(data)

    def test_rejects_long_string(self):
        self.assertRejected(sample_forecast(notes=["x" * 301]))

    def test_rejects_too_many_notes(self):
        self.assertRejected(sample_forecast(problems_while_reading=["x"] * 11))

    def test_rejects_unstorable_text(self):
        for text in ("\x00", "\ud800"):
            with self.subTest(text=ascii(text)):
                self.assertRejected(sample_forecast(notes=[text]))

    def test_targets_allow_null(self):
        data = sample_forecast()
        data["targets"]["Paterson"]["newest_value_hours_ago"] = None
        result = _clean(data)
        self.assertIsNone(result["targets"]["Paterson"]["newest_value_hours_ago"])
