"""Offline road-trip actions for the terminal Roadway agent."""

import asyncio
import json
import math
import re
import sqlite3
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from os import getenv
from pathlib import Path
from secrets import token_hex
from time import time
from unicodedata import normalize

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / ".road-trip-data" / "western"
VEHICLES = {"car": "auto", "motorcycle": "motorcycle"}
SETTLEMENTS = ("city", "town", "village", "hamlet", "suburb")
POI_KINDS = ("fuel", "toilets", "food", "attraction", "lodging")


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float
    kind: str = "coordinate"
    place_id: int | None = None
    exact_name: bool = False

    def location(self) -> dict:
        return {"lat": self.lat, "lon": self.lon, "radius": 2500}

    def choice(self) -> dict:
        return {
            "reference": f"osm:{self.place_id}",
            "name": self.name,
            "kind": self.kind,
            "lat": self.lat,
            "lon": self.lon,
        }


@dataclass
class Route:
    points: list[Place]
    vehicle: str
    raw: dict

    def summary(self) -> dict:
        return {
            "distance_km": round(self.raw["distance"] / 1000, 2),
            "drive_minutes": round(self.raw["duration"] / 60, 1),
            "legs": [
                {
                    "from": start.name,
                    "to": end.name,
                    "distance_km": round(leg["distance"] / 1000, 2),
                    "drive_minutes": round(leg["duration"] / 60, 1),
                }
                for start, end, leg in zip(
                    self.points[:-1], self.points[1:], self.raw["legs"], strict=True
                )
            ],
        }


@dataclass
class RoadTripSession:
    live_location: bool
    location: Place | None = None
    captured_at: float = 0
    routes: dict[str, Route] = field(default_factory=dict)

    def save(self, route: Route) -> str:
        if len(self.routes) >= 12:
            del self.routes[next(iter(self.routes))]
        reference = token_hex(6)
        self.routes[reference] = route
        return reference


_current_session: ContextVar[RoadTripSession | None] = ContextVar(
    "road_trip", default=None
)


@contextmanager
def road_trip_session(*, live_location: bool = False):
    session = RoadTripSession(live_location)
    token = _current_session.set(session)
    try:
        yield session
    finally:
        _current_session.reset(token)


class TripError(Exception):
    def __init__(self, status: str, **details):
        self.result = {"status": status, **details}


def poi_category(amenity: str | None, tourism: str | None) -> str | None:
    if amenity == "fuel":
        return "fuel"
    if amenity == "toilets":
        return "toilets"
    if amenity in {"cafe", "fast_food", "restaurant", "food_court"}:
        return "food"
    if tourism in {"attraction", "viewpoint", "museum", "picnic_site"}:
        return "attraction"
    if tourism in {"hotel", "guest_house", "hostel", "motel", "camp_site"}:
        return "lodging"
    return None


def _data_dir() -> Path:
    return Path(getenv("ROAD_TRIP_DATA_DIR", str(DEFAULT_DATA_DIR))).expanduser()


def _data_timestamp() -> str:
    try:
        return json.loads((_data_dir() / "metadata.json").read_text(encoding="utf-8"))[
            "data_timestamp"
        ]
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


@contextmanager
def _places():
    path = _data_dir() / "places.sqlite"
    if not path.is_file():
        raise TripError("data_unavailable", dataset="place index")
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        yield db
    except sqlite3.Error as error:
        raise TripError("data_unavailable", dataset="place index") from error
    finally:
        db.close()


def _session() -> RoadTripSession:
    session = _current_session.get()
    if session is None:
        raise TripError("terminal_session_required")
    return session


def _valid_point(lat: float, lon: float) -> bool:
    return -90 <= lat <= 90 and -180 <= lon <= 180


def place_search_key(name: str) -> str:
    return " ".join(normalize("NFKC", name).casefold().split())


def _lookup(query: str, limit: int = 5) -> list[Place]:
    key = place_search_key(query[:160])
    if not key:
        return []
    with _places() as db:
        rows = db.execute(
            """
            WITH matching AS (
                SELECT place_id, MAX(key = ?) AS exact_name
                FROM names WHERE key >= ? AND key < ? GROUP BY place_id
            )
            SELECT p.name, p.lat, p.lon, p.kind, p.id, m.exact_name
            FROM matching m JOIN places p ON p.id = m.place_id
            ORDER BY m.exact_name DESC,
                CASE p.kind WHEN 'city' THEN 0 WHEN 'town' THEN 1 ELSE 2 END,
                p.name, p.id LIMIT ?
        """,
            (key, key, key + chr(0x10FFFF), limit),
        ).fetchall()
    return [Place(*row) for row in rows]


