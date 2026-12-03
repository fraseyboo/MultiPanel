"""Finding an icon's SVG/PNG source when its .vtk is missing."""
import shutil
from pathlib import Path

import pytest

from multipanel.resources import ICON_ROOT, icon_folder, icon_sources


def test_only_the_format_folder_and_extension_change():
    # "vtk" also appears in the package and project folder names.
    path = "/home/me/my_vtk_app/multipanel/icons/vtk_icons/add_shape.vtk"
    sources = icon_sources(path)
    assert sources[:4] == [
        "/home/me/my_vtk_app/multipanel/icons/svg_icons/add_shape.svg",
        "/home/me/my_vtk_app/multipanel/icons/vtk_icons/add_shape.svg",
        "/home/me/my_vtk_app/multipanel/icons/png_icons/add_shape.png",
        "/home/me/my_vtk_app/multipanel/icons/vtk_icons/add_shape.png",
    ]
    assert all("my_vtk_app/multipanel" in s for s in sources[:4])
    # then the package's own folders
    assert sources[-2:] == [str(Path(ICON_ROOT) / "svg_icons" / "add_shape.svg"),
                            str(Path(ICON_ROOT) / "png_icons" / "add_shape.png")]


def test_sub_folders_of_format_folders_keep_their_place():
    sources = icon_sources("/app/icons/vtk_icons/organs/large intestine.vtk")
    assert sources[:2] == [
        "/app/icons/svg_icons/organs/large intestine.svg",
        "/app/icons/vtk_icons/organs/large intestine.svg"]


def test_icons_outside_format_folders_look_beside_themselves():
    sources = icon_sources("/data/vtk/custom/logo.vtk")
    assert sources[:2] == ["/data/vtk/custom/logo.svg",
                           "/data/vtk/custom/logo.png"]


def test_icon_folder():
    assert icon_folder("png") == str(Path(ICON_ROOT) / "png_icons")
    with pytest.raises(ValueError):
        icon_folder("jpg")


def test_a_missing_vtk_icon_is_built_from_its_svg(tmp_path):
    pytest.importorskip("multipanel.icon_converter")
    from multipanel.controls import VectorButtonWidget
    from multipanel.testing import UiHarness

    icons = tmp_path / "vtk_project" / "icons"     # "vtk" in the path
    (icons / "svg_icons").mkdir(parents=True)
    (icons / "vtk_icons").mkdir()
    shutil.copy(Path(ICON_ROOT) / "svg_icons" / "add_shape.svg",
                icons / "svg_icons" / "fallback_test.svg")
    missing = icons / "vtk_icons" / "fallback_test.vtk"
    with UiHarness(size=(400, 300)) as ui:
        button = VectorButtonWidget(ui.renderer, ui.interactor,
                                    input_data=[str(missing)],
                                    icon_name=["fallback_test"],
                                    bounds=(0.1, 0.3, 0.1, 0.3))
        assert button.polydata.GetNumberOfPoints() > 0
    assert missing.exists()                         # cached for next time


def test_svg_group_transforms_are_applied(tmp_path):
    """A mirrored group (Inkscape flip) must mirror its paths."""
    from multipanel.icon_converter import convert_svg_to_triangles

    def svg(group_transform):
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
            # A full-width frame fixes the normalised icon bounds.
            '<path style="fill:#0000ff" d="M 0,0 L 100,0 L 100,50 L 0,50 Z '
            'M 2,2 L 2,48 L 98,48 L 98,2 Z"/>'
            '<g transform="translate(0,0)">'
            f'<g transform="{group_transform}">'
            '<path style="fill:#ff0000" d="M 5,20 L 15,20 L 15,30 L 5,30 Z"/>'
            '</g></g></svg>')

    def red_centre(text):
        path = tmp_path / "icon.svg"
        path.write_text(text, encoding="utf-8")
        shapes = convert_svg_to_triangles(str(path), plot=False)
        for vertices, _triangles, color in shapes:
            if tuple(float(c) for c in color[:3]) == (1.0, 0.0, 0.0):
                return vertices.mean(axis=0)
        raise AssertionError("red square not found")

    plain = red_centre(svg("translate(0,0)"))
    mirrored = red_centre(svg("matrix(-1,0,0,1,100,0)"))
    # The flip moves the red square from the left edge to the right one.
    assert plain[0] < 0.3 < 0.7 < mirrored[0]


def test_duplicate_vertices_merge_without_degenerate_segments():
    """Merging duplicates must not leave zero-length or repeated segments
    (Triangle segfaults on them: organs_body.svg did)."""
    import numpy as np
    pytest.importorskip("multipanel.icon_converter")
    from multipanel.icon_converter import merge_duplicate_vertices
    vertices = [(0, 0), (1, 0), (1, 0), (1, 0), (1, 1), (0, 0)]
    segments = [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 0), (4, 3)]
    merged, segs = merge_duplicate_vertices(vertices, segments)
    np.testing.assert_allclose(merged, [(0, 0), (1, 0), (1, 1)])
    assert sorted(map(tuple, np.sort(segs, axis=1))) == [(0, 1), (0, 2),
                                                          (1, 2)]
