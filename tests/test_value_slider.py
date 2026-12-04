"""ValueSlider: a bounded slider whose value can also be typed."""

import pytest

from multipanel._widget_support import set_ui_scale, user_scale
from multipanel.events import MouseEvent
from multipanel.router import EventRouter
from multipanel.standard import PushButton
from multipanel.testing import UiHarness
from multipanel.units import px
from multipanel.value_slider import ValueSlider


@pytest.fixture
def ui():
    previous = user_scale()
    set_ui_scale(1.0)
    with UiHarness(size=(800, 600)) as harness:
        EventRouter.install(harness.interactor)
        yield harness
        EventRouter.uninstall(harness.interactor)
    set_ui_scale(previous)


def make(ui, **options):
    options.setdefault("minimum", 0.0)
    options.setdefault("maximum", 0.5)
    options.setdefault("value", 0.1)
    slider = ValueSlider(ui.renderer, ui.interactor, **options)
    slider.setGeometry(px(100), px(300), px(320), px(24))
    ui.process_events()
    return slider


def track_point(slider, fraction):
    """Display point at *fraction* along the slider's track."""
    x0, x1 = slider._geometry["track"]
    return (x0 + fraction * (x1 - x0), slider._geometry["cy"])


def centre(slider, part):
    x, y, w, h = slider._geometry[part]
    return (x + w / 2, y + h / 2)


def record(signal):
    values = []
    signal.connect(lambda *args: values.append(args[0] if args else None))
    return values


@pytest.fixture(params=["field", "handle"])
def display(request):
    return request.param


def test_values_are_clamped_and_snapped(ui):
    slider = make(ui, step=0.05)
    slider.setValue(0.123)
    assert slider.value() == pytest.approx(0.1)
    slider.setValue(9)
    assert slider.value() == pytest.approx(0.5)
    slider.setValue(-1)
    assert slider.value() == 0.0
    slider.setRange(0.2, 0.4)
    assert slider.value() == pytest.approx(0.2)
    assert slider.decimals() == 2
    assert slider.text(0.25) == "0.25"


def test_range_labels_and_value_are_drawn(ui, display):
    slider = make(ui, value_display=display, suffix=" cm")
    labels = slider._labels
    assert labels["minimum"].GetInput() == "0.00 cm"
    assert labels["maximum"].GetInput() == "0.50 cm"
    assert labels["value"].GetInput() == "0.10 cm"
    assert all(actor.GetVisibility() for actor in labels.values())
    slider.setRangeLabels(None)
    assert not labels["minimum"].GetVisibility()


def test_dragging_the_handle_follows_the_pointer(ui, display):
    slider = make(ui, value_display=display, value=0.0)
    changed, finished = record(slider.valueChanged), record(slider.editingFinished)
    ui.drag(centre(slider, "handle"), track_point(slider, 0.6))
    assert slider.value() == pytest.approx(0.3, abs=0.01)
    assert len(changed) > 1                       # tracked while dragging
    assert finished == [pytest.approx(slider.value())]


def test_clicking_the_track_jumps_there(ui):
    slider = make(ui)
    ui.click(track_point(slider, 0.8))
    assert slider.value() == pytest.approx(0.4, abs=0.01)


def test_without_tracking_the_value_is_reported_on_release(ui):
    slider = make(ui, tracking=False, value=0.0)
    changed = record(slider.valueChanged)
    ui.drag(centre(slider, "handle"), track_point(slider, 1.0))
    assert changed == [pytest.approx(0.5)]


def test_typing_in_the_field_commits_a_clamped_value(ui):
    slider = make(ui, step=0.01)
    finished = record(slider.editingFinished)
    ui.click(centre(slider, "field"))
    assert slider.isEditing()
    ui.key_clicks("0.237")
    assert slider._labels["value"].GetInput() == "0.237|"
    ui.key("Return")
    assert not slider.isEditing()
    assert slider.value() == pytest.approx(0.24)
    assert finished == [pytest.approx(0.24)]

    ui.click(centre(slider, "field"))
    ui.key_clicks("7")
    ui.key("Return")
    assert slider.value() == pytest.approx(0.5)  # clamped to the maximum


