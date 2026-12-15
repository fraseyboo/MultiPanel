"""Generate MultiPanel's 3D navigation and measurement icon batch.

The icons are deterministic filled geometry on a 24 x 24 viewBox.  Running
this script writes matching SVG, tintable SVG, PNG and VTK assets.
"""
from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from shapely.geometry.polygon import orient

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "src" / "multipanel" / "icons"
sys.path.insert(0, str(ROOT / "src"))

VIEWBOX = 24.0
FILL = "#151515"
PNG_SIZE = 512
SUPERSAMPLE = 4
LINE = 1.75


def line(points, width=LINE):
    return LineString(points).buffer(width / 2, cap_style="round",
                                     join_style="round", quad_segs=8)


def ring(x, y, radius, width=LINE):
    return Point(x, y).buffer(radius, quad_segs=24).difference(
        Point(x, y).buffer(max(0.01, radius - width), quad_segs=24))


def arrow(start, end, width=LINE, head=2.6):
    x0, y0 = start
    x1, y1 = end
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    base_x, base_y = x1 - ux * head, y1 - uy * head
    shaft = line([(x0, y0), (base_x + ux * 0.5, base_y + uy * 0.5)], width)
    tip = Polygon([
        (x1, y1),
        (base_x + px * head * 0.72, base_y + py * head * 0.72),
        (base_x - px * head * 0.72, base_y - py * head * 0.72),
    ])
    return unary_union([shaft, tip])


def square_target():
    return unary_union([
        line([(7, 7), (17, 7), (17, 17), (7, 17), (7, 7)], 1.55),
        line([(9, 12), (15, 12)], 1.2),
        line([(12, 9), (12, 15)], 1.2),
    ])


def directional_view(direction):
    target = square_target()
    arrows = {
        "top": arrow((12, 2.2), (12, 7.1)),
        "bottom": arrow((12, 21.8), (12, 16.9)),
        "left": arrow((2.2, 12), (7.1, 12)),
        "right": arrow((21.8, 12), (16.9, 12)),
    }
    return unary_union([target, arrows[direction]])


def front_back(front=True):
    target = line([(5, 5), (19, 5), (19, 19), (5, 19), (5, 5)], 1.6)
    badge = ring(12, 12, 4.3, 1.5)
    mark = (Point(12, 12).buffer(1.45, quad_segs=20) if front else
            unary_union([line([(9.7, 9.7), (14.3, 14.3)], 1.6),
                         line([(14.3, 9.7), (9.7, 14.3)], 1.6)]))
    return unary_union([target, badge, mark])


def isometric_cube():
    top = [(12, 3), (20, 7.5), (12, 12), (4, 7.5), (12, 3)]
    left = [(4, 7.5), (4, 16.5), (12, 21), (12, 12)]
    right = [(20, 7.5), (20, 16.5), (12, 21)]
    return unary_union([line(top, 1.65), line(left, 1.65), line(right, 1.65)])


def focus_selection():
    corners = [
        [(3, 8), (3, 3), (8, 3)], [(16, 3), (21, 3), (21, 8)],
        [(3, 16), (3, 21), (8, 21)], [(16, 21), (21, 21), (21, 16)],
    ]
    target = ring(12, 12, 3.4, 1.45)
    dot = Point(12, 12).buffer(1.1, quad_segs=16)
    return unary_union([*(line(points, 1.8) for points in corners), target, dot])


def center_rotation():
    # Broken orbit ring leaves space for the arrowhead.
    arc = [(12 + 7.2 * math.cos(a), 12 + 7.2 * math.sin(a))
           for a in [math.radians(v) for v in range(35, 326, 8)]]
    orbit = line(arc, 1.65)
    head = arrow(arc[-4], arc[-1], 1.65, 2.4)
    cross = unary_union([line([(7.5, 12), (16.5, 12)], 1.25),
                         line([(12, 7.5), (12, 16.5)], 1.25),
                         Point(12, 12).buffer(1.3, quad_segs=18)])
    return unary_union([orbit, head, cross])


def section_plane():
    cube = isometric_cube()
    plane = Polygon([(2.5, 10.2), (14.5, 4.0), (21.5, 8.0), (9.5, 14.2)])
    plane_outline = line(list(plane.exterior.coords), 1.35)
    hatch = unary_union([line([(7.0, 9.7), (10.0, 11.4)], 1.0),
                         line([(10.4, 7.9), (13.4, 9.6)], 1.0),
                         line([(13.8, 6.2), (16.8, 7.9)], 1.0)])
    return unary_union([cube, plane_outline, hatch])


def measure_distance():
    a, b = (5, 18), (19, 6)
    dimension = line([a, b], 1.45)
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    px, py = -uy, ux
    heads = []
    for point, sign in ((a, 1), (b, -1)):
        x, y = point
        qx, qy = x + ux * sign * 2.5, y + uy * sign * 2.5
        heads.append(Polygon([(x, y), (qx + px * 1.5, qy + py * 1.5),
                              (qx - px * 1.5, qy - py * 1.5)]))
    witnesses = [line([(2.8, 15.8), (7.2, 20.2)], 1.5),
                 line([(16.8, 3.8), (21.2, 8.2)], 1.5)]
    return unary_union([dimension, *heads, *witnesses])


