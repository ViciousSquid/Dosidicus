from PyQt5 import QtCore, QtGui, QtWidgets
import os
from .display_scaling import DisplayScaling
from .lifecycle import EGG_GROWS_AFTER, EGG_GROWS_FOR, egg_growth
from .localisation import Localisation

def _shell(pixmap):
    """Which pixels of a picture are its egg, as a mask: in every row, all
    from the shell's one edge to the other. Everything around it is white."""
    import numpy as np
    image = pixmap.toImage().convertToFormat(QtGui.QImage.Format_RGBA8888)
    data = image.constBits()
    data.setsize(image.byteCount())
    pixels = np.frombuffer(data, np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    pixels = pixels[:, :image.width()]
    ink = (pixels[:, :, :3].min(axis=2) <= 235) & (pixels[:, :, 3] > 127)
    from_left = np.maximum.accumulate(ink, axis=1)
    from_right = np.maximum.accumulate(ink[:, ::-1], axis=1)[:, ::-1]
    return from_left & from_right


def egg_box(pixmap):
    """The rectangle the egg takes up in a picture of it."""
    shell = _shell(pixmap)
    rows, columns = shell.any(axis=1).nonzero()[0], shell.any(axis=0).nonzero()[0]
    if not len(rows):
        return pixmap.rect()
    return QtCore.QRect(QtCore.QPoint(int(columns[0]), int(rows[0])),
                        QtCore.QPoint(int(columns[-1]), int(rows[-1])))


def egg_alone(pixmap):
    """The egg cut out of a picture of it, with nothing around it."""
    import numpy as np
    shell = _shell(pixmap)
    alpha = np.ascontiguousarray(shell.astype(np.uint8) * 255)
    mask = QtGui.QImage(alpha.data, alpha.shape[1], alpha.shape[0], alpha.shape[1],
                        QtGui.QImage.Format_Alpha8).copy()
    image = pixmap.toImage().convertToFormat(QtGui.QImage.Format_ARGB32)
    image.setAlphaChannel(mask)
    return QtGui.QPixmap.fromImage(image.copy(egg_box(pixmap)))


class EggGrowing(QtWidgets.QWidget):
    """A dead parent's egg becoming the egg that hatches (src/lifecycle.py).

    Laid over the whole window, menus and all, as the hatching is. The egg
    goes from where it was laid to the hatching egg's size and place while
    everything else fades to white, so the last thing it paints is exactly the
    first picture of the hatching.
    """
    def __init__(self, window, frame, laid):
        super().__init__(window)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.frame, self.egg, self.laid = frame, egg_alone(frame), QtCore.QRectF(laid)
        self.share = 0.0
        self.setGeometry(window.rect())
        window.installEventFilter(self)
        self.growing = QtCore.QVariantAnimation(self)
        self.growing.setDuration(int(EGG_GROWS_FOR * 1000))
        self.growing.setStartValue(0.0)
        self.growing.setEndValue(EGG_GROWS_FOR)
        self.growing.valueChanged.connect(self._grow)
        self.show()
        self.raise_()
        self.growing.start()

    def _grow(self, seconds):
        self.share = egg_growth(EGG_GROWS_AFTER + seconds)
        self.update()

    def egg_rect(self):
        """Where the egg is now: its middle and its height go evenly from the
        one egg's to the other's."""
        there = QtCore.QRectF(SplashScreen.egg_place(self.frame, self))
        if self.share >= 1.0:
            return there
        height = self.laid.height() + (there.height() - self.laid.height()) * self.share
        width = height * there.width() / there.height()
        middle = self.laid.center() + (there.center() - self.laid.center()) * self.share
        return QtCore.QRectF(middle.x() - width / 2, middle.y() - height / 2, width, height)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        if self.share >= 1.0:
            painter.fillRect(self.rect(), QtCore.Qt.white)
            painter.drawPixmap(SplashScreen.frame_place(self.frame, self), self.frame)
            return
        painter.fillRect(self.rect(), QtGui.QColor(255, 255, 255, int(255 * self.share)))
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        painter.drawPixmap(self.egg_rect(), self.egg, QtCore.QRectF(self.egg.rect()))

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QtCore.QEvent.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def end(self):
        self.growing.stop()
        self.hide()
        self.deleteLater()


class SplashScreen(QtWidgets.QWidget):
    finished = QtCore.pyqtSignal()
    second_frame = QtCore.pyqtSignal()
    frame_changed = QtCore.pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.loc = Localisation.instance()
        
        # One opaque child cover is shared by the last parental frame and
        # the first newborn frame. Resetting the simulation happens behind it.
        self.setWindowFlags(QtCore.Qt.FramelessWindowHint)
        self.setAutoFillBackground(True)
        palette = self.palette()
        palette.setColor(QtGui.QPalette.Window, QtCore.Qt.white)
        self.setPalette(palette)
        self._ended = False
        
        self.frame_index = 0
        self.frames = []
        
        # Load frames
        for i in range(1, 7):
            image_path = os.path.join("images", "egg", f"anim0{i}.jpg")
            if os.path.exists(image_path):
                frame = self.load_frame(i)
                if frame is not None:
                    self.frames.append(frame)
                else:
                    print(f"Failed to load image: {image_path}")
            else:
                print(f"Image file not found: {image_path}")
            
        if not self.frames:
            print("No frames were loaded successfully.")
            self.label = QtWidgets.QLabel("No images loaded", self)
            self.resize(256, 256)
        else:
            self.label = QtWidgets.QLabel(self)
            self.label.setPixmap(self.frames[0])
            self.resize(self.frames[0].size())
        
        self.caption = QtWidgets.QLabel('', self)
        self.caption.setAlignment(QtCore.Qt.AlignCenter)
        self.caption.setStyleSheet('color: #182130; background: transparent; font-size: 18px; font-weight: bold;')
        self.label.setAlignment(QtCore.Qt.AlignCenter)
        if parent is not None:
            self.setGeometry(parent.rect())
            parent.installEventFilter(self)
        self.label.setGeometry(self.rect())
        self.caption.setGeometry(0, self.height()-70, self.width(), 50)

        # Create timer but don't start it yet
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.next_frame)

    @staticmethod
    def load_frame(number):
        """One picture of the hatching, 1 the first, at the size it is shown."""
        original = QtGui.QPixmap(os.path.join("images", "egg", f"anim0{number}.jpg"))
        if original.isNull():
            return None
        return original.scaled(original.size() * DisplayScaling.get_scale_factor(),
                               QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)

    @staticmethod
    def frame_place(frame, window):
        """Where in the window a frame is shown: in its middle."""
        return QtWidgets.QStyle.alignedRect(QtCore.Qt.LeftToRight, QtCore.Qt.AlignCenter,
                                            frame.size(), window.rect())

    @classmethod
    def egg_place(cls, frame, window):
        """Where in the window the egg of this frame is when it is shown."""
        return egg_box(frame).translated(cls.frame_place(frame, window).topLeft())

    def start_animation(self):
        """Start the animation sequence after window is ready"""
        if self._ended or self.timer.isActive():
            return
        self.frame_changed.emit(self.frame_index)
        self.timer.start(1000)

    def next_frame(self):
        self.frame_index += 1
        if self.frame_index < len(self.frames):
            self.label.setPixmap(self.frames[self.frame_index])
            self.frame_changed.emit(self.frame_index)
            if self.frame_index == 1:
                self.second_frame.emit()
        elif self.frame_index == len(self.frames):
            QtCore.QTimer.singleShot(1500, self.end_animation)
        else:
            self.timer.stop()

    def end_animation(self):
        if self._ended:
            return
        self._ended = True
        self.timer.stop()
        # Use localised messages
        hatched_msg = self.loc.get("squid_hatched")
        look_after_msg = self.loc.get("look_after")
        
        print("")
        print("                     ******************************")
        print(f"                     ***  {hatched_msg}  ***")
        print(f"                      {look_after_msg}")
        print("                     ******************************")
        self.finished.emit()
        self._fade_away()

    #: How long the open shell takes to give way to the tank and its hatchling.
    FADE_MS = 700

    def _fade_away(self):
        if not self.isVisible():
            self.hide()
            return
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        fading = QtWidgets.QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(fading)
        self._fade = QtCore.QPropertyAnimation(fading, b"opacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self.hide)
        self._fade.start()

    def showEvent(self, event):
        if self.parent() is not None:
            self.setGeometry(self.parent().rect())
        self.label.setGeometry(self.rect())
        self.caption.setGeometry(0, self.height()-70, self.width(), 50)
        self.raise_()
        super().showEvent(event)

    def set_caption(self, text):
        self.caption.setText(text)
        self.caption.raise_()

    def eventFilter(self, watched, event):
        if watched is self.parent() and event.type() == QtCore.QEvent.Resize:
            self.setGeometry(watched.rect())
            self.label.setGeometry(self.rect())
            self.caption.setGeometry(0, self.height()-70, self.width(), 50)
        return super().eventFilter(watched, event)
