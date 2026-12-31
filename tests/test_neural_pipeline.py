"""
End-to-end behavioural tests for the Dosidicus cognitive loop.

These are deliberately NOT unit tests of individual functions. Each one boots
the real application (offscreen Qt, real TamagotchiLogic / BrainWidget / Squid)
and asserts an observable effect on the squid, because the defects these cover
were all cases where the code existed, was called, and still changed nothing.

Covered:
  1. Synaptic propagation          - a weight produces a downstream activation
  2. Designer neuron control       - a custom neuron drives a real behaviour
  3. Every output handler          - runs against a real squid, no silent break
  4. Save / load                   - an evolved brain survives a round trip
  5. Neurogenesis                  - a generated neuron's activation responds
  6. Designer round trip           - designer -> game preserves net + bindings
  7. Sensor ranges                 - every sensor stays inside its stated range
"""

import json
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from PyQt5 import QtWidgets, QtGui  # noqa: E402

APP = None
WINDOW = None
LOGIC = None
BRAIN = None
SQUID = None
_TMPDIR = None
_SAVE_MANAGER_INIT = None
_PREV_CWD = None


def setUpModule():
    """Boot the real application once; every test shares it."""
    global APP, WINDOW, LOGIC, BRAIN, SQUID, _TMPDIR, _PREV_CWD

    _PREV_CWD = os.getcwd()
    os.chdir(_REPO_ROOT)

    # Keep saves out of the working tree and guarantee a fresh simulation.
    _TMPDIR = tempfile.TemporaryDirectory(prefix="dosidicus-test-")
    from src import save_manager
    global _SAVE_MANAGER_INIT
    _orig_init = _SAVE_MANAGER_INIT = save_manager.SaveManager.__init__

    def _tmp_init(self, save_directory="saves"):
        _orig_init(self, os.path.join(_TMPDIR.name, "saves"))

    save_manager.SaveManager.__init__ = _tmp_init

    APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    for name in ("question", "information", "critical", "warning"):
        setattr(QtWidgets.QMessageBox, name, staticmethod(lambda *a, **k: 0))
    QtWidgets.QDialog.exec_ = lambda self: 0

    import main as main_module
    WINDOW = main_module.MainWindow(specified_personality=None, debug_mode=False)
    LOGIC = WINDOW.tamagotchi_logic
    BRAIN = WINDOW.brain_window.brain_widget
    SQUID = LOGIC.squid
    SQUID.in_egg = False            # hatched: these are about a squid that lives

    # Hebbian learning rewrites weights on a timer; tests assert on exact
    # weights, so pin them for determinism.
    if hasattr(WINDOW.brain_window, "hebbian_timer"):
        WINDOW.brain_window.hebbian_timer.stop()


def tearDownModule():
    try:
        if BRAIN is not None:
            BRAIN.stop_worker()
    except Exception:
        pass
    # A BrainWidget owns a render thread. Leaving it running means Qt aborts
    # the process when the widget is finally collected, which happens after
    # unittest has already printed OK - so a green run still exited 134 and any
    # CI watching the exit code called it a failure.
    try:
        if BRAIN is not None:
            BRAIN._cleanup_render_worker()
    except Exception:
        pass
    for timer_name in ('neurogenesis_timer', 'animation_timer', '_render_timer',
                       '_brain_export_timer', '_link_fade_timer'):
        timer = getattr(BRAIN, timer_name, None) if BRAIN is not None else None
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
    if WINDOW is not None:
        WINDOW._cancel_game_callbacks()
        WINDOW.tamagotchi_logic.stop()
        WINDOW.squid.retire()
        WINDOW.splash.timer.stop()
    # Give SaveManager back its own folder. Left patched, every test after
    # this module shared one save folder whatever folder it asked for - and
    # with save slots, whose squid "the save" is depends on the folder.
    if _SAVE_MANAGER_INIT is not None:
        from src import save_manager
        save_manager.SaveManager.__init__ = _SAVE_MANAGER_INIT
    if _PREV_CWD:
        os.chdir(_PREV_CWD)
    if _TMPDIR is not None:
        _TMPDIR.cleanup()


def tick(n=1):
    for _ in range(n):
        LOGIC.update_simulation()
        APP.processEvents()


class NeuralPipelineTestCase(unittest.TestCase):
    """Shared reset so tests do not leak state into one another."""

    def setUp(self):
        SQUID.is_fleeing = False
        SQUID.is_sleeping = False
        SQUID.is_eating = False
        SQUID.status = "roaming"
        SQUID.happiness = 50.0
        SQUID.curiosity = 50.0
        SQUID.anxiety = 50.0
        SQUID.hunger = 50.0
        SQUID.tint_color = None
        SQUID.current_speed = SQUID.base_speed
        SQUID.pursuing_food = False
        SQUID.neural_drive = None
        LOGIC.neuron_output_monitor.bindings = []

    def add_neuron(self, name, position=(400, 400), activation=50.0):
        BRAIN.neuron_positions[name] = position
        BRAIN.state[name] = activation
        BRAIN.visible_neurons.add(name)
        self.addCleanup(self._drop_neuron, name)
        return name

    def _drop_neuron(self, name):
        BRAIN.neuron_positions.pop(name, None)
        BRAIN.state.pop(name, None)
        BRAIN.visible_neurons.discard(name)
        for key in [k for k in BRAIN.weights if name in k]:
            BRAIN.weights.pop(key, None)

    def bind(self, neuron, hook, threshold=70.0, mode=None, cooldown=0.0, **params):
        from src.brain_neuron_outputs import NeuronOutputBinding, OutputTriggerMode
        binding = NeuronOutputBinding(
            neuron_name=neuron,
            output_hook=hook,
            threshold=threshold,
            trigger_mode=mode or OutputTriggerMode.THRESHOLD_ABOVE,
            cooldown=cooldown,
            hook_params=params,
        )
        LOGIC.neuron_output_monitor.bindings.append(binding)
        return binding


# ---------------------------------------------------------------------------
# 1. Synaptic propagation
# ---------------------------------------------------------------------------
class SynapticPropagationTests(NeuralPipelineTestCase):

    def test_positive_weight_raises_downstream_activation(self):
        """A known source activation and weight must move a downstream neuron."""
        self.add_neuron("prop_target", activation=50.0)
        BRAIN.weights[("anxiety", "prop_target")] = 0.9
        BRAIN.state["anxiety"] = 100.0

        BRAIN.propagate_activations()

        self.assertGreater(
            BRAIN.state["prop_target"], 50.0,
            "excitatory synapse from a saturated source left the target unchanged",
        )

    def test_activation_converges_on_the_transfer_function(self):
        """target == 50 + (source-50)*weight, per FunctionalNeuron semantics."""
        self.add_neuron("prop_converge", activation=50.0)
        BRAIN.weights[("anxiety", "prop_converge")] = 0.8
        BRAIN.state["anxiety"] = 100.0

        for _ in range(40):
            BRAIN.propagate_activations()

        self.assertAlmostEqual(BRAIN.state["prop_converge"], 90.0, delta=0.5)

    def test_negative_weight_is_inhibitory(self):
        self.add_neuron("prop_inhib", activation=50.0)
        BRAIN.weights[("anxiety", "prop_inhib")] = -0.8
        BRAIN.state["anxiety"] = 100.0

        for _ in range(40):
            BRAIN.propagate_activations()

        self.assertAlmostEqual(BRAIN.state["prop_inhib"], 10.0, delta=0.5)

    def test_propagation_never_overwrites_sensors_or_core_stats(self):
        """Inputs are owned by the world; the network must not write them."""
        self.add_neuron("prop_source", activation=100.0)
        BRAIN.weights[("prop_source", "anxiety")] = 1.0
        BRAIN.weights[("prop_source", "can_see_food")] = 1.0
        BRAIN.state["anxiety"] = 20.0
        BRAIN.state["can_see_food"] = 0.0

        BRAIN.propagate_activations()

        self.assertEqual(BRAIN.state["anxiety"], 20.0)
        self.assertEqual(BRAIN.state["can_see_food"], 0.0)

    def test_propagation_runs_as_part_of_the_simulation_tick(self):
        """Not just callable - actually wired into update_simulation()."""
        self.add_neuron("prop_ticked", activation=50.0)
        BRAIN.weights[("anxiety", "prop_ticked")] = 0.9
        SQUID.anxiety = 100.0

        tick(3)

        self.assertGreater(BRAIN.state["prop_ticked"], 55.0)

    def test_there_is_exactly_one_propagation_implementation(self):
        self.assertTrue(hasattr(BRAIN, "propagate_activations"))
        self.assertFalse(
            hasattr(BRAIN, "_perform_state_update_sync"),
            "the unreachable duplicate propagation path is back",
        )


