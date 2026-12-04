"""A slider for a bounded number that also takes typed values.

``ValueSlider`` is for values with known limits (a rounding radius between
0 and half a box side, an opacity, ...)::

      0.00 ━━━━━━━━●──────── 0.50   [ 0.12 ]      value_display="field"
      0.00 ━━━━━━[0.12]───── 0.50                 value_display="handle"

* The limits are drawn at the ends of the track (``range_labels="inline"``),
  below them (``"below"``, more room for the track) or not at all (``None``).
* The current value is shown in an editable field to the right of the track
  (``"field"``) or on the dragged handle itself (``"handle"``).
* Drag the handle or click the track to jump.  By default the slider is
  drag-only: it listens from the press to the release (or until the
  pointer strays above or below it) and then lets go of focus, so keys,
  the wheel and later clicks reach whatever else they were meant for.
  ``drag_only=False`` adds wheel and arrow-key stepping (PageUp/PageDown,
  Home/End) while it has focus.
* Escape cancels a drag or a typed value on any slider, focused or not,
  and puts the value back.
* Click the field (or double-click the handle) to type a value.  Enter or
  leaving the field commits it, clamped to the range and snapped to the
  step; Escape cancels.  Text that is not a number is rejected.

Signals: ``valueChanged(value)`` while the value changes (only on release
and commit when ``tracking`` is off), ``sliderPressed()``,
``sliderReleased()`` and ``editingFinished(value)`` after a drag ends or a
typed value is committed (a good point to do expensive work).
"""

from __future__ import annotations

import logging
import math
import os
import weakref

import vtk

from ._widget_support import apply_ui_font, rounded_rect_polydata, ui_layer
from .core import Signal, SizePolicy
from .standard import NativeWidget, _rgba
from .text_buffer import TextBuffer
from .vtk_compat import add_actor_2d, remove_actor_2d

__all__ = ["ValueSlider"]

_DISPLAYS = ("field", "handle")
_RANGE_LABELS = ("inline", "below", None)
_ALLOWED_CHARS = set("0123456789.-+eE")

# Escape cancels whichever slider is dragged or typed into, focused or not.
ESCAPE_PRIORITY = 500.0          # ahead of the router's key delivery
_live_sliders = weakref.WeakSet()
_escape_observers = weakref.WeakKeyDictionary()


logger = logging.getLogger(__name__)
# MULTIPANEL_TRACE_SLIDERS=1 shows each slider's interaction steps on stderr
# (this logger only; MULTIPANEL_LOG=debug shows them with everything else).
if os.environ.get("MULTIPANEL_TRACE_SLIDERS", "") not in ("", "0"):
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(name)s: %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.DEBUG)


def _trace(slider, step, **details):
    if logger.isEnabledFor(logging.DEBUG):
        extra = " ".join(f"{key}={value}" for key, value in details.items())
        logger.debug("%s: %s value=%g dragging=%s editing=%s %s",
                     slider.objectName(), step, slider._value,
                     slider._dragging, slider._editing is not None, extra)


def _install_escape(interactor):
    try:
        tag = _escape_observers.get(interactor)
    except TypeError:                     # not weak-referenceable
        return
    if tag is not None and interactor.GetCommand(tag) is not None:
        return                # installed (a UI rebuild may have removed it)

    def on_key(caller, _event):
        if caller.GetKeySym() != "Escape":
            return
        cancelled = [slider for slider in list(_live_sliders)
                     if slider.interactor is caller and slider.isVisible()
                     and slider.cancel()]
        if cancelled:
            command = caller.GetCommand(tag)
            if command is not None:
                command.SetAbortFlag(1)
            caller.GetRenderWindow().Render()

    tag = interactor.AddObserver("KeyPressEvent", on_key, ESCAPE_PRIORITY)
    _escape_observers[interactor] = tag


