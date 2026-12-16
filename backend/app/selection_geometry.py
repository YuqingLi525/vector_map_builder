"""Working-map records for native points, polygons and editable areas."""

import math

AREA_TAG = "lanelet_editor_area"


def _position(point):
    return [point.x, point.y, point.z]


def _coords(points):
    return [value for point in points for value in _position(point)]


def _areas(editor):
    return [area for area in editor.map.areaLayer
            if area.id not in editor._features and editor._read_marking(area) is None]


def _area_ring(lines):
    points = []
    for line in lines:
        part = list(line)
        points.extend(part[1:] if points and part and points[-1].id == part[0].id else part)
    return _coords(points)


def selection_geometry(editor):
    """Return the native objects that can participate in an ordered selection."""
    with editor._map_lock:
        if editor.map is None:
            return {"revision": editor.geometry_revision, "points": [], "shapes": []}
        points = [{"id": point.id, "coords": _position(point)} for point in editor.map.pointLayer]
        shapes = [{"kind": "polygon", "id": polygon.id, "attrs": dict(polygon.attributes),
                   "paths": [_coords(polygon)], "point_ids": [point.id for point in polygon]}
                  for polygon in editor.map.polygonLayer]
        shapes.extend({"kind": "area", "id": area.id, "attrs": dict(area.attributes),
                       "paths": [_area_ring(lines) for lines in (area.outerBound, *area.innerBounds)]}
                      for area in _areas(editor))
        return {"revision": editor.geometry_revision, "points": points, "shapes": shapes}


def save_selection_primitives(editor, document):
    known_points = {pid for line in document["linestrings"] for pid in line["point_ids"]}
    known_points.update(record["point_id"] for record in document["traffic_lights"] if record.get("point_id"))
    polygons = [{"id": polygon.id, "attrs": dict(polygon.attributes), "point_ids": [p.id for p in polygon],
                 "coords": _coords(polygon)} for polygon in editor.map.polygonLayer]
    areas = []
    for area in _areas(editor):
        if dict(area.attributes).get(AREA_TAG) != "yes":
            continue
        paths = (area.outerBound, *area.innerBounds)
        areas.append({
            "id": area.id, "attrs": dict(area.attributes),
            "bounds": [[{"id": line.id, "inverted": line.inverted()} for line in ring] for ring in paths],
            "paths": [_area_ring(ring) for ring in paths],
        })
    polygon_points = {pid for polygon in polygons for pid in polygon["point_ids"]}
    generated_points = {p.id for line in editor.map.lineStringLayer
                        if dict(line.attributes).get("type") in {"directional_marking_outline", "hd_feature_outline"}
                        for p in line}
    generated_points.update(editor._features)
    points = [{"id": p.id, "coords": _position(p), "attrs": dict(p.attributes)} for p in editor.map.pointLayer
              if p.id not in known_points and (p.id in polygon_points or p.id not in generated_points)]
    for key, records in (("selection_points", points), ("selection_polygons", polygons), ("selection_areas", areas)):
        if records:
            document[key] = sorted(records, key=lambda record: record["id"])


def load_selection_points(native, records):
    from lanelet2.core import Point3d

    for record in records:
        point_id, coords = record["id"], record["coords"]
        if type(point_id) is not int or not point_id or len(coords) != 3 or not all(map(math.isfinite, coords)):
            raise ValueError("无效原生节点")
        if native.pointLayer.exists(point_id):
            point = native.pointLayer[point_id]
            point.x, point.y, point.z = coords
            point.attributes = record.get("attrs", {})
        else:
            native.add(Point3d(point_id, *coords, record.get("attrs", {})))


def load_selection_shapes(native, document, line_ids):
    from lanelet2.core import Area, Polygon3d

    for record in document.get("selection_polygons", []):
        polygon_id = record["id"]
        points = [native.pointLayer[pid] for pid in record["point_ids"]]
        if len(points) < 3:
            raise ValueError(f"Polygon #{polygon_id} 须包含至少三个点")
        attrs = record.get("attrs", {})
        if native.polygonLayer.exists(polygon_id):
            native.polygonLayer[polygon_id].attributes = attrs
        else:
            native.add(Polygon3d(polygon_id, points, attrs))
    for record in document.get("selection_areas", []):
        area_id = record["id"]
        if native.areaLayer.exists(area_id):
            native.areaLayer[area_id].attributes = record.get("attrs", {})
            continue
        rings = []
        for refs in record["bounds"]:
            ring = []
            for ref in refs:
                line = native.lineStringLayer[line_ids[ref["id"]]]
                ring.append(line.invert() if line.inverted() != ref["inverted"] else line)
            rings.append(ring)
        if not rings or not rings[0]:
            raise ValueError(f"Area #{area_id} 缺少外边界")
        native.add(Area(area_id, rings[0], rings[1:], record.get("attrs", {})))
