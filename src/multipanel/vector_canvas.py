"""Vector canvases: triangulated drawings with interactable items.

A canvas shows a vector drawing (an SVG icon, triangulated as MultiPanel
icons are) and lets the user point at and click parts of it. The pieces:

* :class:`VectorDrawing`: the triangles and their RGBA colours, in
  normalised drawing coordinates (``u`` right, ``v`` up, within the unit
  square). :meth:`VectorDrawing.color_regions` finds the connected blobs
  of given colours (markers drawn in the SVG).
* :class:`CanvasItem`: one interactable element: a key, a hit shape
  (circle or rectangle in drawing coordinates), the drawing triangles it
  owns (recoloured as its state changes), a tooltip and ``data``.
* :class:`ItemStyle`: how item states look: hovered items are lightened,
  the selected item takes ``selected``, disabled items are faded.
* :class:`CanvasScene`: a drawing plus its items, with the hovered and
  selected item; :meth:`CanvasScene.from_color_regions` makes an item per
  marker blob, keyed by the nearest anchor.
* :class:`CanvasPages`: several scenes shown one at a time (views of the
  same subject), sharing a selection.
* :class:`VectorCanvas`: the VTK widget. It fills its layout's width and
  asks for the height the drawing's shape calls for (height-for-width, up
  to ``max_height_fraction`` of the window); hovering highlights an item
  and shows its tooltip; clicking emits ``itemClicked(key)``.

:mod:`multipanel.qt_vector_canvas` has the Qt twin, ``QtVectorCanvas``,
over the same model.

The model (everything but :class:`VectorCanvas`) needs NumPy and VTK only.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np
import vtk
from vtkmodules.util.numpy_support import vtk_to_numpy

from .core import Signal

DEFAULT_PADDING = 4.0      # px kept clear around a drawing
DEFAULT_HIT_SLACK = 1.6    # circles: hits this many radii out still count


# -- geometry ------------------------------------------------------------------
def fit_rect(content_bounds, rect, padding=DEFAULT_PADDING):
    """Where the unit square goes so ``content_bounds`` fits ``rect``.

    ``content_bounds`` is ``(u0, u1, v0, v1)`` within the unit square;
    ``rect`` is ``(x0, x1, y0, y1)`` in pixels with y up. The content is
    scaled uniformly to the largest size that fits ``rect`` less ``padding``
    on every side, centred. Returns the pixel ``(x0, x1, y0, y1)`` of the
    unit square: point ``(u, v)`` lands at ``(x0 + u (x1 - x0),
    y0 + v (y1 - y0))``.
    """
    u0, u1, v0, v1 = content_bounds
    x0, x1, y0, y1 = rect
    width = max(u1 - u0, 1e-9)
    height = max(v1 - v0, 1e-9)
    room_x = max(x1 - x0 - 2 * padding, 0.0)
    room_y = max(y1 - y0 - 2 * padding, 0.0)
    scale = min(room_x / width, room_y / height)
    left = (x0 + x1 - scale * width) / 2.0 - scale * u0
    bottom = (y0 + y1 - scale * height) / 2.0 - scale * v0
    return left, left + scale, bottom, bottom + scale


def height_for_width(aspect, width, max_height=None,
                     padding=DEFAULT_PADDING):
    """Height that lets content of ``aspect`` (width / height) span
    ``width`` less padding; capped at ``max_height``."""
    inner = max(width - 2 * padding, 0.0)
    height = inner / max(aspect, 1e-9) + 2 * padding
    return height if max_height is None else min(height, max_height)


# -- drawing ------------------------------------------------------------------------
class VectorDrawing:
    """Triangles with one RGBA colour each, in the unit square (v up).

    ``colors`` is a live NumPy view of the polydata's cell colours: change
    it, then call :meth:`modified`. ``original`` keeps the colours the
    drawing was loaded with.
    """

    def __init__(self, polydata):
        polys = polydata.GetPolys()
        offsets = vtk_to_numpy(polys.GetOffsetsArray())
        if len(offsets) > 1 and not np.all(np.diff(offsets) == 3):
            raise ValueError("vector drawings must be triangulated")
        scalars = polydata.GetCellData().GetScalars()
        if scalars is None or scalars.GetNumberOfComponents() != 4 or \
                scalars.GetDataType() != vtk.VTK_UNSIGNED_CHAR:
            raise ValueError("vector drawings need RGBA (uint8) cell colours")
        self.polydata = polydata
        self.colors = vtk_to_numpy(scalars)
        self.original = self.colors.copy()

    @classmethod
    def from_file(cls, path, cache_path=None):
        """A drawing from an ``.svg``, ``.png`` or ``.vtk`` icon file.

        SVG/PNG sources are converted (``multipanel.icon_converter``) and,
        with ``cache_path``, cached there as ``.vtk``: an existing cache is
        used as is (delete it after editing the source).
        """
        path = os.fspath(path)
        if cache_path is not None and os.path.isfile(cache_path):
            path = os.fspath(cache_path)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"no drawing {path!r}")
        if path.endswith(".vtk"):
            reader = vtk.vtkPolyDataReader()
            reader.SetFileName(path)
            reader.Update()
            polydata = vtk.vtkPolyData()
            polydata.DeepCopy(reader.GetOutput())
            return cls(polydata)
        from .controls import VectorButtonWidget
        if cache_path is None:
            # Convert through a throwaway cache: the same route (and so the
            # same drawing) as a cached icon.
            import tempfile
            with tempfile.TemporaryDirectory() as folder:
                return cls.from_file(path, os.path.join(folder, "icon.vtk"))
        built = VectorButtonWidget._build_cached_icon(
            path, os.fspath(cache_path))
        if not isinstance(built, vtk.vtkPolyData):
            raise OSError(f"could not convert {path!r} into {cache_path!r}")
        polydata = vtk.vtkPolyData()
        polydata.DeepCopy(built)
        return cls(polydata)

    # -- geometry ------------------------------------------------------------------
    def points(self):
        """``(P, 2)`` point coordinates."""
        return vtk_to_numpy(self.polydata.GetPoints().GetData())[:, :2]

    def triangles(self):
        """``(T, 3)`` point indices."""
        return vtk_to_numpy(
            self.polydata.GetPolys().GetConnectivityArray()).reshape(-1, 3)

    def bounds(self):
        """``(u0, u1, v0, v1)``: the drawing's extent."""
        return tuple(float(v) for v in self.polydata.GetBounds()[:4])

    def aspect(self):
        """Width / height of the drawing."""
        u0, u1, v0, v1 = self.bounds()
        return (u1 - u0) / max(v1 - v0, 1e-9)

    def cell_bounds(self, cells):
        """``(u0, u1, v0, v1)`` of the triangles ``cells``."""
        xy = self.points()[self.triangles()[np.asarray(cells)].ravel()]
        low, high = xy.min(axis=0), xy.max(axis=0)
        return float(low[0]), float(high[0]), float(low[1]), float(high[1])

    # -- colour ------------------------------------------------------------------------
    def modified(self):
        """Tell VTK (and painters' caches) the colours changed."""
        self.polydata.GetCellData().GetScalars().Modified()
        self.polydata.Modified()

    def color_regions(self, colors):
        """``[cells]`` per connected blob of triangles whose RGB is one of
        ``colors`` (triangles sharing a point are connected)."""
        rgb = self.original[:, :3]
        wanted = np.zeros(len(rgb), dtype=bool)
        for color in colors:
            wanted |= (rgb == np.asarray(color[:3])).all(axis=1)
        cells = np.flatnonzero(wanted)
        if not len(cells):
            return []
        corners = self.triangles()[cells]
        parent = {}

        def root(point):
            parent.setdefault(point, point)
            while parent[point] != point:
                parent[point] = parent[parent[point]]
                point = parent[point]
            return point

        for a, b, c in corners:
            ra = root(int(a))
            for other in (int(b), int(c)):
                ro = root(other)
                if ro != ra:
                    parent[ro] = ra
        groups = {}
        for cell, corner in zip(cells, corners):
            groups.setdefault(root(int(corner[0])), []).append(int(cell))
        return [np.asarray(group) for group in groups.values()]


