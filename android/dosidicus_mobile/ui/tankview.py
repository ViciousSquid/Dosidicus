"""TankView - the aquarium: the squid, falling food and poop.

Renders the simulation's world state onto a Kivy canvas each frame. Sprite
frames reuse the original desktop artwork (right/left/sleep swim frames). Food
is only added via the Feed button (tapping the tank does nothing).
"""

import os
import time

from kivy.uix.widget import Widget
from kivy.graphics import Color, Rectangle, Ellipse, RoundedRectangle
from kivy.core.image import Image as CoreImage
from kivy.core.text import Label as CoreLabel
from kivy.metrics import dp

from .assets import asset


SQUID_ASPECT = 253.0 / 147.0  # native sprite aspect (wider than tall)


def _load(name):
    path = asset(name)
    if os.path.exists(path):
        try:
            return CoreImage(path).texture
        except Exception:
            return None
    return None


def _load_egg_frame(rel):
    """Egg anim frames are black-on-white JPGs; key out the white to alpha and
    crop to the egg so it sits nicely on the water."""
    path = asset(rel)
    if not os.path.exists(path):
        return None
    try:
        import numpy as np
        from PIL import Image as PILImage
        from kivy.graphics.texture import Texture
        arr = np.array(PILImage.open(path).convert("RGBA"))
        near_white = arr[:, :, :3].min(axis=2) > 235
        arr[near_white, 3] = 0
        ys, xs = np.where(arr[:, :, 3] > 0)
        if len(xs):
            arr = arr[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        out = PILImage.fromarray(arr)
        tex = Texture.create(size=out.size, colorfmt="rgba")
        tex.blit_buffer(out.tobytes(), colorfmt="rgba", bufferfmt="ubyte")
        tex.flip_vertical()
        return tex
    except Exception:
        return None


def _load_inverted(name):
    """Load an icon with its RGB inverted (black line-art -> white) so it's
    visible against the dark water. Alpha is preserved."""
    path = asset(name)
    if not os.path.exists(path):
        return None
    try:
        from PIL import Image as PILImage, ImageOps
        from kivy.graphics.texture import Texture
        im = PILImage.open(path).convert("RGBA")
        r, g, b, a = im.split()
        inv = ImageOps.invert(PILImage.merge("RGB", (r, g, b)))
        r2, g2, b2 = inv.split()
        out = PILImage.merge("RGBA", (r2, g2, b2, a))
        tex = Texture.create(size=out.size, colorfmt="rgba")
        tex.blit_buffer(out.tobytes(), colorfmt="rgba", bufferfmt="ubyte")
        tex.flip_vertical()
        return tex
    except Exception:
        return _load(name)


#: How much of egg.png's height is egg; the hatching frames are cropped to it.
EGG_SHARE = 87 / 92


class TankView(Widget):
    def __init__(self, simulation=None, on_drop_food=None, **kwargs):
        super().__init__(**kwargs)
        self.sim = simulation
        self.on_drop_food = on_drop_food
        self._tex = {
            "right": [_load("right1.png"), _load("right2.png")],
            "left": [_load("left1.png"), _load("left2.png")],
            "sleep": [_load("sleep1.png"), _load("sleep2.png")],
            "sushi": _load("sushi.png"),
            "cheese": _load("cheese.png"),
            "food": _load("food.png"),
            "poop": _load("poop1.png"),
            # Mental-state icons are black line-art; invert to white so they
            # read against the dark water.
            "sick": _load_inverted("sick.png"),
            "startled": _load_inverted("startled.png"),
            "curious": _load_inverted("curious.png"),
            "ink": _load("inkcloud.png"),
            "egg": _load("egg.png"),
        }
        self._egg_frames = [f for f in
                            (_load_egg_frame(f"egg/anim0{i}.jpg") for i in range(1, 7))
                            if f is not None] or [_load("egg.png")]
        self._zzz_tex = self._text_texture("Zzz")
        self._name_texs = {}
        self._fight_animation = CoreImage(asset('fight_cloud.gif'), anim_delay=.04)
        self._stone_tex = {}        # headstone picture -> texture (None: could not load)
        self.bind(pos=lambda *a: self.redraw(), size=lambda *a: self.redraw())

    def _name_texture(self, name):
        tex = self._name_texs.get(name)
        if tex is None:
            tex = self._text_texture(name)
            self._name_texs[name] = tex
        return tex

    @staticmethod
    def _text_texture(text):
        """Render bold white text to a texture (used for the sleeping 'Zzz')."""
        try:
            lbl = CoreLabel(text=text, font_size=48, bold=True, color=(1, 1, 1, 1))
            lbl.refresh()
            return lbl.texture
        except Exception:
            return None

    def set_simulation(self, sim):
        self.sim = sim
        self.redraw()

    @staticmethod
    def _is_curious(squid):
        """Curious mental state: actively investigating, and not asleep."""
        if squid.is_sleeping:
            return False
        s = squid.status.lower()
        if any(k in s for k in ("explor", "curious", "peek", "scout", "seeking",
                                "going for", "eyeing", "investigat", "wander")):
            return True
        return squid.curiosity > 72

    def _map(self, tx, ty):
        """Map tank coords to widget coords (tank y grows downward)."""
        tw, th = self.sim.tank_size
        x = self.x + (tx / tw) * self.width
        y = self.y + (1.0 - ty / th) * self.height
        return x, y

    def _draw_name_chip(self, name, cx, below_y, alpha=1.0):
        """A squid's name on a dark chip, centred under it - resident and
        visitor alike."""
        tag = self._name_texture(name)
        if not tag:
            return
        th = dp(18)
        tw = min(self.width-dp(20), dp(210), th * tag.width / max(1, tag.height))
        left = max(self.x+dp(6), min(cx-tw/2, self.right-tw-dp(6)))
        bottom = max(self.y+dp(8), below_y-th-dp(12))
        Color(.04, .07, .13, .85 * alpha)
        RoundedRectangle(pos=(left-dp(6), bottom-dp(4)),
                         size=(tw+dp(12), th+dp(8)), radius=[dp(7)])
        Color(1, 1, 1, alpha)
        Rectangle(texture=tag, pos=(left, bottom), size=(tw, th))
        Color(1, 1, 1, 1)

    def _draw_headstones(self, sim):
        """A squid is always in front of a headstone, so the tank draws the
        stones itself, before any squid, at the size and place the
        decoration overlay gives them (which keeps an unseen copy to touch)."""
        from .decorations import _aspect, deco_source
        base_h = max(dp(56), self.height * 0.18)
        for stone in sim.decorations:
            if stone.get("category") != "headstone":
                continue
            source = deco_source(stone)
            if source not in self._stone_tex:
                try:
                    self._stone_tex[source] = CoreImage(source).texture
                except Exception:
                    self._stone_tex[source] = None
            tex = self._stone_tex[source]
            if tex is None:
                continue
            height = base_h * stone.get("scale", 1.0)
            width = height * _aspect(stone)
            cx, cy = self._map(stone["x"], stone["y"])
            Color(1, 1, 1, 1)
            Rectangle(texture=tex, pos=(cx - width / 2, cy - height / 2), size=(width, height))

    def _draw_water(self, alpha=1.0):
        # Water: simple vertical gradient via two bands.
        if alpha >= 1.0:
            bands = (((0.05, 0.20, 0.34), 0.0, 1.0), ((0.07, 0.28, 0.45), 0.0, 0.5),
                     ((0.55, 0.47, 0.30), 0.0, 0.06))       # the sandy floor
        else:       # over the tank: side by side, or the lower ones would build up
            bands = (((0.05, 0.20, 0.34), 0.5, 1.0), ((0.07, 0.28, 0.45), 0.06, 0.5),
                     ((0.55, 0.47, 0.30), 0.0, 0.06))
        for colour, low, high in bands:
            Color(*colour, alpha)
            Rectangle(pos=(self.x, self.y + self.height * low),
                      size=(self.width, self.height * (high - low)))

    def _draw_hatching_egg(self, tex, growth=1.0, laid=None):
        """The egg that hatches, in the middle of the tank on a lit backdrop.

        With growth below 1 it is a dead parent's egg on its way there from
        where it was laid: `laid` is that egg's (middle x, middle y, height).
        """
        eh = self.height * 0.42
        cx = self.x + self.width * 0.5
        cy = self.y + self.height * 0.52
        if laid is not None:
            cx = laid[0] + (cx - laid[0]) * growth
            cy = laid[1] + (cy - laid[1]) * growth
            eh = laid[2] + (eh - laid[2]) * growth
        ew = eh * (tex.width / tex.height) if tex.height else eh * 0.75
        Color(0.94, 0.95, 0.90, 0.9 * growth)   # soft lit backdrop for contrast
        Ellipse(pos=(cx - ew * 0.7, cy - eh * 0.62), size=(ew * 1.4, eh * 1.24))
        # The hatching egg's shell is only its lines, lit from behind; the laid
        # one's is solid, and stays so until the backdrop is there.
        shell = self._tex.get("egg")
        if growth < 1.0 and shell:
            Color(1, 1, 1, 1.0 - growth ** 3)
            Rectangle(texture=shell, pos=(cx - ew / 2 / EGG_SHARE, cy - eh / 2 / EGG_SHARE),
                      size=(ew / EGG_SHARE, eh / EGG_SHARE))
        Color(1, 1, 1, 1)
        Rectangle(texture=tex, pos=(cx - ew / 2, cy - eh / 2), size=(ew, eh))

    def _draw_squid(self, squid, squid_w, squid_h, icon_sz):
        """The resident: sprite, tint, name tag and mental-state icon."""
        # Squid sprite (aspect-correct; swim frames swap once per second).
        sx, sy = self._map(squid.x, squid.y)
        frame = int(time.time()) % 2
        if squid.is_sleeping:
            tex = self._tex["sleep"][frame]
        else:
            tex = self._tex[squid.direction][frame]
        sq_pos = (sx - squid_w / 2, sy - squid_h / 2)
        Color(1, 1, 1, 1)
        if tex:
            Rectangle(texture=tex, pos=sq_pos, size=(squid_w, squid_h))
            # Colour tint: overlay a translucent wash of the chosen colour,
            # masked to the squid's shape by re-drawing its own texture
            # (like the desktop's SourceAtop tint). Texture detail shows
            # through the ~47% alpha.
            if getattr(squid, "fighting", False):
                tint, alpha = (1.0, 0.2, 0.2), 0.55   # red while fighting
            else:
                tint, alpha = getattr(squid, "color_tint", None), 0.47
            if tint:
                Color(tint[0], tint[1], tint[2], alpha)
                Rectangle(texture=tex, pos=sq_pos, size=(squid_w, squid_h))
                Color(1, 1, 1, 1)
        else:
            Color(0.9, 0.5, 0.8, 1)
            Rectangle(pos=sq_pos, size=(squid_w, squid_h))

        self._draw_name_chip(squid.name, sx, sy - squid_h / 2)

        # Above the head: while asleep show a "Zzz"; otherwise a mental-state
        # icon mirroring the desktop set — startled "!" (takes priority — a
        # fright is salient), then sick skull, then curious "?".
        icon_pos = (sx - icon_sz / 2, sy + squid_h / 2 - icon_sz * 0.2)
        if squid.is_sleeping and self._zzz_tex:
            zt = self._zzz_tex
            zw = icon_sz * 1.3
            zh = zw * (zt.height / zt.width) if zt.width else zw * 0.6
            Color(1, 1, 1, 1)
            Rectangle(texture=zt, pos=(sx - zw / 2, sy + squid_h / 2 - zh * 0.2),
                      size=(zw, zh))
        else:
            overlay = None
            if getattr(squid, "is_startled", False) and self._tex["startled"]:
                overlay = self._tex["startled"]
            elif squid.is_sick and self._tex["sick"]:
                overlay = self._tex["sick"]
            elif self._is_curious(squid) and self._tex["curious"]:
                overlay = self._tex["curious"]
            if overlay:
                Color(1, 1, 1, 1)
                Rectangle(texture=overlay, pos=icon_pos, size=(icon_sz, icon_sz))


    def redraw(self, *args):
        self.canvas.clear()
        if not self.sim:
            return
        sim = self.sim
        squid = sim.squid
        with self.canvas:
            self._draw_water()

            # Hatching: show the egg animation (one frame/second) on a lit
            # backdrop, and skip drawing the squid until it emerges.
            if getattr(sim, "hatching", False) and self._egg_frames:
                idx = min(len(self._egg_frames) - 1, int(getattr(sim, "hatch_t", 0)))
                self._draw_hatching_egg(self._egg_frames[idx])
                return

            # Sizes are proportional to the tank height (with DPI floors) so the
            # squid and food read at a comfortable size on any screen density.
            # The squid sprite is 253x147, so preserve that aspect (no squish).
            squid_w = max(dp(80), self.height * 0.26) * 0.8   # 20% smaller
            squid_h = squid_w / SQUID_ASPECT
            food_sz = max(dp(22), self.height * 0.06)          # 25% smaller
            poop_sz = max(dp(22), self.height * 0.055)
            icon_sz = squid_h * 0.55

            # Headstones first, so everything that lives is in front of them.
            self._draw_headstones(sim)

            # Poop.
            for p in sim.poop_items:
                px, py = self._map(p["x"], p["y"])
                tex = self._tex["poop"]
                Color(1, 1, 1, 1)
                if tex:
                    Rectangle(texture=tex, pos=(px - poop_sz / 2, py - poop_sz / 2),
                              size=(poop_sz, poop_sz))
                else:
                    Color(0.4, 0.25, 0.1, 1)
                    Rectangle(pos=(px - poop_sz / 3, py - poop_sz / 3),
                              size=(poop_sz * 0.66, poop_sz * 0.66))

            # Food.
            for f in sim.food_items:
                fx, fy = self._map(f["x"], f["y"])
                tex = self._tex.get(f.get("type"), self._tex["sushi"]) or self._tex["food"]
                Color(1, 1, 1, 1)
                if tex:
                    Rectangle(texture=tex, pos=(fx - food_sz / 2, fy - food_sz / 2),
                              size=(food_sz, food_sz))
                else:
                    Color(1.0, 0.6, 0.2, 1)
                    Rectangle(pos=(fx - food_sz / 3, fy - food_sz / 3),
                              size=(food_sz * 0.66, food_sz * 0.66))

            # Visiting squids from nearby players: drawn dimmed with a name tag,
            # behind the resident squid, using the same swim frames - always the
            # other one, so host and guest never swim in step.
            vframe = (int(time.time()) + 1) % 2
            vis_w = squid_w * 0.85
            vis_h = vis_w / SQUID_ASPECT
            for v in getattr(sim, "visitors", []):
                vx, vy = self._map(v["x"], v["y"])
                vtex = self._tex[v.get("dir", "right")][vframe]
                vpos = (vx - vis_w / 2, vy - vis_h / 2)
                Color(1, 1, 1, 0.72)
                if vtex:
                    Rectangle(texture=vtex, pos=vpos, size=(vis_w, vis_h))
                    vtint = (1.0, 0.2, 0.2) if v.get("fighting") else v.get("tint")
                    if vtint:
                        Color(vtint[0], vtint[1], vtint[2], 0.55 if v.get("fighting") else 0.4)
                        Rectangle(texture=vtex, pos=vpos, size=(vis_w, vis_h))
                else:
                    Color(0.7, 0.8, 0.95, 0.7)
                    Rectangle(pos=vpos, size=(vis_w, vis_h))
                self._draw_name_chip(v.get("name", "visitor"), vx, vy - vis_h / 2, alpha=.9)

            # The egg a parent is keeping, on the floor where it was laid.
            # Once the parent has died it grows into the egg that hatches.
            egg = getattr(getattr(squid, 'lifecycle', None), 'egg', None)
            growth = sim.egg_growth() if egg and hasattr(sim, 'egg_growth') else 0.0
            if egg and self._tex.get("egg") and not (growth and self._egg_frames):
                ex, ey = self._map(egg.get("x", 0.), egg.get("y", 0.))
                etex = self._tex["egg"]
                eh = squid_h * 0.9
                ew = eh * (etex.width / etex.height) if etex.height else eh * 0.75
                Color(1, 1, 1, 1)
                Rectangle(texture=etex, pos=(ex - ew / 2, ey - eh / 2), size=(ew, eh))

            # A dead squid's body has given way to its headstone; a squid away
            # visiting is not in this tank, and the tank says where it is.
            visiting = sim.visiting() if hasattr(sim, 'visiting') else None
            if visiting is not None:
                note = self._name_texture(sim.visiting_text())
                if note:
                    nh = dp(22)
                    nw = min(self.width - dp(24), nh * note.width / max(1, note.height))
                    Color(.04, .07, .13, .8)
                    RoundedRectangle(pos=(self.center_x - nw / 2 - dp(10), self.center_y - nh / 2 - dp(6)),
                                     size=(nw + dp(20), nh + dp(12)), radius=[dp(9)])
                    Color(1, 1, 1, 1)
                    Rectangle(texture=note, pos=(self.center_x - nw / 2, self.center_y - nh / 2),
                              size=(nw, nh))
            elif not getattr(getattr(squid, 'lifecycle', None), 'is_dead', False):
                self._draw_squid(squid, squid_w, squid_h, icon_sz)

            fight = getattr(sim, 'fight', None)
            if fight and fight.get('phase') == 'fighting':
                visitor = sim._visitor_by_id(fight['visitor_id'])
                if visitor:
                    cx, cy = self._map((squid.x+visitor['x'])/2, (squid.y+visitor['y'])/2)
                    texture = self._fight_animation.texture
                    height = squid_w * 3.35
                    width = height * texture.width / texture.height
                    Color(1, 1, 1, 1)
                    Rectangle(texture=texture, pos=(cx-width/2, cy-height/2), size=(width, height))

            # Ink clouds (drawn over the squid, fading out with age).
            now = sim.squid.brain.sim_time
            for c in sim.ink_clouds:
                ink_sz = squid_w * 1.9 * c.get("size", 1.0)
                age = now - c["t"]
                alpha = max(0.0, 1.0 - age / c.get("ttl", 3.0))
                ix, iy = self._map(c["x"], c["y"])
                if self._tex["ink"]:
                    Color(1, 1, 1, alpha)
                    Rectangle(texture=self._tex["ink"],
                              pos=(ix - ink_sz / 2, iy - ink_sz / 2), size=(ink_sz, ink_sz))
                else:
                    Color(0.05, 0.05, 0.1, alpha * 0.8)
                    Rectangle(pos=(ix - ink_sz / 2, iy - ink_sz / 2), size=(ink_sz, ink_sz))

            # Cleaning sweep: a thick bar travelling right->left over the tank.
            sweep_x = getattr(sim, "sweep_x", None)
            if sweep_x is not None:
                lx, _ = self._map(sweep_x, 0)
                bw = dp(14)
                Color(0.6, 0.9, 1.0, 0.35)
                Rectangle(pos=(lx, self.y), size=(self.width - (lx - self.x), self.height))
                Color(0.75, 0.95, 1.0, 0.9)
                Rectangle(pos=(lx - bw / 2, self.y), size=(bw, self.height))

            # A dead parent's egg grows into the one that hatches, in front of
            # a tank that empties behind it, and ends as the hatching begins.
            if growth and self._egg_frames:
                self._draw_water(growth)
                self._draw_hatching_egg(
                    self._egg_frames[0], growth,
                    (*self._map(egg.get("x", 0.), egg.get("y", 0.)), squid_h * 0.9 * EGG_SHARE))
