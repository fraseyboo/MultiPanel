"""Vector canvases: drawings with interactable items (multipanel.vector_canvas)."""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest
import vtk

from multipanel._widget_support import set_ui_scale, user_scale
from multipanel.vector_canvas import (
    CanvasItem, CanvasPages, CanvasScene, ItemStyle, VectorDrawing, fit_rect,
    height_for_width)

RED, OTHER_RED, BLUE, GREY = ((248, 69, 65), (224, 79, 72), (40, 90, 220),
                              (90, 90, 90))
SIZE = (1200, 800)
SRC = Path(__file__).resolve().parents[1] / "src"


def square(points, triangles, colors, centre, half, rgb):
    u, v = centre
    first = len(points)
    points += [(u - half, v - half), (u + half, v - half),
               (u + half, v + half), (u - half, v + half)]
    triangles += [(first, first + 1, first + 2), (first, first + 2, first + 3)]
    colors += [(*rgb, 255)] * 2


def make_drawing():
    """A grey band 1 x 0.4 (aspect 2.5) with two red markers (one made of
    two touching squares) and a blue one."""
    points, triangles, colors = [], [], []
    square(points, triangles, colors, (0.5, 0.4), 0.0, GREY)
    points[-4:] = [(0.0, 0.2), (1.0, 0.2), (1.0, 0.6), (0.0, 0.6)]
    square(points, triangles, colors, (0.2, 0.4), 0.05, RED)
    square(points, triangles, colors, (0.7, 0.4), 0.05, OTHER_RED)
    # A triangle sharing that square's lower-right corner (0.75, 0.35):
    # part of the same blob.
    corner = len(points) - 3
    points += [(0.80, 0.30), (0.75, 0.30)]
    triangles.append((corner, len(points) - 2, len(points) - 1))
    colors.append((*OTHER_RED, 255))
    square(points, triangles, colors, (0.45, 0.3), 0.04, BLUE)
    polydata = vtk.vtkPolyData()
    vtk_points = vtk.vtkPoints()
    for u, v in points:
        vtk_points.InsertNextPoint(u, v, 0.0)
    cells = vtk.vtkCellArray()
    for triangle in triangles:
        cells.InsertNextCell(3, triangle)
    scalars = vtk.vtkUnsignedCharArray()
    scalars.SetNumberOfComponents(4)
    for rgba in colors:
        scalars.InsertNextTuple4(*rgba)
    polydata.SetPoints(vtk_points)
    polydata.SetPolys(cells)
    polydata.GetCellData().SetScalars(scalars)
    return VectorDrawing(polydata)


def scene(**options):
    return CanvasScene.from_color_regions(
        make_drawing(), (RED, OTHER_RED),
        {"left": (0.21, 0.41), "right": (0.69, 0.39), "absent": (0.5, 0.9)},
        tooltips={"left": "Left joint"}, name="Band", **options)


# -- model ----------------------------------------------------------------------------
def test_geometry_helpers():
    assert fit_rect((0.0, 1.0, 0.2, 0.6), (0, 108, 0, 100), padding=4) == \
        pytest.approx((4, 104, 50 - 0.4 * 100, 50 + 0.6 * 100))
    assert height_for_width(2.5, 108, padding=4) == pytest.approx(48)
    assert height_for_width(2.5, 108, max_height=30, padding=4) == 30


def test_colour_regions_become_keyed_items():
    band = scene()
    assert band.keys == ["left", "right"]           # nobody claims "absent"
    left, right = band.items["left"], band.items["right"]
    assert left.centre == pytest.approx((0.2, 0.4))
    assert left.radius == pytest.approx(0.05)
    assert len(left.cells) == 2
    assert len(right.cells) == 3                    # touching triangles join
    assert left.tooltip == "Left joint" and right.tooltip is None
    assert band.bounds() == pytest.approx((0.0, 1.0, 0.2, 0.6))
    assert band.aspect() == pytest.approx(2.5)
    # Without anchors, keys are blob indices.
    plain = CanvasScene.from_color_regions(make_drawing(), (BLUE,))
    assert plain.keys == [0]
    # An anchor too far from every blob claims none.
    far = CanvasScene.from_color_regions(make_drawing(), (RED,),
                                         {"left": (0.2, 0.9)})
    assert far.keys == []