# -- items --------------------------------------------------------------------------
SHAPES = ("circle", "rect", "cells")


@dataclass
class CanvasItem:
    """An interactable element of a :class:`CanvasScene`.

    ``shape`` is ``"circle"`` (``centre`` and ``radius``), ``"rect"``
    (``centre`` and ``half_size``) or ``"cells"`` (the item's own
    triangles: exact outlines, e.g. organs in an anatomical drawing), in
    drawing coordinates. A circle hits within ``hit_slack`` radii (default:
    the scene's). ``cells`` are the drawing triangles that show the item's
    state; an item without cells is an invisible hotspot. For a ``"cells"``
    item, ``centre`` and ``half_size`` are its cells' bounding box.
    """

    key: object
    centre: tuple
    radius: float = 0.0
    shape: str = "circle"
    half_size: tuple = (0.0, 0.0)
    cells: np.ndarray = field(default_factory=lambda: np.zeros(0, int))
    tooltip: str | None = None
    enabled: bool = True
    data: object = None
    hit_slack: float | None = None

    def __post_init__(self):
        if self.shape not in SHAPES:
            raise ValueError("CanvasItem shape must be one of "
                             + ", ".join(map(repr, SHAPES)))
        self.centre = (float(self.centre[0]), float(self.centre[1]))
        self.cells = np.asarray(self.cells, dtype=int)
        if self.shape == "cells" and not len(self.cells):
            raise ValueError("a 'cells' CanvasItem needs cells")

    @classmethod
    def rect(cls, key, bounds, **options):
        """A rectangular item over ``(u0, u1, v0, v1)``."""
        u0, u1, v0, v1 = bounds
        return cls(key, ((u0 + u1) / 2, (v0 + v1) / 2), shape="rect",
                   half_size=((u1 - u0) / 2, (v1 - v0) / 2), **options)

    def distance(self, u, v, slack=DEFAULT_HIT_SLACK):
        """How far ``(u, v)`` is from the centre if it hits, else None
        (``"cells"`` items: within their bounding box; the scene tests the
        triangles themselves)."""
        du, dv = u - self.centre[0], v - self.centre[1]
        if self.shape in ("rect", "cells"):
            hits = (abs(du) <= self.half_size[0] and
                    abs(dv) <= self.half_size[1])
        else:
            slack = self.hit_slack if self.hit_slack is not None else slack
            hits = np.hypot(du, dv) <= slack * self.radius
        return float(np.hypot(du, dv)) if hits else None

    def bounds(self, slack=DEFAULT_HIT_SLACK):
        """``(u0, u1, v0, v1)`` of the hit shape."""
        if self.shape in ("rect", "cells"):
            hu, hv = self.half_size
        else:
            slack = self.hit_slack if self.hit_slack is not None else slack
            hu = hv = slack * self.radius
        u, v = self.centre
        return u - hu, u + hu, v - hv, v + hv