# ---------------------------------------------------------------------------
# 2. Designer neuron control  (the headline capability)
# ---------------------------------------------------------------------------
class DesignerNeuronControlTests(NeuralPipelineTestCase):

    def test_custom_neuron_can_drive_the_squid(self):
        """anxiety -> urge_flee -> neuron_output_flee -> squid actually flees."""
        from src.brain_neuron_outputs import OutputTriggerMode

        self.add_neuron("urge_flee", activation=50.0)
        BRAIN.weights[("anxiety", "urge_flee")] = 0.9
        self.bind("urge_flee", "neuron_output_flee", threshold=80.0,
                  mode=OutputTriggerMode.THRESHOLD_RISING, cooldown=0.0)

        self.assertFalse(SQUID.is_fleeing)
        for _ in range(8):
            SQUID.anxiety = 100.0
            tick()

        self.assertGreater(BRAIN.state["urge_flee"], 80.0,
                           "the custom neuron never reached its threshold")
        self.assertTrue(SQUID.is_fleeing, "the binding fired but the squid did not flee")
        self.assertEqual(SQUID.status, "fleeing")
        self.assertAlmostEqual(SQUID.speed_multiplier(), 2.0, places=2)

    def test_custom_neuron_below_threshold_does_not_fire(self):
        from src.brain_neuron_outputs import OutputTriggerMode

        self.add_neuron("urge_quiet", activation=50.0)
        BRAIN.weights[("anxiety", "urge_quiet")] = 0.1
        self.bind("urge_quiet", "neuron_output_flee", threshold=90.0,
                  mode=OutputTriggerMode.THRESHOLD_RISING)

        # Assert on the BINDING, not on squid.is_fleeing: now that the
        # DecisionEngine drives the squid it can also decide to flee (anxiety
        # pinned at 100 makes that likely), so the flag has two legitimate
        # writers and no longer isolates the binding.
        LOGIC.neuron_output_monitor.total_fires = 0
        for _ in range(8):
            SQUID.anxiety = 100.0
            tick()

        self.assertLess(BRAIN.state["urge_quiet"], 90.0)
        self.assertEqual(LOGIC.neuron_output_monitor.total_fires, 0,
                         "a sub-threshold neuron fired its binding")

    def test_inhibited_neuron_controls_a_different_actuator(self):
        """A second full path, to show the mechanism is general."""
        self.add_neuron("urge_happy", activation=50.0)
        BRAIN.weights[("curiosity", "urge_happy")] = 1.0
        self.bind("urge_happy", "neuron_output_boost_happiness", threshold=60.0)

        SQUID.happiness = 20.0
        for _ in range(6):
            SQUID.curiosity = 100.0
            tick()

        self.assertGreater(BRAIN.state["urge_happy"], 60.0)
        self.assertGreater(SQUID.happiness, 20.0)


# ---------------------------------------------------------------------------
# 3. Every exposed output handler
# ---------------------------------------------------------------------------
class OutputHandlerTests(NeuralPipelineTestCase):

    def test_every_offered_hook_has_a_subscribed_handler(self):
        from src.brain_neuron_outputs import get_available_output_hooks
        for hook in get_available_output_hooks():
            with self.subTest(hook=hook):
                subs = LOGIC.plugin_manager.hooks.get(hook, [])
                self.assertTrue(subs, f"{hook} is offered to the user but has no handler")

    def test_handlers_are_subscribed_exactly_once(self):
        """A duplicate subscription doubled every stat change."""
        from src.brain_neuron_outputs import STANDARD_OUTPUT_HOOKS
        for hook in STANDARD_OUTPUT_HOOKS:
            with self.subTest(hook=hook):
                mine = [s for s in LOGIC.plugin_manager.hooks.get(hook, [])
                        if s["plugin"] == "NeuronOutputMonitor"]
                self.assertLessEqual(len(mine), 1)

    def test_hooks_without_a_handler_are_hidden_from_the_designer(self):
        from src.brain_neuron_outputs import (
            STANDARD_OUTPUT_HOOKS, get_available_output_hooks)
        offered = get_available_output_hooks()
        for hook, info in STANDARD_OUTPUT_HOOKS.items():
            if info.get("requires_plugin") and not LOGIC.plugin_manager.hooks.get(hook):
                self.assertNotIn(hook, offered,
                                 f"{hook} has no handler yet is still selectable")

    def test_no_handler_raises_against_a_real_squid(self):
        from src.brain_neuron_outputs import STANDARD_OUTPUT_HOOKS
        for hook in sorted(STANDARD_OUTPUT_HOOKS):
            subs = [s for s in LOGIC.plugin_manager.hooks.get(hook, [])
                    if s["plugin"] == "NeuronOutputMonitor"]
            if not subs:
                continue
            with self.subTest(hook=hook):
                try:
                    subs[0]["callback"](neuron_name="probe", activation=95.0,
                                        threshold=50.0, squid=SQUID,
                                        tamagotchi_logic=LOGIC)
                except Exception as exc:  # pragma: no cover - this is the assertion
                    self.fail(f"{hook} raised {type(exc).__name__}: {exc}")

    def test_stat_handlers_apply_their_documented_magnitude(self):
        SQUID.happiness = 50.0
        LOGIC.plugin_manager.trigger_hook(
            "neuron_output_boost_happiness", neuron_name="p", activation=80.0,
            threshold=50.0, squid=SQUID, tamagotchi_logic=LOGIC)
        self.assertAlmostEqual(SQUID.happiness, 50.0 + (80.0 / 100.0) * 5, places=4)

    def test_reduce_anxiety_relief_scales_with_activation(self):
        """Stronger firing must mean more relief, not less."""
        SQUID.anxiety = 80.0
        LOGIC.plugin_manager.trigger_hook(
            "neuron_output_reduce_anxiety", neuron_name="p", activation=20.0,
            threshold=50.0, squid=SQUID, tamagotchi_logic=LOGIC)
        weak_drop = 80.0 - SQUID.anxiety

        SQUID.anxiety = 80.0
        LOGIC.plugin_manager.trigger_hook(
            "neuron_output_reduce_anxiety", neuron_name="p", activation=100.0,
            threshold=50.0, squid=SQUID, tamagotchi_logic=LOGIC)
        strong_drop = 80.0 - SQUID.anxiety

        self.assertGreater(strong_drop, weak_drop)

    def test_movement_hooks_install_a_neural_drive(self):
        """Movement outputs must reach move_squid, not be overwritten by it."""
        SQUID.neural_drive = None
        LOGIC.plugin_manager.trigger_hook(
            "neuron_output_wander", neuron_name="p", activation=90.0,
            threshold=50.0, squid=SQUID, tamagotchi_logic=LOGIC)
        drive = SQUID.get_neural_drive()
        self.assertIsNotNone(drive)
        self.assertEqual(drive["action"], "wander")

    def test_movement_drives_actually_move_the_squid_toward_a_target(self):
        """A drive must steer movement, not just be recorded."""
        import math

        # The offscreen window is smaller than the squid, so boundary clamping
        # would dominate; give the tank a realistic size for this test.
        prev = (SQUID.ui.window_width, SQUID.ui.window_height)
        SQUID.ui.window_width, SQUID.ui.window_height = 1280, 900
        self.addCleanup(lambda: setattr(SQUID.ui, "window_width", prev[0]))
        self.addCleanup(lambda: setattr(SQUID.ui, "window_height", prev[1]))

        target = (900.0, 620.0)

        def distance():
            return math.hypot(target[0] - (SQUID.squid_x + SQUID.squid_width / 2),
                              target[1] - (SQUID.squid_y + SQUID.squid_height / 2))

        for action in ("seek_food", "seek_plant", "approach_rock"):
            with self.subTest(action=action):
                SQUID.squid_x, SQUID.squid_y = 200.0, 300.0
                SQUID.squid_item.setPos(SQUID.squid_x, SQUID.squid_y)
                start = distance()
                for _ in range(12):
                    SQUID.set_neural_drive(action, duration=6.0, target=target)
                    SQUID.move_squid()
                self.assertLess(distance(), start - 20,
                                f"{action} drive did not move the squid toward its target")

    def test_neural_drive_expires(self):
        """A one-shot firing must not trap the squid in a permanent state."""
        SQUID.set_neural_drive("wander", duration=0.15)
        self.assertIsNotNone(SQUID.get_neural_drive())
        import time as _time
        _time.sleep(0.2)
        self.assertIsNone(SQUID.get_neural_drive())

    def test_bindings_fire_without_the_plugin_enable_gate(self):
        """The monitor is engine, not plugin: clearing plugins must not mute it."""
        LOGIC.plugin_manager.enabled_plugins.clear()
        SQUID.happiness = 10.0
        self.add_neuron("gate_probe", activation=100.0)
        self.bind("gate_probe", "neuron_output_boost_happiness", threshold=50.0)

        LOGIC.neuron_output_monitor.process_outputs()

        self.assertGreater(SQUID.happiness, 10.0)


