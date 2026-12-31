# Dosidicus - a digital pet with a neural network   |   2.1.2.0 March 2026
# main.py Entrypoint 
from PyQt5 import QtWidgets, QtCore, QtGui
import sys
import os

# A built game never writes into its own folder. Python would otherwise leave
# compiled copies (__pycache__) beside every plugin it loads from source, and
# on a Mac those files, added inside a signed app, break its signature: the
# app that was verified is no longer the app on disk. (Run from source, the
# cache is kept: it is what makes the second start faster.)
if getattr(sys, 'frozen', False) or '__compiled__' in globals():
    sys.dont_write_bytecode = True

# The game prints emoji in its log lines. Where the output is a pipe or an
# old console (Windows: cp1252) those cannot be encoded, and the print - and
# with it the game - died. Print what can be printed instead.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors='replace')
    except (AttributeError, ValueError, OSError):
        pass

# BOOTSTRAP: Add the current directory and src directory to sys.path
# This ensures "from src.ui import Ui" works even if launched from elsewhere.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# Finder may start an app with a cwd outside its bundle. Keep user settings,
# saves and logs writable without modifying the signed .app's resources.
if sys.platform == 'darwin':
    from src.macos_runtime import prepare_macos_runtime
    prepare_macos_runtime()

QT_LOGGING_RULES = '*.debug=false;qt.qpa.*=false;qt.style.*=false'

_EARLY_APP = None

#: Launches that never show the game, and so never ask for a language.
NO_SPLASH_FLAGS = ('-c', '--clean', '-designer', '--designer', '-h', '--help')

#: Checks that multiplayer networking works in this copy of the game - the
#: built one included - and exits, without opening a window
#: (plugins/multiplayer/selftest.py).
NETWORK_SELF_TEST = '--network-self-test'


def network_self_test_if_asked():
    if NETWORK_SELF_TEST not in sys.argv[1:]:
        return
    import logging
    logging.disable(logging.WARNING)        # the result, not the socket chatter
    from plugins.multiplayer.selftest import run
    sys.exit(run())


def choose_language_first():
    """As early as possible - before the game is even imported - show the
    splash with its language picker. Nothing else starts until a language
    is chosen (src/language_splash.py), so everything after it, the
    tutorial question included, is in that language. Closing it quits."""
    import multiprocessing
    multiprocessing.freeze_support()        # a frozen child process stops here
    if any(flag in sys.argv[1:] for flag in NO_SPLASH_FLAGS):
        return
    # Unattended launches (the CI smoke tests) keep the configured language:
    # the splash would wait for a click forever.
    if os.environ.get('DOSIDICUS_SKIP_LANGUAGE_SPLASH') == '1':
        return
    os.environ['QT_LOGGING_RULES'] = QT_LOGGING_RULES
    global _EARLY_APP           # kept: main() goes on with this application
    from src.desktop_style import prepare_qt, install_style
    prepare_qt()                    # before the application exists
    _EARLY_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    install_style(_EARLY_APP)       # one font, one style, on every system
    from src.language_splash import choose_language
    if choose_language() is None:
        sys.exit(0)


if __name__ == '__main__':
    network_self_test_if_asked()
    choose_language_first()

import time
import sys
import json
import os
import shutil
import traceback
import multiprocessing
import logging
from PyQt5 import QtWidgets, QtCore
import random
import argparse
from src.ui import Ui
from src.tamagotchi_logic import TamagotchiLogic
from src.squid import Squid, Personality
from src.splash_screen import SplashScreen
from src.save_manager import SaveManager
from src.brain_tool import SquidBrainWindow
from src.display_scaling import DisplayScaling
from src.learning import LearningConfig
from src.plugin_manager import PluginManager
from src.brain_worker import BrainWorker
from src.config_manager import ConfigManager
from src.localisation import Localisation

def launch_brain_designer_process():
    """Entry point for Brain Designer in a separate process"""
    from src.brain_designer_launcher import launch_brain_designer_process as _launch
    _launch()

def setup_logging_configuration():
    """Initialize logging configuration"""
    os.environ['QT_LOGGING_RULES'] = QT_LOGGING_RULES
    os.makedirs('logs', exist_ok=True)

    logging.basicConfig(
        filename='logs/dosidicus_log.txt',
        level=logging.ERROR,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )

def perform_cleanup_and_exit():
    """Recursively delete __pycache__ and logs directories."""
    print("🧹 Cleaning environment...")
    root_dir = os.path.dirname(os.path.abspath(__file__))
    
    deleted_count = 0
    
    for root, dirs, files in os.walk(root_dir, topdown=True):
        # Filter and remove specific directories
        # We iterate over a copy of dirs so we can modify the original list safely
        for name in list(dirs):
            if name in ['__pycache__', 'logs']:
                path = os.path.join(root, name)
                try:
                    shutil.rmtree(path)
                    print(f"   Deleted: {path}")
                    dirs.remove(name)  # Prevent os.walk from trying to enter this dir
                    deleted_count += 1
                except Exception as e:
                    print(f"   ❌ Failed to delete {path}: {e}")
                    
    print(f"✨ Cleanup complete. Removed {deleted_count} directories.")

def global_exception_handler(exctype, value, tb):
    """Global exception handler to log unhandled exceptions"""
    error_message = ''.join(traceback.format_exception(exctype, value, tb))
    logging.error("Unhandled exception:\n%s", error_message)
    QtWidgets.QMessageBox.critical(None, "Error", 
                                 "An unexpected error occurred. Please check dosidicus_log.txt for details.")


class TeeStream:
    """Duplicate output to both console and file"""
    def __init__(self, original_stream, file_stream):
        self.original_stream = original_stream
        self.file_stream = file_stream

    def write(self, data):
        self.original_stream.write(data)
        self.file_stream.write(data)
        self.file_stream.flush()

    def flush(self):
        self.original_stream.flush()
        self.file_stream.flush()