@dataclass
class ItemStyle:
    """How item states recolour their cells.

    ``selected`` replaces the RGB of the selected item (None: it keeps its
    colours); ``hover_lighten`` mixes a hovered item toward white; disabled
    items keep ``disabled_alpha`` of their opacity. With ``dim_others``,
    while an item is selected every other item is mixed that far toward
    ``dim_color``, so the selection stands out in its own colours.
    """

    selected: tuple | None = (64, 200, 96)
    hover_lighten: float = 0.35
    disabled_alpha: float = 0.35
    dim_others: float = 0.0
    dim_color: tuple = (225, 225, 225)

    def color(self, original, *, hovered=False, selected=False,
              enabled=True, dimmed=False):
        """``(N, 4)`` uint8 colours for cells of ``original`` colour."""
        rgba = np.array(original, dtype=float)
        if selected and self.selected is not None:
            rgba[:, :3] = self.selected[:3]
        if dimmed and self.dim_others:
            rgba[:, :3] += ((np.asarray(self.dim_color[:3], dtype=float) -
                             rgba[:, :3]) * self.dim_others)
        if hovered and enabled:
            rgba[:, :3] += (255.0 - rgba[:, :3]) * self.hover_lighten
        if not enabled:
            rgba[:, 3] *= self.disabled_alpha
        return np.clip(np.round(rgba), 0, 255).astype(np.uint8)