class ValueSlider(NativeWidget):
    """Horizontal slider over ``[minimum, maximum]`` with a typed value."""

    FOCUS_POLICY = "StrongFocus"
    FONT_SIZE = 11
    LABEL_FONT_SIZE = 9

    TRACK_PX = 4.0             # track thickness
    KNOB_PX = 14.0             # round handle diameter ("field" display)
    PILL_HEIGHT_PX = 18.0      # value-carrying handle ("handle" display)
    FIELD_PAD_PX = 6.0
    GAP_PX = 6.0
    # A drag ends when the pointer strays this far above or below the slider.
    DRAG_Y_SLACK_PX = 12.0

    def __init__(self, renderer, interactor, parent=None, minimum=0.0,
                 maximum=1.0, value=None, step=None, decimals=None,
                 suffix="", value_display="field", range_labels="inline",
                 tracking=True, drag_only=True, object_name=None):
        if value_display not in _DISPLAYS:
            raise ValueError(f"value_display must be one of {_DISPLAYS}")
        if range_labels not in _RANGE_LABELS:
            raise ValueError(f"range_labels must be one of {_RANGE_LABELS}")
        self._minimum = float(minimum)
        self._maximum = max(float(minimum), float(maximum))
        self._step = None if not step else abs(float(step))
        self._decimals = decimals
        self._suffix = str(suffix)
        self._display = value_display
        self._range_labels = range_labels
        self._tracking = bool(tracking)
        self._drag_only = bool(drag_only)
        self._value = self._fit(self._minimum if value is None else value)
        self._dragging = False
        self._editing = None          # TextBuffer while typing a value
        self._rejected = False        # last typed text was not a number
        self._geometry = {}           # part rects relative to the widget
        super().__init__(renderer, interactor, parent,
                         object_name or "value_slider")
        self.valueChanged = Signal(self)
        self.sliderPressed = Signal(self)
        self.sliderReleased = Signal(self)
        self.editingFinished = Signal(self)
        self._labels = {name: self._make_text_actor()
                        for name in ("minimum", "maximum", "value")}
        # Focus/hover changes land after focusIn/focusOut: repaint on them.
        self.styleStateChanged.connect(lambda *_: self.refresh())
        _live_sliders.add(self)
        _install_escape(interactor)
        if self._drag_only:
            # Focus only for typing into the field, never from Tab.
            self.setFocusPolicy("ClickFocus")
        self.refresh()

    # -- value API --------------------------------------------------------------
    def minimum(self):
        return self._minimum

    def maximum(self):
        return self._maximum

    def setRange(self, minimum, maximum):
        self._minimum = float(minimum)
        self._maximum = max(self._minimum, float(maximum))
        self._set_value(self._value, emit=True)
        self.updateGeometry()
        self.refresh()

    def setMinimum(self, minimum):
        self.setRange(minimum, max(minimum, self._maximum))

    def setMaximum(self, maximum):
        self.setRange(min(self._minimum, maximum), maximum)

    def step(self):
        return self._step

    def setStep(self, step):
        self._step = None if not step else abs(float(step))
        self._set_value(self._value, emit=True)

    def decimals(self):
        """Decimal places shown: explicit, else from the step, else 2."""
        if self._decimals is not None:
            return int(self._decimals)
        if self._step:
            text = f"{self._step:.10f}".rstrip("0")
            return max(0, len(text.split(".")[1])) if "." in text else 0
        return 2

    def setDecimals(self, decimals):
        self._decimals = None if decimals is None else max(0, int(decimals))
        self.updateGeometry()
        self.refresh()

    def suffix(self):
        return self._suffix

    def setSuffix(self, suffix):
        self._suffix = str(suffix)
        self.updateGeometry()
        self.refresh()

    def value(self):
        return self._value

    def setValue(self, value):
        """Set the value (clamped and snapped); emits ``valueChanged``."""
        self._set_value(value, emit=True)

    def valueDisplay(self):
        return self._display

    def setValueDisplay(self, display):
        if display not in _DISPLAYS:
            raise ValueError(f"value_display must be one of {_DISPLAYS}")
        self._display = display
        self.updateGeometry()
        self.refresh()

    def rangeLabels(self):
        return self._range_labels

    def setRangeLabels(self, placement):
        if placement not in _RANGE_LABELS:
            raise ValueError(f"range_labels must be one of {_RANGE_LABELS}")
        self._range_labels = placement
        self.updateGeometry()
        self.refresh()

    def hasTracking(self):
        return self._tracking

    def setTracking(self, tracking):
        self._tracking = bool(tracking)

    def isEditing(self):
        return self._editing is not None

    def text(self, value=None):
        """The value as displayed, e.g. ``"0.12 cm"``."""
        value = self._value if value is None else value
        return f"{value:.{self.decimals()}f}{self._suffix}"

    def _fit(self, value):
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("value must be finite")
        value = min(max(value, self._minimum), self._maximum)
        if self._step:
            steps = round((value - self._minimum) / self._step)
            value = min(self._maximum, self._minimum + steps * self._step)
        return value

    def _set_value(self, value, emit):
        value = self._fit(value)
        changed = not math.isclose(value, self._value, rel_tol=0.0,
                                   abs_tol=1e-12)
        self._value = value
        if changed:
            self.refresh()
            if emit and (self._tracking or not self._dragging):
                self.valueChanged.emit(value)
        return changed

    def _keyboard_step(self):
        if self._step:
            return self._step
        return (self._maximum - self._minimum) / 100.0 or 1.0

    # -- typed values -------------------------------------------------------------
    def startEditing(self):
        """Begin typing a value (selects the current number)."""
        if not self._available:
            return
        _trace(self, "typing starts")
        self.setFocus(reason="other")
        self._editing = TextBuffer(f"{self._value:.{self.decimals()}f}")
        self._editing.selectAll()
        self._rejected = False
        self.refresh()

    def commitEditing(self):
        """Apply the typed value; returns False if it was not a number."""
        buffer, self._editing = self._editing, None
        if buffer is None:
            return True
        _trace(self, "typing committed", text=repr(buffer.text))
        text = buffer.text.strip()
        if self._suffix and text.endswith(self._suffix.strip()):
            text = text[: -len(self._suffix.strip())].strip()
        try:
            value = float(text)
            if not math.isfinite(value):
                raise ValueError(text)
        except ValueError:
            self._rejected = True
            self.refresh()
            return False
        self._rejected = False
        before = self._value
        self._set_value(value, emit=True)
        self.refresh()
        if not math.isclose(before, self._value, rel_tol=0.0, abs_tol=1e-12):
            self.editingFinished.emit(self._value)
        return True

    def cancelEditing(self):
        self._editing = None
        self.refresh()

    @property
    def editing(self):
        """True while a value is typed: the router then ends it (and
        commits) on a click outside native widgets, like a text field."""
        return self._editing is not None

    def cancelDrag(self):
        """Stop a drag and put the value back as it was at the press."""
        if not self._dragging:
            return False
        self._dragging = False
        if self._drag_only:
            self.clearFocus(reason="other")
        self._set_value(self._press_value, emit=self._tracking)
        self.refresh()
        self.sliderReleased.emit()
        return True

    def cancel(self):
        """Escape: abandon a drag or a typed value; True if there was one."""
        if self._dragging or self._editing is not None:
            _trace(self, "escape")
        if self._dragging:
            return self.cancelDrag()
        if self._editing is not None:
            self.cancelEditing()
            if self._drag_only:
                self.clearFocus(reason="other")
            return True
        return False

    # -- geometry ---------------------------------------------------------------
    def _make_text_actor(self):
        actor = vtk.vtkTextActor()
        actor.IsUI = True
        actor.PickableOff()
        apply_ui_font(actor.GetTextProperty())
        actor.GetTextProperty().SetVerticalJustificationToCentered()
        actor.SetVisibility(False)
        add_actor_2d(ui_layer(self.renderer), actor)
        return actor

    def _label_font(self):
        return max(7, int(round(self.LABEL_FONT_SIZE * self.fontSize()
                                / max(1, self.FONT_SIZE))))

    def _measure(self, text, size):
        prop = vtk.vtkTextProperty()
        prop.ShallowCopy(self.text_actor.GetTextProperty())
        prop.SetFontSize(size)
        box = [0, 0, 0, 0]
        window = self.interactor.GetRenderWindow()
        vtk.vtkTextRenderer.GetInstance().GetBoundingBox(
            prop, text or "0", box, max(1, window.GetDPI()))
        return (box[1] - box[0] + 1), (box[3] - box[2] + 1)

    def _widest_value_px(self):
        """Display px of the widest value text, so the field never jumps."""
        return max(self._measure(self.text(v), self.fontSize())[0]
                   for v in (self._minimum, self._maximum,
                             -abs(self._maximum)))

    def defaultSizePolicy(self):
        return SizePolicy(SizePolicy.Expanding, SizePolicy.Fixed)

    def sizeHint(self):
        scale = self.px(1)
        field = (self._widest_value_px() / scale + 2 * self.FIELD_PAD_PX
                 + self.GAP_PX if self._display == "field" else 0.0)
        height = max(self.PILL_HEIGHT_PX, self.KNOB_PX) + 4.0
        if self._range_labels == "below":
            height += self._measure("0", self._label_font())[1] / scale
        return (160.0 + field, height)

    def minimumSizeHint(self):
        return (80.0, self.sizeHint()[1])

    def _layout(self, x, y, width, height):
        """Part rects in viewport px: track, field, labels."""
        label_size = self._label_font()
        label_h = self._measure("0", label_size)[1]
        below = self._range_labels == "below"
        row_h = height - (label_h if below else 0.0)
        row_y = y + height - row_h            # the slider row is on top
        cy = row_y + row_h / 2
        right = x + width
        parts = {"cy": cy, "row": (row_y, row_h)}
        if self._display == "field":
            field_w = self._widest_value_px() + 2 * self.px(self.FIELD_PAD_PX)
            field_h = min(row_h, self.px(self.PILL_HEIGHT_PX + 2))
            parts["field"] = (right - field_w, cy - field_h / 2, field_w,
                              field_h)
            right -= field_w + self.px(self.GAP_PX)
        track_x0, track_x1 = x, right
        if self._range_labels == "inline":
            min_w = self._measure(self.text(self._minimum), label_size)[0]
            max_w = self._measure(self.text(self._maximum), label_size)[0]
            parts["minimum"] = (x, cy)
            parts["maximum"] = (right - self.px(2), cy)
            track_x0 += min_w + self.px(self.GAP_PX)
            track_x1 -= max_w + self.px(self.GAP_PX + 2)
        # The handle stays inside the track ends.
        if self._display == "handle":
            half = (self._widest_value_px() + 2 * self.px(self.FIELD_PAD_PX)) / 2
        else:
            half = self.px(self.KNOB_PX) / 2
        if self._range_labels == "below":
            parts["minimum"] = (track_x0, y + label_h / 2)
            parts["maximum"] = (track_x1 - self.px(2), y + label_h / 2)
        parts["track"] = (track_x0 + half, max(track_x0 + half + 1,
                                               track_x1 - half))
        parts["half"] = half
        return parts

    def _handle_x(self, parts):
        x0, x1 = parts["track"]
        span = self._maximum - self._minimum
        t = 0.0 if span <= 0 else (self._value - self._minimum) / span
        return x0 + t * (x1 - x0)

    # -- drawing ------------------------------------------------------------------
    def refresh(self):
        for actor in getattr(self, "_labels", {}).values():
            actor.SetVisibility(False)
        super().refresh()

    def _place(self, name, text, x, y, size, color, align):
        actor = self._labels[name]
        prop = actor.GetTextProperty()
        prop.SetFontSize(size)
        prop.SetColor(*color[:3])
        {"left": prop.SetJustificationToLeft,
         "right": prop.SetJustificationToRight,
         "center": prop.SetJustificationToCentered}[align]()
        actor.SetInput(text)
        actor.GetPositionCoordinate().SetCoordinateSystemToViewport()
        actor.SetPosition(x, y)
        actor.SetVisibility(bool(text))

    def paint(self, x, y, width, height, tokens):
        if not hasattr(self, "_labels"):      # still in the base __init__
            return [], []
        parts = self._layout(x, y, width, height)
        self._geometry = {"origin": (x, y), "size": (width, height),
                          **parts}
        cy = parts["cy"]
        x0, x1 = parts["track"]
        hx = self._handle_x(parts)
        available = self._available
        accent = self.color("progress", "fill")
        groove = self.color("progress", "background")
        muted = self.color("muted", "text")
        text_color = self.textColor(tokens)
        track = self.px(self.TRACK_PX)
        shapes = [
            rounded_rect_polydata(x0, cy - track / 2, x1 - x0, track,
                                  [track / 2] * 4, _rgba(groove)),
            rounded_rect_polydata(x0, cy - track / 2, max(track, hx - x0),
                                  track, [track / 2] * 4, _rgba(accent))]

        # Handle: a round knob, or a pill carrying the value.
        active = self._dragging or self._hovered or self.hasFocus()
        if self._display == "handle":
            half = parts["half"]
            pill_h = self.px(self.PILL_HEIGHT_PX)
            border = self.color("field", "border",
                                *(("focus",) if self._editing else ()))
            fill = (self.color("field", "background") if self._editing
                    else accent)
            shapes.append(rounded_rect_polydata(
                hx - half, cy - pill_h / 2, 2 * half, pill_h,
                [pill_h / 2] * 4, _rgba(border if self._editing else accent)))
            shapes.append(rounded_rect_polydata(
                hx - half + 1, cy - pill_h / 2 + 1, 2 * half - 2, pill_h - 2,
                [pill_h / 2 - 1] * 4, _rgba(fill)))
            self._geometry["handle"] = (hx - half, cy - pill_h / 2, 2 * half,
                                        pill_h)
            on_pill = (tokens.get("accent_text", tokens["panel"])
                       if not self._editing else text_color)
            self._place("value", self._value_text(), hx, cy,
                        self.fontSize(), on_pill if available else muted,
                        "center")
        else:
            knob = self.px(self.KNOB_PX + (2 if active else 0))
            shapes.append(rounded_rect_polydata(
                hx - knob / 2, cy - knob / 2, knob, knob, [knob / 2] * 4,
                _rgba(accent)))
            inner = knob - self.px(6)
            shapes.append(rounded_rect_polydata(
                hx - inner / 2, cy - inner / 2, inner, inner, [inner / 2] * 4,
                _rgba(self.color("field", "background"))))
            self._geometry["handle"] = (hx - knob / 2, cy - knob / 2, knob,
                                        knob)
            fx, fy, fw, fh = parts["field"]
            states = ("focus",) if self._editing else (
                ("hover",) if self._hovered else ())
            border = (self.color("field", "border", *states)
                      if not self._rejected else (0.85, 0.25, 0.2))
            shapes.append(rounded_rect_polydata(fx, fy, fw, fh,
                                                [self.px(5)] * 4,
                                                _rgba(border)))
            shapes.append(rounded_rect_polydata(
                fx + 1, fy + 1, fw - 2, fh - 2, [self.px(5) - 1] * 4,
                _rgba(self.color("field", "background"))))
            self._place("value", self._value_text(),
                        fx + fw - self.px(self.FIELD_PAD_PX), cy,
                        self.fontSize(), text_color if available else muted,
                        "right")

        size = self._label_font()
        if self._range_labels is not None and self._labels_fit(
                parts, size):
            mx, my = parts["minimum"]
            nx, ny = parts["maximum"]
            self._place("minimum", self.text(self._minimum), mx, my, size,
                        muted, "left")
            self._place("maximum", self.text(self._maximum), nx, ny, size,
                        muted, "right")
        self.text_actor.SetInput("")
        return shapes, []

    def _labels_fit(self, parts, size):
        """Labels below the track are dropped when they would overlap."""
        if self._range_labels != "below":
            return True
        width = sum(self._measure(self.text(value), size)[0]
                    for value in (self._minimum, self._maximum))
        return width + self.px(self.GAP_PX) <= (parts["maximum"][0]
                                                 - parts["minimum"][0])

    def _value_text(self):
        if self._editing is None:
            return self.text()
        buffer = self._editing
        if buffer.hasSelection():
            return f"[{buffer.text}]"
        caret = buffer.caret
        return buffer.text[:caret] + "|" + buffer.text[caret:]

    # -- hit testing --------------------------------------------------------------
    def _local(self, event):
        """Event position in the viewport px used for drawing."""
        gx, gy = event.globalPos()
        geometry = self.geometry("display")
        x, y, width, height = self.rect()
        if geometry is None or not geometry[2]:
            return gx, gy
        dx, dy, dw, dh = geometry
        return (x + (gx - dx) * width / dw, y + (gy - dy) * height / dh)

    def _in(self, name, point, slack=0.0):
        rect = self._geometry.get(name)
        if rect is None:
            return False
        rx, ry, rw, rh = rect
        px, py = point
        return (rx - slack <= px <= rx + rw + slack and
                ry - slack <= py <= ry + rh + slack)

    def _value_at(self, px):
        x0, x1 = self._geometry["track"]
        t = 0.0 if x1 <= x0 else min(1.0, max(0.0, (px - x0) / (x1 - x0)))
        return self._minimum + t * (self._maximum - self._minimum)

    # -- events -------------------------------------------------------------------
    def _end_drag(self):
        """Finish a drag: stop listening, then report the value.

        The state is cleared before any signal runs, so a slot that raises,
        relayouts or replaces the selection cannot leave a drag behind.
        """
        if not self._dragging:
            return
        self._dragging = False
        _trace(self, "drag ends")
        if self._drag_only:
            self.clearFocus(reason="other")   # keys/wheel go elsewhere
        self.refresh()
        self.sliderReleased.emit()
        if not math.isclose(self._press_value, self._value, rel_tol=0.0,
                            abs_tol=1e-12):
            if not self._tracking:
                self.valueChanged.emit(self._value)
            self.editingFinished.emit(self._value)

    def _near_row(self, y):
        """Whether *y* (viewport px) is within the slider's band, give or
        take :attr:`DRAG_Y_SLACK_PX` for an unsteady hand."""
        origin, size = self._geometry.get("origin"), self._geometry.get("size")
        if origin is None or size is None:
            return True
        slack = self.px(self.DRAG_Y_SLACK_PX)
        return origin[1] - slack <= y <= origin[1] + size[1] + slack

    def isDragging(self):
        return self._dragging

    def mousePressEvent(self, event):
        if self._dragging:
            self._end_drag()              # its release never arrived
        if event.button() != "left" or not self._available:
            event.ignore()
            return
        event.accept()
        point = self._local(event)
        if self._display == "field" and self._in("field", point):
            if self._editing is None:
                self.startEditing()
            return
        if self._editing is not None:
            self.commitEditing()
        if "track" not in self._geometry:
            return
        if not self._drag_only:
            self.setFocus(reason="mouse")
        # The router sends this press's moves and release here (an implicit
        # grab that ends with the release); no explicit grab is taken.
        self._dragging = True
        _trace(self, "press: drag starts")
        self._press_value = self._value
        self.sliderPressed.emit()
        if not self._in("handle", point, slack=self.px(2)):
            self._set_value(self._value_at(point[0]), emit=True)
        self._grab_offset = point[0] - self._handle_x(self._geometry)
        self.refresh()

    def mouseMoveEvent(self, event):
        if not self._dragging:
            event.ignore()
            return
        event.accept()
        if "left" not in event.buttons():
            _trace(self, "move without the button held")
            self._end_drag()              # released without telling us
            return
        point = self._local(event)
        if not self._near_row(point[1]):
            _trace(self, "pointer left the slider's row")
            self._end_drag()              # the pointer left the slider
            return
        self._set_value(self._value_at(point[0] - self._grab_offset),
                        emit=True)

    def mouseReleaseEvent(self, event):
        _trace(self, "release")
        if not self._dragging:
            event.ignore()
            return
        event.accept()
        self._end_drag()

    def mouseDoubleClickEvent(self, event):
        # Field display: the field is where values are typed, so a quick
        # second press on the knob (macOS counts it as a double-click) just
        # drags.  Handle display: double-clicking the pill types into it.
        if (self._display == "handle" and event.button() == "left" and
                self._available and
                self._in("handle", self._local(event), slack=self.px(2))):
            event.accept()
            self._end_drag()
            self.startEditing()
            return
        self.mousePressEvent(event)

    def wheelEvent(self, event):
        if (self._drag_only or not self._available or
                self._editing is not None):
            # Drag-only: wheel scrolls whatever holds the slider.
            event.ignore()
            return
        event.accept()
        steps = 1 if event.delta() > 0 else -1
        if self._set_value(self._value + steps * self._keyboard_step(),
                           emit=True):
            self.editingFinished.emit(self._value)

    def keyPressEvent(self, event):
        key = event.key()
        if self._editing is not None:
            event.accept()
            buffer = self._editing
            lowered = key.lower()
            if lowered in ("return", "kp_enter"):
                self.commitEditing()
            elif lowered == "escape":
                self.cancelEditing()
            elif lowered == "backspace":
                buffer.backspace()
            elif lowered == "delete":
                buffer.delete()
            elif lowered == "left":
                buffer.left()
            elif lowered == "right":
                buffer.right()
            elif lowered == "home":
                buffer.home()
            elif lowered == "end":
                buffer.end()
            elif event.text() and set(event.text()) <= _ALLOWED_CHARS:
                buffer.insert(event.text())
                self._rejected = False
            self.refresh()
            return
        if self._drag_only:
            event.ignore()                # keys belong to the scene
            return
        steps = {"right": 1, "up": 1, "left": -1, "down": -1,
                 "prior": 10, "next": -10}.get(key.lower())
        if steps is not None:
            value = self._value + steps * self._keyboard_step()
        elif key.lower() == "home":
            value = self._minimum
        elif key.lower() == "end":
            value = self._maximum
        elif key.lower() in ("return", "kp_enter", "f2"):
            event.accept()
            self.startEditing()
            return
        else:
            event.ignore()
            return
        event.accept()
        if self._set_value(value, emit=True):
            self.editingFinished.emit(self._value)

    def focusOutEvent(self, reason="other"):
        if self._editing is not None:
            if not self.commitEditing():
                self.cancelEditing()          # leave it as it was
        super().focusOutEvent(reason)

    def SetVisibility(self, visible):
        if not visible:
            self._end_drag()
        super().SetVisibility(visible)

    def setEnabled(self, enabled):
        if not enabled:
            self._end_drag()
        super().setEnabled(enabled)

    def close(self):
        self._dragging = False
        _live_sliders.discard(self)
        layer = ui_layer(self.renderer)
        for actor in self._labels.values():
            remove_actor_2d(layer, actor)
        return super().close()