# ---------------------------------------------------------------------------
# 4. Save / load of an evolved brain
# ---------------------------------------------------------------------------
class PersistenceTests(NeuralPipelineTestCase):

    def test_evolved_brain_survives_a_round_trip(self):
        from src.brain_neuron_outputs import OutputTriggerMode

        self.add_neuron("persist_neuron", position=(321, 654), activation=50.0)
        BRAIN.weights[("anxiety", "persist_neuron")] = 0.77
        self.bind("persist_neuron", "neuron_output_flee", threshold=64.0,
                  mode=OutputTriggerMode.THRESHOLD_BELOW, cooldown=2.5,
                  red=1, green=2, blue=3)

        before_positions = set(BRAIN.neuron_positions)
        before_weights = dict(BRAIN.weights)
        before_functional = set(BRAIN.enhanced_neurogenesis.functional_neurons)

        LOGIC.save_game(is_autosave=False)
        LOGIC.load_game()

        self.assertEqual(set(BRAIN.neuron_positions), before_positions)
        self.assertEqual(BRAIN.weights, before_weights)
        self.assertEqual(BRAIN.weights[("anxiety", "persist_neuron")], 0.77)
        self.assertTrue(before_functional <= set(BRAIN.enhanced_neurogenesis.functional_neurons))

    def test_cognitive_history_survives_a_round_trip(self):
        """A save file is a cognitive history, or it is just a snapshot.

        The weights alone tell you what the squid became; the provenance tells
        you why, and that is the thing the project is actually about.
        """
        self.add_neuron("provenance_neuron", position=(222, 333))
        BRAIN.apply_weight_change(("anxiety", "provenance_neuron"), value=0.42,
                                  mechanism='hebbian',
                                  detail={'correlation': 0.55, 'samples': 123})
        BRAIN.ledger.record_neuron_birth(
            "provenance_neuron", 'representation',
            "nothing in the network told this situation apart",
            remedy="fire when it happens", neuron_type='novelty',
            specialization='general_novelty_processing',
            display_name='Novelty: General Novelty Processing')

        before = BRAIN.ledger.summary()
        before_reason = BRAIN.explain_weight(("anxiety", "provenance_neuron"))

        LOGIC.save_game(is_autosave=False)
        LOGIC.load_game()

        after = BRAIN.ledger.summary()
        self.assertEqual(after['weight_changes'], before['weight_changes'])
        self.assertIn("provenance_neuron", BRAIN.ledger.origins)
        self.assertIn("123 observations",
                      BRAIN.explain_weight(("anxiety", "provenance_neuron")))
        self.assertIn("kept happening together", before_reason)

    def test_a_grown_neuron_can_always_say_why_it_exists(self):
        neuro = BRAIN.enhanced_neurogenesis
        name = neuro.create_neuron("novelty", brain_state=dict(BRAIN.state),
                                   environment={})
        if name is None:
            self.skipTest("novelty neuron capped by neurogenesis limits")
        self.addCleanup(self._drop_neuron, name)

        answer = BRAIN.explain_neuron(name)
        self.assertTrue(answer)
        self.assertNotIn("There is no neuron", answer)
        self.assertIn("grown", answer.lower())

    def test_every_weight_change_lands_in_the_ledger(self):
        """Nothing may move a synapse without saying why."""
        self.add_neuron("audited_neuron")
        before = BRAIN.ledger.summary()['weight_changes']
        BRAIN.apply_weight_change(("anxiety", "audited_neuron"), value=0.3,
                                  mechanism='designer')
        BRAIN.strengthen_connection("anxiety", "audited_neuron", 0.1)
        BRAIN.remove_weight(("anxiety", "audited_neuron"), reason="test cleanup")
        self.assertEqual(BRAIN.ledger.summary()['weight_changes'], before + 3)

    def test_output_bindings_survive_a_round_trip(self):
        from src.brain_neuron_outputs import OutputTriggerMode

        self.add_neuron("persist_bind", activation=50.0)
        self.bind("persist_bind", "neuron_output_change_color", threshold=41.0,
                  mode=OutputTriggerMode.THRESHOLD_BELOW, cooldown=3.0,
                  red=10, green=20, blue=30)

        LOGIC.save_game(is_autosave=False)
        LOGIC.load_game()

        # Every squid now carries the innate reflex bindings (act_eat ->
        # seek food, act_flee -> flee, ...), so this is about the binding the
        # PLAYER made surviving alongside them.
        bindings = [b for b in LOGIC.neuron_output_monitor.bindings
                    if not b.neuron_name.startswith("act_")]
        self.assertEqual(len(bindings), 1)
        restored = bindings[0]
        self.assertEqual(restored.neuron_name, "persist_bind")
        self.assertEqual(restored.output_hook, "neuron_output_change_color")
        self.assertEqual(restored.threshold, 41.0)
        self.assertEqual(restored.trigger_mode, OutputTriggerMode.THRESHOLD_BELOW)
        self.assertEqual(restored.cooldown, 3.0)
        self.assertEqual(restored.hook_params, {"red": 10, "green": 20, "blue": 30})

    def test_saved_brain_state_carries_the_bindings_key(self):
        self.add_neuron("persist_key", activation=50.0)
        self.bind("persist_key", "neuron_output_flee")
        state = WINDOW.brain_window.get_brain_state()
        self.assertIn("output_bindings", state)
        player_made = [b for b in state["output_bindings"]
                       if not b["neuron_name"].startswith("act_")]
        self.assertEqual(len(player_made), 1)

    def test_core_stats_are_restored_from_the_squid_on_load(self):
        LOGIC.save_game(is_autosave=False)
        LOGIC.load_game()
        for stat in ("hunger", "happiness", "anxiety", "curiosity"):
            self.assertIn(stat, BRAIN.state)

    def test_sensors_are_not_promoted_to_functional_neurons(self):
        LOGIC.save_game(is_autosave=False)
        LOGIC.load_game()
        functional = set(BRAIN.enhanced_neurogenesis.functional_neurons)
        from src.brain_constants import NON_PROPAGATED_NEURONS
        self.assertFalse(functional & NON_PROPAGATED_NEURONS)

    def test_widget_bindings_mirror_the_monitor(self):
        """One source of truth: no second copy to drift out of date."""
        self.add_neuron("persist_mirror", activation=50.0)
        self.bind("persist_mirror", "neuron_output_flee")
        self.assertEqual(len(BRAIN.output_bindings),
                         len(LOGIC.neuron_output_monitor.bindings))
        LOGIC.neuron_output_monitor.clear_bindings()
        self.assertEqual(BRAIN.output_bindings, [])


# ---------------------------------------------------------------------------
# 5. Neurogenesis
# ---------------------------------------------------------------------------
class NeurogenesisTests(NeuralPipelineTestCase):

    def test_generated_neuron_activation_responds_to_its_inputs(self):
        neuro = BRAIN.enhanced_neurogenesis
        name = neuro.create_neuron("stress", brain_state=dict(BRAIN.state),
                                   environment={})
        self.assertIsNotNone(name, "neurogenesis did not create a neuron")
        self.addCleanup(self._drop_neuron, name)

        # Drive it from a single known synapse.
        for key in [k for k in BRAIN.weights if k[1] == name]:
            BRAIN.weights.pop(key)
        BRAIN.weights[("anxiety", name)] = 0.9
        BRAIN.state[name] = 50.0
        BRAIN.state["anxiety"] = 100.0

        for _ in range(40):
            BRAIN.propagate_activations()

        self.assertGreater(BRAIN.state[name], 80.0,
                           "a neurogenesis neuron stayed frozen at its birth value")

    def test_generated_neuron_participates_in_the_tick(self):
        neuro = BRAIN.enhanced_neurogenesis
        name = neuro.create_neuron("novelty", brain_state=dict(BRAIN.state),
                                   environment={})
        if name is None:
            self.skipTest("novelty neuron capped by neurogenesis limits")
        self.addCleanup(self._drop_neuron, name)

        for key in [k for k in BRAIN.weights if k[1] == name]:
            BRAIN.weights.pop(key)
        BRAIN.weights[("anxiety", name)] = 0.9
        BRAIN.state[name] = 50.0

        start = BRAIN.state[name]
        for _ in range(6):
            SQUID.anxiety = 100.0
            tick()

        self.assertNotAlmostEqual(BRAIN.state[name], start, places=3)