# -- scenes ---------------------------------------------------------------------------
class CanvasScene:
    """A :class:`VectorDrawing` with interactable :class:`CanvasItem` s."""

    def __init__(self, drawing, items=(), name=None, style=None,
                 hit_slack=DEFAULT_HIT_SLACK):
        self.drawing = drawing
        self.name = name
        self.style = style if style is not None else ItemStyle()
        self.hit_slack = float(hit_slack)
        self.items = {}
        self._corners = {}            # key -> (n, 3, 2) triangle corners
        self.hovered = None
        self.selected = None
        for item in items:
            self.add_item(item)

    @classmethod
    def from_color_regions(cls, drawing, colors, anchors=None, *,
                           tooltips=None, shape="circle", tolerance=3.0,
                           min_distance=0.05, **options):
        """A scene with items made of the blobs of ``colors`` in ``drawing``.

        With ``anchors`` (``{key: (u, v)}``, or ``{key: [(u, v), ...]}`` for
        an item made of several blobs, such as a pair of lungs) each anchor
        point claims the nearest blob whose centre is within ``max(tolerance
        * radius, min_distance)``; blobs nobody claims are left out, so
        redrawing the source keeps its keys as long as the blobs stay roughly
        in place. Items follow the anchors' order. Without anchors there is
        an item per blob, keyed by its index. ``shape`` is ``"circle"``
        (markers: hit near the blob) or ``"cells"`` (hit on the blob's own
        triangles). ``tooltips`` maps keys to text, or is a callable
        ``key -> text``.
        """
        blobs = []
        for cells in drawing.color_regions(colors):
            u0, u1, v0, v1 = drawing.cell_bounds(cells)
            blobs.append((cells, np.array(((u0 + u1) / 2, (v0 + v1) / 2)),
                          max(u1 - u0, v1 - v0) / 2))
        if anchors is None:
            groups = {index: [blob] for index, blob in enumerate(blobs)}
        else:
            claims = []
            for key, at in anchors.items():
                points = np.asarray(at, dtype=float).reshape(-1, 2)
                claims += [(key, point) for point in points]
            # Closest pairs first, so one stray anchor can't steal a blob.
            pairs = sorted(
                (float(np.linalg.norm(point - blob[1])), c, b)
                for c, (_key, point) in enumerate(claims)
                for b, blob in enumerate(blobs)
                if np.linalg.norm(point - blob[1]) <= max(
                    tolerance * blob[2], min_distance))
            claimed, taken = {}, set()
            for _distance, c, b in pairs:
                if c not in claimed and b not in taken:
                    claimed[c] = b
                    taken.add(b)
            groups = {}
            for c, (key, _point) in enumerate(claims):
                if c in claimed:
                    groups.setdefault(key, []).append(blobs[claimed[c]])
        items = []
        for key, members in groups.items():
            cells = np.concatenate([member[0] for member in members])
            u0, u1, v0, v1 = drawing.cell_bounds(cells)
            tooltip = (tooltips(key) if callable(tooltips) else
                       (tooltips or {}).get(key))
            items.append(CanvasItem(
                key, ((u0 + u1) / 2, (v0 + v1) / 2),
                max(u1 - u0, v1 - v0) / 2, shape=shape,
                half_size=((u1 - u0) / 2, (v1 - v0) / 2), cells=cells,
                tooltip=tooltip))
        return cls(drawing, items, **options)

    # -- items ------------------------------------------------------------------------
    @property
    def keys(self):
        return list(self.items)

    @property
    def interactive(self):
        """Whether any item can be clicked."""
        return any(item.enabled for item in self.items.values())

    def __contains__(self, key):
        return key in self.items

    def add_item(self, item):
        if item.key in self.items:
            raise ValueError(f"duplicate canvas item {item.key!r}")
        self.items[item.key] = item
        self._restyle(item.key)
        return item

    def remove_item(self, key):
        item = self.items.pop(key)
        self._corners.pop(key, None)
        if len(item.cells):
            self.drawing.colors[item.cells] = \
                self.drawing.original[item.cells]
            self.drawing.modified()
        if self.hovered == key:
            self.hovered = None
        if self.selected == key:
            self.selected = None
        return item

    def item_at(self, u, v, include_disabled=False):
        """The key of the item under ``(u, v)``, or None.

        Circles and rectangles (markers, drawn over the rest) come first,
        the nearest centre winning; then ``"cells"`` items, the one drawn
        on top winning.
        """
        best, best_rank = None, None
        for key, item in self.items.items():
            if not (item.enabled or include_disabled):
                continue
            distance = item.distance(u, v, self.hit_slack)
            if distance is None:
                continue
            if item.shape == "cells":
                top = self._top_cell(item, u, v)
                if top is None:
                    continue
                rank = (0, top)
            else:
                rank = (1, -distance)
            if best is None or rank > best_rank:
                best, best_rank = key, rank
        return best

    def _top_cell(self, item, u, v):
        """The highest-numbered (topmost) of ``item``'s triangles under
        ``(u, v)``, or None."""
        corners = self._corners.get(item.key)
        if corners is None or len(corners) != len(item.cells):
            corners = self.drawing.points()[
                self.drawing.triangles()[item.cells]]
            self._corners[item.key] = corners
        a, b, c = corners[:, 0], corners[:, 1], corners[:, 2]
        point = np.array((u, v))

        def side(p, q):
            return ((q[:, 0] - p[:, 0]) * (point[1] - p[:, 1]) -
                    (q[:, 1] - p[:, 1]) * (point[0] - p[:, 0]))

        d1, d2, d3 = side(a, b), side(b, c), side(c, a)
        inside = ~(((d1 < 0) | (d2 < 0) | (d3 < 0)) &
                   ((d1 > 0) | (d2 > 0) | (d3 > 0)))
        hits = item.cells[inside]
        return int(hits.max()) if len(hits) else None

    # -- states --------------------------------------------------------------------
    def set_hovered(self, key):
        """Hover ``key`` (None: nothing); return whether that changed."""
        key = key if key in self.items else None
        if key == self.hovered:
            return False
        previous, self.hovered = self.hovered, key
        self._restyle(previous, key)
        return True

    def set_selected(self, key):
        """Select ``key`` (None: nothing); return whether that changed."""
        key = key if key in self.items else None
        if key == self.selected:
            return False
        previous, self.selected = self.selected, key
        if self.style.dim_others and (previous is None or key is None):
            self._restyle(*self.items)          # dimming starts or ends
        else:
            self._restyle(previous, key)
        return True

    def set_item_enabled(self, key, enabled=True):
        item = self.items[key]
        if item.enabled != bool(enabled):
            item.enabled = bool(enabled)
            self._restyle(key)

    def _restyle(self, *keys):
        changed = False
        for key in keys:
            item = self.items.get(key)
            if item is None or not len(item.cells):
                continue
            self.drawing.colors[item.cells] = self.style.color(
                self.drawing.original[item.cells],
                hovered=key == self.hovered, selected=key == self.selected,
                enabled=item.enabled,
                dimmed=self.selected is not None and key != self.selected)
            changed = True
        if changed:
            self.drawing.modified()

    # -- layout ------------------------------------------------------------------------
    @property
    def polydata(self):
        return self.drawing.polydata

    def bounds(self):
        return self.drawing.bounds()

    def aspect(self):
        return self.drawing.aspect()

    def height_for_width(self, width, max_height=None,
                         padding=DEFAULT_PADDING):
        """Widget height that lets the drawing span ``width`` (capped at
        ``max_height``, where it fits the height instead)."""
        return height_for_width(self.aspect(), width, max_height, padding)