def test_hit_testing():
    band = scene()
    assert band.item_at(0.2, 0.4) == "left"
    assert band.item_at(0.2 + 0.075, 0.4) == "left"     # within the slack
    assert band.item_at(0.2 + 0.09, 0.4) is None
    assert band.item_at(0.5, 0.5) is None
    band.add_item(CanvasItem.rect("label", (0.4, 0.5, 0.25, 0.35),
                                  tooltip="Blue"))
    assert band.item_at(0.49, 0.26) == "label"
    assert band.items["label"].bounds() == pytest.approx((0.4, 0.5, 0.25,
                                                          0.35))
    band.set_item_enabled("left", False)
    assert band.item_at(0.2, 0.4) is None
    assert band.item_at(0.2, 0.4, include_disabled=True) == "left"
    with pytest.raises(ValueError):
        band.add_item(CanvasItem("label", (0, 0), 0.1))
    with pytest.raises(ValueError):
        CanvasItem("bad", (0, 0), shape="star")


def test_cells_items_hit_their_own_triangles_topmost_first():
    pair = CanvasScene.from_color_regions(
        make_drawing(), (RED, OTHER_RED),
        {"pair": [(0.21, 0.41), (0.69, 0.39)]}, shape="cells")
    item = pair.items["pair"]
    assert pair.keys == ["pair"] and len(item.cells) == 5     # both blobs
    assert item.bounds() == pytest.approx((0.15, 0.80, 0.30, 0.45))
    assert pair.item_at(0.2, 0.4) == "pair"
    assert pair.item_at(0.77, 0.31) == "pair"        # the extra triangle
    assert pair.item_at(0.5, 0.4) is None            # between: no triangle
    # Under both, the one drawn later (on top) wins.
    pair.add_item(CanvasItem("band", (0.5, 0.4), shape="cells",
                             half_size=(0.5, 0.2), cells=[0, 1]))
    assert pair.item_at(0.2, 0.4) == "pair"
    assert pair.item_at(0.5, 0.4) == "band"
    # Markers (circles) come before outlines.
    pair.add_item(CanvasItem("dot", (0.5, 0.4), 0.02))
    assert pair.item_at(0.5, 0.4) == "dot"
    with pytest.raises(ValueError):
        CanvasItem("empty", (0, 0), shape="cells")


def test_anchors_claim_their_nearest_blobs_first():
    # "near" is closer to the left blob than "stray" is: it wins it even
    # though "stray" is listed first.
    band = CanvasScene.from_color_regions(
        make_drawing(), (RED, OTHER_RED),
        {"stray": (0.26, 0.4), "near": (0.2, 0.4)})
    assert band.keys == ["near"]


def test_states_recolour_the_items_cells():
    band = scene()
    colors, original = band.drawing.colors, band.drawing.original
    left = band.items["left"].cells
    right = band.items["right"].cells
    green = band.style.selected
    stamp = band.polydata.GetMTime()
    assert band.set_hovered("left") and not band.set_hovered("left")
    assert band.polydata.GetMTime() > stamp
    lighter = colors[left, :3].astype(int)
    assert (lighter >= original[left, :3]).all() and \
        (lighter > original[left, :3]).any()
    assert band.set_selected("left")
    assert (colors[left, :3] > green).any()          # selected and hovered
    band.set_hovered(None)
    assert (colors[left, :3] == green).all()
    band.set_selected("right")
    assert (colors[left] == original[left]).all()    # restored exactly
    assert (colors[right, :3] == green).all()
    band.set_item_enabled("left", False)
    assert (colors[left, 3] < 255).all()
    band.set_selected("missing")
    assert band.selected is None
    assert (colors[right] == original[right]).all()
    # Everything else is untouched.
    others = np.setdiff1d(np.arange(len(colors)), np.r_[left, right])
    assert (colors[others] == original[others]).all()
    removed = band.remove_item("left")
    assert removed.key == "left" and (colors[left] == original[left]).all()


