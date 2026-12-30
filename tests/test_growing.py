"""A squid hatches small and grows for its first six minutes.

Its age gives its size (src/lifecycle.py size_at_age); the tank gives the
scale (DisplayScaling.squid_scale). These run the real drawing code against a
squid built with just enough around it to be drawn.
"""
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from PyQt5 import QtGui, QtWidgets                                  # noqa: E402

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

from src.display_scaling import DisplayScaling as D                 # noqa: E402
from src.lifecycle import DEFAULT_CONFIG, size_at_age               # noqa: E402
from src.squid import Squid                                         # noqa: E402
from src.squid_statistics import SquidStatistics                    # noqa: E402

HATCHED = DEFAULT_CONFIG['hatchling_size']
GROWN_UP = DEFAULT_CONFIG['growing_seconds']


@pytest.fixture(params=[(2880, 1920), (1920, 1080)], ids=['design screen', '1080p'])
def screen(request):
    saved = (D._scale_factor, D._ratio, D._small_screen, D._window_base)
    D.initialize(*request.param, 1.0)
    yield request.param
    D._scale_factor, D._ratio, D._small_screen, D._window_base = saved


def _squid(age_seconds=0.0, config=None):
    scene = QtWidgets.QGraphicsScene()
    squid = SimpleNamespace(
        scene=scene, ui=SimpleNamespace(window_width=1344, window_height=936), squid_item=scene.addPixmap(QtGui.QPixmap(1, 1)), squid_x=300, squid_y=200,
        squid_direction='left', current_frame=0, is_sleeping=False, tint_color=None,
        tamagotchi_logic=SimpleNamespace(lifecycle_config=config or dict(DEFAULT_CONFIG)),
        update_head_icon_positions=lambda: None)
    for name in ('load_images', 'size_share', 'fit_to_age', 'grow', 'current_image',
                 'update_squid_image'):
        setattr(squid, name, getattr(Squid, name).__get__(squid))
    squid.statistics = SquidStatistics(squid)
    _set_age(squid, age_seconds)
    squid.load_images()
    squid.update_squid_image()
    return squid


def _set_age(squid, seconds):
    squid.statistics.total_age_seconds = seconds
    squid.statistics.start_time = time.time()


def test_a_squid_grows_evenly_from_hatching_to_grown_up_and_no_further():
    assert size_at_age(0) == HATCHED < 1
    assert size_at_age(GROWN_UP / 2) == pytest.approx((HATCHED + 1) / 2)
    assert size_at_age(GROWN_UP) == size_at_age(GROWN_UP * 100) == 1
    assert size_at_age(-5) == HATCHED                       # a clock set back
    assert size_at_age(0, dict(DEFAULT_CONFIG, hatchling_size=1.0)) == 1
    at_once = dict(DEFAULT_CONFIG, growing_seconds=0.0)
    assert size_at_age(0, at_once) == size_at_age(-5, at_once) == 1


def test_it_is_full_size_after_six_minutes():
    assert size_at_age(6 * 60 - 1) < 1 == size_at_age(6 * 60)


def test_a_hatchling_is_small_and_a_grown_squid_as_large_as_ever(screen):
    hatchling, grown = _squid(0), _squid(GROWN_UP)
    full = D.points(QtGui.QPixmap(os.path.join('images', 'left1.png')).width())
    assert abs(grown.squid_width - full) <= 1
    assert abs(hatchling.squid_width - full * HATCHED) <= 1
    assert hatchling.squid_item.pixmap().width() == hatchling.squid_width
    # What is around it does not shrink with it.
    assert hatchling.ng_image.size() == grown.ng_image.size()
    assert (hatchling.grown_width, hatchling.grown_height) == (grown.grown_width, grown.grown_height)


def test_it_grows_where_it_is(screen):
    squid = _squid(0)
    middle, floor = squid.squid_x + squid.squid_width / 2, squid.squid_y + squid.squid_height
    sizes = [squid.squid_width]
    for seconds in range(5, 365, 5):        # as often as the game looks
        _set_age(squid, seconds)
        squid.grow()
        sizes.append(squid.squid_width)
        assert squid.squid_x + squid.squid_width / 2 == pytest.approx(middle)
        assert squid.squid_y + squid.squid_height == pytest.approx(floor)
        assert squid.squid_item.pixmap().width() == squid.squid_width
    assert sizes == sorted(sizes) and sizes[-1] == _squid(GROWN_UP).squid_width
    assert max(after - before for before, after in zip(sizes, sizes[1:])) <= 2


@pytest.mark.parametrize('edge', ['top', 'left', 'right', 'corner'])
def test_it_does_not_grow_out_of_the_tank(screen, edge):
    """The age timer goes on while the game is paused, and moving does not."""
    squid = _squid(0)
    right = squid.ui.window_width - 50
    squid.squid_x = {'top': 300, 'right': right - squid.squid_width}.get(edge, 50)
    squid.squid_y = 50 if edge in ('top', 'corner') else 400
    for seconds in range(5, 365, 5):
        _set_age(squid, seconds)
        squid.grow()
        assert 50 <= squid.squid_x <= right - squid.squid_width
        assert squid.squid_y >= 50
        assert (squid.squid_item.x(), squid.squid_item.y()) == (squid.squid_x, squid.squid_y)
    assert squid.squid_width == _squid(GROWN_UP).squid_width


def test_growing_does_not_pull_back_a_squid_on_its_way_out(screen):
    squid = _squid(0)
    squid.squid_x, squid.squid_y = 0, 400
    _set_age(squid, GROWN_UP)
    squid.grow()
    assert squid.squid_x == 0
    squid = _squid(0)
    squid.squid_x = squid.ui.window_width - squid.squid_width
    _set_age(squid, GROWN_UP)
    squid.grow()
    assert squid.squid_x + squid.squid_width == squid.ui.window_width


def test_nothing_is_redrawn_until_it_has_grown():
    squid = _squid(GROWN_UP)
    images = squid.images
    _set_age(squid, GROWN_UP * 2)
    squid.grow()
    assert squid.images is images


def test_a_saved_squid_comes_back_at_its_size_and_where_it_was():
    squid = _squid(0)
    squid.squid_x, squid.squid_y = 640, 410
    _set_age(squid, GROWN_UP)
    assert squid.fit_to_age()
    assert squid.squid_width == _squid(GROWN_UP).squid_width
    assert (squid.squid_x, squid.squid_y) == (640, 410)


def test_a_young_squid_does_not_shrink_the_headstones_in_its_tank():
    from src.ui import HEADSTONE_DIR, ResizablePixmapItem
    path = os.path.join(HEADSTONE_DIR, 'headstone02.png')
    sizes = []
    for squid in (_squid(0), _squid(GROWN_UP)):
        stone = ResizablePixmapItem(QtGui.QPixmap(path), path)
        stone.limit_headstone(squid)
        sizes.append((stone.pixmap().width(), stone.pixmap().height()))
    assert sizes[0] == sizes[1]


def test_the_settings_file_cannot_make_it_vanish_or_outgrow_itself():
    from src.config_manager import ConfigManager
    manager = object.__new__(ConfigManager)
    for written, used in (('0', 0.2), ('0.5', 0.5), ('7', 1.0), ('small', HATCHED)):
        import configparser
        manager.config = configparser.ConfigParser()
        manager.config.read_string(f"[Lifecycle]\nhatchling_size = {written}\n")
        assert manager.get_lifecycle_config()['hatchling_size'] == used
    manager.config.read_string("[Lifecycle]\ngrowing_seconds = -5\n")
    assert manager.get_lifecycle_config()['growing_seconds'] == 0