class CanvasPages:
    """Scenes shown one at a time, with one selection across them."""

    def __init__(self, scenes=()):
        self.scenes = list(scenes)
        self.index = 0
        self.selected = None

    def __len__(self):
        return len(self.scenes)

    def __iter__(self):
        return iter(self.scenes)

    @property
    def current(self):
        return self.scenes[self.index] if self.scenes else None

    def set_index(self, index):
        if self.scenes:
            self.index = int(index) % len(self.scenes)
        return self.current

    def cycle(self, step=1):
        return self.set_index(self.index + step) if self.scenes else None

    def page_of(self, key):
        """Index of the first scene with item ``key``, or None."""
        for index, scene in enumerate(self.scenes):
            if key in scene:
                return index
        return None

    def select(self, key, follow=True):
        """Select ``key`` in every scene; with ``follow``, show a scene
        that has it if the current one doesn't. A key no scene has
        selects nothing."""
        key = key if self.page_of(key) is not None else None
        self.selected = key
        for scene in self.scenes:
            scene.set_selected(key)
        current = self.current
        if follow and current is not None and key not in current:
            index = self.page_of(key)
            if index is not None:
                self.index = index
        return self.current


def as_pages(content):
    """``content`` (None, a scene, a list of scenes or pages) as pages."""
    if content is None or isinstance(content, CanvasPages):
        return content
    if isinstance(content, CanvasScene):
        return CanvasPages([content])
    return CanvasPages(content)


