"""DosidicusApp - the Kivy application shell.

Portrait, touch-first layout:

    +---------------------------------------+
    | personality  |  age  |  live status   |   header
    +---------------------------------------+
    |                                       |
    |      TANK  view   <-toggle->  BRAIN   |   main viewport
    |                                       |
    +---------------------------------------+
    |  seven live stat bars                 |
    +---------------------------------------+
    | Feed | Clean | Play | Brain/Tank      |   care bar
    +---------------------------------------+

The Brain view is itself a tabbed inspector (Network / Learning / Memory /
Decisions / Personality / Stats / About). The squid sleeps on its own when
tired, so there is no manual sleep button.

The App owns the Simulation, drives it from Kivy's Clock, and autosaves to the
platform's writable user-data directory so a squid's cognitive history persists
between launches.
"""

import os
import random
import time

from kivy.app import App
from kivy.clock import Clock
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.core.window import Window
from kivy.graphics import Color, Rectangle
from kivy.metrics import dp, sp

try:
    from plyer import accelerometer
except Exception:      # plyer missing / unsupported (e.g. bare desktop)
    accelerometer = None

from ..engine import Simulation, Squid, Personality
from .tankview import TankView
from .brain_screen import BrainScreen
from .stats import StatsPanel
from .decorations import DecorationLayer, open_decoration_palette
from .menu import open_menu
from .tutorial import prompt_tutorial

TANK_SIZE = (900, 500)
AUTOSAVE_EVERY = 20.0  # seconds
SHAKE_THRESHOLD = 28.0  # summed accel delta (m/s^2) that counts as a "shake"
SHAKE_COOLDOWN = 3.0    # min seconds between shake reactions


