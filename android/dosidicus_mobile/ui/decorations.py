"""Decoration placement layer + palette.

Decorations are interactive widgets (Kivy ``Scatter``) laid over the tank, which
gives multi-touch **drag to move** and **pinch to resize** for free. Double-tap a
decoration to remove it. Every change is written back to ``Simulation.decorations``
so placement, size and choice all persist in the save file.

The palette is a popup grid of thumbnails; tapping one drops that decoration into
the middle of the tank.
"""

from kivy.uix.floatlayout import FloatLayout
from kivy.uix.scatter import Scatter
from kivy.uix.image import Image
from kivy.uix.popup import Popup
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.button import Button
from kivy.core.image import Image as CoreImage
from kivy.metrics import dp

import os

from .assets import asset, ASSET_DIR


def _categorize(name):
    n = name.lower()
    if "plant" in n:
        return "plant"
    if "rock" in n or "bigr" in n or n.startswith("st_"):
        return "rock"
    if "castle" in n:
        return "castle"
    if "urchin" in n:
        return "urchin"
    return "decoration"


def _build_catalog():
    """All decoration PNGs bundled under assets/decoration/, categorised by name."""
    deco_dir = os.path.join(ASSET_DIR, "decoration")
    try:
        files = sorted(f for f in os.listdir(deco_dir) if f.lower().endswith(".png"))
    except OSError:
        files = []
    return [(f, _categorize(f)) for f in files]


# (asset file under assets/decoration/, category used by the brain effects)
DECO_CATALOG = _build_catalog()

_ASPECT_CACHE = {}
#: The tint of an object two squid are fighting over, when lit.
CONTEST_RED = (0.55, 0.0, 0.0, 1.0)


def deco_source(deco):
    """The image a decoration is drawn from. Headstones are not in the
    palette: they come only from a death, from assets/headstones."""
    folder = "headstones" if deco.get("category") == "headstone" else "decoration"
    return asset(f"{folder}/{deco['type']}")


def _aspect(deco):
    """width/height of a decoration texture (cached)."""
    source = deco_source(deco)
    if source not in _ASPECT_CACHE:
        try:
            tex = CoreImage(source).texture
            _ASPECT_CACHE[source] = (tex.width / tex.height) if tex.height else 1.0
        except Exception:
            _ASPECT_CACHE[source] = 1.0
    return _ASPECT_CACHE[source]


class _DecoScatter(Scatter):
    def __init__(self, layer, deco, **kwargs):
        # A headstone is dragged like anything else, but never pinched to
        # another size (and never removed: on_touch_down).
        super().__init__(
            do_rotation=False, do_translation=True,
            do_scale=deco.get("category") != "headstone",
            scale_min=0.3, scale_max=3.5, size_hint=(None, None), **kwargs)
        self.layer = layer
        self.deco = deco
        img = Image(source=deco_source(deco),
                    allow_stretch=True, keep_ratio=True,
                    size=self.size, size_hint=(None, None))
        self.bind(size=lambda *_: setattr(img, "size", self.size))
        self.add_widget(img)
        self.img = img
        # A headstone is drawn by the tank itself, behind the squid
        # (TankView._draw_headstones): this overlay sits in front of the
        # squid, so here the stone is only something to touch and drag.
        if deco.get("category") == "headstone":
            img.opacity = 0

    def on_touch_down(self, touch):
        # Out of sight behind an egg, it is not there to touch or remove.
        if self.layer.opacity <= 0 and self.deco.get("category") != "headstone":
            return False
        if self.collide_point(*touch.pos) and self.deco.get("category") == "headstone":
            # A headstone is never deleted; a tap reads its epitaph.
            if callable(self.layer.on_headstone):
                self.layer.on_headstone(self.deco)
            if touch.is_double_tap:
                return True
        elif self.collide_point(*touch.pos) and touch.is_double_tap:
            self.layer.remove(self)
            return True
        return super().on_touch_down(touch)

    def on_touch_up(self, touch):
        handled = super().on_touch_up(touch)
        # After any manipulation, persist the new centre + scale.
        if self.collide_point(*touch.pos) or touch.grab_current is self:
            self.layer.sync(self)
        return handled