# -- VTK widget ------------------------------------------------------------------------
from .controls import (  # noqa: E402  (the model above needs no widgets)
    ENABLE_HOVER_TEXT, VectorButtonWidget, get_hover_text_overlay)
from .core import SizePolicy  # noqa: E402
from .units import _current_scale  # noqa: E402


class _ItemHover:
    """What the tooltip overlay shows for one item of a canvas: the item's
    tooltip, over the item (see ``HoverTextOverlay``)."""

    def __init__(self, canvas, scene, key):
        self.canvas = canvas
        self.scene = scene
        self.key = key
        self.pixel_bounds = None

    @property
    def enabled(self):
        canvas = self.canvas
        item = self.scene.items.get(self.key)
        return bool(item is not None and item.enabled and canvas.enabled and
                    canvas._shown and canvas.currentScene() is self.scene)

    @property
    def actor(self):
        return self.canvas.actor

    @property
    def hover_text(self):
        item = self.scene.items.get(self.key)
        return item.tooltip if item is not None else None

    def _update_pixel_bounds(self):
        item = self.scene.items.get(self.key)
        if item is None:
            self.pixel_bounds = None
            return
        u0, u1, v0, v1 = item.bounds(self.scene.hit_slack)
        x0, y0 = self.canvas.sceneToDisplay(u0, v0)
        x1, y1 = self.canvas.sceneToDisplay(u1, v1)
        self.pixel_bounds = (x0, x1, y0, y1)

    def _point_in_bounds(self, x, y):
        return self.canvas.itemAt(x, y) == self.key


