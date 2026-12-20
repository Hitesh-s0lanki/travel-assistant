import json
import sys
from types import SimpleNamespace

import pytest

from src.road_trip import main


def test_cli_routes_with_a_relocated_graph(monkeypatch, tmp_path, capsys):
    data = tmp_path / "current" / "western"
    tiles = data / "tiles"
    tiles.mkdir(parents=True)
    config = data / "valhalla.json"
    original = {"mjolnir": {"tile_dir": str(tmp_path / "old" / "tiles")}}
    config.write_text(json.dumps(original))
    monkeypatch.setenv("ROAD_TRIP_DATA_DIR", str(data))

    class Actor:
        def __init__(self, config):
            assert config["mjolnir"]["tile_dir"] == str(tiles.resolve())

        def route(self, request):
            assert request["costing"] == "motorcycle"
            assert [point["lat"] for point in request["locations"]] == [
                18.5204,
                18.66,
                18.7546,
                18.5204,
            ]
            return {
                "routes": [
                    {
                        "distance": 130_000,
                        "duration": 10_800,
                        "legs": [{"distance": 40_000, "duration": 3_600}] * 3,
                    }
                ]
            }

    monkeypatch.setitem(sys.modules, "valhalla", SimpleNamespace(Actor=Actor))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "road_trip",
            "route",
            "--origin",
            "18.5204,73.8567",
            "--destination",
            "18.7546,73.4062",
            "--vehicle",
            "motorcycle",
            "--stop",
            "18.66,73.76",
            "--round-trip",
        ],
    )

    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "ok"
    assert result["routes"][0]["distance_km"] == 130
    assert json.loads(config.read_text()) == original


@pytest.mark.parametrize("config_content", [None, "{}", "[]", "{"])
def test_cli_reports_an_unavailable_graph(
    config_content, monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("ROAD_TRIP_DATA_DIR", str(tmp_path))
    if config_content is not None:
        (tmp_path / "tiles").mkdir()
        (tmp_path / "valhalla.json").write_text(config_content)
        monkeypatch.setitem(sys.modules, "valhalla", SimpleNamespace(Actor=object))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "road_trip",
            "route",
            "--origin",
            "18.52,73.85",
            "--destination",
            "18.75,73.4",
            "--vehicle",
            "car",
        ],
    )

    assert main() == 1
    assert json.loads(capsys.readouterr().out) == {
        "status": "data_unavailable",
        "dataset": "routing graph",
    }


def test_build_and_route_with_real_offline_data(monkeypatch, tmp_path, capsys):
    osmium = pytest.importorskip("osmium")
    pytest.importorskip("valhalla")
    from src.road_trip_setup import main as build_main

    extract = tmp_path / "test.osm.pbf"
    with osmium.SimpleWriter(extract) as writer:
        writer.add_node(
            osmium.osm.mutable.Node(
                id=1,
                location=(73.8500, 18.5200),
                tags={"place": "town", "name": "Test Pune"},
            )
        )
        writer.add_node(
            osmium.osm.mutable.Node(
                id=2,
                location=(73.8600, 18.5300),
                tags={"place": "town", "name": "Test North"},
            )
        )
        writer.add_way(
            osmium.osm.mutable.Way(
                id=10,
                nodes=[1, 2],
                tags={"highway": "residential", "name": "Test Road"},
            )
        )

    original = tmp_path / "built"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "road_trip_setup",
            "data",
            str(extract),
            "--output",
            str(original),
            "--jobs",
            "1",
        ],
    )
    build_main()
    assert (
        json.loads((original / "valhalla.json").read_text())["mjolnir"]["tile_dir"]
        == "tiles"
    )
    moved = original.rename(tmp_path / "moved")
    capsys.readouterr()

    monkeypatch.setenv("ROAD_TRIP_DATA_DIR", str(moved))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "road_trip",
            "route",
            "--origin",
            "Test Pune",
            "--destination",
            "Test North",
            "--vehicle",
            "car",
        ],
    )
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "ok"
    assert result["routes"][0]["distance_km"] > 0
