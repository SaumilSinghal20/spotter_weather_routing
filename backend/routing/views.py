import json
import logging
from datetime import datetime, timezone

import requests
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .services import PlanError, build_plan

logger = logging.getLogger(__name__)


@require_GET
def health(request):
    return JsonResponse({"status": "ok"})


@csrf_exempt
@require_POST
def plan(request):
    try:
        body = json.loads(request.body or "{}")
        origin = str(body["origin"]).strip()
        destination = str(body["destination"]).strip()
        load_lb = float(body["load_lb"])
        every_miles = int(body.get("sample_miles", 25))
        departure = datetime.fromisoformat(
            str(body["departure"]).replace("Z", "+00:00"))
        if departure.tzinfo is None:
            departure = departure.replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse(
            {"error": "Send origin, destination, departure (ISO), load_lb, "
                      "and sample_miles (10, 25 or 50)."}, status=400)

    if not origin or not destination:
        return JsonResponse({"error": "Origin and destination are required."},
                            status=400)
    if every_miles not in (10, 25, 50):
        return JsonResponse({"error": "sample_miles must be 10, 25 or 50."},
                            status=400)
    if not 0 < load_lb <= 100_000:
        return JsonResponse({"error": "Load must be between 1 and 100,000 lb."},
                            status=400)

    try:
        return JsonResponse(build_plan(origin, destination, departure,
                                       load_lb, every_miles))
    except PlanError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    except requests.RequestException as exc:
        logger.warning("Upstream routing/weather failure: %s", exc)
        return JsonResponse(
            {"error": "A routing/weather service did not respond. "
                      "Please retry in a moment."}, status=502)
