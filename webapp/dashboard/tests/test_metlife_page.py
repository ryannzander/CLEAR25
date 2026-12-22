"""Public page /metlife/: context builder and rendered HTML."""

from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.test import TestCase
from django.utils.html import escape

from dashboard.models import CachedResult
from dashboard.services.metlife_forecast import page_context
from dashboard.tests.metlife_sample import PLACES, sample_forecast

PAGE_URL = "/metlife/"
STALE_BANNER = "This forecast is out of date"
NO_ALERT = "No smoke alert in the next 12 hours"
STALE_NO_ALERT = "No smoke alert was forecast for the 12 hours after it was issued"
OUT_OF_DATE_LINE = "Out of date: issued"
WINDOW_PASSED = "12-hour window has passed"
QUANTILES = ("q05", "q25", "q50", "q75", "q95")


def _utc(*args):
    return datetime(*args, tzinfo=dt_timezone.utc)


NOW = _utc(2026, 12, 21, 23, 20)     # 1 h 20 min after the sample's issue time


def _readings(**overrides):
    """A stored forecast, shaped like the cleaner's output."""
    return {**sample_forecast(**overrides), "places": list(PLACES)}


class MetlifePageTests(TestCase):
    def setUp(self):
        clock = mock.patch("django.utils.timezone.now")
        self.now = clock.start()
        self.addCleanup(clock.stop)
        self.now.return_value = NOW

    def get(self, readings=None):
        CachedResult.objects.create(key="metlife_forecast",
                                    readings=readings or _readings())
        return self.client.get(PAGE_URL)

    def test_page_without_forecast(self):
        response = self.client.get(PAGE_URL)
        self.assertContains(response, "The first forecast has not arrived yet")
        self.assertContains(response, "not an official air-quality alert")
        self.assertNotContains(response, STALE_BANNER)

    def test_page_fresh(self):
        response = self.get()
        for place in PLACES:
            self.assertContains(response, escape(place))
        self.assertContains(response, "now about 4")
        self.assertContains(response, "Please note")
        for note in _readings()["notes"]:
            self.assertContains(response, note)
        self.assertContains(response, "not an official air-quality alert")
        self.assertContains(response, "Mon 21 Dec 05 PM")
        self.assertContains(response, "1 hour ago")
        self.assertContains(response, 'class="mf-band', count=8)
        self.assertContains(response, 'class="mf-line"', count=4)
        self.assertContains(response, NO_ALERT, count=4)
        self.assertNotContains(response, STALE_BANNER)
        self.assertNotContains(response, OUT_OF_DATE_LINE)
        self.assertNotContains(response, "at issue time")

    def test_page_stale(self):
        self.now.return_value = _utc(2026, 12, 22, 6, 1)     # issue + 8 h 1 min
        response = self.get()
        self.assertContains(response, STALE_BANNER)
        self.assertContains(response, OUT_OF_DATE_LINE, count=4)
        self.assertContains(response, "at issue time about 4")
        self.assertContains(response, STALE_NO_ALERT, count=4)
        self.assertNotContains(response, "now about")
        self.assertNotContains(response, "in the next 12 hours")
        self.assertNotContains(response, "next 12 hours")
        self.assertNotContains(response, WINDOW_PASSED)

    def test_page_older_than_the_window(self):
        self.now.return_value = _utc(2026, 12, 22, 10, 0)    # exactly issue + 12 h
        self.assertNotContains(self.get(), WINDOW_PASSED)
        self.now.return_value = _utc(2026, 12, 22, 10, 1)
        self.assertContains(self.client.get(PAGE_URL), WINDOW_PASSED)

    def test_stale_alert_reads_as_past(self):
        self.now.return_value = _utc(2026, 12, 22, 6, 1)
        readings = _readings()
        readings["forecast"][3]["call30"] = True
        response = self.get(readings)
        self.assertContains(
            response,
            "Smoke alert was forecast when issued: at least a 1 in 4 chance of "
            "reaching 30 µg/m³ by Mon 21 Dec 08 PM")
        self.assertNotContains(response, "Smoke alert: at least")
        self.assertContains(response, STALE_NO_ALERT, count=3)

    def test_head_on_page_200(self):
        self.assertEqual(self.client.head(PAGE_URL).status_code, 200)

    def test_alert_text(self):
        readings = _readings()
        readings["forecast"][3]["call30"] = True             # first place, h 3
        response = self.get(readings)
        self.assertContains(
            response,
            "Smoke alert: at least a 1 in 4 chance of reaching 30 µg/m³ "
            "by Mon 21 Dec 08 PM",
        )
        self.assertContains(response, "Smoke alert", count=1)
        self.assertContains(response, NO_ALERT, count=3)

    def test_place_name_escaped(self):
        readings = _readings()
        hostile = "<script>x</script>"
        readings["places"][0] = hostile
        for row in readings["forecast"][:13]:
            row["station"] = hostile
        response = self.get(readings)
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, hostile)

    def test_city_chance_lines(self):
        response = self.get()
        self.assertContains(
            response, "30 µg/m³: 1% within 3 h · 2% within 6 h · 3% within 12 h")
        self.assertContains(
            response, "60 µg/m³: 0% within 3 h · 1% within 6 h · 1% within 12 h")

    def test_details_block(self):
        readings = _readings()
        del readings["targets"]["Paterson"]
        response = self.get(readings)
        self.assertContains(response, "Model: tl_final, mean of 3 members, calibrated")
        self.assertContains(response, readings["problems_while_reading"][0])
        self.assertContains(
            response,
            "Jersey City: monitor values in 22 of the last 22 hours used, newest 2 h ago")
        self.assertContains(
            response,
            "Paterson: monitor values in — of the last 22 hours used, newest — h ago")

    def test_chart_names_its_place(self):
        response = self.get()
        for place in PLACES:
            self.assertContains(
                response, f'aria-label="12-hour PM2.5 forecast for {escape(place)}, highest')

    def test_nav_link(self):
        html = self.client.get(PAGE_URL).content.decode()
        self.assertRegex(html, r'<a href="/metlife/"[^>]*aria-current="page"')