def _resolve(value: str) -> Place:
    value = value.strip()
    if value == "current_location":
        session = _session()
        if session.location is None or time() - session.captured_at > 300:
            raise TripError("needs_location")
        return session.location
    if re.fullmatch(r"osm:\d{1,18}", value):
        with _places() as db:
            row = db.execute(
                "SELECT name, lat, lon, kind, id FROM places WHERE id = ?",
                (int(value[4:]),),
            ).fetchone()
        if row:
            return Place(*row)
        raise TripError("place_not_found", query=value)
    parts = value.split(",")
    if len(parts) == 2:
        try:
            lat, lon = map(float, parts)
        except ValueError:
            pass
        else:
            if not _valid_point(lat, lon):
                raise TripError("invalid_coordinates")
            return Place("Pinned location", lat, lon)
    matches = _lookup(value)
    exact = [place for place in matches if place.exact_name]
    if len(exact) == 1:
        return exact[0]
    if matches:
        raise TripError(
            "needs_place_choice",
            query=value,
            choices=[place.choice() for place in matches],
        )
    raise TripError("place_not_found", query=value)


async def get_current_location() -> dict:
    """Request one Mac location fix for a user who asked to start from here."""
    try:
        session = _session()
    except TripError as error:
        return error.result
    if not session.live_location or sys.platform != "darwin":
        return {"status": "location_not_enabled"}
    if session.location and time() - session.captured_at <= 300:
        return {"status": "ok", "reference": "current_location"}
    helper = (
        DEFAULT_DATA_DIR.parent
        / "Road Trip Location.app/Contents/MacOS/road-trip-location"
    )
    if not helper.is_file():
        return {"status": "location_helper_missing"}
    try:
        process = await asyncio.create_subprocess_exec(
            str(helper),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=44)
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
        payload = json.loads(stdout)
        if payload.get("status") != "ok":
            status = payload.get("status")
            if status in {
                "permission_denied",
                "location_timeout",
                "location_services_disabled",
            }:
                return {"status": status}
            return {"status": "location_unavailable"}
        lat = float(payload["lat"])
        lon = float(payload["lon"])
        timestamp = float(payload["timestamp"])
        accuracy = float(payload["accuracy_m"])
    except TimeoutError:
        return {"status": "location_timeout"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"status": "location_unavailable"}

    if not _valid_point(lat, lon) or not -30 <= time() - timestamp <= 300:
        return {"status": "location_unavailable"}
    if not 0 <= accuracy <= 500:
        return {"status": "location_inaccurate"}
    session.location = Place("Current location", lat, lon)
    session.captured_at = timestamp
    return {
        "status": "ok",
        "reference": "current_location",
        "accuracy_m": math.ceil(accuracy),
    }


def search_location(query: str) -> dict:
    """Find public places by name in the local OSM index and return selectable references."""
    try:
        places = _lookup(query)
    except TripError as error:
        return error.result
    return {
        "status": "ok" if places else "place_not_found",
        "choices": [p.choice() for p in places],
    }


def _actor():
    path = _data_dir() / "valhalla.json"
    if not path.is_file() or not (path.parent / "tiles").is_dir():
        raise TripError("data_unavailable", dataset="routing graph")
    try:
        from valhalla import Actor

        config = json.loads(path.read_text(encoding="utf-8"))
        config["mjolnir"]["tile_dir"] = str((path.parent / "tiles").resolve())
        return Actor(config)
    except (
        ImportError,
        OSError,
        RuntimeError,
        ValueError,
        AttributeError,
        KeyError,
        TypeError,
    ) as error:
        raise TripError("data_unavailable", dataset="routing graph") from error


def _route(
    actor, points: list[Place], vehicle: str, *, alternatives: bool = False
) -> list[Route]:
    request = {
        "locations": [place.location() for place in points],
        "costing": VEHICLES[vehicle],
        "format": "osrm",
        "shape_format": "geojson",
        "alternates": int(alternatives and len(points) == 2),
    }
    try:
        result = actor.route(request)
    except (RuntimeError, ValueError) as error:
        raise TripError("no_route") from error
    routes = result.get("routes", [])
    if not routes:
        raise TripError("no_route")
    return [Route(points, vehicle, route) for route in routes]


