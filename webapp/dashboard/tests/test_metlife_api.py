"""Ingest (POST /api/refresh/metlife/) and read (GET /api/metlife/) endpoints."""

import json
import os
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.test import TestCase

from dashboard.models import CachedResult
from dashboard.services.metlife_forecast import MAX_BODY
from dashboard.tests.metlife_sample import sample_forecast

REFRESH_URL = "/api/refresh/metlife/"
READ_URL = "/api/metlife/"
SECRET = "s3cret-for-tests"


def _utc(*args):
    return datetime(*args, tzinfo=dt_timezone.utc)


class MetlifeApiTestCase(TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"METLIFE_PUBLISH_SECRET": SECRET})
        env.start()
        self.addCleanup(env.stop)
        clock = mock.patch("django.utils.timezone.now")
        self.now = clock.start()
        self.addCleanup(clock.stop)
        self.now.return_value = _utc(2026, 12, 21, 23, 20)

    def post(self, body=None, token=SECRET):
        if body is None:
            body = sample_forecast()
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token is not None else {}
        return self.client.post(REFRESH_URL, data=body,
                                content_type="application/json", **headers)

    def stored(self):
        return CachedResult.objects.get(key="metlife_forecast").readings


class AuthTests(MetlifeApiTestCase):
    def assert_refused(self, response):
        self.assertEqual(response.status_code, 401)
        self.assertEqual(CachedResult.objects.count(), 0)

    def test_no_secret_configured_refuses(self):
        os.environ.pop("METLIFE_PUBLISH_SECRET")
        for token in (SECRET, "", "None", None):
            self.assert_refused(self.post(token=token))

    def test_wrong_secret_401(self):
        self.assert_refused(self.post(token="wrong"))
        self.assert_refused(self.post(token=None))

    def test_cron_secret_does_not_work(self):
        with mock.patch.dict(os.environ, {"CRON_SECRET": "cron-for-tests"}):
            self.assert_refused(self.post(token="cron-for-tests"))

    def test_get_on_refresh_405(self):
        response = self.client.get(REFRESH_URL, HTTP_AUTHORIZATION=f"Bearer {SECRET}")
        self.assertEqual(response.status_code, 405)


class IngestTests(MetlifeApiTestCase):
    def assert_rejected(self, response):
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(response.json()), ["error"])
        self.assertEqual(CachedResult.objects.count(), 0)

    def test_good_post_stores(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True, "issue_time": "2026-12-21T22:00Z"})
        self.assertEqual(self.stored()["issue_time"], "2026-12-21T22:00Z")
        self.assertEqual(self.stored()["received"], "2026-12-21T23:20:00+00:00")
        self.assertNotIn("device", self.stored())

    def test_csrf_not_required(self):
        client = self.client_class(enforce_csrf_checks=True)
        response = client.post(REFRESH_URL, data=json.dumps(sample_forecast()),
                               content_type="application/json",
                               HTTP_AUTHORIZATION=f"Bearer {SECRET}")
        self.assertEqual(response.status_code, 200)

    def test_rejected_body_400_stores_nothing(self):
        self.assert_rejected(self.post(sample_forecast(test=True)))

    def test_rejection_reason_is_logged(self):
        with self.assertLogs("dashboard.views.metlife", "INFO") as logs:
            self.post(sample_forecast(test=True))
        self.assertIn("metlife forecast rejected: test is not false", logs.output[0])

    def test_non_utf8_body_400(self):
        self.assert_rejected(self.post(b"\xff\xfe"))

    def test_not_json_400(self):
        response = self.post(b"<script>not json</script>")
        self.assert_rejected(response)
        self.assertNotIn(b"script", response.content)

    def test_oversize_body_400(self):
        body = json.dumps(sample_forecast()).encode() + b" " * MAX_BODY
        self.assert_rejected(self.post(body))

    def test_older_issue_409_keeps_newer(self):
        self.post()
        response = self.post(sample_forecast("2026-12-21T16:00Z"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(list(response.json()), ["error"])
        self.assertEqual(self.stored()["issue_time"], "2026-12-21T22:00Z")

    def test_same_issue_replaces(self):
        self.post()
        response = self.post(sample_forecast(model="rerun"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.stored()["model"], "rerun")

    def test_newer_issue_replaces(self):
        self.post(sample_forecast("2026-12-21T16:00Z"))
        self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.stored()["issue_time"], "2026-12-21T22:00Z")

    def test_other_cache_rows_untouched(self):
        CachedResult.objects.create(key="latest", results=[{"keep": 1}])
        self.post()
        self.assertEqual(CachedResult.objects.get(key="latest").results, [{"keep": 1}])


class ReadTests(MetlifeApiTestCase):
    def test_read_before_any(self):
        response = self.client.get(READ_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"available": False})

    def test_read_after_post(self):
        self.post()
        data = self.client.get(READ_URL).json()
        self.assertIs(data["available"], True)
        self.assertEqual(data["issue_time"], "2026-12-21T22:00Z")
        self.assertEqual(data["age_hours"], 1.3)
        self.assertIs(data["stale"], False)
        self.assertEqual(len(data["forecast"]), 52)

    def test_stale_only_past_eight_hours(self):
        self.post()
        self.now.return_value = _utc(2026, 12, 22, 6, 0)
        self.assertIs(self.client.get(READ_URL).json()["stale"], False)
        self.now.return_value = _utc(2026, 12, 22, 6, 1)
        self.assertIs(self.client.get(READ_URL).json()["stale"], True)

    def test_head_on_read_200(self):
        self.assertEqual(self.client.head(READ_URL).status_code, 200)

    def test_post_on_read_405(self):
        self.assertEqual(self.client.post(READ_URL).status_code, 405)
