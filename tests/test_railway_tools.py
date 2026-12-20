from src.tools import find_nearby_stations, search_stations


def test_station_lookup_accepts_legacy_codes_and_expanded_station_names():
    assert [station["code"] for station in search_stations("CSTM")["stations"]] == ["CSMT"]
    assert search_stations("Jodhpur Junction")["stations"][0]["code"] == "JU"
    assert {"CSMT", "MMCT", "LTT", "BDTS"} <= {
        station["code"] for station in search_stations("Mumbai")["stations"]
    }


def test_nearby_station_search_respects_radius_and_excludes_origin():
    result = find_nearby_stations("JU", radius_km=10)
    distances = [station["distance_km"] for station in result["stations"]]

    assert result["distance_type"] == "approximate straight-line"
    assert "BGKT" in {station["code"] for station in result["stations"]}
    assert "JU" not in {station["code"] for station in result["stations"]}
    assert distances == sorted(distances)
    assert distances[-1] <= 10
