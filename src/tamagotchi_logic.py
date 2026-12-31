from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtGui import QPixmap
import random
import os
import time
import zipfile
import json
import math
from .statistics_window import StatisticsWindow
from .save_manager import SaveManager
from .squid import Personality, Squid
from .ui import ResizablePixmapItem
from .brain_tool import SquidBrainWindow
from .learning import HebbianLearning
from .tint import rgb_of
from .interactions import RockInteractionManager
from .interactions2 import PoopInteractionManager
from .config_manager import ConfigManager
from .lifecycle import (Lifecycle, heal_in_sleep, EGG_HATCHING, CAUSE_STARVED,
                        CAUSE_NEGLECTED, CAUSE_SICKNESS, CAUSE_INJURED)
from .plugin_manager import PluginManager
from .brain_neuron_hooks import BrainNeuronHooks
from .brain_neuron_outputs import NeuronOutputMonitor
from .vision_worker import VisionWorker, create_squid_vision_state, extract_scene_objects

from .custom_brain_loader import (
    get_custom_brain_save_data, 
    restore_custom_brain_from_save,
    show_custom_brain_load_warning,
    has_custom_brain
)

# Performance tracking for Task Manager
try:
    from .task_manager import perf_tracker
    _PERF_TRACKING_AVAILABLE = True
except ImportError:
    _PERF_TRACKING_AVAILABLE = False

#: How much calmer a squid gets, each tick, while it is hiding in a plant.
PLANT_CALM_PER_TICK = 2.5

