import re
from datetime import UTC, date, datetime
from os import getenv
from urllib.parse import quote

from httpx import AsyncClient, RequestError

from .railway_links import get_official_railway_link

API_URL = "https://api.railradar.in/v1"
SOURCE = "RailRadar (independent railway data)"
MAX_TRAINS = 15


def _result(status: str, **fields) -> dict:
    return {"status": status, "source": SOURCE, **fields}


async def _request(path: str, params: dict[str, str]) -> dict:
    key = getenv("RAILRADAR_API_KEY", "").strip()
    if not key:
        return _result("not_configured")

    try:
        async with AsyncClient(timeout=20) as client:
            response = await client.get(
                f"{API_URL}{path}",
                params=params,
                headers={"Authorization": f"Bearer {key}"},
            )
    except RequestError:
        return _result("provider_unavailable")

    if not response.is_success:
        status = {
            400: "invalid_query",
            401: "provider_access_denied",
            403: "provider_access_denied",
            404: "not_found",
            429: "provider_rate_limited",
        }.get(response.status_code, "provider_unavailable")
        return _result(status)

    try:
        payload = response.json()
    except ValueError:
        return _result("invalid_provider_response")
    if (
        not isinstance(payload, dict)
        or payload.get("success") is not True
        or not isinstance(payload.get("data"), dict)
    ):
        return _result("invalid_provider_response")

    return _result(
        "ok",
        data=payload["data"],
        fetched_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )


def _journey(origin: str, destination: str, boarding_date: str) -> tuple[str, str, str]:
    origin, destination = origin.strip().upper(), destination.strip().upper()
    if (
        not re.fullmatch(r"[A-Z0-9]{1,10}", origin)
        or not re.fullmatch(r"[A-Z0-9]{1,10}", destination)
        or origin == destination
    ):
        raise ValueError("Use two different railway station codes.")
    try:
        parsed = date.fromisoformat(boarding_date)
        if parsed.isoformat() != boarding_date:
            raise ValueError
    except ValueError:
        raise ValueError("Use a valid boarding date in YYYY-MM-DD format.") from None
    return origin, destination, boarding_date


async def search_direct_trains(
    origin: str, destination: str, boarding_date: str, include_city_stations: bool = False
) -> dict:
    """Find direct trains scheduled on a boarding date using RailRadar.

    Args:
        origin: Boarding station code.
        destination: Destination station code.
        boarding_date: Date at the boarding station in India, in YYYY-MM-DD format.
        include_city_stations: Include other stations in both metropolitan areas.
            Use only when the traveller specifies a city or accepts other stations.
    """
    try:
        origin, destination, boarding_date = _journey(origin, destination, boarding_date)
    except ValueError as error:
        return _result("invalid_query", message=str(error))

    result = await _request(
        f"/trains/between/{origin}/{destination}",
        {"date": boarding_date, "byCity": str(include_city_stations).lower()},
    )
    if result["status"] != "ok":
        return result

    data = result.pop("data")
    trains = data.get("trains")
    if not isinstance(trains, list) or not all(isinstance(train, dict) for train in trains):
        return _result("invalid_provider_response")
    return {
        **result,
        "boarding_date": boarding_date,
        "data_type": "scheduled_service",
        "matched_trains": len(trains),
        "trains": trains[:MAX_TRAINS],
    }


async def _reservation(
    endpoint: str,
    train_number: str,
    origin: str,
    destination: str,
    boarding_date: str,
    travel_class: str,
    quota: str,
) -> dict:
    try:
        origin, destination, boarding_date = _journey(origin, destination, boarding_date)
    except ValueError as error:
        return _result("invalid_query", message=str(error))

    train_number = train_number.strip().upper()
    if not re.fullmatch(r"[A-Z0-9 _/-]{1,20}", train_number):
        return _result("invalid_query", message="Use a train number from train search.")
    travel_class, quota = travel_class.strip().upper(), quota.strip().upper()
    if not (
        re.fullmatch(r"[A-Z0-9]{2}", travel_class) and re.fullmatch(r"[A-Z]{2}", quota)
    ):
        return _result(
            "invalid_query", message="Use class and quota codes such as 3A and GN."
        )

    result = await _request(
        f"/trains/{quote(train_number, safe='')}/{endpoint}",
        {
            "source": origin,
            "destination": destination,
            "journeyDate": boarding_date,
            "classCode": travel_class,
            "quotaCode": quota,
        },
    )
    if result["status"] == "provider_access_denied":
        result["official_service"] = get_official_railway_link("booking")
    return result


async def get_train_fare(
    train_number: str,
    origin: str,
    destination: str,
    boarding_date: str,
    travel_class: str,
    quota: str = "GN",
) -> dict:
    """Get RailRadar's estimated fare in INR for a specific train and segment.

    Args:
        train_number: Train number from train search, including any leading zeroes.
        origin: Exact boarding station code.
        destination: Exact destination station code.
        boarding_date: Boarding date in India in YYYY-MM-DD format.
        travel_class: Class code, e.g. SL, 3A, or 2A.
        quota: Quota code, e.g. GN for General or TQ for Tatkal.
    """
    result = await _reservation(
        "fare", train_number, origin, destination, boarding_date, travel_class, quota
    )
    if result["status"] != "ok":
        return result

    data = result.pop("data")
    breakdown = data.get("breakdown")
    if not isinstance(breakdown, dict) or breakdown.get("totalFare") is None:
        return _result("invalid_provider_response")
    return {
        **result,
        "data_type": "fare_estimate",
        "currency": "INR",
        "provider_generated_at": data.get("generatedAt"),
        "fare": breakdown,
    }


async def get_seat_availability_forecast(
    train_number: str,
    origin: str,
    destination: str,
    boarding_date: str,
    travel_class: str,
    quota: str = "GN",
) -> dict:
    """Get RailRadar's seat availability forecast for the exact requested date.

    Args:
        train_number: Train number from train search, including any leading zeroes.
        origin: Exact boarding station code.
        destination: Exact destination station code.
        boarding_date: Boarding date in India in YYYY-MM-DD format.
        travel_class: Class code, e.g. SL, 3A, or 2A.
        quota: Quota code, e.g. GN for General or TQ for Tatkal.
    """
    result = await _reservation(
        "seats", train_number, origin, destination, boarding_date, travel_class, quota
    )
    if result["status"] != "ok":
        return result

    data = result.pop("data")
    calendar = data.get("calendar")
    if not isinstance(calendar, list) or not all(isinstance(day, dict) for day in calendar):
        return _result("invalid_provider_response")
    forecast = next((day for day in calendar if day.get("date") == boarding_date), None)
    return {
        **result,
        "status": "ok" if forecast is not None else "no_forecast_for_date",
        "boarding_date": boarding_date,
        "data_type": "availability_forecast",
        "provider_generated_at": data.get("generatedAt"),
        "forecast": forecast,
    }