# ---------------------------------------------------------------------------
# 5b. Acquiring a concrete fact, and explaining it
# ---------------------------------------------------------------------------
class ConcreteKnowledgeTests(NeuralPipelineTestCase):
    """The headline claim: it learns something nameable, and can say why."""

    EDGE = ("can_see_food", "satisfaction")

    def _live(self, kind, ticks=600):
        """Run a controlled life and return the synapse it produced.

        kind='cared'  - seeing food is followed by satisfaction rising
        kind='harmed' - seeing food is followed by satisfaction falling
        """
        BRAIN.weights[self.EDGE] = 0.0
        BRAIN.ledger.reset()
        BRAIN.plasticity.reset()
        for i in range(ticks):
            seeing = (i % 12) < 4
            BRAIN.state["can_see_food"] = 100.0 if seeing else 0.0
            good = seeing if kind == "cared" else not seeing
            SQUID.satisfaction = 80.0 if good else 25.0
            BRAIN.state["satisfaction"] = SQUID.satisfaction
            BRAIN.observe_for_learning()
            if i % 40 == 39:
                BRAIN.perform_hebbian_learning()
        return BRAIN.weights.get(self.EDGE, 0.0)

    def test_the_same_brain_learns_opposite_things_from_opposite_lives(self):
        cared = self._live("cared")
        harmed = self._live("harmed")
        self.assertGreater(cared, 0.15,
                           "a squid fed whenever it saw food learned nothing good about food")
        self.assertLess(harmed, -0.15,
                        "a squid that suffered whenever it saw food learned no aversion")

    def test_the_learned_fact_can_be_explained_in_plain_english(self):
        self._live("cared")
        knowledge = [k for k in BRAIN.what_do_you_know("food") if k.edge == self.EDGE]
        self.assertTrue(knowledge, "the squid cannot say what it learned about food")
        item = knowledge[0]
        self.assertIn("can see food", item.statement.lower())
        self.assertIn("goes up", item.statement)
        self.assertTrue(item.experience, "no experience was named")
        self.assertIn("correlation", item.reason)
        self.assertGreater(item.confidence, 0.5)

    def test_every_individual_weight_change_behind_it_is_recoverable(self):
        final = self._live("cared")
        history = BRAIN.ledger.weight_history(self.EDGE, limit=50)
        self.assertGreater(len(history), 3,
                           "the changes that produced the fact were not recorded")

        # The recorded steps must actually add up to the weight it now has.
        self.assertAlmostEqual(history[-1].new_weight, final, places=6)
        for event in history:
            self.assertEqual(event.mechanism, "hebbian")
            self.assertIsNotNone(event.detail.get("correlation"))
            self.assertTrue(event.detail.get("samples"))

        answer = BRAIN.explain_weight(self.EDGE)
        self.assertIn("0.000", answer)
        self.assertIn("kept happening together", answer)
        self.assertIn("observations", answer)

    def test_the_laboratory_reconstructs_the_same_account(self):
        """The inspection tool must read the brain, not re-derive it."""
        from src.laboratory import NeuronLaboratory

        self._live("cared")
        lab = NeuronLaboratory(BRAIN)
        lab.select_neuron_by_name("satisfaction")
        APP.processEvents()

        shown = []
        for i in range(lab.inspector_lay.count()):
            widget = lab.inspector_lay.itemAt(i).widget()
            if widget is None:
                continue
            shown.extend(label.text() for label in widget.findChildren(QtWidgets.QLabel))
        blob = " ".join(shown)

        # The Laboratory names neurons the way the Knowledge tab does, so the
        # two never describe the same synapse differently.
        self.assertIn("can see food", blob,
                      "the synapse is missing from the inspector")
        self.assertIn("kept happening together", blob,
                      "the Laboratory shows the weight but not why it is that value")
        self.assertIn("above its resting level", blob,
                      "the Laboratory shows the weight without saying what it "
                      "means for the squid")


# ---------------------------------------------------------------------------
# 6. Designer round trip
# ---------------------------------------------------------------------------
class DesignerRoundTripTests(NeuralPipelineTestCase):

    def test_designer_to_game_preserves_network_and_bindings(self):
        from src.designer_core import DesignerNeuron, DesignerConnection
        from src.designer_constants import NeuronType
        from src.brain_neuron_outputs import NeuronOutputBinding, OutputTriggerMode

        window = WINDOW.brain_window
        window.switch_to_designer_mode()
        designer = window.designer_view
        self.assertIsNotNone(designer)

        try:
            designer.design.add_neuron(
                DesignerNeuron(name="rt_neuron", neuron_type=NeuronType.HIDDEN,
                               position=(360, 360)))
            designer.design.connections.append(
                DesignerConnection("anxiety", "rt_neuron", 0.8))
            designer.outputs_panel.bindings.append(
                NeuronOutputBinding("rt_neuron", "neuron_output_boost_curiosity",
                                    60.0, OutputTriggerMode.THRESHOLD_ABOVE, 0.0))
        finally:
            window.switch_to_game_mode()

        self.addCleanup(self._drop_neuron, "rt_neuron")

        self.assertIn("rt_neuron", BRAIN.neuron_positions)
        self.assertIn("rt_neuron", BRAIN.visible_neurons,
                      "a Designer neuron that the renderer will never draw")
        self.assertEqual(BRAIN.weights.get(("anxiety", "rt_neuron")), 0.8)
        self.assertEqual(set(BRAIN.connections), set(BRAIN.weights.keys()))
        self.assertEqual(
            [(b.neuron_name, b.output_hook)
             for b in LOGIC.neuron_output_monitor.bindings
             if not b.neuron_name.startswith("act_")],
            [("rt_neuron", "neuron_output_boost_curiosity")])

    def test_round_tripped_neuron_then_controls_the_squid(self):
        """The whole point: build it in the Designer, watch it work."""
        SQUID.curiosity = 10.0
        self.add_neuron("rt_live", activation=50.0)
        BRAIN.weights[("anxiety", "rt_live")] = 1.0
        self.bind("rt_live", "neuron_output_boost_curiosity", threshold=70.0)

        for _ in range(8):
            SQUID.anxiety = 100.0
            tick()

        self.assertGreater(BRAIN.state["rt_live"], 70.0)
        self.assertGreater(SQUID.curiosity, 10.0)


