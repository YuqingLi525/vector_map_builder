"""Read the acceptance fixture with the pinned ASAM schema and an independent reader."""

import argparse
import math
from pathlib import Path
import subprocess

from lxml import etree
from opendrive2lanelet.opendriveparser.parser import parse_opendrive


def verify(map_path, schema_path):
    document = etree.parse(str(map_path))
    etree.XMLSchema(etree.parse(str(schema_path))).assertValid(document)
    parsed = parse_opendrive(document.getroot())
    assert len(parsed.roads) == 4
    incoming = parsed.roads[0]
    assert math.isclose(incoming.planView.length, 20)
    start, _ = incoming.planView.calc(0)
    end, _ = incoming.planView.calc(20)
    assert math.dist(start, (0, 3.5)) <= 0.1
    assert math.dist(end, (20, 3.5)) <= 0.1
    lanes = incoming.lanes.lane_sections[0].rightLanes
    assert [(lane.id, lane.widths[0].polynomial_coefficients[0]) for lane in lanes] == [(-1, 3.5), (-2, 3.5)]
    assert len(parsed.junctions) == 1
    connection, = parsed.junctions[0].connections
    assert [(link.fromId, link.toId) for link in connection.laneLinks] == [(-1, -1)]

    root = document.getroot()
    road = root.find(f"./road[@id='{incoming.id}']")
    speeds = road.findall("./lanes/laneSection/right/lane[@id='-1']/speed")
    assert [(float(item.get("sOffset")), float(item.get("max")), item.get("unit")) for item in speeds] == [
        (0, 60, "km/h"), (5, 40, "km/h"), (12, 60, "km/h"),
    ]
    assert road.find("./signals/signal/validity[@fromLane='-1']") is not None
    assert road.find("./signals/signal/reference[@type='stop_line']") is not None
    assert road.find("./signals/signal/reference[@type='crosswalk']") is not None
    assert road.find("./objects/object[@type='parkingSpace']/outlines/outline") is not None
    assert road.find("./objects/object[@subtype='no_parking']/outlines/outline") is not None

    crs = root.findtext("./header/geoReference")
    inverse = subprocess.run(["invproj", "-f", "%.9f", *crs.split()], input="0 0\n",
                             text=True, capture_output=True, check=True)
    longitude, latitude = map(float, inverse.stdout.split()[:2])
    assert math.dist((longitude, latitude), (114, 23)) <= 1e-8
    print("OpenDRIVE 1.7 schema, independent geometry and lane links, traffic metadata and CRS passed")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("map", type=Path)
    cli.add_argument("schema", type=Path)
    options = cli.parse_args()
    verify(options.map, options.schema)
