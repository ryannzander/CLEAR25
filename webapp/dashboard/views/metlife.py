"""MetLife PM2.5 forecast: ingest from the forecasting VM, public read, and page.

The forecast is made on a separate Linux VM, which POSTs it here. Validation lives in
services/metlife_forecast.py. Writes only CachedResult(key="metlife_forecast"); never
touches evaluate.py or CachedResult(key="latest").
"""

import logging
import os

from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from ..models import CachedResult
from ..services.metlife_forecast import (
    STALE_HOURS,
    ForecastRejected,
    age_hours,
    clean_forecast,
    page_context,
)
from .utils import timing_safe_token_compare

logger = logging.getLogger(__name__)

METLIFE_KEY = "metlife_forecast"     # <= 20 chars (CachedResult.key max_length)


@csrf_exempt
@require_http_methods(["POST"])
def api_refresh_metlife(request):
    """Store a forecast. METLIFE_PUBLISH_SECRET-gated; CSRF-exempt (external caller).

    Refuses (409) an issue time older than the stored one; the same one replaces it."""
    secret = os.environ.get("METLIFE_PUBLISH_SECRET", "")
    auth_header = request.headers.get("Authorization", "")
    expected = f"Bearer {secret}" if secret else ""
    if not secret or not timing_safe_token_compare(auth_header, expected):
        return JsonResponse({"error": "Unauthorized"}, status=401)

    now = timezone.now()
    try:
        clean = clean_forecast(request.body, now)
    except ForecastRejected as exc:
        # The reason is built from our own field names, never from request values.
        logger.info("metlife forecast rejected")
        return JsonResponse({"error": str(exc)}, status=400)

    issue_time = clean["issue_time"]
    with transaction.atomic():
        row = CachedResult.objects.select_for_update().filter(key=METLIFE_KEY).first()
        # Both are 'YYYY-MM-DDTHH:00Z', so string order is time order.
        if row and row.readings["issue_time"] > issue_time:
            logger.info("metlife forecast %s refused: older than stored", issue_time)
            return JsonResponse({"error": "older than the stored forecast"}, status=409)
        CachedResult.objects.update_or_create(
            key=METLIFE_KEY,
            defaults={"readings": {**clean, "received": now.isoformat()},
                      "results": [], "city_alerts": {}})
    logger.info("metlife forecast %s stored", issue_time)
    return JsonResponse({"ok": True, "issue_time": issue_time})


@require_http_methods(["GET"])
def api_metlife(request):
    """Public read of the latest MetLife forecast, with its age."""
    row = CachedResult.objects.filter(key=METLIFE_KEY).first()
    if row is None:
        return JsonResponse({"available": False})
    age = age_hours(row.readings["issue_time"], timezone.now())
    return JsonResponse({**row.readings, "available": True,
                         "age_hours": round(age, 1), "stale": age > STALE_HOURS})


@require_http_methods(["GET"])
def metlife_page(request):
    """Public server-rendered page for the latest MetLife forecast."""
    row = CachedResult.objects.filter(key=METLIFE_KEY).first()
    context = page_context(row.readings if row else None, timezone.now())
    return render(request, "dashboard/metlife.html",
                  {**context, "active_nav": "metlife"})