# ---------------------------------------------------------------------------
# 7a. Behaviour arbitration: urge > innate food reflex > decision > wander
# ---------------------------------------------------------------------------
class BehaviourArbitrationTests(NeuralPipelineTestCase):
    """The squid is driven by the DecisionEngine, output bindings override it,
    and seeing food in the view cone is an innate reflex that needs no brain."""

    def setUp(self):
        super().setUp()
        import math
        self._prev_window = (SQUID.ui.window_width, SQUID.ui.window_height)
        SQUID.ui.window_width, SQUID.ui.window_height = 1280, 900
        self.addCleanup(lambda: setattr(SQUID.ui, "window_width", self._prev_window[0]))
        self.addCleanup(lambda: setattr(SQUID.ui, "window_height", self._prev_window[1]))
        SQUID.neural_drive = None
        SQUID.squid_x, SQUID.squid_y = 300.0, 300.0
        SQUID.squid_item.setPos(SQUID.squid_x, SQUID.squid_y)

        # These tests are about ARBITRATION - that a decision installs a drive,
        # that an urge outranks it - so the squid has to want to do something
        # in the first place. Since behaviour is read off the network now, a
        # squid whose locomotion neuron happens to sit under its threshold
        # (this BRAIN is shared, and other tests teach it things) legitimately
        # decides to do nothing, and there is no drive to arbitrate over.
        # Holding locomotion up puts the squid in the state these tests assume.
        from src.brain_constants import ACTION_NEURONS
        self._prev_actions = {name: BRAIN.state.get(name)
                              for name in ACTION_NEURONS}
        for name in ACTION_NEURONS:
            BRAIN.state[name] = 100.0 if name == 'act_move' else 0.0
        self.addCleanup(self._restore_actions)

    def _restore_actions(self):
        for name, value in self._prev_actions.items():
            if value is None:
                BRAIN.state.pop(name, None)
            else:
                BRAIN.state[name] = value

    def _place_food(self, dx=300.0, dy=0.0):
        import math
        point = (SQUID.squid_x + SQUID.squid_width / 2 + dx,
                 SQUID.squid_y + SQUID.squid_height / 2 + dy)
        SQUID.get_visible_food = lambda: [point]
        self.addCleanup(lambda: SQUID.__dict__.pop("get_visible_food", None))

        def distance():
            return math.hypot(point[0] - (SQUID.squid_x + SQUID.squid_width / 2),
                              point[1] - (SQUID.squid_y + SQUID.squid_height / 2))
        return point, distance

    # -- tier 3 -------------------------------------------------------------
    def test_decision_engine_drives_the_squid(self):
        result = LOGIC.run_decision_engine()
        self.assertIsInstance(result, str)
        drive = SQUID.get_neural_drive()
        self.assertIsNotNone(drive, "the engine made a decision but installed no drive")
        self.assertEqual(drive["priority"], SQUID.DRIVE_DECISION)

    def test_engine_decision_reaches_squid_status(self):
        SQUID.is_eating = False
        result = LOGIC.run_decision_engine()
        self.assertEqual(SQUID.status, result)

    def test_engine_is_skipped_while_a_drive_is_running(self):
        """Gives a decision time to play out instead of dithering every tick."""
        LOGIC.run_decision_engine()
        self.assertIsNotNone(SQUID.get_neural_drive())
        self.assertIsNone(LOGIC.run_decision_engine())

    # -- tier 1 -------------------------------------------------------------
    def test_urge_overrides_a_decision(self):
        LOGIC.run_decision_engine()
        self.assertEqual(SQUID.get_neural_drive()["priority"], SQUID.DRIVE_DECISION)

        LOGIC.plugin_manager.trigger_hook(
            "neuron_output_flee", neuron_name="p", activation=95.0,
            threshold=50.0, squid=SQUID, tamagotchi_logic=LOGIC)

        drive = SQUID.get_neural_drive()
        self.assertEqual(drive["action"], "flee")
        self.assertEqual(drive["priority"], SQUID.DRIVE_URGE)
        self.assertTrue(SQUID.has_urge())

    def test_a_decision_cannot_displace_a_running_urge(self):
        SQUID.set_neural_drive("flee", duration=5.0, priority=SQUID.DRIVE_URGE)
        SQUID.set_neural_drive("wander", duration=5.0, priority=SQUID.DRIVE_DECISION)
        drive = SQUID.get_neural_drive()
        self.assertEqual(drive["action"], "flee")
        self.assertEqual(drive["priority"], SQUID.DRIVE_URGE)

    def test_engine_does_not_run_while_an_urge_holds(self):
        SQUID.set_neural_drive("flee", duration=5.0, priority=SQUID.DRIVE_URGE)
        self.assertIsNone(LOGIC.run_decision_engine())

    # -- tier 2 -------------------------------------------------------------
    def test_innate_food_reflex_needs_no_brain(self):
        """No bindings, no decision - just a view cone and food."""
        SQUID.neural_drive = None
        LOGIC.neuron_output_monitor.bindings = []
        _, distance = self._place_food()
        start = distance()
        for _ in range(8):
            SQUID.move_squid()
        self.assertLess(distance(), start - 20)
        self.assertTrue(SQUID.pursuing_food)

    def test_the_squid_stops_at_its_food_at_every_speed(self):
        """A stroke longer than the way left carried it past, then back again."""
        self.addCleanup(setattr, SQUID, 'animation_speed', SQUID.animation_speed)
        for speed in (1, 2, 3):
            for dx, dy in ((45.0, 20.0), (-130.0, 60.0), (400.0, -100.0)):
                with self.subTest(speed=speed, dx=dx, dy=dy):
                    SQUID.neural_drive = None
                    SQUID.animation_speed = speed
                    SQUID.squid_x, SQUID.squid_y = 500.0, 300.0
                    _, distance = self._place_food(dx, dy)
                    for _ in range(9):
                        SQUID.move_squid()
                    self.assertLess(distance(), 2)

    def test_food_reflex_interrupts_deliberation(self):
        LOGIC.run_decision_engine()
        self.assertEqual(SQUID.get_neural_drive()["priority"], SQUID.DRIVE_DECISION)
        _, distance = self._place_food()
        start = distance()
        for _ in range(8):
            SQUID.move_squid()
        self.assertLess(distance(), start - 20,
                        "a deliberate drive suppressed the innate food reflex")

    def test_urge_overrides_even_the_food_reflex(self):
        point, distance = self._place_food()
        away = (SQUID.squid_x - 250, SQUID.squid_y)
        SQUID.set_neural_drive("seek_plant", duration=8.0, target=away,
                               priority=SQUID.DRIVE_URGE)
        start = distance()
        for _ in range(8):
            SQUID.move_squid()
        self.assertGreater(distance(), start,
                           "an irresistible urge lost to the food reflex")

    # -- tuning -------------------------------------------------------------
    def test_a_neutral_squid_does_not_choose_sleep(self):
        """The sleeping weight used to beat everything at sleepiness 50."""
        SQUID.is_sleeping = False
        SQUID.hunger, SQUID.sleepiness, SQUID.anxiety = 40.0, 50.0, 20.0
        SQUID.curiosity, SQUID.satisfaction = 60.0, 55.0
        BRAIN.update_state({"hunger": 40.0, "sleepiness": 50.0, "anxiety": 20.0,
                            "curiosity": 60.0, "satisfaction": 55.0,
                            "can_see_food": 0.0})
        SQUID.make_decision()
        weights = SQUID._decision_engine.get_decision_data()["base_weights"]
        self.assertEqual(weights["sleeping"], 0.0)
        self.assertGreater(max(weights["exploring"], weights["playing"]), 0.0)
        SQUID.is_sleeping = False

    def test_a_newborn_has_not_learned_to_rest(self):
        """Resting is not innate: a drowsy newborn keeps going until it drops.

        This used to assert the opposite, because the engine computed
        weights["sleeping"] from a formula every squid was born with. Choosing
        to rest before exhaustion is now something a squid has to learn - see
        LEARNED_ACTIONS - so a squid with nothing driving act_rest does not
        choose sleep however drowsy it is.
        """
        SQUID.is_sleeping = False
        SQUID.hunger, SQUID.sleepiness, SQUID.anxiety = 40.0, 90.0, 20.0
        SQUID.curiosity, SQUID.satisfaction = 60.0, 55.0
        BRAIN.update_state({"hunger": 40.0, "sleepiness": 90.0, "anxiety": 20.0,
                            "curiosity": 60.0, "satisfaction": 55.0,
                            "can_see_food": 0.0})
        from src.brain_constants import LEARNED_ACTIONS, INNATE_ACTION_WIRING
        self.assertIn("act_rest", LEARNED_ACTIONS)
        self.assertEqual(
            [row for row in INNATE_ACTION_WIRING if row[1] == "act_rest"], [],
            "resting must not be wired at birth")

        # This BRAIN is shared across the suite and other tests have grown
        # neurons into it, so clear anything driving act_rest to get back to
        # what a newborn actually has.
        for key in [k for k in BRAIN.weights if k[1] == "act_rest"]:
            BRAIN.weights.pop(key, None)
        BRAIN.state["act_rest"] = 0.0
        for _ in range(6):
            BRAIN.state["sleepiness"] = 90.0
            BRAIN.propagate_activations(smoothing=0.5)
        self.assertLess(float(BRAIN.state["act_rest"]), 1.0,
                        "nothing should be driving an unlearned action")

        decision = SQUID.make_decision()
        self.assertNotIn("sleep", decision.lower())
        SQUID.is_sleeping = False

    def test_a_squid_that_has_learned_to_rest_does_choose_sleep(self):
        """Once experience wires act_rest, drowsiness produces sleep."""
        SQUID.is_sleeping = False
        SQUID.sleepiness = 90.0
        BRAIN.update_state({"sleepiness": 90.0, "hunger": 40.0, "anxiety": 20.0,
                            "curiosity": 60.0, "can_see_food": 0.0})
        # What learning would build: "when I am sleepy, rest".
        BRAIN.weights[("sleepiness", "act_rest")] = 1.0
        self.addCleanup(BRAIN.weights.pop, ("sleepiness", "act_rest"), None)
        for _ in range(8):
            BRAIN.state["sleepiness"] = 90.0
            BRAIN.propagate_activations(smoothing=0.5)

        weights = self._decision_weights()
        self.assertGreater(weights["sleeping"], 0.0,
                           "a learned synapse must show up as a wish to rest")
        SQUID.is_sleeping = False

    def _decision_weights(self):
        SQUID.make_decision()
        return SQUID._decision_engine.get_decision_data()["base_weights"]

    # -- previously-missing actuators ---------------------------------------
    def test_flee_from_center_exists_and_installs_a_drive(self):
        SQUID.neural_drive = None
        SQUID.flee_from_center()
        drive = SQUID.get_neural_drive()
        self.assertIsNotNone(drive)
        self.assertEqual(drive["action"], "flee")
        self.assertTrue(SQUID.is_fleeing)

    def test_repeated_slow_movement_does_not_paralyse_the_squid(self):
        """move_slowly() used to permanently halve the squid's base speed.

        90 -> 45 -> 22 -> 11 -> 5 -> 2 -> 1 -> 0 with integer division and no
        restore, so seven "lounging" decisions left the squid unable to move
        for the rest of the session. Wiring the DecisionEngine in made that
        reachable in ordinary play.
        """
        base = SQUID.base_squid_speed
        vertical = SQUID.base_vertical_speed
        for _ in range(10):
            SQUID.move_slowly()
        self.assertEqual(SQUID.base_squid_speed, base,
                         "move_slowly permanently damaged the squid's base speed")
        self.assertEqual(SQUID.base_vertical_speed, vertical)
        self.assertAlmostEqual(SQUID.speed_multiplier(), 1.0, places=6)

    def test_erratic_movement_restores_speed(self):
        SQUID.current_speed = SQUID.base_speed
        for _ in range(5):
            SQUID.move_erratically()
        self.assertAlmostEqual(SQUID.speed_multiplier(), 1.0, places=6)

    def test_squid_delegates_throw_poop(self):
        self.assertTrue(hasattr(SQUID, "throw_poop"))
        self.assertFalse(SQUID.throw_poop("left"))  # nothing carried