def test_custom_style():
    style = ItemStyle(selected=(0, 0, 255), hover_lighten=0.0)
    band = scene(style=style)
    band.set_selected("left")
    cells = band.items["left"].cells
    assert (band.drawing.colors[cells, :3] == (0, 0, 255)).all()


def test_selection_can_dim_the_other_items():
    band = scene(style=ItemStyle(selected=None, dim_others=0.5,
                                 dim_color=(200, 200, 200)))
    colors, original = band.drawing.colors, band.drawing.original
    left, right = band.items["left"].cells, band.items["right"].cells
    band.set_selected("left")
    assert (colors[left] == original[left]).all()          # own colours
    expected = np.round(original[right, :3] +
                        (200 - original[right, :3].astype(float)) * 0.5)
    assert (colors[right, :3] == expected).all()
    band.set_selected("right")
    assert (colors[right] == original[right]).all()
    assert (colors[left] != original[left]).any()
    band.set_selected(None)
    assert (colors == original).all()


def test_pages_share_a_selection_and_follow_it():
    first = scene()
    second = CanvasScene.from_color_regions(
        make_drawing(), (BLUE,), {"blue": (0.45, 0.3)}, name="Blue")
    pages = CanvasPages([first, second])
    assert pages.current is first and len(pages) == 2
    pages.select("blue")
    assert pages.current is second                    # followed
    assert second.selected == "blue" and first.selected is None
    pages.select("left", follow=False)
    assert pages.current is second
    assert first.selected == "left" and second.selected is None
    assert pages.cycle() is first and pages.cycle(-1) is second
    assert pages.page_of("right") == 0 and pages.page_of("nope") is None
    pages.select("nope")
    assert pages.selected is None and first.selected is None


def test_drawings_need_triangles_and_rgba():
    polydata = vtk.vtkPolyData()
    points = vtk.vtkPoints()
    for xy in ((0, 0), (1, 0), (1, 1), (0, 1)):
        points.InsertNextPoint(*xy, 0)
    cells = vtk.vtkCellArray()
    cells.InsertNextCell(4, (0, 1, 2, 3))
    polydata.SetPoints(points)
    polydata.SetPolys(cells)
    with pytest.raises(ValueError):
        VectorDrawing(polydata)


def test_drawings_from_svg_are_cached(tmp_path):
    pytest.importorskip("multipanel.icon_converter")
    svg = tmp_path / "dot.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
        '<path style="fill:#5a5a5a" d="M 0,0 L 100,0 L 100,50 L 0,50 Z"/>'
        '<path style="fill:#f84541" d="M 22,17 L 38,17 L 38,33 L 22,33 Z"/>'
        '</svg>')
    cache = tmp_path / "dot.vtk"
    drawing = VectorDrawing.from_file(svg, cache_path=cache)
    assert cache.is_file()
    again = VectorDrawing.from_file(svg, cache_path=cache)
    assert again.polydata.GetNumberOfCells() == \
        drawing.polydata.GetNumberOfCells()
    dot = CanvasScene.from_color_regions(again, (RED,))
    assert dot.keys == [0]
    assert dot.aspect() == pytest.approx(2.0, rel=0.02)
    # y up: the marker sits left of centre, halfway up.
    assert dot.items[0].centre == pytest.approx((0.3, 0.5), abs=0.01)


# -- VTK widget ------------------------------------------------------------------------
@pytest.fixture
def ui():
    from multipanel.testing import UiHarness
    previous = user_scale()
    set_ui_scale(1.0)
    with UiHarness(size=SIZE) as harness:
        yield harness
    set_ui_scale(previous)