class DosidicusApp(App):
    title = "Dosidicus"

    def build(self):
        Window.clearcolor = (0.04, 0.05, 0.08, 1)
        # Three save slots, each a tank with its own squid, kept as the
        # desktop keeps them: saves/{uuid}.zip and saves/slots.json
        # (src/save_slots.py). The one save a phone had before is moved in.
        from src.save_slots import SaveSlots
        self.slots = SaveSlots(os.path.join(self.user_data_dir, "saves"))
        self._adopt_single_save()
        self.slots.choose_startup_slot()
        self.sim = self._load_or_new()
        self._since_save = 0.0
        self._banner_until = 0.0
        self._ach_queue = []                       # pending achievement toasts
        self.sim.achievements.on_unlock = self._on_achievement
        # A mating, a death or a new life is saved the moment it happens.
        self.sim.on_save = self._save
        self._generation = self.sim.generation

        root = BoxLayout(orientation="vertical", spacing=2, padding=2)

        # --- Header: hamburger menu + status line ---
        topbar = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(52))
        self.menu_btn = Button(size_hint_x=None, width=dp(52), background_normal="",
                               background_color=(0.2, 0.22, 0.3, 1))
        self.menu_btn.bind(on_release=lambda *_: open_menu(self))
        with self.menu_btn.canvas.after:
            Color(0.9, 0.92, 0.96, 1)
            self._burger = [Rectangle(), Rectangle(), Rectangle()]
        self.menu_btn.bind(pos=self._draw_burger, size=self._draw_burger)
        topbar.add_widget(self.menu_btn)
        self.header = Label(
            text=self._header_text(), markup=True, size_hint_x=1,
            halign="center", valign="middle", font_size=sp(16))
        self.header.bind(size=lambda *a: setattr(self.header, "text_size", self.header.size))
        topbar.add_widget(self.header)
        root.add_widget(topbar)

        # --- Main viewport (tank + decorations + brain, one "view" shown) ---
        self.viewport = FloatLayout(size_hint_y=1)
        self.tank = TankView(self.sim, on_drop_food=self._drop_food,
                             size_hint=(1, 1), pos_hint={"x": 0, "y": 0})
        # Decoration layer sits over the tank so decorations can be dragged/pinched.
        self.deco_layer = DecorationLayer(self.sim, size_hint=(1, 1),
                                          pos_hint={"x": 0, "y": 0})
        self.brain = BrainScreen(self.sim,
                                 size_hint=(1, 1), pos_hint={"x": 0, "y": 0})
        # Only the active view is kept in the tree. A hidden-but-present widget
        # would still swallow touches (a disabled Kivy widget consumes touches
        # that land on it), which previously blocked dragging decorations.
        self.showing_brain = False
        self.viewport.add_widget(self.tank)
        self.viewport.add_widget(self.deco_layer)  # decoration overlay on top
        root.add_widget(self.viewport)

        # transient banner (neurogenesis etc.)
        self.banner = Label(text="", markup=True, size_hint_y=None, height=0,
                            halign="center", valign="middle", font_size=sp(15),
                            color=(1, 0.85, 0.1, 1))
        root.add_widget(self.banner)

        # --- Stats ---
        self.stats = StatsPanel(self.sim.squid, size_hint_y=None, height=dp(196))
        root.add_widget(self.stats)

        # --- Care bar ---
        bar = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(72),
                        spacing=dp(3))
        TEAL = (0.15, 0.45, 0.6, 1)
        DARK_GREEN = (0.13, 0.42, 0.18, 1)
        for label, cb, color in [
            ("Feed", self._feed, TEAL),
            ("Clean", self._clean, TEAL),
            ("Decorations", self._decorations, DARK_GREEN),
        ]:
            b = Button(text=label, font_size=sp(17), bold=True,
                       background_normal="", background_color=color)
            b.bind(on_release=cb)
            bar.add_widget(b)
        self.toggle_btn = Button(text="Brain", font_size=sp(17), bold=True,
                                 background_normal="", background_color=(0.5, 0.28, 0.72, 1))
        self.toggle_btn.bind(on_release=self._toggle_view)
        bar.add_widget(self.toggle_btn)
        root.add_widget(bar)

        Clock.schedule_interval(self.tick, 1.0 / 30.0)
        self._setup_shake()

        # First launch (no save): begin as an egg and offer the tutorial once
        # it hatches (handled in tick()).
        self._pending_tutorial = False
        self._was_hatching = False
        if getattr(self, "_is_first_launch", False):
            self.sim.start_hatching()
            self._pending_tutorial = True
            self._was_hatching = True

        # The Android presplash (assets/presplash.png) is the startup splash;
        # we don't stack a second in-app splash on top of it. The container
        # FloatLayout stays so overlays have somewhere to live.
        container = FloatLayout()
        container.add_widget(root)
        self._container = container
        self.deco_layer.on_headstone = self._read_headstone
        # Multiplayer left on last time is on again: friends stay linked
        # from one day to the next (ui/tank_network.py).
        self.tank_link = None
        from . import tank_network
        if tank_network.was_left_on(self):
            Clock.schedule_once(lambda dt: tank_network.start(self), 1.0)
        return container

    # ---------------------------------------------------------- persistence
    @property
    def save_path(self):
        """Where the squid being played is saved: saves/{its uuid}.zip."""
        name = str(self.sim.squid.uuid).replace('-', '_') + '.zip'
        return os.path.join(self.slots.directory, name)

    def _adopt_single_save(self):
        """Before slots a phone had one save, squid_save.zip. It becomes a
        slot's squid, named after it like every other save."""
        old = os.path.join(self.user_data_dir, "squid_save.zip")
        if not os.path.exists(old):
            return
        from src.save_slots import squid_of
        try:
            squid = squid_of(old)
            if squid:
                os.makedirs(self.slots.directory, exist_ok=True)
                target = os.path.join(self.slots.directory, squid.replace('-', '_') + '.zip')
                if not os.path.exists(target):
                    os.replace(old, target)
                    self.slots.refresh()
        except OSError as e:
            print(f"[Dosidicus] Could not move the old save into a slot ({e}).")

    def _load_or_new(self):
        legacy_path = os.path.join(self.user_data_dir, 'squid_save.json')
        single = os.path.join(self.user_data_dir, 'squid_save.zip')
        for candidate in (self.slots.path_for(), single, legacy_path):
            if not candidate or not os.path.exists(candidate):
                continue
            if candidate != self.slots.path_for() and any(
                    not entry['empty'] for entry in self.slots.describe()):
                continue            # an older single save never stands in for an empty slot
            try:
                sim = Simulation.load(candidate)
                sim.tank_size = TANK_SIZE
                sim.squid.tank_size = TANK_SIZE
                self._is_first_launch = False
                return sim
            except Exception as e:
                print(f"[Dosidicus] Failed to load save ({e}); trying available backups.")
        self._is_first_launch = True  # no save yet -> offer the tutorial
        return Simulation(tank_size=TANK_SIZE, squid=Squid(tank_size=TANK_SIZE))

    def _save(self):
        try:
            from src.save_slots import normal
            squid = normal(self.sim.squid.uuid)
            active = self.slots.active
            held = self.slots.squid_in(active)
            # The squid in this tank was replaced - it died and an heir
            # hatched, or New game, or an import: the one before it is gone,
            # as it always was when a phone had a single save. A squid that
            # has a slot of its own is never the one replaced.
            if held and held != squid and self.slots.slot_of(squid) is None:
                self.slots.delete(active)
            os.makedirs(self.slots.directory, exist_ok=True)
            self.sim.save(self.save_path)
            self.slots.record_save(squid)
        except Exception as e:
            print(f"[Dosidicus] Save failed: {e}")

    def open_slot(self, slot):
        """Leave this tank for another slot's. The squid here is saved
        first and keeps its save; a slot with a squid in it is loaded, an
        empty one begins a new game."""
        slot = int(slot)
        if slot == self.slots.active:
            return False
        self._save()
        self.slots.set_active(slot)
        path = self.slots.path_for(slot)
        if path:
            try:
                sim = Simulation.load(path)
            except Exception as e:
                print(f"[Dosidicus] Could not open slot {slot} ({e}).")
                self.slots.record_save(self.sim.squid.uuid)     # stay where we were
                return False
            self.set_simulation(sim)
        else:
            self.new_game()
        return True

    def save_now(self):
        self._save()

    def _draw_burger(self, *a):
        b = self.menu_btn
        bw, bh, gap = dp(24), dp(3), dp(7)
        for i, rect in enumerate(self._burger):
            rect.size = (bw, bh)
            rect.pos = (b.center_x - bw / 2, b.center_y + gap - i * gap - bh / 2)

    # ------------------------------------------------------- swap the squid
    def set_simulation(self, sim):
        """Point every view at a new Simulation (import / new game)."""
        self.sim = sim
        sim.tank_size = TANK_SIZE
        sim.squid.tank_size = TANK_SIZE
        sim.achievements.on_unlock = self._on_achievement
        sim.on_save = self._save
        self._generation = sim.generation
        link = getattr(self, 'tank_link', None)
        if link is not None and link.sim is not sim:
            link.use_simulation(sim)        # another game: the link carries on
        self.tank.set_simulation(sim)
        self.deco_layer.set_simulation(sim)
        self.brain.set_simulation(sim)
        self.stats.set_squid(sim.squid)
        if self.showing_brain:
            self._toggle_view()  # drop back to the tank to see the new squid
        self.tank.redraw()

    def new_game(self):
        self.set_simulation(Simulation(tank_size=TANK_SIZE, squid=Squid(tank_size=TANK_SIZE)))
        self.sim.start_hatching()            # a new game begins as an egg
        self._pending_tutorial = True         # offer the tutorial once it hatches
        self._was_hatching = True
        self.save_now()

    # --------------------------------------------------------------- header
    def _header_text(self):
        s = self.sim.squid
        age = int(s.age_seconds)
        if age < 3600:
            age_str = f"{age // 60}m {age % 60}s"
        else:
            age_str = f"{age // 3600}h {(age % 3600) // 60}m"
        neurons = len(s.brain.neuron_names)
        status = self.sim.last_status
        if status == "Aggression! FIGHTING!":
            status_markup = f"[b][color=ff2222]{status}[/color][/b]"
        else:
            status_markup = f"[i]{status}[/i]"
        return (f"[b]{s.personality.value.capitalize()}[/b] squid   "
                f"age [b]{age_str}[/b]   [color=aaddff]{neurons} neurons[/color]\n"
                f"{status_markup}")

    # ----------------------------------------------------------- care hooks
    def _drop_food(self, x=None, y=None):
        self.sim.drop_food(x, y, food_type="sushi")

    def _feed(self, *a):
        """Drop a random food type (sushi or cheese), like the desktop."""
        food_type = random.choice(("sushi", "cheese"))
        item = self.sim.drop_food(food_type=food_type)
        if item is None:
            self._flash("[color=ffcc66]Tank's full — let the squid eat first.[/color]")
        else:
            self._flash(f"[color=88ff88]Dropped {food_type}![/color]")

    def _clean(self, *a):
        self.sim.clean_tank()

    def _decorations(self, *a):
        # Adding decorations only makes sense over the tank; switch to it first.
        if self.showing_brain:
            self._toggle_view()
        open_decoration_palette(self._add_decoration)

    def _add_decoration(self, deco_type, category):
        tw, th = self.sim.tank_size
        deco = self.sim.add_decoration(deco_type, category, x=tw * 0.5, y=th * 0.55)
        self.deco_layer.add(deco)
        self._flash("[color=88ff88]Added — drag to move, pinch to resize, "
                    "double-tap to remove.[/color]", seconds=3.5)

    # -------------------------------------------------------------- shake
    def _setup_shake(self):
        """Enable the accelerometer (if present) and poll it for shakes."""
        self._last_accel = None
        self._shake_until = 0.0
        if accelerometer is None:
            return
        try:
            accelerometer.enable()
        except Exception as e:
            print(f"[Dosidicus] accelerometer unavailable: {e}")
            return
        Clock.schedule_interval(self._poll_shake, 0.1)

    def _poll_shake(self, dt):
        try:
            val = accelerometer.acceleration
        except Exception:
            return
        if not val or val[0] is None:
            return
        if self._last_accel is not None:
            delta = sum(abs(a - b) for a, b in zip(val, self._last_accel))
            if delta > SHAKE_THRESHOLD and time.time() >= self._shake_until:
                self._shake_until = time.time() + SHAKE_COOLDOWN
                self.sim.on_shake()
                self._flash("[color=ff6666]Whoa! The shaking scared your squid![/color]",
                            seconds=3.0)
        self._last_accel = val

    def _on_achievement(self, ach):
        """Queue an unlock toast (shown one at a time by tick())."""
        self._ach_queue.append(ach)

    def _read_headstone(self, stone):
        """A tap on a headstone reads its epitaph: name, age, fights."""
        from src.lifecycle import epitaph
        self._flash("[color=dddddd]" + "   ".join(epitaph(stone)) + "[/color]", seconds=4.0)

    def _toggle_view(self, *a):
        self.showing_brain = not self.showing_brain
        self.viewport.clear_widgets()
        if self.showing_brain:
            self.viewport.add_widget(self.brain)
            self.sim.achievements.on_brain_opened()   # "Brain Surgeon"
            self.toggle_btn.text = "Tank"
        else:
            self.viewport.add_widget(self.tank)
            self.viewport.add_widget(self.deco_layer)
            self.deco_layer.rebuild()
            self.toggle_btn.text = "Brain"

    def _flash(self, msg, seconds=2.5):
        self.banner.text = msg
        self.banner.height = 24
        self._banner_until = time.time() + seconds

    # ------------------------------------------------------------- main loop
    def tick(self, dt):
        if getattr(self, 'editing_brain', False):
            return
        dt = min(dt, 0.1)  # clamp after backgrounding so needs don't jump
        status = self.sim.update(dt)

        # A death is followed by a new life in this tank: every view follows
        # the hatchling. No game over, and no tutorial - it is not a new game.
        if self.sim.generation != self._generation:
            self.set_simulation(self.sim)
            self._was_hatching = True
        if self.sim.lifecycle_events:
            self._flash("[color=b39ddb]" + "  ".join(self.sim.lifecycle_events) + "[/color]",
                        seconds=4.0)
            self.sim.lifecycle_events.clear()
        # Other tanks: a visitor arriving, this squid going out or coming home.
        if getattr(self, 'tank_link', None) is not None:
            from . import tank_network
            news = [text for text in tank_network.new_events(self)
                    if not text.startswith('On the network')]
            if news:
                self._flash("[color=8fd3ff]" + "  ".join(news) + "[/color]", seconds=4.0)

        # Egg just hatched: celebrate and (first time) offer the tutorial.
        if self._was_hatching and not self.sim.hatching:
            self._was_hatching = False
            self._flash("[color=b39ddb]Your squid has hatched![/color]", seconds=3.0)
            if self._pending_tutorial:
                self._pending_tutorial = False
                Clock.schedule_once(lambda dt: prompt_tutorial(self), 0.4)

        if self.sim.newborn_neuron:
            kind = self.sim.newborn_neuron.rsplit("_", 1)[0]
            self._flash(f"[b]Neurogenesis![/b] grew a '{kind}' neuron")

        # Sleep consolidation just ran: let the caretaker know memories are being
        # cemented while the squid sleeps.
        cons = self.sim.sleep_consolidation
        if cons and (cons.get("strengthened") or cons.get("promoted")):
            self._flash(
                f"[color=b39ddb]Sleeping — consolidated {cons.get('strengthened', 0)} "
                f"connections, {cons.get('promoted', 0)} memories[/color]", seconds=3.0)

        # A visiting squid did something (stole food, made an ink cloud, left).
        if self.sim.visitor_event:
            ev = self.sim.visitor_event
            if ev == "Aggression! FIGHTING!":
                self._flash(f"[b][color=ff2222]{ev}[/color][/b]", seconds=3.0)
            else:
                self._flash(f"[color=b39ddb]{ev}[/color]", seconds=3.0)

        # Redraw only the visible view for efficiency.
        if self.showing_brain:
            self.brain.refresh()
        else:
            self.tank.redraw()
            self.deco_layer.sync_physics()  # move carried/thrown rocks
            self.deco_layer.opacity = self.sim.decorations_seen()
        self.stats.redraw()
        self.header.text = self._header_text()

        if time.time() > self._banner_until and self.banner.height:
            self.banner.text = ""
            self.banner.height = 0

        # Show queued achievement unlocks one at a time when the banner is free.
        if self._ach_queue and time.time() > self._banner_until:
            ach = self._ach_queue.pop(0)
            self._flash(f"[b][color=ffd700]Achievement unlocked![/color][/b]  "
                        f"[b]{ach.name}[/b]  [color=aaddff]+{ach.points}[/color]",
                        seconds=3.5)

        self._since_save += dt
        if self._since_save >= AUTOSAVE_EVERY:
            self._since_save = 0.0
            self._save()

    # ------------------------------------------------------- lifecycle hooks
    def on_pause(self):
        self._save()
        return True  # keep state so we resume the same squid

    def on_resume(self):
        # Android may have closed the socket while the app was away.
        link = getattr(self, 'tank_link', None)
        if link is not None and link.running:
            try:
                link.node.watchdog_check()
                link.say_hello()
            except Exception as e:
                print(f"[Dosidicus] could not wake the network: {e}")

    def on_stop(self):
        self._save()
        if getattr(self, 'tank_link', None) is not None:
            from . import tank_network
            tank_network.stop(self, forget=False)      # on again next time