# ---------------------------------------------------------------------------
# 7b. DecisionEngine - callable, but deliberately not wired (see report)
# ---------------------------------------------------------------------------
class DecisionEngineTests(NeuralPipelineTestCase):
    """The engine carried three crash bugs, each masked by the one before it.

    It is still not called by the running simulation - the neural pipeline is
    the authoritative brain -> squid path - but it must at least be callable,
    because the Decisions tab reads its trace when present.
    """

    def test_make_decision_runs_without_raising(self):
        SQUID.hunger, SQUID.curiosity, SQUID.anxiety, SQUID.sleepiness = 90.0, 20.0, 30.0, 20.0
        try:
            result = SQUID.make_decision()
        except Exception as exc:  # pragma: no cover - this is the assertion
            self.fail(f"make_decision raised {type(exc).__name__}: {exc}")
        self.assertIsInstance(result, str)

    def test_make_decision_survives_an_entirely_flat_brain(self):
        """Every drive at zero must still produce a decision, not an exception.

        (This began as a regression test for a personality-modifier table that
        divided each weight by itself and raised ZeroDivisionError on a zero.
        That table is gone - personality is innate weight now - but a squid
        with nothing going on must still decide something.)
        """
        SQUID.hunger, SQUID.curiosity, SQUID.anxiety = 0.0, 0.0, 0.0
        SQUID.sleepiness, SQUID.satisfaction = 0.0, 0.0
        result = SQUID.make_decision()
        self.assertIsInstance(result, str)
        self.assertTrue(result)
        data = SQUID._decision_engine.get_decision_data()
        for action, weight in data["base_weights"].items():
            with self.subTest(action=action):
                self.assertIsInstance(weight, float)

    def test_squid_exposes_carrying_poop(self):
        """PoopInteractionManager and DecisionEngine both read this property."""
        self.assertFalse(SQUID.carrying_poop)
        SQUID.carrying_poop = True
        self.addCleanup(setattr, SQUID, "carrying_poop", False)
        self.assertTrue(SQUID.carrying_poop)
        self.assertTrue(SQUID.is_carrying_poop)


# ---------------------------------------------------------------------------
# 7. Sensor ranges
# ---------------------------------------------------------------------------
class SensorRangeTests(NeuralPipelineTestCase):

    def test_every_sensor_stays_within_its_declared_range(self):
        from src.designer_constants import INPUT_SENSORS
        from src.brain_constants import BINARY_NEURONS

        for name, position in INPUT_SENSORS.items():
            BRAIN.neuron_positions.setdefault(name, position)
            BRAIN.state.setdefault(name, 0.0)
            self.addCleanup(BRAIN.neuron_positions.pop, name, None)
        BRAIN.excluded_neurons = [n for n in BRAIN.excluded_neurons
                                  if n not in INPUT_SENSORS]
        tick(2)

        values = LOGIC.brain_hooks.get_input_neuron_values()
        for name, value in values.items():
            with self.subTest(sensor=name):
                self.assertGreaterEqual(value, 0.0)
                self.assertLessEqual(value, 100.0)
                if name in BINARY_NEURONS:
                    self.assertIn(value, (0.0, 100.0))

    def test_analogue_sensors_are_not_quantised_into_the_state(self):
        """external_stimulus / threat_level must keep their gradient."""
        from src.brain_constants import ANALOGUE_SENSORS, BINARY_NEURONS
        for name in ANALOGUE_SENSORS:
            with self.subTest(sensor=name):
                self.assertNotIn(name, BINARY_NEURONS)

        BRAIN.neuron_positions.setdefault("external_stimulus", (50, 250))
        self.addCleanup(BRAIN.neuron_positions.pop, "external_stimulus", None)
        BRAIN.update_state({"external_stimulus": 37.5})
        self.assertAlmostEqual(BRAIN.state["external_stimulus"], 37.5, places=3)

    def test_boolean_state_is_stored_on_the_zero_to_one_hundred_scale(self):
        """A percent threshold in the Designer must be crossable."""
        BRAIN.update_state({"is_sleeping": True})
        self.assertEqual(BRAIN.state["is_sleeping"], 100.0)
        BRAIN.update_state({"is_sleeping": False})
        self.assertEqual(BRAIN.state["is_sleeping"], 0.0)

    def test_binary_definition_has_a_single_source(self):
        from src.brain_constants import BINARY_NEURONS as CANON
        from src.designer_constants import BINARY_NEURONS as VIA_DESIGNER
        self.assertIs(CANON, VIA_DESIGNER)
        for name in CANON:
            self.assertTrue(BRAIN.is_binary_neuron(name))


if __name__ == "__main__":
    unittest.main()




def newborn_weights():
    """Exactly the synapses a squid hatches with.

    Built from the innate tables rather than read off the shared BRAIN, which
    other tests in this file have taught things - so these tests are about the
    structure a squid is BORN with, not about whatever the module-level brain
    happens to have learned by the time they run.
    """
    from src.brain_constants import (INNATE_CONNECTIONS, INNATE_ACTION_WIRING,
                                     action_competition_wiring)
    rows = (tuple(INNATE_CONNECTIONS) + tuple(INNATE_ACTION_WIRING)
            + action_competition_wiring())
    return {(source, target): float(weight) for source, target, weight in rows}


def settle_newborn(sensors, ticks=25, weights=None):
    """Run a newborn network to rest under a fixed set of sensor readings."""
    from src.brain_constants import (ACTION_NEURONS, newborn_neurons,
                                     action_resting_level, CORE_STAT_NEURONS)
    from src.propagation import propagate, BASELINE

    weights = newborn_weights() if weights is None else weights
    state = {}
    for name in newborn_neurons():
        if name in ACTION_NEURONS:
            state[name] = action_resting_level(name)
        elif name in CORE_STAT_NEURONS:
            state[name] = BASELINE
        else:
            state[name] = 0.0
    targets = list(ACTION_NEURONS)
    for _ in range(ticks):
        state.update(sensors)
        propagate(state, weights, targets, smoothing=0.5)
    return {name: float(state[name]) for name in ACTION_NEURONS}