class PageContextTests(TestCase):
    def test_no_readings(self):
        self.assertIs(page_context(None, NOW)["available"], False)

    def test_peak_and_range(self):
        readings = _readings()
        row = readings["forecast"][5]
        row.update(q05=2.4, q25=20.4, q50=40.6, q75=50.7, q95=71.7)
        card = page_context(readings, NOW)["cards"][0]
        self.assertEqual(card["now"], 4)
        self.assertEqual(card["peak"], 41)
        self.assertEqual(card["peak_at"], row["valid_new_york"])
        self.assertEqual((card["low"], card["high"]), (20, 51))

    def test_shared_ymax(self):
        readings = _readings()
        readings["forecast"][20]["q95"] = 41.2
        cards = page_context(readings, NOW)["cards"]
        self.assertEqual([card["svg"]["ymax"] for card in cards], [45] * 4)

    def test_chart_all_zero(self):
        readings = _readings()
        for row in readings["forecast"]:
            row.update(dict.fromkeys(QUANTILES, 0))
        svg = page_context(readings, NOW)["cards"][0]["svg"]
        self.assertEqual(svg["ymax"], 20)
        line = svg["line"].split()
        self.assertEqual(len(line), 13)
        self.assertEqual((line[0], line[-1]), ("10.0,110.0", "290.0,110.0"))
        self.assertEqual(len(svg["band90"].split()), 26)
        self.assertEqual([x for x, _ in svg["ticks"]], [10, 103, 197, 290])
        self.assertEqual(svg["ticks"][0][1], "05 PM")

    def test_chart_negative_quantile_stays_on_the_baseline(self):
        readings = _readings()
        readings["forecast"][0]["q05"] = -40
        svg = page_context(readings, NOW)["cards"][0]["svg"]
        self.assertEqual(svg["band90"].split()[-1], "10.0,110.0")

    def test_call60_wins_over_call30(self):
        readings = _readings()
        readings["forecast"][2]["call30"] = True
        readings["forecast"][7]["call60"] = True
        card = page_context(readings, NOW)["cards"][0]
        self.assertIn("reaching 60 µg/m³", card["alert"])
        self.assertIn(readings["forecast"][7]["valid_new_york"], card["alert"])

    def test_city_chances_and_coverage(self):
        readings = _readings()
        del readings["targets"]["Paterson"]
        context = page_context(readings, NOW)
        self.assertEqual(context["chance30"], [(3, 1), (6, 2), (12, 3)])
        self.assertEqual(context["chance60"], [(3, 0), (6, 1), (12, 1)])
        self.assertEqual(context["cards"][0]["monitor_hours"], 22)
        self.assertEqual(context["cards"][0]["newest_hours_ago"], 2)
        self.assertIsNone(context["cards"][3]["monitor_hours"])
        self.assertIsNone(context["cards"][3]["newest_hours_ago"])

    def test_age_text(self):
        def age_text(*now):
            return page_context(_readings(), _utc(*now))["age_text"]

        self.assertEqual(age_text(2026, 12, 21, 22, 30), "less than an hour ago")
        self.assertEqual(age_text(2026, 12, 21, 23, 0), "1 hour ago")
        self.assertEqual(age_text(2026, 12, 22, 1, 0), "3 hours ago")
