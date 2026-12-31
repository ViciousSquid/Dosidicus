"""An achievement's pop-up shows all its words, in every language, on every
screen: at a fixed height a description of two lines was cut off."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5 import QtCore, QtGui, QtWidgets

from plugins.achievements import main as achievements
from src.localisation import Localisation

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class PopupTests(unittest.TestCase):

    def test_every_word_fits_in_every_language_and_screen_size(self):
        self.check_all()

    def test_every_word_fits_in_a_wide_font(self):
        """Fonts differ from one system to the next, by a quarter and more."""
        font = APP.font()
        self.addCleanup(APP.setFont, font)
        wide = QtGui.QFont(font)
        wide.setStretch(135)
        APP.setFont(wide)
        self.check_all()

    def check_all(self):
        loc = Localisation.instance()
        self.addCleanup(loc.set_language, loc.current_language)
        languages = [name[:-3] for name in sorted(os.listdir(os.path.join(
            os.path.dirname(__file__), '..', 'translations'))) if name.endswith('.py')]
        self.assertGreater(len(languages), 5)
        for factor in (0.5, 0.79, 1.0):
            with mock.patch.object(achievements.DisplayScaling, '_scale_factor', factor):
                for language in languages:
                    loc.set_language(language)
                    for each in achievements.ACHIEVEMENT_DEFINITIONS.values():
                        with self.subTest(factor=factor, language=language, id=each.id):
                            self.check(achievements.AchievementNotification(each))

    def test_the_smoke_screen_is_a_cloud_that_can_be_seen(self):
        each = achievements.ACHIEVEMENT_DEFINITIONS['first_ink_cloud']
        for icon, colour in ((achievements.AchievementNotification(each), 'white'),
                             (achievements._icon_label(each.icon, 40, 'black'), 'black')):
            label = icon if isinstance(icon, QtWidgets.QLabel) else \
                icon.findChildren(QtWidgets.QLabel)[0]
            shape = label.pixmap().toImage()
            self.assertEqual(shape.pixelColor(shape.rect().center()), QtGui.QColor(colour))
            self.assertEqual(shape.pixelColor(0, 0).alpha(), 0)

    def check(self, popup):
        popup.ensurePolished()
        popup.grab()                                # lays it out as when shown
        labels = popup.findChildren(QtWidgets.QLabel)[1:]       # after the icon
        self.assertEqual(len(labels), 4)
        for label in labels:
            self.assertNotRegex(label.text(), r'^(ach|ui)_')     # words, not keys
        bottom = 0
        for label in labels:
            needed = label.fontMetrics().boundingRect(
                QtCore.QRect(0, 0, label.width(), 10000),
                QtCore.Qt.TextWordWrap if label.wordWrap() else 0, label.text())
            self.assertGreaterEqual(label.height(), needed.height(), label.text())
            self.assertGreaterEqual(label.width(), needed.width(), label.text())
            self.assertGreaterEqual(label.y(), bottom)
            bottom = label.y() + label.height()
        self.assertLessEqual(bottom, labels[0].parentWidget().height())
        self.assertLessEqual(labels[0].parentWidget().geometry().bottom(), popup.height())
        popup.deleteLater()
        # Now, not in whichever test next runs an event loop: there are hundreds.
        QtCore.QCoreApplication.sendPostedEvents(popup, QtCore.QEvent.DeferredDelete)


if __name__ == '__main__':
    unittest.main()