# ===========================================================================
# Innate behaviour: what a squid is born knowing, and what it has to learn
# ===========================================================================
class InnateBehaviourTests(unittest.TestCase):
    """Behaviour comes off the network, and only three reflexes are innate."""

    def setUp(self):
        from src.brain_constants import ACTION_NEURONS, action_resting_level
        self._actions = ACTION_NEURONS
        self._rest = action_resting_level
        self._saved = {n: BRAIN.state.get(n) for n in ACTION_NEURONS}

    def tearDown(self):
        for name, value in self._saved.items():
            if value is None:
                BRAIN.state.pop(name, None)
            else:
                BRAIN.state[name] = value

    def _settle(self, sensors, ticks=25):
        return settle_newborn(sensors, ticks)

    def test_the_squid_is_born_able_to_move_eat_and_flee_and_nothing_else(self):
        from src.brain_constants import (INNATE_ACTION_WIRING, LEARNED_ACTIONS,
                                         ACTION_NEURONS)
        driven = {target for _src, target, _w in INNATE_ACTION_WIRING}
        self.assertEqual(
            driven,
            {"act_move", "act_eat", "act_flee", "act_ink", "act_collapse"},
            "innate: locomotion, the food prior, the startle reflexes and the "
            "homeostatic collapse - and nothing else")
        self.assertEqual(set(LEARNED_ACTIONS),
                         set(ACTION_NEURONS) - driven,
                         "everything else must be learned")

    def test_seeing_food_is_enough_to_swim_towards_it(self):
        """The reflex the squid is born with: food in sight, go to it."""
        from src.brain_constants import ACTION_THRESHOLDS
        acts = self._settle({"can_see_food": 100.0, "hunger": 50.0,
                             "is_startled": 0.0, "threat_level": 5.0,
                             "is_sleeping": 0.0})
        self.assertGreaterEqual(acts["act_eat"], ACTION_THRESHOLDS["act_eat"],
                                "a newborn that can see food does not go to it")

    def test_a_full_squid_ignores_food_it_can_see(self):
        from src.brain_constants import ACTION_THRESHOLDS
        acts = self._settle({"can_see_food": 100.0, "hunger": 0.0,
                             "is_startled": 0.0, "threat_level": 5.0,
                             "is_sleeping": 0.0})
        self.assertLess(acts["act_eat"], ACTION_THRESHOLDS["act_eat"],
                        "hunger is supposed to modulate the reflex")

    def test_being_startled_drives_both_flight_and_the_ink_reflex(self):
        from src.brain_constants import ACTION_THRESHOLDS
        acts = self._settle({"can_see_food": 0.0, "hunger": 40.0,
                             "is_startled": 100.0, "threat_level": 80.0,
                             "is_sleeping": 0.0})
        self.assertGreaterEqual(acts["act_flee"], ACTION_THRESHOLDS["act_flee"])
        self.assertGreaterEqual(acts["act_ink"], ACTION_THRESHOLDS["act_ink"],
                                "the ink reflex must be reachable at all")

    def test_act_ink_firing_always_inks(self):
        """Whether a squid inks is its network's alone: no dice, no cooldown."""
        from src.brain_constants import innate_bindings
        ink = [row for row in innate_bindings() if row[0] == "act_ink"]
        self.assertEqual(len(ink), 1)
        self.assertEqual(ink[0][4], 1.0, "every firing of act_ink inks")
        self.assertEqual(ink[0][3], 0.0, "no cooldown swallows a firing")

    def test_a_reflex_binding_honours_its_probability(self):
        from src.brain_neuron_outputs import NeuronOutputBinding, OutputTriggerMode

        fired = []

        class PM:
            hooks = {}
            core_subscribers = set()
            def register_hook(self, name): self.hooks.setdefault(name, [])
            def subscribe_to_hook(self, *a): return True
            def trigger_hook(self, name, **kw): fired.append(name)

        class Stub:
            plugin_manager = PM()
            squid = None
            debug_mode = False

        monitor = LOGIC.neuron_output_monitor
        real_pm, monitor.logic = monitor.logic, Stub()
        real_bindings = monitor.bindings
        monitor.bindings = [NeuronOutputBinding(
            neuron_name="probe", output_hook="neuron_output_ink_cloud",
            threshold=50.0, trigger_mode=OutputTriggerMode.THRESHOLD_RISING,
            cooldown=0.0, probability=0.35)]
        try:
            clock = 0.0
            for _ in range(2000):
                monitor._evaluate({"probe": 0.0}, current_time=clock); clock += 1
                monitor._evaluate({"probe": 90.0}, current_time=clock); clock += 1
        finally:
            monitor.bindings = real_bindings
            monitor.logic = real_pm

        rate = len(fired) / 2000.0
        self.assertGreater(rate, 0.28, f"fired far too rarely ({rate:.0%})")
        self.assertLess(rate, 0.42, f"fired far too often ({rate:.0%})")

    def test_an_unlearned_action_never_reaches_its_threshold_on_its_own(self):
        from src.brain_constants import LEARNED_ACTIONS, ACTION_THRESHOLDS
        acts = self._settle({"can_see_food": 100.0, "hunger": 90.0,
                             "is_startled": 100.0, "threat_level": 90.0,
                             "anxiety": 95.0, "sleepiness": 95.0,
                             "is_sleeping": 0.0})
        for name in LEARNED_ACTIONS:
            with self.subTest(action=name):
                self.assertLess(acts[name], ACTION_THRESHOLDS[name],
                                "an action nothing drives must stay silent, "
                                "however extreme the squid's situation")

    def test_an_unlearned_action_is_not_treated_as_a_broken_neuron(self):
        """The brain must not 'rescue' a capability the squid has to earn."""
        from src.brain_constants import LEARNED_ACTIONS
        for name in LEARNED_ACTIONS:
            for key in [k for k in BRAIN.weights if k[1] == name or k[0] == name]:
                BRAIN.weights.pop(key, None)
        orphans = BRAIN.find_orphan_neurons()
        for name in LEARNED_ACTIONS:
            with self.subTest(action=name):
                self.assertNotIn(name, orphans)

    def test_a_learned_synapse_changes_what_the_squid_does(self):
        """The whole point: learning reaches behaviour, because it IS behaviour."""
        from src.brain_constants import ACTION_THRESHOLDS
        situation = {"can_see_food": 0.0, "hunger": 40.0, "is_startled": 0.0,
                     "threat_level": 5.0, "anxiety": 90.0, "is_sleeping": 0.0,
                     "curiosity": 50.0}
        before = settle_newborn(situation)
        self.assertLess(before["act_shelter"], ACTION_THRESHOLDS["act_shelter"],
                        "sheltering is supposed to be unavailable at birth")

        # What experience would build: "when I am anxious, find a plant."
        learned = newborn_weights()
        learned[("anxiety", "act_shelter")] = 1.0
        after = settle_newborn(situation, weights=learned)
        self.assertGreater(after["act_shelter"], before["act_shelter"],
                           "wiring a synapse did not change the behaviour")
        self.assertGreaterEqual(after["act_shelter"],
                                ACTION_THRESHOLDS["act_shelter"],
                                "a learned pathway did not make the behaviour "
                                "available")

    def test_personality_is_stored_as_innate_weight_not_a_decision_rule(self):
        from src.brain_constants import INNATE_PERSONALITY_BIAS
        from src.personality import Personality
        for personality in Personality:
            with self.subTest(personality=personality.value):
                self.assertIn(personality.value, INNATE_PERSONALITY_BIAS)
        engine_source = open("src/decision_engine.py").read()
        self.assertNotIn("Personality.TIMID", engine_source,
                         "the engine is branching on personality again")


