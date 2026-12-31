"""Simulation - the tick loop that binds squid, brain and world together.

This is the mobile analogue of ``TamagotchiLogic``: it owns the food in the
tank, advances time, runs the brain (propagate -> Hebbian learn ->
neurogenesis), lets the squid decide and move, and handles save/load. It has no
UI dependency, so it can be driven by Kivy's Clock, a test, or a headless loop.
"""

from __future__ import annotations

import json
import math
import os
import random
import time

from .squid import Squid
from .personality import Personality
from .statistics import Statistics
from .achievements import AchievementManager


class Simulation:
    def __init__(self, tank_size=(900, 500), squid: Squid = None):
        self.tank_size = tank_size
        self.squid = squid or Squid(tank_size=tank_size)
        self.squid.tank_size = tank_size
        self.food_items = []          # list of {"x","y","type"}
        self.poop_items = []          # list of {"x","y"}
        # Decorations placed by the caretaker. Each: {id, type (asset file),
        # category (plant/rock/...), x, y (centre, tank coords), scale}.
        self.decorations = []
        self._food_id = 0
        self._decoration_id = 0
        self._poop_timer = 0.0
        self._decision_timer = 0.0
        self._decision_interval = 1.0  # squid re-decides roughly once a second
        self.last_status = self.squid.status
        self.newborn_neuron = None     # set for one tick when neurogenesis fires
        self._prev_can_see_food = False
        self._rock_throws = {}
        self._rock_cooldowns = {}
        self._felt_rock_hits = set()
        self._rock_velocities = {}     # deco_id -> [vx, vy] for thrown rocks
        self.sweep_x = None            # x of the cleaning sweep bar (None = idle)
        self.stats = Statistics()
        self._prev_pos = (self.squid.x, self.squid.y)
        self._was_sick = self.squid.is_sick
        self._near_plants = set()
        self.ink_clouds = []           # [{x, y, t (sim_time), ttl}]
        self._startle_cooldown = 0.0
        # Sleep consolidation: replay + memory promotion fire when the squid
        # falls asleep. Set for one tick after a consolidation so the UI can flash.
        self._was_sleeping = self.squid.is_sleeping
        self.sleep_consolidation = None
        # Reproduction, the egg and death (src/lifecycle.py), with desktop's
        # [Lifecycle] defaults. A death is followed by a new life in this tank.
        from src.lifecycle import DEFAULT_CONFIG
        self.lifecycle_config = dict(DEFAULT_CONFIG)
        self._death_t = 0.0            # seconds since the squid died
        self.generation = 0            # bumped each time a new life begins here
        self.lifecycle_events = []     # news for the player: a mating, a death, a hatch
        self.on_save = None            # the app's save, for events that must persist now
        # Achievements (mobile port of the desktop plugin). The app wires an
        # on_unlock callback for the toast; events fire from update()/care API.
        self.achievements = AchievementManager()
        self._ach_eval_timer = 0.0
        # Visiting squids received from nearby players (local peer-to-peer). Each
        # is a transient guest that wanders the tank and then leaves; not saved.
        self.visitors = []
        self._visitor_minds = {}  # local preview brains only
        self.peer_visits = []
        #: This tank's place on the network, while multiplayer is on
        #: (engine/tank_link.py). Not saved: a link is made, never loaded.
        self.tank_link = None
        # Headstones the squid has pushed and that are still sliding
        # (id -> where to), and its rest between pushes.
        self._stone_slides = {}
        self._push_rest = 0.0
        self._push_look = 0.0
        from types import SimpleNamespace
        self.brain_window = SimpleNamespace(brain_widget=self.squid.brain)
        self.squid.statistics = self.stats
        self._visitor_id = 0
        self._watching = None      # the visitor whose arrival holds the gaze
        self.visitor_event = None   # set for one tick when a visitor does something
        # Territorial fight between the resident and a visitor (transient).
        self.fight = None
        self._fight_cooldown = 0.0
        self.contested = None          # {'id', 'until'}: a rock fought over, flashing
        # Egg hatching: a new game begins as an egg that plays its frames
        # (1/second) before the squid emerges.
        self.hatching = False
        self.hatch_t = 0.0
        self.hatch_frames = 6          # anim01..anim06, one per second

    # ------------------------------------------------------------- world API
    #: How far a squid perceives food.
    PERCEPTION_RADIUS = 260

    def food_visible(self):
        """Squid can see food within a perception radius."""
        return any(
            math.hypot(self.squid.x - f["x"], self.squid.y - f["y"]) <= self.PERCEPTION_RADIUS
            for f in self.food_items
        )

    def _squid_proximity(self, x, y, others):
        """How near the nearest of `others` is, 0-100, as on desktop."""
        from src.vision_cone import proximity
        w, h = self.tank_size
        inside = [(ox, oy) for ox, oy in others if 0 <= ox <= w and 0 <= oy <= h]
        if not inside:
            return 0.
        return proximity(min(math.hypot(ox - x, oy - y) for ox, oy in inside))

    def _sees_squid_at(self, x, y, facing, other_x, other_y):
        """Another squid, seen as the desktop squid sees one: by the view cone
        (src/vision_cone.py) pointed the way this squid faces, in the tank."""
        from src.vision_cone import FACING_ANGLES, VIEW_CONE_ANGLE, in_view_cone
        w, h = self.tank_size
        return (0 <= other_x <= w and 0 <= other_y <= h
                and in_view_cone(x, y, FACING_ANGLES.get(facing, 0.0), VIEW_CONE_ANGLE,
                                 math.hypot(w, h), other_x, other_y))

    def _notice_newcomers(self, squid):
        """A visitor coming into the tank catches the resident's eye, as on desktop.

        The resident turns to it as it enters and watches it while the gaze
        holds (Squid.notice); whether it is then seen is the view cone's call.
        """
        w, h = self.tank_size
        for v in self.visitors:
            if not v.get('noticed') and 0 <= v['x'] <= w and 0 <= v['y'] <= h:
                v['noticed'] = True
                if squid.notice(v['x']):
                    self._watching = v['id']
        if not squid.noticing:
            return
        watched = next((v for v in self.visitors if v['id'] == self._watching), None)
        if watched is None:
            squid.stop_noticing()     # it has gone; nothing to look at
        else:
            squid.look_towards(watched['x'])

    MAX_FOOD = 5  # never let the tank get more crowded than this

    def drop_food(self, x=None, y=None, food_type="sushi"):
        if len(self.food_items) >= self.MAX_FOOD:
            return None  # tank is full — ignore extra food
        w, h = self.tank_size
        self._food_id += 1
        item = {
            "x": x if x is not None else random.uniform(40, w - 40),
            "y": y if y is not None else 40,
            "type": food_type,
            "id": self._food_id,
        }
        self.food_items.append(item)
        return item

    # ------------------------------------------------------- decorations API
    def add_decoration(self, type, category, x, y, scale=1.0):
        """Place a decoration; a new object in the tank is a novel stimulus."""
        self._decoration_id += 1
        deco = {"id": self._decoration_id, "type": type, "category": category,
                "x": float(x), "y": float(y), "scale": float(scale)}
        self.decorations.append(deco)
        self.squid.brain.register_novelty(2.5)
        self.squid.curiosity = min(100.0, self.squid.curiosity + 5.0)
        self.squid.remember("decoration", category, f"New {category} appeared",
                            {"curiosity": 5}, importance=1.5)
        self.achievements.on_decoration_added()
        return deco

    def update_decoration(self, deco_id, x=None, y=None, scale=None):
        for d in self.decorations:
            if d["id"] == deco_id:
                if x is not None:
                    d["x"] = float(x)
                if y is not None:
                    d["y"] = float(y)
                if scale is not None and d.get("category") != "headstone":
                    d["scale"] = float(scale)      # a headstone keeps its size
                return d
        return None

    def remove_decoration(self, deco_id):
        """Take a decoration out of the tank. A headstone stays: it can be
        moved, but never resized or removed."""
        self.decorations = [d for d in self.decorations
                            if d["id"] != deco_id or d.get("category") == "headstone"]

    # --------------------------------------------------------- rock play
    def _rock_decorations(self):
        return [d for d in self.decorations if d.get("category") == "rock"]

    def visiting(self):
        """The visit this squid is away on, if it is away - or None."""
        return next((v for v in self.peer_visits if v.away), None)

    def visiting_text(self):
        """What the home tank says while its squid is away."""
        away = self.visiting()
        resident = getattr(getattr(getattr(away, 'mind', None), 'perception', None),
                           'resident', None) if away else None
        host = f"{resident.name}'s tank" if resident is not None else 'another tank'
        return f"{self.squid.name} is visiting {host}"

    def _grudge(self, v):
        """How badly the resident remembers visitor `v`, 0-100, from its own memory."""
        from src.throwing import recalled_bad
        return recalled_bad(self.squid.memory, v.get('uuid', ''))

    def _squid_to_play_at(self, x, y, facing, others):
        """Where a squid at play goes: a squid in its view cone - one it
        remembers badly before any it does not, else the nearest - if that is
        nearer than any rock it could pick up, as on desktop
        (brain_neuron_outputs._go_at_squid_in_view). None means rocks.

        `others` are (x, y) or (x, y, recalled_bad)."""
        from src.throwing import choose_target
        seen = [(i, o[0], o[1], o[2] if len(o) > 2 else 0.) for i, o in enumerate(others)
                if self._sees_squid_at(x, y, facing, o[0], o[1])]
        chosen = choose_target((x, y), seen)
        if chosen is None:
            return None
        target = (chosen[1], chosen[2])
        rocks = [r for r in self._rock_decorations() if r["id"] not in self._rock_velocities
                 and self._rock_cooldowns.get(r['id'], 0.) <= self.squid.brain.sim_time]
        if rocks and min(math.hypot(r["x"] - x, r["y"] - y) for r in rocks) < \
                math.hypot(target[0] - x, target[1] - y):
            return None
        return target

    def _deco_by_id(self, deco_id):
        return next((d for d in self.decorations if d["id"] == deco_id), None)

    def _update_rock_play(self, dt):
        """The squid can approach a rock, pick it up, carry it, then throw it.

        Ported from the desktop rock interaction: pick up within ~45px when not
        sleeping, carry for a few seconds, then fling it — a rewarding form of
        play (extra reward for GREEDY squids)."""
        squid = self.squid
        now = squid.brain.sim_time

        self._fly_rocks(dt)

        if squid.is_sleeping:
            return

        # Carrying: the rock rides just above the squid until it's thrown.
        if squid.carrying_rock:
            rock = self._deco_by_id(squid.carried_rock_id)
            if rock is None:
                squid.carrying_rock = False
                squid.carried_rock_id = None
                return
            rock["x"] = squid.x
            rock["y"] = squid.y - 26
            if now >= squid._carry_until:
                from src.throwing import throw_or_drop
                if throw_or_drop(squid.brain.state):
                    thrown = self._throw_rock(rock, squid)
                    if thrown and thrown.get('closing_in'):
                        squid.move_towards(*thrown['target_at'])
                        squid._carry_until = now + 1.0
                        self.last_status = f"closing in on {thrown['aimed_at']}"
                        return
                else:
                    rock['y'] = min(self.tank_size[1] - 40, squid.y + 26)
                    self._rock_cooldowns[rock['id']] = now + 10.
                    self.last_status = 'dropped a rock'
                squid.carrying_rock = False
                squid.carried_rock_id = None
            return

        # Not carrying: if the squid wants to play and a settled rock is around,
        # go for it (ignore rocks still in flight so it doesn't re-grab its throw).
        carried = self._visitor_carried_rocks()
        rocks = [r for r in self._rock_decorations()
                 if r["id"] not in self._rock_velocities and r["id"] not in carried
                 and self._rock_cooldowns.get(r['id'], 0.) <= now]
        if not (squid.wants_to_play and rocks) or squid.play_at is not None:
            return
        target = min(rocks, key=lambda r: squid._dist(r["x"], r["y"]))
        dist = squid._dist(target["x"], target["y"])
        if dist < 45:
            squid.carrying_rock = True
            squid.carried_rock_id = target["id"]
            squid._carry_until = now + random.uniform(3.0, 7.0)
            self.achievements.on_rock_pickup()
            self.last_status = "picked up a rock!"
        elif dist < 320:
            squid.move_towards(target["x"], target["y"])
            self.last_status = "going for a rock"

    def _throw_rock(self, rock, owner, visitor=None, cause=None):
        """One neural actuation, using the same planner and units as desktop."""
        import uuid
        from src.throwing import out_of_reach, plan_throw, practice_of, describe
        from src.vision_cone import FACING_ANGLES
        x, y = (visitor['x'], visitor['y']) if visitor else (owner.x, owner.y)
        direction = visitor['dir'] if visitor else owner.direction
        # How badly the thrower remembers each: the resident from its own
        # memory; a local preview visitor has none of the resident's.
        others = [(v['name'], v['x'], v['y'], self._grudge(v) if visitor is None else 0.)
                  for v in self.visitors if v is not visitor and not v['leaving']]
        if visitor is not None:
            others.append((self.squid.name, self.squid.x, self.squid.y, 0.))
        targets = [t for t in others if self._sees_squid_at(x, y, direction, t[1], t[2])]
        state = owner.brain.state if cause is None else {'act_play': cause[1]}
        plan = plan_throw(state, (x, y), FACING_ANGLES.get(direction, 0.), targets,
                          slowest=6., fastest=20., gravity=.3, drag=.02,
                          bounds=(0., float(self.tank_size[0]), 0., float(self.tank_size[1] - 40)),
                          practice=practice_of(self.stats if visitor is None else None))
        if cause is None and out_of_reach(plan):
            # Beyond this throw: keep the rock and close in (as desktop's
            # interactions.close_in); the caller steers and looks again.
            return {'closing_in': True, 'target_at': plan['target_at'],
                    'aimed_at': plan['aimed_at']}
        if cause:
            plan['driven_by'] = cause[0]
        plan.update(throw_id=uuid.uuid4().hex, hit=None,
                    owner=visitor['id'] if visitor else None,
                    source_uuid=owner.uuid, source_name=visitor['name'] if visitor else owner.name)
        self._rock_throws[rock['id']] = plan
        self._rock_velocities[rock['id']] = [plan['vx'], plan['vy']]
        rock['x'], rock['y'] = x, min(self.tank_size[1] - 40, y)
        owner.satisfaction = min(100., owner.satisfaction + 18.)
        owner.happiness = min(100., owner.happiness + 15.)
        owner.brain.learn_from_playing()
        owner.remember('play', 'rock_throw', describe(plan),
                       {'throw': dict(plan)}, importance=2.,
                       related=[plan['driven_by']])
        if visitor is None:
            self.stats.on_rock_thrown()
            self.achievements.on_rock_throw()
        self.last_status = describe(plan)
        return plan

    def _fly_rocks(self, dt):
        from src.throwing import flight_step, swept_hit
        bounds = (0., float(self.tank_size[0]), 0., float(self.tank_size[1] - 40))
        # Subdivide slow frames; the cognitive cadence remains 1 Hz.
        steps = max(1, math.ceil(dt / .05))
        delta = dt / .05 / steps
        for rid, velocity in list(self._rock_velocities.items()):
            rock = self._deco_by_id(rid)
            plan = self._rock_throws.get(rid)
            if rock is None:
                self._rock_velocities.pop(rid, None)
                self._rock_throws.pop(rid, None)
                continue
            for _ in range(steps):
                start = (rock['x'], rock['y'])
                end, velocity, landed = flight_step(start, velocity, bounds, dt=delta)
                rock['x'], rock['y'] = end
                if plan is not None and plan['hit'] is None:
                    bodies = [(v['id'], v['x'], v['y']) for v in self.visitors
                              if v['id'] != plan['owner']]
                    if plan['owner'] is not None:
                        bodies.append((None, self.squid.x, self.squid.y))
                    contacts = [(t, vid) for vid, x, y in bodies
                                if (t := swept_hit(start, end, (x, y), 45.)) is not None]
                    if contacts:
                        _, vid = min(contacts, key=lambda c: c[0])
                        plan['hit'] = vid if vid is not None else 'resident'
                        self._rock_hit(vid, plan)
                if landed:
                    self._rock_velocities.pop(rid, None)
                    self._rock_throws.pop(rid, None)
                    self._rock_cooldowns[rid] = self.squid.brain.sim_time + 10.
                    break
                self._rock_velocities[rid] = list(velocity)

    def _rock_hit(self, visitor_id, plan):
        """Only physical impact reaches the recipient, never the throw's reasons."""
        key = plan['throw_id']
        if key in self._felt_rock_hits:
            return
        self._felt_rock_hits.add(key)
        visitor = self._visitor_by_id(visitor_id)
        owner = self._visitor_by_id(plan['owner'])
        source_uuid = plan.get('source_uuid') or str(owner.get('uuid', '') if owner else self.squid.uuid)
        fact = {'throw_id': key, 'speed': plan['speed'], 'taken': True,
                'peer_uuid': source_uuid}
        if visitor is not None and visitor.get('remote'):
            visitor['report']('hit', fact)
        else:
            recipient = self._visitor_minds.get(visitor_id) if visitor else self.squid
            if recipient is None:
                return
            if visitor:
                recipient.startle('rock_hit')
            else:
                self.startle('rock_hit')
            recipient.health = max(0., recipient.health - 2.)
            name = plan.get('source_name') or (owner['name'] if owner else self.squid.name)
            recipient.remember('social', 'rock:' + key,
                f"Struck by a rock during an encounter with {name}",
                dict(fact, hits_taken=1, health=-2), importance=3., related=['anxiety', 'is_startled'])
        if owner is not None and owner.get('remote'):
            owner['report']('hit', dict(fact, taken=False,
                peer_uuid=str(visitor.get('uuid', '') if visitor else self.squid.uuid)))
        peer = owner if visitor is None else (visitor if source_uuid == self.squid.uuid else None)
        if peer is not None and peer.get('peer_visit'):
            session = peer['peer_visit'].session
            if session is not None:
                session.note_hit(taken=visitor is None)
        elif visitor is None and plan.get('source_identity'):
            from plugins.multiplayer.encounter import EncounterSession, drive_snapshot
            from plugins.multiplayer.identity import SquidIdentity
            from plugins.multiplayer.peer_ledger import PeerLedger
            identity = SquidIdentity.from_payload(plan['source_identity'])
            if identity is not None:
                session = EncounterSession(identity, drive_snapshot(self.squid))
                session.note_hit(taken=True)
                PeerLedger(self.squid.memory).record(session.close(drives=drive_snapshot(self.squid)))

    def startle_squid(self, source='unknown'):
        self.startle(source)

    def track_rock_thrown(self):
        self.stats.on_rock_thrown()
        self.achievements.on_rock_throw()

    def track_visitor_ink(self):
        self.stats.on_ink_cloud()
        self.achievements.on_ink_cloud()
        self.squid.remember('behaviour', 'ink_cloud', 'Released ink while visiting',
                            importance=1.5, related=['act_ink'])
        for binding in self.squid.brain._bindings:
            if binding.neuron_name == 'act_ink':
                binding.last_activation = self.squid.brain.state.get('act_ink', 0.)
                binding.last_fire_time = self.squid.brain.sim_time

    # --------------------------------------------------------- startle / ink
    def startle(self, source="ambient"):
        """Trigger a fright: flee, spike anxiety, ~25% release an ink cloud."""
        squid = self.squid
        squid.startle(source)
        self.stats.on_startle()
        self.achievements.on_startle()
        self._startle_cooldown = 8.0
        squid.remember("mental_state", "startled", "Startled!",
                       {"anxiety": 30, "happiness": -8}, importance=2.0,
                       related=["anxiety"])

    @property
    def egg_on_screen(self):
        """True while there is an egg to see - laid, growing or hatching.
        Nobody inks then (desktop: TamagotchiLogic.egg_on_screen)."""
        return self.hatching or self.squid.lifecycle.egg is not None

    def _create_ink_cloud(self):
        if self.egg_on_screen:
            return
        squid = self.squid
        # Still growing, it has less ink (src/lifecycle.py, as on desktop).
        from src.lifecycle import size_at_age
        self.ink_clouds.append({"x": squid.x, "y": squid.y,
                                "t": squid.brain.sim_time, "ttl": 3.0,
                                "size": size_at_age(squid.age_seconds, self.lifecycle_config)})
        self.stats.on_ink_cloud()
        self.achievements.on_ink_cloud()
        squid.remember("behaviour", "ink_cloud", "Startled — released an ink cloud!",
                       None, importance=1.5)

    def _update_startle(self, dt):
        squid = self.squid
        now = squid.brain.sim_time
        if self._startle_cooldown > 0:
            self._startle_cooldown -= dt

        # End a flee once its timer runs out.
        if squid.is_startled and now >= squid._startle_until:
            squid.is_startled = False
        # Flight is selected from act_flee, never forced by the startle flag.

        # Ambient chance of a fright, more likely when anxious (desktop rule).
        if self._startle_cooldown <= 0 and not squid.is_sleeping and self.fight is None:
            rate = 0.02                       # per second base chance
            if squid.anxiety > 70:
                rate *= squid.anxiety / 50.0
            if random.random() < rate * dt:
                self.startle("ambient")

    def _update_ink(self, dt):
        now = self.squid.brain.sim_time
        self.ink_clouds = [c for c in self.ink_clouds if now - c["t"] < c["ttl"]]

    def on_shake(self):
        """The player physically shook the device: the squid is badly rattled."""
        squid = self.squid
        if self.game_over or self.hatching:
            return
        squid.anxiety = min(100.0, squid.anxiety + 30.0)
        squid.happiness = max(0.0, squid.happiness - 12.0)
        squid.satisfaction = max(0.0, squid.satisfaction - 8.0)
        squid.brain.register_stress(1.0)
        squid.remember("mental_state", "shaken", "The whole world shook!",
                       {"anxiety": 30, "happiness": -12}, importance=2.0,
                       related=["anxiety"])
        if self.fight is None and not self.game_over:
            self.startle("shake")   # bolt + flee (also spikes anxiety further)

    # --------------------------------------------------------- visitors (P2P)
    VISIT_SECONDS = 150.0    # how long a received guest lingers before leaving
    PREVIEW_SECONDS = 45.0   # a local preview visitor leaves promptly

    def add_visitor(self, snapshot, name="a friend", seconds=None, *, remote=False):
        """Spawn a guest squid from a received snapshot (a squid or sim dict).

        The visitor runs its imported neural network against the host tank's
        sensory inputs. Its learned actions drive its body without modifying
        the resident squid's brain. Returns the visitor dict.
        """
        sq = snapshot.get("squid", snapshot) if isinstance(snapshot, dict) else {}
        tint = sq.get("color_tint")
        if not tint and sq.get("tint_color"):
            tint = [c / 255.0 for c in sq["tint_color"]]
        w, h = self.tank_size
        now = self.squid.brain.sim_time
        from_left = random.random() < 0.5
        self._visitor_id += 1
        v = {
            "id": self._visitor_id,
            "uuid": str(sq.get('uuid', '')),
            "name": str(name)[:24],
            "personality": sq.get("personality", "adventurous"),
            "tint": tuple(tint) if tint else None,
            "x": -40.0 if from_left else w + 40.0,
            "y": random.uniform(h * 0.25, h * 0.6),
            "vx": 60.0 if from_left else -60.0,
            "vy": random.uniform(-20, 20),
            "dir": "right" if from_left else "left",
            "leave_at": now + (seconds if seconds is not None else self.VISIT_SECONDS),
            "leaving": False,
            "stole": 0,
            "inking": False,       # act_ink above threshold last tick
            "wants_rock": random.random() < 0.6,   # half the guests are here to loot a rock
            "carried_rock": None,
            "fighting": False,
        }
        # Visitors keep their own imported neural network. Host world state
        # becomes sensory input; their learned motor neurons choose behaviour.
        v['remote'] = remote
        if not remote:
            self._visitor_minds[v['id']] = Squid.from_dict(sq, self.tank_size) if sq.get('brain') else Squid(Personality.from_value(v['personality']), self.tank_size)
        self.visitors.append(v)
        self.squid.brain.register_novelty(2.0)   # a newcomer is exciting
        self.squid.curiosity = min(100.0, self.squid.curiosity + 6.0)
        self.stats.on_encounter()
        return v

    def _update_visitors(self, dt):
        if not self.visitors:
            return
        now = self.squid.brain.sim_time
        w, h = self.tank_size
        floor, ceil = h - 40, 40
        gone = []
        for v in self.visitors:
            if v.get('remote'):
                continue   # the remote intent owns this body; never run a copy
            if v["fighting"]:
                continue    # a fight (see _update_fight) owns this visitor's motion

            if not v["leaving"] and now >= v["leave_at"]:
                v["leaving"] = True
                v["vx"] = 100.0 if v["x"] > w * 0.5 else -100.0
                if v["carried_rock"] is not None:
                    self.visitor_event = f"{v['name']} is making off with a rock!"
                elif v["stole"]:
                    self.visitor_event = f"{v['name']} is leaving with your food!"

            if v["leaving"]:
                v["x"] += v["vx"] * dt
                v["y"] += v["vy"] * 0.3 * dt
                self._carry_rock(v)
                if v["x"] < -60 or v["x"] > w + 60:
                    # off-screen: any rock it grabbed goes home with it
                    if v["carried_rock"] is not None:
                        self.remove_decoration(v["carried_rock"])
                    gone.append(v)
                v["dir"] = "right" if v["vx"] >= 0 else "left"
                continue

            mind = self._visitor_minds[v['id']]
            mind._last_dt = dt
            mind.x, mind.y = v['x'], v['y']
            mind.update_needs(dt)
            mind.plant_targets = [d for d in self.decorations if d.get('category') == 'plant']
            signals = mind.sync_stats_to_brain(bool(self.food_items))
            # The resident, as percepts - not neurons. The shared engine grows
            # the visitor's social senses from them.
            seen = self._sees_squid_at(v['x'], v['y'], v.get('dir', 'right'),
                                       self.squid.x, self.squid.y)
            mind.brain.perceive('squid_in_view', 100. if seen else 0.)
            mind.brain.perceive('squid_proximity', self._squid_proximity(
                v['x'], v['y'], [(self.squid.x, self.squid.y)]))
            mind.brain.perceive('in_fight', 100. if v['fighting'] else 0.)
            mind.brain.advance(dt, signals, mind.is_sleeping)
            if getattr(mind, '_visit_decision_at', -1) < mind.brain.sim_time:
                mind.decide(mind.brain.state, self.food_items)
                mind._visit_decision_at = mind.brain.sim_time
            action = mind.last_decision.get('chosen', 'idle')
            play_at = (self._squid_to_play_at(v['x'], v['y'], v.get('dir', 'right'),
                                              [(self.squid.x, self.squid.y)])
                       if action == 'playing' else None)
            v['wants_rock'] = action == 'playing' and play_at is None

            # The chosen action drives the visitor's body, not loot priorities.
            # Priority 1: loot a rock (and carry it), if this guest wants one.
            rock = None
            if v["carried_rock"] is None and v["wants_rock"]:
                rock = min((r for r in self._rock_decorations()
                            if r["id"] not in self._rock_velocities
                            and r["id"] not in self._visitor_carried_rocks(exclude=v)),
                           key=lambda r: (r["x"] - v["x"]) ** 2 + (r["y"] - v["y"]) ** 2,
                           default=None)
            if v["carried_rock"] is not None:
                self._carry_rock(v)
                if now >= v.get('carry_until', now):
                    from src.throwing import throw_or_drop
                    held = self._deco_by_id(v['carried_rock'])
                    thrown = (self._throw_rock(held, mind, visitor=v)
                              if held is not None and throw_or_drop(mind.brain.state) else None)
                    if thrown and thrown.get('closing_in'):
                        self._steer(v, *thrown['target_at'], dt)
                        v['carry_until'] = now + 1.0
                    else:
                        v['carried_rock'] = None
            elif rock is not None:
                if self._steer(v, rock["x"], rock["y"], dt) < 44:
                    v["carried_rock"] = rock["id"]
                    v['carry_until'] = now + 3.
                    self.visitor_event = f"{v['name']} grabbed one of your rocks!"
                    self.squid.anxiety = min(100.0, self.squid.anxiety + 4.0)
            else:
                # Priority 2: steal food; else wander.
                target = min(self.food_items,
                             key=lambda f: (f["x"] - v["x"]) ** 2 + (f["y"] - v["y"]) ** 2,
                             default=None) if action == 'eating' else None
                if target is not None:
                    if self._steer(v, target["x"], target["y"], dt) < 42:
                        self.food_items.remove(target)
                        v["stole"] += 1
                        self.visitor_event = f"{v['name']} snatched your {target.get('type', 'food')}!"
                        s = self.squid
                        s.anxiety = min(100.0, s.anxiety + 6.0)
                        s.remember("mental_state", "food_stolen",
                                   f"{v['name']} stole my food!", {"anxiety": 6},
                                   importance=1.5, related=["anxiety"])
                        if random.random() < 0.2:
                            self.startle("visitor")
                elif play_at is not None:
                    self._steer(v, play_at[0], play_at[1], dt)   # at the resident
                elif action == 'approaching_plant' and mind.plant_targets:
                    plant = min(mind.plant_targets, key=lambda p: (p['x']-v['x'])**2 + (p['y']-v['y'])**2)
                    self._steer(v, plant['x'], plant['y'], dt)
                elif action in ('exploring', 'playing', 'fleeing'):
                    self._wander(v, dt)

            self._clamp_visitor(v, w, h, ceil, floor)
            self._carry_rock(v)     # keep a held rock glued to the visitor

            from src.brain_constants import ACTION_THRESHOLDS
            # Inking is the visitor's own network's: every time its act_ink
            # fires - crosses its threshold - it inks; once per firing.
            firing = mind.brain.state.get('act_ink', 0) >= ACTION_THRESHOLDS['act_ink']
            if firing and not v.get("inking") and not self.egg_on_screen:
                self.ink_clouds.append({"x": v["x"], "y": v["y"], "t": now, "ttl": 3.0})
                self.visitor_event = f"{v['name']} puffed an ink cloud!"
                self.squid.curiosity = min(100.0, self.squid.curiosity + 3.0)
            v["inking"] = firing

            v["dir"] = "right" if v["vx"] >= 0 else "left"

        for v in gone:
            self.visitors.remove(v)
            self._visitor_minds.pop(v['id'], None)

    # ---- visitor movement helpers -------------------------------------
    def _steer(self, v, tx, ty, dt):
        """Blend the visitor's velocity toward a target; return the distance."""
        dx, dy = tx - v["x"], ty - v["y"]
        dist = math.hypot(dx, dy) or 1.0
        k = min(1.0, 2.5 * dt)
        v["vx"] += (dx / dist * 95 - v["vx"]) * k
        v["vy"] += (dy / dist * 95 - v["vy"]) * k
        v["x"] += v["vx"] * dt
        v["y"] += v["vy"] * dt
        return dist

    def _wander(self, v, dt):
        v["vx"] += random.uniform(-30, 30) * dt
        v["vy"] += random.uniform(-30, 30) * dt
        v["x"] += v["vx"] * dt
        v["y"] += v["vy"] * dt

    def _clamp_visitor(self, v, w, h, ceil, floor):
        v["vx"] = max(-95, min(95, v["vx"]))
        v["vy"] = max(-55, min(55, v["vy"]))
        if v["x"] < 30:
            v["x"], v["vx"] = 30, abs(v["vx"])
        elif v["x"] > w - 30:
            v["x"], v["vx"] = w - 30, -abs(v["vx"])
        if v["y"] < ceil:
            v["y"], v["vy"] = ceil, abs(v["vy"])
        elif v["y"] > floor:
            v["y"], v["vy"] = floor, -abs(v["vy"])

    def _carry_rock(self, v):
        """Keep a visitor's stolen rock riding just above it."""
        if v["carried_rock"] is None:
            return
        rock = self._deco_by_id(v["carried_rock"])
        if rock is None:
            v["carried_rock"] = None
        else:
            rock["x"], rock["y"] = v["x"], v["y"] - 24

    def _visitor_carried_rocks(self, exclude=None):
        return {v["carried_rock"] for v in self.visitors
                if v is not exclude and v["carried_rock"] is not None}

    def _visitor_by_id(self, vid):
        return next((v for v in self.visitors if v["id"] == vid), None)

    # ------------------------------------------------------------- fighting
    #: Closer than this, two squid are in contact - where a fight can start.
    FIGHT_CONTACT = 130.0

    def _update_fight(self, dt):
        """A scrap between the resident and a visitor, as on desktop.

        Nothing here decides to fight. A fight starts when two squid are in
        contact and one of them is more aggro than placid - its own grown
        aggression neuron (src/fighting.py); the more aggro one starts it.
        The two close in, scuffle under one cloud, and their abilities - body,
        experience, and how hard each network commits - decide who wins.
        Inking is each squid's own network's (act_ink), never this code's.
        """
        from src import fighting
        squid = self.squid
        now = squid.brain.sim_time
        if self._fight_cooldown > 0:
            self._fight_cooldown -= dt

        if self.fight is None:
            if self._fight_cooldown > 0 or squid.is_sleeping or self.game_over:
                return
            mine, my_why = fighting.fight_predisposition(squid.brain.state)
            for v in self.visitors:
                if v["leaving"] or v["fighting"]:
                    continue
                if math.hypot(squid.x - v["x"], squid.y - v["y"]) >= self.FIGHT_CONTACT:
                    continue
                mind = self._visitor_minds.get(v["id"])
                peer = v.get('peer_visit')
                intent = peer.actor.last_intent if peer and peer.actor else None
                theirs, their_why = (fighting.fight_predisposition(mind.brain.state)
                    if mind is not None else (float(intent.aggression), {'aggression': intent.aggression})
                    if intent is not None and intent.is_live(peer.clock()) else (0., {}))
                if max(mine, theirs) < fighting.AGGRESSION_THRESHOLD:
                    continue        # in contact, and nobody is aggro: not a fight
                if mine >= theirs:
                    self._start_fight(v, "resident", my_why)
                else:
                    self._start_fight(v, "visitor", their_why)
                break
            return

        f = self.fight
        v = self._visitor_by_id(f["visitor_id"])
        if v is None:                      # opponent vanished
            self._end_fight(None)
            return

        if f['phase'] == 'squaring':
            # A fight over an object: it flashes before the bodies come
            # together. Both hold still, facing off.
            if now < f['until']:
                return
            f['phase'] = 'approaching'
        if f['phase'] == 'approaching':
            distance = math.hypot(squid.x-v['x'], squid.y-v['y'])
            if distance > 38:
                step = min(distance/2, 100 * dt)
                dx, dy = (v['x']-squid.x)/distance*step, (v['y']-squid.y)/distance*step
                squid.x += dx; squid.y += dy
                v['x'] -= dx; v['y'] -= dy
                return
            f['phase'] = 'fighting'
            f['until'] = now + 3.5

        # Grapple: jitter around the midpoint between the two combatants.
        mx, my = (squid.x + v["x"]) / 2, (squid.y + v["y"]) / 2
        squid.x += (mx - squid.x) * min(1.0, 3 * dt) + random.uniform(-9, 9)
        squid.y += (my - squid.y) * min(1.0, 3 * dt) + random.uniform(-9, 9)
        v["x"] += (mx - v["x"]) * min(1.0, 3 * dt) + random.uniform(-9, 9)
        v["y"] += (my - v["y"]) * min(1.0, 3 * dt) + random.uniform(-9, 9)
        w, h = self.tank_size
        squid.x = max(30, min(w - 30, squid.x))
        squid.y = max(40, min(h - 40, squid.y))
        v["x"] = max(30, min(w - 30, v["x"]))
        v["y"] = max(40, min(h - 40, v["y"]))

        if f["phase"] == "fighting":
            # Being in a scuffle is stressful - the body, not a decision.
            squid.anxiety = min(100.0, squid.anxiety + 6.0 * dt)
            squid.happiness = max(0.0, squid.happiness - 3.0 * dt)
            if now >= f["until"]:
                self._resolve_fight(f, v)
        elif f["phase"] == "result" and now >= f["until"]:
            self._end_fight(v)

    def _start_fight(self, v, instigator="visitor", why=None):
        """The more aggro squid in contact starts it; `why` is its aggression."""
        if self.fight is None:
            squid = self.squid
            import uuid
            now = squid.brain.sim_time
            # What they are fighting over: a rock either of them is holding.
            # It flashes dark red from CONTEST_LEAD before the scuffle until
            # CONTEST_AFTER after it (the renderer draws it; nothing changes).
            held = v.get("carried_rock") if v.get("carried_rock") is not None else (
                squid.carried_rock_id if squid.carrying_rock else None)
            self.contested = {"id": held, "until": None} if held is not None else None
            self.fight = {"visitor_id": v["id"],
                          "phase": "squaring" if held is not None else "approaching",
                          "until": now + (self.CONTEST_LEAD if held is not None else 3.5),
                          "instigator": instigator,
                          "why": dict(why or {}), "id": uuid.uuid4().hex}
            squid.fighting = True
            v["fighting"] = True
            peer = v.get('peer_visit')
            if peer and peer.actor:
                peer.actor.body_busy_until = peer.clock() + 60.
            squid.is_fleeing = squid.is_startled = False
            squid.status = "fighting!"
            if instigator == "resident":
                self.stats.on_fight_instigated()
            # The renderer draws one shared fight cloud after the approach.
            self.visitor_event = "Aggression! FIGHTING!"

    def _resolve_fight(self, f, v):
        """Who wins, from both squid's abilities - and everything it leaves.

        A preview has a local brain; a live peer supplies its own abilities
        in its intent. The host resolves the physical result and reports it
        home. Each squid's own brain, body and memory take its consequences.
        """
        from src import fighting
        squid = self.squid
        mind = self._visitor_minds.get(v["id"])
        resident_attacks = f.get("instigator") == "resident"
        mine = fighting.side(squid.brain.state, *fighting.squid_fitness(squid, self.stats),
                             attacking=resident_attacks)
        if mind is not None:
            theirs = fighting.side(mind.brain.state, *fighting.squid_fitness(mind),
                                   attacking=not resident_attacks)
        else:
            peer = v.get('peer_visit')
            intent = peer.actor.last_intent if peer and peer.actor else None
            commit = (intent.defence if resident_attacks else intent.aggression) if intent else 0.
            fit = intent.fitness if intent else 1.
            theirs = {'role': 'defender' if resident_attacks else 'attacker',
                      'fitness': fit, 'commitment': commit,
                      'ability': fighting.fighting_ability(fit, commit),
                      'committed_by': 'defence' if resident_attacks else 'aggression'}
        record = fighting.resolve_fight(mine, theirs)
        won = record["first_won"]
        record.update(fight_id=f.get("id", ""), opponent=v["name"], why=f.get("why", {}),
                      consequences=fighting.apply_consequences(squid, won))
        record["aggression_rose"] = fighting.scar(
            squid.brain, won, f"{'won' if won else 'lost'} a fight with {v['name']}")
        if mind is not None:
            fighting.apply_consequences(mind, not won)
            fighting.scar(mind.brain, not won,
                          f"{'won' if not won else 'lost'} a fight with {squid.name}")
        if v.get('remote'):
            peer = v.get('peer_visit')
            if peer and peer.session:
                peer.session.note_fight(won)
            # Under the names the visiting squid reads (VisitorMind); the old
            # names are kept beside them for builds that read those.
            v['report']('fight_resolved', {'fight_id': record['fight_id'], 'won': not won,
                'you_started': not resident_attacks, 'your_ability': theirs['ability'],
                'their_ability': mine['ability'],
                'started': not resident_attacks, 'ability': theirs['ability'],
                'other_ability': mine['ability'], 'chance': 1. - record['first_chance']})
        v["res_won" if won else "res_lost"] = v.get("res_won" if won else "res_lost", 0) + 1
        f["phase"] = "result"
        f["until"] = squid.brain.sim_time + 2.0
        f["record"] = record
        self.achievements.on_fight()
        (self.stats.on_fight_won if won else self.stats.on_fight_lost)()
        summary = fighting.describe(record, "first")
        squid.remember("social", f"fight:{record['fight_id']}:{v['name']}", summary,
                       {"health": record["consequences"].get("health", 0)},
                       importance=7.0, related=["aggression", "social_fight"])
        self.visitor_event = f"{squid.name}: {summary}"

    #: A fight over an object: how long it flashes before and after the scuffle.
    CONTEST_LEAD = 2.0
    CONTEST_AFTER = 2.0

    def contested_flash(self):
        """The decoration id flashing dark red now, and whether this instant is
        a lit one - or (None, False)."""
        contest = self.contested
        if contest is None:
            return None, False
        now = self.squid.brain.sim_time
        if contest["until"] is not None and now >= contest["until"]:
            self.contested = None
            return None, False
        return contest["id"], int(now * 4) % 2 == 0

    def _end_fight(self, v):
        if self.contested is not None and self.contested["until"] is None:
            self.contested["until"] = self.squid.brain.sim_time + self.CONTEST_AFTER
        self.squid.fighting = False
        if v is not None:
            v["fighting"] = False
            peer = v.get('peer_visit')
            if peer and peer.actor:
                peer.actor.body_busy_until = 0.
            v["leaving"] = True        # the visitor heads home after the scrap
            v["vx"] = 110.0 if v["x"] > self.tank_size[0] * 0.5 else -110.0
        self.fight = None
        self._fight_cooldown = 25.0

    def _decoration_effects(self, dt):
        """Being near decorations shapes mood: plants soothe, rocks intrigue."""
        s = self.squid
        near_now = set()
        for d in self.decorations:
            if math.hypot(s.x - d["x"], s.y - d["y"]) < 120 * d.get("scale", 1.0):
                cat = d["category"]
                if cat == "plant":
                    s.anxiety = max(0.0, s.anxiety - 3.0 * dt)
                    s.satisfaction = min(100.0, s.satisfaction + 1.5 * dt)
                    near_now.add(d["id"])
                    if d["id"] not in self._near_plants:
                        self.stats.on_plant_interaction()
                        self.achievements.on_plant_interaction()
                elif cat == "rock":
                    s.curiosity = min(100.0, s.curiosity + 2.5 * dt)
        self._near_plants = near_now

    # A headstone is a permanent toy: a curious squid near one gives it a
    # push, as the desktop squid pushes a decoration (Squid.push_decoration,
    # TamagotchiLogic.curious_interaction) - the same chances, the same
    # distance, and the same lift it gets from doing it.
    PUSH_REACH = 100.0          # how near the squid has to be
    PUSH_DISTANCE = 80.0        # how far a push sends the stone
    PUSH_CHANCE = 0.6 * 0.75    # looked at each second while curious and near
    PUSH_REST = 5.0             # seconds before it pushes again
    PUSH_SPEED = 270.0          # the stone slides there, it does not jump
    CURIOUS_ABOVE = 72.0

    def _play_with_headstones(self, dt):
        squid = self.squid
        for stone_id, target in list(self._stone_slides.items()):
            stone = self._deco_by_id(stone_id)
            if stone is None:
                del self._stone_slides[stone_id]
                continue
            step = self.PUSH_SPEED * dt
            if abs(target - stone["x"]) <= step:
                stone["x"] = target
                del self._stone_slides[stone_id]
            else:
                stone["x"] += step if target > stone["x"] else -step
        self._push_rest = max(0.0, self._push_rest - dt)
        self._push_look += dt
        if self._push_look < 1.0:
            return
        self._push_look = 0.0
        if (self._push_rest > 0.0 or squid.is_sleeping or squid.lifecycle.is_dead
                or squid.curiosity <= self.CURIOUS_ABOVE):
            return
        near = [d for d in self.decorations if d.get("category") == "headstone"
                and d["id"] not in self._stone_slides
                and math.hypot(squid.x - d["x"], squid.y - d["y"]) <= self.PUSH_REACH]
        if not near or random.random() >= self.PUSH_CHANCE:
            return
        self.push_headstone(random.choice(near), random.choice((-1, 1)))

    def push_headstone(self, stone, direction):
        """The squid pushes a headstone left (-1) or right (1). Returns where
        it is going."""
        width = self.tank_size[0]
        target = min(max(stone["x"] + self.PUSH_DISTANCE * direction, 30.0), width - 30.0)
        self._stone_slides[stone["id"]] = target
        self._push_rest = self.PUSH_REST
        squid = self.squid
        squid.happiness = min(100.0, squid.happiness + 5.0)
        squid.curiosity = min(100.0, squid.curiosity + 10.0)
        squid.anxiety = max(0.0, squid.anxiety - 6.0)
        squid.status = "pushing a headstone"
        return target

    def _settle_food(self, dt):
        floor = self.tank_size[1] - 40
        for f in self.food_items:
            if f["y"] < floor:
                f["y"] = min(floor, f["y"] + 120 * dt)

    def _settle_poop(self, dt):
        # Poop sinks to the sandy floor, just like uneaten food.
        floor = self.tank_size[1] - 34
        for p in self.poop_items:
            if p["y"] < floor:
                p["y"] = min(floor, p["y"] + 90 * dt)

    def _try_eat(self):
        if not self.squid.lifecycle.can_eat:
            return False   # a parent does not eat; the food stays where it is
        eaten = []
        from src.brain_constants import ACTION_THRESHOLDS
        driven_to_eat = self.squid._bound_action == 'eating' and self.squid.brain.sim_time < self.squid._bound_until
        if self.squid.is_sleeping or (not driven_to_eat and self.squid.brain.state.get('act_eat', 0) < ACTION_THRESHOLDS['act_eat']):
            return False
        for f in self.food_items:
            if math.hypot(self.squid.x - f["x"], self.squid.y - f["y"]) < 45:
                self.squid.feed(f["type"])
                self.stats.on_eat(f["type"])
                self.achievements.on_feed()
                eaten.append(f)
        for f in eaten:
            self.food_items.remove(f)
        return bool(eaten)

    def _process_neural_outputs(self):
        from src.brain_constants import ACTION_NEURONS, innate_bindings
        defaults = {n: hook for n, hook, *_ in innate_bindings()}
        brain = self.squid.brain
        for binding in brain._bindings:
            activation = brain.state.get(binding.neuron_name, 0.0)
            if binding.should_fire(activation, brain.sim_time):
                binding.last_fire_time = brain.sim_time
                binding.last_activation = activation
                if random.random() <= binding.probability:
                    # Ordinary innate movement competes via select_action;
                    # parallel reflexes and custom actuators fire here.
                    if (binding.neuron_name not in ACTION_NEURONS or binding.neuron_name in ('act_ink', 'act_collapse')
                            or binding.output_hook != defaults.get(binding.neuron_name)):
                        self._fire_output(binding.output_hook, activation, binding.hook_params,
                                          neuron_name=binding.neuron_name)
            elif not binding.is_edge_pending(activation):
                binding.last_activation = activation

    def _fire_output(self, hook, activation, params, *, neuron_name=None):
        squid = self.squid
        behaviours = {
            'neuron_output_seek_food': 'eating', 'neuron_output_eat': 'eating',
            'neuron_output_flee': 'fleeing', 'neuron_output_approach_rock': 'playing',
            'neuron_output_seek_plant': 'approaching_plant', 'neuron_output_sleep': 'sleeping',
            'neuron_output_wander': 'exploring', 'neuron_output_explore': 'exploring',
        }
        if hook in behaviours:
            action = behaviours[hook]
            squid.wants_to_play = action == 'playing'
            squid._movement_action = action
            squid._bound_action = action
            squid._bound_until = squid.brain.sim_time + float(params.get('duration', 3.0))
            squid.brain.causal_learning.on_action(action, squid.brain.state)
            self.last_status = squid._execute(action, self.food_items)
        elif hook == 'neuron_output_ink_cloud':
            self._create_ink_cloud()
        elif hook == 'neuron_output_wake':
            squid.is_sleeping = False
        elif hook == 'neuron_output_startle':
            self.startle('neural output')
        elif hook in ('neuron_output_boost_happiness', 'neuron_output_boost_curiosity',
                      'neuron_output_reduce_anxiety'):
            stat = {'neuron_output_boost_happiness': 'happiness',
                    'neuron_output_boost_curiosity': 'curiosity',
                    'neuron_output_reduce_anxiety': 'anxiety'}[hook]
            delta = activation / 100.0 * 5.0 * (-1 if stat == 'anxiety' else 1)
            setattr(squid, stat, min(100.0, max(0.0, getattr(squid, stat) + delta)))
        elif hook == 'neuron_output_calm':
            squid.anxiety = max(0.0, squid.anxiety - 10.0)
            squid.is_fleeing = squid.is_startled = False
            squid._bound_action = None
            squid._bound_until = squid.brain.sim_time
            squid._movement_action = 'exploring'
        elif hook == 'neuron_output_change_color':
            channels = [params.get(channel, -1) for channel in ('red', 'green', 'blue')]
            if not all(isinstance(value, (int, float)) and value >= 0 for value in channels):
                channels = random.choice([(255, 100, 100), (100, 255, 100), (100, 100, 255),
                                          (255, 255, 100), (255, 100, 255), (100, 255, 255)])
            squid.color_tint = tuple(min(255, value) / 255.0 for value in channels)
        elif hook == 'neuron_output_throw_rock':
            if squid.carrying_rock:
                rock = self._deco_by_id(squid.carried_rock_id)
                if rock is not None:
                    self._throw_rock(rock, squid, cause=(neuron_name or 'bound output', activation))
                squid.carrying_rock = False
                squid.carried_rock_id = None
        elif hook == 'neuron_output_pick_up_rock':
            carried = self._visitor_carried_rocks()
            nearby = any(squid._dist(rock['x'], rock['y']) < 45
                         and rock['id'] not in self._rock_velocities
                         and rock['id'] not in carried for rock in self._rock_decorations())
            if nearby and not squid.is_sleeping and not squid.carrying_rock:
                squid.wants_to_play = True
                self._update_rock_play(0)

    # ------------------------------------------------------------- lifecycle
    #: Pause between a death and the new life that follows it, so the player
    #: sees the one happen before the other (TamagotchiLogic.HATCH_DELAY_MS).
    HATCH_DELAY = 3.0
    #: How each death is told, as on desktop.
    DEATH_MESSAGES = {
        'starved': "{name} has died.",
        'neglected': "{name} has died of neglect.",
        'sickness': "{name} has died of sickness.",
        'injured': "{name} has died of its injuries.",
    }

    #: The stones desktop draws from (images/headstones); the APK carries
    #: the same files under assets/headstones.
    HEADSTONES = tuple(f"headstone{i:02d}.png" for i in range(1, 11))

    @property
    def game_over(self):
        """Dead, and not yet followed by its new life. Nothing ends the game:
        a death is followed by a hatching in the same tank."""
        return self.squid.lifecycle.is_dead

    def _announce(self, message):
        self.last_status = message
        self.lifecycle_events.append(message)

    def _save_now(self):
        """Persist an event at once (a mating, a death, a new life), as desktop
        does; a failed write keeps it in memory for the next save."""
        if callable(self.on_save):
            try:
                self.on_save()
            except Exception as e:
                print(f"[Lifecycle] could not save immediately: {e}")

    def _check_death(self, dt):
        """One tick of the shared lifecycle's ways to die. True if it just died."""
        squid, config = self.squid, self.lifecycle_config
        lifecycle = squid.lifecycle
        # The health a starving parent loses: desktop's rate, per second.
        loss = (0.2 if squid.happiness < 20 and squid.cleanliness < 20 else 0.1) * dt
        if (lifecycle.injure(squid)
                or lifecycle.starve(squid, loss, config['starvation_hunger'])
                or lifecycle.sicken(squid, dt, config['sickness_seconds'])
                or lifecycle.neglect(squid, dt, config['neglect_hunger'],
                                     config['neglect_seconds'])):
            self.on_squid_died()
            return True
        return False

    def egg_position(self):
        """On the tank floor, below where the parent is."""
        w, h = self.tank_size
        return max(50.0, min(w - 50.0, float(self.squid.x))), float(h - 50)

    def record_reproduction(self, mating_id, mate_uuid, mate_name="Squid"):
        """A mating with the resident, resolved by this tank's HostBody.

        The resident becomes a parent and its egg is laid, in one lifecycle
        record, carrying this parent's half of the hatchling's weights; then
        saved at once. True only the first time.
        """
        squid = self.squid
        x, y = self.egg_position()
        if not squid.lifecycle.record_reproduction(mating_id, mate_uuid, mate_name, x, y):
            return False
        self.ink_clouds = []
        from src.inheritance import gamete
        weights = getattr(squid.brain, 'weights', None)
        if isinstance(weights, dict) and weights:
            squid.lifecycle.add_genes(mating_id, squid.name, gamete(weights))
        self._announce(f"{squid.name} and {str(mate_name)[:32]} produced an egg. "
                       f"{squid.name} has stopped eating.")
        squid.remember("social", f"mated:{mating_id}", f"Mated with {mate_name}",
                       {"mating_id": mating_id, "peer_uuid": str(mate_uuid)}, importance=5.0)
        self._save_now()
        return True

    def add_mate_genes(self, mating_id, mate_name, genes):
        """The mate's half of the hatchling's weights: kept with the egg, once."""
        if not self.squid.lifecycle.add_genes(mating_id, mate_name, genes):
            return False
        self._save_now()
        return True

    def on_squid_died(self):
        """The squid has died, of any cause. Called once, by the transition."""
        squid = self.squid
        # Visits end on both sides - its own visit too, which gives it its
        # body back - so nothing is left pointing at a squid about to be
        # succeeded.
        for visit in list(self.peer_visits):
            visit.close()
        if self.fight is not None:
            self._end_fight(self._visitor_by_id(self.fight['visitor_id']))
        for v in self.visitors:
            v['leaving'] = True
        squid.is_dead = True
        squid.is_sleeping = squid.is_fleeing = squid.is_startled = squid.fighting = False
        squid.carrying_rock, squid.carried_rock_id = False, None
        squid.status = "dead"
        self._place_headstone()
        self.achievements.on_squid_died(squid)
        cause = squid.lifecycle.death_cause
        message = self.DEATH_MESSAGES.get(cause, self.DEATH_MESSAGES['starved'])
        self._announce(message.format(name=squid.name))
        self._death_t = 0.0
        self._save_now()

    def _place_headstone(self):
        """One of desktop's headstones, at random, on the floor beneath where
        the squid died, bearing who it was. A decoration like any other, except
        that it is never carried, thrown or deleted."""
        from src.lifecycle import headstone_record
        squid = self.squid
        self._decoration_id += 1
        w, h = self.tank_size
        stone = {
            "id": self._decoration_id, "type": random.choice(self.HEADSTONES),
            "category": "headstone", "scale": 1.0,
            "x": max(40.0, min(w - 40.0, float(squid.x))), "y": float(h - 70),
        }
        # What its epitaph says of it: name, age, fights won and lost.
        stone.update(headstone_record(squid, squid.age_seconds, self.stats.fights_won,
                                      self.stats.fights_lost))
        self.decorations.append(stone)
        return stone

    def _after_death(self, dt):
        self._death_t += dt
        from src.lifecycle import EGG_HATCHES_AFTER
        # A tick's sum can fall a hair short of a whole second.
        delay = EGG_HATCHES_AFTER if self.squid.lifecycle.egg else self.HATCH_DELAY
        if self._death_t >= delay - 1e-6:
            self.continue_after_death()
        return self.last_status

    def egg_growth(self):
        """How far a dead parent's egg has grown into the one that hatches."""
        from src.lifecycle import egg_growth
        lifecycle = self.squid.lifecycle
        return egg_growth(self._death_t) if lifecycle.is_dead and lifecycle.egg else 0.0

    def decorations_seen(self):
        """How much of the decorations shows, 0 to 1. They are drawn over the
        tank, and an egg growing or hatching has it to itself."""
        return 0.0 if self.hatching else 1.0 - self.egg_growth()

    def continue_after_death(self):
        """What follows a death: the parent's egg hatches, or - with no egg -
        a new squid hatches from a fresh one. The headstone stays either way."""
        lifecycle = self.squid.lifecycle
        if not lifecycle.is_dead:
            return False
        egg_born = lifecycle.egg is not None
        if egg_born:
            lifecycle.begin_hatching()
        self._begin_new_life(lifecycle.egg_genes if egg_born else {}, egg_born)
        return True

    def _begin_new_life(self, genes, egg_born):
        """Succeed the dead squid with a hatchling, in this same tank.

        Its brain is a newborn's, overlaid with half of each parent's weights
        if it hatches from a parent's egg (src/inheritance.py). The tank keeps
        its decorations - its headstones too - and its achievements; the rest
        is the newborn's own, from nothing.
        """
        from types import SimpleNamespace
        from src.inheritance import inherit
        newborn = Squid(tank_size=self.tank_size)
        if genes:
            inherit(newborn.brain, genes)
            newborn.inherited_from = sorted(genes)[:2]
        self.squid = newborn
        self.stats = Statistics()
        newborn.statistics = self.stats
        self.brain_window = SimpleNamespace(brain_widget=newborn.brain)
        self.food_items, self.poop_items, self.ink_clouds = [], [], []
        self.visitors, self._visitor_minds, self.peer_visits = [], {}, []
        self.fight, self._fight_cooldown, self.contested = None, 0.0, None
        self._rock_velocities.clear()
        self._rock_throws.clear()
        self._prev_pos = (newborn.x, newborn.y)
        self._was_sick = self._was_sleeping = self._prev_can_see_food = False
        self._decision_timer = self._poop_timer = self._death_t = 0.0
        self._watching = None
        self.generation += 1
        self.start_hatching()
        self._announce("An egg is hatching!" if egg_born else "Squid is hatching!")
        self._save_now()

    # ---------------------------------------------------------------- update
    def start_hatching(self):
        self.hatching = True
        self.hatch_t = 0.0
        self.last_status = "an egg... something stirs inside"

    def update(self, dt: float):
        """Advance the whole simulation by ``dt`` seconds."""
        self.newborn_neuron = None
        self.sleep_consolidation = None
        self.visitor_event = None
        self.squid._last_dt = dt
        squid = self.squid
        # The network first, and whatever state the tank is in: a tank whose
        # squid has died still has to answer "no" to a squid at its door.
        if self.tank_link is not None:
            self.tank_link.tick(dt)

        # Dead: the world waits, then a new life begins in this tank.
        if squid.lifecycle.is_dead:
            return self._after_death(dt)

        # While hatching, freeze the squid and just advance the egg animation
        # (one frame per second) until all frames have played.
        if self.hatching:
            self.hatch_t += dt
            if self.hatch_t >= self.hatch_frames:
                self.hatching = False
                self.last_status = "your squid has hatched!"
            return self.last_status

        # 1) Needs drift.
        squid.update_needs(dt)

        # Death, as on desktop: injuries, a parent starving, untreated
        # sickness, or neglect at its hungriest (src/lifecycle.py).
        if self._check_death(dt):
            return self.last_status

        # Perception drives the same fixed-rate neural pipeline as desktop.
        away = next((v for v in self.peer_visits if v.away), None)
        can_see = bool(away.mind.perception.sensor('can_see_food')) if away else self.food_visible()
        if can_see and not self._prev_can_see_food:
            squid.brain.register_novelty(2.0)
        self._prev_can_see_food = can_see
        if squid.is_sick and not self._was_sick:
            self.stats.on_sickness()
            squid.brain._reflexes.learn_from_sickness()
        self._was_sick = squid.is_sick
        squid.plant_targets = [d for d in self.decorations if d.get('category') == 'plant']
        clamped = squid.sync_stats_to_brain(can_see_food=can_see)
        if away:
            away.mind._perceive_host_tank()
            clamped['external_stimulus'] = away.mind.perception.sensor('external_stimulus')
        else:
            self._notice_newcomers(squid)
            # A plant, as on desktop, is seen through the view cone or not at
            # all, and reaches the brain through the sense it grows for one.
            squid.visible_plants = [
                p for p in squid.plant_targets
                if self._sees_squid_at(squid.x, squid.y, squid.direction, p['x'], p['y'])]
            squid.brain.perceive('plant_in_view', 100. if squid.visible_plants else 0.)
            # Another squid, as on desktop, is percepts, not sense organs: the
            # shared engine grows its social senses from them the first time they
            # matter. Off-screen arrivals are not perceived.
            in_view = [v for v in self.visitors
                       if self._sees_squid_at(squid.x, squid.y, squid.direction, v['x'], v['y'])]
            other_visible = bool(in_view)
            squid.brain.perceive('squid_in_view', 100. if other_visible else 0.)
            # Who it is looking at - the nearest in view - and what it remembers
            # of that individual, from its own memory, as on desktop.
            from plugins.multiplayer.encounter import perceive_recognition
            from plugins.multiplayer.peer_ledger import PeerLedger
            looked_at = min(in_view, key=lambda v: squid._dist(v['x'], v['y'])) if in_view else None
            peer_uuid = str(looked_at.get('uuid', '')) if looked_at else ''
            perceive_recognition(squid.brain, PeerLedger(squid.memory) if peer_uuid else None,
                                 peer_uuid)
            squid.brain.perceive('squid_proximity', self._squid_proximity(
                squid.x, squid.y, [(v['x'], v['y']) for v in self.visitors]))
            squid.brain.perceive('in_fight', 100. if self.fight is not None else 0.)
        from types import SimpleNamespace
        squid.memory_manager = squid.memory
        self.brain_window = SimpleNamespace(brain_widget=squid.brain)
        squid.brain.tamagotchi_logic = self
        births = squid.brain.advance(dt, clamped, sleeping=squid.is_sleeping)
        for stat, delta in squid.brain.last_modulation.items():
            setattr(squid, stat, max(0.0, min(100.0, getattr(squid, stat) + delta)))
            squid.brain.state[stat] = getattr(squid, stat)
        for born in births:
            self.newborn_neuron = born
            fn = squid.brain.enhanced_neurogenesis.functional_neurons.get(born)
            kind = fn.neuron_type if fn else 'novelty'
            squid.remember("neurogenesis", born, f"Grew a {kind} neuron", None, importance=3.0)
            self.stats.on_neuron_born(kind)
            self.achievements.on_neuron_born()
        squid.brain.enhanced_neurogenesis.set_achievement_callbacks(
            on_leveled=lambda name, strength: self.achievements.on_neuron_levelled(strength))
        squid.memory.periodic(squid.brain.sim_time)
        if away:
            for visit in list(self.peer_visits):
                visit.tick(dt)
            self._update_startle(dt)
            self.last_status = self.visiting_text()
            return self.last_status
        self._process_neural_outputs()
        squid.play_at = self._squid_to_play_at(
            squid.x, squid.y, squid.direction,
            [(v['x'], v['y'], self._grudge(v)) for v in self.visitors if not v['leaving']])
        self._decision_timer += dt
        if self.fight is not None:
            self.last_status = "Aggression! FIGHTING!"   # a fight overrides normal behaviour
        elif self._decision_timer >= self._decision_interval:
            self._decision_timer = 0.0
            self.last_status = squid.decide(squid.brain.state, self.food_items)
        else:
            # Cognitive decisions are 1 Hz; the body follows the selected
            # neural drive every render frame, as on desktop.
            if not squid.is_sleeping:
                self.last_status = squid._execute(squid._movement_action, self.food_items)

        # Falling asleep triggers consolidation: replay the strongest recent
        # co-activations to cement them, and promote meaningful memories to
        # long-term storage (the mobile analogue of the desktop sleep replay).
        if squid.is_sleeping and not self._was_sleeping:
            replay = squid.brain.last_consolidation or {}
            promoted = squid.memory.consolidate_sleep(squid.brain.sim_time)
            self.sleep_consolidation = dict(replay, promoted=promoted)
            self.last_status = "drifting to sleep — consolidating memories"
            self.achievements.on_sleep_consolidated()
        elif self._was_sleeping and not squid.is_sleeping:
            self.achievements.on_wake()      # woke from a sleep
        self._was_sleeping = squid.is_sleeping

        # Achievement stat/age/time evaluation, ~once a second.
        self._ach_eval_timer += dt
        if self._ach_eval_timer >= 1.0:
            self._ach_eval_timer = 0.0
            self.achievements.evaluate(squid, self.stats)

        for visit in list(self.peer_visits):
            visit.tick(dt)
        # 5) World interactions.
        self._update_startle(dt)
        self._update_ink(dt)
        self._update_visitors(dt)
        self._update_fight(dt)
        self._update_rock_play(dt)
        self._update_sweep(dt)
        self._decoration_effects(dt)
        self._play_with_headstones(dt)
        self._settle_food(dt)
        self._settle_poop(dt)
        if self._try_eat():
            squid.is_eating = True
        else:
            squid.is_eating = False

        # Occasional poop when well-fed, which lowers cleanliness.
        self._poop_timer += dt
        if self._poop_timer > 20 and squid.hunger < 40 and random.random() < 0.05:
            self._poop_timer = 0.0
            self.poop_items.append({"x": squid.x, "y": squid.y + 20})
            squid.cleanliness = max(0.0, squid.cleanliness - 8.0)
            self.stats.on_poop(len(self.poop_items))

        # Lifetime statistics: distance moved this tick + per-tick accumulation.
        moved = math.hypot(squid.x - self._prev_pos[0], squid.y - self._prev_pos[1])
        self._prev_pos = (squid.x, squid.y)
        self.stats.tick(dt, squid, squid.brain, moved)

        return self.last_status

    def clean_tank(self):
        # Start a right-to-left sweep that removes food and poop as it passes
        # (mirrors the desktop cleaning line). The stat boost applies now.
        if self.sweep_x is None:
            self.sweep_x = float(self.tank_size[0])
        self.achievements.on_clean()
        return self.squid.clean()

    def _update_sweep(self, dt):
        if self.sweep_x is None:
            return
        self.sweep_x -= (self.tank_size[0] / 1.2) * dt   # ~1.2s to cross the tank
        x = self.sweep_x
        # Everything the bar has passed (to its right) is swept away.
        self.food_items = [f for f in self.food_items if f["x"] < x]
        self.poop_items = [p for p in self.poop_items if p["x"] < x]
        if self.sweep_x <= 0:
            self.sweep_x = None
            self.food_items = []
            self.poop_items = []

    # ---------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        return {
            "version": 1,
            "desktop_sections": getattr(self, "_desktop_sections", {}),
            "saved_at": time.time(),
            "tank_size": list(self.tank_size),
            "squid": self.squid.to_dict(),
            "food_items": self.food_items,
            "poop_items": self.poop_items,
            "decorations": self.decorations,
            "statistics": self.stats.to_dict(),
            "achievements": self.achievements.to_dict(),
            "game_over": self.game_over,
            "death_t": self._death_t,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Simulation":
        tank = tuple(data.get("tank_size", (900, 500)))
        squid = Squid.from_dict(data["squid"], tank)
        sim = cls(tank, squid)
        sim._desktop_sections = data.get("desktop_sections", {})
        sim.food_items = data.get("food_items", [])
        sim.poop_items = data.get("poop_items", [])
        sim.decorations = data.get("decorations", [])
        sim._decoration_id = max([d["id"] for d in sim.decorations], default=0)
        sim.stats = Statistics.from_dict(data.get("statistics"))
        sim.achievements = AchievementManager.from_dict(data.get("achievements"))
        sim._prev_pos = (sim.squid.x, sim.squid.y)
        sim._was_sick = sim.squid.is_sick
        sim._was_sleeping = sim.squid.is_sleeping
        sim._death_t = float(data.get("death_t", 0.0) or 0.0)
        return sim

    def save(self, path: str):
        from .portability import export_squid
        export_squid(self, path)

    @classmethod
    def load(cls, path: str) -> "Simulation":
        import zipfile
        if zipfile.is_zipfile(path):
            from .portability import import_squid
            return import_squid(path)
        # Read old Android JSON saves once; future saves use the desktop ZIP.
        with open(path) as stream:
            return cls.from_dict(json.load(stream))