class VectorCanvas(VectorButtonWidget):
    """A vector drawing with interactable items, as a MultiPanel widget.

    ``content`` is a :class:`CanvasScene`, a list of them or
    :class:`CanvasPages`. Signals: ``itemClicked(key)``,
    ``itemHovered(key or None)``, ``currentPageChanged(scene or None)``.
    A click selects the item first unless ``select_on_click`` is False.
    ``hover_text`` is the canvas's own tooltip, shown away from items.
    """

    FALLBACK_WIDTH = 240.0         # logical px, before the first layout

    def __init__(self, renderer, interactor, content=None, *,
                 hover_text=None, name="vector canvas",
                 padding=DEFAULT_PADDING, max_height_fraction=0.6,
                 select_on_click=True, interactive=True):
        self.itemClicked = Signal(self)
        self.itemHovered = Signal(self)
        self.currentPageChanged = Signal(self)
        self._pages = None
        self._requested = None
        self._item_hovers = []
        self.padding = float(padding)
        self.max_height_fraction = max_height_fraction
        self.select_on_click = bool(select_on_click)
        super().__init__(renderer, interactor, input_data=vtk.vtkPolyData(),
                         callback=self._clicked, interactive=interactive,
                         hover_text=hover_text, name=name,
                         icon_name="vector_canvas")
        self.equal_aspect_ratio = False        # the drawing keeps its own
        # Placement a WidgetPanel uses before a layout takes the widget over.
        self.panel_offset = [0.5, -0.5]
        self.panel_size = [0.95, 0.95]
        self.setSizePolicy(SizePolicy.Expanding, SizePolicy.Fixed)
        if interactive:
            self.ownObserver(interactor, "MouseMoveEvent", self._on_move, 0.8)
            self.ownObserver(interactor, "LeaveEvent", self._on_leave, 0.8)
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
        """Show ``content`` (a scene, scenes or pages; None: nothing)."""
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
        """Select ``key`` on every page (None: nothing); with ``follow``,
        switch to a page that has it."""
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
        source = scene.polydata if scene is not None else vtk.vtkPolyData()
        changed = self.input_data is not source
        if changed:
            self.input_data = source
            self.input_states = [source]
            self.pd = None
            self._register_item_hovers(scene)
            self.updateGeometry()             # another shape, another height
        self.Modified()
        self.requestRender()
        if changed:
            self.currentPageChanged.emit(scene)

    def _register_item_hovers(self, scene):
        if not (self.interactive and ENABLE_HOVER_TEXT):
            return
        overlay = get_hover_text_overlay(self.renderer, self.interactor)
        for hover in self._item_hovers:
            overlay.unregister(hover)
        self._item_hovers = [] if scene is None else [
            _ItemHover(self, scene, key) for key in scene.items]
        for hover in self._item_hovers:     # checked before the canvas
            overlay.register(hover)

    # -- coordinates ------------------------------------------------------------------
    def sceneToDisplay(self, u, v):
        """Display pixel of drawing point ``(u, v)``."""
        x0, x1, y0, y1 = self.icon_pixel_bounds()
        return x0 + u * (x1 - x0), y0 + v * (y1 - y0)

    def displayToScene(self, x, y):
        """Drawing point under display pixel ``(x, y)``, or None."""
        x0, x1, y0, y1 = self.icon_pixel_bounds()
        if x1 <= x0 or y1 <= y0:
            return None
        return (x - x0) / (x1 - x0), (y - y0) / (y1 - y0)

    def itemAt(self, x, y):
        """Key of the enabled item under display pixel ``(x, y)``."""
        scene = self.currentScene()
        if scene is None or not self._shown:
            return None
        self._update_pixel_bounds()
        if not self._point_in_bounds(x, y):
            return None
        point = self.displayToScene(x, y)
        return None if point is None else scene.item_at(*point)

    # -- pointer ------------------------------------------------------------------------
    def _set_hovered(self, key):
        scene = self.currentScene()
        if scene is not None and scene.set_hovered(key):
            self.Modified()
            self.requestRender()
            self.itemHovered.emit(key)

    def _on_move(self, *_args):
        if not self.enabled:
            return
        self._set_hovered(self.itemAt(*self.interactor.GetEventPosition()))

    def _on_leave(self, *_args):
        self._set_hovered(None)

    def _clicked(self, _widget=None, _event=None):
        key = self.itemAt(*self.interactor.GetEventPosition())
        if key is None:
            return
        if self.select_on_click:
            self.selectItem(key, follow=False)
        self.itemClicked.emit(key)

    # -- placement and size -------------------------------------------------------
    def _icon_rect(self, x0, x1, y0, y1):
        scene = self.currentScene()
        if scene is None:
            return x0, x1, y0, y1
        return fit_rect(scene.bounds(), (x0, x1, y0, y1),
                        self.padding * _current_scale())

    def _max_height(self):
        """The height cap in logical px (None: uncapped)."""
        if self.max_height_fraction is None:
            return None
        try:
            window_height = self.viewportExtent()[1]
        except RuntimeError:
            return None
        return self.max_height_fraction * window_height / _current_scale()

    def _width(self):
        geometry = self.geometry("px")
        width = geometry[2] if geometry is not None else 0.0
        return width if width > 1.0 else self.FALLBACK_WIDTH

    def heightForWidth(self, width):
        scene = self.currentScene()
        if scene is None:
            return width
        return scene.height_for_width(width, self._max_height(),
                                      self.padding)

    def sizeHint(self):
        width = self._width()
        return (width, self.heightForWidth(width))

    def minimumSizeHint(self):
        return (64.0, 64.0)

    def SetBounds(self, x0, x1, y0, y1):
        # Layouts and the panel's own placement both end here.
        super().SetBounds(x0, x1, y0, y1)
        if getattr(self, "_pages", None) is not None:
            self._on_geometry()

    def SetVisibility(self, visible):
        # A panel hidden in an inactive tab drops layout requests; ask again
        # once it shows.
        was_shown = self._shown
        super().SetVisibility(visible)
        if visible and not was_shown and getattr(self, "_pages", None):
            self._requested = None
            self._on_geometry()
        if not visible:
            self._set_hovered(None)

    def _on_geometry(self):
        """Height follows width: after a layout, ask for another if the
        height it gave isn't the one this width calls for (once per hint,
        so a layout that can't comply doesn't loop)."""
        geometry = self.geometry("px")
        if geometry is None:
            return
        wanted = self.sizeHint()
        key = (round(wanted[0]), round(wanted[1]))
        if abs(wanted[1] - geometry[3]) > 1.0 and key != self._requested:
            self._requested = key
            self.updateGeometry()

    def Delete(self):
        if self._item_hovers:
            overlay = get_hover_text_overlay(self.renderer, self.interactor)
            for hover in self._item_hovers:
                overlay.unregister(hover)
            self._item_hovers = []
        super().Delete()