def measure_angle():
    vertex = (6, 18)
    rays = unary_union([line([vertex, (6, 5)], 1.75),
                        line([vertex, (20, 18)], 1.75)])
    arc = [(6 + 6.2 * math.cos(a), 18 - 6.2 * math.sin(a))
           for a in [math.radians(v) for v in range(0, 91, 6)]]
    return unary_union([rays, line(arc, 1.55),
                        Point(*vertex).buffer(1.25, quad_segs=16)])


def measure_area():
    polygon = Polygon([(4, 17), (7, 6), (15, 4), (21, 10), (18, 19), (9, 21)])
    outline = line(list(polygon.exterior.coords), 1.65)
    # Small interior grid marks communicate surface area without text.
    grid = unary_union([
        line([(8.0, 9.0), (17.2, 9.0)], 1.1),
        line([(6.8, 13.0), (19.2, 13.0)], 1.1),
        line([(6.2, 17.0), (18.4, 17.0)], 1.1),
        line([(10.0, 7.0), (10.0, 18.8)], 1.1),
        line([(14.5, 5.8), (14.5, 19.0)], 1.1),
    ]).intersection(polygon.buffer(-1.7))
    return unary_union([outline, grid])


SHAPES = {
    "view_front": front_back(True),
    "view_back": front_back(False),
    "view_left": directional_view("left"),
    "view_right": directional_view("right"),
    "view_top": directional_view("top"),
    "view_bottom": directional_view("bottom"),
    "view_isometric": isometric_cube(),
    "focus_selection": focus_selection(),
    "center_rotation": center_rotation(),
    "section_plane": section_plane(),
    "measure_distance": measure_distance(),
    "measure_angle": measure_angle(),
    "measure_area": measure_area(),
}


def polygons(geometry):
    if geometry.geom_type == "Polygon":
        return [orient(geometry, sign=1.0)]
    return [orient(item, sign=1.0) for item in geometry.geoms
            if item.geom_type == "Polygon"]


def path_data(geometry):
    commands = []
    for poly in polygons(geometry):
        rings = [poly.exterior, *poly.interiors]
        for ring_ in rings:
            points = list(ring_.coords)[:-1]
            commands.append("M" + " L".join(
                f"{x:.3f},{y:.3f}" for x, y in points) + " Z")
    return " ".join(commands)


def write_svg(name, geometry):
    target = ICONS / "svg_icons" / f"{name}.svg"
    target.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
        'viewBox="0 0 24 24">\n'
        '  <!-- Generated by tools/make_3d_navigation_icons.py. -->\n'
        f'  <path fill="{FILL}" fill-rule="evenodd" d="{path_data(geometry)}"/>\n'
        '</svg>\n', encoding="utf-8")
    return target


def write_png(name, geometry):
    size = PNG_SIZE * SUPERSAMPLE
    scale = size / VIEWBOX
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    for poly in polygons(geometry):
        layer = Image.new("L", (size, size), 0)
        draw = ImageDraw.Draw(layer)
        draw.polygon([(x * scale, y * scale) for x, y in poly.exterior.coords],
                     fill=255)
        for interior in poly.interiors:
            draw.polygon([(x * scale, y * scale) for x, y in interior.coords],
                         fill=0)
        ink = Image.new("RGBA", (size, size), (21, 21, 21, 255))
        image.alpha_composite(Image.composite(ink, Image.new("RGBA", (size, size)), layer))
    image.resize((PNG_SIZE, PNG_SIZE), Image.Resampling.LANCZOS).save(
        ICONS / "png_icons" / f"{name}.png")


def write_vtk(svg_path):
    from multipanel.icon_converter import (convert_svg_to_triangles,
                                           save_shapes_as_polydata)
    shapes = convert_svg_to_triangles(str(svg_path), plot=False,
                                      triangulate_opts="pq10")
    if not shapes:
        raise ValueError(f"no VTK geometry generated for {svg_path.name}")
    target = ICONS / "vtk_icons" / f"{svg_path.stem}.vtk"
    save_shapes_as_polydata(shapes, str(target))
    lines = target.read_text(encoding="utf-8").splitlines()
    target.write_text("\n".join(row.rstrip() for row in lines).rstrip() + "\n",
                      encoding="utf-8")


def main(selected=None):
    names = [name for name in SHAPES if not selected or name in selected]
    unknown = set(selected or ()) - set(SHAPES)
    if unknown:
        raise SystemExit(f"unknown icon(s): {', '.join(sorted(unknown))}")
    for name in names:
        svg_path = write_svg(name, SHAPES[name])
        write_png(name, SHAPES[name])
        write_vtk(svg_path)
        print(f"wrote {name}")
    subprocess.run([sys.executable, str(ROOT / "tools" /
                                        "make_tintable_icons.py"), *names],
                   check=True)


if __name__ == "__main__":
    main(set(sys.argv[1:]) or None)
