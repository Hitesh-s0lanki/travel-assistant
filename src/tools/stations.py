import gzip
import json
import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from math import asin, cos, isfinite, radians, sin, sqrt
from pathlib import Path

STATION_SOURCE = "Indian Railway Data (community reference snapshot)"
LEGACY_CODES = {"BCT": "MMCT", "CSTM": "CSMT"}
NAME_ABBREVIATIONS = {"jn": "junction", "term": "terminus"}
RESULT_LIMIT = 10


@dataclass(frozen=True)
class Station:
    code: str
    name: str
    address: str
    latitude: float | None = None
    longitude: float | None = None

    def summary(self) -> dict[str, str]:
        return {"code": self.code, "name": self.name, "address": self.address}


@cache
def _stations() -> dict[str, Station]:
    path = Path(__file__).with_name("data") / "stations.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as file:
        stations = [Station(**row) for row in json.load(file)]
    return {station.code: station for station in stations}


def _normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    words = re.split(r"[\W_]+", value)
    return " ".join(NAME_ABBREVIATIONS.get(word, word) for word in words if word)


def search_stations(query: str) -> dict:
    """Find station codes by station code, station name, or city in an offline directory.

    Args:
        query: A station code, station name, or city, such as JU or Jodhpur.
    """
    query = query.strip()
    normalized = _normalize(query)
    if not normalized:
        return {
            "status": "invalid_query",
            "message": "Enter a station code, name, or city.",
        }

    stations = _stations()
    requested_code = query.upper()
    code = LEGACY_CODES.get(requested_code, requested_code)
    is_code_query = query.isupper() or len(code) <= 3 or requested_code in LEGACY_CODES
    if code in stations and is_code_query:
        return {
            "status": "ok",
            "source": STATION_SOURCE,
            "stations": [stations[code].summary()],
            "match_count": 1,
        }

    matches = []
    for station in stations.values():
        name = _normalize(station.name)
        locality = _normalize(station.address.partition(",")[0])
        address = _normalize(station.address)
        if station.code == code or name == normalized:
            rank = 0
        elif locality == normalized and {"terminus", "terminal"} & set(name.split()):
            rank = 1
        elif locality == normalized and f" {normalized} " in f" {name} ":
            rank = 2
        elif f" {normalized} " in f" {name} ":
            rank = 3
        elif f" {normalized} " in f" {address} ":
            rank = 4
        elif name.startswith(normalized):
            rank = 5
        else:
            continue
        matches.append((rank, name, station.code))

    matches.sort()
    return {
        "status": "ok" if matches else "no_matches",
        "source": STATION_SOURCE,
        "stations": [stations[code].summary() for _, _, code in matches[:RESULT_LIMIT]],
        "match_count": len(matches),
    }


def find_nearby_stations(station_code: str, radius_km: float = 25) -> dict:
    """Find railway stations near a known station by approximate straight-line distance.

    Args:
        station_code: A station code from station search.
        radius_km: Maximum straight-line distance in kilometres, from 1 to 100.
    """
    if not isfinite(radius_km) or not 1 <= radius_km <= 100:
        return {"status": "invalid_radius", "message": "Use a radius from 1 to 100 km."}

    stations = _stations()
    code = station_code.strip().upper()
    origin = stations.get(LEGACY_CODES.get(code, code))
    if origin is None:
        return {"status": "unknown_station", "source": STATION_SOURCE}
    if origin.latitude is None or origin.longitude is None:
        return {"status": "coordinates_unavailable", "source": STATION_SOURCE}

    origin_lat, origin_lon = radians(origin.latitude), radians(origin.longitude)
    matches = []
    for station in stations.values():
        if (
            station.code == origin.code
            or station.latitude is None
            or station.longitude is None
        ):
            continue
        lat, lon = radians(station.latitude), radians(station.longitude)
        haversine = sin((lat - origin_lat) / 2) ** 2
        haversine += cos(origin_lat) * cos(lat) * sin((lon - origin_lon) / 2) ** 2
        distance = 2 * 6371.0088 * asin(sqrt(min(1, haversine)))
        if distance <= radius_km:
            matches.append((distance, station.code))

    matches.sort()
    return {
        "status": "ok" if matches else "no_matches",
        "source": STATION_SOURCE,
        "distance_type": "approximate straight-line",
        "reference_station": origin.summary(),
        "stations": [
            {**stations[code].summary(), "distance_km": round(distance, 1)}
            for distance, code in matches[:RESULT_LIMIT]
        ],
        "match_count": len(matches),
    }
