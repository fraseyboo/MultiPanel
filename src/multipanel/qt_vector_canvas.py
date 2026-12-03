"""The Qt twin of :class:`multipanel.vector_canvas.VectorCanvas`.

:class:`QtVectorCanvas` shows the same model (``CanvasScene`` /
``CanvasPages``) in a ``QWidget`` with the same interface: ``setContent``,
``selectItem``, ``cyclePage``, ``itemAt`` and the ``itemClicked``,
``itemHovered`` and ``currentPageChanged`` signals. The drawing spans the
widget's width and its height follows (Qt height-for-width), up to
``max_height_fraction`` of the window; hovering highlights an item and
shows its tooltip.

Needs PyQt5 or PyQt6.
"""
from __future__ import annotations

try:
    from PyQt5.QtCore import QEvent, QPointF, QSize, Qt, pyqtSignal
    from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPolygonF
    from PyQt5.QtWidgets import QSizePolicy, QToolTip, QWidget
except ImportError:  # pragma: no cover - PyQt6 platforms
    from PyQt6.QtCore import QEvent, QPointF, QSize, Qt, pyqtSignal
    from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPolygonF
    from PyQt6.QtWidgets import QSizePolicy, QToolTip, QWidget

from .vector_canvas import DEFAULT_PADDING, as_pages, fit_rect


def _point(event):
    """An event's position (``position()`` in Qt 6, ``pos()`` in Qt 5)."""
    if hasattr(event, "position"):
        return event.position()
    return QPointF(event.pos())


