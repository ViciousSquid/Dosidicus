"""Words on the phone are shown whole (needs Kivy and a display)."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("kivy")
if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    pytest.skip("no display", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("KIVY_NO_ARGS", "1")

from kivy.core.window import Window  # noqa: E402,F401  (labels need its GL context)
from kivy.graphics import Color, Line  # noqa: E402
from kivy.metrics import Metrics, dp  # noqa: E402
from kivy.uix.label import Label  # noqa: E402

LONG = ("A visiting squid appeared! It'll swim around (and maybe pinch some "
        "food), then leave.")


@pytest.fixture(params=[1.0, 2.625, 3.5], autouse=True)
def density(request):
    before = Metrics.density
    Metrics.density = request.param
    yield request.param
    Metrics.density = before


def words_height(label):
    """How tall this label's text is with nothing cut off."""
    whole = Label(text=label.text, markup=label.markup, font_size=label.font_size,
                  text_size=(label.width, None))
    whole.texture_update()
    return whole.texture_size[1]


def test_messages_are_whole_and_never_move_the_tank():
    from dosidicus_mobile.ui.message_line import MessageLine
    line = MessageLine()
    line.width = dp(411)
    row = line.height
    for text in ("", "Dropped sushi!", LONG, ""):
        line.text = text
        line.label.texture_update()
        assert line.height == row
        if text:
            assert line.label.height >= words_height(line.label)
            assert line.label.texture_size[0] <= line.width
    assert line._shade.a == 0


@pytest.mark.parametrize("unlocked", [True, False])
def test_achievement_cards_hold_their_whole_description(unlocked):
    from dosidicus_mobile.ui.achievements_screen import _Card
    for text in ("Short.", "After mating, your squid stopped eating and died, "
                 "leaving an egg to hatch", LONG * 2):
        card = _Card({"ach": SimpleNamespace(name="CIRCLE OF LIFE", description=text,
                                             tier="platinum", points=100, target_count=10),
                      "unlocked": unlocked, "progress": 3})
        card.width = dp(330)
        info = card.children[1]
        desc = next(w for w in info.children if getattr(w, "text", "") == text)
        for _ in range(3):
            card.do_layout()
            info.do_layout()
            desc.texture_update()
        assert desc.height >= words_height(desc)
        assert info.minimum_height <= info.height + 1
        assert card.height >= dp(78)


@pytest.mark.parametrize("unlocked", [True, False])
def test_medal_outlines_are_solid(unlocked):
    """A see-through Line would show outside the scrolling list."""
    from dosidicus_mobile.ui.achievements_screen import _Medal
    medal = _Medal((0.8, 0.5, 0.2), unlocked, "bronze")
    medal._draw()
    drawn = medal.canvas.children
    assert any(isinstance(i, Line) for i in drawn)
    assert all(i.a == 1 for i in drawn if isinstance(i, Color))