# ===========================================================================
# Debug-menu exports
# ===========================================================================
class MemoryExportTests(unittest.TestCase):
    """Exporting memories must export the memories."""

    def _export(self, squid, mode, directory):
        from src.ui import Ui

        messages = []

        class Stub:
            tamagotchi_logic = type("L", (), {"squid": squid})()
            show_message = lambda self, m: messages.append(m)
            _exports_timestamp = Ui._exports_timestamp
            export_memory = Ui.export_memory

            def _get_exports_dir(self):
                os.makedirs(directory, exist_ok=True)
                return directory

        Stub().export_memory(mode)
        return messages

    def test_exported_memories_are_the_squids_actual_memories(self):
        """This wrote {"stm": null, "ltm": null}: it looked for the memories on
        the squid, but they live on its MemoryManager."""
        from src.memory_manager import MemoryManager

        manager = MemoryManager()
        manager.short_term_memory = [
            {"category": "food", "key": "ate_sushi", "value": "tasty",
             "timestamp": 1.0, "importance": 2}]
        manager.long_term_memory = [
            {"category": "behaviour", "key": "ink_cloud", "value": "Ink Cloud!"}]
        squid = type("S", (), {"memory_manager": manager})()

        with tempfile.TemporaryDirectory() as directory:
            self._export(squid, "all", directory)
            written = [f for f in os.listdir(directory) if f.startswith("memory_all_")]
            self.assertEqual(len(written), 1, "no combined export was written")
            with open(os.path.join(directory, written[0])) as handle:
                payload = json.load(handle)

        self.assertIsNotNone(payload["stm"], "short-term memory exported as null")
        self.assertIsNotNone(payload["ltm"], "long-term memory exported as null")
        self.assertEqual(payload["stm"][0]["key"], "ate_sushi")
        self.assertEqual(payload["ltm"][0]["key"], "ink_cloud")

    def test_the_separate_stm_and_ltm_files_are_written_too(self):
        from src.memory_manager import MemoryManager

        manager = MemoryManager()
        manager.short_term_memory = [{"category": "food", "key": "a",
                                      "value": 1, "timestamp": 1.0}]
        manager.long_term_memory = [{"category": "x", "key": "b", "value": 2}]
        squid = type("S", (), {"memory_manager": manager})()

        with tempfile.TemporaryDirectory() as directory:
            self._export(squid, "stm", directory)
            self._export(squid, "ltm", directory)
            names = os.listdir(directory)

        self.assertTrue(any(n.startswith("memory_stm_") for n in names))
        self.assertTrue(any(n.startswith("memory_ltm_") for n in names))

    def test_an_empty_memory_store_still_exports_a_file(self):
        """'This squid remembers nothing' is an answer, not a failure."""
        from src.memory_manager import MemoryManager

        manager = MemoryManager()
        manager.short_term_memory = []
        manager.long_term_memory = []
        squid = type("S", (), {"memory_manager": manager})()

        with tempfile.TemporaryDirectory() as directory:
            self._export(squid, "all", directory)
            written = [f for f in os.listdir(directory) if f.startswith("memory_all_")]
            self.assertEqual(len(written), 1)
            with open(os.path.join(directory, written[0])) as handle:
                payload = json.load(handle)
        self.assertEqual(payload, {"stm": [], "ltm": []})

    def test_a_squid_with_no_memory_store_says_so_instead_of_claiming_success(self):
        squid = type("S", (), {})()
        with tempfile.TemporaryDirectory() as directory:
            messages = self._export(squid, "all", directory)
            self.assertEqual(os.listdir(directory), [])
        self.assertTrue(any("No memories" in m for m in messages),
                        f"reported success with nothing exported: {messages}")


class ActionCompetitionTests(unittest.TestCase):
    """Behaviour is neural activity competing, not a comparison made outside."""

    def setUp(self):
        from src.brain_constants import ACTION_NEURONS, action_resting_level
        self._actions = ACTION_NEURONS
        self._rest = action_resting_level
        self._saved = {n: BRAIN.state.get(n) for n in ACTION_NEURONS}

    def tearDown(self):
        for name, value in self._saved.items():
            if value is None:
                BRAIN.state.pop(name, None)
            else:
                BRAIN.state[name] = value

    def _settle(self, sensors, ticks=25):
        return settle_newborn(sensors, ticks)

    def test_action_neurons_actually_inhibit_one_another(self):
        from src.brain_constants import action_competition_wiring
        wiring = action_competition_wiring()
        self.assertTrue(wiring, "there is no competition between actions")
        for source, target, weight in wiring:
            with self.subTest(synapse=(source, target)):
                self.assertLess(weight, 0.0, "competition must be inhibitory")

    def test_a_strong_urge_suppresses_a_weaker_rival(self):
        """The measurable form of competition."""
        calm = {"can_see_food": 100.0, "hunger": 60.0, "is_startled": 0.0,
                "threat_level": 5.0, "anxiety": 20.0, "is_sleeping": 0.0}
        alone = self._settle(calm)["act_eat"]
        contested = self._settle({**calm, "is_startled": 100.0,
                                  "threat_level": 90.0})["act_eat"]
        self.assertLess(contested, alone,
                        "a frightened squid's appetite was not suppressed by "
                        "its own flight response")

    def test_danger_beats_appetite(self):
        from src.brain_constants import ACTION_THRESHOLDS
        acts = self._settle({"can_see_food": 100.0, "hunger": 95.0,
                             "is_startled": 100.0, "threat_level": 90.0,
                             "anxiety": 60.0, "is_sleeping": 0.0})
        self.assertGreater(acts["act_flee"] - ACTION_THRESHOLDS["act_flee"],
                           acts["act_eat"] - ACTION_THRESHOLDS["act_eat"],
                           "a startled squid preferred dinner to escaping")

    def test_any_real_urge_suppresses_idle_swimming(self):
        """Locomotion is inhibited by the others and inhibits none of them -
        which is what makes swimming the thing a squid does when nothing else
        is worth doing, without anything declaring it a fallback."""
        idle = self._settle({"can_see_food": 0.0, "hunger": 30.0,
                             "is_startled": 0.0, "threat_level": 5.0,
                             "anxiety": 20.0, "is_sleeping": 0.0})
        busy = self._settle({"can_see_food": 100.0, "hunger": 90.0,
                             "is_startled": 0.0, "threat_level": 5.0,
                             "anxiety": 20.0, "is_sleeping": 0.0})
        self.assertLess(busy["act_move"], idle["act_move"])

    def test_the_competition_settles_instead_of_oscillating(self):
        """Mutual inhibition is feedback; feedback can ring."""
        sensors = {"can_see_food": 100.0, "hunger": 90.0, "is_startled": 100.0,
                   "threat_level": 90.0, "anxiety": 80.0, "is_sleeping": 0.0}
        for name in self._actions:
            BRAIN.state[name] = self._rest(name)
        history = []
        for _ in range(40):
            BRAIN.state.update(sensors)
            BRAIN.propagate_activations(smoothing=0.5)
            history.append({n: float(BRAIN.state[n]) for n in self._actions})
        tail = history[-10:]
        for name in self._actions:
            swing = max(t[name] for t in tail) - min(t[name] for t in tail)
            with self.subTest(neuron=name):
                self.assertLess(swing, 1.0,
                                f"{name} is still oscillating after 40 ticks")


class InnatePathwayShapeTests(unittest.TestCase):
    """The innate structure is pathways, not rules."""

    def test_the_engine_contains_no_stimulus_to_action_rules(self):
        """make_decision must not branch on physiology.

        Read off the function's own body rather than the whole file, so the
        class docstring - which explains the rules this replaced, and so
        quotes them - cannot trip it.
        """
        import inspect
        from src.decision_engine import DecisionEngine

        body = inspect.getsource(DecisionEngine.make_decision)
        code = "".join(line for line in body.splitlines(keepends=True)
                       if not line.lstrip().startswith("#"))
        for forbidden in ("sleepiness", "is_sleeping", "go_to_sleep"):
            with self.subTest(rule=forbidden):
                self.assertNotIn(forbidden, code,
                                 "a physiology rule has come back into the "
                                 "decision engine; it belongs in the network")

    def test_sleep_is_gated_by_inhibition_rather_than_by_a_branch(self):
        from src.brain_constants import INNATE_ACTION_WIRING
        gating = [row for row in INNATE_ACTION_WIRING if row[0] == "is_sleeping"]
        self.assertTrue(gating, "nothing in the network notices being asleep")
        for _source, _target, weight in gating:
            self.assertLess(weight, 0.0)

    def test_exhaustion_is_a_homeostatic_pathway_not_a_threshold_check(self):
        from src.brain_constants import INNATE_ACTION_WIRING
        drive = [row for row in INNATE_ACTION_WIRING
                 if row[0] == "sleepiness" and row[1] == "act_collapse"]
        self.assertEqual(len(drive), 1,
                         "collapsing from exhaustion is not wired as a drive")
        self.assertGreater(drive[0][2], 0.0)

    def test_choosing_to_rest_is_still_something_to_be_learned(self):
        from src.brain_constants import LEARNED_ACTIONS, INNATE_ACTION_WIRING
        self.assertIn("act_rest", LEARNED_ACTIONS)
        self.assertEqual([r for r in INNATE_ACTION_WIRING if r[1] == "act_rest"],
                         [])

    def test_every_innate_synapse_is_an_ordinary_recorded_synapse(self):
        """An instinct has to be something plasticity can reach."""
        from src.brain_constants import INNATE_ACTION_WIRING
        for source, target, _weight in INNATE_ACTION_WIRING:
            with self.subTest(synapse=(source, target)):
                self.assertIn((source, target), BRAIN.weights)