def get_routes(
    origin: str,
    destination: str,
    vehicle: str,
    waypoints: list[str] | None = None,
    round_trip: bool = False,
    alternatives: bool = False,
) -> dict:
    """Calculate local car or motorcycle routes. Locations accept a place name, an OSM reference, lat,lon, or current_location for the origin."""
    if vehicle not in VEHICLES:
        return {"status": "invalid_vehicle", "choices": list(VEHICLES)}
    if waypoints and len(waypoints) > 8:
        return {"status": "too_many_waypoints", "maximum": 8}
    try:
        session = _session()
        points = [
            _resolve(value) for value in [origin, *(waypoints or []), destination]
        ]
        if round_trip:
            points.append(points[0])
        routes = _route(_actor(), points, vehicle, alternatives=alternatives)
        return {
            "status": "ok",
            "source": "Valhalla / OpenStreetMap",
            "map_data_timestamp": _data_timestamp(),
            "vehicle": vehicle,
            "traffic": "offline_estimate",
            "routes": [
                route.summary() | {"route_id": session.save(route)} for route in routes
            ],
        }
    except TripError as error:
        return error.result


def _nearby(
    db, lat: float, lon: float, radius: float, kinds: tuple[str, ...], limit: int
) -> list[Place]:
    placeholders = ", ".join("?" for _ in kinds)
    lon_radius = radius / max(0.1, math.cos(math.radians(lat)))
    rows = db.execute(
        f"""
        SELECT p.name, p.lat, p.lon, p.kind, p.id
        FROM places p
        WHERE p.lat BETWEEN ? AND ? AND p.lon BETWEEN ? AND ?
            AND p.kind IN ({placeholders})
        ORDER BY ((p.lat - ?) * (p.lat - ?)) + ((p.lon - ?) * (p.lon - ?)), p.id
        LIMIT ?
    """,
        (
            lat - radius,
            lat + radius,
            lon - lon_radius,
            lon + lon_radius,
            *kinds,
            lat,
            lat,
            lon,
            lon,
            limit,
        ),
    )
    return [Place(*row) for row in rows]


def suggest_destinations(origin: str, max_drive_minutes: int, vehicle: str) -> dict:
    """Find nearby named settlements ranked by driving time within the requested one-way time cap."""
    if vehicle not in VEHICLES or not 15 <= max_drive_minutes <= 480:
        return {
            "status": "invalid_search",
            "vehicle_choices": list(VEHICLES),
            "drive_minutes_range": [15, 480],
        }
    try:
        start = _resolve(origin)
        radius = max_drive_minutes / 60 / 1.11
        with _places() as db:
            candidates = _nearby(db, start.lat, start.lon, radius, ("city", "town"), 32)
        candidates = [
            candidate
            for candidate in candidates
            if math.hypot(candidate.lat - start.lat, candidate.lon - start.lon) > 0.045
        ]
        if not candidates:
            return {"status": "ok", "destinations": []}
        try:
            result = _actor().matrix(
                {
                    "sources": [start.location()],
                    "targets": [place.location() for place in candidates],
                    "costing": VEHICLES[vehicle],
                    "units": "kilometers",
                }
            )
        except (ValueError, RuntimeError) as error:
            raise TripError("no_route") from error
        ranked = sorted(
            (
                leg
                for leg in result["sources_to_targets"][0]
                if leg["time"] is not None and 0 < leg["time"] <= max_drive_minutes * 60
            ),
            key=lambda leg: leg["time"],
        )
        return {
            "status": "ok",
            "destinations": [
                candidates[leg["to_index"]].choice()
                | {
                    "drive_minutes": round(leg["time"] / 60, 1),
                    "distance_km": leg["distance"],
                }
                for leg in ranked[:6]
            ],
        }
    except TripError as error:
        return error.result


def _saved_route(route_id: str) -> Route:
    route = _session().routes.get(route_id)
    if route is None:
        raise TripError("route_not_found")
    return route