def test_double_clicking_the_pill_edits_the_value(ui):
    slider = make(ui, value_display="handle")
    ui.double_click(centre(slider, "handle"))
    assert slider.isEditing()
    ui.key_clicks("0.42")
    ui.key("KP_Enter")
    assert slider.value() == pytest.approx(0.42)


def test_a_quick_second_press_on_the_knob_drags_in_field_mode(ui):
    slider = make(ui, value=0.0)
    ui.double_click(centre(slider, "handle"))     # macOS: clickCount 2
    assert not slider.isEditing()
    ui.drag(centre(slider, "handle"), track_point(slider, 0.5))
    assert slider.value() == pytest.approx(0.25, abs=0.01)


def test_escape_and_bad_text_leave_the_value(ui):
    slider = make(ui)
    ui.click(centre(slider, "field"))
    ui.key_clicks("0.3")
    ui.key("Escape")
    assert slider.value() == pytest.approx(0.1)
    assert not slider.isEditing()

    ui.click(centre(slider, "field"))
    ui.key_clicks("--")
    ui.key("Return")
    assert slider.value() == pytest.approx(0.1)
    assert slider._rejected


def test_keys_and_wheel_step_the_value_unless_drag_only(ui):
    slider = make(ui, step=0.01, drag_only=False)
    ui.click(centre(slider, "handle"))            # focus, no change
    assert slider.value() == pytest.approx(0.1)
    ui.key("Right")
    assert slider.value() == pytest.approx(0.11)
    ui.key("Prior")
    assert slider.value() == pytest.approx(0.21)
    ui.key("End")
    assert slider.value() == pytest.approx(0.5)
    ui.key("Home")
    assert slider.value() == 0.0
    ui.wheel(centre(slider, "handle"), steps=3)
    assert slider.value() == pytest.approx(0.03)


def button(ui):
    widget = PushButton(ui.renderer, ui.interactor, "Other")
    widget.setGeometry(px(500), px(100), px(120), px(30))
    ui.process_events()
    clicks = []
    widget.clicked.connect(lambda *args: clicks.append(True))
    return widget, clicks


def test_drag_only_slider_lets_go_after_the_drag(ui):
    slider = make(ui, step=0.01)
    other, clicks = button(ui)
    ui.drag(centre(slider, "handle"), track_point(slider, 0.5))
    assert slider.value() == pytest.approx(0.25)
    assert not slider.isDragging() and not slider.hasFocus()
    # Keys, the wheel and clicks elsewhere no longer reach it.
    ui.key("Right")
    ui.wheel(centre(slider, "handle"), steps=3)
    ui.click(other)
    ui.move(track_point(slider, 0.9))
    assert slider.value() == pytest.approx(0.25)
    assert clicks == [True]


def test_a_failing_slot_does_not_leave_the_slider_grabbing(ui, capsys):
    slider = make(ui)
    other, clicks = button(ui)

    def broken(_value):
        raise RuntimeError("slot failed")

    slider.editingFinished.connect(broken)
    try:
        ui.drag(centre(slider, "handle"), track_point(slider, 0.5))
    except RuntimeError:
        pass                     # VTK may print or propagate it
    value = slider.value()
    assert not slider.isDragging()
    ui.click(other)
    ui.move(track_point(slider, 0.9))
    assert clicks == [True]
    assert slider.value() == value


def test_a_lost_release_ends_the_drag_at_the_next_press(ui):
    slider = make(ui, value=0.0)
    other, clicks = button(ui)
    finished = record(slider.editingFinished)
    ui.press(centre(slider, "handle"))
    ui.move(track_point(slider, 0.5))
    # The release happens outside the window: VTK never reports it, so
    # the slider follows the pointer until the next press ends the drag.
    ui.press(other)
    assert not slider.isDragging()
    value = slider.value()
    assert finished == [pytest.approx(value)]
    ui.release(other)
    assert clicks == [True]
    ui.move(track_point(slider, 0.1))
    assert slider.value() == pytest.approx(value)