class DecorationLayer(FloatLayout):
    """Overlay that owns one _DecoScatter per Simulation decoration."""

    def __init__(self, simulation, **kwargs):
        super().__init__(**kwargs)
        self.sim = simulation
        self._scatters = {}
        self.on_headstone = None   # callback(decoration) when a headstone is tapped
        self.bind(size=lambda *_: self.rebuild(), pos=lambda *_: self.rebuild())

    def set_simulation(self, sim):
        self.sim = sim
        self.rebuild()

    # base on-screen height of a decoration at scale 1.0 (responsive, DPI-safe)
    def _base_h(self, category=None):
        if category == "rock":
            # Rocks default to ~50% of the squid's size (it picks them up).
            squid_w = max(dp(80), self.height * 0.26) * 0.8
            return max(dp(28), 0.5 * squid_w)
        return max(dp(56), self.height * 0.18)

    # ---- coordinate mapping between tank space and this widget ----
    def _to_screen(self, tx, ty):
        tw, th = self.sim.tank_size
        return (self.x + (tx / tw) * self.width,
                self.y + (1.0 - ty / th) * self.height)

    def _to_tank(self, sx, sy):
        tw, th = self.sim.tank_size
        return ((sx - self.x) / self.width * tw,
                (1.0 - (sy - self.y) / self.height) * th)

    def _place(self, scatter, deco):
        base_h = self._base_h(deco.get("category"))
        aspect = _aspect(deco)
        scatter.size = (base_h * aspect, base_h)
        scatter.scale = deco.get("scale", 1.0)
        cx, cy = self._to_screen(deco["x"], deco["y"])
        scatter.center = (cx, cy)

    def rebuild(self, *args):
        """Recreate all scatters (on load, resize or orientation change)."""
        self.clear_widgets()
        self._scatters.clear()
        if self.width < 2 or self.height < 2:
            return
        for deco in self.sim.decorations:
            sc = _DecoScatter(self, deco)
            self._place(sc, deco)
            self._scatters[deco["id"]] = sc
            self.add_widget(sc)

    def add(self, deco):
        sc = _DecoScatter(self, deco)
        self._place(sc, deco)
        self._scatters[deco["id"]] = sc
        self.add_widget(sc)

    def remove(self, scatter):
        self.sim.remove_decoration(scatter.deco["id"])
        self._scatters.pop(scatter.deco["id"], None)
        self.remove_widget(scatter)

    def sync_physics(self):
        """Reposition scatters the engine is moving (a carried or thrown rock),
        so programmatic motion shows without the user touching them, drop
        scatters whose decoration the engine deleted (e.g. a rock thrown out of
        the tank), and add any the engine placed (a headstone)."""
        live_ids = {d["id"] for d in self.sim.decorations}
        for did, sc in list(self._scatters.items()):
            if did not in live_ids:
                self.remove_widget(sc)
                self._scatters.pop(did, None)
        if self.width >= 2 and self.height >= 2:
            for deco in self.sim.decorations:
                if deco["id"] not in self._scatters:
                    self.add(deco)

        # The rock two squid are fighting over flashes dark red.
        flashing, lit = self.sim.contested_flash()
        for did, sc in self._scatters.items():
            colour = CONTEST_RED if (did == flashing and lit) else (1, 1, 1, 1)
            if tuple(sc.img.color) != colour:
                sc.img.color = colour

        ids = set(self.sim._rock_velocities.keys())
        if self.sim.squid.carried_rock_id is not None:
            ids.add(self.sim.squid.carried_rock_id)
        # rocks currently being stolen by a visiting squid
        for v in getattr(self.sim, "visitors", []):
            if v.get("carried_rock") is not None:
                ids.add(v["carried_rock"])
        # headstones the squid is pushing
        ids.update(getattr(self.sim, "_stone_slides", {}).keys())
        for did in ids:
            sc = self._scatters.get(did)
            deco = next((d for d in self.sim.decorations if d["id"] == did), None)
            if sc is not None and deco is not None:
                sc.center = self._to_screen(deco["x"], deco["y"])

    def sync(self, scatter):
        """Write a scatter's current centre + scale back to the sim record."""
        tx, ty = self._to_tank(*scatter.center)
        tw, th = self.sim.tank_size
        tx = max(0, min(tw, tx))
        ty = max(0, min(th, ty))
        self.sim.update_decoration(scatter.deco["id"], x=tx, y=ty, scale=scatter.scale)


def open_decoration_palette(on_pick):
    """Show a grid of decoration thumbnails; call on_pick(type, category)."""
    popup = Popup(title="Add a decoration", size_hint=(0.92, 0.8),
                  title_size=dp(18))
    scroll = ScrollView()
    grid = GridLayout(cols=4, spacing=dp(6), padding=dp(8), size_hint_y=None)
    grid.bind(minimum_height=grid.setter("height"))
    cell = dp(72)
    for deco_type, category in DECO_CATALOG:
        btn = Button(size_hint_y=None, height=cell,
                     background_normal=asset(f"decoration/{deco_type}"),
                     background_down=asset(f"decoration/{deco_type}"))

        def _pick(_btn, t=deco_type, c=category):
            popup.dismiss()
            on_pick(t, c)
        btn.bind(on_release=_pick)
        grid.add_widget(btn)
    scroll.add_widget(grid)
    popup.content = scroll
    popup.open()
    return popup