def find_route_stops(
    route_id: str, category: str, max_detour_minutes: int = 20
) -> dict:
    """Find an OSM fuel, food, toilets, attraction or lodging stop and verify its driving detour."""
    if category not in POI_KINDS or not 1 <= max_detour_minutes <= 60:
        return {"status": "invalid_stop_search", "categories": list(POI_KINDS)}
    try:
        route = _saved_route(route_id)
        shape = route.raw["geometry"]["coordinates"]
        step = max(1, len(shape) // 12)
        candidates: dict[int, tuple[float, Place, int]] = {}
        points = route.points
        with _places() as db:
            for lon, lat in shape[::step]:
                for place in _nearby(db, lat, lon, 0.025, (category,), 4):
                    distance = math.hypot(lat - place.lat, lon - place.lon)
                    position = min(
                        range(1, len(points)),
                        key=lambda index: (
                            math.hypot(
                                place.lat - points[index - 1].lat,
                                place.lon - points[index - 1].lon,
                            )
                            + math.hypot(
                                place.lat - points[index].lat,
                                place.lon - points[index].lon,
                            )
                        ),
                    )
                    previous = candidates.get(place.place_id)
                    if previous is None or distance < previous[0]:
                        candidates[place.place_id] = (distance, place, position)
        if not candidates:
            return {"status": "ok", "stops": []}
        actor = _actor()
        verified = []
        for _, place, position in sorted(candidates.values(), key=lambda item: item[0])[
            :12
        ]:
            try:
                reroute = _route(
                    actor,
                    [*points[:position], place, *points[position:]],
                    route.vehicle,
                )[0]
            except TripError as error:
                if error.result["status"] == "no_route":
                    continue
                raise
            extra = max(0, reroute.raw["duration"] - route.raw["duration"]) / 60
            if extra <= max_detour_minutes:
                verified.append(
                    place.choice()
                    | {
                        "extra_drive_minutes": round(extra, 1),
                        "opening_hours": "unknown",
                        "insert_before_leg_stop": position,
                    }
                )
        return {
            "status": "ok",
            "stops": sorted(verified, key=lambda item: item["extra_drive_minutes"])[:5],
        }
    except TripError as error:
        return error.result


def build_itinerary(route_id: str, max_daily_drive_minutes: int = 360) -> dict:
    """Group the saved route's verified legs into days under a daily driving cap."""
    if not 1 <= max_daily_drive_minutes <= 1440:
        return {"status": "invalid_daily_cap"}
    try:
        route = _saved_route(route_id)
    except TripError as error:
        return error.result
    days, day, seconds = [], [], 0.0
    cap = max_daily_drive_minutes * 60
    for leg, raw_leg in zip(route.summary()["legs"], route.raw["legs"], strict=True):
        drive = raw_leg["duration"]
        if drive > cap:
            return {
                "status": "needs_overnight_waypoint",
                "leg": leg,
                "daily_cap_minutes": max_daily_drive_minutes,
            }
        if day and seconds + drive > cap:
            days.append({"legs": day, "drive_minutes": round(seconds / 60, 1)})
            day, seconds = [], 0.0
        day.append(leg)
        seconds += drive
    if day:
        days.append({"legs": day, "drive_minutes": round(seconds / 60, 1)})
    return {"status": "ok", "days": days, "timing": "driving_only"}


def estimate_trip_cost(
    route_id: str,
    mileage_km_per_litre: float,
    fuel_price_inr: float,
    other_expenses_inr: float | None = None,
) -> dict:
    """Estimate fuel cost for the saved route and add any user-provided expense subtotal."""
    if not 0 < mileage_km_per_litre <= 250 or not 0 < fuel_price_inr <= 1000:
        return {"status": "invalid_fuel_inputs"}
    if other_expenses_inr is not None and (
        not math.isfinite(other_expenses_inr) or other_expenses_inr < 0
    ):
        return {"status": "invalid_expenses"}
    try:
        route = _saved_route(route_id)
    except TripError as error:
        return error.result
    litres = route.raw["distance"] / 1000 / mileage_km_per_litre
    fuel = litres * fuel_price_inr
    return {
        "status": "ok",
        "fuel_litres": round(litres, 2),
        "fuel_inr": round(fuel, 2),
        "other_expenses_inr": other_expenses_inr,
        "known_subtotal_inr": round(fuel + (other_expenses_inr or 0), 2),
        "price_source": "user_input",
        "unverified_costs": ["tolls", "meals", "lodging", "other expenses"],
    }
