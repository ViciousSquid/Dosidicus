"""New Game and hatching, against the real main window.

An egg hatching IS a new game - the same sequence as starting with no save -
so the two are tested together, through MainWindow itself:

  * the starter egg still hatches the way it always has;
  * New Game deletes BOTH of the squid's save files, clears the squid's own
    memory folder (and nothing outside the game), takes the plugins down so no
    network session is left pointing at the old squid, and gives the new squid
    a newborn brain rather than the old one's learned network;
  * a parent's egg hatches through that same path, once, with no way to
    cancel it, into a squid with a new identity, a newborn brain and no
    memories - and with its own two messages.

The game runs from a temporary working directory (images and plugins linked
in), so no test touches a real squid's saves or memories.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from PyQt5 import QtGui, QtWidgets                             # noqa: E402

APP = None
WINDOW = None
MAIN = None
_TMPDIR = None
_PREV_CWD = None

VISITOR_UUID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


class YesBox:
    """TimedMessageBox, answered Yes."""

    def __init__(self, *args, **kwargs):
        pass

    def exec_(self):
        return 0

    def get_result(self):
        return QtWidgets.QMessageBox.Yes


def setUpModule():
    global APP, WINDOW, MAIN, _TMPDIR, _PREV_CWD
    _PREV_CWD = os.getcwd()
    _TMPDIR = tempfile.TemporaryDirectory(prefix="dosidicus-newgame-")
    for name in ("images", "plugins"):
        os.symlink(os.path.join(_REPO_ROOT, name), os.path.join(_TMPDIR.name, name))
    os.chdir(_TMPDIR.name)

    APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    for name in ("question", "information", "critical", "warning"):
        setattr(QtWidgets.QMessageBox, name, staticmethod(lambda *a, **k: 0))
    QtWidgets.QDialog.exec_ = lambda self: 0

    import importlib.util
    spec = importlib.util.spec_from_file_location('dosidicus_desktop_main_test',
                                                os.path.join(_REPO_ROOT, 'main.py'))
    main_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(main_module)
    MAIN = main_module
    main_module.TimedMessageBox = YesBox
    WINDOW = main_module.MainWindow(specified_personality=None, debug_mode=False)
    if hasattr(WINDOW.brain_window, "hebbian_timer"):
        WINDOW.brain_window.hebbian_timer.stop()


def tearDownModule():
    brain = getattr(getattr(WINDOW, 'brain_window', None), 'brain_widget', None)
    try:
        if WINDOW is not None and WINDOW.tamagotchi_logic is not None:
            WINDOW.tamagotchi_logic.stop()
        if brain is not None:
            brain.stop_worker()
            brain._cleanup_render_worker()
    except Exception:
        pass
    for timer_name in ('neurogenesis_timer', 'animation_timer', '_render_timer',
                       '_brain_export_timer', '_link_fade_timer'):
        timer = getattr(brain, timer_name, None) if brain is not None else None
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
    if WINDOW is not None:
        WINDOW._cancel_game_callbacks()
        WINDOW.plugin_manager.unload_all_plugins()
        WINDOW.squid.retire()
        WINDOW.splash.timer.stop()
        WINDOW.brain_window.deleteLater()
        WINDOW.deleteLater()
    os.chdir(_PREV_CWD)
    _TMPDIR.cleanup()


# ---------------------------------------------------------------------------
def save_files_for(squid_uuid):
    """Where the live SaveManager keeps this squid's manual save and autosave.

    Asked of the manager rather than assumed: another test module may have
    pointed SaveManager somewhere else for the whole run.
    """
    manager = WINDOW.tamagotchi_logic.save_manager
    return [manager._get_save_path_for_uuid(str(squid_uuid), is_autosave=False),
            manager._get_save_path_for_uuid(str(squid_uuid), is_autosave=True)]


def give_the_squid_a_past():
    """A squid that has lived: saved twice, remembered things, learned and grown."""
    logic = WINDOW.tamagotchi_logic
    squid = WINDOW.squid
    brain = WINDOW.brain_window.brain_widget
    squid.memory_manager.add_short_term_memory('food', 'parent_meal', 'Ate well')
    innate_pair = next(iter(brain.weights))
    innate_value = brain.weights[innate_pair]
    brain.weights[innate_pair] = 0.987 if innate_value != 0.987 else 0.5
    brain.neuron_positions['parent_grown_neuron'] = (900, 900)
    brain.state['parent_grown_neuron'] = 42.0
    brain.weights[('hunger', 'parent_grown_neuron')] = 0.6
    logic.save_game()
    logic.save_game(is_autosave=True)
    for path in save_files_for(squid.uuid):
        assert os.path.exists(path), path
    return innate_pair, innate_value


def headstones():
    return [item for item in WINDOW.user_interface.scene.items()
            if getattr(item, 'is_headstone', False)]


class Recorder:
    def __init__(self):
        self.messages = []

    def __call__(self, message):
        self.messages.append(message)


def assert_newborn(test, parent_uuid, innate_pair, innate_value,
                   parent_value=None, parent_name=None):
    squid = WINDOW.squid
    brain = WINDOW.brain_window.brain_widget
    test.assertIs(WINDOW.tamagotchi_logic.squid, squid)
    test.assertNotEqual(str(squid.uuid), str(parent_uuid))
    test.assertEqual(squid.lifecycle.stage, 'living')
    test.assertIsNone(squid.lifecycle.egg)
    if parent_value is None:
        # A newborn brain: the innate value back - nothing of the previous
        # squid's network.
        test.assertEqual(brain.weights[innate_pair], innate_value)
    else:
        # An egg's hatchling inherits half of its parent's weights between
        # newborn neurons (src/inheritance.py): this one is the newborn's, or
        # the parent's, perhaps a little mutated - and each inherited synapse
        # says whose it was.
        value = brain.weights[innate_pair]
        test.assertTrue(abs(value - innate_value) < 1e-9
                        or abs(value - parent_value) <= 0.1 + 1e-9, value)
        inherited = squid.lineage['inherited']
        test.assertTrue(inherited, "a hatchling inherits half its parent's weights")
        test.assertTrue(all(gene['parent'] == parent_name for gene in inherited))
        # The brain records the ones that changed it: none, now and then, when
        # every weight handed down is the one a newborn has anyway.
        changed = [e for e in brain.ledger._recent if e.mechanism == 'inheritance']
        test.assertTrue(all(e.detail['parent'] == parent_name for e in changed))
    # The grown neuron and its learned synapse are gone: no grown neuron is
    # ever inherited.
    test.assertNotIn('parent_grown_neuron', brain.neuron_positions)
    test.assertNotIn('parent_grown_neuron', brain.state)
    test.assertNotIn(('hunger', 'parent_grown_neuron'), brain.weights)
    test.assertFalse(any('parent_grown_neuron' in key for key in brain.weights))
    # No memories carried over, in the squid or on disk.
    test.assertEqual(squid.memory_manager.short_term_memory, [])
    test.assertEqual(squid.memory_manager.long_term_memory, [])
    for path in save_files_for(parent_uuid):
        test.assertFalse(os.path.exists(path), path)


# ===========================================================================
class StarterEggTests(unittest.TestCase):
    """Runs first: the window was booted with no save."""

    def test_1_the_starter_egg_hatches_as_it_always_has(self):
        self.assertIsNotNone(WINDOW.squid)
        self.assertEqual(WINDOW.squid.lifecycle.stage, 'living')
        recorder = Recorder()
        with mock.patch.object(WINDOW.user_interface, 'show_message', recorder):
            WINDOW.splash.second_frame.emit()
        self.assertEqual(recorder.messages, ["Squid is hatching!"])


class NewGameTests(unittest.TestCase):

    def test_2_new_game_starts_a_newborn_and_leaves_nothing_behind(self):
        parent_uuid = WINDOW.squid.uuid
        innate_pair, innate_value = give_the_squid_a_past()

        class FakeNetworkPlugin:
            shut_down = 0

            def shutdown(self):
                FakeNetworkPlugin.shut_down += 1

        WINDOW.plugin_manager.plugins['fakenet'] = {'instance': FakeNetworkPlugin()}
        removed = []
        real_rmtree = shutil.rmtree

        def recording_rmtree(path, *args, **kwargs):
            removed.append(os.path.abspath(path))
            return real_rmtree(path, *args, **kwargs)

        recorder = Recorder()
        with mock.patch.object(shutil, 'rmtree', recording_rmtree):
            WINDOW.start_new_game()
        with mock.patch.object(WINDOW.user_interface, 'show_message', recorder):
            WINDOW.splash.second_frame.emit()

        assert_newborn(self, parent_uuid, innate_pair, innate_value)
        # The plugins came down - for multiplayer, that is the network reset.
        self.assertEqual(FakeNetworkPlugin.shut_down, 1)
        self.assertNotIn('fakenet', WINDOW.plugin_manager.plugins)
        # Only the game's own memory folder was cleared - never the folder
        # above the game, which is where the old path pointed.
        self.assertEqual(removed, [os.path.abspath('_memory')])
        above_the_game = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(MAIN.__file__))), '_memory')
        self.assertNotIn(os.path.abspath(above_the_game), removed)
        # A starter egg, so its own message.
        self.assertEqual(recorder.messages, ["Squid is hatching!"])

    def test_2b_with_growing_off_a_new_squid_is_full_size_from_the_start(self):
        """The squid is made before the game that holds its settings."""
        from src.config_manager import ConfigManager
        for off in ({'hatchling_size': 1.0}, {'growing_seconds': 0.0}):
            settings = dict(WINDOW.tamagotchi_logic.config_manager.get_lifecycle_config(), **off)
            with self.subTest(off), mock.patch.object(
                    ConfigManager, 'get_lifecycle_config', lambda _self: dict(settings)):
                WINDOW.start_new_game()
                squid = WINDOW.squid
                self.assertAlmostEqual(squid.squid_width, squid.grown_width, delta=1)
                self.assertEqual(squid.squid_item.pixmap().width(), squid.current_image().width())
                self.assertEqual((squid.squid_x, squid.squid_y), (squid.center_x, squid.center_y))
                squid.grow()
                self.assertEqual((squid.squid_x, squid.squid_y), (squid.center_x, squid.center_y))


class HatchTests(unittest.TestCase):

    def test_3_a_parents_egg_hatches_once_into_a_new_squid(self):
        logic = WINDOW.tamagotchi_logic
        parent = WINDOW.squid
        parent_uuid = parent.uuid
        innate_pair, innate_value = give_the_squid_a_past()
        parent_value = WINDOW.brain_window.brain_widget.weights[innate_pair]

        self.assertTrue(logic.record_reproduction("visit1-mate", VISITOR_UUID, "Mate"))
        # The parent's half of the hatchling's weights went into the egg.
        self.assertEqual(list(parent.lifecycle.egg_genes), [parent.name])
        eggs = [i for i in WINDOW.user_interface.scene.items()
                if getattr(i, 'category', '') == 'egg']
        self.assertEqual(len(eggs), 1)

        # Starvation's last tick: the parent dies through the ordinary update.
        parent.is_sleeping = False
        parent.hunger, parent.health = 100.0, 0.05
        death_messages = Recorder()
        with mock.patch.object(WINDOW.user_interface, 'show_message', death_messages):
            logic.update_statistics()
        self.assertTrue(parent.lifecycle.is_dead)
        # The death is CIRCLE OF LIFE - and the news of it is not replaced by
        # the trophy the achievement shows.
        achievements = WINDOW.plugin_manager.plugins['achievements']['instance']
        self.assertIn('circle_of_life', achievements.unlocked)
        self.assertEqual(death_messages.messages[-1], f"{parent.name} has died.")

        recorder = Recorder()
        transition_frames = []
        begin_new_life = WINDOW._begin_new_life
        def observe_reset(*args, **kwargs):
            cover = WINDOW._hatch_cover
            before = cover.grab().toImage()
            starter = MAIN.SplashScreen(WINDOW)
            self.assertEqual(before, starter.grab().toImage(),
                             'handoff must use the exact first frame of a new game')
            starter.deleteLater()
            begin_new_life(*args, **kwargs)
            self.assertIs(WINDOW.splash, cover)
            after = WINDOW.splash.grab().toImage()
            self.assertEqual(before, after, 'egg/new-game handoff must be pixel-identical')
            transition_frames.append(after)
        with mock.patch.object(WINDOW.user_interface, 'show_message', recorder):
            # What the death's timer calls. No dialog can intervene: the
            # TimedMessageBox is never constructed on this path.
            with mock.patch.object(MAIN, 'TimedMessageBox',
                                   side_effect=AssertionError("no dialogs")), \
                 mock.patch.object(WINDOW, '_begin_new_life', side_effect=observe_reset):
                self.assertTrue(logic.begin_egg_hatching())
            WINDOW.splash.second_frame.emit()
            WINDOW.splash.finished.emit()

        self.assertIsNot(WINDOW.squid, parent)
        self.assertEqual(len(transition_frames), 1)
        assert_newborn(self, parent_uuid, innate_pair, innate_value,
                       parent_value=parent_value, parent_name=parent.name)
        self.assertIn("An egg is hatching!", recorder.messages)
        self.assertIn("A squid has hatched and you must look after him.",
                      recorder.messages)
        self.assertNotIn("Squid is hatching!", recorder.messages)
        # The egg completed: gone from the tank, and the hatchling - not the
        # parent - is what is saved now.
        self.assertEqual([i for i in WINDOW.user_interface.scene.items()
                          if getattr(i, 'category', '') == 'egg'], [])
        self.assertTrue(os.path.exists(save_files_for(WINDOW.squid.uuid)[0]))

        # It cannot hatch again: not from the old logic's timer, not by id.
        hatchling = WINDOW.squid
        self.assertFalse(logic.begin_egg_hatching())
        self.assertFalse(WINDOW.hatch_egg("visit1-mate"))
        self.assertIs(WINDOW.squid, hatchling)

        # And a restart loads the hatchling, with no egg anywhere.
        latest = WINDOW.save_manager.get_latest_save()
        self.assertIn(str(hatchling.uuid).replace('-', '_'), latest)
        loaded = WINDOW.save_manager.load_game()
        self.assertEqual(loaded['game_state']['lifecycle']['stage'], 'living')
        self.assertIsNone(loaded['game_state']['lifecycle']['egg'])

        # The parent's achievements hatch with its egg - CIRCLE OF LIFE among
        # them - into a plugin set up to follow the hatchling, and are saved.
        hatched = WINDOW.plugin_manager.plugins['achievements']
        self.assertIsNot(hatched['instance'], achievements)
        self.assertTrue(hatched['is_setup'])
        self.assertIs(hatched['instance'].squid, hatchling)
        self.assertIn('circle_of_life', hatched['instance'].unlocked)
        self.assertIn('circle_of_life', loaded['achievements']['unlocked'])

        # The parent became a headstone, which the hatchling's tank keeps.
        self.assertEqual([stone.deceased for stone in headstones()], [parent.name])
        self.assertEqual([d['deceased'] for d in loaded['game_state']['decorations']
                          if 'deceased' in d], [parent.name])


class NeglectTests(unittest.TestCase):

    def test_4_a_neglected_squid_becomes_a_headstone_and_a_new_squid_hatches(self):
        logic = WINDOW.tamagotchi_logic
        squid = WINDOW.squid
        before = [stone.deceased for stone in headstones()]
        logic.lifecycle_config['sickness_seconds'] = 1e9     # neglect alone
        squid.is_sleeping = False
        squid.hunger = 100.0
        messages = Recorder()
        with mock.patch.object(WINDOW.user_interface, 'show_message', messages):
            for _ in range(int(logic.lifecycle_config['neglect_seconds'])):
                logic.update_statistics()
        self.assertEqual(squid.lifecycle.death_cause, 'neglected')
        self.assertEqual(messages.messages[-1], f"{squid.name} has died of neglect.")
        self.assertFalse(squid.squid_item.isVisible())
        stones = headstones()
        self.assertEqual(sorted(s.deceased for s in stones), sorted(before + [squid.name]))
        for stone in stones:
            self.assertLessEqual(stone.pixmap().width(), squid.grown_width * 0.8)
            self.assertLessEqual(stone.pixmap().height(), squid.grown_height * 0.8)

        # The player cannot delete one, through the real Delete action.
        for stone in stones:
            stone.setSelected(True)
        WINDOW.user_interface.delete_selected_items()
        self.assertEqual(len(headstones()), len(stones))

        # With no egg, a new squid hatches from a fresh one - no dialog, once.
        with mock.patch.object(MAIN, 'TimedMessageBox',
                               side_effect=AssertionError("no dialogs")):
            self.assertTrue(logic.continue_after_death())
        newborn = WINDOW.squid
        self.assertIsNot(newborn, squid)
        self.assertEqual(newborn.lifecycle.stage, 'living')
        self.assertFalse(WINDOW.replace_dead_squid(str(squid.uuid)))
        self.assertIs(WINDOW.squid, newborn)
        self.assertEqual(sorted(s.deceased for s in headstones()),
                         sorted(before + [squid.name]))
        recorder = Recorder()
        with mock.patch.object(WINDOW.user_interface, 'show_message', recorder):
            WINDOW.splash.second_frame.emit()
        self.assertEqual(recorder.messages, ["Squid is hatching!"])


class EggGrowingTests(unittest.TestCase):

    def test_4a_a_dead_parents_egg_grows_into_the_very_egg_that_hatches(self):
        from PyQt5 import QtCore
        from src.lifecycle import EGG_STEPS
        from src.splash_screen import egg_box
        WINDOW.start_new_game()
        WINDOW.splash.hide()
        logic, view = WINDOW.tamagotchi_logic, WINDOW.user_interface.view
        self.assertTrue(logic.record_reproduction("visit4-mate", VISITOR_UUID, "Mate"))
        item = logic.egg_item
        laid = view.viewportTransform().mapRect(
            item.mapRectToScene(QtCore.QRectF(egg_box(item.pixmap()))))
        laid.translate(QtCore.QPointF(view.viewport().mapTo(WINDOW, QtCore.QPoint(0, 0))))

        logic._grow_egg()                   # its parent lives: another save's timer
        self.assertIsNone(getattr(logic, '_egg_growing', None))
        self.assertTrue(item.isVisible())
        with mock.patch.object(type(logic.squid.lifecycle), 'is_dead', True):
            logic._grow_egg()
        growing = logic._egg_growing
        self.addCleanup(logic._remove_egg_item)
        growing.growing.stop()
        self.assertFalse(item.isVisible())
        cover = MAIN.SplashScreen(WINDOW)
        self.addCleanup(cover.deleteLater)
        there = QtCore.QRectF(cover.egg_place(cover.frames[0], WINDOW))
        # Five steps, each as far as the last, from the laid egg to the
        # hatching one: larger every time, and nearer.
        self.assertEqual(EGG_STEPS, 5)
        for step in range(1, EGG_STEPS + 1):
            rect, share = growing.egg_rect(), step / EGG_STEPS
            self.assertAlmostEqual(rect.height(), laid.height()
                                   + (there.height() - laid.height()) * share, delta=1)
            middle = laid.center() + (there.center() - laid.center()) * share
            self.assertLess((rect.center() - middle).manhattanLength(), 1)
            if step < EGG_STEPS:
                growing.grow_to(step + 1)
        self.assertEqual(growing.egg_rect(), there)
        # And it ends as the first picture of the hatching, pixel for pixel.
        def pixels(widget):
            return widget.grab().toImage().convertToFormat(QtGui.QImage.Format_RGB32)
        self.assertEqual(pixels(growing), pixels(cover))
        # A window resized on the way is followed.
        size = WINDOW.size()
        self.addCleanup(WINDOW.resize, size)
        WINDOW.resize(size.width() + 60, size.height() + 40)
        growing.eventFilter(WINDOW, QtGui.QResizeEvent(WINDOW.size(), size))
        self.assertEqual(growing.rect(), WINDOW.rect())
        logic._remove_egg_item()
        self.assertIsNone(logic._egg_growing)


class EggStepTests(unittest.TestCase):

    def test_4a_the_egg_stands_still_between_its_steps(self):
        """The game is retro and moves once a second: nothing glides."""
        from PyQt5 import QtCore, QtTest
        from src.splash_screen import EggGrowing, SplashScreen
        growing = EggGrowing(WINDOW, SplashScreen.load_frame(1), QtCore.QRectF(20, 200, 20, 26))
        self.addCleanup(growing.end)
        seen, clock = [], QtCore.QElapsedTimer()
        clock.start()
        while clock.elapsed() < 2600:
            rect = growing.egg_rect()
            if not seen or seen[-1] != rect:
                seen.append(rect)
            QtTest.QTest.qWait(20)
        self.assertEqual(len(seen), 3)          # at 0, 1 and 2 seconds

    def test_4a_a_busy_computer_does_not_make_the_egg_late(self):
        from PyQt5 import QtCore, QtTest
        from src.splash_screen import EggGrowing, SplashScreen
        growing = EggGrowing(WINDOW, SplashScreen.load_frame(1), QtCore.QRectF(20, 200, 20, 26))
        self.addCleanup(growing.end)
        self.assertAlmostEqual(growing.share, .2)
        QtCore.QThread.msleep(2300)
        QtTest.QTest.qWait(50)
        self.assertAlmostEqual(growing.share, .6)


class NoInkBesideAnEggTests(unittest.TestCase):

    def clouds(self):
        return [item for item in WINDOW.user_interface.scene.items()
                if isinstance(item.graphicsEffect(), QtWidgets.QGraphicsOpacityEffect)
                and isinstance(item, QtWidgets.QGraphicsPixmapItem)]

    def test_4a_nobody_inks_while_an_egg_is_on_the_screen(self):
        from types import SimpleNamespace
        from PyQt5 import QtTest
        WINDOW._begin_new_life(after_death=True)
        logic, squid = WINDOW.tamagotchi_logic, WINDOW.squid
        self.assertTrue(logic.egg_on_screen())                  # hatching
        self.assertFalse(logic.create_ink_cloud())
        WINDOW.splash.end_animation()
        self.assertFalse(logic.egg_on_screen())
        self.assertTrue(logic.create_ink_cloud())               # hatched: it can
        self.assertEqual(len(self.clouds()), 1)
        for _ in range(14):                                     # a great deal of it
            logic.create_ink_cloud()
        self.assertEqual(len(self.clouds()), 15)

        self.assertTrue(logic.record_reproduction("ink-mate", VISITOR_UUID, "Mate"))
        QtTest.QTest.qWait(900)
        self.assertEqual(self.clouds(), [])                     # and what was there went
        self.assertEqual(logic._ink_fading, [])
        inked = squid.statistics.ink_clouds_created
        logic.initial_startle_allowed = True
        with mock.patch("random.random", return_value=0.0):
            logic.startle_squid(source="incoming_rock")
            squid.is_sleeping = True
            squid.startle_awake()
        logic.ink_visitor(SimpleNamespace(x=100., y=100.))
        logic.neuron_output_monitor._handle_ink_cloud('act_ink', 100., squid)
        self.assertEqual(self.clouds(), [])
        self.assertEqual(squid.statistics.ink_clouds_created, inked)
        self.assertNotEqual(squid.status, "inking")

        squid.lifecycle.die("starved")                          # growing
        self.assertFalse(logic.create_ink_cloud())
        logic._remove_egg_item()


class SmallInkTests(unittest.TestCase):

    def test_4a_a_squid_still_growing_makes_a_small_ink_cloud(self):
        from src.lifecycle import size_at_age
        WINDOW._begin_new_life(after_death=True)
        WINDOW.splash.end_animation()
        logic, squid = WINDOW.tamagotchi_logic, WINDOW.squid

        def cloud_at(age):
            with mock.patch.object(squid.statistics, 'get_total_age_seconds', return_value=age):
                self.assertTrue(logic.create_ink_cloud())
            item = logic._ink_fading[-1][0]
            middle = item.sceneBoundingRect().center()
            self.assertAlmostEqual(middle.x(), squid.squid_x + squid.squid_width / 2, delta=2)
            self.assertAlmostEqual(middle.y(), squid.squid_y + squid.squid_height / 2, delta=2)
            return item.pixmap().width()
        newborn, half, nearly, grown, old = map(cloud_at, (0, 180, 359, 360, 99999))
        self.assertLess(newborn, half)
        self.assertLess(half, nearly)
        self.assertLessEqual(nearly, grown)
        self.assertEqual(grown, old)
        self.assertAlmostEqual(newborn / grown, size_at_age(0, logic.lifecycle_config), delta=0.02)


class CleaningTests(unittest.TestCase):

    def setUp(self):
        WINDOW._begin_new_life(after_death=True)
        WINDOW.splash.end_animation()
        self.logic, self.ui = WINDOW.tamagotchi_logic, WINDOW.user_interface

    def poops(self):
        from src.ui import ResizablePixmapItem
        return [item for item in self.ui.scene.items()
                if isinstance(item, ResizablePixmapItem) and not item.filename]

    def clean(self):
        logic = self.logic
        logic.last_clean_time = 0
        logic.clean_environment()
        logic.cleaning_timer.stop()
        while logic.cleaning_line.scene() is not None:
            logic.update_cleaning()

    def test_4a_a_clean_reaches_the_left_wall_whatever_the_window(self):
        for width in (900, 1000, 1200, 1280, 1344, 1440, 1920):
            with self.subTest(width=width), \
                    mock.patch.object(self.ui, 'window_width', width), \
                    mock.patch.object(self.logic, 'max_poop', 999):
                for x in range(50, width - 60, 20):
                    self.logic.spawn_poop(x, 300)
                self.logic.spawn_food()
                self.logic.food_items[0].setPos(55, 300)
                self.clean()
                self.assertEqual(self.poops(), [])
                self.assertEqual((self.logic.poop_items, self.logic.food_items), ([], []))

    def test_4a_poop_from_a_saved_game_can_be_cleaned(self):
        for before_3_5_1 in (False, True):
            with self.subTest(before_3_5_1=before_3_5_1):
                self.logic.spawn_poop(300, 300)
                self.logic.spawn_poop(500, 300)
                places = sorted(item.x() for item in self.logic.poop_items)
                saved = self.ui.get_decorations_data()
                if before_3_5_1:
                    for each in saved:
                        self.assertEqual(each.pop('category', None),
                                         None if each['filename'] else 'poop')
                for _ in range(2):          # a second load does not double them
                    self.ui.load_decorations_data(saved)
                    self.assertEqual(sorted(item.x() for item in self.logic.poop_items), places)
                    self.assertCountEqual(self.poops(), self.logic.poop_items)
                self.clean()
                self.assertEqual(self.poops(), [])

    def test_4a_somebodys_own_picture_of_a_poop_stays(self):
        from src.ui import ResizablePixmapItem
        picture = QtGui.QPixmap(40, 40)
        picture.fill(QtGui.QColor('red'))
        self.ui.scene.addItem(ResizablePixmapItem(picture, 'my_poop.png'))
        self.ui.load_decorations_data(self.ui.get_decorations_data())
        self.assertEqual(self.logic.poop_items, [])
        self.clean()
        kept, = [item for item in self.ui.scene.items()
                 if getattr(item, 'filename', None) == 'my_poop.png']
        self.assertEqual(kept.pixmap().toImage().pixelColor(5, 5), QtGui.QColor('red'))
        self.ui.scene.removeItem(kept)

    def test_4a_a_saved_game_loaded_from_its_file_can_be_cleaned(self):
        from src.ui import ResizablePixmapItem
        plant = next(os.path.join("images/decoration", name)
                     for name in sorted(os.listdir("images/decoration")) if 'plant' in name)
        self.ui.scene.addItem(ResizablePixmapItem(QtGui.QPixmap(plant), plant))
        self.logic.spawn_poop(400, 300)
        self.logic.save_game()
        self.logic.load_game()
        self.assertEqual(len(self.logic.poop_items), 1)
        self.clean()
        self.assertEqual(self.poops(), [])
        self.assertIn(plant, [getattr(item, 'filename', None)      # that is no poop
                              for item in self.ui.scene.items()])


class SceneClearingTests(unittest.TestCase):

    def test_4a_a_newborns_tank_keeps_its_buttons_and_its_walls(self):
        ui = WINDOW.user_interface
        WINDOW._begin_new_life(after_death=True)
        for item in [proxy for _button, proxy in ui.action_buttons] + [
                ui.rect_item, ui.cleanliness_overlay, ui.points_label]:
            self.assertIs(item.scene(), ui.scene)
            self.assertTrue(item.isVisible())

    def test_4a_a_hatchling_stays_in_its_egg_and_appears_where_it_was(self):
        WINDOW._begin_new_life(after_death=True)
        squid, logic = WINDOW.squid, WINDOW.tamagotchi_logic
        before = (squid.squid_x, squid.squid_y, squid.hunger)
        with mock.patch.object(logic, 'run_decision_engine') as decide:
            for _ in range(5):
                logic.update_simulation()
            decide.assert_not_called()
        self.assertEqual((squid.squid_x, squid.squid_y, squid.hunger), before)

        splash, view = WINDOW.splash, WINDOW.user_interface.view
        egg = splash.egg_place(splash.frames[0], WINDOW).center()
        splash.end_animation()
        self.assertFalse(squid.in_egg)
        there = view.viewport().mapTo(WINDOW, view.mapFromScene(
            squid.squid_x + squid.squid_width / 2, squid.squid_y + squid.squid_height / 2))
        self.assertLessEqual((there - egg).manhattanLength(), 3)
        with mock.patch.object(logic, 'run_decision_engine') as decide:
            logic.update_simulation()
            decide.assert_called_once()

    def test_4b_a_new_life_never_removes_a_child_item_on_its_own(self):
        """Removing a child item handed it back to Python while its parent
        still owned it, so it was deleted twice: a crash when an egg hatched
        after a visit had left items with children in the tank."""
        scene = WINDOW.user_interface.scene
        parent = QtWidgets.QGraphicsRectItem(0, 0, 10, 10)
        child = QtWidgets.QGraphicsRectItem(0, 0, 5, 5, parent)
        QtWidgets.QGraphicsRectItem(0, 0, 2, 2, child)
        scene.addItem(parent)
        removed = []
        remove = scene.removeItem
        with mock.patch.object(scene, 'removeItem',
                               side_effect=lambda item: (removed.append(item), remove(item))):
            WINDOW._begin_new_life(after_death=True)
        self.assertIn(parent, removed)
        self.assertNotIn(child, removed)
        self.assertTrue(all(item.parentItem() is None for item in removed))
        self.assertIsNone(parent.scene())

    def test_4c_the_arrow_drawn_as_a_visitor_arrives_fades_away(self):
        """Its fade timer was referred to only by the fade itself, so it was
        garbage-collected and the arrow - those child items - stayed up."""
        import gc
        import logging
        from types import SimpleNamespace
        from PyQt5 import QtCore
        from plugins.multiplayer.mp_plugin_logic import MultiplayerPlugin
        scene = QtWidgets.QGraphicsScene()
        plugin = MultiplayerPlugin()
        plugin.logger = logging.getLogger('arrow-test')
        plugin.tamagotchi_logic = SimpleNamespace(user_interface=SimpleNamespace(
            scene=scene, window_width=800, window_height=600))
        plugin._show_exit_arrow('left')
        self.assertTrue(scene.items())
        gc.collect()
        loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(2500, loop.quit)
        loop.exec_()
        self.assertEqual(scene.items(), [])


class QuitTests(unittest.TestCase):
    """Runs last: it closes the window."""

    def test_5_quitting_keeps_the_achievements_in_the_save(self):
        squid_uuid = WINDOW.squid.uuid
        instance = WINDOW.plugin_manager.plugins['achievements']['instance']
        instance.progress['quit_marker'] = 7

        WINDOW.closeEvent(QtGui.QCloseEvent())

        path = save_files_for(squid_uuid)[0]
        with zipfile.ZipFile(path) as archive:
            self.assertIn('achievements.json', archive.namelist())
            saved = json.loads(archive.read('achievements.json'))
        self.assertEqual(saved['progress']['quit_marker'], 7)
        self.assertNotIn('achievements', WINDOW.plugin_manager.plugins)


if __name__ == '__main__':
    unittest.main()