class TimedMessageBox(QtWidgets.QDialog):
    """A yes/no question that declines itself after a timeout.

    Drawn like the language splash (src/language_splash.py): the question on
    the grey bar in bold monospace; below it, on white, the countdown and the
    Yes in dark green and No in dark red.
    """
    def __init__(self, parent, title, message, timeout_seconds=5):
        from src.language_splash import (GREEN, RED, centre_on, grey_bar, scale_factor,
                                         splash_button, splash_font, white_foot)
        super().__init__(parent, QtCore.Qt.Dialog | QtCore.Qt.FramelessWindowHint)
        self.setWindowTitle(title)
        self.setModal(True)
        self.timeout_seconds = timeout_seconds
        self.remaining_seconds = timeout_seconds
        self.result_value = QtWidgets.QMessageBox.No  # Default to No
        self.loc = Localisation.instance()
        f = scale_factor()

        self.message_label = grey_bar(message, f)

        # Auto-decline message
        self.timer_label = QtWidgets.QLabel(self.loc.get("auto_decline", seconds=self.remaining_seconds))
        self.timer_label.setAlignment(QtCore.Qt.AlignCenter)
        self.timer_label.setFont(splash_font(14 * f, bold=False))
        self.timer_label.setStyleSheet("color: #666666;")

        # Buttons, localised from our own table
        self.yes_button = splash_button(self.loc.get("yes"), f, GREEN, width=140)
        self.no_button = splash_button(self.loc.get("no"), f, RED, width=140)
        self.yes_button.setDefault(True)
        self.yes_button.clicked.connect(self.accept_yes)
        self.no_button.clicked.connect(self.reject_no)

        foot = white_foot(f)
        foot_layout = QtWidgets.QVBoxLayout(foot)
        foot_layout.setContentsMargins(0, int(8 * f), 0, int(12 * f))
        foot_layout.setSpacing(int(8 * f))
        foot_layout.addWidget(self.timer_label)
        buttons = QtWidgets.QHBoxLayout()
        buttons.setSpacing(int(20 * f))
        buttons.addStretch(1)
        buttons.addWidget(self.yes_button)
        buttons.addWidget(self.no_button)
        buttons.addStretch(1)
        foot_layout.addLayout(buttons)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.message_label)
        layout.addWidget(foot)
        self.setFixedSize(self.sizeHint())
        centre_on(self, parent)
        
        # Setup timer
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.update_countdown)
        self.timer.start(1000)  # Update every second

    def update_countdown(self):
        """Update the countdown and auto-close when time runs out"""
        self.remaining_seconds -= 1
        self.timer_label.setText(self.loc.get("auto_decline", seconds=self.remaining_seconds))
        
        if self.remaining_seconds <= 0:
            self.timer.stop()
            self.reject_no()  # Auto-close with No
    
    def accept_yes(self):
        """User clicked Yes"""
        self.timer.stop()
        self.result_value = QtWidgets.QMessageBox.Yes
        self.accept()
    
    def reject_no(self):
        """User clicked No or timeout occurred"""
        self.reject()

    def reject(self):
        """No, however it came: the button, the timeout or Escape."""
        self.timer.stop()
        self.result_value = QtWidgets.QMessageBox.No
        super().reject()
    
    def get_result(self):
        """Get the result after dialog closes"""
        return self.result_value
    


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, specified_personality=None, debug_mode=False, neuro_cooldown=None):
        super().__init__()
        self._game_timers = []
        
        # Apply configured language from config.ini
        config_manager = ConfigManager()
        language = config_manager.get_language()
        Localisation.instance().set_language(language)
        # Flushed: the CI smoke tests watch for this line through a pipe,
        # where print is block-buffered and it would otherwise sit unseen.
        print(f"📄 Applied language from config: {language}", flush=True)
        
        # Initialize configuration
        self.config = LearningConfig()
        if neuro_cooldown is not None:
            self.config.neurogenesis['cooldown'] = neuro_cooldown
        
        # Add initialization tracking flag
        self._initialization_complete = False
        
        # Set up debugging
        self.debug_mode = debug_mode
        if self.debug_mode:
            self.setup_logging()
        
        # Initialize UI first
        logging.debug("Initializing UI")
        self.user_interface = Ui(self, debug_mode=self.debug_mode)

        # Initialize SquidBrainWindow with config
        logging.debug("Initializing SquidBrainWindow")
        self.brain_window = SquidBrainWindow(None, self.debug_mode, self.config)
        
        # Store the original window reference to prevent garbage collection
        self._brain_window_ref = self.brain_window
        
        # Explicitly force creation of all tab contents
        self._schedule_for_game(100, self.preload_brain_window_tabs)
        
        # Continue with normal initialization
        self.brain_window.set_tamagotchi_logic(None)  # Placeholder to ensure initialization
        self.user_interface.squid_brain_window = self.brain_window
        
        # Initialize plugin manager after UI and brain window
        logging.debug("Initializing PluginManager")
        self.plugin_manager = PluginManager()
        print(f"> Plugin manager initialized: {self.plugin_manager}")
        
        self.specified_personality = specified_personality
        self.neuro_cooldown = neuro_cooldown
        self.squid = None
        
        # Check for existing save data
        self.save_manager = SaveManager("saves")
        self.choose_slot_at_start()
        
        # Track whether we want to show tutorial
        self.show_tutorial = False

        # ===== PERFORMANCE FIX: Single BrainWorker managed by brain_tool =====
        # Don't create another worker here - SquidBrainWindow creates and shares it
        # Access via self.brain_window.brain_worker if needed
        self.brain_worker = None
        print("ℹ️ BrainWorker managed by SquidBrainWindow")
        
        # Initialize the game
        logging.debug("Initializing game")
        self.initialize_game()
        
        # Now that tamagotchi_logic is created, set it in plugin_manager and brain_window
        logging.debug("Setting tamagotchi_logic references")
        self.plugin_manager.tamagotchi_logic = self.tamagotchi_logic
        self.tamagotchi_logic.plugin_manager = self.plugin_manager
        self.brain_window.set_tamagotchi_logic(self.tamagotchi_logic)

        
        # Load and initialize plugins after core components
        logging.debug("Loading plugins")
        plugin_results = self.plugin_manager.load_all_plugins()
        self._setup_plugins()

        # CRITICAL FIX: Re-load achievement data since plugin instances were replaced
        # during load_all_plugins(), discarding any data loaded earlier
        if self.save_manager.save_exists():
            save_data = self.save_manager.load_game()
            if save_data and 'achievements' in save_data:
                self._restore_achievements_data(save_data['achievements'])
        
        # Update status bar with plugin information
        if hasattr(self.user_interface, 'status_bar'):
            self.user_interface.status_bar.update_plugins_status(self.plugin_manager)
        
        # Connect signals
        self.user_interface.new_game_action.triggered.connect(self.start_new_game)
        self.user_interface.load_action.triggered.connect(self.load_game)
        self.user_interface.save_action.triggered.connect(self.save_game)
        if hasattr(self.user_interface, 'save_slots_action'):
            self.user_interface.save_slots_action.triggered.connect(self.open_save_slots)
        self.user_interface.decorations_action.triggered.connect(self.user_interface.toggle_decoration_window)
        
        # Initialize plugin menu - do this AFTER loading plugins
        self.user_interface.apply_plugin_menu_registrations(self.plugin_manager)
    
        # The aquarium opens at the top left of the area the game lays its
        # windows out in - the same spot on every system
        # (desktop_style.layout_area) - and for its first five seconds stays
        # above the other windows, so it is the first thing a player sees
        # whatever else is opening round it.
        from src.desktop_style import layout_area
        area = layout_area(QtWidgets.QApplication.primaryScreen())
        self._opens_at = (area.left(), area.top())
        self.move(*self._opens_at)
        self.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, True)
        self._on_top_timer = QtCore.QTimer(self)
        self._on_top_timer.setSingleShot(True)
        self._on_top_timer.timeout.connect(self.stop_staying_on_top)
        
        if self.debug_mode:
            print(f"DEBUG MODE ENABLED: Console output is being logged to console.txt")

        self.setup_facts_timer()

    def preload_brain_window_tabs(self):
        """Force creation of all tab contents to prevent crashes during tutorial"""
        print("Pre-loading brain window tabs...")
        if not hasattr(self, 'brain_window') or not self.brain_window:
            print("⚠️  Brain window not initialized, cannot preload")
            return
            
        try:
            # Force the window to process events and initialize all tabs
            if hasattr(self.brain_window, 'tabs'):
                # Visit each tab to ensure it's loaded
                tab_count = self.brain_window.tabs.count()
                
                # Initialize tabs array to prevent garbage collection
                if not hasattr(self, '_preloaded_tabs'):
                    self._preloaded_tabs = []
                
                # Remember if window was visible before we started
                was_visible = self.brain_window.isVisible()
                #print(f"📋 Brain window was_visible before preload: {was_visible}")
                    
                # Temporarily show the window off-screen to force loading
                original_pos = self.brain_window.pos()
                self.brain_window.move(-10000, -10000)  # Move off-screen
                self.brain_window.show()
                
                # Force each tab to be displayed at least once
                for i in range(tab_count):
                    self.brain_window.tabs.setCurrentIndex(i)
                    QtWidgets.QApplication.processEvents()
                    
                    # Get and store references to tab widgets
                    widget = self.brain_window.tabs.widget(i)
                    if widget:
                        self._preloaded_tabs.append(widget)
                        #print(f"  ✓ Preloaded tab {i}: {self.brain_window.tabs.tabText(i)}")
                
                # Return to first tab (Network/Brain tab)
                self.brain_window.tabs.setCurrentIndex(0)
                QtWidgets.QApplication.processEvents()
                #print(f"📋 Reset to first tab: {self.brain_window.tabs.tabText(0)}")
                
                # Restore original position
                self.brain_window.move(original_pos)
                
                # Only hide if it wasn't visible before (don't hide if user is viewing it)
                if not was_visible:
                    self.brain_window.hide()
                    print("📋 Brain window hidden after preload (was not visible before)")
                else:
                    print("📋 Brain window kept visible after preload (was visible before)")
                
                print(f"✅ Successfully preloaded {len(self._preloaded_tabs)} tabs")
        except Exception as e:
            print(f"❌ Error preloading tabs: {e}")
            import traceback
            traceback.print_exc()

    def setup_logging(self):
        """Set up console logging to file"""
        if not hasattr(sys, '_original_stdout'):
            sys._original_stdout = sys.stdout
            sys._original_stderr = sys.stderr
            
        console_log = open('console.txt', 'w', encoding='utf-8')
        sys.stdout = TeeStream(sys._original_stdout, console_log)
        sys.stderr = TeeStream(sys._original_stderr, console_log)

    def setup_facts_timer(self):
        """Rare ocean-blue Humboldt squid facts every 5 minutes"""
        config_manager = ConfigManager()
        if not config_manager.get_facts_enabled():
            return
        self.fact_timer = QtCore.QTimer(self)
        self.fact_timer.timeout.connect(self.show_random_squid_fact)
        self.fact_timer.start(config_manager.get_fact_interval_ms())

    def show_random_squid_fact(self):
        """Show one short Humboldt squid fact – big, bright blue, always visible"""
        try:
            from src.squid_facts import get_random_fact
            fact = get_random_fact()
            if not fact:
                return

            msg = f"🌊 Humboldt Fact: {fact}"

            # Preferred: status bar (works everywhere, supports color)
            if hasattr(self.user_interface, 'status_bar') and self.user_interface.status_bar:
                colored_msg = f'<span style="color:#00BFFF; font-weight:bold; font-size:14px;">{msg}</span>'
                self.user_interface.status_bar.showMessage(colored_msg, 8000)  # 8 seconds
            else:
                # Fallback: plain message
                self.user_interface.show_message(msg)

            print(f"[Facts] DISPLAYED: {fact[:80]}...")  # helpful console confirmation

        except Exception as e:
            print(f"[Facts] Error showing fact: {e}")

    def initialize_game(self):
        if hasattr(self.save_manager, 'cleanup_duplicate_saves'):
            self.save_manager.cleanup_duplicate_saves()
        
        if self.save_manager.save_exists() and self.specified_personality is None:
            print("\x1b[32mExisting save data found and will be loaded\x1b[0m")
            self.squid = Squid(self.user_interface, None, None)
            self.tamagotchi_logic = TamagotchiLogic(self.user_interface, self.squid, self.brain_window)

            self.squid.tamagotchi_logic = self.tamagotchi_logic
            self.user_interface.tamagotchi_logic = self.tamagotchi_logic
            self.brain_window.tamagotchi_logic = self.tamagotchi_logic
            if hasattr(self.brain_window, 'set_tamagotchi_logic'):
                self.brain_window.set_tamagotchi_logic(self.tamagotchi_logic)

            self.load_game()

            if hasattr(self.tamagotchi_logic, 'statistics_window'):
                self.tamagotchi_logic.statistics_window.update_statistics()

                brain_widget = self.brain_window.brain_widget

                for name in brain_widget.original_neurons:
                    brain_widget.visible_neurons.add(name)
                if hasattr(brain_widget, 'neurogenesis_data'):
                    for name in brain_widget.neurogenesis_data.get('new_neurons_details', {}):
                        brain_widget.visible_neurons.add(name)

                brain_widget.play_birth_sequence()

                self.brain_window.show()
                self.user_interface.brain_action.setChecked(True)
        else:
            print("\x1b[92m--------------  STARTING A NEW SIMULATION --------------\x1b[0m")

            self.create_new_game(self.specified_personality)
            self.tamagotchi_logic = TamagotchiLogic(self.user_interface, self.squid, self.brain_window)

            self.squid.tamagotchi_logic = self.tamagotchi_logic
            self.squid.fit_to_age()          # by the settings, which it had no way to read before
            self.user_interface.tamagotchi_logic = self.tamagotchi_logic
            self.brain_window.tamagotchi_logic = self.tamagotchi_logic
            if hasattr(self.brain_window, 'set_tamagotchi_logic'):
                self.brain_window.set_tamagotchi_logic(self.tamagotchi_logic)

            if not self.save_manager.save_exists():
                self._schedule_for_game(500, self.delayed_tutorial_check)

        self._initialization_complete = True

    def choose_slot_at_start(self):
        """Which of the three tanks to open (src/save_slots.py).

        The slot last played is the one opened unless the player picks
        another in the chooser, which is shown after the language is chosen
        and before anything is loaded. Unattended launches, and a launch
        that names a personality, are not asked.
        """
        slots = self.save_manager.slots
        slot = slots.choose_startup_slot()
        asked = (self.specified_personality is None
                 and os.environ.get('DOSIDICUS_SKIP_LANGUAGE_SPLASH') != '1'
                 and not any(flag in sys.argv[1:] for flag in NO_SPLASH_FLAGS))
        if asked:
            from src.slot_chooser import choose_slot
            picked = choose_slot(slots)
            if picked is not None:
                slot = picked
                slots.set_active(slot)
        print(f"> Save slot {slot}")
        return slot

    def open_save_slots(self):
        """File > Save slots: choose another tank, or delete one."""
        from src.slot_chooser import choose_slot
        slots = self.save_manager.slots
        # Saved first, so the slot being played shows this squid as it is
        # now: its name, its age, its stage of life.
        self.save_game()
        picked = choose_slot(slots, self, playing=slots.active)
        if picked is not None:
            self.open_slot(picked)

    def open_slot(self, slot):
        """Leave this tank for another slot's.

        The squid here is saved first and keeps its saves: it is where it
        was left when its slot is opened again. A slot with a squid in it is
        loaded as it is when the game starts; an empty one begins a new
        game. Multiplayer visits end, as they do whenever a tank's squid is
        replaced.
        """
        slots = self.save_manager.slots
        slot = int(slot)
        if slot == slots.active or getattr(self, '_switching_slot', False):
            return False
        self._switching_slot = True
        try:
            self.save_game()
            self.show_tutorial = False
            self._begin_new_life(to_slot=slot)
        finally:
            self._switching_slot = False
        return True

    def delayed_tutorial_check(self):
        """Check if the user wants to see the tutorial after UI is responsive"""
        # Process pending events to ensure UI is responsive
        QtWidgets.QApplication.processEvents()
        
        # Now check tutorial preference
        self.check_tutorial_preference()
        
        # If tutorial was chosen, schedule it for later
        if self.show_tutorial:
            # We'll show tutorial when the game starts
            pass
        else:
            # Just open initial windows if no tutorial
            self._schedule_for_game(500, self.open_initial_windows)

    def _schedule_for_game(self, delay_ms, callback):
        timer = QtCore.QTimer(self)
        timer.setSingleShot(True)
        def run():
            if timer in self._game_timers:
                self._game_timers.remove(timer)
            timer.deleteLater()
            callback()
        timer.timeout.connect(run)
        self._game_timers.append(timer)
        timer.start(delay_ms)

    def _setup_plugins(self):
        """Setup plugins with tamagotchi_logic reference"""
        for plugin_name, plugin_data in self.plugin_manager.plugins.items():
            instance = plugin_data.get('instance')
            if instance and hasattr(instance, 'setup') and not plugin_data.get('is_setup', False):
                try:
                    instance.setup(self.plugin_manager, self.tamagotchi_logic)
                    plugin_data['is_setup'] = True
                except Exception as e:
                    print(f"Error setting up plugin {plugin_name}: {e}")

    def _achievements_save_data(self):
        """The achievements plugin's data, while it is loaded, else None."""
        plugin_data = self.plugin_manager.plugins.get('achievements') or {}
        instance = plugin_data.get('instance')
        if instance is None or not hasattr(instance, 'get_save_data'):
            return None
        try:
            return instance.get_save_data()
        except Exception as e:
            print(f"[Warning] Could not collect achievements: {e}")
            return None

    def _cancel_game_callbacks(self):
        for timer in self._game_timers:
            timer.stop()
            timer.deleteLater()
        self._game_timers.clear()

    def create_new_game(self, specified_personality=None, egg_born=False):
        """Create a new game instance"""
        # Delete any existing save to ensure clean start: every save of the
        # squid in THIS slot. The other slots' squids are not this game's.
        if self.save_manager.save_exists():
            self.save_manager.slots.delete(self.save_manager.slots.active)
        
        # Choose personality randomly if not specified
        if specified_personality is None:
            personality = random.choice(list(Personality))
        else:
            personality = specified_personality
        
        # Create new squid with chosen personality
        self.squid = Squid(
            user_interface=self.user_interface,
            tamagotchi_logic=None,
            personality=personality,
            neuro_cooldown=self.neuro_cooldown
        )
        
        print(f"    ")
        print(f">> Generated squid personality: {self.squid.personality.value}")
        print(f"    ")
        if self.neuro_cooldown:
            print(f"\x1b[43m Neurogenesis cooldown:\033[0m {self.neuro_cooldown}")
        
        self.squid.memory_manager.clear_all_memories()
        self.squid.in_egg = True        # until the shell opens (start_simulation)
        self.show_splash_screen(egg_born=egg_born)

    def check_tutorial_preference(self):
        """Show a dialog asking if the user wants to see the tutorial with 5-second timeout"""
        # Don't ask about tutorial if save data exists
        if self.save_manager.save_exists():
            self.show_tutorial = False
            return
            
        # Show timed dialog
        dialog = TimedMessageBox(
            self,
            Localisation.instance().get("startup"),
            Localisation.instance().get("show_tutorial_q"),
            timeout_seconds=5
        )
        dialog.exec_()
        
        # Set flag based on user's choice (defaults to No if timeout)
        self.show_tutorial = (dialog.get_result() == QtWidgets.QMessageBox.Yes)
    
    def position_and_show_decoration_window(self):
        """Position the decoration window in the bottom right and show it"""
        if hasattr(self.user_interface, 'decoration_window') and self.user_interface.decoration_window:
            # Showing it places it: bottom right of the area the game lays
            # its windows out in, the same spot on every system and however
            # it is opened (DecorationWindow.showEvent).
            self.user_interface.decoration_window.show()
            self.user_interface.decorations_action.setChecked(True)

    def start_new_game(self):
        """Start a new game, deleting any existing save"""
        # First, ask for confirmation with a timed dialog
        confirm_dialog = TimedMessageBox(
            self,
            "Confirm New Game",
            "Are you sure you want to start a new game? This will delete all current progress and save data.",
            timeout_seconds=10
        )
        confirm_dialog.exec_()
        
        # If user declined or let it timeout, abort
        if confirm_dialog.get_result() != QtWidgets.QMessageBox.Yes:
            print("New game cancelled by user")
            return
        
        print("Starting new game...")
        
        # Ask about tutorial
        tutorial_dialog = TimedMessageBox(
            self,
            Localisation.instance().get("tutorial_title"),
            Localisation.instance().get("tutorial_query"),
            timeout_seconds=5
        )
        tutorial_dialog.exec_()
        self.show_tutorial = (tutorial_dialog.get_result() == QtWidgets.QMessageBox.Yes)

        self._begin_new_life()
        print("New game created successfully!")

    def hatch_egg(self, egg_id):
        """A dead parent's egg hatches: the same new game, with no way out.

        Called by TamagotchiLogic.begin_egg_hatching once the egg has been
        saved as hatching. There is no confirmation and no tutorial question,
        because the player cannot decline a hatch. The parent's saves are
        deleted inside _begin_new_life - which is the egg completing, since
        the egg lived in them - and the hatchling is saved straight away, so
        from here on there is no egg anywhere to hatch a second time.
        """
        if not egg_id or getattr(self, '_hatched_egg_id', None) == egg_id:
            return False
        self._hatched_egg_id = egg_id
        print(f"🥚 Egg {egg_id} is hatching")
        return self._succeed_dead_squid(egg_born=True)

    def replace_dead_squid(self, death_id):
        """A squid died with no egg to follow it - of neglect or sickness.

        A new squid hatches from a fresh egg, as at the start of a game, with
        no way out, the way a parent's egg hatches. Its headstone stays.
        Called by TamagotchiLogic.continue_after_death, once per death.
        """
        if not death_id or getattr(self, '_replaced_death_id', None) == death_id:
            return False
        self._replaced_death_id = death_id
        print(f"🪦 {death_id} is succeeded by a new squid")
        return self._succeed_dead_squid(egg_born=False)

    def _succeed_dead_squid(self, egg_born):
        self.show_tutorial = False
        # Paint the exact first frame of a new game before retiring the dead
        # squid. The same cover survives the reset, so no empty tank or
        # newborn flashes.
        self._hatch_cover = SplashScreen(self)
        self._hatch_cover.show()
        self._hatch_cover.raise_()
        self._hatch_cover.repaint()
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)
        self._begin_new_life(egg_born=egg_born, after_death=True)
        try:
            self.tamagotchi_logic.save_game()
        except Exception as e:
            print(f"[Hatch] could not save the hatchling yet: {e}")
        return True

    def _begin_new_life(self, egg_born=False, after_death=False, to_slot=None):
        """Replace the squid in this tank with a newborn. Shared by New Game,
        by an egg hatching and by a squid that died with no egg, so all three
        are the same sequence.

        Order matters: plugins come down first, while the squid they refer to
        still exists, so the multiplayer plugin can end its visits on both
        sides and close its socket instead of carrying on against a squid that
        has been replaced.

        to_slot: the player is leaving this tank for another slot's
        (open_slot). The tank comes down the same way, but the squid left
        behind keeps its saves, nothing is carried across - each slot is its
        own tank, with its own headstones and achievements - and a slot with
        a squid in it is loaded instead of a newborn hatching.
        """
        switching = to_slot is not None
        self._cancel_game_callbacks()
        old_logic = getattr(self, 'tamagotchi_logic', None)
        old_squid = getattr(self, 'squid', None)

        # A death continues the player's story, so its achievements carry on
        # - CIRCLE OF LIFE is unlocked by the very death that lays an egg.
        # They live in the dead squid's save, which is deleted below. New
        # Game is a fresh start and keeps no achievements, as it always has.
        carried_achievements = (self._achievements_save_data()
                                if after_death and not switching else None)
        # Headstones are never removed: every reset keeps the tank's dead.
        ui = getattr(self, 'user_interface', None)
        carried_headstones = [] if switching else [
            d for d in (ui.get_decorations_data() if ui else [])
            if d.get('deceased') is not None]
        # An egg carries half of each parent's weights (src/inheritance.py);
        # read them before the parent - and the egg with it - is gone.
        lifecycle = getattr(old_squid, 'lifecycle', None)
        genes = lifecycle.egg_genes if (egg_born and lifecycle is not None
                                        and not switching) else {}

        # Plugins down. unload_plugin() calls each plugin's shutdown(), which
        # for multiplayer ends every visit and closes the network node.
        self.plugin_manager.unload_all_plugins()

        # Stop current simulation if running
        if old_logic is not None:
            old_logic.stop()
            # Stop autosave timer if it exists
            if hasattr(old_logic, 'autosave_timer'):
                old_logic.autosave_timer.stop()
            if hasattr(old_logic, '_remove_egg_item'):
                old_logic._remove_egg_item()
        if old_squid is not None and hasattr(old_squid, 'retire'):
            old_squid.retire()

        # Delete this squid's save files: the manual save AND its autosave.
        # delete_save() only removed the newest manual save, so the autosave
        # survived and the replaced squid could come back on the next start.
        if switching:
            # Nothing is deleted: the squid left behind was saved before this
            # began (open_slot), and from here "the save" means the new slot's.
            self.save_manager.slots.set_active(to_slot)
            print(f"> Save slot {to_slot}")
        elif old_squid is not None:
            removed = self.save_manager.delete_saves_for(str(old_squid.uuid))
            print(f"Deleted {removed} save file(s)")
        elif self.save_manager.save_exists():
            self.save_manager.slots.delete(self.save_manager.slots.active)

        # Clear the squid's own memory files, where its MemoryManager keeps
        # them. This used to be computed from this file's parent directory,
        # which is the folder ABOVE the game - so it never cleared the game's
        # memories and could have removed an unrelated _memory folder.
        memory_manager = getattr(old_squid, 'memory_manager', None)
        memory_dir = os.path.abspath(getattr(memory_manager, 'memory_dir', '_memory'))
        if os.path.isdir(memory_dir):
            import shutil
            shutil.rmtree(memory_dir)
            print("Memory directory cleared")
        
        # A newborn brain: innate synapses only, nothing grown, no history.
        if hasattr(self, 'brain_window') and hasattr(self.brain_window, 'brain_widget'):
            self.brain_window.brain_widget.reset_to_newborn()
            from src.custom_brain_loader import clear_custom_brain_tracking
            clear_custom_brain_tracking()
            print("Brain state cleared")
        
        # Clear all decorations and items from the scene
        if hasattr(self, 'user_interface') and hasattr(self.user_interface, 'scene'):
            # Remove all items except the background (if it exists)
            items_to_remove = []
            background_item = getattr(self.user_interface, 'background', None)
            
            for item in self.user_interface.scene.items():
                # Only items with no parent: removing one takes its children
                # with it. Removing a child itself handed it back to Python
                # while its parent still owned it, so it was deleted twice -
                # a crash when an egg hatched after a visit while the arrow
                # drawn as a visitor arrives (a group of lines) was still up.
                if item.parentItem() is not None:
                    continue
                # The window's own furniture - the tank, the labels, the FEED /
                # CLEAN / MEDICINE buttons - is not the old squid's. It used to
                # go with the rest, and the newborn's tank had no buttons.
                if self.user_interface.is_persistent_scene_item(item):
                    continue
                # Keep the background (if it exists) and remove everything else
                if background_item is None or item != background_item:
                    items_to_remove.append(item)
            
            for item in items_to_remove:
                self.user_interface.scene.removeItem(item)

            # The dirt text was in the scene and is now gone with the rest.
            self.user_interface.dirty_text_items = []
            self.user_interface.dirty_text_target_count = 0
            
            # Clear decoration tracking
            if hasattr(self.user_interface, 'awarded_decorations'):
                self.user_interface.awarded_decorations = set()
            
            print("Scene cleared")
        
        # A slot with a squid in it is opened as a saved game is at startup:
        # a squid to load into, and no hatching.
        resume = self.save_manager.slots.path_for(to_slot) if switching else None
        if resume:
            self.squid = Squid(self.user_interface, None, None)
        else:
            # Create new game (creates squid but not tamagotchi_logic)
            self.create_new_game(self.specified_personality, egg_born=egg_born)
        
        # Create TamagotchiLogic
        self.tamagotchi_logic = TamagotchiLogic(self.user_interface, self.squid, self.brain_window)
        
        # Update references
        self.squid.tamagotchi_logic = self.tamagotchi_logic
        self.squid.fit_to_age()          # by the settings, which it had no way to read before
        self.user_interface.tamagotchi_logic = self.tamagotchi_logic
        self.brain_window.tamagotchi_logic = self.tamagotchi_logic
        if hasattr(self.brain_window, 'set_tamagotchi_logic'):
            self.brain_window.set_tamagotchi_logic(self.tamagotchi_logic)
        
        self.plugin_manager.tamagotchi_logic = self.tamagotchi_logic
        self.tamagotchi_logic.plugin_manager = self.plugin_manager

        if resume:
            self.load_game()

        # A hatchling's brain is a newborn's, overlaid with half of each
        # parent's weights - every one recorded as inherited, from whom.
        if genes:
            from src.inheritance import inherit
            inherited = inherit(self.brain_window.brain_widget, genes)
            parents = sorted(genes)
            mutated = sum(1 for gene in inherited if gene['mutated'])
            print(f"🧬 Inherited {len(inherited)} synapses from {' and '.join(parents)}"
                  f" ({mutated} mutated)")
            self.squid.inherited_from = parents
            # Kept with the squid and written to its save: who its parents
            # were, and every synapse it had from each, mutated or not.
            self.squid.lineage = {
                'parents': parents,
                'inherited': [{'synapse': list(gene['synapse']), 'parent': gene['parent'],
                               'weight': gene['weight'], 'mutated': bool(gene['mutated'])}
                              for gene in inherited],
                'hatched_at': time.time(),
            }

        
        # Plugins back up against the new squid, set up as at startup so they
        # track the newborn. Multiplayer stays off until the player turns it
        # on again, as it does at startup.
        self.plugin_manager.load_all_plugins()
        self._setup_plugins()
        if carried_achievements:
            self._restore_achievements_data(carried_achievements)
        if carried_headstones:
            self.user_interface.add_decorations_data(carried_headstones)
        if resume:
            self._after_opening_a_saved_slot()

    def _after_opening_a_saved_slot(self):
        """What starting the game with a save does once it is loaded: the
        achievements the plugins lost when they were reloaded, the brain
        window showing every neuron, the simulation running."""
        try:
            saved = self.save_manager.load_game()
            if saved and 'achievements' in saved:
                self._restore_achievements_data(saved['achievements'])
        except Exception as problem:
            print(f"[Warning] Could not restore achievements: {problem}")
        logic = self.tamagotchi_logic
        if hasattr(logic, 'statistics_window'):
            logic.statistics_window.update_statistics()
        brain_widget = self.brain_window.brain_widget
        for name in brain_widget.original_neurons:
            brain_widget.visible_neurons.add(name)
        for name in getattr(brain_widget, 'neurogenesis_data', {}).get('new_neurons_details', {}):
            brain_widget.visible_neurons.add(name)
        if hasattr(brain_widget, 'is_tutorial_mode'):
            brain_widget.is_tutorial_mode = False
        brain_widget.update()
        self.cleanup_duplicate_squids()
        logic.set_simulation_speed(1)
        logic.start_autosave()
        self._schedule_for_game(500, self.position_and_show_decoration_window)

    def load_game(self):
        """Delegate to tamagotchi_logic"""
        self.tamagotchi_logic.load_game()

    def save_game(self):
        """Delegate to tamagotchi_logic"""
        if self.squid and self.tamagotchi_logic:
            self.tamagotchi_logic.save_game()

    def _restore_achievements_data(self, achievements_data):
        """Restore achievement data to the achievements plugin after plugin reload.
        
        This is needed because plugin instances get replaced during initialization,
        discarding any previously loaded save data.
        """
        if not achievements_data:
            return
        try:
            if 'achievements' in self.plugin_manager.plugins:
                plugin_info = self.plugin_manager.plugins['achievements']
                instance = plugin_info.get('instance')
                if instance and hasattr(instance, 'load_save_data'):
                    instance.load_save_data(achievements_data)
                    unlocked_count = len(achievements_data.get('unlocked', {}))
                    print(f"✓ Restored {unlocked_count} achievements")
        except Exception as e:
            print(f"[Warning] Could not restore achievements: {e}")

    #: How long the aquarium stays above the other windows after it opens.
    ON_TOP_SECONDS = 5.0

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, '_opened_once', False) and hasattr(self, '_on_top_timer'):
            self._opened_once = True
            from src.desktop_style import place_exactly
            place_exactly(self, *self._opens_at)
            self._on_top_timer.start(int(self.ON_TOP_SECONDS * 1000))

    def stop_staying_on_top(self):
        """The five seconds are up: an ordinary window again, where it was.
        (Changing this hides a window; it is shown again in the same place.)"""
        if not self.windowFlags() & QtCore.Qt.WindowStaysOnTopHint:
            return
        visible, place = self.isVisible(), self.pos()
        self.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, False)
        if visible:
            self.show()
            self.move(place)

    def closeEvent(self, event):
        """Handle window close event"""
        self._cancel_game_callbacks()
        # Save game before closing - and before the plugins come down, since
        # the achievements are written from their loaded plugin or not at all.
        if hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            self.save_game()
        self.plugin_manager.unload_all_plugins()

        # Stop the tamagotchi logic if it has a stop method
        if hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'stop'):
                self.tamagotchi_logic.stop()
            # Stop the timer if it exists
            elif hasattr(self.tamagotchi_logic, 'timer') and self.tamagotchi_logic.timer:
                self.tamagotchi_logic.timer.stop()
        
        # Clean up brain state bridge for designer sync
        if hasattr(self, 'brain_window') and self.brain_window:
            if hasattr(self.brain_window, 'brain_widget') and self.brain_window.brain_widget:
                if hasattr(self.brain_window.brain_widget, 'cleanup_brain_bridge'):
                    self.brain_window.brain_widget.cleanup_brain_bridge()
        
        # Close brain window
        if hasattr(self, 'brain_window') and self.brain_window:
            self.brain_window.close()
        
        event.accept()

    def show_splash_screen(self, egg_born=False):
        """Display splash screen animation with synchronized neuron reveal

        egg_born: the squid is hatching from an egg its parent laid after a
        multiplayer mating. The sequence is the same as any new game; only
        the two messages differ, and the starter egg keeps its own.
        """
        cover = getattr(self, '_hatch_cover', None)
        self.splash = cover if cover is not None else SplashScreen(self)
        self._hatch_cover = None
        splash = self.splash
        self.splash.finished.connect(self.start_simulation)
        if egg_born:
            self.splash.second_frame.connect(self.show_egg_hatching_notification)
            self.splash.finished.connect(self.show_egg_hatched_notification)
        else:
            self.splash.second_frame.connect(self.show_hatching_notification)

        # NEW: award 1000 points the instant the splash ends
        self.splash.finished.connect(
            lambda: self.tamagotchi_logic.statistics_window.award(1000)
        )

       # After splash ends, wait 3 s then show the normal feeding hint
        self.splash.finished.connect(lambda: self._schedule_for_game(3000, self.show_feeding_hint))
        self.splash.show()
        self.splash.raise_()

        # Check if this is a brand new game (no save exists)
        is_new_game = not self.save_manager.save_exists()
        print(f"🎮 show_splash_screen: is_new_game={is_new_game}, save_exists={self.save_manager.save_exists()}")

        if is_new_game:
            # Ensure brain widget starts empty
            if hasattr(self.brain_window, 'brain_widget') and hasattr(self.brain_window.brain_widget, 'visible_neurons'):
                self.brain_window.brain_widget.visible_neurons = set()
            
            # Show brain window first
            self.brain_window.show()
            self.user_interface.brain_action.setChecked(True)
            
            # Force immediate processing to ensure brain window is painted
            QtWidgets.QApplication.processEvents()
            
            # Give the brain window time to fully render (longer delay)
            self._schedule_for_game(1500, lambda: self._start_splash_with_reveals(splash)
                                    if self.splash is splash else None)
        else:
            # For loaded games, show brain window with all neurons visible
            if hasattr(self.brain_window, 'brain_widget') and hasattr(self.brain_window.brain_widget, 'visible_neurons'):
                brain_widget = self.brain_window.brain_widget
                # Add all core neurons to visible set
                for neuron_name in brain_widget.original_neurons:
                    brain_widget.visible_neurons.add(neuron_name)
                
                # Also add any neurogenesis neurons that exist
                if hasattr(brain_widget, 'neurogenesis_data') and 'new_neurons_details' in brain_widget.neurogenesis_data:
                    for neuron_name in brain_widget.neurogenesis_data['new_neurons_details'].keys():
                        brain_widget.visible_neurons.add(neuron_name)
            
            # Show brain window immediately for loaded games
            self.brain_window.show()
            self.user_interface.brain_action.setChecked(True)
            
            # Force immediate processing to ensure brain window is painted
            QtWidgets.QApplication.processEvents()
            
            # Show splash normally (no animated reveals needed for loaded games)
            self.splash.show()
            self._schedule_for_game(1000, lambda: splash.start_animation()
                                    if self.splash is splash else None)


    def show_feeding_hint(self):
        """Use the same strip as every other message."""
        self.user_interface.show_message("Press D to open the Decorations window")
    
    def _start_splash_with_reveals(self, splash=None):
        """Start splash screen with neuron reveal synchronization (called after brain window is ready)"""
        if splash is not None and self.splash is not splash:
            return
        splash = self.splash
        print("     🥚 A squid is hatching...")
        
        # Connect frame changes to neuron reveals
        self.splash.frame_changed.connect(self._reveal_neuron_for_frame)
        
        # Show and start the splash screen animation
        self.splash.show()
        self._schedule_for_game(500, lambda: splash.start_animation()
                                if self.splash is splash else None)

    def _reveal_neuron_for_frame(self, frame_index):
        """Reveal core neurons in sequence with animation frames"""
        if not hasattr(self.brain_window, 'brain_widget'):
            return
            
        brain_widget = self.brain_window.brain_widget
        sequence = list(brain_widget.original_neurons)
        if not sequence:
            return

        # Share the birth sequence out across the hatching frames, rather than
        # from a hand-written frame-to-index table. That table listed indices
        # 0-7 because the sequence was eight neurons long; everything past the
        # eighth - the whole motor bank - was simply never revealed, and a
        # neuron that is never revealed is never drawn.
        frames = max(1, len(getattr(self.splash, 'frames', ())) or 6)
        start = round(frame_index * len(sequence) / frames)
        end = round((frame_index + 1) * len(sequence) / frames)
        batch = sequence[start:end]

        # Frames are one second apart, so spread this frame's share across
        # that second and the reveals stay in step with the egg.
        step = 1.0 / max(1, len(batch))
        for offset, neuron_name in enumerate(batch):
            brain_widget.reveal_neuron(neuron_name, delay=offset * step)

    def show_hatching_notification(self):
        """Display hatching message"""
        self.splash.set_caption('Hatching!')
        self.user_interface.show_message("Squid is hatching!")

    EGG_HATCHING_MESSAGE = "An egg is hatching!"
    EGG_HATCHED_MESSAGE = "A squid has hatched and you must look after him."

    def show_egg_hatching_notification(self):
        """An egg laid by a parent squid has started to hatch."""
        self.splash.set_caption('Hatching!')
        self.user_interface.show_message(self.EGG_HATCHING_MESSAGE)

    def show_egg_hatched_notification(self):
        """The squid from that egg is ready."""
        self.user_interface.show_message(self.EGG_HATCHED_MESSAGE)

    def _put_squid_in_shell(self):
        """The hatchling is where its egg was, as the shell gives way to it."""
        splash, view = getattr(self, 'splash', None), self.user_interface.view
        if splash is None or not splash.frames:
            return
        egg = splash.egg_place(splash.frames[0], self).center()
        middle = view.mapToScene(view.viewport().mapFrom(self, egg))
        squid = self.squid
        squid.squid_x = int(middle.x() - squid.squid_width / 2)
        squid.squid_y = int(middle.y() - squid.squid_height / 2)
        squid.squid_item.setPos(squid.squid_x, squid.squid_y)
        squid.update_view_cone()
        squid.update_head_icon_positions()

    def start_simulation(self):
        """Begin the simulation - brain window is already visible for new games"""
        self.cleanup_duplicate_squids()
        if getattr(self.squid, 'in_egg', False):
            self.squid.in_egg = False
            self._put_squid_in_shell()
        self.tamagotchi_logic.set_simulation_speed(1)
        self.tamagotchi_logic.start_autosave()

        # Get brain widget reference
        brain_widget = self.brain_window.brain_widget

        # Show tutorial if enabled
        if self.show_tutorial:
            self._schedule_for_game(1000, self.user_interface.show_tutorial_overlay)
        else:
            # === FIX START: Manual cleanup if tutorial is skipped ===
            if hasattr(brain_widget, 'is_tutorial_mode'):
                # Set the flag to False, which allows connections to draw
                brain_widget.is_tutorial_mode = False 
                
                # OPTIONAL: If setting the flag doesn't immediately refresh the links,
                # you may need to force a repaint. If the links are set to show,
                # a simple repaint will usually draw them once the block is gone.
                brain_widget.update() # Force repaint
            # === FIX END ===

            # Only open decoration window automatically (brain window already visible for new games)
            self._schedule_for_game(500, self.position_and_show_decoration_window)

    def show_tutorial_overlay(self):
        """Delegate to UI layer and ensure no duplicates remain"""
        # First do one more duplicate cleanup
        self.cleanup_duplicate_squids()
        
        # Then show the tutorial via the UI
        if hasattr(self, 'user_interface') and self.user_interface:
            self.user_interface.show_tutorial_overlay()

    def open_initial_windows(self):
        """Open brain window and decorations window"""
        # Open brain window
        if hasattr(self, 'brain_window'):
            self.brain_window.show()
            self.user_interface.brain_action.setChecked(True)

        # Open decorations window
        if hasattr(self.user_interface, 'decoration_window'):
            self.position_and_show_decoration_window()
            self.user_interface.decorations_action.setChecked(True)

    def cleanup_duplicate_squids(self):
        """Remove any duplicate squid items from the scene"""
        if not hasattr(self, 'user_interface') or not self.user_interface:
            return
            
        if not hasattr(self, 'squid') or not self.squid:
            return
            
        try:
            # Get the reference to our genuine squid item
            main_squid_item = self.squid.squid_item
            
            # Get all items in the scene
            all_items = self.user_interface.scene.items()
            
            # Track how many items we find and remove
            found_count = 0
            
            # Look for graphics items that could be duplicate squids
            for item in all_items:
                # Skip our genuine squid item
                if item == main_squid_item:
                    continue
                    
                # Only check QGraphicsPixmapItems
                if isinstance(item, QtWidgets.QGraphicsPixmapItem):
                    # Check if it has the same pixmap dimensions as our squid
                    if (hasattr(item, 'pixmap') and item.pixmap() and main_squid_item.pixmap() and
                        item.pixmap().width() == main_squid_item.pixmap().width() and
                        item.pixmap().height() == main_squid_item.pixmap().height()):
                        print(f"Found potential duplicate squid item - removing")
                        self.user_interface.scene.removeItem(item)
                        found_count += 1
            
            if found_count > 0:
                print(f"Cleaned up {found_count} duplicate squid items")
                # Force scene update
                self.user_interface.scene.update()
        
        except Exception as e:
            print(f"Error during cleanup: {str(e)}")

    def initialize_multiplayer_manually(self):
        """Manually initialize multiplayer plugin if needed"""
        try:
            # Import the plugin module directly
            import sys
            import os
            plugin_path = os.path.join(os.path.dirname(__file__), 'plugins', 'multiplayer')
            if plugin_path not in sys.path:
                sys.path.insert(0, plugin_path)
                
            import main as multiplayer_main
            
            # Create plugin instance
            multiplayer_plugin = multiplayer_main.MultiplayerPlugin()
            
            # Find it in plugin_manager and add the instance
            for plugin_name, plugin_data in self.plugin_manager.plugins.items():
                if plugin_name.lower() == "multiplayer":
                    plugin_data['instance'] = multiplayer_plugin
                    print(f"Manually added multiplayer plugin instance to {plugin_name}")
                    
                    # Initialize the plugin
                    if hasattr(multiplayer_plugin, 'setup'):
                        multiplayer_plugin.setup(self.plugin_manager)
                    
                    # Register menu actions
                    if hasattr(multiplayer_plugin, 'register_menu_actions'):
                        multiplayer_plugin.register_menu_actions()
                    
                    break
                    
            # Force the UI to refresh plugin menu
            self.user_interface.setup_plugin_menu(self.plugin_manager)
            
            #print("Manual multiplayer initialization complete")
            return True
            
        except Exception as e:
            print(f"Error in manual multiplayer initialization: {e}")
            import traceback
            traceback.print_exc()
            return False