@pytest.mark.parametrize("other_button", ["middle", "right"])
def test_a_release_missed_for_another_button_does_not_keep_the_grab(
        ui, other_button):
    # A camera drag in the scene takes VTK's event focus, so the router may
    # never see that button's release.  The slider's grab must still end
    # with its own (left) release.
    slider = make(ui, value=0.0)
    other, clicks = button(ui)
    ui.press((700, 500), other_button)           # release never arrives
    ui.drag(centre(slider, "handle"), track_point(slider, 0.5))
    value = slider.value()
    ui.click(other)
    ui.click(other)
    assert clicks == [True, True]
    assert slider.value() == pytest.approx(value)


def test_a_move_without_the_button_ends_the_drag(ui):
    slider = make(ui, value=0.0)
    ui.press(centre(slider, "handle"))
    ui.move(track_point(slider, 0.4))
    x, y = track_point(slider, 0.8)
    slider.mouseMoveEvent(MouseEvent(MouseEvent.MOVE, (x, y)))
    assert not slider.isDragging()
    assert slider.value() == pytest.approx(0.2, abs=0.01)


def test_leaving_the_slider_vertically_ends_the_drag(ui):
    slider = make(ui, value=0.0)
    other, clicks = button(ui)
    finished = record(slider.editingFinished)
    x, y = centre(slider, "handle")
    ui.press((x, y))
    ui.move((x + 40, y + 8))                   # a small wobble is fine
    assert slider.isDragging()
    ui.move(track_point(slider, 0.5))
    value = slider.value()
    ui.move((x + 200, y + 60))                 # well below the slider
    assert not slider.isDragging()
    assert finished == [pytest.approx(value)]
    ui.move(track_point(slider, 0.9))          # button still held
    ui.release()
    assert slider.value() == pytest.approx(value)
    ui.click(other)
    assert clicks == [True]


def test_escape_cancels_a_drag_and_restores_the_value(ui):
    slider = make(ui, value=0.1)
    finished = record(slider.editingFinished)
    ui.press(centre(slider, "handle"))
    ui.move(track_point(slider, 0.8))
    assert slider.value() == pytest.approx(0.4, abs=0.01)
    ui.key("Escape")
    assert not slider.isDragging()
    assert slider.value() == pytest.approx(0.1)
    ui.move(track_point(slider, 0.3))
    ui.release()
    assert slider.value() == pytest.approx(0.1)
    assert finished == []


def test_escape_cancels_even_without_focus(ui):
    slider = make(ui, value=0.1)
    ui.press(centre(slider, "handle"))
    ui.move(track_point(slider, 0.8))
    slider.clearFocus()
    ui.key("Escape")
    assert not slider.isDragging()
    assert slider.value() == pytest.approx(0.1)


def test_escape_cancels_typing(ui):
    slider = make(ui)
    ui.click(centre(slider, "field"))
    ui.key_clicks("0.3")
    ui.key("Escape")
    assert not slider.isEditing() and not slider.hasFocus()
    assert slider.value() == pytest.approx(0.1)


def test_clicking_away_ends_typing_and_applies_it(ui):
    slider = make(ui)
    other, _clicks = button(ui)
    finished = record(slider.editingFinished)
    ui.click(centre(slider, "field"))
    ui.key_clicks("0.3")
    ui.click((700, 500))                       # empty scene
    assert not slider.isEditing() and not slider.hasFocus()
    assert finished == [pytest.approx(0.3)]
    ui.click(centre(slider, "field"))
    ui.key_clicks("0.2")
    ui.click(other)                            # another control
    assert not slider.isEditing()
    assert slider.value() == pytest.approx(0.2)
    ui.key("Right")                            # keys go elsewhere now
    assert slider.value() == pytest.approx(0.2)


def test_hiding_the_slider_mid_drag_ends_it(ui):
    slider = make(ui, value=0.0)
    ui.press(centre(slider, "handle"))
    ui.move(track_point(slider, 0.4))
    slider.SetVisibility(False)
    assert not slider.isDragging()


def test_disabled_slider_ignores_input(ui):
    slider = make(ui)
    slider.setEnabled(False)
    ui.click(track_point(slider, 0.9))
    ui.click(centre(slider, "field"))
    assert slider.value() == pytest.approx(0.1)
    assert not slider.isEditing()


def test_close_removes_its_text(ui):
    slider = make(ui)
    actor = slider._labels["minimum"]
    slider.close()
    assert not ui.renderer.HasViewProp(actor) or not actor.GetVisibility()
