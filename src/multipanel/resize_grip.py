"""Bottom-edge grips for resizing UI elements vertically by dragging.

A :class:`VerticalResizeGrip` watches a horizontal strip (normally the bottom
edge of a docked panel or of an element inside one).  Hovering it shows a
north-south cursor and a small grip pill; dragging reports the vertical
travel to its owner; double-clicking asks the owner to reset to the natural
height.  The grip only intercepts presses on its strip (it aborts them, so
nothing underneath also reacts), and it takes no space of its own.
"""

from __future__ import annotations

import vtk

from ._widget_support import UI_Z_PANEL_CONTROL, theme_value

__all__ = ["VerticalResizeGrip"]

# Pixels either side of the edge that count as the grip.
GRIP_SLACK_PX = 4.0
GRIP_PILL_WIDTH_PX = 34.0
GRIP_PILL_HEIGHT_PX = 6.0


class VerticalResizeGrip:
    """Drag handle along a horizontal edge.

    *edge* is a callable returning ``(x0, x1, y)`` in normalized viewport
    coordinates, or ``None`` while the grip is inactive (hidden owner,
    collapsed panel, ...).  *active*, if given, is a further (possibly
    costlier) check made only when the pointer is on the edge.  *on_start* is called on press, *on_drag* with the
    total vertical travel in display pixels (positive = downwards, i.e.
    taller), *on_end* on release and *on_reset* on a double-click.
    """

    def __init__(self, renderer, interactor, edge, on_drag, on_start=None,
                 on_end=None, on_reset=None, active=None,
                 name="resize_grip", priority=5.0):
        self.renderer = renderer
        self.interactor = interactor
        self.edge = edge
        self.on_start = on_start
        self.on_drag = on_drag
        self.on_end = on_end
        self.on_reset = on_reset
        self.active = active
        self.hover = False
        self.dragging = False
        self._start_y = None
        self._idle_color = theme_value(renderer, "muted_text_color",
                                       (0.55, 0.55, 0.58))
        self._active_color = theme_value(renderer, "accent_color_rgb",
                                         (0.1, 0.6, 1.0))
        self.name = name
        # Drawn only while hovered or dragged; created on first use so it
        # never precedes lower-z UI built after the grip.
        self.pill = None
        self._tags = {
            "move": interactor.AddObserver("MouseMoveEvent", self._on_move,
                                           priority),
            "press": interactor.AddObserver("LeftButtonPressEvent",
                                            self._on_press, priority),
            "release": interactor.AddObserver("LeftButtonReleaseEvent",
                                              self._on_release, priority),
        }

    # -- geometry -------------------------------------------------------------
    def _window_size(self):
        width, height = self.interactor.GetRenderWindow().GetSize()
        return max(1, width), max(1, height)

    def _hit(self):
        edge = self.edge()
        if edge is None:
            return False
        x0, x1, y = edge
        width, height = self._window_size()
        px, py = self.interactor.GetEventPosition()
        if not (x0 * width <= px <= x1 * width and
                abs(py - y * height) <= GRIP_SLACK_PX):
            return False
        return self.active is None or bool(self.active())

    def _ensure_pill(self):
        if self.pill is None:
            from .controls import VectorPanelBackground

            self.pill = VectorPanelBackground(
                self.renderer, self.interactor, bounds=(0, 0.01, 0, 0.01),
                panel_color=(1, 1, 1), border_color=(1, 1, 1), opacity=1.0,
                movable=False, resizable=False, corner_radius=0.0,
                ui_z_order=UI_Z_PANEL_CONTROL, name=self.name,
                decorations_only=True)
        return self.pill

    def refresh(self):
        """Place (or hide) the pill for the current edge and state."""
        edge = self.edge()
        show = edge is not None and (self.hover or self.dragging)
        if not show:
            if self.pill is not None and self.pill.visible:
                self.pill.SetVisibility(False)
            return
        self._ensure_pill()
        x0, x1, y = edge
        width, height = self._window_size()
        half_w = GRIP_PILL_WIDTH_PX / 2.0 / width
        half_h = GRIP_PILL_HEIGHT_PX / 2.0 / height
        cx = (x0 + x1) / 2.0
        well = (cx - half_w, cx + half_w, y - half_h, y + half_h)
        # The layer's bounds are a transparent strip around the well.
        pad_x, pad_y = 6.0 / width, 6.0 / height
        self.pill.SetBounds(well[0] - pad_x, well[1] + pad_x,
                            well[2] - pad_y, well[3] + pad_y)
        self.pill.wells = [well]
        self.pill.well_color = self._active_color
        self.pill.SetVisibility(True)
        self.pill.Modified()

    # -- events ---------------------------------------------------------------
    def _abort(self, key):
        command = self.interactor.GetCommand(self._tags[key])
        if command is not None:
            command.SetAbortFlag(1)

    def _set_cursor(self, resize):
        self.interactor.GetRenderWindow().SetCurrentCursor(
            vtk.VTK_CURSOR_SIZENS if resize else vtk.VTK_CURSOR_DEFAULT)

    def _on_move(self, caller=None, event=None):
        if self.dragging:
            travel = self._start_y - self.interactor.GetEventPosition()[1]
            self.on_drag(float(travel))
            self.refresh()
            self._abort("move")
            return
        hover = self._hit()
        if hover != self.hover:
            self.hover = hover
            self._set_cursor(hover)
            self.refresh()
            self.interactor.GetRenderWindow().Render()

    def _on_press(self, caller=None, event=None):
        if not self._hit():
            return
        if self.interactor.GetRepeatCount() > 0 and self.on_reset is not None:
            self.on_reset()
            self.refresh()
            self.interactor.GetRenderWindow().Render()
            self._abort("press")
            return
        self.dragging = True
        self._start_y = self.interactor.GetEventPosition()[1]
        if self.on_start is not None:
            self.on_start()
        self.refresh()
        self._abort("press")

    def _on_release(self, caller=None, event=None):
        if not self.dragging:
            return
        self.dragging = False
        self._start_y = None
        self.hover = self._hit()
        self._set_cursor(self.hover)
        if self.on_end is not None:
            self.on_end()
        self.refresh()
        self.interactor.GetRenderWindow().Render()
        self._abort("release")

    def Delete(self):
        for tag in self._tags.values():
            self.interactor.RemoveObserver(tag)
        self._tags = {}
        if self.hover:
            self._set_cursor(False)
        delete = getattr(self.pill, "Delete", None)
        if delete is not None:
            delete()
        self.pill = None
