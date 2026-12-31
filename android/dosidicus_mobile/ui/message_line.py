"""The line of news between the tank and the stats."""

from kivy.graphics import Color, Rectangle
from kivy.metrics import dp, sp
from kivy.uix.label import Label
from kivy.uix.widget import Widget


class MessageLine(Widget):
    """A row that always keeps its place, so the tank - and an egg hatching
    in it - stays put when a message comes or goes. A message too long for one
    line wraps, and the lines above the first lie over the bottom of the tank.
    """

    def __init__(self, **kwargs):
        super().__init__(size_hint_y=None, height=sp(24), **kwargs)
        self.label = Label(markup=True, halign="center", valign="middle",
                           font_size=sp(15), color=(1, 0.85, 0.1, 1))
        with self.canvas.before:
            self._shade = Color(0.04, 0.05, 0.09, 0)
            self._back = Rectangle()
        self.add_widget(self.label)
        self.bind(pos=self._fit, size=self._fit)
        self.label.bind(texture_size=self._fit)

    @property
    def text(self):
        return self.label.text

    @text.setter
    def text(self, value):
        self.label.text = value
        self._fit()

    def _fit(self, *_):
        self.label.text_size = (max(1, self.width - dp(8)), None)
        self.label.size = (self.width, max(self.height, self.label.texture_size[1] + dp(6)))
        self.label.pos = self.pos
        self._shade.a = 0.88 if self.label.text else 0
        self._back.pos = self.label.pos
        self._back.size = self.label.size