class TamagotchiLogic:

    def __init__(self, user_interface, squid, brain_window):
        self.config_manager = ConfigManager()
        self._propagating_debug_mode = False
        self.user_interface = user_interface
        self.mental_states_enabled = True
        self.squid = squid
        self.brain_window = brain_window
        self.brain_hooks = BrainNeuronHooks(self)

        # Innate reflexes. Not a second learning rule - every change it makes
        # goes through the brain's one recorded write path (see learning.py).
        # It was previously never instantiated, so get_recent_learning() could
        # only ever report "No learning data available".
        self.hebbian_learning = HebbianLearning(squid, brain_window)
        if squid is not None:
            squid.hebbian_learning = self.hebbian_learning

        # Initialize Vision Worker
        self.vision_worker = VisionWorker()
        self.vision_worker.visibility_update.connect(self.handle_vision_update)
        self.vision_worker.start()
        self.latest_vision_result = None
        
        # Initialize rock interaction manager with config
        self.rock_interaction = RockInteractionManager(
            squid=self.squid,
            logic=self,
            scene=self.user_interface.scene,
            message_callback=self.show_message,
            config_manager=self.config_manager
        )

        self.last_save_hash = None
        self.save_count = 0

        # Reproduction, parental starvation and the egg. The state itself is
        # the squid's (squid.lifecycle); this is the tank's side of it.
        self.lifecycle_config = self.config_manager.get_lifecycle_config()
        self.egg_item = None
        
        self.window_resize_cooldown = 0
        self.window_resize_cooldown_max = 20  # 20 updates before another resize can startle
        self.has_been_resized = False
        self.was_big = False
        self.debug_mode = False
        self.last_window_size = (1280, 900)  # Default size

        # Age tracking
        self.squid_birth_time = time.time()
        self.age_update_timer = QtCore.QTimer()
        self.age_update_timer.timeout.connect(self.update_squid_age)
        self.age_update_timer.start(5000)  # often enough to grow a pixel at a time

        # Decorations message system
        self.decorations_message_count = 0
        self.decorations_message_max = 3
        self.last_decorations_message_time = 0
        self.decorations_message_cooldown = 120  # 2 minutes in seconds
        self.decorations_message_check_interval = 300  # 5 minutes in seconds
        self.next_decorations_message_check = time.time() + random.randint(120, 300)  # 2-5 minutes from now

        
        self.mental_states_enabled = True 
        self.curious_cooldown = 0
        self.curious_cooldown_max = 20
        self.curious_interaction_cooldown = 1
        self.curious_interaction_cooldown_max = 5
        self.startle_cooldown = 1000
        self.startle_cooldown_max = 20 
        self.plant_calming_effect_counter = 0
        self.sleep_frame = 0

        # Add action tracking - new in 2.4.5.0
        self.recent_actions = []

        # Initialize save manager FIRST (before plugins)
        self.save_manager = SaveManager()
        
        # Initialize plugin manager
        self.plugin_manager = PluginManager()
        self.plugin_manager.set_tamagotchi_logic(self)

        # Initialize Monitor so handlers can register
        self.neuron_output_monitor = NeuronOutputMonitor(self)

        # Register all built-in sensors with the plugin manager
        # This makes them discoverable via plugin_manager.get_all_neuron_handler_info()
        self.plugin_manager.register_all_sensors(self)

        # Store save data that will be loaded later (needed for achievements)
        self._pending_save_data = None
    
        # Load save data FIRST (but don't apply it yet)
        save_data = self.save_manager.load_game()
        if save_data:
            self._pending_save_data = save_data
            print("✓ Save data loaded and cached for plugin initialization")

        # --- BLACKLIST MULTIPLAYER PLUGIN FROM AUTO-LOADING ---
        blacklisted = {"multiplayer"}
        discovered = self.plugin_manager.discover_plugins()
        for name in list(discovered.keys()):
            if name.lower() in blacklisted:
                del discovered[name]
                print(f"[PluginManager] Blacklisted '{name}' from auto-loading.")

        # Manually populate plugins dict to skip blacklisted ones
        self.plugin_manager.plugins.clear()
        self.plugin_manager.enabled_plugins.clear()

        for name, data in discovered.items():
            success = self.plugin_manager.load_plugin(name)
            if success and name != "multiplayer":
                self.plugin_manager.enabled_plugins.add(name)

        # Setup each loaded plugin (multiplayer is not in self.plugin_manager.plugins)
        for plugin_name, plugin_data in self.plugin_manager.plugins.items():
            instance = plugin_data.get('instance')
            if instance and hasattr(instance, 'setup') and not plugin_data.get('is_setup', False):
                try:
                    instance.setup(self.plugin_manager, self)
                    plugin_data['is_setup'] = True
                    print(f"✓ Setup plugin: {plugin_name}")
                except Exception as e:
                    print(f"Error setting up plugin {plugin_name}: {e}")

        # Update status bar with plugin information
        self.update_status_bar()
                    
        # Trigger startup hook
        self.plugin_manager.trigger_hook("on_startup",
                                        tamagotchi_logic=self,
                                        squid=self.squid,
                                        user_interface=self.user_interface)

        # Initialize core attributes first
        self.simulation_speed = 1  # Default to 1x speed
        self.base_interval = 1000  # 1000ms = 1 second base interval
        self.base_food_speed = 90  # pixels per update at 1x speed

        # Initialize game objects BEFORE load_game()
        self.food_items = []
        self.max_food = 3
        from .display_scaling import DisplayScaling
        self.food_width = DisplayScaling.points(64)
        self.food_height = DisplayScaling.points(64)
        self.poop_items = []
        self.max_poop = 3
        self.points = 0

        # Caches scene items to avoid iterating the entire scene every tick
        self._decoration_cache = []
        self._decoration_cache_time = 0
        self._decoration_cache_interval = 0.3  # Rebuild cache every 300ms max

        # Flag to indicate the first instance of the application start
        self.is_first_instance = True

        # Initialize a timer for the initial delay if it's the first instance
        if self.is_first_instance:
            self.initial_delay_timer = QtCore.QTimer()
            self.initial_delay_timer.setSingleShot(True)
            self.initial_delay_timer.timeout.connect(self.allow_initial_startle)
            self.initial_delay_timer.start(60000)  # 60000 ms = 1 minute
            self.initial_startle_allowed = False

        # Initialize neurogenesis triggers with all required keys
        self.neurogenesis_triggers = {
            'novel_objects': 0,
            'high_stress_cycles': 0,
            'positive_outcomes': 0
        }
        self.new_object_encountered = False
        self.recent_positive_outcome = False

        # Setup timers with required arguments
        self.setup_timers()

        # Initialize thought system
        if hasattr(self.brain_window, 'add_thought'):
            self.add_thought = self.brain_window.add_thought
        else:
            self.thought_log = []
            self.add_thought = self._log_thought

        # Connect menu actions
        self.user_interface.feed_action.triggered.connect(self.feed_squid)
        self.user_interface.clean_action.triggered.connect(self.clean_environment)
        self.user_interface.connect_view_cone_action(self.squid.toggle_view_cone)
        self.user_interface.medicine_action.triggered.connect(self.give_medicine)
        self.user_interface.debug_action.triggered.connect(self.toggle_debug_mode)

        # Window setup
        self.user_interface.window.resizeEvent = self.handle_window_resize

        # Initialize state tracking
        self.last_clean_time = 0
        self.clean_cooldown = 60
        self.cleanliness_threshold_time = 0
        self.hunger_threshold_time = 0
        self.needle_item = None
        self.lights_on = True

        # Initialize statistics window
        self.statistics_window = StatisticsWindow(squid)
        squid.statistics_window = self.statistics_window
        self.statistics_window.show()
        
        # NOW load the game after statistics_window exists AND plugins are initialized
        self.load_game()

        # Setup additional timers
        self.score_update_timer = QtCore.QTimer()
        self.score_update_timer.timeout.connect(self.update_score)
        self.score_update_timer.start(5000)

        self.brain_update_timer = QtCore.QTimer()
        self.brain_update_timer.timeout.connect(self.update_squid_brain)
        self.brain_update_timer.start(1000)

        self.autosave_timer = QtCore.QTimer()
        self.autosave_timer.timeout.connect(self.autosave)

        # Initialize goal neurons
        self.squid.satisfaction = 50
        self.squid.anxiety = 10
        self.squid.curiosity = 55

        # Connect neurogenesis signal to show icon and store long-term memory
        if hasattr(self.brain_window, 'brain_widget'):
            self.brain_window.brain_widget.neuronCreated.connect(self._on_neurogenesis_icon_and_memory)
            self.refresh_neuron_count()

    def handle_vision_update(self, result):
        """Cache the latest vision result and push to brain immediately."""
        self.latest_vision_result = result
        # [FIX] Push to brain now. Waiting for the 1-second timer causes lag/flicker.
        self.apply_input_neurons_to_brain()

    def _on_neurogenesis_icon_and_memory(self, neuron_name: str):
        """Called when a new neuron is created via neurogenesis.
        Shows images/ng.png above the squid's head for 4 seconds
        and records a long-term memory of the event.
        """
        brain_widget = getattr(self.brain_window, 'brain_widget', None)
        neuron_type = None
        current_count = None

        if brain_widget:
            current_count = self._live_neuron_count()
            neurogenesis = getattr(brain_widget, 'enhanced_neurogenesis', None)
            functional_neurons = getattr(neurogenesis, 'functional_neurons', {})
            functional_neuron = functional_neurons.get(neuron_name)
            neuron_type = getattr(functional_neuron, 'neuron_type', None)

            if neuron_type is None:
                details = getattr(brain_widget, 'neurogenesis_data', {}).get(
                    'new_neurons_details', {}
                ).get(neuron_name, {})
                neuron_type = details.get('trigger_type')

        self.track_neuron_creation(neuron_type, current_count)

        # The creation signal is emitted before optional pruning. Re-observe
        # the settled live count on the next event-loop turn without reducing
        # the lifetime maximum recorded at birth.
        QtCore.QTimer.singleShot(0, self.refresh_neuron_count)

        # Show the ng icon above the squid's head for 4 seconds
        if hasattr(self.squid, 'show_neurogenesis_icon'):
            self.squid.show_neurogenesis_icon()
            QtCore.QTimer.singleShot(4000, self.squid.hide_neurogenesis_icon)

        # Store a long-term memory
        if hasattr(self.squid, 'memory_manager'):
            self.squid.memory_manager.add_long_term_memory(
                'neurogenesis',
                f'neurogenesis_{time.time():.0f}',
                {
                    'description': 'GREW A NEW NEURON VIA NEUROGENESIS!',
                    'neuron_name': neuron_name,
                    'timestamp': time.time(),
                    'icon': 'images/ng.png'
                }
            )

    def _initialize_plugins(self):
        """Initialize all plugins before loading game data"""
        # --- BLACKLIST MULTIPLAYER PLUGIN FROM AUTO-LOADING ---
        blacklisted = {"multiplayer"}  # lowercase plugin key
        discovered = self.plugin_manager.discover_plugins()
        
        for name in list(discovered.keys()):
            if name.lower() in blacklisted:
                del discovered[name]
                print(f"[PluginManager] Blacklisted '{name}' from auto-loading.")

        # Clear existing plugins
        self.plugin_manager.plugins.clear()
        self.plugin_manager.enabled_plugins.clear()

        # Load all discovered plugins (except multiplayer)
        for name, data in discovered.items():
            success = self.plugin_manager.load_plugin(name)
            if success and name != "multiplayer":
                self.plugin_manager.enabled_plugins.add(name)

        # Setup each loaded plugin
        for plugin_name, plugin_data in self.plugin_manager.plugins.items():
            instance = plugin_data.get('instance')
            if instance and hasattr(instance, 'setup') and not plugin_data.get('is_setup', False):
                try:
                    instance.setup(self.plugin_manager, self)
                    plugin_data['is_setup'] = True
                    print(f"✓ Setup plugin: {plugin_name}")
                except Exception as e:
                    print(f"Error setting up plugin {plugin_name}: {e}")

        # Update status bar with plugin information
        self.update_status_bar()
                    
        # Trigger startup hook
        self.plugin_manager.trigger_hook("on_startup", 
                                        tamagotchi_logic=self,
                                        squid=self.squid,
                                        user_interface=self.user_interface)
        

    def update_squid_age(self):
        """Refresh the age projection from the persistent model clock."""
        if hasattr(self.squid, 'grow'):
            self.squid.grow()
        self._refresh_statistics_tab()

    def _refresh_statistics_tab(self):
        """Refresh the optional statistics projection without owning data."""
        brain_window = getattr(self, 'brain_window', None)
        statistics_tab = getattr(brain_window, 'statistics_tab', None)
        if statistics_tab:
            statistics_tab.update_statistics()

    def record_statistic_event(self, event_name, amount=1):
        """Record one discrete event on the model, then refresh the view."""
        statistics = getattr(getattr(self, 'squid', None), 'statistics', None)
        if not statistics or not statistics.increment(event_name, amount):
            return False

        self._refresh_statistics_tab()
        return True

    def track_distance(self, distance):
        """Record movement on the model, then refresh the optional view."""
        statistics = getattr(getattr(self, 'squid', None), 'statistics', None)
        if not statistics:
            return

        statistics.add_distance(distance)
        self._refresh_statistics_tab()


    def track_poop_thrown(self):
        self.record_statistic_event('poops_thrown')

    def update_highest_anxiety(self, value):
        statistics = getattr(getattr(self, 'squid', None), 'statistics', None)
        if statistics:
            statistics.highest_anxiety = max(
                statistics.highest_anxiety,
                value,
            )
            self._refresh_statistics_tab()

    def update_lowest_happiness(self, value):
        statistics = getattr(getattr(self, 'squid', None), 'statistics', None)
        if statistics:
            statistics.lowest_happiness = min(
                statistics.lowest_happiness,
                value,
            )
            self._refresh_statistics_tab()

    def update_max_memories(self):
        statistics = getattr(getattr(self, 'squid', None), 'statistics', None)
        memory_manager = getattr(getattr(self, 'squid', None), 'memory_manager', None)
        if statistics and memory_manager:
            statistics.observe_memory_counts(
                len(memory_manager.short_term_memory),
                len(memory_manager.long_term_memory),
            )
            self._refresh_statistics_tab()

    

    def set_squid(self, squid):
        self.squid = squid
        # The brain is built before the squid exists, so this is the first
        # moment its personality is known - and personality is innate, so it
        # belongs in the newborn's synapses rather than in a rule applied to
        # its decisions later. See BrainWidget.apply_personality_bias.
        bw = getattr(getattr(self, 'brain_window', None), 'brain_widget', None)
        personality = getattr(squid, 'personality', None)
        if bw is not None and personality is not None:
            try:
                bw.apply_personality_bias(personality)
            except Exception as e:
                print(f"[Personality] could not tilt innate reflexes: {e}")

    def set_brain_window(self, brain_window):
        self.brain_window = brain_window

    def set_mental_states_enabled(self, enabled):
        self.mental_states_enabled = enabled
        self.squid.mental_state_manager.set_mental_states_enabled(enabled)

    def get_health_history(self, limit=100):
        """
        Returns historical health data for the squid.
        
        Args:
            limit (int): Maximum number of data points to return (default: 100)
            
        Returns:
            list: A list of (timestamp, health_value) tuples, newest first
        """
        # Initialize health history if it doesn't exist
        if not hasattr(self, '_health_history'):
            self._health_history = []
        
        # Return a copy of the history, limited to the requested number of points
        return self._health_history[-limit:]

    

    def reset_squid_status(self):
        """Reset squid status to default state after temporary actions"""
        if self.squid and "eating" in self.squid.status.lower():
            # Choose default status based on personality
            if self.squid.personality == Personality.TIMID:
                self.squid.status = "cautiously exploring"
            elif self.squid.personality == Personality.ADVENTUROUS:
                self.squid.status = "boldly exploring"
            else:
                self.squid.status = "roaming"
            
            # Ensure is_eating flag is also cleared
            self.squid.is_eating = False



    def get_decision_data(self):
        """Package decision-making information for visualization based on DecisionEngine"""
        # Default empty data structure
        decision_data = {
            'timestamp': time.strftime("%H:%M:%S"),
            'inputs': {},
            'active_memories': [],
            'possible_actions': [],
            'final_decision': "unknown",
            'confidence': 0.0,
            'processing_time': 0,
            'personality_influence': getattr(self.squid, 'personality', 'unknown'),
            'weights': {},
            'adjusted_weights': {},
            'randomness': {}
        }
        
        if not hasattr(self, 'squid') or not self.squid:
            return decision_data
            
        try:
            # Get current state for inputs
            decision_data['inputs'] = {
                "hunger": self.squid.hunger,
                "happiness": self.squid.happiness,
                "cleanliness": self.squid.cleanliness,
                "sleepiness": self.squid.sleepiness,
                "satisfaction": self.squid.satisfaction,
                "anxiety": self.squid.anxiety,
                "curiosity": self.squid.curiosity,
                "is_sick": self.squid.is_sick,
                "is_sleeping": self.squid.is_sleeping,
                "has_food_visible": bool(self.squid.get_visible_food()),
                "carrying_rock": getattr(self.squid, 'carrying_rock', False),
            }
            
            # Capture decision engine logic before making the decision
            decision_data['final_decision'] = self.squid.status
            
            # Get active memories
            if hasattr(self.squid, 'memory_manager'):
                active_memories = self.squid.memory_manager.get_active_memories_data(3)
                decision_data['active_memories'] = [
                    f"{mem.get('category', 'memory')}: {str(mem.get('formatted_value', ''))[:50]}"
                    for mem in active_memories
                ]
            
            # Simulate processing time (would be cool to measure actual time)
            decision_data['processing_time'] = random.randint(20, 100)
            
            # Confidence of the decision (higher for more extreme weight differences)
            # Here we're estimating based on the squid's state and randomizing a bit
            base_confidence = 0.5
            # Adjust confidence based on state extremes
            for key, value in decision_data['inputs'].items():
                if isinstance(value, (int, float)) and value > 80:
                    base_confidence += 0.1  # More confident with extreme values
                elif isinstance(value, (int, float)) and value < 20:
                    base_confidence += 0.1
            # Cap and add randomness
            base_confidence = min(0.9, base_confidence)
            decision_data['confidence'] = base_confidence + random.uniform(-0.1, 0.1)
            
            # Get brain network state. This used to read self.squid_brain_window,
            # an attribute that lives on Ui and never on TamagotchiLogic, so the
            # dict was always empty and every weight below fell through to its
            # hard-coded default of 50.
            brain_state = {}
            if getattr(self, 'brain_window', None) is not None:
                brain_state = getattr(self.brain_window, 'brain_widget', None)
                brain_state = dict(brain_state.state) if brain_state is not None else {}
            
            # Calculate decision weights (replicating the logic from DecisionEngine)
            weights = {
                "exploring": brain_state.get("curiosity", 50) * 0.8 * (1 - (brain_state.get("anxiety", 50) / 100)),
                "eating": brain_state.get("hunger", 50) * 1.2 if self.squid.get_visible_food() else 0,
                "approaching_rock": brain_state.get("curiosity", 50) * 0.7 if not getattr(self.squid, 'carrying_rock', False) else 0,
                "throwing_rock": brain_state.get("satisfaction", 50) * 0.7 if getattr(self.squid, 'carrying_rock', False) else 0,
                "avoiding_threat": brain_state.get("anxiety", 50) * 0.9,
                "organizing": brain_state.get("satisfaction", 50) * 0.5
            }
            
            decision_data['weights'] = weights
            
            # Apply personality modifiers (replicating logic from DecisionEngine)
            adjusted_weights = weights.copy()
            
            # Personality modifiers from the DecisionEngine
            if self.squid.personality.value == "timid":
                adjusted_weights["avoiding_threat"] *= 1.5
                adjusted_weights["approaching_rock"] *= 0.7
            elif self.squid.personality.value == "adventurous":
                adjusted_weights["exploring"] *= 1.3
                adjusted_weights["approaching_rock"] *= 1.2
            elif self.squid.personality.value == "greedy":
                adjusted_weights["eating"] *= 1.5
                
            decision_data['adjusted_weights'] = adjusted_weights
            
            # Generate random factors for each action
            randomness = {}
            for action in weights.keys():
                randomness[action] = random.uniform(0.85, 1.15)
            
            decision_data['randomness'] = randomness
            
            # Possible actions
            decision_data['possible_actions'] = [
                action for action, weight in adjusted_weights.items()
                if weight > 0
            ]
        except Exception as e:
            print(f"Error generating decision data: {str(e)}")
            import traceback
            traceback.print_exc()
        
        return decision_data
    
    def give_rl_reward(self, reward):
        """
        Feed a scalar reward into the DecisionEngine's Q-learning update.
        Call this immediately after the action finishes.
        """
        de = getattr(self.squid, '_decision_engine', None) if hasattr(self, 'squid') else None
        # DecisionEngine v4 carries no Q-table; this only runs if a future
        # engine provides one. It used to read `decision_engine` (no underscore),
        # an attribute that never exists, so it was unreachable either way.
        if de is not None and hasattr(de, 'ql') and hasattr(de, 'get_state_index'):
            if getattr(de, 'last_state', None) is not None and getattr(de, 'last_action', None) is not None:
                # Build next state from current squid state
                next_state = de.get_state_index({
                    "hunger": self.squid.hunger,
                    "happiness": self.squid.happiness,
                    "anxiety": self.squid.anxiety,
                    "curiosity": self.squid.curiosity
                })
                # Update Q-table
                de.ql.update(de.last_state, de.last_action, reward, next_state)

    def get_active_memories(self):
        # Get raw memory objects instead of display strings
        memories = self.squid.memory_manager.get_all_short_term_memories(raw=True)[:3]
        return [f"{m['category']}: {m['value']}" for m in memories]

    def get_available_actions(self):
        return ["search_for_food", "explore", "sleep", "move_randomly", "interact_object"]

    def get_recent_learning(self):
        """Get last 3 significant weight changes"""
        if hasattr(self.squid, 'hebbian_learning') and self.squid.hebbian_learning:
            try:
                learning_data = self.squid.hebbian_learning.get_learning_data()
                return [f"{n1}-{n2}: {delta:.2f}" for _,n1,n2,delta in learning_data[-3:]]
            except AttributeError:
                return ["Learning system initializing"]
        return ["No learning data available"]
    

    def get_current_state(self):
        """Get current sensory inputs and status"""
        return {
            'hunger': self.squid.hunger,
            'happiness': self.squid.happiness,
            'cleanliness': self.squid.cleanliness,
            'sleepiness': self.squid.sleepiness,
            'satisfaction': self.squid.satisfaction,
            'anxiety': self.squid.anxiety,
            'curiosity': self.squid.curiosity,
            'is_sick': self.squid.is_sick,
            'near_food': len(self.squid.get_visible_food()) > 0,
            'near_poop': len(self.poop_items) > 0
        }

    def get_active_memories(self):
        memories = self.squid.memory_manager.get_active_memories_data(3)
        return [f"{m['category']}: {m['formatted_value']}" for m in memories]

    def get_available_actions(self):
        """List of currently available actions"""
        actions = ["explore", "sleep", "move_randomly"]
        if self.squid.hunger > 50:
            actions.append("search_for_food")
        if self.squid.curiosity > 60:
            actions.append("investigate_object")
        return actions

    def update_from_brain(self, brain_state):   # Communication between brain tool and Squid
        if self.squid is not None:
            for key, value in brain_state.items():
                if hasattr(self.squid, key):
                    setattr(self.squid, key, value)

            # Handle special cases
            if brain_state['sleepiness'] >= 100 and not self.squid.is_sleeping:
                self.squid.go_to_sleep()
            elif brain_state['sleepiness'] < 50 and self.squid.is_sleeping:
                self.squid.wake_up()

            if brain_state['direction'] != self.squid.squid_direction:
                self.squid.squid_direction = brain_state['direction']
                self.squid.move_squid()

        self.update_statistics()
        self.user_interface.scene.update()


    def update_decoration_learning(self, effects):
        if not effects:
            return

        # Get the current state of the squid
        current_state = {
            "hunger": self.squid.hunger,
            "happiness": self.squid.happiness,
            "cleanliness": self.squid.cleanliness,
            "sleepiness": self.squid.sleepiness,
            "satisfaction": self.squid.satisfaction,
            "anxiety": self.squid.anxiety,
            "curiosity": self.squid.curiosity
        }

        # Update the brain based on the decoration effects
        for stat, boost in effects.items():
            if stat in current_state:
                # Increase the connection strength between the affected stat and satisfaction
                self.brain_window.brain_widget.strengthen_connection(stat, 'satisfaction', boost * 0.01)
                
                # If the boost is significant, also strengthen connection with happiness
                if boost > 5:
                    self.brain_window.brain_widget.strengthen_connection(stat, 'happiness', boost * 0.005)

        # Update the squid's memory
        decoration_memory = {
            "category": "decorations",
            "effects": effects,
            "timestamp": time.time()
        }
        self.squid.memory_manager.add_short_term_memory('decorations', str(time.time()), decoration_memory)

        # If this is a significant effect, consider transferring to long-term memory
        if any(boost > 10 for boost in effects.values()):
            self.squid.memory_manager.transfer_to_long_term_memory('decorations', str(time.time()))


    def _log_thought(self, thought):
        self.thought_log.append(thought)
        print(f"Squid thought: {thought}")

    def check_for_decoration_attraction(self):
        squid_x = self.squid.squid_x
        squid_y = self.squid.squid_y
        
        active_decorations = self.get_nearby_decorations(squid_x, squid_y)
        
        if active_decorations:
            self.apply_decoration_effects(active_decorations)
            
            # NEW: Check for plant contact and update status
            is_hiding = False
            for decoration in active_decorations:
                if hasattr(decoration, 'category') and decoration.category == 'plant':
                    if decoration.collidesWithItem(self.squid.squid_item):
                        self.squid.status = "hiding behind plant"
                        is_hiding = True
                        break  # Squid can only hide behind one plant at a time
            
            if not is_hiding and self.squid.status == "hiding behind plant":
                self.squid.status = "roaming" # Or another default status
                
            # Move decorations
            for decoration in active_decorations:
                decoration_pos = decoration.pos()
                if decoration_pos.x() < squid_x:
                    self.move_decoration(decoration, 5)  # Move right
                else:
                    self.move_decoration(decoration, -5)  # Move left

    def get_nearby_decorations(self, x, y, radius=100):
        """
        Get decorations near a position.
        
        PERFORMANCE FIX: Uses cached decoration list to avoid
        iterating through all scene items every frame.
        """
        current_time = time.time()
        
        # Rebuild cache if stale (every 300ms or on first call)
        if (current_time - self._decoration_cache_time > self._decoration_cache_interval
            or not self._decoration_cache):
            self._decoration_cache = []
            for item in self.user_interface.scene.items():
                if isinstance(item, ResizablePixmapItem):
                    # Cache both the item and its center point
                    center = item.sceneBoundingRect().center()
                    self._decoration_cache.append((item, center.x(), center.y()))
            self._decoration_cache_time = current_time
        
        # Filter from cache using squared distance (avoids expensive sqrt)
        nearby_decorations = []
        radius_sq = radius * radius
        for item, cx, cy in self._decoration_cache:
            dist_sq = (cx - x) ** 2 + (cy - y) ** 2
            if dist_sq <= radius_sq:
                nearby_decorations.append(item)
        
        return nearby_decorations
    
    def invalidate_decoration_cache(self):
        """
        Call this when decorations are added/removed to force cache rebuild.
        """
        self._decoration_cache_time = 0
    
    def investigate_object(self):
        if self.detected_object_position:
            self.move_towards(self.detected_object_position[0], self.detected_object_position[1])
            
            # Add thoughts
            self.brain_window.add_thought("Investigating unknown object")
            
            if self.distance_to(self.detected_object_position[0], self.detected_object_position[1]) < 20:
                object_item = self.tamagotchi_logic.get_item_at_position(self.detected_object_position[0], self.detected_object_position[1])
                if object_item:
                    if isinstance(object_item, Food):
                        self.brain_window.add_thought("Unknown object appears to be food")
                        self.eat() 
                        self.brain_window.add_thought("Ate the food!")
                    elif isinstance(object_item, Decoration):
                        self.brain_window.add_thought("Unknown object appears to be a decoration")
                        self.interact_with_decoration(object_item)

                self.object_visible = False
                self.detected_object_position = None
    
    def check_collision_with_cheese(self, cheese_item):
        if self.squid.personality == Personality.STUBBORN:
            return False  # Stubborn squids never collide with cheese
        
        squid_rect = self.squid.boundingRect().translated(self.squid.squid_x, self.squid.squid_y)
        cheese_rect = cheese_item.boundingRect().translated(cheese_item.pos())
        
        return squid_rect.intersects(cheese_rect)
    
    def move_decoration(self, decoration, dx):
        current_pos = decoration.pos()
        new_x = current_pos.x() + dx
        
        # Ensure the decoration stays within the scene boundaries
        scene_rect = self.user_interface.scene.sceneRect()
        new_x = max(scene_rect.left(), min(new_x, self.user_interface.window_width - decoration.boundingRect().width()))
        
        # Use QVariantAnimation because QGraphicsPixmapItem does not inherit from QObject.
        # This animation will interpolate the position value for us.
        animation = QtCore.QVariantAnimation()
        animation.setStartValue(current_pos)
        animation.setEndValue(QtCore.QPointF(new_x, current_pos.y()))
        animation.setDuration(300)  # 300 ms duration
        animation.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        
        # Connect the animation's valueChanged signal to the item's setPos method
        animation.valueChanged.connect(decoration.setPos)
        
        # Store the animation object to prevent it from being garbage collected
        decoration._animation = animation
        
        # Start the animation and have it delete itself when finished
        animation.start(QtCore.QAbstractAnimation.DeleteWhenStopped)

    def apply_decoration_effects(self, active_decorations):
        """Apply effects from nearby decorations"""
        if not active_decorations:
            return

        effects = {}
        strongest_effect = 0
        strongest_decoration = None

        for decoration in active_decorations:
            if not hasattr(decoration, 'filename') or decoration.filename is None:
                continue
            if not hasattr(decoration, 'stat_modifiers') or not decoration.stat_modifiers:
                continue

            # Find the decoration with the strongest effect (absolute value)
            max_modifier = max(abs(val) for val in decoration.stat_modifiers.values())
            if max_modifier > strongest_effect:
                strongest_effect = max_modifier
                strongest_decoration = decoration

        if strongest_decoration:
            # Apply stat modifiers additively
            for stat, modifier in strongest_decoration.stat_modifiers.items():
                if hasattr(self.squid, stat):
                    current_value = getattr(self.squid, stat)
                    new_value = current_value + modifier
                    # Clamp the value between 0 and 100
                    new_value = max(0, min(100, new_value))
                    setattr(self.squid, stat, new_value)
                    effects[stat] = modifier

            # Apply category-specific effects
            if strongest_decoration.category == 'plant':
                old_cleanliness = self.squid.cleanliness
                self.squid.cleanliness = min(self.squid.cleanliness + 5, 100)
                effects['cleanliness'] = effects.get('cleanliness', 0) + (self.squid.cleanliness - old_cleanliness)
            elif strongest_decoration.category == 'rock':
                old_satisfaction = self.squid.satisfaction
                self.squid.satisfaction = min(self.squid.satisfaction + 5, 100)
                effects['satisfaction'] = effects.get('satisfaction', 0) + (self.squid.satisfaction - old_satisfaction)

        if strongest_decoration and hasattr(strongest_decoration, 'filename') and strongest_decoration.filename is not None:
            self.squid.memory_manager.add_short_term_memory('decorations', strongest_decoration.filename, effects)
        else:
            if effects:
                self.squid.memory_manager.add_short_term_memory('decorations', 'nearby_decorations', effects)

        if effects:
            self.update_decoration_learning(effects)

    def check_decoration_startle(self, active_decorations):
        if not self.mental_states_enabled:
            return

        if self.startle_cooldown > 0:
            return

        # Very low chance of being startled by decorations
        decoration_startle_chance = 0.001 * len(active_decorations)  # 0.1% chance per decoration

        # Increase chance if anxiety is high
        if self.squid.anxiety > 70:
            decoration_startle_chance *= (self.squid.anxiety / 50)

        if random.random() < decoration_startle_chance:
            self.startle_squid()
            self.show_message("Squid was startled by a decoration!")
            self.brain_window.add_thought("Startled by a decoration!")

    def show_decoration_message(self, decoration):
        category = decoration.category
        messages = {
            'plant': [
                "Squid seems fascinated by the plants!",
                "Your squid is enjoying the greenery.",
                "The plant decoration is making your squid happy."
            ],
            'rock': [
                "Your squid is exploring the rocky terrain.",
                "Squid seems intrigued by the rock formation.",
                "The rock decoration provides a nice hiding spot for your squid."
            ]
        }

        if category in messages:
            message = random.choice(messages[category])
        else:
            message = "Squid is interacting with the decoration."

        self.user_interface.show_message(message)

    def setup_speed_menu(self):
        speed_menu = self.user_interface.menu_bar.addMenu('Speed')

        speed_actions = {
            "Pause": 0,
            "1x": 1,
            "2x": 2,
            "4x": 4
        }

        for label, speed in speed_actions.items():
            action = QtWidgets.QAction(label, self.user_interface.window)
            action.triggered.connect(lambda checked, s=speed: self.set_simulation_speed(s))
            speed_menu.addAction(action)

    

    def set_simulation_speed(self, speed):
        """Set the simulation speed and notify plugins of the change"""
        # Store current speed before changing (default to 1 if not set)
        previous_speed = getattr(self, 'simulation_speed', 1)
        
        # Apply new speed
        self.simulation_speed = speed
        self.update_timers()
        
        # Clear any pause messages if unpausing
        if previous_speed == 0 and speed > 0:
            # Remove any existing message items
            if hasattr(self, 'user_interface') and hasattr(self.user_interface, 'scene'):
                for item in self.user_interface.scene.items():
                    if isinstance(item, QtWidgets.QGraphicsTextItem):
                        self.user_interface.scene.removeItem(item)
        
        # Update dependent systems
        if hasattr(self, 'squid'):
            self.squid.set_animation_speed(speed)
        
        if hasattr(self, 'brain_window'):
            self.brain_window.set_pause_state(speed == 0)

        # Safety check before plugin hook
        if not hasattr(self, 'plugin_manager'):
            self.plugin_manager = PluginManager()  # Ensure plugin manager exists
            
        # Call plugin hook with both speeds
        self.plugin_manager.trigger_hook(
            "on_speed_change",
            tamagotchi_logic=self,
            old_speed=previous_speed,  # Now properly defined
            new_speed=speed
        )
        
        print(f"\033[38;5;208;1m >> Simulation speed: {speed}x\033[0m")


    def setup_timers(self, scene=None, message_callback=None):
        """Setup all timers including rock interaction timers"""
        # Initialize core timers
        self.simulation_timer = QtCore.QTimer()
        self.simulation_timer.timeout.connect(self.update_simulation)
        
        # Set default simulation speed
        if not hasattr(self, 'simulation_speed'):
            self.simulation_speed = 1
        
        # Configure initial timer intervals
        self.update_timers()
        
        # Score update timer
        self.score_update_timer = QtCore.QTimer()
        self.score_update_timer.timeout.connect(self.update_score)
        self.score_update_timer.start(5000)  # 5 seconds
        
        # Brain update timer
        self.brain_update_timer = QtCore.QTimer()
        self.brain_update_timer.timeout.connect(self.update_squid_brain)
        self.brain_update_timer.start(1000)  # 1 second
        
        # Autosave timer
        self.autosave_timer = QtCore.QTimer()
        self.autosave_timer.timeout.connect(self.autosave)
        
        # Configure rock interaction timers
        # ===== PERFORMANCE FIX: Increased interval from 100ms to 200ms =====
        if hasattr(self, 'rock_interaction'):
            self.rock_interaction.setup_timers(interval=200)

        # Set up poop interaction
        # ===== PERFORMANCE FIX: Increased interval from 100ms to 200ms =====
        if hasattr(self, 'poop_interaction'):
            self.poop_interaction.setup_timers(interval=200)
        
        # Start the simulation timer
        self.simulation_timer.start()

    def update_timers(self):
        """Update timer intervals based on current simulation speed"""
        if not hasattr(self, 'base_interval'):
            self.base_interval = 1000  # Ensure base_interval exists
            
        if not hasattr(self, 'simulation_speed'):
            self.simulation_speed = 1
            
        if self.simulation_speed == 0:
            self.simulation_timer.stop()
            # Also stop brain-related timers when paused
            if hasattr(self, 'brain_window') and self.brain_window:
                if hasattr(self.brain_window, 'hebbian_timer'):
                    self.brain_window.hebbian_timer.stop()
                if hasattr(self.brain_window, 'countdown_timer'):
                    self.brain_window.countdown_timer.stop()
        else:
            interval = max(10, self.base_interval // self.simulation_speed)  # Ensure minimum interval
            self.simulation_timer.start(interval)
            
            # Update hebbian learning timer if it exists
            if hasattr(self, 'brain_window') and self.brain_window:
                if hasattr(self.brain_window, 'hebbian_timer'):
                    # Get the base learning interval from config
                    base_learning_interval = self.brain_window.config.hebbian.get('learning_interval', 30000)
                    # Scale the interval inversely with simulation speed
                    new_learning_interval = max(1000, int(base_learning_interval / self.simulation_speed))
                    self.brain_window.hebbian_timer.setInterval(new_learning_interval)
                    
                    # Update the countdown timer's initial value
                    if hasattr(self.brain_window, 'hebbian_countdown_seconds'):
                        self.brain_window.hebbian_countdown_seconds = int(new_learning_interval / 1000)
                    
                    # Restart countdown timer if it was stopped
                    if hasattr(self.brain_window, 'countdown_timer'):
                        if not self.brain_window.countdown_timer.isActive():
                            self.brain_window.countdown_timer.start(1000)
                
                # Update neurogenesis cooldown if the system exists
                if hasattr(self.brain_window, 'brain_widget') and hasattr(self.brain_window.brain_widget, 'enhanced_neurogenesis'):
                    # The neurogenesis system uses time-based cooldowns, so we need to adjust how time passes
                    # This is handled by the base cooldown time in the config
                    neuro_system = self.brain_window.brain_widget.enhanced_neurogenesis
                    if hasattr(neuro_system, 'config'):
                        # Store the base cooldown if not already stored
                        if not hasattr(neuro_system, 'base_cooldown'):
                            neuro_system.base_cooldown = neuro_system.config.neurogenesis.get('cooldown', 120)
                        # Scale cooldown inversely with simulation speed
                        neuro_system.config.neurogenesis['cooldown'] = max(10, int(neuro_system.base_cooldown / self.simulation_speed))


    def stop(self):
        """Stop all timers and clean up resources"""
        brain_widget = getattr(
            getattr(self, 'brain_window', None),
            'brain_widget',
            None,
        )
        neuron_created = getattr(brain_widget, 'neuronCreated', None)
        if neuron_created:
            try:
                neuron_created.disconnect(
                    self._on_neurogenesis_icon_and_memory
                )
            except (TypeError, RuntimeError):
                pass

        # Stop Vision Worker
        if hasattr(self, 'vision_worker') and self.vision_worker:
            self.vision_worker.stop()
            self.vision_worker.wait()

        # Stop main timers
        if hasattr(self, 'simulation_timer') and self.simulation_timer:
            self.simulation_timer.stop()
        
        if hasattr(self, 'score_update_timer') and self.score_update_timer:
            self.score_update_timer.stop()
        
        if hasattr(self, 'brain_update_timer') and self.brain_update_timer:
            self.brain_update_timer.stop()
        
        if hasattr(self, 'autosave_timer') and self.autosave_timer:
            self.autosave_timer.stop()
        
        if hasattr(self, 'age_update_timer') and self.age_update_timer:
            self.age_update_timer.stop()
        
        if hasattr(self, 'initial_delay_timer') and self.initial_delay_timer:
            self.initial_delay_timer.stop()
        
        # Stop rock interaction timers
        if hasattr(self, 'rock_interaction') and self.rock_interaction:
            if hasattr(self.rock_interaction, 'rock_test_timer') and self.rock_interaction.rock_test_timer:
                self.rock_interaction.rock_test_timer.stop()
            if hasattr(self.rock_interaction, 'throw_animation_timer') and self.rock_interaction.throw_animation_timer:
                self.rock_interaction.throw_animation_timer.stop()
            for flight in getattr(self.rock_interaction, '_visitor_flights', []):
                flight.throw_animation_timer.stop()
        
        # Stop poop interaction timers
        if hasattr(self, 'poop_interaction') and self.poop_interaction:
            if hasattr(self.poop_interaction, 'poop_timer') and self.poop_interaction.poop_timer:
                self.poop_interaction.poop_timer.stop()
        
        # Stop brain window timers
        if hasattr(self, 'brain_window') and self.brain_window:
            if hasattr(self.brain_window, 'hebbian_timer') and self.brain_window.hebbian_timer:
                self.brain_window.hebbian_timer.stop()
            if hasattr(self.brain_window, 'countdown_timer') and self.brain_window.countdown_timer:
                self.brain_window.countdown_timer.stop()

    def check_for_startle(self):
        if not self.mental_states_enabled:
            return

        # Only check for new startle if not currently startled and initial startle allowed
        if self.squid.is_fleeing or not self.initial_startle_allowed:
            return

        if self.startle_cooldown > 0:
            self.startle_cooldown -= 1
            return

        # Base chance of being startled
        startle_chance = 0.002  # low base chance

        # Increase chance if anxiety is high
        if self.squid.anxiety > 70:
            startle_chance *= (self.squid.anxiety / 50)  # Up to 2x more likely when anxiety is >70

        # Check for startle
        if random.random() < startle_chance:
            self.startle_squid()

    def startle_squid(self, source="unknown"):
        if not self.mental_states_enabled and source != 'rock_hit':
            return

        if not getattr(self, 'initial_startle_allowed', False) and source != 'rock_hit':
            return

        try:
            # --- existing speed init -------------------------------------------------
            if not hasattr(self.squid, 'base_speed'):
                self.squid.base_speed = 90
            if not hasattr(self.squid, 'current_speed'):
                self.squid.current_speed = self.squid.base_speed

            # Being startled is an aversive outcome: whatever was firing in the
            # right order just beforehand gets weakened, which is how a squid
            # comes to avoid the thing that startled it.
            bw = getattr(self.brain_window, 'brain_widget', None)
            if bw is not None and hasattr(bw, 'provide_outcome_feedback'):
                bw.provide_outcome_feedback(-0.3, f"it was startled by {source}")

            # --- existing startled state / status block ------------------------------
            self.squid.mental_state_manager.set_state("startled", True)
            self.startle_cooldown = self.startle_cooldown_max
            previous_status = getattr(self.squid, 'status', "roaming")

            if source == "first_resize":
                self.squid.status = "startled by environment change"
            elif source == "incoming_rock":
                self.squid.status = "startled by rock"
            elif source == "detected_squid":
                self.squid.status = "startled by other squid"
            elif source == "targeted_by_rock":
                self.squid.status = "fleeing"
            elif source in ["environment", "decoration"]:
                self.squid.status = "startled"
            else:
                if self.squid.personality == Personality.TIMID:
                    self.squid.status = "hiding"
                else:
                    self.squid.status = "startled"

            self.squid.is_fleeing = True
            self.statistics_window.award(-50)
            self.squid.current_speed = 180
            # squid_direction is what move_squid reads; assigning .direction
            # merely created a new attribute nothing consulted.
            self.squid.squid_direction = random.choice(['up', 'down', 'left', 'right'])

            # Record the accepted startle once on the model.
            self.track_startle()

            # --- resilience / anxiety / ink logic --------------------------
            stress_neuron_count = 0
            if self.brain_window and hasattr(self.brain_window, 'brain_widget'):
                stress_neuron_count = self.brain_window.brain_widget.get_stress_neuron_count()
            resilience_factor = math.log(stress_neuron_count + 1)

            if source == "first_resize":
                base_anxiety_increase = 5
                message = "The squid noticed its environment changing!"
                base_ink_chance = 0.6
            else:
                base_anxiety_increase = 15
                message = "The squid was startled!"
                base_ink_chance = 0.6

            anxiety_increase = max(0, base_anxiety_increase - (resilience_factor * 5))
            self.squid.anxiety = min(100, self.squid.anxiety + anxiety_increase)

            if stress_neuron_count > 0:
                self.brain_window.add_thought(
                    f"Startled, but felt {resilience_factor:.1f}x more resilient. "
                    f"Anxiety increased by only {anxiety_increase:.1f}."
                )

            # --- existing first-startle / ink / memory / timer ----------------------
            is_first_startle = not hasattr(self, '_has_startled_before')
            if is_first_startle:
                self._has_startled_before = True

            ink_chance = 0.9 if self.squid.anxiety > 60 else base_ink_chance
            produce_ink = is_first_startle or random.random() < ink_chance

            memory_value = (
                f"Startled! Status changed from {previous_status} to {self.squid.status}, "
                f"Speed {self.squid.current_speed}px, Direction {self.squid.squid_direction}"
            )
            self.squid.memory_manager.add_short_term_memory(
                'behavior', 'startle_response', memory_value
            )

            # Fear memory when anxiety is very high
            if self.squid.anxiety >= 80:
                self.squid.memory_manager.add_short_term_memory(
                    'emotion', 'fear',
                    f'Gripped by fear! Anxiety at {int(self.squid.anxiety)}.',
                    importance=6
                )

            self.show_message(message)
            if produce_ink:
                self.create_ink_cloud()

            QtCore.QTimer.singleShot(self.startle_cooldown_max * 100,
                                    lambda: self.end_fleeing(previous_status))

        except Exception as e:
            print(f"Error during startle: {str(e)}")
            self.show_message("The squid panicked!")


    def end_fleeing(self, previous_status="roaming"):
        """Reset speed and status after fleeing ends"""
        if hasattr(self, 'squid') and self.squid:
            self.squid.is_fleeing = False
            self.squid.current_speed = self.squid.base_speed
            
            # Set more descriptive status based on anxiety level
            if self.squid.anxiety > 80:
                self.squid.status = "extremely anxious"
            elif self.squid.anxiety > 60:
                self.squid.status = "anxious" 
            elif self.squid.anxiety > 40:
                self.squid.status = "nervous"
            elif self.squid.anxiety > 20:
                self.squid.status = "recovering from startle"
            else:
                # Use a more specific status based on personality
                if self.squid.personality == Personality.TIMID:
                    self.squid.status = "cautiously exploring"
                elif self.squid.personality == Personality.ADVENTUROUS:
                    self.squid.status = "boldly exploring"
                else:
                    self.squid.status = previous_status
                
            self.squid.mental_state_manager.set_state("startled", False)  # Explicitly clear startled state
            
            if self.debug_mode:
                print(f"Fleeing ended - status returned to {self.squid.status}")
            
            self.squid.memory_manager.add_short_term_memory(
                'behavior',
                'calm_after_startle',
                f"Returned to {self.squid.status} status after fleeing"
            )


    #: How long an ink cloud takes to fade away.
    INK_FADE_MS = 10000

    def egg_on_screen(self):
        """True while there is an egg to see: laid and lying in the tank,
        growing after its parent's death, or hatching."""
        squid = self.squid
        return (getattr(squid, 'in_egg', False) is True
                or isinstance(getattr(getattr(squid, 'lifecycle', None), 'egg', None), dict))

    def clear_ink(self):
        """The ink in the water thins out at once, for an egg just laid."""
        for item, fading in list(getattr(self, '_ink_fading', ())):
            try:
                if fading.state() != QtCore.QAbstractAnimation.Running:
                    continue
                fading.pause()
                left = fading.currentValue()
                fading.stop()
                fading.setDuration(500)
                fading.setStartValue(left)
                fading.start()
            except RuntimeError:            # gone with its cloud
                pass
        self._ink_fading = []

    def create_ink_cloud(self, position=None, *, record=True):
        """Create an ink cloud with guaranteed fade-out after 10 seconds.

        Never while an egg is on the screen, whoever would ink. Returns
        whether there is a cloud.
        """
        if TamagotchiLogic.egg_on_screen(self):
            return False
        # Inking is something the squid did, and whatever follows is what it
        # will come to expect of inking - whether or not the ink had anything
        # to do with it (src/causal_learning: beliefs).
        if position is None:
            brain = getattr(getattr(self, 'brain_window', None), 'brain_widget', None)
            discovery = getattr(brain, 'action_discovery', None)
            if discovery is not None:
                try:
                    discovery.acted('inking', brain.state)
                except Exception as e:
                    print(f"[ActionDiscovery] ink not noted: {type(e).__name__}: {e}")
        from .display_scaling import DisplayScaling
        ink_cloud_pixmap = DisplayScaling.to_points(QtGui.QPixmap(os.path.join("images", "inkcloud.png")))
        if position is None:
            # Still growing, it has less ink: a cloud in proportion to its body.
            share = self.squid.size_share()
            if share < 1.0:
                ink_cloud_pixmap = ink_cloud_pixmap.scaled(
                    ink_cloud_pixmap.size() * share,
                    QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        ink_cloud_item = QtWidgets.QGraphicsPixmapItem(ink_cloud_pixmap)
        
        # Set the center of the ink cloud to match the center of the squid
        squid = self.squid
        squid_center_x = squid.squid_x + squid.squid_width // 2
        squid_center_y = squid.squid_y + squid.squid_height // 2
        if position is not None:
            squid_center_x, squid_center_y = position
        ink_cloud_item.setPos(
            squid_center_x - ink_cloud_pixmap.width() // 2, 
            squid_center_y - ink_cloud_pixmap.height() // 2
        )
        
        squid.ui.scene.addItem(ink_cloud_item)
        
        # Create a QGraphicsOpacityEffect without a parent
        opacity_effect = QtWidgets.QGraphicsOpacityEffect()
        opacity_effect.setOpacity(1.0)  # Start fully visible
        ink_cloud_item.setGraphicsEffect(opacity_effect)

        # Parented to the effect it animates: an unparented animation held only
        # by a local is collected the moment this returns, so the cloud never
        # faded - it sat at full opacity until the backup timer below removed
        # it all at once.
        fade_out_animation = QtCore.QPropertyAnimation(opacity_effect, b"opacity",
                                                       opacity_effect)
        fade_out_animation.setDuration(self.INK_FADE_MS)
        fade_out_animation.setStartValue(1.0)
        fade_out_animation.setEndValue(0.0)
        fade_out_animation.setEasingCurve(QtCore.QEasingCurve.InQuad)

        # Every cloud still in the water, for clear_ink()
        fading = (ink_cloud_item, fade_out_animation)
        self._ink_fading = getattr(self, '_ink_fading', [])
        self._ink_fading.append(fading)
        fade_out_animation.finished.connect(
            lambda: fading in self._ink_fading and self._ink_fading.remove(fading))

        # Connect the finished signal to remove the item
        fade_out_animation.finished.connect(lambda: self.remove_ink_cloud(ink_cloud_item))

        # Start the animation and deduct points
        fade_out_animation.start()
        if record:
            self.statistics_window.award(-250)
            self.record_statistic_event('ink_clouds_created')
        
        
        # Backup timer to force remove it, should the animation ever fail.
        QtCore.QTimer.singleShot(self.INK_FADE_MS + 500,
                                 lambda: self.force_remove_ink_cloud(ink_cloud_item))
        return True

    def force_remove_ink_cloud(self, ink_cloud_item):
        """Force remove the ink cloud if it still exists after timeout"""
        if ink_cloud_item in self.squid.ui.scene.items():
            self.squid.ui.scene.removeItem(ink_cloud_item)

    def remove_ink_cloud(self, ink_cloud_item):
        """Remove the ink cloud from the scene, once it has faded."""
        scene = self.user_interface.scene
        if ink_cloud_item in scene.items():
            scene.removeItem(ink_cloud_item)
        if ink_cloud_item.graphicsEffect():
            ink_cloud_item.graphicsEffect().deleteLater()
        ink_cloud_item.setGraphicsEffect(None)

    def remove_ink_cloud_safety(self):
        """Safety method to ensure ink cloud is removed"""
        if hasattr(self, '_current_ink_cloud') and self._current_ink_cloud:
            if self._current_ink_cloud in self.user_interface.scene.items():
                self.user_interface.scene.removeItem(self._current_ink_cloud)
            self._current_ink_cloud = None
            
        if hasattr(self, '_ink_cloud_timer') and self._ink_cloud_timer:
            self._ink_cloud_timer.stop()

    def end_startle(self):
        if self.mental_states_enabled:
            self.squid.mental_state_manager.set_state("startled", False)
            # Add thoughts
            self.brain_window.add_thought("No longer startled")

    def track_food_consumed(self, food_item):
        """Track when food is consumed"""
        event_name = (
            'sushi_eaten'
            if getattr(food_item, 'is_sushi', False)
            else 'cheese_eaten'
        )
        self.record_statistic_event(event_name)

    def track_poop_created(self):
        """Track when poop is created"""
        statistics = getattr(getattr(self, 'squid', None), 'statistics', None)
        if not statistics:
            return

        statistics.increment('poops_created')
        statistics.observe_poop_count(len(self.poop_items))
        self._refresh_statistics_tab()

    def track_rock_thrown(self):
        """Track when rock is thrown"""
        self.record_statistic_event('rocks_thrown')

    def track_plant_interaction(self):
        """Track when squid interacts with plants"""
        self.record_statistic_event('plants_interacted')

    def track_colour_changed(self):
        """Track a completed squid colour change."""
        self.record_statistic_event('times_colour_changed')

    def track_startle(self):
        """Track when squid is startled"""
        self.record_statistic_event('startles_experienced')


            ######################################### UPDATE_SIMULATION METHOD BELOW


    def update_simulation(self):
        """
        Main simulation update loop.
        """
        if _PERF_TRACKING_AVAILABLE and perf_tracker.enabled:
            _sim_start = time.perf_counter()
            perf_tracker.increment("simulation_ticks")
        
        # 1. Pre-update hook
        self.plugin_manager.trigger_hook("pre_update", tamagotchi_logic=self, squid=self.squid)
        
        # 2. Paused?
        if self.simulation_speed == 0:
            return

        # Still in its egg: a squid lives from when the shell opens, not
        # behind the hatching, where it swam off, aged and even inked unseen.
        if getattr(self.squid, 'in_egg', False) is True:
            self._statistics_elapsed_seconds()      # time that was not lived
            return

        # Record continuous model statistics once per simulation callback.
        # Sleep duration is elapsed wall-clock time, matching the former
        # time.time()-based statistic. The timer already fires more often at
        # higher simulation speeds, so multiplying by simulation_speed would
        # overcount the time the squid was actually asleep.
        squid_statistics = getattr(self.squid, 'statistics', None)
        if squid_statistics:
            elapsed_seconds = self._statistics_elapsed_seconds()
            squid_statistics.update(elapsed_seconds=elapsed_seconds)
        
        # Check for decorations message
        self._check_decorations_message()
        
        # 3. World updates
        self.move_objects()
        self.animate_poops()
        self.update_statistics()
        self.check_poop_interaction()
        
        # Vision Worker
        if self.squid and hasattr(self, 'vision_worker') and self.vision_worker.isRunning():
            vision_state = create_squid_vision_state(self.squid)
            self.vision_worker.update_squid_state(vision_state)
            # _get_cached_decorations() returns (item, center_x, center_y)
            # tuples; extract_scene_objects() expects the graphics items
            # themselves. Unwrap them here – previously the tuples raised inside
            # extract_scene_objects and were silently swallowed, so decorations
            # (plants/rocks) never reached the vision worker.
            decorations = [entry[0] for entry in self._get_cached_decorations()]
            scene_objects = extract_scene_objects(self.user_interface.scene, self.food_items, decorations)
            self.vision_worker.update_scene_objects(scene_objects)
            # Other squid drawn in the tank, for how close one is (closeness is
            # felt whichever way the squid looks; seeing one is the cone's).
            self.squid_objects = [o for o in scene_objects if o.category == 'squid']

        if self.squid:
            # === FORCE SLEEP WHEN SLEEPINESS == 100 ===
            if self.squid.sleepiness >= 100.0:
                if not getattr(self.squid, 'is_sleeping', False):
                    self.squid.is_sleeping = True
                    self.squid.status = "sleeping"
                    if hasattr(self.squid, 'current_action'):
                        self.squid.current_action = "sleep"
                    self.user_interface.show_message("💤 The squid is completely exhausted and fell asleep!")
                    print("💤 FORCED SLEEP: sleepiness hit 100%")
                    self.sleep_frame = 0

            # === SLEEP ANIMATION (swaps between sleep1.png and sleep2.png) ===
            if getattr(self.squid, 'is_sleeping', False):
                self._show_next_sleep_frame()

                # Sleep physiology is driven by elapsed simulation time.
                # update_simulation() normally runs once per second at 1x speed.
                elapsed_seconds = self.simulation_timer.interval() / 1000.0

                recovery_rate = 28.0 * elapsed_seconds
                tired = self.squid.sleepiness
                self.squid.sleepiness = max(0.0, tired - recovery_rate)
                heal_in_sleep(self.squid, tired - self.squid.sleepiness)

                # Small restorative effects while sleeping.
                self.squid.happiness = min(
                    100.0,
                    self.squid.happiness + 0.45 * elapsed_seconds
                )
                self.squid.satisfaction = min(
                    100.0,
                    self.squid.satisfaction + 0.30 * elapsed_seconds
                )

                # Auto-wake when sufficiently rested (from original)
                if self.squid.sleepiness <= 25.0:
                    self.squid.is_sleeping = False
                    self.squid.status = "roaming"
                    self.user_interface.show_message("😴 The squid woke up feeling refreshed!")
                    self.sleep_frame = 0

            # A stubborn squid holding off sleep (personality.resists_sleep,
            # decided where sleep is - DecisionEngine) pays a little for it.
            elif getattr(self.squid, '_resisting_sleep', False):
                self.squid.happiness = max(15.0, self.squid.happiness - 1.8)

            # Normal behavior only when NOT sleeping
            if not getattr(self.squid, 'is_sleeping', False):
                self.run_decision_engine()
                self.squid.move_squid()
                self.check_for_decoration_attraction()

                if self.mental_states_enabled:
                    self.check_for_startle()
                    self.check_for_curiosity()

            # Rest of the original code (neurogenesis, brain state, etc.)
            self.track_neurogenesis_triggers()
            
            if self.squid.is_sleeping:
                self.squid.memory_manager.review_and_transfer_memories()
            else:
                self.squid.memory_manager.periodic_memory_management()
            
            # brain_state building
            is_startled_state = False
            if hasattr(self.squid, 'mental_state_manager') and self.squid.mental_state_manager:
                is_startled_state = self.squid.mental_state_manager.is_state_active('startled')
            elif hasattr(self.squid, 'status'):
                is_startled_state = "startled" in str(self.squid.status).lower()
            
            brain_state = {
                "hunger": self.squid.hunger,
                "happiness": self.squid.happiness,
                "cleanliness": self.squid.cleanliness,
                "sleepiness": self.squid.sleepiness,
                "satisfaction": self.squid.satisfaction,
                "anxiety": self.squid.anxiety,
                "curiosity": self.squid.curiosity,
                "is_sick": self.squid.is_sick,
                "is_sleeping": self.squid.is_sleeping,
                "is_eating": getattr(self.squid, 'is_eating', False) or (self.squid.status == "eating"),
                "pursuing_food": self.squid.pursuing_food,
                "is_fleeing": getattr(self.squid, 'is_fleeing', False),
                "is_startled": is_startled_state,
                "direction": self.squid.squid_direction,
                "position": (self.squid.squid_x, self.squid.squid_y),
                "personality": self.squid.personality.value if isinstance(self.squid.personality, Personality) else str(self.squid.personality),
                "status": self.squid.status,
                "novelty_exposure": self.neurogenesis_triggers['novel_objects'],
                "sustained_stress": self.neurogenesis_triggers['high_stress_cycles'] / 10.0,
                "recent_rewards": self.neurogenesis_triggers['positive_outcomes'],
                'recent_actions': self.recent_actions[-10:],
                'food_count': len(self.food_items),
                'poop_count': len(self.poop_items),
            }
            
            if hasattr(self, 'brain_hooks'):
                input_values = self.brain_hooks.get_input_neuron_values()
                brain_state.update(input_values)
            
            self.brain_window.update_brain(brain_state)
            
            if (hasattr(self.brain_window, 'brain_widget') and 
                hasattr(self.brain_window.brain_widget, 'enhanced_neurogenesis')):
                neuro = self.brain_window.brain_widget.enhanced_neurogenesis
                current_status = getattr(self.squid, 'status', 'roaming')
                action_to_track = self._normalize_action_name(current_status)
                neuro.track_action(action_to_track)
                neuro.track_state_change(brain_state)

                # Open a causal episode for what the squid has decided to do.
                # The consequence of the action is measured over the next few
                # seconds and compared against how the drives drift when it is
                # NOT doing that - which is what makes the conclusion causal
                # rather than merely correlational.
                causal = getattr(self.brain_window.brain_widget, 'causal_learning', None)
                if causal is not None:
                    try:
                        if not self._note_learned_action(self.brain_window.brain_widget):
                            causal.on_action(action_to_track,
                                             self.brain_window.brain_widget.state)
                    except Exception as e:
                        print(f"[CausalLearning] could not open episode: {e}")
                
                environment = {
                    'food_count': len(self.food_items),
                    'poop_count': len(self.poop_items),
                    'is_sick': self.squid.is_sick,
                    'is_eating': brain_state.get('is_eating', False),
                    'has_rock': len(getattr(self, 'rock_items', [])) > 0,
                    'new_object_encountered': self.new_object_encountered,
                    'recent_positive_outcome': self.recent_positive_outcome
                }
                neuro.check_and_capture_experience(brain_state, environment)
            
            # ============================================================
            # THE COGNITIVE LOOP, in order:
            #   1. sensors + squid stats were written into brain state above
            #   2. propagate activation along the synapses
            #   3. let neurogenesis apply its stress/anxiety feedback
            #   4. evaluate output bindings -> squid behaviour
            # ============================================================
            bw = getattr(self.brain_window, 'brain_widget', None)
            if bw is not None:
                if hasattr(bw, 'propagate_activations'):
                    bw.propagate_activations()
                # Settle what its earlier actions led to and, now and then,
                # let an unwired action neuron fire by itself. The spike is
                # in the network before the output bindings and the decision
                # engine read it, so whether the squid acts on it is decided
                # the way everything it does is decided.
                self._notice_journey()
                discovery = getattr(bw, 'action_discovery', None)
                if discovery is not None:
                    try:
                        discovery.tick(bw.state,
                                       asleep=getattr(self.squid, 'is_sleeping', False)
                                       or getattr(self.squid, 'is_transitioning', False))
                    except Exception as e:
                        print(f"[ActionDiscovery] tick failed: {type(e).__name__}: {e}")
                neuro = getattr(bw, 'enhanced_neurogenesis', None)
                if neuro is not None and hasattr(neuro, 'update_neuron_activations'):
                    neuro.update_neuron_activations(bw.state)

                # Learned associations modulate the squid's physiology. This
                # is what makes a synapse between two core stats mean
                # something, and it is the channel through which a squid's
                # history shows up in how it reacts.
                self.apply_neural_modulation(bw)

                # Sleep consolidation: samples while awake, replays and prunes
                # while asleep. Core, not a plugin.
                consolidation = getattr(bw, 'consolidation', None)
                if consolidation is not None:
                    consolidation.on_tick(
                        getattr(self.squid, 'is_sleeping', False), bw.state)

            if not getattr(self.squid, 'is_sleeping', False):
                if hasattr(self, 'neuron_output_monitor'):
                    self.neuron_output_monitor.process_outputs()
                # Drives set by movement outputs need their consumer ticked.
                self.update_rock_interaction()

            self.new_object_encountered = False
            self.recent_positive_outcome = False
            
            if self.squid.hunger <= 1 or self.squid.hunger >= 99:
                self.statistics_window.update_score()
        
        # 15. Decay environmental stimulus trackers
        if hasattr(self, 'brain_hooks'):
            self.brain_hooks.update_decay()
        
        # 16. Post-update hook
        self.plugin_manager.trigger_hook("post_update", tamagotchi_logic=self, squid=self.squid)
        
        if _PERF_TRACKING_AVAILABLE and perf_tracker.enabled:
            _sim_elapsed = (time.perf_counter() - _sim_start) * 1000
            perf_tracker.record("simulation_tick", _sim_elapsed)

    def apply_neural_modulation(self, brain_widget=None):
        """Apply the brain's learned influence to the squid's statistics.

        Deliberately gentle: the natural drift of a core stat is around 0.3
        per tick, and a maximal synapse from a saturated source contributes
        0.15, so learning colours the squid's physiology over minutes without
        ever seizing control of it.
        """
        bw = brain_widget or getattr(self.brain_window, 'brain_widget', None)
        squid = getattr(self, 'squid', None)
        if bw is None or squid is None:
            return {}
        if not hasattr(bw, 'compute_neural_modulation'):
            return {}

        deltas = bw.compute_neural_modulation()
        applied = {}
        for stat, delta in deltas.items():
            if not hasattr(squid, stat) or abs(delta) < 1e-9:
                continue
            try:
                current = float(getattr(squid, stat))
            except (TypeError, ValueError):
                continue
            setattr(squid, stat, max(0.0, min(100.0, current + delta)))
            applied[stat] = delta
        self.last_neural_modulation = applied
        return applied

    def run_decision_engine(self):
        """Let the DecisionEngine choose the squid's next deliberate behaviour.

        Called once per tick, immediately before move_squid so the drive it
        installs is acted on in the same tick rather than being overwritten.

        It is skipped while any drive is still running, which does two things:
        an output binding's urge is genuinely irresistible (the engine cannot
        argue with it), and an ordinary decision gets to run to completion
        instead of the squid re-deciding every tick and dithering on the spot.
        """
        squid = getattr(self, 'squid', None)
        if squid is None or getattr(squid, 'is_sleeping', False):
            return None
        if not hasattr(squid, 'make_decision'):
            return None
        if squid.get_neural_drive() is not None:
            return None

        try:
            decision = squid.make_decision()
            # Surface the engine's choice on the model. make_decision returns a
            # descriptive string ("boldly exploring", "seeking comfort in
            # plant") but never assigned it, so the status bar, the memory log
            # and _normalize_action_name never saw what the squid decided.
            if decision and not getattr(squid, 'is_eating', False):
                squid.status = decision

            # Note what it chose, so the ledger can say how a learned synapse
            # actually showed up in behaviour rather than only asserting that
            # it must have.
            bw = getattr(self.brain_window, 'brain_widget', None)
            ledger = getattr(bw, 'ledger', None)
            if ledger is not None and decision:
                engine = getattr(squid, '_decision_engine', None)
                data = engine.get_decision_data() if engine is not None else {}
                ledger.record_decision(decision, (data or {}).get('adjusted_weights'))
            return decision
        except Exception as e:
            # Never let a decision failure stop the simulation, but never
            # swallow it either - a silent engine is how it stayed broken.
            print(f"[DecisionEngine] decision failed: {type(e).__name__}: {e}")
            import traceback
            traceback.print_exc()
            return None

    def _get_cached_decorations(self):
        """Get decorations with caching to avoid scanning scene every tick."""
        current_time = time.time()
        if current_time - self._decoration_cache_time > self._decoration_cache_interval:
            self._decoration_cache = []
            for item in self.user_interface.scene.items():
                if isinstance(item, ResizablePixmapItem) and hasattr(item, 'category'):
                    # Cache both the item and its center point
                    center = item.sceneBoundingRect().center()
                    self._decoration_cache.append((item, center.x(), center.y()))
            self._decoration_cache_time = current_time
        return self._decoration_cache

    def _squid_proximity(self) -> float:
        """How near the nearest other squid in the tank is, 0-100."""
        from .vision_cone import proximity
        others = getattr(self, 'squid_objects', None) or []
        if not others or self.squid is None:
            return 0.0
        cx = self.squid.squid_x + self.squid.squid_width / 2
        cy = self.squid.squid_y + self.squid.squid_height / 2
        return proximity(min(math.hypot(o.x + o.width / 2 - cx, o.y + o.height / 2 - cy)
                             for o in others))

    def apply_input_neurons_to_brain(self):
        """
        Apply real-time sensor values to the brain's input neurons.
        Without this, can_see_food, external_stimulus, etc. will NEVER update.
        """
        if not self.brain_window or not self.brain_window.brain_widget:
            return

        brain_widget = self.brain_window.brain_widget

        # Another squid in view, and how close one is, are percepts, not sense
        # organs: they reach the network only through the sensors neurogenesis
        # grows the first time they matter (brain_constants.SOCIAL_SENSORS).
        # While the squid is away visiting, the host's frame reports them
        # instead (plugins/multiplayer/visitor_mind.py).
        if hasattr(brain_widget, 'perceive') and \
                not getattr(self.squid, 'is_transitioning', False):
            seen = getattr(self.latest_vision_result, 'can_see_squid', False)
            brain_widget.perceive('squid_in_view', 100.0 if seen else 0.0)
            # A plant in the view cone, likewise: a percept that reaches the
            # network only through the can_see_plant sense the squid grows the
            # first time it sees one. Nothing reports a plant it is not
            # looking at.
            plant = getattr(self.latest_vision_result, 'can_see_plant', False)
            brain_widget.perceive('plant_in_view', 100.0 if plant else 0.0)
            brain_widget.perceive('squid_proximity', self._squid_proximity())

        # Get fresh input neuron values (this calls calculate_can_see_food(), etc.)
        input_values = self.brain_hooks.get_input_neuron_values()

        # Override specific neurons with VisionWorker results if available
        # This prioritizes the async worker result over the synchronous check
        if self.latest_vision_result:
            # Overwrite the hook's calculation with the worker's result
            input_values['can_see_food'] = 100.0 if self.latest_vision_result.can_see_food else 0.0

        if not input_values:
            return

        # Directly inject into the brain state
        # This overrides any propagation — input neurons are driven by the world, not the network
        for neuron_name, activation in input_values.items():
            # 1. Update visual/display state (what the user sees)
            if neuron_name in brain_widget.state:
                brain_widget.state[neuron_name] = activation
            
            # 2. CRITICAL FIX: Ensure internal neuron dict is also updated.
            # If we don't do this, the local simulation logic might use an old value.
            if hasattr(brain_widget, 'neurons') and neuron_name in brain_widget.neurons:
                brain_widget.neurons[neuron_name]['activation'] = activation

            # Optional: also update any cached activations if used in older logic/plugins
            if hasattr(brain_widget, 'neuron_activations') and neuron_name in brain_widget.neuron_activations:
                brain_widget.neuron_activations[neuron_name] = activation

        # CRITICAL ADDITION: Push these new values to the worker thread immediately.
        # Without this, the background worker has "stale" data (e.g., can_see_food=0) 
        # while the UI shows 100. This ensures Hebbian learning uses the correct values.
        if hasattr(brain_widget, '_update_worker_cache'):
            brain_widget._update_worker_cache()

        # Force a repaint to show immediate change
        brain_widget.update()

    def _check_decorations_message(self):
        """Check if we should show the decorations window reminder message"""
        current_time = time.time()
        
        # Only check if we haven't shown the max times and enough time has passed
        if (self.decorations_message_count < self.decorations_message_max and 
            current_time >= self.next_decorations_message_check):
            
            # Show the message
            self.show_message("Press D to open the Decorations window")
            self.decorations_message_count += 1
            self.last_decorations_message_time = current_time
            
            # Schedule next check for 2-5 minutes from now
            self.next_decorations_message_check = current_time + random.randint(
                self.decorations_message_cooldown, 
                self.decorations_message_check_interval
            )
            


    def update_squid_brain(self):
        if not self.squid or not self.brain_window.isVisible():
            return

        # Robust startled detection
        is_startled_state = False
        if hasattr(self.squid, 'mental_state_manager') and self.squid.mental_state_manager:
            is_startled_state = self.squid.mental_state_manager.is_state_active('startled')
        elif hasattr(self.squid, 'status') and isinstance(self.squid.status, str):
            is_startled_state = "startled" in self.squid.status.lower()

        brain_state = {
            "hunger": self.squid.hunger,
            "happiness": self.squid.happiness,
            "cleanliness": self.squid.cleanliness,
            "sleepiness": self.squid.sleepiness,
            "anxiety": self.squid.anxiety,
            "curiosity": self.squid.curiosity,
            "satisfaction": self.squid.satisfaction,
            "is_sick": self.squid.is_sick,
            "is_eating": self.squid.is_eating if hasattr(self.squid, 'is_eating') else (self.squid.status == "eating"),
            "is_sleeping": self.squid.is_sleeping,
            "pursuing_food": self.squid.pursuing_food,
            "is_fleeing": getattr(self.squid, 'is_fleeing', False),
            "is_startled": is_startled_state,
            "direction": self.squid.squid_direction,
            "position": (self.squid.squid_x, self.squid.squid_y),
            "personality": self.squid.personality.value if isinstance(self.squid.personality, Personality) else str(self.squid.personality),
            "status": self.squid.status,
            'recent_actions': self.recent_actions[-10:],
            'food_count': len(self.food_items),
            'poop_count': len(self.poop_items),
        }

        # === DYNAMIC PERCEPTION ===
        if hasattr(self, 'brain_hooks'):
            input_values = self.brain_hooks.get_input_neuron_values()
            
            # Override with VisionWorker results
            if self.latest_vision_result:
                input_values['can_see_food'] = 100.0 if self.latest_vision_result.can_see_food else 0.0
            
            brain_state.update(input_values)

            # --- Force-sync inputs to bw.neurons to prevent Sync Loop overwrite
            if hasattr(self.brain_window, 'brain_widget'):
                bw = self.brain_window.brain_widget
                if hasattr(bw, 'neurons') and bw.neurons:
                    for k, v in input_values.items():
                        if k in bw.neurons:
                            # Update the internal simulation prop directly
                            bw.neurons[k]['activation'] = v

            # Decay temporal sensors so they don't stick forever
            self.brain_hooks.update_decay()

        # Allow plugins to inject or modify brain state
        self.plugin_manager.trigger_hook(
            "on_brain_state_update",
            brain_state=brain_state,
            squid=self.squid,
            logic=self
        )

        # Final push to brain visualizer
        self.brain_window.update_brain(brain_state)

        # Output bindings are evaluated exactly once per tick, from
        # update_simulation(). Doing it here as well made every "while above"
        # binding fire twice per second and decayed temporal sensors at a rate
        # that depended on whether the brain window happened to be open.


    def _normalize_action_name(self, status: str) -> str:
        """
        Normalize squid status string to a standard action name for tracking.
        
        Args:
            status: Raw status string from squid
            
        Returns:
            Normalized action name
        """
        if not status:
            return 'idle'
        
        status_lower = status.lower()
        
        # Map various status strings to standard actions
        if 'eat' in status_lower:
            return 'eating'
        elif 'sleep' in status_lower:
            return 'sleeping'
        elif 'flee' in status_lower or 'escap' in status_lower:
            return 'fleeing'
        elif 'startle' in status_lower:
            return 'startled'
        elif 'curious' in status_lower or 'investigat' in status_lower:
            return 'curious'
        elif 'rock' in status_lower:
            if 'throw' in status_lower:
                return 'throwing_rock'
            elif 'carry' in status_lower:
                return 'carrying_rock'
            elif 'approach' in status_lower:
                return 'approaching_rock'
            return 'rock_interaction'
        elif 'plant' in status_lower:
            return 'near_plant'
        elif 'sick' in status_lower or 'ill' in status_lower:
            return 'sick'
        elif 'roam' in status_lower or 'explor' in status_lower:
            return 'roaming'
        elif 'idle' in status_lower or 'rest' in status_lower:
            return 'idle'
        else:
            return 'roaming'  # Default
    
    def check_for_curiosity(self):
        if self.curious_cooldown > 0:
            self.curious_cooldown -= 1
            return

        # Base chance of becoming curious
        curious_chance = 0.02  # 2% base chance

        # Increase chance if satisfaction is high and anxiety is low
        if self.squid.satisfaction > 70 and self.squid.anxiety < 30:
            curious_chance *= 2  # Double the chance

        # Check for curiosity
        if random.random() < curious_chance:
            self.make_squid_curious()

    def track_neuron_creation(self, neuron_type, current_count=None):
        """Record one completed neurogenesis event on the canonical model."""
        statistics = getattr(self.squid, 'statistics', None)
        if statistics:
            statistics.record_neuron_birth(
                neuron_type,
                current_count=current_count,
            )

        statistics_window = getattr(self, 'statistics_window', None)
        if statistics_window:
            statistics_window.add_score_for_neuron_creation()

        statistics_tab = getattr(self.brain_window, 'statistics_tab', None)
        if statistics_tab:
            statistics_tab.update_statistics()

    def _statistics_elapsed_seconds(self):
        """Return wall-clock seconds represented by one simulation callback."""
        return self.simulation_timer.interval() / 1000.0

    def _live_neuron_count(self):
        """Count positioned network neurons, excluding only matching keys."""
        brain_widget = getattr(self.brain_window, 'brain_widget', None)
        if not brain_widget:
            return 0

        positions = getattr(brain_widget, 'neuron_positions', {})
        excluded = set(getattr(brain_widget, 'excluded_neurons', ()) or ())
        return sum(name not in excluded for name in positions)

    def refresh_neuron_count(self):
        """Record the live count after any post-birth pruning has settled."""
        brain_widget = getattr(self.brain_window, 'brain_widget', None)
        statistics = getattr(self.squid, 'statistics', None)
        if not brain_widget or not statistics:
            return

        statistics.observe_neuron_count(self._live_neuron_count())
        statistics_tab = getattr(self.brain_window, 'statistics_tab', None)
        if statistics_tab:
            statistics_tab.update_statistics()

    def track_neurogenesis_triggers(self):
        """Update counters for neurogenesis triggers"""
        # Novelty tracking
        if self.new_object_encountered:
            self.neurogenesis_triggers['novel_objects'] = min(
                self.neurogenesis_triggers['novel_objects'] + 1,
                10  # Max cap
            )
            # Add thought about novelty
            self.add_thought("Encountered something new!")
        else:
            # Gradual decay when no novelty
            self.neurogenesis_triggers['novel_objects'] *= 0.95
        
        # Stress tracking
        if self.squid.anxiety > 70:
            self.neurogenesis_triggers['high_stress_cycles'] += 1
            # Add thought about stress if threshold crossed
            if self.neurogenesis_triggers['high_stress_cycles'] > 5:
                self.add_thought("Feeling stressed for a while...")
        else:
            self.neurogenesis_triggers['high_stress_cycles'] = max(
                0,
                self.neurogenesis_triggers['high_stress_cycles'] - 0.5
            )
        
        # Reward tracking (positive outcomes like eating, playing)
        if self.recent_positive_outcome:
            self.neurogenesis_triggers['positive_outcomes'] = min(
                self.neurogenesis_triggers['positive_outcomes'] + 1,
                5  # Max cap
            )
            # Add thought about positive experience
            if random.random() < 0.3:  # 30% chance to comment
                self.add_thought("That was enjoyable!")
        else:
            # Gradual decay when no rewards
            self.neurogenesis_triggers['positive_outcomes'] = max(
                0,
                self.neurogenesis_triggers['positive_outcomes'] - 0.2
            )

        statistics = getattr(self.squid, 'statistics', None)
        if statistics:
            statistics.observe_neurogenesis_peaks(
                self.neurogenesis_triggers['novel_objects'],
                self.neurogenesis_triggers['high_stress_cycles'] / 10.0,
                self.neurogenesis_triggers['positive_outcomes'],
            )
        
        # Debug output if in debug mode
        if self.debug_mode:
            print(f"Neurogenesis triggers: {self.neurogenesis_triggers}")

    def _notice_journey(self) -> None:
        """Tell the player when the squid reaches a new stage of its life.

        Read every few seconds from what is true of the squid (life_journey);
        nothing is awarded here, only noticed. Whatever it had already
        reached when the game started is not announced again.
        """
        self._journey_ticks = getattr(self, '_journey_ticks', 0) + 1
        if self._journey_ticks % 10:
            return
        try:
            from .life_journey import JourneyTracker, gather_facts
            tracker = getattr(self, '_journey', None)
            if tracker is None:
                tracker = self._journey = JourneyTracker()
            for milestone in tracker.update(gather_facts(self)):
                self.show_message(f"✨ {milestone.title}")
                manager = getattr(self, 'plugin_manager', None)
                if manager is not None:
                    manager.trigger_hook('on_journey_milestone', key=milestone.key,
                                         title=milestone.title, squid=self.squid)
        except Exception as e:
            print(f"[Journey] could not be read: {type(e).__name__}: {e}")

    def _note_learned_action(self, bw) -> bool:
        """If the squid has just started one of its LEARNED actions - going to
        a plant, playing, lying down to rest - open that action's outcome
        window under the action neuron's own name and file it as a trial.

        True when it did, in which case the caller must not also open an
        episode from the status string: the same activity under two names is
        two episodes sharing the credit for one outcome.
        """
        from .action_discovery import behaviour_under_way
        from .brain_constants import ACTION_THRESHOLDS
        discovery = getattr(bw, 'action_discovery', None)
        squid = self.squid
        if discovery is None or squid is None:
            return False
        asleep = bool(getattr(squid, 'is_sleeping', False))
        fell_asleep = asleep and not getattr(self, '_was_asleep_last_tick', False)
        self._was_asleep_last_tick = asleep
        rest = float(bw.state.get('act_rest', 0.0) or 0.0)
        chose_rest = (rest >= ACTION_THRESHOLDS['act_rest']
                      or getattr(discovery, 'urge', None) == 'act_rest')
        drive = squid.get_neural_drive() if hasattr(squid, 'get_neural_drive') else None
        behaviour = behaviour_under_way(
            (drive or {}).get('action'), fell_asleep, chose_rest)
        if behaviour is None:
            if asleep and discovery.brain.causal_learning.current_action == 'sleeping':
                return True      # still the rest it chose; one bout, one episode
            return False
        discovery.acted(behaviour, bw.state)
        return True

    def _normalize_action_name(self, status_string):
        """
        Convert verbose status strings into trackable action categories.
        This prevents explosion of unique but semantically similar actions.
        """
        if not status_string:
            return 'idle'
            
        status_lower = status_string.lower()
        
        # Food-related behaviors
        if 'eating' in status_lower:
            return 'eating'
        elif 'eyeing food' in status_lower or 'approaching food' in status_lower:
            return 'pursuing_food'
        elif 'moving toward food' in status_lower:
            return 'pursuing_food'
        
        # Rock interactions
        elif 'rock' in status_lower:
            if 'throwing' in status_lower or 'thrown' in status_lower:
                return 'throwing_rock'
            elif 'approaching' in status_lower or 'eyeing' in status_lower:
                return 'investigating_rock'
            elif 'carrying' in status_lower:
                return 'carrying_rock'
        
        # Poop interactions
        elif 'poop' in status_lower:
            if 'throwing' in status_lower:
                return 'throwing_poop'
            elif 'approaching' in status_lower:
                return 'investigating_poop'
        
        # Plant interactions
        elif 'plant' in status_lower:
            # Going to a plant and staying in it is ONE action - the one the
            # act_shelter neuron stands for - and has to be one episode, or
            # the relief of hiding is credited to a different action from the
            # one that got the squid there.
            if ('hiding' in status_lower or 'comfort' in status_lower
                    or 'approaching' in status_lower or 'seeking' in status_lower):
                return 'approaching_plant'
            elif 'noticing' in status_lower:
                return 'noticing_plant'
        
        # Emotional/mental states
        elif 'startled' in status_lower or 'fleeing' in status_lower:
            return 'fleeing'
        elif 'anxious' in status_lower or 'nervous' in status_lower:
            return 'anxious'
        elif 'sleeping' in status_lower or 'drowsy' in status_lower or 'feeling drowsy' in status_lower:
            return 'sleeping'
        elif 'sick' in status_lower or 'ill' in status_lower or 'suffering' in status_lower:
            return 'sick'
        elif 'distressed' in status_lower:
            return 'distressed'
        
        # Encounters with another squid. These have to be nameable actions or
        # causal_learning sees 'idle' (a _NON_ACTION) and drops the episode,
        # so nothing an encounter causes could ever be attributed to it.
        elif 'contesting' in status_lower:
            return 'contesting'

        # Exploration behaviors
        elif 'exploring' in status_lower:
            return 'exploring'
        elif 'roaming' in status_lower or 'wandering' in status_lower or 'patrolling' in status_lower:
            return 'roaming'
        elif 'zooming' in status_lower or 'buzzing' in status_lower:
            return 'energetic_movement'
        elif 'resting' in status_lower or 'lounging' in status_lower:
            return 'resting'
        elif 'watching' in status_lower:
            return 'watching'
        elif 'seeking adventure' in status_lower:
            return 'seeking_adventure'
        elif 'searching' in status_lower or 'scouting' in status_lower:
            return 'searching'
        
        # Default fallback
        else:
            return 'idle'

    def make_squid_curious(self):
        self.squid.mental_state_manager.set_state("curious", True)
        self.curious_cooldown = self.curious_cooldown_max
        
        # Use the new add_thought method
        self.add_thought("Experiencing extreme curiosity")
        
        # Increase curiosity
        self.squid.curiosity = min(100, self.squid.curiosity + 20)

        # Memory
        self.squid.memory_manager.add_short_term_memory(
            'emotion', 'intense_curiosity',
            'Overwhelmed by intense curiosity!',
            importance=4
        )
        
        # Innate reflex: curiosity is intrinsically rewarding.
        if getattr(self, 'hebbian_learning', None) is not None:
            try:
                self.hebbian_learning.learn_from_curiosity()
            except Exception as e:
                print(f"[Reflex] learn_from_curiosity failed: {type(e).__name__}: {e}")

        # Schedule the end of the curious state
        QtCore.QTimer.singleShot(5000, self.end_curious)  # End curious after 5 seconds

        # Start curious interactions
        self.curious_interaction_timer = QtCore.QTimer()
        self.curious_interaction_timer.timeout.connect(self.curious_interaction)
        self.curious_interaction_timer.start(1000)  # Check for interactions every second

    def end_curious(self):
        if self.mental_states_enabled:
            self.squid.mental_state_manager.set_state("curious", False)
        if hasattr(self, 'curious_interaction_timer'):
            self.curious_interaction_timer.stop()

    def curious_interaction(self):
        if self.curious_interaction_cooldown > 0:
            self.curious_interaction_cooldown -= 1
            return

        if random.random() < 0.6:  # Increased chance to 60% for more frequent interactions
            decorations = self.user_interface.get_nearby_decorations(self.squid.squid_x, self.squid.squid_y)
            if decorations:
                decoration = random.choice(decorations)
                if random.random() < 0.75:  # 75% chance to push decorations
                    direction = random.choice([-1, 1])  # -1 for left, 1 for right
                    self.squid.push_decoration(decoration, direction)
                else:
                    self.brain_window.add_thought("I am curious about a decoration item...")
                
                self.curious_interaction_cooldown = self.curious_interaction_cooldown_max

    def update_curiosity(self):
        # Update curiosity based on satisfaction and anxiety
        if self.squid.satisfaction > 70 and self.squid.anxiety < 30:
            curiosity_change = 0.2 * self.simulation_speed
        else:
            curiosity_change = -0.1 * self.simulation_speed

        # Adjust curiosity change based on personality
        if self.squid.personality == Personality.TIMID:
            curiosity_change *= 0.5  # Timid squids are less curious
        elif self.squid.personality == Personality.ADVENTUROUS:
            curiosity_change *= 1.5  # Adventurous squids are more curious

        self.squid.curiosity += curiosity_change
        self.squid.curiosity = max(0, min(100, self.squid.curiosity))

        # Check if the squid should enter the curious state
        if self.squid.curiosity > 80 and self.mental_states_enabled:
            self.check_for_curiosity()

    def _show_next_sleep_frame(self):
        """Swap between the two sleeping pictures, drawn by the squid itself:
        at the tank's scale and in its own colour. The image files used to be
        set here as they are, so on a 1080p screen a squid was twice its size
        and lost its colour while it slept."""
        self.sleep_frame = (self.sleep_frame + 1) % 2
        self.squid.current_frame = self.sleep_frame
        self.squid.update_squid_image()

    def move_objects(self):
        self.move_foods()
        self.move_poops()

    def move_squid_to_bottom_left(self, callback):      # Force the squid to move to bottom left (buggy)
        target_x = 150  # Left edge + margin
        target_y = self.user_interface.window_height - 150 - self.squid.squid_height  # Bottom edge - margin - squid height

        # Disable Squid's ability to move in any other direction - doesn't work 100% - he puts up a fight sometimes!!
        self.squid.can_move = False

        def step_movement():
            dx = target_x - self.squid.squid_x
            dy = target_y - self.squid.squid_y

            if abs(dx) < 100 and abs(dy) < 100:
                # If close enough, snap to final position and call callback
                self.squid.squid_x = target_x
                self.squid.squid_y = target_y
                self.squid.squid_item.setPos(self.squid.squid_x, self.squid.squid_y)
                self.squid.can_move = True  # Re-enable Squid's movement
                callback()
            else:
                # Determine direction of movement
                if abs(dx) > abs(dy):
                    # Move horizontally
                    self.squid.squid_x += 90 if dx > 0 else -90
                else:
                    # Move vertically
                    self.squid.squid_y += 90 if dy > 0 else -90

                # Update squid position
                self.squid.squid_item.setPos(self.squid.squid_x, self.squid.squid_y)

                # Schedule next movement in 1000 ms
                QtCore.QTimer.singleShot(900, step_movement)

        # Start the movement
        step_movement()

    def start_rps_game(self):
        self.rps_game = RPSGame(self)
        self.rps_game.start_game()

    def _set_sickness_state(self, is_sick):
        """Keep squid state, mental-state visuals, and transition stats aligned."""
        if self.squid is None:
            return

        is_sick = bool(is_sick)
        self.squid.is_sick = is_sick

        mental_state_manager = getattr(self.squid, 'mental_state_manager', None)
        if mental_state_manager:
            mental_state_manager.set_state("sick", is_sick)

        # Innate reflex: falling ill teaches the squid about filth immediately.
        if is_sick and getattr(self, 'hebbian_learning', None) is not None:
            try:
                self.hebbian_learning.learn_from_sickness()
            except Exception as e:
                print(f"[Reflex] learn_from_sickness failed: {type(e).__name__}: {e}")

        statistics = getattr(self.squid, 'statistics', None)
        if statistics:
            statistics.record_sickness_state(is_sick)

    def give_medicine(self):
        
        # Get plugin results
        bw = getattr(self.brain_window, 'brain_widget', None)
        if bw is not None and hasattr(bw, 'provide_outcome_feedback'):
            bw.provide_outcome_feedback(0.4, "it was given medicine")

        results = self.plugin_manager.trigger_hook("on_medicine", 
                                                tamagotchi_logic=self, 
                                                squid=self.squid)
        
        # Check if any plugin returned False to prevent default behavior
        if False in results:
            return
        
        if (self.squid is not None and 
            (self.squid.is_sick or 
            self.squid.mental_state_manager.is_state_active('sick'))):
            
            print("Debug: Applying medicine effects")
            self._set_sickness_state(False)
            
            self.squid.happiness = max(0, self.squid.happiness - 30)
            self.squid.sleepiness = min(100, self.squid.sleepiness + 50)
            self.statistics_window.award(-100)
            self.show_message("Medicine given. Squid didn't like that!")
            
            # Add thoughts and set status
            if hasattr(self.brain_window, 'add_thought'):
                self.brain_window.add_thought("I am grumpy and anxious because I was forced to take medicine")
            
            self.squid.status = "taking medicine"
            
            # Hide the sick icon immediately
            self.squid.hide_sick_icon()

            # Put Squid to sleep
            QtCore.QTimer.singleShot(5000, lambda: self.delayed_sleep_after_medicine())

            # Display the needle image
            self.display_needle_image()
        else:
            self.show_message("Squid is not sick. Medicine not needed.")

    def delayed_sleep_after_medicine(self):
        """Put squid to sleep after a delay from taking medicine"""
        if self.squid:
            self.squid.go_to_sleep()
            self.squid.status = "recovering"

    def display_needle_image(self):
        from .display_scaling import DisplayScaling
        needle_pixmap = DisplayScaling.to_points(QtGui.QPixmap(os.path.join("images", "needle.jpg")))
        self.needle_item = QtWidgets.QGraphicsPixmapItem(needle_pixmap)
        self.needle_item.setPos(self.user_interface.window_width // 2 - needle_pixmap.width() // 2,
                                self.user_interface.window_height // 2 - needle_pixmap.height() // 2)
        self.needle_item.setZValue(10)  # Ensure the needle image is displayed on top of everything
        self.user_interface.scene.addItem(self.needle_item)

        # Create a QGraphicsOpacityEffect
        opacity_effect = QtWidgets.QGraphicsOpacityEffect()
        self.needle_item.setGraphicsEffect(opacity_effect)

        # Create a QPropertyAnimation for the opacity effect
        self.needle_animation = QtCore.QPropertyAnimation(opacity_effect, b"opacity")
        self.needle_animation.setDuration(1000)  # 1 second duration
        self.needle_animation.setStartValue(1.0)
        self.needle_animation.setEndValue(0.0)
        self.needle_animation.setEasingCurve(QtCore.QEasingCurve.InQuad)

        # Connect the finished signal to remove the item
        self.needle_animation.finished.connect(self.remove_needle_image)

        # Start the animation
        self.needle_animation.start()

    def remove_needle_image(self):
        if self.needle_item is not None:
            self.user_interface.scene.removeItem(self.needle_item)
            self.needle_item = None

    def move_foods(self):
        for food_item in self.food_items[:]:
            if getattr(food_item, 'is_sushi', False):
                self.move_sushi(food_item)
            else:
                self.move_cheese(food_item)

    def get_food_item_at(self, x, y):
        for food_item in self.food_items:
            if food_item.pos().x() == x and food_item.pos().y() == y:
                return food_item
        return None

    def move_cheese(self, cheese_item):
        cheese_x = cheese_item.pos().x()
        cheese_y = cheese_item.pos().y() + (self.base_food_speed * self.simulation_speed)

        if cheese_y > self.user_interface.window_height - 120 - self.food_height:
            cheese_y = self.user_interface.window_height - 120 - self.food_height

        cheese_item.setPos(cheese_x, cheese_y)

        # Directly check collision without redundant checks
        if self.squid and cheese_item.collidesWithItem(self.squid.squid_item):
            if self.squid.eat(cheese_item):
                # Reset status after a short delay
                QtCore.QTimer.singleShot(2000, self.reset_squid_status)

    def move_sushi(self, sushi_item):
        sushi_x = sushi_item.pos().x()
        sushi_y = sushi_item.pos().y() + (self.base_food_speed * self.simulation_speed)

        if sushi_y > self.user_interface.window_height - 120 - self.food_height:
            sushi_y = self.user_interface.window_height - 120 - self.food_height

        sushi_item.setPos(sushi_x, sushi_y)

        if self.squid is not None and sushi_item.collidesWithItem(self.squid.squid_item):
            # A squid that does not eat leaves the sushi where it is.
            if self.squid.eat(sushi_item):
                self.remove_food(sushi_item)

                # Reset status after a short delay (matching cheese behavior)
                QtCore.QTimer.singleShot(2000, self.reset_squid_status)

    def is_sushi(self, food_item):
        return getattr(food_item, 'is_sushi', False)     

    def remove_food(self, food_item):
        if food_item in self.food_items:
            self.user_interface.scene.removeItem(food_item)
            self.food_items.remove(food_item)

            # Notify vision worker of scene change
            if hasattr(self.squid, 'mark_scene_objects_dirty'):
                self.squid.mark_scene_objects_dirty()

    def move_poops(self):
        for poop_item in self.poop_items[:]:
            poop_x = poop_item.pos().x()
            poop_y = poop_item.pos().y() + (self.base_food_speed * self.simulation_speed)

            if poop_y > self.user_interface.window_height - 120 - self.squid.poop_height:
                poop_y = self.user_interface.window_height - 120 - self.squid.poop_height

            poop_item.setPos(poop_x, poop_y)

    def update_statistics(self):
        if self.squid is None:
            return

        # ------- GUARD ---------------------------------------------------------
        if hasattr(self, 'statistics_window') and self.statistics_window is not None:
            self.statistics_window.update_statistics()
        # -----------------------------------------------------------------------

        self.update_cleanliness_overlay()

        # A dead squid has no metabolism. Its egg is about to take over.
        lifecycle = getattr(self.squid, 'lifecycle', None)
        if lifecycle is not None and lifecycle.is_dead:
            return

        if self.squid is not None:
            # A squid whose body has no health left - rocks and fights take it
            # and nothing gives it back - dies of its injuries, asleep or
            # awake, as on Android (src/lifecycle.py).
            if lifecycle is not None and lifecycle.injure(self.squid):
                self.on_squid_died()
                return

            # Update squid needs
            if not self.squid.is_sleeping:
                self.squid.hunger      = min(100, self.squid.hunger      + (0.1 * self.simulation_speed))
                self.squid.sleepiness  = min(100, self.squid.sleepiness  + (0.12 * self.simulation_speed))
                self.squid.happiness   = max(0,   self.squid.happiness   - (0.1 * self.simulation_speed))
                self.squid.cleanliness = max(0,   self.squid.cleanliness - (0.1 * self.simulation_speed))

                # Update new neurons
                self.update_satisfaction()
                self.update_anxiety()
                self.update_curiosity()

                # Check for special status effects on anxiety reduction.
                if self.squid.status == "hiding behind plant":
                    previous_anxiety = self.squid.anxiety
                    # Hiding in a plant is how a squid's anxiety comes down:
                    # there are no neurons that lower it by themselves any
                    # more. Strong enough to be felt within the few seconds an
                    # action's consequence is watched for, or the squid could
                    # hide a hundred times and never be able to tell it helped.
                    self.squid.anxiety = max(0, self.squid.anxiety - (PLANT_CALM_PER_TICK * self.simulation_speed))
                    if self.squid.anxiety < previous_anxiety:
                        memory_value = "Being near plants is calming (Anxiety reduction)"
                        self.squid.memory_manager.add_short_term_memory(
                            'environment',
                            'plant_calming_effect',
                            memory_value,
                            importance=1.5
                        )
                        self.plant_calming_effect_counter += 1
                        if self.plant_calming_effect_counter >= 5:
                            self.squid.memory_manager.transfer_to_long_term_memory(
                                'environment',
                                'plant_calming_effect'
                            )
                            self.plant_calming_effect_counter = 0

                # Check if cleanliness has been too low for too long
                if self.squid.cleanliness < 20:
                    self.cleanliness_threshold_time += 1
                else:
                    self.cleanliness_threshold_time = 0

                # Check if hunger has been too high for too long
                if self.squid.hunger > 80:
                    self.hunger_threshold_time += 1
                else:
                    self.hunger_threshold_time = 0

                # Check if squid becomes sick (80 % chance)
                if ((self.cleanliness_threshold_time >= 10 * self.simulation_speed and
                    self.cleanliness_threshold_time <= 60 * self.simulation_speed) or
                    (self.hunger_threshold_time >= 10 * self.simulation_speed and
                    self.hunger_threshold_time <= 50 * self.simulation_speed)):
                    if random.random() < 0.8:
                        self._set_sickness_state(True)
                # Sickness persists until medicine or an explicit game reset.

                # New logic for health decrease based on happiness and cleanliness
                if self.squid.happiness < 20 and self.squid.cleanliness < 20:
                    health_decrease = 0.2 * self.simulation_speed  # Rapid decrease
                else:
                    health_decrease = 0.1 * self.simulation_speed 

                # Only a parent, which no longer eats, actually loses this
                # health - and only once it is starving. Every other squid's
                # health is untouched here, exactly as before. Any squid can
                # also die of neglect or of a sickness left untreated, counted
                # in the same play-time as the needs above.
                if lifecycle is not None:
                    seconds = float(self.simulation_speed)
                    setting = self._lifecycle_setting
                    if (lifecycle.starve(self.squid, health_decrease,
                                         setting('starvation_hunger'))
                            or lifecycle.sicken(self.squid, seconds,
                                                setting('sickness_seconds'))
                            or lifecycle.neglect(self.squid, seconds,
                                                 setting('neglect_hunger'),
                                                 setting('neglect_seconds'))):
                        self.on_squid_died()

    def handle_window_resize(self, event):
        new_width = event.size().width()
        new_height = event.size().height()
        
        # Get current dimensions from user interface
        current_width = self.user_interface.window_width
        current_height = self.user_interface.window_height
        
        # Calculate size change
        width_change = new_width - current_width
        height_change = new_height - current_height
        
        # Create new_size tuple for brain hooks
        new_size = (new_width, new_height)  # ADD THIS LINE
        
        # Update window dimensions in UI
        self.user_interface.window_width = new_width
        self.user_interface.window_height = new_height
        
        # Update UI elements through user interface
        self.user_interface.handle_window_resize(event)
        
        # Notify logic about resize with size change info
        self.brain_hooks.on_window_resize(width_change, height_change, new_size)
        self.handle_window_resize_event(
            width_change, 
            height_change,
            new_size
        )

    def allow_initial_startle(self):
        """Allow the squid to be startled after the initial delay."""
        self.initial_startle_allowed = True
        self.is_first_instance = False  # Reset the flag after the first instance
        #print("Initial startle protection period ended")
    
    def handle_window_resize_event(self, width_change, height_change, new_size):
        """Handle window resize events with specific effects"""
        # First resize startles the squid (only once and after the initial delay)
        if not self.has_been_resized and self.initial_startle_allowed:
            self.startle_squid(source="first_resize")
            self.has_been_resized = True
            self.add_thought("positive: My environment got bigger!")
            self.last_window_size = new_size
            return

        # Only startle for MAJOR size changes (increased threshold)
        if (abs(width_change) > 200 or abs(height_change) > 200) and random.random() < 0.3:  # Added randomness
            # self.startle_squid(source="major_resize") # STARTLE WHEN WINDOW IS RESIZED
            return

        # Check if window got bigger
        if new_size[0] > self.last_window_size[0] or new_size[1] > self.last_window_size[1]:
            # Positive effect for enlargement
            self.squid.happiness = min(100, self.squid.happiness + 5)
            self.squid.satisfaction = min(100, self.squid.satisfaction + 3)
            self.was_big = True

            memory_msg = "My environment got bigger!"
            self.squid.memory_manager.add_short_term_memory(
                'environment',
                'window_enlarged',
                memory_msg
            )
            self.add_thought("More space to swim!")

        # Check if window got smaller after being big
        elif self.was_big and (new_size[0] < self.last_window_size[0] or new_size[1] < self.last_window_size[1]):
            # Negative effect for reduction
            self.squid.happiness = max(0, self.squid.happiness - 5)
            self.squid.anxiety = min(100, self.squid.anxiety + 5)

            memory_msg = "negative: decreased happiness and increased anxiety from less space"
            self.squid.memory_manager.add_short_term_memory(
                'environment',
                'window_reduced',
                memory_msg
            )
            self.add_thought("The space is shrinking...")

        # Update last known size
        self.last_window_size = new_size

    def track_action(self, action_name):
        """Track what the squid is doing"""
        self.recent_actions.append(action_name)
        if len(self.recent_actions) > 10:
            self.recent_actions.pop(0)

    def feed_squid(self):
        """Modified to track action for neurogenesis"""
        # Track for neurogenesis FIRST
        if hasattr(self.brain_window, 'brain_widget') and \
           hasattr(self.brain_window.brain_widget, 'enhanced_neurogenesis'):
            self.brain_window.brain_widget.enhanced_neurogenesis.track_action('user_feeding')
        
        self.track_action('feeding')  # Keep original tracking
        self.brain_hooks.on_user_interaction('feed')
        
        # Get plugin results
        results = self.plugin_manager.trigger_hook("on_feed", 
                                                tamagotchi_logic=self, 
                                                squid=self.squid)
        
        # Check if any plugin returned False to prevent default behavior
        if False in results:
            return
        
        # Continue with original behavior
        if len(self.food_items) >= self.max_food:
            return
        
        # Only create one food item
        is_sushi = random.random() < 0.5
        self.spawn_food(is_sushi=is_sushi)

        if self.squid.hunger < 50:  # Feeding was successful
            self.brain_window.brain_widget.provide_outcome_feedback(1.0)

    def spawn_food(self, is_sushi=False):
        if len(self.food_items) >= self.max_food:
            return
        
        # Create only one food item
        from .display_scaling import DisplayScaling
        if is_sushi:
            food_pixmap = DisplayScaling.to_points(QtGui.QPixmap(os.path.join("images", "sushi.png")))
            food_item = QtWidgets.QGraphicsPixmapItem(food_pixmap)
            food_item.is_sushi = True
        else:
            food_pixmap = DisplayScaling.to_points(QtGui.QPixmap(os.path.join("images", "cheese.png")))
            food_item = QtWidgets.QGraphicsPixmapItem(food_pixmap)
            food_item.is_sushi = False

        food_x = random.randint(50, self.user_interface.window_width - 50 - self.food_width)
        food_item.setPos(food_x, 50)
        
        # Add to scene and tracking list
        self.user_interface.scene.addItem(food_item)
        self.food_items.append(food_item)  # Single addition
        self.brain_hooks.on_object_spawned('food')

        # Notify vision worker of scene change
        if hasattr(self.squid, 'mark_scene_objects_dirty'):
            self.squid.mark_scene_objects_dirty()

    def clean_environment(self):
        # Track for neurogenesis FIRST
        if hasattr(self.brain_window, 'brain_widget') and \
        hasattr(self.brain_window.brain_widget, 'enhanced_neurogenesis'):
            self.brain_window.brain_widget.enhanced_neurogenesis.track_action('user_cleaning')

        self.brain_hooks.on_user_interaction('clean')
        
        self.track_action('cleaning')
        current_time = time.time()
        if current_time - self.last_clean_time < self.clean_cooldown:
            remaining_cooldown = int(self.clean_cooldown - (current_time - self.last_clean_time))
            self.show_message(f"Cleaning is on cooldown. Please wait {remaining_cooldown} seconds.")
            return

        # Get plugin results
        results = self.plugin_manager.trigger_hook("on_clean",
                                                tamagotchi_logic=self,
                                                squid=self.squid)

        # Check if any plugin returned False to prevent default behavior
        if False in results:
            return

        self.last_clean_time = current_time

        # Create a cleaning line that extends beyond the window vertically
        self.cleaning_line = QtWidgets.QGraphicsLineItem(self.user_interface.window_width, -500,
                                                        self.user_interface.window_width, self.user_interface.window_height + 500)
        self.cleaning_line.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0), 15))  # Thick black line
        self.user_interface.scene.addItem(self.cleaning_line)

        # Show a message that cleaning has started
        self.show_message("Cleaning in progress...")

        # Set up animation parameters
        self.cleaning_progress = 0
        self.movement_rate = 200  # Movement rate in pixels per second
        self.cleaning_timer = QtCore.QTimer()
        self.cleaning_timer.timeout.connect(self.update_cleaning)
        self.cleaning_timer.start(500)  # Update every 1000 ms (1 second)

    def update_cleaning(self):
        self.cleaning_progress += self.movement_rate  # Increment progress by movement rate each second
        if self.cleaning_progress >= self.user_interface.window_width:
            self.cleaning_timer.stop()
            self.finish_cleaning()
            return

        new_x = self.user_interface.window_width - self.cleaning_progress
        self.cleaning_line.setLine(new_x, -500, new_x, self.user_interface.window_height + 500)

        self._sweep_away(new_x)

        # Force an update of the scene
        self.user_interface.scene.update()

    def _sweep_away(self, line_x=None):
        """Remove the poops and food that the cleaning line has passed, or
        with no line all there are."""
        poop_removed = False
        for poop_item in self.poop_items[:]:
            if line_x is None or poop_item.scenePos().x() > line_x:
                if poop_item.scene() is not None:       # not deleted by hand
                    self.user_interface.scene.removeItem(poop_item)
                self.poop_items.remove(poop_item)
                poop_removed = True

        for food_item in self.food_items[:]:
            if line_x is None or food_item.pos().x() > line_x:
                self.remove_food(food_item) # This calls mark_scene_objects_dirty internally

        if poop_removed and hasattr(self.squid, 'mark_scene_objects_dirty'):
            self.squid.mark_scene_objects_dirty()

    def finish_cleaning(self):
        # 1. remove the cleaning line (existing)
        self.user_interface.scene.removeItem(self.cleaning_line)

        # 2. count poops actually removed & award
        poops_removed = 0
        for poop_item in self.poop_items[:]:
            if not poop_item.scene():   # already erased by the swipe
                poops_removed += 1
        if poops_removed:
            self.statistics_window.award(25 * poops_removed)   # 25 per poop
        # The line leaves the tank in the middle of a step: what lies between
        # its last place and the left edge goes too.
        self._sweep_away()

        # 3. rest unchanged …
        if self.squid:
            self.squid.cleanliness = 100
            self.squid.happiness = min(100, self.squid.happiness + 20)
            self.squid.memory_manager.add_short_term_memory(
                'cleanliness', 'washed_clean',
                'Washed clean! Feeling fresh.',
                importance=3
            )
        
            bw = getattr(self.brain_window, 'brain_widget', None)
            if bw is not None and hasattr(bw, 'provide_outcome_feedback'):
                bw.provide_outcome_feedback(0.3, "the tank was cleaned")

            # Innate reflex: a clean tank is an unconditioned good.
            if getattr(self, 'hebbian_learning', None) is not None:
                try:
                    self.hebbian_learning.learn_from_organization()
                except Exception as e:
                    print(f"[Reflex] learn_from_organization failed: "
                          f"{type(e).__name__}: {e}")

        # Clear all DIRTY text immediately when cleaned
        self.user_interface.clear_dirty_text()
        
        self.show_message("Environment cleaned! Squid is happier!")
        self.user_interface.scene.update()

    def show_message(self, message):
        display = getattr(getattr(self, 'user_interface', None), 'show_message', None)
        if callable(display):
            # The UI removes only its own message, preserving name badges and
            # multiplayer labels. The old path deleted every text item.
            return display(message)
        # Call hook if available
        if hasattr(self, 'plugin_manager'):
            # Get modified message from plugins
            results = self.plugin_manager.trigger_hook(
                "on_message_display", 
                tamagotchi_logic=self,
                original_message=message
            )
            
            # Check if any plugin modified the message
            for result in results:
                if isinstance(result, str) and result:
                    message = result
                    break
        
        # Use the user_interface's scene instead of self.scene
        if hasattr(self, 'user_interface') and hasattr(self.user_interface, 'scene'):
            scene = self.user_interface.scene
            # Remove any existing message items
            for item in scene.items():
                if isinstance(item, QtWidgets.QGraphicsTextItem):
                    scene.removeItem(item)

            # Create a new QGraphicsTextItem for the message
            message_item = QtWidgets.QGraphicsTextItem(message)
            message_item.setDefaultTextColor(QtGui.QColor(255, 255, 255))  # White text
            message_item.setFont(QtGui.QFont("Fio UI", 10, QtGui.QFont.Bold))
            message_item.setPos(0, self.user_interface.window_height - 75)  # Position the message higher
            message_item.setTextWidth(self.user_interface.window_width)
            message_item.setHtml(f'<div style="text-align: center; background-color: #000000; padding: 5px;">{message}</div>')
            message_item.setZValue(10)  # Ensure the message is on top
            message_item.setOpacity(1)

            # Add the new message item to the scene
            scene.addItem(message_item)

            # Fade out the message after 8 seconds
            # Parented to the message, or Python collects it on return and the
            # message neither fades nor goes away.
            fade_out_animation = QtCore.QPropertyAnimation(message_item, b"opacity",
                                                           message_item)
            fade_out_animation.setDuration(8000)
            fade_out_animation.setStartValue(1.0)
            fade_out_animation.setEndValue(0.0)
            fade_out_animation.finished.connect(lambda: scene.removeItem(message_item))
            fade_out_animation.start(QtCore.QAbstractAnimation.DeleteWhenStopped)

    def show_thought(self, text):
        """Display a squid 'thought' in yellow."""
        self.user_interface.show_message(f'<span style="color:#FFEB3B;">{text}</span>')


    def update_score(self):
        if self.squid is not None:
            if not self.squid.is_sick and self.squid.happiness >= 80 and self.squid.cleanliness >= 80:
                self.points += 1
            elif self.squid.is_sick or self.squid.hunger >= 80 or self.squid.happiness <= 20:
                self.points -= 1

            self.user_interface.update_points(self.points)

    def toggle_debug_mode(self):
        """Toggle debug mode across all components without circular references"""
        # Set the new state directly (don't toggle twice)
        new_debug_mode = not self.debug_mode
        self.debug_mode = new_debug_mode
        
        # Propagate to statistics window
        if hasattr(self, 'statistics_window') and self.statistics_window:
            self.statistics_window.set_debug_mode(new_debug_mode)
        
        # Propagate to brain window, WITHOUT triggering a callback
        if hasattr(self, 'brain_window') and self.brain_window:
            # Set a flag to indicate we're in the middle of propagating
            self._propagating_debug_mode = True
            
            # Set brain window's debug mode
            self.brain_window.set_debug_mode(new_debug_mode)
            
            # Set brain widget's debug mode directly 
            if hasattr(self.brain_window, 'brain_widget'):
                self.brain_window.brain_widget.debug_mode = new_debug_mode
            
            # Clear the propagation flag
            self._propagating_debug_mode = False
        
        # User interface components
        if hasattr(self, 'user_interface'):
            if hasattr(self.user_interface, 'debug_mode'):
                self.user_interface.debug_mode = new_debug_mode
        
        print(f"Debug mode {'enabled' if new_debug_mode else 'disabled'}")

    def update_cleanliness_overlay(self):
        if self.squid is not None:
            cleanliness = self.squid.cleanliness
            # Use the new DIRTY text system instead of brown overlay
            self.user_interface.update_dirty_text(cleanliness)
            # Keep the overlay transparent (no more brown color)
            self.user_interface.cleanliness_overlay.setBrush(QtGui.QBrush(QtGui.QColor(0, 0, 0, 0)))
    
    def spawn_sushi(self):
        if len(self.food_items) < self.max_food:
            sushi_pixmap = QtGui.QPixmap(os.path.join("images", "sushi.png"))
            sushi_pixmap = sushi_pixmap.scaled(self.food_width, self.food_height)

            sushi_item = QtWidgets.QGraphicsPixmapItem(sushi_pixmap)

            sushi_x = random.randint(50, self.user_interface.window_width - 50 - self.food_width)
            sushi_y = 50  # Start at the top of the screen
            sushi_item.setPos(sushi_x, sushi_y)

            self.user_interface.scene.addItem(sushi_item)
            sushi_item = QtWidgets.QGraphicsPixmapItem(sushi_pixmap)
            sushi_item.is_sushi = True
            self.food_items.append(sushi_item)

            # Notify vision worker of scene change
            if hasattr(self.squid, 'mark_scene_objects_dirty'):
                self.squid.mark_scene_objects_dirty()

    def spawn_poop(self, x, y):
        if len(self.poop_items) < self.max_poop and self.squid is not None:
            poop_item = ResizablePixmapItem(self.squid.poop_images[0], category='poop')
            poop_item.setPos(x - self.squid.poop_width // 2, y)
            self.user_interface.scene.addItem(poop_item)
            self.poop_items.append(poop_item)
            self.brain_hooks.on_object_spawned('poop')

            # Notify vision worker of scene change
            if hasattr(self.squid, 'mark_scene_objects_dirty'):
                self.squid.mark_scene_objects_dirty()
            return True
        return False

    def restore_poop(self, pos):
        """A poop from a saved game, where it lay: one that can be cleaned."""
        poop_item = ResizablePixmapItem(self.squid.poop_images[0], category='poop')
        poop_item.setPos(pos)
        self.user_interface.scene.addItem(poop_item)
        self.poop_items.append(poop_item)

    def animate_poops(self):
        if self.squid is not None:
            # enumerate() gives the index directly – avoids an O(n) list.index()
            # lookup per item (previously O(n^2) over all poops each tick).
            for index, poop_item in enumerate(self.poop_items):
                current_frame = index % 2
                poop_item.setPixmap(self.squid.poop_images[current_frame])

    # ------------------------------------------------------------------
    # Reproduction, parental starvation and the egg (see src/lifecycle.py)
    # ------------------------------------------------------------------
    #: Pause between the parent dying and its egg starting to hatch, so the
    #: player sees the one happen before the other.
    HATCH_DELAY_MS = 3000

    def _lifecycle_setting(self, key):
        config = getattr(self, 'lifecycle_config', None)
        if not config:
            from .lifecycle import DEFAULT_CONFIG
            config = DEFAULT_CONFIG
        return config[key]

    def record_reproduction(self, mating_id, mate_uuid, mate_name="Squid"):
        """The host has resolved a mating with this tank's resident.

        One state change and one save: the resident becomes a parent and its
        egg is laid in the same Lifecycle record, which is written in a single
        atomic save before this returns. The caller only tells the visiting
        squid afterwards, so a crash can lose the visitor's news of the event
        but never the event itself, and can never write half of it.

        Returns True only the first time; a repeat lays nothing.
        """
        squid = self.squid
        if squid is None:
            return False
        x, y = self._egg_position()
        if not squid.lifecycle.record_reproduction(mating_id, mate_uuid,
                                                   mate_name, x, y):
            return False
        # This parent's half of the hatchling's weights, taken now, from the
        # brain that mated (src/inheritance.py). The mate's half arrives from
        # its own machine (add_mate_genes).
        brain = getattr(getattr(self, 'brain_window', None), 'brain_widget', None)
        weights = getattr(brain, 'weights', None)
        if isinstance(weights, dict) and weights:
            try:
                from .inheritance import gamete
                squid.lifecycle.add_genes(mating_id, squid.name, gamete(weights))
            except Exception as e:
                # The egg is laid regardless; it hatches from what it carries.
                print(f"[Lifecycle] could not take this parent's genes: {e}")
        self._place_egg()
        self.clear_ink()
        try:
            self.save_game()
        except Exception as e:
            # The record is still held in memory and goes out with the next
            # save; the event is not undone because a write failed.
            print(f"[Lifecycle] could not save the mating immediately: {e}")
        self.show_message(f"{squid.name} and {mate_name} produced an egg. "
                          f"{squid.name} has stopped eating.")
        return True

    def on_rock_hit(self, target_item, throw):
        """Something thrown - a rock, or poop (throw['what']) - struck a squid.
        Tell the plugins - the multiplayer host lets the struck squid feel it -
        with the fact only: what, and how hard, never why."""
        own_body = target_item is self.squid.squid_item
        felt = self.feel_rock_hit(throw) if own_body else False
        manager = getattr(self, 'plugin_manager', None)
        results = []
        if manager is not None and hasattr(manager, 'trigger_hook'):
            results = manager.trigger_hook('on_rock_hit',
                                 target_uuid=(str(self.squid.uuid) if target_item is self.squid.squid_item
                                              else str(getattr(target_item, 'peer_uuid', '') or '')),
                                 throw=throw)
        if own_body and felt and not any(result is True for result in results):
            # Disabling the transport cannot undo a projectile already in
            # flight. Keep the physical fact even without an active plugin.
            what = throw.get('what', 'rock')
            self.squid.memory_manager.add_short_term_memory('social', f"{what}:{throw['throw_id']}",
                dict({'peer_uuid': throw.get('source_uuid', ''), 'hits_taken': 1, 'what': what},
                     **felt), importance=3)

    def feel_rock_hit(self, throw):
        """The resident's body owns damage/startle, once per physical impact."""
        throw_id = (throw or {}).get('throw_id')
        if not isinstance(throw_id, str) or not throw_id:
            return False
        hits = getattr(self, '_felt_rock_hits', None)
        if hits is None:
            self._felt_rock_hits = hits = set()
        if throw_id in hits:
            return False
        hits.add(throw_id)
        from .throwing import feel_hit
        # What changed, or True for a strike that changed nothing it measures.
        return feel_hit(self.squid, (throw or {}).get('what', 'rock'),
                        startle=lambda source: self.startle_squid(source=source)) or True

    def throw_visitor_rock(self, actor, rock, intent):
        plugin = self.plugin_manager.plugins.get('multiplayer', {}).get('instance')
        if plugin is None:
            return None
        node = plugin.visit_node_ids.get(actor.uuid)
        visual = plugin.entity_manager.remote_squids.get(node, {}).get('visual')
        if visual is None:
            return None
        return self.rock_interaction.throw_from_visitor(actor, rock, intent, visual)

    def ink_visitor(self, actor):
        self.create_ink_cloud((actor.x + self.squid.squid_width/2,
                               actor.y + self.squid.squid_height/2), record=False)

    def add_mate_genes(self, mating_id, mate_name, genes):
        """The mate's half of the hatchling's weights has arrived: keep it with
        the egg and save. True if it was kept now (once, for this egg only)."""
        squid = self.squid
        if squid is None or not squid.lifecycle.add_genes(mating_id, mate_name, genes):
            return False
        try:
            self.save_game()
        except Exception as e:
            print(f"[Lifecycle] could not save the mate's genes immediately: {e}")
        return True

    def _egg_position(self):
        """On the tank floor, below where the parent is."""
        ui = self.user_interface
        width = float(getattr(ui, 'window_width', 1280))
        height = float(getattr(ui, 'window_height', 900))
        squid = self.squid
        x = float(getattr(squid, 'squid_x', width / 2))
        x = max(50.0, min(width - 120.0, x))
        y = max(50.0, height - 120.0 - 92.0)
        return x, y

    def _place_egg(self):
        """Put the egg in the tank. Safe to call repeatedly."""
        egg = self.squid.lifecycle.egg if self.squid else None
        if not egg:
            return None
        existing = getattr(self, 'egg_item', None)
        if existing is not None and getattr(existing, 'egg_id', None) == egg['egg_id']:
            try:
                if existing.scene() is not None:
                    return existing
            except RuntimeError:
                pass
        self._remove_egg_item()
        from .display_scaling import DisplayScaling
        item = QtWidgets.QGraphicsPixmapItem(
            DisplayScaling.to_points(QtGui.QPixmap(os.path.join("images", "egg.png"))))
        # A category nothing else recognises: it is not food, a rock or a
        # decoration, so it is not eaten, carried, contested or saved twice.
        item.category = 'egg'
        item.egg_id = egg['egg_id']
        item.setPos(egg['x'], egg['y'])
        self.user_interface.scene.addItem(item)
        self.egg_item = item
        if hasattr(self.squid, 'mark_scene_objects_dirty'):
            self.squid.mark_scene_objects_dirty()
        return item

    def _await_hatching(self):
        """A dead squid's moment before what follows it: three seconds, or for
        an egg it left as long as that takes to become the egg that hatches."""
        delay = self.HATCH_DELAY_MS
        if self.squid.lifecycle.egg:
            from .lifecycle import EGG_HATCHES_AFTER, EGG_STEP_SECONDS
            QtCore.QTimer.singleShot(int(EGG_STEP_SECONDS * 1000), self._grow_egg)
            delay = int(EGG_HATCHES_AFTER * 1000)
        QtCore.QTimer.singleShot(delay, self.continue_after_death)

    def _grow_egg(self):
        """The egg grows and moves from where it was laid to where the egg of
        a new game is, a step a second, while the tank goes white around it:
        it ends as the very picture the hatching starts from, which takes
        over unseen."""
        if not self.squid.lifecycle.is_dead:
            return                          # another save was loaded meanwhile
        item = getattr(self, 'egg_item', None)
        view = getattr(self.user_interface, 'view', None)
        if item is None or view is None or getattr(self, '_egg_growing', None) is not None:
            return
        from .splash_screen import EggGrowing, SplashScreen, egg_box
        frame = SplashScreen.load_frame(1)
        if frame is None:
            return
        window = self.user_interface.window
        laid = view.viewportTransform().mapRect(
            item.mapRectToScene(QtCore.QRectF(egg_box(item.pixmap()))))
        laid.translate(QtCore.QPointF(view.viewport().mapTo(window, QtCore.QPoint(0, 0))))
        self._egg_growing = EggGrowing(window, frame, laid)
        item.setVisible(False)              # it is the growing one from here on

    def _remove_egg_item(self):
        growing = getattr(self, '_egg_growing', None)
        self._egg_growing = None
        if growing is not None:
            try:
                growing.end()
            except RuntimeError:            # gone with its window
                pass
        item = getattr(self, 'egg_item', None)
        self.egg_item = None
        if item is None:
            return
        try:
            scene = item.scene()
            if scene is not None:
                scene.removeItem(item)
        except RuntimeError:
            pass

    def _restore_lifecycle(self, data):
        """Bring the lifecycle back from a save, and resume where it was."""
        squid = self.squid
        squid.lifecycle = Lifecycle.from_dict(data)
        self._remove_egg_item()
        if squid.lifecycle.egg:
            self._place_egg()
        if squid.lifecycle.is_dead:
            # Closed while the squid was dead or its egg was hatching. Its
            # headstone came back with the decorations; what follows picks up
            # from the saved state, and only once.
            self._lay_to_rest()
            self._await_hatching()

    def _lay_to_rest(self):
        """A dead squid stops, and its body gives way to its headstone."""
        squid = self.squid
        squid.can_move = False
        squid.is_fleeing = False
        squid.pursuing_food = False
        squid.status = "dead"
        if hasattr(squid, 'clear_neural_drive'):
            squid.clear_neural_drive()
        if hasattr(squid, 'remove_view_cone'):
            squid.remove_view_cone()
        item = getattr(squid, 'squid_item', None)
        if item is not None:
            item.setVisible(False)

    def _place_headstone(self):
        """One of the stones in images/headstones, at random, on the tank
        floor beneath where the squid died, bearing its name. A decoration
        like any other, except that it is never carried, thrown or deleted.
        """
        from .ui import HEADSTONE_DIR
        squid = self.squid
        try:
            stones = sorted(n for n in os.listdir(HEADSTONE_DIR)
                            if n.lower().endswith('.png'))
        except OSError:
            stones = []
        if not stones:
            return None
        path = os.path.join(HEADSTONE_DIR, random.choice(stones))
        item = ResizablePixmapItem(QtGui.QPixmap(path), path)
        # Its name, how long it lived and its fights, for its epitaph.
        from .lifecycle import headstone_record
        statistics = getattr(squid, 'statistics', None)
        age = getattr(statistics, 'get_total_age_seconds', None)
        item.set_epitaph(headstone_record(
            squid, age() if callable(age) else 0.0,
            getattr(statistics, 'fights_won', 0), getattr(statistics, 'fights_lost', 0)))
        item.limit_headstone(squid)
        stone = item.pixmap()
        ui = self.user_interface
        width = float(getattr(ui, 'window_width', 1280))
        height = float(getattr(ui, 'window_height', 900))
        centre = float(squid.squid_x) + float(getattr(squid, 'squid_width', 0)) / 2
        item.setPos(max(0.0, min(width - stone.width(), centre - stone.width() / 2)),
                    max(0.0, height - 120.0 - stone.height()))
        ui.scene.addItem(item)
        if hasattr(squid, 'mark_scene_objects_dirty'):
            squid.mark_scene_objects_dirty()
        return item

    #: How each death is told.
    DEATH_MESSAGES = {
        CAUSE_STARVED: "{name} has died.",
        CAUSE_NEGLECTED: "{name} has died of neglect.",
        CAUSE_SICKNESS: "{name} has died of sickness.",
        CAUSE_INJURED: "{name} has died of its injuries.",
    }

    def on_squid_died(self):
        """The squid has died, of any cause. Called once, by the transition."""
        squid = self.squid
        # The multiplayer plugin, if it is running, ends visits to and by this
        # squid, so nothing is left pointing at it; the achievements plugin
        # awards CIRCLE OF LIFE to a parent. First: ending its own visit gives
        # a squid its body back, and nothing a plugin shows may replace the
        # news of the death.
        plugin_manager = getattr(self, 'plugin_manager', None)
        if plugin_manager is not None:
            try:
                plugin_manager.register_hook("on_squid_died")
                plugin_manager.trigger_hook("on_squid_died", tamagotchi_logic=self,
                                            squid=squid)
            except Exception as e:
                print(f"[Lifecycle] on_squid_died hook failed: {e}")
        self._lay_to_rest()
        self._place_headstone()
        message = self.DEATH_MESSAGES.get(squid.lifecycle.death_cause,
                                          self.DEATH_MESSAGES[CAUSE_STARVED])
        self.show_message(message.format(name=squid.name))
        try:
            self.save_game()
        except Exception as e:
            print(f"[Lifecycle] could not save the death: {e}")
        self._await_hatching()

    def continue_after_death(self):
        """What follows a death: the parent's egg hatches, or - with no egg -
        a new squid hatches from a fresh one. The headstone stays either way.
        """
        lifecycle = getattr(self.squid, 'lifecycle', None)
        if lifecycle is None or not lifecycle.is_dead:
            return False
        if lifecycle.egg is not None:
            return self.begin_egg_hatching()
        window = getattr(self.user_interface, 'window', None)
        replace = getattr(window, 'replace_dead_squid', None)
        if not callable(replace):
            return False
        return bool(replace(str(self.squid.uuid)))

    def begin_egg_hatching(self):
        """The dead parent's egg hatches into a new game. No cancel.

        The egg is marked hatching and saved before anything else, so a crash
        from here on resumes this hatch rather than starting a second one.
        The new game itself is the main window's, the same sequence as a
        start with no save.
        """
        squid = self.squid
        lifecycle = getattr(squid, 'lifecycle', None)
        if lifecycle is None or not lifecycle.is_dead or lifecycle.egg is None:
            return False
        if lifecycle.begin_hatching():
            try:
                self.save_game()
            except Exception as e:
                print(f"[Lifecycle] could not save the hatching egg: {e}")
        elif lifecycle.egg_state != EGG_HATCHING:
            return False
        window = getattr(self.user_interface, 'window', None)
        hatch = getattr(window, 'hatch_egg', None)
        if not callable(hatch):
            return False
        return bool(hatch(lifecycle.egg['egg_id']))

    def game_over(self):
        game_over_dialog = QtWidgets.QMessageBox()
        game_over_dialog.setIcon(QtWidgets.QMessageBox.Critical)
        game_over_dialog.setText("Game Over")
        game_over_dialog.setInformativeText("Your squid has died due to poor health.")
        game_over_dialog.setWindowTitle("Game Over")
        game_over_dialog.exec_()
        self.user_interface.window.close()

        # Add any additional game over logic or cleanup here
        print("Game Over - Squid died due to poor health")

        # Save the game state before resetting
        self.save_game()

        # Reset the game state
        self.reset_game()

    def reset_game(self):
        # Reset squid attributes
        self.squid.hunger = 25
        self.squid.sleepiness = 30
        self.squid.happiness = 100
        self.squid.cleanliness = 100
        self.squid.is_sleeping = False
        self.squid.health = 100
        self._set_sickness_state(False)

        # Reset new neurons
        self.squid.satisfaction = 50
        self.squid.anxiety = 10
        self.squid.curiosity = 70

        # Reset game variables
        self.cleanliness_threshold_time = 0
        self.hunger_threshold_time = 0
        self.last_clean_time = 0

        # Clear food and poop items
        for food_item in self.food_items:
            self.user_interface.scene.removeItem(food_item)
        self.food_items.clear()

        for poop_item in self.poop_items:
            self.user_interface.scene.removeItem(poop_item)
        self.poop_items.clear()
        
        # Clear all DIRTY text on reset
        self.user_interface.clear_dirty_text()

        # Reset squid position
        self.squid.squid_x = self.squid.center_x
        self.squid.squid_y = self.squid.center_y
        self.squid.squid_item.setPos(self.squid.squid_x, self.squid.squid_y)

        # Notify vision worker of scene change (cleared objects)
        if hasattr(self.squid, 'mark_scene_objects_dirty'):
            self.squid.mark_scene_objects_dirty()

        # Show a message
        self.show_message("Game reset. Take better care of your squid!")

        # Force an update of the scene
        self.user_interface.scene.update()

        # Save the game state after resetting
        self.save_game()

    def load_game(self) -> bool:
        # Use save_manager
        latest = self.save_manager.get_latest_save()
        if not latest:
            print("[Load] No save file found")
            return False

        try:
            data = {}
            squid_uuid = None

            with zipfile.ZipFile(latest, 'r') as zf:
                for fname in zf.namelist():
                    if fname == "uuid.txt":
                        raw = zf.read(fname).decode('utf-8').strip()
                        if "SquidSignature" in raw:
                            squid_uuid = raw.split("SquidSignature")[-1].strip()
                        else:
                            squid_uuid = raw
                        continue

                    if fname.endswith('.json'):
                        with zf.open(fname) as f:
                            key = os.path.splitext(fname)[0]
                            json_data = f.read().decode('utf-8')
                            if json_data.strip():
                                data[key] = json.loads(json_data)

            # === RESTORE UUID INTO LIVE SQUID ===
            if squid_uuid and self.squid:
                try:
                    import uuid
                    restored_uuid = uuid.UUID(squid_uuid)
                    old_uuid = self.squid.uuid
                    self.squid.uuid = restored_uuid
                    print(f"[Load] Restored Squid UUID: {restored_uuid} (was {old_uuid})")
                except ValueError as e:
                    print(f"[Load] Invalid UUID format in save: {squid_uuid} → {e}")

            # === Load game state ===
            game_state = data.get('game_state', {})
            if not game_state:
                print("[Load] No game_state found")
                return False

            squid_data = game_state.get('squid', {})
            if squid_data:
                for attr, value in squid_data.items():
                    # Statistics are a canonical model, not replaceable squid
                    # state. Older saves may nest their persisted values here.
                    if attr != 'statistics' and hasattr(self.squid, attr):
                        setattr(self.squid, attr, value)
                # Whose egg it hatched from is read off its lineage. A squid
                # that hatched from a fresh egg has no such attribute at all,
                # so the loop above never restored it and an heir forgot,
                # at its first reload, that it was one.
                lineage = squid_data.get('lineage')
                self.squid.lineage = lineage if isinstance(lineage, dict) else None
                if self.squid.lineage:
                    self.squid.inherited_from = [
                        str(parent) for parent in (self.squid.lineage.get('parents') or [])][:2]

            # Restore personality
            if 'personality' in squid_data:
                from .squid import Personality
                try:
                    self.squid.personality = Personality(squid_data['personality'])
                except ValueError:
                    pass

            # Restore the canonical statistics model after squid state so an
            # already-active sickness episode is resumed rather than recounted.
            statistics_data = data.get(
                'statistics',
                squid_data.get('statistics', {}),
            )
            self.squid.statistics.load_statistics(statistics_data)
            if hasattr(self.squid, 'fit_to_age'):
                self.squid.fit_to_age()
            self._set_sickness_state(getattr(self.squid, 'is_sick', False))
            self._restore_lifecycle(game_state.get('lifecycle'))

            # Load custom brain (Logic patched to load output bindings)
            custom_brain_data = data.get('custom_brain', {})
            custom_brain_loaded = False
            
            if custom_brain_data and custom_brain_data.get('is_custom_brain'):
                success, msg = restore_custom_brain_from_save(data, self.brain_window.brain_widget)
                print(f"[Load] Custom brain: {msg}")
                
                # Manually load bindings from custom brain definition ---
                if success and hasattr(self, 'neuron_output_monitor'):
                    brain_def = custom_brain_data.get('brain_definition', {})
                    if brain_def:
                        self.neuron_output_monitor.load_bindings_from_brain(brain_def)
                        custom_brain_loaded = True
                        print(f"     + Synced custom output bindings to monitor")

            # Load brain state (Standard)
            brain_state = data.get('brain_state', {})
            if brain_state and hasattr(self, 'brain_window'):
                self.brain_window.set_brain_state(brain_state)
                self.refresh_neuron_count()
                
                # Manually load bindings if not using custom brain
                # This handles standard saves where bindings are stored in 'brain_state'
                if not custom_brain_loaded and hasattr(self, 'neuron_output_monitor'):
                    self.neuron_output_monitor.load_bindings_from_brain(brain_state)
                    print(f"     + Synced standard output bindings to monitor")

            # Load memories
            self.squid.memory_manager.short_term_memory = data.get('ShortTerm', [])
            self.squid.memory_manager.long_term_memory = data.get('LongTerm', [])

            # Load decorations
            decorations_data = game_state.get('decorations', [])
            self.user_interface.load_decorations_data(decorations_data)

            # Load logic state
            logic_data = game_state.get('tamagotchi_logic', {})
            self.cleanliness_threshold_time = logic_data.get('cleanliness_threshold_time', 0)
            self.hunger_threshold_time = logic_data.get('hunger_threshold_time', 0)
            self.last_clean_time = logic_data.get('last_clean_time', 0)
            self.points = logic_data.get('points', 0)
            
            # Restore achievements if available
            if 'achievements' in data:
                self._restore_achievements_data(data['achievements'])

            if hasattr(self, 'statistics_window'):
                self.statistics_window.set_score(self.points)
                self.statistics_window.update_statistics()

            print(f"[Load] Successfully loaded: {os.path.basename(latest)}")
            # Only a new game started the autosave timer (after its hatching
            # splash): a game that began from a save was never autosaved.
            # A load is never failed by its timer.
            if getattr(self, 'autosave_timer', None) is not None:
                self.start_autosave()
            return True

        except Exception as e:
            print(f"[Load] Failed to load game: {e}")
            import traceback
            traceback.print_exc()
            return False


    def save_game(self, is_autosave=False):
        """
        Save the complete game state including decorations.

        Args:
            is_autosave: Whether this is an autosave (True) or manual save (False)
        """
        # Import hashlib for duplicate detection
        import hashlib
        import json
        import uuid
        import time
        
        # Collect squid state
        squid_data = {
            'hunger': self.squid.hunger,
            'sleepiness': self.squid.sleepiness,
            'happiness': self.squid.happiness,
            'cleanliness': self.squid.cleanliness,
            'health': self.squid.health,
            'is_sick': self.squid.is_sick,
            'squid_x': self.squid.squid_x,
            'squid_y': self.squid.squid_y,
            'satisfaction': self.squid.satisfaction,
            'anxiety': self.squid.anxiety,
            'curiosity': self.squid.curiosity,
            'personality': self.squid.personality.value,
            'uuid': str(self.squid.uuid),  # Convert UUID to string
            'name': getattr(self.squid, 'name', 'Squid'),  # Save squid name if it exists
            # Its colour, as its player chose it. Loading has always read
            # this; saving never wrote it, so a coloured squid came back
            # from every save as plain as it hatched.
            'tint_color': rgb_of(getattr(self.squid, 'tint_color', None)),
            # A hatchling's parents and what it inherited from each
            # (src/inheritance.py). Kept with the squid for good: it used to
            # be known only until the game was closed.
            'lineage': getattr(self.squid, 'lineage', None),
        }

        # Statistics are owned by the model. The tab is a read-only projection.
        statistics_data = self.squid.statistics.to_dict()

        # Collect tamagotchi logic state
        tamagotchi_logic_data = {
            'cleanliness_threshold_time': self.cleanliness_threshold_time,
            'hunger_threshold_time': self.hunger_threshold_time,
            'last_clean_time': self.last_clean_time,
            'points': self.statistics_window.score
        }

        # Collect brain state
        brain_state = self.brain_window.get_brain_state()

        # Collect memory state
        short_term_memory = self.squid.memory_manager.short_term_memory
        long_term_memory = self.squid.memory_manager.long_term_memory

        # Collect decoration data from UI
        decorations_data = self.user_interface.get_decorations_data()

        # Collect achievement data from Achievements plugin (if enabled)
        achievements_data = None
        try:
            if hasattr(self, 'plugin_manager') and 'achievements' in self.plugin_manager.plugins:
                plugin_info = self.plugin_manager.plugins['achievements']
                if 'instance' in plugin_info:
                    instance = plugin_info['instance']
                    if hasattr(instance, 'get_save_data'):
                        achievements_data = instance.get_save_data()
        except Exception as e:
            # If plugin method fails, log warning and continue without achievements
            print(f"[Warning] Could not collect achievement data: {e}")
            achievements_data = None

        # Assemble complete save data
        save_data = {
            'game_state': {
                'squid': squid_data,
                'tamagotchi_logic': tamagotchi_logic_data,
                'decorations': decorations_data,
                # The parent's state and its egg, as one record, in the same
                # atomic write as everything else.
                'lifecycle': self.squid.lifecycle.to_dict()
                             if hasattr(self.squid, 'lifecycle') else None,
            },
            'brain_state': brain_state,
            'statistics': statistics_data,
            'ShortTerm': short_term_memory,
            'LongTerm': long_term_memory,
            'custom_brain': get_custom_brain_save_data()
        }

        # The life in order - every event that shaped this squid and the
        # brain it had at each (src/life_timeline.py), written beside the
        # rest as timeline.json for the Laboratory pages in extras/. Built
        # from what is already above; a save is never held up by it.
        try:
            from .life_timeline import build as build_timeline
            from .life_journey import build_journey, gather_facts
            chapters = None
            try:
                chapters = build_journey(gather_facts(
                    logic=self, brain=self.brain_window.brain_widget, squid=self.squid))
            except Exception:
                chapters = None
            save_data['timeline'] = build_timeline(save_data, journey=chapters)
        except Exception as problem:
            print(f"[Warning] Could not write the life timeline: {problem}")

        # Add achievements data if available (will be saved as achievements.json in the ZIP)
        if achievements_data is not None:
            save_data['achievements'] = achievements_data
            
        # === DUPLICATE DETECTION LOGIC ===
        # Create hash of save data to detect duplicates
        import time
        
        # Add timestamp for duplicate detection (not saved to file)
        save_data_for_hash = save_data.copy()
        # Remove any volatile fields that shouldn't affect hash
        save_data_for_hash.pop('achievements', None)
        
        # Create a custom JSON encoder that handles UUID objects
        class CustomJSONEncoder(json.JSONEncoder):
            def default(self, obj):
                if isinstance(obj, uuid.UUID):
                    return str(obj)
                # Let the base class default method raise the TypeError
                return json.JSONEncoder.default(self, obj)
        
        # Create hash of the save content
        save_hash = hashlib.md5(
            json.dumps(save_data_for_hash, sort_keys=True, cls=CustomJSONEncoder).encode()
        ).hexdigest()
        
        # Check if this is identical to the last save
        if hasattr(self, 'last_save_hash') and save_hash == self.last_save_hash:
            # Only skip for autosaves, allow manual saves even if identical
            if is_autosave:
                print(f"     Autosave skipped: identical to previous save")
                return False
            else:
                print(f"     Manual save detected as identical to previous save, but saving anyway")
        
        # Update last save hash
        self.last_save_hash = save_hash
        
        # Save using SaveManager
        filepath = self.save_manager.save_game(save_data, is_autosave)

        if filepath:
            save_type = "autosaved" if is_autosave else "saved"
            print(f"Game {save_type} successfully to {filepath}")
            
            # Update save count if tracking
            if not hasattr(self, 'save_count'):
                self.save_count = 0
            self.save_count += 1
            
            # Track autosave count separately
            if is_autosave:
                if not hasattr(self, 'autosave_count'):
                    self.autosave_count = 0
                self.autosave_count += 1
                print(f"     Autosave #{self.autosave_count}")
                    
            return True
        else:
            print(f"Failed to save game")
            return False
        
    def _restore_achievements_data(self, achievements_data):
        """Restore achievement data to the achievements plugin after loading save."""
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

    def _apply_save_data(self, save_data):
        """Apply loaded save data to game state"""
        if not save_data:
            return False
        
        # Check custom brain warning
        if not show_custom_brain_load_warning(self.user_interface, save_data):
            return False
        
        try:
            # Extract and apply game state
            game_state = save_data['game_state']
            squid_data = game_state['squid']
            
            self.squid.load_state(squid_data)
            self.squid.statistics.load_statistics(save_data.get('statistics', {}))
            if hasattr(self.squid, 'fit_to_age'):
                self.squid.fit_to_age()
            self._set_sickness_state(getattr(self.squid, 'is_sick', False))
            self._restore_lifecycle(game_state.get('lifecycle'))
            
            # Load custom brain
            custom_brain_data = save_data.get('custom_brain')
            if custom_brain_data and custom_brain_data.get('is_custom_brain'):
                success, msg = restore_custom_brain_from_save(save_data, self.brain_window.brain_widget)
                print(f"✅ {msg}" if success else f"⚠️ {msg}")
            
            # Load brain state
            brain_state = save_data.get('brain_state', {})
            self.brain_window.set_brain_state(brain_state)
            self.refresh_neuron_count()
            
            # Load memories
            self.squid.memory_manager.short_term_memory = save_data.get('ShortTerm', [])
            self.squid.memory_manager.long_term_memory = save_data.get('LongTerm', [])

            # Load decorations
            decorations_data = game_state.get('decorations', [])
            self.user_interface.load_decorations_data(decorations_data)

            # Notify vision worker of scene change (decorations loaded)
            if hasattr(self.squid, 'mark_scene_objects_dirty'):
                self.squid.mark_scene_objects_dirty()
            
            # Load game state
            logic_data = game_state['tamagotchi_logic']
            self.cleanliness_threshold_time = logic_data['cleanliness_threshold_time']
            self.hunger_threshold_time = logic_data['hunger_threshold_time']
            self.last_clean_time = logic_data['last_clean_time']
            self.points = logic_data['points']
            
            # UPDATE SCORE DISPLAY
            if hasattr(self, 'statistics_window'):
                self.statistics_window.set_score(self.points)
            
            print(f"✅ Loaded {len(decorations_data)} decorations")
            
            # UPDATE STATISTICS DISPLAY
            if hasattr(self, 'statistics_window'):
                self.statistics_window.update_statistics()
            
            self.set_simulation_speed(1)
            return True
            
        except Exception as e:
            print(f"❌ Error loading game: {e}")
            import traceback
            traceback.print_exc()
            return False
        
    def _get_pixmap_data(self, item):
        """Get pixmap data from a QGraphicsPixmapItem for serialization"""
        if hasattr(item, 'pixmap'):
            pixmap = item.pixmap()
            if not pixmap.isNull():
                # Convert pixmap to base64 encoded PNG data
                byte_array = QtCore.QByteArray()
                buffer = QtCore.QBuffer(byte_array)
                buffer.open(QtCore.QIODevice.WriteOnly)
                pixmap.save(buffer, "PNG")
                return byte_array.toBase64().data().decode('utf-8')
        return None

    def start_autosave(self):
        self.autosave_timer.start(300000)  # 300000 ms = 5 minutes

    def autosave(self):
        """Save on the timer. Whatever goes wrong with a save, the game goes
        on: an error raised from a timer ends the whole program, and a squid
        lost to a failed autosave is worse than one autosave missed."""
        print("     Autosaving...")
        try:
            self.save_game(is_autosave=True)
        except Exception as problem:
            import traceback
            traceback.print_exc()
            print(f"     Autosave failed and was skipped: {problem}")

    # New methods to update the new neurons
    def update_satisfaction(self):
        # Update satisfaction based on hunger, happiness, and cleanliness
        hunger_factor = max(0, 1 - self.squid.hunger / 100)
        happiness_factor = self.squid.happiness / 100
        cleanliness_factor = self.squid.cleanliness / 100

        satisfaction_change = (hunger_factor + happiness_factor + cleanliness_factor) / 3
        satisfaction_change = (satisfaction_change - 0.5) * 2  # Scale to range from -1 to 1

        self.squid.satisfaction += satisfaction_change * self.simulation_speed
        self.squid.satisfaction = max(0, min(100, self.squid.satisfaction))

    def update_anxiety(self):
        # Update anxiety based on hunger, cleanliness, and health
        hunger_factor = self.squid.hunger / 100
        cleanliness_factor = 1 - self.squid.cleanliness / 100
        health_factor = 1 - self.squid.health / 100

        if self.squid.personality == Personality.GREEDY:
            hunger_factor *= 1.5  # Greedy squids get more anxious when hungry

        anxiety_change = (hunger_factor + cleanliness_factor + health_factor) / 3

        if self.squid.personality == Personality.TIMID and self.squid.is_near_plant():
            anxiety_change *= 0.5  # Timid squids are less anxious near plants

        self.squid.anxiety += anxiety_change * self.simulation_speed
        self.squid.anxiety = max(0, min(100, self.squid.anxiety))

    def update_curiosity(self):
        # Update curiosity based on satisfaction and anxiety
        if self.squid.satisfaction > 70 and self.squid.anxiety < 30:
            curiosity_change = 0.2 * self.simulation_speed
        else:
            curiosity_change = -0.1 * self.simulation_speed

        # Adjust curiosity change based on personality
        if self.squid.personality == Personality.TIMID:
            curiosity_change *= 0.5  # Timid squids are less curious
        elif self.squid.personality == Personality.ADVENTUROUS:
            curiosity_change *= 1.5  # Adventurous squids are more curious

        self.squid.curiosity += curiosity_change
        self.squid.curiosity = max(0, min(100, self.squid.curiosity))


    def trigger_rock_test(self):
        """Trigger rock test from UI using the interaction manager"""
        if not hasattr(self, 'rock_interaction'):
            self.show_message("Rock interaction system not initialized!")
            return
                
        # Find all valid rocks in the scene using the interaction manager's checker
        rocks = [item for item in self.user_interface.scene.items() 
                if isinstance(item, ResizablePixmapItem) 
                and self.rock_interaction.is_valid_rock(item)]
        
        if not rocks:
            self.show_message("No rocks found in the tank!")
            return
            
        if not hasattr(self, 'squid'):
            self.show_message("Squid not initialized!")
            return
            
        # Find nearest rock to squid
        nearest_rock = min(rocks, key=lambda r: 
            math.hypot(
                r.sceneBoundingRect().center().x() - self.squid.squid_x,
                r.sceneBoundingRect().center().y() - self.squid.squid_y
            )
        )
        
        # Highlight the rock (visual feedback)
        self.highlight_rock(nearest_rock)
        
        # Start the test through the interaction manager
        self.rock_interaction.start_rock_test(nearest_rock)
        
        # Show status message
        self.show_message("Rock test initiated")

    def is_valid_rock(self, item):
        """Check if an item is a valid rock decoration"""
        if not isinstance(item, ResizablePixmapItem):
            return False
        # Check if it's a rock based on filename or category
        if hasattr(item, 'category') and item.category == 'rock':
            return True
        if hasattr(item, 'filename') and 'rock' in item.filename.lower():
            return True
        return False

    def update_rock_interaction(self):
        """Unified method used for both test and autonomous interactions"""
        if not hasattr(self.squid, 'current_rock_target') or not self.squid.current_rock_target:
            return
        
        rock = self.squid.current_rock_target
        rock_rect = rock.sceneBoundingRect()
        squid_rect = self.squid.squid_item.sceneBoundingRect()
        
        # Calculate precise distance between edges
        dx = rock_rect.center().x() - squid_rect.center().x()
        dy = rock_rect.center().y() - squid_rect.center().y()
        distance = math.hypot(dx, dy)
        
        if self.squid.status == "approaching_rock":
            if distance < 40:  # Close enough to pick up
                if self.squid.pick_up_rock(rock):
                    self.squid.status = "carrying_rock"
                    self.squid.rock_carry_timer = random.randint(30, 50)  # 3-5 seconds
                else:
                    self.squid.current_rock_target = None
            else:
                # Move toward rock at normal speed
                self.squid.move_toward_position(rock_rect.center())
        
        elif self.squid.status == "carrying_rock":
            self.squid.rock_carry_timer -= 1
            if self.squid.rock_carry_timer <= 0:
                self.rock_interaction.decide_rock_action()
                self.squid.current_rock_target = None

    def update_rock_test(self):
        """Delegate to interaction manager"""
        if hasattr(self, 'rock_interaction'):
            self.rock_interaction.update_rock_test()

    def update_status_bar(self):
            """Update the status bar with the current plugin state"""
            if hasattr(self.user_interface, 'status_bar'):
                self.user_interface.status_bar.update_plugins_status(self.plugin_manager)
                
                # Check for multiplayer plugin specifically
                if 'MultiplayerPlugin' in self.plugin_manager.enabled_plugins:
                    # Try to get the plugin instance
                    for plugin_name, plugin_data in self.plugin_manager.plugins.items():
                        if plugin_name == 'MultiplayerPlugin' and 'instance' in plugin_data:
                            plugin = plugin_data['instance']
                            
                            # Update network status if plugin has a network node
                            if hasattr(plugin, 'network_node') and plugin.network_node:
                                self.user_interface.status_bar.update_network_status(
                                    plugin.network_node.is_connected,
                                    plugin.network_node.node_id
                                )
                            
                            # Update peers count
                            if hasattr(plugin, 'network_node') and plugin.network_node:
                                peers_count = len(plugin.network_node.known_nodes)
                                self.user_interface.status_bar.update_peers_count(peers_count)

    def setup_poop_interaction(self):
        """Initialize poop interaction manager"""
        from .interactions2 import PoopInteractionManager
        
        # Check if config manager has poop config
        if not hasattr(self.config_manager, 'get_poop_config'):
            # Create a default poop config if not available
            def get_poop_config():
                return {
                    'min_carry_duration': 3.0,
                    'max_carry_duration': 9.0,
                    'pickup_prob': 0.2,
                    'throw_prob': 0.3,
                    # Optional additional config parameters
                    'happiness_penalty': 5,
                    'anxiety_increase': 10
                }
            self.config_manager.get_poop_config = get_poop_config
        
        # Initialize poop interaction
        self.poop_interaction = PoopInteractionManager(
            squid=self.squid,
            logic=self,
            scene=self.user_interface.scene,
            message_callback=self.show_message,
            config_manager=self.config_manager
        )

    def check_poop_interaction(self):
        """Unified method for poop interaction checks"""
        if not hasattr(self, 'poop_interaction'):
            self.setup_poop_interaction()
        
        if not getattr(self.squid, 'current_poop_target', None):
            return
        
        poop = self.squid.current_poop_target
        poop_rect = poop.sceneBoundingRect()
        squid_rect = self.squid.squid_item.sceneBoundingRect()
        
        # Calculate precise distance between edges
        dx = poop_rect.center().x() - squid_rect.center().x()
        dy = poop_rect.center().y() - squid_rect.center().y()
        distance = math.hypot(dx, dy)
        
        if self.squid.status == "approaching_poop":
            if distance < 40:  # Close enough to pick up
                if self.squid.pick_up_poop(poop):
                    self.squid.status = "carrying_poop"
                    self.squid.poop_carry_timer = random.randint(30, 50)  # 3-5 seconds
                else:
                    self.squid.current_poop_target = None
            else:
                # Move toward poop at normal speed
                self.squid.move_toward_position(poop_rect.center())
        
        elif self.squid.status == "carrying_poop":
            self.squid.poop_carry_timer -= 1
            if self.squid.poop_carry_timer <= 0:
                direction = "left" if random.random() < 0.5 else "right"
                if self.squid.throw_poop(direction):
                    self.squid.status = "roaming"
                    self.squid.current_poop_target = None