def main():
    """Main entry point"""
    # CRITICAL for PyInstaller + multiprocessing on Windows
    multiprocessing.freeze_support()
    
    sys.excepthook = global_exception_handler

    parser = argparse.ArgumentParser(description="Dosidicus digital squid with a neural network")
    parser.add_argument('-p', '--personality', type=str, 
                       choices=[p.value for p in Personality], 
                       help='Specify squid personality')
    parser.add_argument('-d', '--debug', action='store_true', 
                       help='Enable debug mode with console logging')
    parser.add_argument('-nc', '--neurocooldown', type=int, 
                       help='Set neurogenesis cooldown in seconds')
    parser.add_argument('-c', '--clean', action='store_true',
                       help='Clean __pycache__ and logs folders before starting')
    parser.add_argument('-designer', '--designer', action='store_true',
                       help='Launch Brain Designer standalone')
    parser.add_argument(NETWORK_SELF_TEST, action='store_true',
                       help='Check that multiplayer networking works in this copy '
                            'of the game, and exit')
    args = parser.parse_args()

    # Perform cleanup if requested before logging setup
    if args.clean:
        perform_cleanup_and_exit()

    # Launch designer if flag is set
    if args.designer:
        print("Launching Brain Designer standalone...")
        try:
            # Import and run designer's main function
            try:
                from src import brain_designer
            except ImportError:
                import brain_designer
            
            # brain_designer.main() will parse sys.argv and handle -d and -c flags automatically
            brain_designer.main()
        except ImportError as e:
            print(f"Error: Could not import brain_designer module: {e}")
            sys.exit(1)
        except Exception as e:
            print(f"Error launching designer: {e}")
            sys.exit(1)
        return  # Exit after designer closes

    # Initialize logging (replaces previous global setup)
    setup_logging_configuration()
    
    print(f"    Personality: {args.personality}")
    print(f"    Debug mode: {args.debug}")
    print(f"    Cooldown {args.neurocooldown or 'will be loaded from config'}")

    # The brain runs Python on background threads (rendering, vision) as well
    # as on the UI thread, and only one of them can hold the interpreter lock
    # at a time. Every time Qt calls back into Python - a timer, a paint, a
    # click - the UI thread has to win the lock back, and by default a busy
    # background thread keeps it for up to 5 ms before it is made to let go.
    # Those waits add up into visible hitches. 1 ms keeps the UI thread's
    # wait short at a negligible cost in switching.
    sys.setswitchinterval(0.001)

    # Already made for the language splash (choose_language_first).
    from src.desktop_style import prepare_qt, install_style
    prepare_qt()                    # before the application exists
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    install_style(app)              # one font, one style, on every system
    
    try:
        personality = Personality(args.personality) if args.personality else None
        main_window = MainWindow(personality, args.debug, args.neurocooldown)
        main_window.show()
        sys.exit(app.exec_())
    except Exception as e:
        logging.exception("Fatal error in main")
        QtWidgets.QMessageBox.critical(None, "Error", 
                                     f"Critical error: {str(e)}\nSee dosidicus_log.txt for details.")

if __name__ == '__main__':
    main()
