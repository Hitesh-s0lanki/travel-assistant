"""Build local road-trip assets from an OpenStreetMap PBF extract."""

import argparse
import json
import plistlib
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .tools.road_trip import DEFAULT_DATA_DIR, place_search_key, poi_category


def build_places(source: Path, target: Path) -> str:
    import osmium

    with closing(sqlite3.connect(target)) as db, db:
        db.executescript("""
            CREATE TABLE places (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
                lat REAL NOT NULL, lon REAL NOT NULL
            );
            CREATE TABLE names (
                key TEXT NOT NULL, place_id INTEGER NOT NULL REFERENCES places(id),
                PRIMARY KEY (key, place_id)
            ) WITHOUT ROWID;
            CREATE INDEX places_by_kind_and_lat_lon ON places(kind, lat, lon);
        """)
        reader = osmium.FileProcessor(source).with_filter(
            osmium.filter.EntityFilter(osmium.osm.NODE)
        )
        data_timestamp = reader.header.get("osmosis_replication_timestamp")
        for node in reader:
            tags = node.tags
            kind = tags.get("place")
            if kind not in {"city", "town", "village", "hamlet", "suburb"}:
                kind = poi_category(tags.get("amenity"), tags.get("tourism"))
            if not kind:
                continue
            names = dict.fromkeys(
                value
                for key in ("name:en", "name", "name:mr", "name:hi", "alt_name")
                if (value := tags.get(key))
            )
            name = next(iter(names), None)
            if not name and kind not in {"fuel", "toilets", "food"}:
                continue
            name = (
                name
                or {
                    "fuel": "Fuel station",
                    "toilets": "Public toilets",
                    "food": "Food stop",
                }[kind]
            )
            lat, lon = node.location.lat, node.location.lon
            db.execute(
                "INSERT INTO places VALUES (?, ?, ?, ?, ?)",
                (node.id, name, kind, lat, lon),
            )
            keys = {place_search_key(alias) for alias in names}
            db.executemany(
                "INSERT INTO names VALUES (?, ?)",
                ((key, node.id) for key in keys if key),
            )
    return data_timestamp or "unknown"


def build_data(source: Path, output: Path, concurrency: int) -> None:
    import valhalla

    if output.exists():
        raise FileExistsError(f"Choose a new data directory. {output} already exists.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix="road-build-") as temporary:
        staged = Path(temporary) / "dataset"
        staged.mkdir()
        (staged / "tiles").mkdir()
        print("Building the local place and stop index…", flush=True)
        timestamp = build_places(source, staged / "places.sqlite")
        config = valhalla.get_config(tile_dir=str(staged / "tiles"), tile_extract="")
        config["mjolnir"].update(concurrency=concurrency, tile_extract="")
        (staged / "valhalla.json").write_text(json.dumps(config), encoding="utf-8")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "valhalla",
                "valhalla_build_tiles",
                "-c",
                "valhalla.json",
                "-j",
                str(concurrency),
                str(source),
            ],
            cwd=staged,
            check=True,
        )
        config["mjolnir"]["tile_dir"] = "tiles"
        (staged / "valhalla.json").write_text(json.dumps(config), encoding="utf-8")
        (staged / "metadata.json").write_text(
            json.dumps({"data_timestamp": timestamp, "source": source.name}),
            encoding="utf-8",
        )
        staged.rename(output)


def build_location_helper(bundle: Path) -> None:
    contents = bundle / "Contents"
    binaries = contents / "MacOS"
    binaries.mkdir(parents=True, exist_ok=True)
    info = {
        "CFBundleIdentifier": "local.irctc.roadtrip.location",
        "CFBundleName": "Road Trip Location",
        "CFBundleExecutable": "road-trip-location",
        "CFBundlePackageType": "APPL",
        "LSUIElement": True,
        "NSLocationUsageDescription": "Use your Mac's location as this road trip's starting point.",
        "NSLocationWhenInUseUsageDescription": "Use your Mac's location as this road trip's starting point.",
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run(
        [
            "swiftc",
            "-O",
            str(Path(__file__).with_name("tools") / "road_location.swift"),
            "-o",
            str(binaries / "road-trip-location"),
        ],
        check=True,
    )
    subprocess.run(["codesign", "--force", "--sign", "-", str(bundle)], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    data_parser = commands.add_parser(
        "data", help="Build a routing graph and searchable place index"
    )
    data_parser.add_argument("extract", type=Path)
    data_parser.add_argument("--output", type=Path, default=DEFAULT_DATA_DIR)
    data_parser.add_argument(
        "--jobs", type=int, choices=range(1, 9), default=4, metavar="1-8"
    )
    commands.add_parser("location", help="Compile and sign the macOS location helper")
    args = parser.parse_args()
    if args.command == "data":
        build_data(args.extract.resolve(strict=True), args.output.resolve(), args.jobs)
    elif sys.platform == "darwin":
        build_location_helper(DEFAULT_DATA_DIR.parent / "Road Trip Location.app")
    else:
        parser.error("The native location helper requires macOS.")


if __name__ == "__main__":
    main()