class QtVectorCanvas(QWidget):
    """A vector drawing with interactable items, as a ``QWidget``."""

    itemClicked = pyqtSignal(object)
    itemHovered = pyqtSignal(object)
    currentPageChanged = pyqtSignal(object)

    FALLBACK_WIDTH = 240
    MINIMUM = 64

    def __init__(self, content=None, parent=None, *, hover_text=None,
                 padding=DEFAULT_PADDING, max_height_fraction=0.6,
                 select_on_click=True):
        super().__init__(parent)
        self.hover_text = hover_text
        self.padding = float(padding)
        self.max_height_fraction = max_height_fraction
        self.select_on_click = bool(select_on_click)
        self._pages = None
        self._scene = None
        self._cache = (None, None)
        self.setMinimumWidth(self.MINIMUM)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding,
                             QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMouseTracking(True)
        self.setContent(content)

    # -- content ----------------------------------------------------------------------
    def pages(self):
        return self._pages

    def currentScene(self):
        return self._pages.current if self._pages is not None else None

    def currentIndex(self):
        return self._pages.index if self._pages is not None else -1

    def count(self):
        return len(self._pages) if self._pages is not None else 0

    def setContent(self, content):
        self._pages = as_pages(content)
        self._show()

    def setCurrentIndex(self, index):
        if self._pages is not None:
            self._pages.set_index(index)
        self._show()

    def cyclePage(self, step=1):
        if self._pages is not None:
            self._pages.cycle(step)
        self._show()

    def selectItem(self, key, follow=True):
        if self._pages is not None:
            self._pages.select(key, follow)
        self._show()

    def selectedItem(self):
        return self._pages.selected if self._pages is not None else None

    def hoveredItem(self):
        scene = self.currentScene()
        return scene.hovered if scene is not None else None

    def _show(self):
        scene = self.currentScene()
        changed = scene is not self._scene
        if changed and self._scene is not None:
            self._scene.set_hovered(None)
        self._scene = scene
        if changed:
            self._hold_height()               # another shape, another height
            self.currentPageChanged.emit(scene)
        self.update()

    # -- size: height follows width --------------------------------------------
    def _hold_height(self):
        """Keep at least the height this width calls for: layouts squeeze
        a height-for-width widget when space runs short, which would leave
        the drawing fitting the height, not the width."""
        if self.width() > 1:
            self.setMinimumHeight(self.heightForWidth(self.width()))
        self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._scene is not None and \
                self.minimumHeight() != self.heightForWidth(self.width()):
            self._hold_height()

    def _max_height(self):
        if self.max_height_fraction is None:
            return None
        window = self.window()
        if window is None or window is self:
            return None
        return self.max_height_fraction * window.height()

    def hasHeightForWidth(self):
        return self._scene is not None

    def heightForWidth(self, width):
        if self._scene is None:
            return width
        return max(self.MINIMUM, round(self._scene.height_for_width(
            width, self._max_height(), self.padding)))

    def sizeHint(self):
        width = self.width() if self.width() > 1 else self.FALLBACK_WIDTH
        return QSize(width, self.heightForWidth(width))

    # -- coordinates ------------------------------------------------------------------
    def _frame(self):
        """``(x0, x1, y0, y1)`` of the unit square, y up from the bottom."""
        return fit_rect(self._scene.bounds(),
                        (0.0, float(self.width()), 0.0, float(self.height())),
                        self.padding)

    def sceneToWidget(self, u, v):
        """Widget point (y down) of drawing point ``(u, v)``."""
        x0, x1, y0, y1 = self._frame()
        return QPointF(x0 + u * (x1 - x0),
                       self.height() - (y0 + v * (y1 - y0)))

    def widgetToScene(self, point):
        """Drawing point under widget ``point``, or None."""
        if self._scene is None:
            return None
        x0, x1, y0, y1 = self._frame()
        if x1 <= x0:
            return None
        return ((point.x() - x0) / (x1 - x0),
                (self.height() - point.y() - y0) / (y1 - y0))

    def itemAt(self, point):
        """Key of the enabled item under widget ``point``, or None."""
        uv = self.widgetToScene(point)
        return None if uv is None else self._scene.item_at(*uv)

    # -- painting ------------------------------------------------------------------------
    def _paths(self):
        """One filled path per colour (no seams between triangles)."""
        drawing = self._scene.drawing
        key = (id(drawing), drawing.polydata.GetMTime(), self.width(),
               self.height())
        if self._cache[0] == key:
            return self._cache[1]
        x0, x1, y0, y1 = self._frame()
        height = self.height()
        screen = [QPointF(x0 + u * (x1 - x0), height - (y0 + v * (y1 - y0)))
                  for u, v in drawing.points()]
        paths = {}
        for triangle, color in zip(drawing.triangles(), drawing.colors):
            rgba = tuple(int(c) for c in color)
            path = paths.get(rgba)
            if path is None:
                path = paths[rgba] = QPainterPath()
                path.setFillRule(Qt.FillRule.WindingFill)
            path.addPolygon(QPolygonF([screen[i] for i in triangle]))
            path.closeSubpath()
        self._cache = (key, paths)
        return paths

    def paintEvent(self, _event):
        if self._scene is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        for rgba, path in self._paths().items():
            painter.fillPath(path, QColor(*rgba))
        painter.end()

    # -- pointer ------------------------------------------------------------------------
    def _set_hovered(self, key):
        if self._scene is not None and self._scene.set_hovered(key):
            self.setCursor(Qt.CursorShape.PointingHandCursor
                           if key is not None else Qt.CursorShape.ArrowCursor)
            self.update()
            self.itemHovered.emit(key)

    def mouseMoveEvent(self, event):
        self._set_hovered(self.itemAt(_point(event)))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._set_hovered(None)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        key = self.itemAt(_point(event))
        if key is None or event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        if self.select_on_click:
            self.selectItem(key, follow=False)
        self.itemClicked.emit(key)

    def tooltipAt(self, point):
        """The item's tooltip under ``point``, else the canvas's own."""
        key = self.itemAt(point)
        if key is not None:
            tooltip = self._scene.items[key].tooltip
            if tooltip:
                return tooltip
        return self.hover_text

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            text = self.tooltipAt(QPointF(event.pos()))
            if text:
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)