def canvas_in_panel(ui, content, **options):
    from multipanel.containers import WidgetPanel
    from multipanel.core import RenderScheduler
    from multipanel.layouts import VBoxLayout
    from multipanel.vector_canvas import VectorCanvas
    panel = WidgetPanel(ui.renderer, ui.interactor, {},
                        panel_title="Canvas", panel_position=(0.4, 0.8),
                        panel_width=0.3, keep_aspect_ratio=False)
    canvas = VectorCanvas(ui.renderer, ui.interactor, content, **options)
    panel.addWidget("canvas", canvas)
    column = VBoxLayout()
    column.addWidget(panel.removeWidget("canvas"))
    panel.setLayout(column)
    for _ in range(3):
        RenderScheduler.for_window(ui.window).flush()
        ui.process_events()
        ui.render()
    return panel, canvas


def test_canvas_fills_its_width_and_follows_with_its_height(ui):
    band = scene()
    _panel, canvas = canvas_in_panel(ui, band)
    x, y, width, height = canvas.geometry("px")
    assert width > 200
    assert height == pytest.approx(band.height_for_width(width), abs=1.0)
    # The drawing spans the width less the padding.
    left = canvas.sceneToDisplay(0.0, 0.3)[0]
    right = canvas.sceneToDisplay(1.0, 0.3)[0]
    x0, x1 = canvas.pixel_bounds[:2]
    assert left == pytest.approx(x0 + canvas.padding, abs=1.0)
    assert right == pytest.approx(x1 - canvas.padding, abs=1.0)
    u, v = canvas.displayToScene(*canvas.sceneToDisplay(0.3, 0.45))
    assert (u, v) == pytest.approx((0.3, 0.45))


def test_hover_and_click(ui):
    band = scene()
    _panel, canvas = canvas_in_panel(ui, band, hover_text="Pick a joint")
    hovered, clicked = [], []
    canvas.itemHovered.connect(hovered.append)
    canvas.itemClicked.connect(clicked.append)
    left = canvas.sceneToDisplay(*band.items["left"].centre)
    assert canvas.itemAt(*left) == "left"
    ui.move(left)
    assert canvas.hoveredItem() == "left" and hovered == ["left"]
    cells = band.items["left"].cells
    assert (band.drawing.colors[cells, :3] !=
            band.drawing.original[cells, :3]).any()
    ui.click(left)
    assert clicked == ["left"] and canvas.selectedItem() == "left"
    empty = canvas.sceneToDisplay(0.5, 0.55)
    ui.move(empty)
    assert hovered == ["left", None]
    ui.click(empty)
    assert clicked == ["left"] and canvas.selectedItem() == "left"
    assert (band.drawing.colors[cells, :3] == band.style.selected).all()
    # Outside the canvas nothing is hit.
    assert canvas.itemAt(5, 5) is None


def test_items_have_their_own_tooltips(ui):
    from multipanel.controls import get_hover_text_overlay, tooltip_delay
    band = scene()
    _panel, canvas = canvas_in_panel(ui, band, hover_text="Pick a joint")
    overlay = get_hover_text_overlay(ui.renderer, ui.interactor)
    ui.move(canvas.sceneToDisplay(*band.items["left"].centre))
    ui.process_events(tooltip_delay())
    assert overlay.text_actor.GetVisibility()
    assert "Left joint" in overlay.text_actor.GetInput()
    # An item without a tooltip shows the canvas's.
    ui.move(canvas.sceneToDisplay(*band.items["right"].centre))
    ui.process_events(tooltip_delay())
    assert "Pick a joint" in overlay.text_actor.GetInput()
    ui.move(canvas.sceneToDisplay(0.5, 0.55))
    ui.process_events(tooltip_delay())
    assert "Pick a joint" in overlay.text_actor.GetInput()


