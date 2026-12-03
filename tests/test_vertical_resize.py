"""Dragging docked panels and their list elements taller or shorter."""

import pytest

from multipanel._widget_support import set_ui_scale, user_scale
from multipanel.containers import DockPane, ScrollablePanel, WidgetPanel
from multipanel.controls import TextWidget
from multipanel.layouts import VBoxLayout
from multipanel.testing import UiHarness

SIZE = (1400, 900)


@pytest.fixture
def ui():
    previous = user_scale()
    set_ui_scale(1.0)
    with UiHarness(size=SIZE) as harness:
        yield harness
    set_ui_scale(previous)


def list_panel(ui, title="List panel", footer=False):
    """A layout panel: a caption above an embedded (expanding) list, and
    optionally a footer below it."""
    panel = WidgetPanel(ui.renderer, ui.interactor, {
        "list": {"widget_type": "scrollbox", "scrollbox_size": [0.94, 1.0],
                 "panel_offset": [0.5, -0.6],
                 "items": [f"Item {index}" for index in range(30)]}},
        panel_title=title, panel_position=(0.4, 0.8), panel_width=0.15,
        keep_aspect_ratio=False)
    caption = TextWidget(ui.renderer, ui.interactor, text="Caption",
                         scale_text_to_widget=False)
    column = VBoxLayout(spacing=4)
    column.addWidget(caption)
    items = panel.removeWidget("list")
    column.addWidget(items)
    if footer:
        column.addWidget(TextWidget(ui.renderer, ui.interactor, text="Footer",
                                    scale_text_to_widget=False))
    panel.setLayout(column)
    return panel, caption, items


def plain_panel(ui, title="Plain"):
    panel = WidgetPanel(ui.renderer, ui.interactor, {}, panel_title=title,
                        panel_position=(0.4, 0.5), panel_width=0.15,
                        keep_aspect_ratio=False)
    column = VBoxLayout(spacing=4)
    column.addWidget(TextWidget(ui.renderer, ui.interactor, text="Row",
                                scale_text_to_widget=False))
    panel.setLayout(column)
    return panel


def height_px(widget):
    bounds = widget.GetBounds()
    return (bounds[3] - bounds[2]) * SIZE[1]


def bottom_edge(widget):
    """Display point on the middle of *widget*'s bottom edge."""
    x0, x1, y0, _y1 = widget.GetBounds()[:4]
    return ((x0 + x1) / 2 * SIZE[0], y0 * SIZE[1])


def lower(point, pixels):
    return (point[0], point[1] - pixels)


@pytest.fixture(params=[False, True], ids=["list-at-bottom", "with-footer"])
def docked(ui, request):
    dock = DockPane(ui.renderer, ui.interactor, side="left", width=.22)
    panel, caption, items = list_panel(ui, footer=request.param)
    other = plain_panel(ui)
    dock.add_panel(panel)
    dock.add_panel(other)
    ui.process_events()
    return dock, panel, caption, items, other


def test_only_panels_with_expanding_content_resize(docked):
    dock, panel, _caption, _items, other = docked
    assert dock.panelResizable(panel)
    assert not dock.panelResizable(other)


def test_dragging_a_panel_edge_grows_its_list(ui, docked):
    dock, panel, caption, items, other = docked
    panel_before, list_before = height_px(panel), height_px(items)
    caption_before, other_top = height_px(caption), other.GetBounds()[3]

    ui.drag(bottom_edge(panel), lower(bottom_edge(panel), 120))
    ui.process_events()

    assert height_px(panel) == pytest.approx(panel_before + 120, abs=2)
    assert height_px(items) == pytest.approx(list_before + 120, abs=2)
    assert height_px(caption) == pytest.approx(caption_before, abs=1)
    assert other.GetBounds()[3] == pytest.approx(other_top - 120 / SIZE[1],
                                                 abs=2 / SIZE[1])
    assert dock.panelHeight(panel) == pytest.approx(panel_before + 120, abs=2)


def test_panel_cannot_shrink_below_its_minimum(ui, docked):
    dock, panel, _caption, items, _other = docked
    ui.drag(bottom_edge(panel), lower(bottom_edge(panel), -600))
    ui.process_events()
    minimum = dock._panel_height_limits(panel)[0]
    assert height_px(panel) == pytest.approx(minimum * SIZE[1], abs=1)
    assert height_px(items) >= items.minimumSizeHint()[1] - 1


def test_double_click_restores_the_natural_height(ui, docked):
    dock, panel, _caption, _items, _other = docked
    natural = height_px(panel)
    ui.drag(bottom_edge(panel), lower(bottom_edge(panel), 80))
    ui.process_events()
    ui.double_click(bottom_edge(panel))
    ui.process_events()
    assert dock.panelHeight(panel) is None
    assert height_px(panel) == pytest.approx(natural, abs=1)


def test_dragging_a_list_edge_sets_its_height(ui, docked):
    _dock, panel, caption, items, other = docked
    if abs(bottom_edge(items)[1] - bottom_edge(panel)[1]) <= 8:
        pytest.skip("the list's edge is the panel's edge (panel grip wins)")
    panel_before, list_before = height_px(panel), height_px(items)
    other_top = other.GetBounds()[3]

    ui.drag(bottom_edge(items), lower(bottom_edge(items), 60))
    ui.process_events()

    assert items.preferredHeight() == pytest.approx(list_before + 60, abs=2)
    assert height_px(items) == pytest.approx(list_before + 60, abs=2)
    assert height_px(panel) == pytest.approx(panel_before + 60, abs=2)
    assert other.GetBounds()[3] < other_top

    ui.double_click(bottom_edge(items))
    ui.process_events()
    assert items.preferredHeight() is None
    assert height_px(items) == pytest.approx(list_before, abs=1)


def test_list_drag_inside_a_dragged_panel_keeps_the_panel_height(ui, docked):
    dock, panel, _caption, items, _other = docked
    if abs(bottom_edge(items)[1] - bottom_edge(panel)[1]) <= 8:
        pytest.skip("the list's edge is the panel's edge (panel grip wins)")
    ui.drag(bottom_edge(panel), lower(bottom_edge(panel), 100))
    ui.process_events()
    panel_before, list_before = height_px(panel), height_px(items)
    ui.drag(bottom_edge(items), lower(bottom_edge(items), 40))
    ui.process_events()
    assert height_px(items) == pytest.approx(list_before + 40, abs=2)
    assert height_px(panel) == pytest.approx(panel_before + 40, abs=2)


def test_a_docked_list_panel_resizes(ui):
    dock = DockPane(ui.renderer, ui.interactor, side="right", width=.22)
    panel = ScrollablePanel(ui.interactor, [f"Row {i}" for i in range(40)],
                            title="Rows", x=0.7, y=0.4, width=0.2, height=0.3)
    dock.add_panel(panel)
    ui.process_events()
    before = height_px(panel)
    ui.drag(bottom_edge(panel), lower(bottom_edge(panel), 90))
    ui.process_events()
    assert height_px(panel) == pytest.approx(before + 90, abs=2)


def test_heights_survive_save_and_restore(ui, docked):
    dock, panel, _caption, _items, _other = docked
    panel.setObjectName("list_panel")
    dock.setPanelHeight(panel, 400)
    state = dock.saveState()
    assert state["panelHeights"] == {"list_panel": pytest.approx(400)}
    dock.setPanelHeight(panel, None)
    dock.restoreState(state)
    assert dock.panelHeight(panel) == pytest.approx(400)
    assert height_px(panel) == pytest.approx(400, abs=1)