def test_pages_switch_and_disabled_items_ignore_the_pointer(ui):
    first = scene()
    second = CanvasScene.from_color_regions(
        make_drawing(), (BLUE,), {"blue": (0.45, 0.3)}, name="Blue")
    _panel, canvas = canvas_in_panel(ui, [first, second])
    changed, clicked = [], []
    canvas.currentPageChanged.connect(changed.append)
    canvas.itemClicked.connect(clicked.append)
    assert canvas.count() == 2 and canvas.currentScene() is first
    canvas.selectItem("blue")
    assert canvas.currentScene() is second and changed == [second]
    assert canvas.input_data is second.polydata
    canvas.cyclePage()
    assert canvas.currentIndex() == 0 and changed == [second, first]
    first.set_item_enabled("left", False)
    point = canvas.sceneToDisplay(*first.items["left"].centre)
    ui.move(point)
    ui.click(point)
    assert canvas.hoveredItem() is None and clicked == []
    canvas.setContent(None)
    assert canvas.currentScene() is None and changed[-1] is None


# -- Qt widget ---------------------------------------------------------------------
QT_SCRIPT = textwrap.dedent("""
    import os, sys
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path[:0] = [sys.argv[1], sys.argv[2]]
    try:
        from PyQt5.QtCore import QPoint, QPointF, Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication, QVBoxLayout, QWidget
    except ImportError:
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget
    from multipanel.qt_vector_canvas import QtVectorCanvas
    from multipanel.vector_canvas import CanvasScene
    from test_vector_canvas import BLUE, make_drawing, scene

    app = QApplication([])
    window = QWidget()
    window.resize(500, 700)
    layout = QVBoxLayout(window)
    band = scene()
    second = CanvasScene.from_color_regions(
        make_drawing(), (BLUE,), {"blue": (0.45, 0.3)})
    canvas = QtVectorCanvas([band, second], hover_text="Pick a joint")
    layout.addWidget(canvas)
    layout.addStretch()
    window.show()
    app.processEvents()
    assert canvas.hasHeightForWidth()
    assert abs(canvas.height() - canvas.heightForWidth(canvas.width())) <= 1
    assert abs(canvas.sceneToWidget(0, 0.3).x() - canvas.padding) < 1e-3
    clicked, hovered, pages = [], [], []
    canvas.itemClicked.connect(clicked.append)
    canvas.itemHovered.connect(hovered.append)
    canvas.currentPageChanged.connect(pages.append)
    point = canvas.sceneToWidget(*band.items["left"].centre).toPoint()
    assert canvas.itemAt(QPointF(point)) == "left"
    QTest.mouseMove(canvas, point)
    app.processEvents()
    assert hovered == ["left"], hovered
    assert canvas.tooltipAt(QPointF(point)) == "Left joint"
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    assert clicked == ["left"] and canvas.selectedItem() == "left"
    empty = canvas.sceneToWidget(0.5, 0.55).toPoint()
    assert canvas.tooltipAt(QPointF(empty)) == "Pick a joint"
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=empty)
    assert clicked == ["left"]
    image = canvas.grab().toImage()
    QTest.mouseMove(canvas, empty)
    app.processEvents()
    image = canvas.grab().toImage()
    pixel = image.pixelColor(point)
    assert (pixel.red(), pixel.green(), pixel.blue()) == band.style.selected
    canvas.selectItem("blue")
    assert canvas.currentScene() is second and pages == [second]
    print("OK")
""")


def test_qt_canvas():
    qt = None
    for binding in ("PyQt5", "PyQt6"):
        try:
            __import__(f"{binding}.QtWidgets")
            qt = binding
            break
        except ImportError:
            continue
    if qt is None:
        pytest.skip("no Qt binding")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [sys.executable, "-c", QT_SCRIPT, str(SRC), str(Path(__file__).parent)],
        capture_output=True, text=True, timeout=120, env=env)
    assert result.returncode == 0 and "OK" in result.stdout, (
        result.stdout[-2000:] + result.stderr[-2000:])
