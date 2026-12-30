import os
import random
import uuid
import time
from datetime import datetime
from enum import Enum
import math
from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtCore import QTimer
from .brain_about_tab import SQUID_NAMES
from .mental_states import MentalStateManager
from .memory_manager import MemoryManager
from .personality import Personality
from .decision_engine import DecisionEngine
from .image_cache import ImageCache
from .statistics_window import StatisticsWindow
from .squid_statistics import SquidStatistics
from .lifecycle import Lifecycle
from .vision_worker import (
    VisionWorker, 
    VisionResult, 
    SquidVisionState,
    SceneObject,
    extract_scene_objects,
    create_squid_vision_state
)


class Squid:

    def __init__(self, user_interface, tamagotchi_logic=None, personality=None, neuro_cooldown=None):
        self.ui = user_interface
        self.tamagotchi_logic = tamagotchi_logic
        self.memory_manager = MemoryManager()
        self.push_animation = None
        self.startled_icon = None
        self.startled_icon_offset = QtCore.QPointF(0, -100)
        self.ng_icon = None
        self.ng_icon_offset = QtCore.QPointF(0, -100)
        self.tint_color = None
        self.lineage = None        # parents and inherited synapses, for a hatchling
        self.name = random.choice(SQUID_NAMES)
        self.statistics = SquidStatistics(self)
        # Whether this squid has reproduced, is starving for it, or has died.
        # Every squid is born living; see src/lifecycle.py.
        self._lifecycle = Lifecycle()

        # Set neurogenesis cooldown (default to 180 seconds if not specified)
        self.neuro_cooldown = neuro_cooldown if neuro_cooldown is not None else 180

        # Rock interaction system
        self.carrying_rock = False
        self.current_rock = None  # Currently held rock
        self.rock_being_thrown = None  # Rock in mid-flight

        # Hoarding preferences
        self.hoard_corner = {
            Personality.GREEDY: (50, 50),          # Top-left
            Personality.STUBBORN: (self.ui.window_width-100, 50)  # Top-right
        }

        # Rock physics properties
        self.rock_velocity_x = 0
        self.rock_velocity_y = 0
        self.rock_throw_power = 10  # Base throw strength
        self.rock_throw_cooldown = 0

        # Startle transition tracking
        self.startled_transition = False
        self.startled_transition_frames = 0

        # Multiplayer-specific
        self.can_move = True           # Whether the squid can move (disable when away)
        self.is_transitioning = False  # Whether the squid is currently in transit

        # Rock Interactions
        self.rock_interaction_timer = QtCore.QTimer()
        self.rock_interaction_timer.timeout.connect(self.check_rock_interaction)
        self.rock_interaction_timer.start(1000)  # Check every second
        self.rock_hold_start_time = 0
        self.rock_hold_duration = 0
        self.rock_decision_made = False
        self.rock_animation_timer = QtCore.QTimer()
        self.rock_animation_timer.timeout.connect(self.update_rock_throw)

        self.load_images()
        self.load_poop_images()
        self.initialize_attributes()

        self.mental_state_manager = MentalStateManager(self, self.ui.scene)

        self.squid_item = QtWidgets.QGraphicsPixmapItem(self.current_image())
        self.squid_item.setPos(self.squid_x, self.squid_y)
        self.squid_item.setAcceptHoverEvents(True)  # Enable hover events
        self.squid_item.mousePressEvent = self.handle_squid_click  # Add click handler
        self.ui.scene.addItem(self.squid_item)
        self.anxiety_cooldown_timer = None
        self.ui.window.resizeEvent = self.handle_window_resize

        self.view_cone_item = None
        self.base_speed = 90  # Normal movement speed
        self.current_speed = self.base_speed

        # Neural drive: the brain's channel into movement. Output bindings set
        # this via set_neural_drive(); move_squid() consults it before falling
        # back to its own food/random logic. Without it, movement outputs like
        # seek_food and approach_rock wrote fields that move_squid overwrote on
        # the very next tick, so they could never affect behaviour.
        self.neural_drive = None
        self.is_fleeing = False
        self.view_cone_visible = False
        self.poop_timer = None
        self.animation_speed = 1
        self.base_move_interval = 1000  # 1 second
        self.health = 100
        self.is_sick = False
        self.sick_icon_item = None
        self.sick_icon_offset = QtCore.QPointF(0, -100)  # Offset the sick icon above the squid

        self.status = "roaming"  # Initialize status

        self.view_cone_angle = math.pi / 2.5  # Squid has a view cone of 80 degrees
        self.current_view_angle = random.uniform(0, 2 * math.pi)
        self.view_cone_change_interval = 2000  # milliseconds
        self.last_view_cone_change = 0
        self.pursuing_food = False
        self.target_food = None

        # View cone periodic scanning
        self.view_cone_timer = QtCore.QTimer()
        self.view_cone_timer.timeout.connect(self.update_view_direction)
        self.view_cone_timer.start(1000)  # Every 1 second

        # Goal neurons
        self.satisfaction = 50
        self.anxiety = 0
        self.curiosity = 50

         # ===== VISION WORKER SETUP =====
        # Background thread for vision calculations
        self._vision_worker = VisionWorker()
        self._vision_worker.food_visibility_changed.connect(self._on_food_visibility_changed)
        self._vision_worker.visibility_update.connect(self._on_visibility_update)
        self._vision_worker.start()
        
        # Cached vision results
        self._cached_vision: Optional[VisionResult] = None
        self._cached_visible_food: List[Tuple[float, float]] = []
        self._cached_can_see_food: bool = False
        self._cached_can_see_plant: bool = False
        
        # Vision update timer - updates worker with squid state
        self._vision_update_timer = QtCore.QTimer()
        self._vision_update_timer.timeout.connect(self._update_vision_worker)
        self._vision_update_timer.start(50)  # 20 Hz updates
        
        # Scene object cache for vision worker
        self._scene_objects_dirty = True
        self._cached_scene_objects: List[SceneObject] = []
        

        if personality is None:
            self.personality = random.choice(list(Personality))
        else:
            self.personality = personality
            
        self.uuid = uuid.uuid4()

    @property
    def lifecycle(self) -> Lifecycle:
        """Created on first use too, for a squid built without __init__."""
        lifecycle = self.__dict__.get('_lifecycle')
        if lifecycle is None:
            lifecycle = self._lifecycle = Lifecycle()
        return lifecycle

    @lifecycle.setter
    def lifecycle(self, value: Lifecycle):
        self._lifecycle = value

    @property
    def carrying_rock(self):
        return hasattr(self, 'is_carrying_rock') and self.is_carrying_rock
    
    @carrying_rock.setter
    def carrying_rock(self, value):
        self.is_carrying_rock = value
    
    @property
    def carrying_poop(self):
        """Mirrors carrying_rock. PoopInteractionManager sets is_carrying_poop
        and reads carrying_poop, but the property was never defined - so its
        hasattr() guards always failed and check_poop_hold_time()/drop_poop()
        could never run. DecisionEngine also reads it directly.
        """
        return getattr(self, 'is_carrying_poop', False)

    @carrying_poop.setter
    def carrying_poop(self, value):
        self.is_carrying_poop = value

    @property 
    def current_rock(self):
        return getattr(self, 'carried_rock', None)
    
    @current_rock.setter
    def current_rock(self, value):
        self.carried_rock = value

    @property
    def hunger(self):
        return self._hunger

    @hunger.setter
    def hunger(self, value):
        old_value = getattr(self, '_hunger', 50)
        self._hunger = max(0, min(100, value))
        
        # Trigger hook if value changed and tamagotchi_logic exists
        if old_value != self._hunger and hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_hunger_change", 
                    squid=self, 
                    old_value=old_value, 
                    new_value=self._hunger
                )
                
                # General state change hook
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_squid_state_change",
                    squid=self,
                    attribute="hunger",
                    old_value=old_value,
                    new_value=self._hunger
                )

    @property
    def happiness(self):
        return self._happiness

    @happiness.setter
    def happiness(self, value):
        old_value = getattr(self, '_happiness', 100)
        self._happiness = max(0, min(100, value))
        
        # Trigger hook if value changed and tamagotchi_logic exists
        if old_value != self._happiness and hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_happiness_change", 
                    squid=self, 
                    old_value=old_value, 
                    new_value=self._happiness
                )
                
                # General state change hook
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_squid_state_change",
                    squid=self,
                    attribute="happiness",
                    old_value=old_value,
                    new_value=self._happiness
                )

    @property
    def cleanliness(self):
        return self._cleanliness

    @cleanliness.setter
    def cleanliness(self, value):
        old_value = getattr(self, '_cleanliness', 100)
        self._cleanliness = max(0, min(100, value))
        
        # Trigger hook if value changed and tamagotchi_logic exists
        if old_value != self._cleanliness and hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_cleanliness_change", 
                    squid=self, 
                    old_value=old_value, 
                    new_value=self._cleanliness
                )
                
                # General state change hook
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_squid_state_change",
                    squid=self,
                    attribute="cleanliness",
                    old_value=old_value,
                    new_value=self._cleanliness
                )

    @property
    def sleepiness(self):
        return self._sleepiness

    @sleepiness.setter
    def sleepiness(self, value):
        old_value = getattr(self, '_sleepiness', 30)
        self._sleepiness = max(0, min(100, value))
        
        # Trigger hook if value changed and tamagotchi_logic exists
        if old_value != self._sleepiness and hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_sleepiness_change", 
                    squid=self, 
                    old_value=old_value, 
                    new_value=self._sleepiness
                )
                
                # General state change hook
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_squid_state_change",
                    squid=self,
                    attribute="sleepiness",
                    old_value=old_value,
                    new_value=self._sleepiness
                )

    @property
    def satisfaction(self):
        return self._satisfaction

    @satisfaction.setter
    def satisfaction(self, value):
        old_value = getattr(self, '_satisfaction', 50)
        self._satisfaction = max(0, min(100, value))
        
        # Trigger hook if value changed and tamagotchi_logic exists
        if old_value != self._satisfaction and hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_satisfaction_change", 
                    squid=self, 
                    old_value=old_value, 
                    new_value=self._satisfaction
                )
                
                # General state change hook
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_squid_state_change",
                    squid=self,
                    attribute="satisfaction",
                    old_value=old_value,
                    new_value=self._satisfaction
                )

    @property
    def anxiety(self):
        return self._anxiety

    @anxiety.setter
    def anxiety(self, value):
        old_value = getattr(self, '_anxiety', 10)
        self._anxiety = max(0, min(100, value))
        
        # Trigger hook if value changed and tamagotchi_logic exists
        if old_value != self._anxiety and hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_anxiety_change", 
                    squid=self, 
                    old_value=old_value, 
                    new_value=self._anxiety
                )
                
                # General state change hook
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_squid_state_change",
                    squid=self,
                    attribute="anxiety",
                    old_value=old_value,
                    new_value=self._anxiety
                )

    @property
    def curiosity(self):
        return self._curiosity

    @curiosity.setter
    def curiosity(self, value):
        old_value = getattr(self, '_curiosity', 50)
        self._curiosity = max(0, min(100, value))
        
        # Trigger hook if value changed and tamagotchi_logic exists
        if old_value != self._curiosity and hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_curiosity_change", 
                    squid=self, 
                    old_value=old_value, 
                    new_value=self._curiosity
                )
                
                # General state change hook
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_squid_state_change",
                    squid=self,
                    attribute="curiosity",
                    old_value=old_value,
                    new_value=self._curiosity
                )

    def _on_food_visibility_changed(self, can_see: bool, food_positions: list):
        """Handle food visibility change from vision worker"""
        old_can_see = self._cached_can_see_food
        self._cached_can_see_food = can_see
        self._cached_visible_food = food_positions
        
        # React to visibility change
        if can_see and not old_can_see:
            # Food just became visible
            if hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
                if hasattr(self.tamagotchi_logic, 'brain_window'):
                    self.tamagotchi_logic.brain_window.add_thought("I see food!")
        
        elif not can_see and old_can_see:
            # Food just became invisible
            self.pursuing_food = False
            self.target_food = None

    def _update_scene_objects(self):
        """Update the cached scene objects for vision worker"""
        if not self.tamagotchi_logic:
            return
        
        try:
            objects = []
            
            # Add food items
            for item in self.tamagotchi_logic.food_items:
                try:
                    pos = item.pos()
                    rect = item.boundingRect()
                    objects.append(SceneObject(
                        x=pos.x(),
                        y=pos.y(),
                        width=rect.width(),
                        height=rect.height(),
                        category='food',
                        is_sushi=getattr(item, 'is_sushi', False)
                    ))
                except:
                    pass
            
            # Add decorations from scene
            if hasattr(self.ui, 'scene'):
                for item in self.ui.scene.items():
                    # Check if it's a decoration item
                    if hasattr(item, 'category') and item.category in ('plant', 'rock', 'poop'):
                        try:
                            pos = item.pos()
                            rect = item.boundingRect()
                            objects.append(SceneObject(
                                x=pos.x(),
                                y=pos.y(),
                                width=rect.width(),
                                height=rect.height(),
                                category=item.category
                            ))
                        except:
                            pass
            
            # Send to vision worker
            self._vision_worker.update_scene_objects(objects)
            self._cached_scene_objects = objects
            self._scene_objects_dirty = False
            
        except Exception as e:
            print(f"Error updating scene objects: {e}")

    def mark_scene_objects_dirty(self):
        """Call when objects are added/removed from scene"""
        self._scene_objects_dirty = True

    def _update_vision_worker(self):
        """Periodically update vision worker with current state"""
        if not hasattr(self, '_vision_worker') or not self._vision_worker:
            return
        
        # Update squid state
        try:
            squid_state = create_squid_vision_state(self)
            self._vision_worker.update_squid_state(squid_state)
        except Exception as e:
            print(f"Error updating squid vision state: {e}")
        
        # FIX: Always update scene objects if food exists (because food moves constantly!)
        # The dirty flag is only set when items are added/removed, but we need 
        # fresh coordinates for sinking food items every cycle.
        has_food = self.tamagotchi_logic and getattr(self.tamagotchi_logic, 'food_items', False)
        
        if self._scene_objects_dirty or has_food:
            self._update_scene_objects()

    def _on_visibility_update(self, result: VisionResult):
        """Handle full visibility update from vision worker"""
        # Discard stale updates if scene has changed since this calculation started
        if getattr(self, '_scene_objects_dirty', False):
            return

        self._cached_vision = result
        self._cached_visible_food = result.visible_food
        self._cached_can_see_food = result.can_see_food
        self._cached_can_see_plant = result.can_see_plant

    def update_view_direction(self):
        """
        Called every 1 second by a QTimer.
        Makes the squid actively scan its environment by changing gaze direction.
        Includes smart hunger-based food bias + instant brain refresh.
        """
        # Don't interrupt important states
        if (getattr(self, 'is_sleeping', False) or 
            getattr(self, 'is_fleeing', False) or 
            getattr(self, 'pursuing_food', False)):
            return

        if not hasattr(self, 'tamagotchi_logic') or not self.tamagotchi_logic:
            return

        old_angle = self.current_view_angle

        # === Something that has just appeared holds the gaze (notice) ===
        attending = self._look_at_noticed()

        # === Normal scanning: random direction ===
        if not attending:
            self.current_view_angle = random.uniform(0, 2 * math.pi)

        # === Hunger override: high chance to look toward nearest food ===
        if not attending and self.hunger > 65 and self.tamagotchi_logic.food_items:
            nearest_food = min(
                self.tamagotchi_logic.food_items,
                key=lambda f: self.distance_to(f.pos().x(), f.pos().y()),
                default=None
            )
            if nearest_food:
                fx = nearest_food.pos().x() + nearest_food.boundingRect().width() / 2
                fy = nearest_food.pos().y() + nearest_food.boundingRect().height() / 2
                sx = self.squid_x + self.squid_width / 2
                sy = self.squid_y + self.squid_height / 2

                target_angle = math.atan2(fy - sy, fx - sx)

                # The hungrier, the more likely to snap gaze directly at food
                hunger_factor = (self.hunger - 65) / 35.0  # 0.0 -> 1.0 as hunger goes 65->100
                if random.random() < hunger_factor:
                    self.current_view_angle = target_angle
                    
                    # FIX: Force immediate vision sync when locked on
                    # This bridges the gap between "looking" (angle set) and "seeing" (worker detection)
                    # ensuring the squid immediately pursues what it just decided to look at.
                    self._force_sync_vision_until = time.time() + 0.5 
                    
                else:
                    # Look near the food (curious glancing)
                    self.current_view_angle = target_angle + random.uniform(-0.8, 0.8)

        # === Force immediate brain update so 'can_see_food' neuron reacts instantly ===
        if old_angle != self.current_view_angle:
            # Option 1: Direct brain hook refresh (most reliable)
            if hasattr(self.tamagotchi_logic, 'brain_hooks'):
                # This recalculates all input neurons including can_see_food
                QtCore.QTimer.singleShot(10, lambda: self.tamagotchi_logic.apply_input_neurons_to_brain())

            # Option 2: Trigger full brain tick (fallback, also works)
            if hasattr(self.tamagotchi_logic, 'update_squid_brain'):
                QtCore.QTimer.singleShot(20, self.tamagotchi_logic.update_squid_brain)

            # Optional: Visual feedback in VisionWindow
            if hasattr(self.tamagotchi_logic, 'vision_window') and self.tamagotchi_logic.vision_window:
                self.tamagotchi_logic.vision_window.update_view()

    def apply_tint(self, color):
        """Squid can change colour!"""
        self.tint_color = color
        self.update_squid_image()

    def set_animation_speed(self, speed):
        self.animation_speed = speed

    def finish_eating(self):
        """Reset status after eating"""
        # Check if status contains "eating" (handles "eating cheese", "eating sushi", "eating greedily", etc.)
        if "eating" in self.status.lower():
            # Reset to personality-appropriate default status
            if self.personality == Personality.TIMID:
                self.status = "cautiously exploring"
            elif self.personality == Personality.ADVENTUROUS:
                self.status = "boldly exploring"
            else:
                self.status = "roaming"
        
        # Always clear the is_eating flag
        self.is_eating = False
            
        # Make sure the brain is updated
        if hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            self.tamagotchi_logic.update_squid_brain()


    def load_images(self):
        """Load images with cache to reduce memory usage and apply resolution scaling"""
        from .display_scaling import DisplayScaling
        
        # 70% on a 1080p screen, measured in real pixels; in points on a
        # Retina Mac (DisplayScaling.squid_scale).
        image_scale = DisplayScaling.squid_scale()
        # The body is smaller until it is grown. The icons above it are not.
        body_scale = DisplayScaling.squid_scale(self.size_share())
        
        # Load original images from cache
        original_images = {
            "left1": ImageCache.get_pixmap(os.path.join("images", "left1.png")),
            "left2": ImageCache.get_pixmap(os.path.join("images", "left2.png")),
            "right1": ImageCache.get_pixmap(os.path.join("images", "right1.png")),
            "right2": ImageCache.get_pixmap(os.path.join("images", "right2.png")),
            "up1": ImageCache.get_pixmap(os.path.join("images", "up1.png")),
            "up2": ImageCache.get_pixmap(os.path.join("images", "up2.png")),
            "sleep1": ImageCache.get_pixmap(os.path.join("images", "sleep1.png")),
            "sleep2": ImageCache.get_pixmap(os.path.join("images", "sleep2.png")),
        }
        
        # Store original dimensions for reference
        self.original_width = original_images["left1"].width()
        self.original_height = original_images["left1"].height()
        
        # Scale images for current resolution
        self.images = {}
        for name, pixmap in original_images.items():
            # Calculate scaled size
            scaled_width = int(pixmap.width() * body_scale)
            scaled_height = int(pixmap.height() * body_scale)
            
            # Create scaled pixmap
            self.images[name] = pixmap.scaled(
                scaled_width, scaled_height,
                QtCore.Qt.KeepAspectRatio, 
                QtCore.Qt.SmoothTransformation
            )
        
        # Scale startled image
        original_startled = ImageCache.get_pixmap(os.path.join("images", "startled.png"))
        startled_width = int(original_startled.width() * image_scale)
        startled_height = int(original_startled.height() * image_scale)
        self.startled_image = original_startled.scaled(
            startled_width, startled_height,
            QtCore.Qt.KeepAspectRatio,
            QtCore.Qt.SmoothTransformation
        )

        # Scale neurogenesis icon image
        original_ng = ImageCache.get_pixmap(os.path.join("images", "ng.png"))
        ng_width = int(original_ng.width() * image_scale)
        ng_height = int(original_ng.height() * image_scale)
        self.ng_image = original_ng.scaled(
            ng_width, ng_height,
            QtCore.Qt.KeepAspectRatio,
            QtCore.Qt.SmoothTransformation
        )
        # The height the mental-state icons (sick, curious...) are drawn at:
        # full size, in points. They are pinned by their top edge, so the ng
        # icon - scaled with the squid, 70% on a 1080p screen - is dropped by
        # the difference to put its bottom edge where theirs is.
        self.head_icon_height = DisplayScaling.points(original_ng.height())
        
        # Update squid dimensions to match scaled size
        self.squid_width = self.images["left1"].width()
        self.squid_height = self.images["left1"].height()
        first_time = not hasattr(self, '_drawn_body_scale')
        self._drawn_body_scale = body_scale
        #: Its size once grown, whatever its age.
        self.grown_width = int(self.original_width * image_scale)
        self.grown_height = int(self.original_height * image_scale)
        
        if first_time:  # not at every pixel it grows
            print(f"Squid scaled to {self.squid_width}x{self.squid_height} pixels")

    def size_share(self):
        """How much of its full size this squid has reached, by its age."""
        from .lifecycle import size_at_age
        return size_at_age(self.statistics.get_total_age_seconds(),
                           getattr(self.tamagotchi_logic, 'lifecycle_config', None))

    def fit_to_age(self):
        """Draw the squid at the size its age gives it. False when that is
        the size it has: under a pixel's difference, nothing is redrawn."""
        from .display_scaling import DisplayScaling
        body_scale = DisplayScaling.squid_scale(self.size_share())
        if int(self.original_width * body_scale) == int(self.original_width * self._drawn_body_scale):
            return False
        self.load_images()
        self.update_squid_image()
        return True

    def grow(self):
        """Grow where it is: its middle and its lower edge stay in place,
        unless that would take it past the edge of the tank. It may grow while
        the game is paused, with no next move to bring it back. One that is
        past the edge already (venturing out) is not pulled in."""
        x, y, width, height = self.squid_x, self.squid_y, self.squid_width, self.squid_height
        if self.fit_to_age():
            rightmost = max(self.ui.window_width - 50, x + width) - self.squid_width
            self.squid_x = max(min(50, x), min(rightmost, x + (width - self.squid_width) / 2))
            self.squid_y = max(min(50, y), y + height - self.squid_height)
            self.squid_item.setPos(self.squid_x, self.squid_y)
            self.update_head_icon_positions()

    def show_startled_icon(self):
        """Show the startled icon above the squid's head"""
        if self.startled_icon is None:
            self.startled_icon = QtWidgets.QGraphicsPixmapItem(self.startled_image)
            self.startled_icon.setZValue(500)  # Below DIRTY text (z=1000) but above decorations
            self.ui.scene.addItem(self.startled_icon)
        self.update_startled_icon_position()

    def hide_startled_icon(self):
        """Remove the startled icon"""
        if self.startled_icon is not None:
            self.ui.scene.removeItem(self.startled_icon)
            self.startled_icon = None
            self.place_head_icon()          # whichever icon was waiting takes its place

    def show_neurogenesis_icon(self):
        """Show the neurogenesis (ng.png) icon above the squid's head"""
        if self.ng_icon is None:
            self.ng_icon = QtWidgets.QGraphicsPixmapItem(self.ng_image)
            self.ng_icon.setZValue(500)  # Below DIRTY text (z=1000) but above decorations
            self.ui.scene.addItem(self.ng_icon)
        self.update_neurogenesis_icon_position()

    def hide_neurogenesis_icon(self):
        """Remove the neurogenesis icon"""
        if self.ng_icon is not None:
            self.ui.scene.removeItem(self.ng_icon)
            self.ng_icon = None
            self.place_head_icon()          # whichever icon was waiting takes its place

    #: The gap between the top of the squid and the bottom of an icon above
    #: its head, in pixels of the tank as designed (drawn at the tank's scale).
    HEAD_ICON_GAP = 10

    def _head_icons(self):
        """Every icon that applies now, most important first: the one shown
        is the first. Neurogenesis always comes first - it is the rarest
        thing a player can see, and it is only there for a few seconds."""
        icons = [getattr(self, 'ng_icon', None), getattr(self, 'sick_icon_item', None),
                 getattr(self, 'startled_icon', None)]
        manager = getattr(self, 'mental_state_manager', None)
        for state in (getattr(manager, 'mental_states', None) or {}).values():
            icons.append(getattr(state, 'icon_item', None))
        seen, found = set(), []
        for icon in icons:
            if icon is not None and id(icon) not in seen:
                seen.add(id(icon))
                found.append(icon)
        return found

    def place_head_icon(self, icon=None):
        """Show ONE icon above the squid's head, just above it - and none
        while the squid itself is out of sight (away visiting another tank).

        Several things can be true of a squid at once (it has just grown a
        neuron and it is curious), and each has an icon. Only one is shown at
        a time: neurogenesis whenever it is there (it lasts a few seconds),
        otherwise the first that applies of sick, startled, then the other
        states (the order of _head_icons). The rest stay hidden until it is
        their turn.

        The icon's bottom edge sits a small gap above the squid, centred on
        it. Icons used to be pinned a fixed 100 pixels above it by their top
        edge - right for a full-size icon on the screen the game was designed
        on, and floating further above the squid the smaller the tank was
        drawn - one on top of another, and some were moved less often than
        the squid, so they trailed behind it.
        """
        from .display_scaling import DisplayScaling
        icons = self._head_icons()
        if icon is not None and all(icon is not other for other in icons):
            icons.append(icon)
        if not icons:
            return
        gap = DisplayScaling.points(self.HEAD_ICON_GAP)
        body = getattr(self, 'squid_item', None)
        in_tank = bool(body.isVisible()) if body is not None else True
        for index, each in enumerate(icons):
            pixmap = each.pixmap()
            each.setPos(int(round(self.squid_x + self.squid_width / 2.0 - pixmap.width() / 2.0)),
                        self.squid_y - gap - pixmap.height())
            each.setVisible(in_tank and index == 0)     # the first, and only it

    def set_in_tank(self, present):
        """Show or hide the squid's body - and with it everything drawn
        above its head. A squid that swam out left its icons hanging in the
        water where it had been."""
        body = getattr(self, 'squid_item', None)
        if body is not None:
            body.setVisible(bool(present))
        self.update_head_icon_positions()
        manager = getattr(self, 'mental_state_manager', None)
        if manager is not None:
            manager.update_positions()

    def update_neurogenesis_icon_position(self):
        """Position the neurogenesis icon above the squid"""
        self.place_head_icon(self.ng_icon)

    def update_startled_icon_position(self):
        """Position the startled icon above the squid"""
        self.place_head_icon(self.startled_icon)

    def update_head_icon_positions(self):
        """Re-pin every head-mounted icon to the squid's head.

        The sick, startled and neurogenesis icons are all separate scene items
        drawn at an offset from the squid rather than children of it, so each
        one has to be moved every time the squid moves. Only the sick icon was
        being moved, so the other two stayed floating wherever the squid
        happened to be standing when they appeared and never caught up.
        """
        # getattr guards: the icon attributes are set in __init__, but this runs
        # from move_squid, which tests and headless runs drive against a squid
        # built without the graphics attributes.
        self.place_head_icon()       # all of them, together (see there)

    def load_poop_images(self):
        from .display_scaling import DisplayScaling
        self.poop_images = [
            DisplayScaling.to_points(QtGui.QPixmap(os.path.join("images", "poop1.png"))),
            DisplayScaling.to_points(QtGui.QPixmap(os.path.join("images", "poop2.png")))
        ]
        self.poop_width = self.poop_images[0].width()
        self.poop_height = self.poop_images[0].height()

    def initialize_attributes(self):
        self.base_squid_speed = 90  # pixels per update at 1x speed
        self.base_vertical_speed = self.base_squid_speed // 2
        self.center_x = self.ui.window_width // 2
        self.center_y = self.ui.window_height // 2
        self.squid_x = self.center_x
        self.squid_y = self.center_y
        self.squid_direction = "left"
        self.current_frame = 0
        self.update_preferred_vertical_range()

        self.hunger = 25
        self.sleepiness = 30
        self.happiness = 100
        self.cleanliness = 100
        self.is_sleeping = False

        self.health = 100
        self.is_sick = False

    def update_preferred_vertical_range(self):
        self.preferred_vertical_range = (self.ui.window_height // 4, self.ui.window_height // 4 * 3)

    def handle_window_resize(self, event):
        self.ui.window_width = event.size().width()
        self.ui.window_height = event.size().height()
        self.center_x = self.ui.window_width // 2
        self.center_y = self.ui.window_height // 2
        self.update_preferred_vertical_range()
        self.squid_x = max(50, min(self.squid_x, self.ui.window_width - 50 - self.squid_width))
        self.squid_y = max(50, min(self.squid_y, self.ui.window_height - 120 - self.squid_height))
        self.squid_item.setPos(self.squid_x, self.squid_y)
        self.update_view_cone()
        self.update_head_icon_positions()

    def update_needs(self):
        # This method was moved to TamagotchiLogic 26/07/2024
        pass

    def make_decision(self):
        """Delegate to the decision engine for emergent behavior"""
        if not hasattr(self, '_decision_engine'):
            from .decision_engine import DecisionEngine
            self._decision_engine = DecisionEngine(self)
        
        return self._decision_engine.make_decision()
    
    def handle_squid_click(self, event):
        """Handle mouse click on the squid"""
        if self.is_sleeping:
            self.startle_awake()
        event.accept()

    def startle_awake(self):
        """Startle the squid awake with an anxiety spike"""
        if not self.is_sleeping:
            return

        # Wake up the squid
        self.is_sleeping = False
        if hasattr(self.tamagotchi_logic, 'track_startle'):
            self.tamagotchi_logic.track_startle()

        # self.sleepiness = 0  # Waking up this way doesn't remove all tiredness
        self.happiness = max(0, self.happiness - 25)  # Increased happiness decrease
        self.anxiety = min(100, self.anxiety + 60)    # Increased anxiety spike
        self.statistics_window.award(-100)

        # Visual feedback
        self.show_startled_icon()  # Show the startled icon
        self.tamagotchi_logic.show_message("Squid was rudely startled awake!")
        self.status = "startled"

        # Instead of immediately changing direction, set a transitional state
        self.startled_transition = True
        self.startled_transition_frames = 5  # Show startled animation for 5 frames

        if random.random() < 0.25:
            self.tamagotchi_logic.create_ink_cloud()          # spawns the cloud
            self.current_speed = self.base_speed * 2          # double speed
            self.status = "fleeing from ink cloud"

            # create the requested memory
            self.memory_manager.add_short_term_memory(
                'behaviour', 'ink_cloud', 'Ink Cloud!'
            )

            # return to normal speed after 5 s
            QtCore.QTimer.singleShot(5000, self.end_ink_flee)

        # Start timers
        self.anxiety_cooldown_timer = QtCore.QTimer()
        self.anxiety_cooldown_timer.timeout.connect(self.reduce_startle_anxiety)
        self.anxiety_cooldown_timer.start(5000)  # Reduce anxiety after 5 seconds

        # Hide startled icon after 2 seconds
        QtCore.QTimer.singleShot(2000, self.hide_startled_icon)

        # End transition after a short delay (about half a second)
        QtCore.QTimer.singleShot(500, self.end_startled_transition)

    def end_ink_flee(self):
        """Called 5 s after an ink-cloud flee starts."""
        self.current_speed = self.base_speed
        # fall back to a sensible status
        if self.anxiety > 60:
            self.status = "nervous"
        else:
            self.status = "roaming"

    def end_startled_transition(self):
        """End the startled transition and set a natural direction"""
        self.startled_transition = False
        # Choose a random direction that makes sense for waking up
        self.squid_direction = random.choice(["left", "right"])
        self.update_squid_image()

    def reduce_startle_anxiety(self):
        """Gradually reduce the startle anxiety"""
        self.anxiety = max(20, self.anxiety - 15)  # Reduce anxiety but don't go below a higher baseline

        if self.anxiety <= 35:  # When back to near-normal levels
            if hasattr(self, 'anxiety_cooldown_timer'):
                self.anxiety_cooldown_timer.stop()
            self.tamagotchi_logic.show_message("Squid has calmed down... mostly.")
    
    #: Seconds between departure requests while waiting at the side.
    EXIT_RETRY_SECONDS = 3.0

    def is_venturing(self) -> bool:
        """Is its own network taking it out of the tank? (src/venturing.py)"""
        return self.why_not_venturing() is None

    def why_not_venturing(self):
        from .venturing import why_not
        brain = getattr(getattr(getattr(self, 'tamagotchi_logic', None), 'brain_window', None),
                        'brain_widget', None)
        if brain is None:
            return 'it has no brain to decide with'
        lifecycle = getattr(self, 'lifecycle', None)
        return why_not(getattr(brain, 'state', {}) or {}, getattr(brain, 'weights', {}) or {},
                       fleeing=bool(getattr(self, 'is_fleeing', False)),
                       chasing_food=bool(getattr(self, 'pursuing_food', False)),
                       can_visit=bool(getattr(lifecycle, 'can_visit', True)))

    def _exit_identity(self):
        """Who is asking to come in, as the host checks it - with the
        encounter protocol this build speaks. A hard-coded protocol 1 had
        every host refuse the squid (protocol_mismatch), so none could leave."""
        from plugins.multiplayer.identity import SquidIdentity
        identity = SquidIdentity.from_squid(self)
        return identity.to_payload() if identity is not None else {}

    def check_boundary_exit(self):
        """
        Leave through the side the squid has reached - only while its own
        network is taking it out (is_venturing), and through the left or
        right side, never the surface or the sand.
        """
        try:
            # Check basic prerequisites
            if not hasattr(self, 'tamagotchi_logic') or not self.tamagotchi_logic:
                return False
            
            # A parent stays with its egg, and a dead squid goes nowhere.
            if not self.lifecycle.can_visit:
                return False

            if not self.is_venturing():
                return False
            if time.time() - getattr(self, '_last_exit_request', 0.0) < self.EXIT_RETRY_SECONDS:
                return False

            # Check plugin manager and multiplayer status
            pm = self.tamagotchi_logic.plugin_manager
            multiplayer_enabled = 'multiplayer' in pm.get_enabled_plugins()
            
            if not multiplayer_enabled:
                return False
            
            # Attempt to get network node with multiple fallback strategies
            network_node = None
            
            # Strategy 1: Direct attribute on tamagotchi_logic
            if hasattr(self.tamagotchi_logic, 'network_node'):
                network_node = self.tamagotchi_logic.network_node
            
            # Strategy 2: Find in multiplayer plugin
            if network_node is None:
                try:
                    multiplayer_plugin = pm.plugins.get('multiplayer', {}).get('instance')
                    if multiplayer_plugin and hasattr(multiplayer_plugin, 'network_node'):
                        network_node = multiplayer_plugin.network_node
                        # Attempt to set on tamagotchi_logic for future use
                        self.tamagotchi_logic.network_node = network_node
                except Exception as plugin_error:
                    print(f"Error finding network node in plugin: {plugin_error}")
            
            # If still no network node, abort
            if network_node is None or not network_node.is_connected:
                print("No active network node found for boundary exit")
                return False
            
            # Advanced boundary detection logic
            squid_right = self.squid_x + self.squid_width
            squid_bottom = self.squid_y + self.squid_height
            
            exit_direction = None
            
            if self.squid_x <= 0:
                exit_direction = 'left'
            elif squid_right >= self.ui.window_width:
                exit_direction = 'right'
            
            if exit_direction:
                print(f"Exit Direction Detected: {exit_direction}")
                
                # Prepare comprehensive exit data
                exit_data = {
                    'node_id': network_node.node_id,
                    'direction': exit_direction,
                    'position': {
                        'x': self.squid_x,
                        'y': self.squid_y
                    },
                    'color': self._get_squid_color(),
                    'squid_width': self.squid_width,
                    'squid_height': self.squid_height,
                    'window_width': self.ui.window_width,
                    'window_height': self.ui.window_height,
                    # Who is asking to come in. The host needs this to decide
                    # whether to admit the visitor at all, and to recognise it
                    # if it has been here before.
                    'identity': self._exit_identity(),
                }
                
                print("Exit Data Details:")
                for key, value in exit_data.items():
                    print(f"  {key}: {value}")
                
                # Addressed to the one aquarium it is visiting (the plugin
                # picks the one heard most recently), so only that host answers.
                plugin = (getattr(pm, 'plugins', {}) or {}).get('multiplayer', {}).get('instance')
                if hasattr(plugin, 'address_exit') and not plugin.address_exit(exit_data):
                    return False
                # Broadcast exit message
                try:
                    self._last_exit_request = time.time()
                    network_node.send_message(
                        'squid_exit', 
                        {'payload': exit_data}
                    )
                    print("Exit message successfully broadcast")
                    from .social_knowledge import think
                    think(self.tamagotchi_logic, "Another aquarium is nearby and I want to "
                          f"explore it: I am leaving through the {exit_direction} side.")
                    return True
                except Exception as broadcast_error:
                    print(f"Broadcast error: {broadcast_error}")
                    return False
            
            return False
        
        except Exception as e:
            print(f"Comprehensive boundary exit error: {e}")
            import traceback
            traceback.print_exc()
            return False
        
    def _get_squid_color(self):
        """Generate a persistent color for this squid"""
        if not hasattr(self, '_squid_color'):
            # Create stable color generation based on node_id
            import hashlib
            
            # Try multiple fallback methods for generating a unique source
            try:
                # First try network node
                if hasattr(self.tamagotchi_logic, 'network_node') and self.tamagotchi_logic.network_node:
                    node_id_source = self.tamagotchi_logic.network_node.node_id
                # Next try direct node_id attribute
                elif hasattr(self.tamagotchi_logic, 'node_id'):
                    node_id_source = self.tamagotchi_logic.node_id
                # Final fallback is current timestamp
                else:
                    node_id_source = str(time.time())
            except Exception:
                # Ultimate fallback
                node_id_source = str(time.time())
            
            # Generate color from hash
            hash_val = hashlib.md5(node_id_source.encode()).hexdigest()
            
            r = int(hash_val[:2], 16)
            g = int(hash_val[2:4], 16)
            b = int(hash_val[4:6], 16)
            
            # Ensure minimum brightness
            self._squid_color = (
                max(r, 100), 
                max(g, 100), 
                max(b, 100)
            )
        
        return self._squid_color
    
    def _notify_boundary_exit(self, direction):
        """
        Enhanced notification of boundary exit with comprehensive logging
        """
        print("\n===== BOUNDARY EXIT NOTIFICATION =====")
        
        try:
            # Get plugin manager
            pm = self.tamagotchi_logic.plugin_manager
            
            # Get multiplayer plugin
            if 'multiplayer' in pm.get_enabled_plugins():
                plugin_instance = pm.plugins['multiplayer'].get('instance')
                
                if plugin_instance and hasattr(plugin_instance, 'network_node'):
                    # Prepare exit data with precise details
                    exit_data = {
                        'node_id': plugin_instance.network_node.node_id if plugin_instance.network_node else 'unknown',
                        'direction': direction,
                        'position': {
                            'x': self.squid_x,
                            'y': self.squid_y
                        },
                        'color': plugin_instance.get_squid_color() if hasattr(plugin_instance, 'get_squid_color') else (150, 150, 255),
                        'squid_width': self.squid_width,
                        'squid_height': self.squid_height,
                        'window_width': self.ui.window_width,
                        'window_height': self.ui.window_height,
                        # See the other exit payload: the host cannot consent
                        # to, or recognise, a visitor it cannot identify.
                        'identity': self._exit_identity(),
                    }
                    
                    print("Exit Data:")
                    for key, value in exit_data.items():
                        print(f"  {key}: {value}")
                    
                    # Broadcast exit message
                    plugin_instance.network_node.send_message(
                        'squid_exit', 
                        {'payload': exit_data}
                    )
                    
                    print(f"[MULTIPLAYER] Squid exiting through {direction} boundary")
                    
                    # Gone from this tank - and its head icons with it.
                    self.set_in_tank(False)
                    
                    # CHANGE: Set flag to indicate squid is away
                    self.is_transitioning = True
                    
                    # CHANGE: Disable movement while away
                    self.can_move = False
                    
                    # CHANGE: Update status
                    self.status = "visiting another tank"
                    
                    # Optional: Show a message about the squid leaving
                    if hasattr(self.tamagotchi_logic, 'show_message'):
                        self.tamagotchi_logic.show_message(f"Your squid left through the {direction} boundary!")
                else:
                    print("[ERROR] No network node or plugin instance available")
            else:
                print("[ERROR] Multiplayer plugin not enabled")
        
        except Exception as e:
            print(f"[CRITICAL] Error in boundary exit notification:")
            import traceback
            traceback.print_exc()
        
        print("===== BOUNDARY EXIT NOTIFICATION END =====\n")
    
    
    def determine_startle_reason(self, current_state):
        """Determine why the squid is startled based on environment"""
        # Check for sudden environmental changes
        if self.tamagotchi_logic.environment_changed_recently():
            return "environment changed too quickly"
            
        # Check for novel objects
        if current_state.get('has_novelty_neurons', False):
            visible_objects = []
            if self.get_visible_food():
                visible_objects.append("new food")
            if self.is_near_decorations('poop'):
                visible_objects.append("poop")
            if self.is_near_decorations('plant'):
                visible_objects.append("plant")
            if visible_objects:
                return f"new object sighted ({'/'.join(visible_objects)})"
        
        # Check for emotional state
        if current_state['anxiety'] > 80 and current_state['happiness'] < 30:
            return "emotional overwhelm"
        
        # Check for sudden movement
        if abs(self.rock_velocity_x) > 5 or abs(self.rock_velocity_y) > 5:
            return "fast moving object detected"
            
        # Default reason if none specific found
        return "unknown cause"
    
    def is_near_decorations(self, category):
        """Check if decorations of specified category are nearby"""
        decorations = self.tamagotchi_logic.get_nearby_decorations(
            self.squid_x, self.squid_y)
        return any(getattr(d, 'category', None) == category 
                for d in decorations)

    def search_for_favorite_food(self):
        visible_food = self.get_visible_food()
        if visible_food:
            for food_x, food_y in visible_food:
                if self.is_favorite_food(self.tamagotchi_logic.get_food_item_at(food_x, food_y)):
                    self.move_towards(food_x, food_y)
                    return
            # If no favorite food is found, display a message and move randomly
            self.tamagotchi_logic.show_message("Stubborn squid does not like that type of food!")
            self.move_randomly()
        else:
            self.move_randomly()

    def get_favorite_food(self):
        # Implement logic to find the squid's favorite food
        for food_item in self.tamagotchi_logic.food_items:
            if self.is_favorite_food(food_item):
                return food_item.pos().x(), food_item.pos().y()
        return None

    def is_favorite_food(self, food_item):
        return food_item is not None and getattr(food_item, 'is_sushi', False)

    def load_state(self, state):
        self.hunger = state['hunger']
        self.sleepiness = state['sleepiness']
        self.happiness = state['happiness']
        self.cleanliness = state['cleanliness']
        self.health = state['health']
        self.is_sick = state['is_sick']
        self.squid_x = state['squid_x']
        self.squid_y = state['squid_y']
        self.satisfaction = state['satisfaction']
        self.anxiety = state['anxiety']
        self.curiosity = state['curiosity']
        self.personality = Personality(state['personality'])
        
        # Load the UUID if it exists in the saved state
        if 'uuid' in state:
            self.uuid = uuid.UUID(state['uuid'])  # Convert string back to UUID object
        else:
            # For backward compatibility with old saves
            self.uuid = uuid.uuid4()

        # Restore statistics if saved
        if 'statistics' in state and hasattr(self, 'statistics'):
            stats_data = state['statistics']
            for key, value in stats_data.items():
                if hasattr(self.statistics, key):
                    setattr(self.statistics, key, value)

        # Load the squid's name if it exists in the saved state
        self.name = state.get('name', 'Squid')
        if 'tint_color' in state and state['tint_color']:
            self.tint_color = QtGui.QColor(*state['tint_color'])
        else:
            self.tint_color = None
        # Whose egg it came from, and what it inherited (None: a fresh egg).
        lineage = state.get('lineage')
        self.lineage = lineage if isinstance(lineage, dict) else None
        if self.lineage:
            self.inherited_from = [str(p) for p in (self.lineage.get('parents') or [])][:2]

        self.squid_item.setPos(self.squid_x, self.squid_y)
        self.update_squid_image()

    def push_decoration(self, decoration, direction):
        """Push a decoration with proper animation handling"""
        try:
            push_distance = 80
            current_pos = decoration.pos()
            new_x = current_pos.x() + (push_distance * direction)

            scene_rect = self.ui.scene.sceneRect()
            new_x = max(scene_rect.left(), min(new_x, scene_rect.right() - decoration.boundingRect().width()))

            if self.push_animation and self.push_animation.state() == QtCore.QAbstractAnimation.Running:
                self.push_animation.stop()

            self.push_animation = QtCore.QVariantAnimation()
            self.push_animation.setDuration(300)
            self.push_animation.setStartValue(current_pos)
            self.push_animation.setEndValue(QtCore.QPointF(new_x, current_pos.y()))
            self.push_animation.setEasingCurve(QtCore.QEasingCurve.OutCubic)

            self.push_animation.valueChanged.connect(decoration.setPos)
            self.push_animation.finished.connect(lambda: self._on_push_complete(decoration))
            self.push_animation.start()

        except Exception as e:
            print(f"Tried to push decoration but failed: {e}")
            decoration.setPos(new_x, current_pos.y())
            self._on_push_complete(decoration)

    def _on_push_complete(self, decoration):
        """Called when the push animation finishes."""
        self.happiness = min(100, self.happiness + 5)
        self.curiosity = min(100, self.curiosity + 10)
        self.anxiety = max(0, self.anxiety - 6)

        # --- Plant-specific tracking & reward ---
        if hasattr(decoration, 'category') and decoration.category == 'plant':
            # Count this interaction
            self.memory_manager.add_short_term_memory(
                'interaction', 'plant_contact',
                {'plant_key': decoration.filename, 'effect': 'calming'},
                importance=2.0
            )
            # Tell the logic layer to track it
            if hasattr(self.tamagotchi_logic, 'track_plant_interaction'):
                self.tamagotchi_logic.track_plant_interaction()

            # Mark as favourite after 3 touches
            key = decoration.filename
            self.memory_manager.plant_interaction_count[key] = self.memory_manager.plant_interaction_count.get(key, 0) + 1
            if self.memory_manager.plant_interaction_count[key] >= 3:
                self.memory_manager.add_long_term_memory('favourite_plant', key, {
                    'reason': 'Repeated calming contact',
                    'anxiety_reduction': True
                })

        # --- Reward for RL ---
        if hasattr(self.tamagotchi_logic, 'recent_positive_outcome'):
            self.tamagotchi_logic.recent_positive_outcome = True

        self.status = "pushing decoration"
        self.tamagotchi_logic.show_message("Squid pushed a decoration")

        # Clean up animation reference
        self.push_animation = None

    def record_startle_reason(self, reason):
        """Record why the squid was startled for memory and display"""
        self.memory_manager.add_short_term_memory('mental_state', 'startled', 
            f"Startled because: {reason}")
        self.tamagotchi_logic.show_message(f"Squid startled! ({reason})")

    def handle_rock_interaction(self, target_rock=None):
        """Unified rock interaction handler delegates to RockInteractionManager"""
        if not hasattr(self.tamagotchi_logic, 'rock_interaction'):
            return False
            
        return self.tamagotchi_logic.rock_interaction.start_rock_test(target_rock)

    def move_erratically(self):
        """Dart about for one tick."""
        self.squid_direction = random.choice(["left", "right", "up", "down"])
        self.current_speed = self.base_speed * 1.5
        self.move_squid()
        self.current_speed = self.base_speed

    def move_slowly(self):
        """Drift for one tick.

        This used to do `base_squid_speed = base_squid_speed // 2` with no
        restore, so the squid's baseline was permanently halved on every call:
        90 -> 45 -> 22 -> 11 -> 5 -> 2 -> 1 -> 0. Seven "lounging" decisions
        left it with a base speed of zero and it could never move again for
        the rest of the session. Speed is now a transient multiplier, which is
        what current_speed is for.
        """
        previous = self.current_speed
        self.current_speed = max(1.0, self.base_speed * 0.4)
        try:
            self.move_squid()
        finally:
            self.current_speed = previous

    def explore_environment(self):
        if random.random() < 0.3:
            self.change_direction()
        self.move_squid()

    def search_for_food(self):
        visible_food = self.get_visible_food()
        if visible_food:
            # Only set pursuing_food to True if food is actually visible
            self.pursuing_food = True
            closest_food = min(visible_food, key=lambda f: self.distance_to(f[0], f[1]))
            self.status = "moving to food"
            self.move_towards(closest_food[0], closest_food[1])
        else:
            # Reset pursuing_food when no food is visible
            self.pursuing_food = False
            self.status = "searching for food"
            self.move_randomly()

    def get_visible_objects(self, object_list):
        """
        Finds objects from a given list that are within the squid's vision cone.
        This is a generic helper method.
        """
        visible_objects = []
        for item in object_list:
            # FIX: Use the center of the item instead of the top-left position.
            # This ensures detection works if the cone touches the object body
            # but misses the specific (0,0) origin point.
            if hasattr(item, 'sceneBoundingRect'):
                center = item.sceneBoundingRect().center()
                check_x, check_y = center.x(), center.y()
            else:
                # Fallback for items not fully initialized in scene
                check_x, check_y = item.pos().x(), item.pos().y()

            if self.is_in_vision_cone(check_x, check_y):
                visible_objects.append(item)
        return visible_objects

    def get_visible_food(self):
        """
        Returns the positions of visible food items.
        Includes a circuit breaker to prevent 'ghost' food detection.
        """
        # 1. Circuit Breaker: If the logic system says there is no food, 
        # we absolutely cannot see any, regardless of what the vision cache says.
        # This fixes the "stuck at top" bug where the worker thread returns old data.
        if self.tamagotchi_logic and not self.tamagotchi_logic.food_items:
            return []

        # 2. Force sync check if recently ate (handling worker latency)
        # This ensures we don't act on stale worker data immediately after eating
        if time.time() < getattr(self, '_force_sync_vision_until', 0):
            return self._get_visible_food_sync()

        # 3. If scene is dirty (items recently added/removed), the cache is invalid.
        # Fall back to synchronous check which uses the authoritative list.
        if getattr(self, '_scene_objects_dirty', False):
            return self._get_visible_food_sync()

        # 4. Use cached result if available and valid
        if hasattr(self, '_cached_visible_food') and self._cached_visible_food is not None:
            return self._cached_visible_food
        
        # 5. Fallback to synchronous calculation
        return self._get_visible_food_sync()

    def _get_visible_food_sync(self):
        """Synchronous fallback for get_visible_food"""
        if self.tamagotchi_logic is None:
            return []
        
        all_visible_food_items = self.get_visible_objects(self.tamagotchi_logic.food_items)
        
        if not all_visible_food_items:
            return []
        
        # Sort visible food to prioritize sushi
        sushi_items = [item for item in all_visible_food_items if getattr(item, 'is_sushi', False)]
        other_food_items = [item for item in all_visible_food_items if not getattr(item, 'is_sushi', False)]
        
        sorted_positions = [(food.pos().x(), food.pos().y()) for food in sushi_items]
        sorted_positions.extend([(food.pos().x(), food.pos().y()) for food in other_food_items])
        
        return sorted_positions

    def can_see_food(self) -> bool:
        """
        Quick check if food is visible.
        Uses cached result from vision worker.
        """
        if hasattr(self, '_cached_can_see_food'):
            return self._cached_can_see_food
        return len(self.get_visible_food()) > 0

    def is_mature(self) -> bool:
        """Grown up: old enough, and having learned from its own life.

        The one thing a squid has to be before it can breed. Judged by
        src/life_journey.is_mature on what is true of this squid now - its
        age, the consequences it has worked out, the actions it has learned.
        """
        from .life_journey import gather_facts, is_mature
        return is_mature(gather_facts(getattr(self, 'tamagotchi_logic', None),
                                      squid=self))

    def can_see_plant(self) -> bool:
        """Is a plant in the view cone right now? (Cached from the vision worker.)

        The squid has no other way of knowing about a plant. There is no
        distance reading: a plant behind it does not exist as far as its
        brain is concerned until it turns round.
        """
        if getattr(self, '_cached_vision', None) is not None:
            return bool(self._cached_can_see_plant)
        return self.nearest_visible_plant() is not None

    def nearest_visible_plant(self):
        """The nearest plant IN THE VIEW CONE, as a scene item, or None.

        What the squid swims to when it wants shelter. It used to be handed
        the nearest plant in the tank wherever that was, which made "go to the
        plant" something the game did for it rather than something it could
        only do about a plant it had actually seen.
        """
        scene = getattr(getattr(self, 'ui', None), 'scene', None)
        if scene is None:
            return None
        best, best_distance = None, float('inf')
        for item in scene.items():
            if getattr(item, 'category', None) != 'plant':
                continue
            centre = item.sceneBoundingRect().center()
            if not self.is_in_vision_cone(centre.x(), centre.y()):
                continue
            distance = self.distance_to(centre.x(), centre.y())
            if distance < best_distance:
                best, best_distance = item, distance
        return best
    
    def get_visible_plants(self):
        """
        Finds plant decorations that are within the squid's vision cone.
        Uses cached result from vision worker when available.
        """
        if hasattr(self, '_cached_vision') and self._cached_vision:
            return self._cached_vision.visible_plants
        
        # Fallback to synchronous calculation
        if self.tamagotchi_logic is None:
            return []
        
        all_plants = []
        for item in self.tamagotchi_logic.user_interface.scene.items():
            if hasattr(item, 'category') and item.category == 'plant':
                all_plants.append(item)
        
        return self.get_visible_objects(all_plants)

    def is_in_vision_cone(self, x, y):
        """
        Check if a point (x,y) is inside the squid's vision cone
        
        Args:
            x (float): X coordinate to check
            y (float): Y coordinate to check
            
        Returns:
            bool: True if the point is in vision cone, False otherwise
        """
        # Get squid center position
        squid_center_x = self.squid_x + self.squid_width // 2
        squid_center_y = self.squid_y + self.squid_height // 2
        
        # Calculate vector to target
        dx = x - squid_center_x
        dy = y - squid_center_y
        
        # Calculate distance
        distance = math.sqrt(dx**2 + dy**2)
        
        # Define vision cone length
        cone_length = max(self.ui.window_width, self.ui.window_height)
        
        # If target is beyond detection range, return false
        if distance > cone_length:
            return False
        
        # Calculate angle to target point
        angle_to_target = math.atan2(dy, dx)
        
        # Get current view angle (use current_view_angle if available, otherwise derive from direction)
        if hasattr(self, 'current_view_angle'):
            current_angle = self.current_view_angle
        else:
            direction_map = {
                'right': 0,
                'up': math.pi * 1.5,
                'left': math.pi,
                'down': math.pi * 0.5
            }
            current_angle = direction_map.get(self.squid_direction, 0)
        
        # Get cone angle (half of the total view cone angle)
        if hasattr(self, 'view_cone_angle'):
            cone_angle = self.view_cone_angle / 2
        else:
            cone_angle = math.pi / 5  # Default 36-degree half-angle
        
        # Calculate angle difference (accounting for wrap-around)
        angle_diff = abs(angle_to_target - current_angle)
        while angle_diff > math.pi:
            angle_diff = 2 * math.pi - angle_diff
        
        # Check if the target is within the cone angle
        return angle_diff <= cone_angle
    
    def change_view_cone_direction(self):
        if self._look_at_noticed():
            return
        self.current_view_angle = random.uniform(0, 2 * math.pi)

    #: How long something that has just appeared holds the squid's gaze.
    NOTICE_SECONDS = 4.0
    _noticed = None          # the scene item holding the gaze, if any
    _noticed_until = 0.0

    def notice(self, item, seconds=NOTICE_SECONDS):
        """Something has just appeared: swing the view cone onto it, and hold it there.

        The orienting response - a visitor arriving in the tank is the
        multiplayer case. The cone follows the item for ``seconds``; then
        scanning resumes. Whether the squid then sees it is still vision's
        call (vision_worker), from where the cone points. Asleep, it notices
        nothing. Returns whether it looked.
        """
        if getattr(self, 'is_sleeping', False) or item is None:
            return False
        self._noticed = item
        self._noticed_until = time.time() + seconds
        return self._look_at_noticed()

    def _look_at_noticed(self):
        """Point the view cone at what holds the gaze, where it is now.

        False once the hold is over or the thing has gone from the tank.
        """
        item = self._noticed
        if item is None:
            return False
        try:
            gone = (time.time() >= self._noticed_until or item.scene() is None
                    or not item.isVisible())
            centre = item.sceneBoundingRect().center()
        except RuntimeError:  # its Qt object has been deleted
            gone = True
        if gone:
            self._noticed = None
            return False
        self.current_view_angle = math.atan2(
            centre.y() - (self.squid_y + self.squid_height / 2),
            centre.x() - (self.squid_x + self.squid_width / 2))
        self.update_view_cone()
        return True

    def retire(self):
        """Stop everything this squid runs on its own, before it is replaced.

        A squid owns several timers and a vision thread. When a new squid
        takes over the tank, the old one's timers would otherwise keep firing
        against a body that is no longer in the scene.
        """
        for name in ('rock_interaction_timer', 'rock_animation_timer',
                     'view_cone_timer', 'anxiety_cooldown_timer', 'poop_timer'):
            timer = getattr(self, name, None)
            if timer is not None:
                try:
                    timer.stop()
                except RuntimeError:
                    pass
        self.cleanup_vision_worker()

    def cleanup_vision_worker(self):
        """Clean up vision worker - call before squid destruction"""
        if hasattr(self, '_vision_update_timer') and self._vision_update_timer:
            self._vision_update_timer.stop()
        
        if hasattr(self, '_vision_worker') and self._vision_worker:
            self._vision_worker.stop()
            self._vision_worker.wait(1000)
            self._vision_worker = None

    # =========================================================================
    # NEURAL DRIVE - the brain's control channel into movement
    #
    # Three tiers arbitrate for the squid's heading each tick:
    #
    #   1. DRIVE_URGE     set by neuron output bindings. An irresistible
    #                     biological urge: it overrides everything, including
    #                     the squid's own reflexes.
    #   2. innate reflex  food in the view cone. Hard-wired, always available,
    #                     and it interrupts deliberation - the squid does not
    #                     need a brain to notice food.
    #   3. DRIVE_DECISION set by DecisionEngine. Ordinary deliberate behaviour,
    #                     and what drives the squid most of the time.
    #
    # ...then random wandering if nothing above applies.
    # =========================================================================
    DRIVE_URGE = 'urge'
    DRIVE_DECISION = 'decision'
    _DRIVE_RANK = {DRIVE_DECISION: 1, DRIVE_URGE: 2}

    def speed_multiplier(self) -> float:
        """current_speed expressed as a factor of base_speed, sanity-bounded.

        A squid with no speed override moves at 1.0x, so the attributes are
        read defensively rather than assumed to exist.
        """
        base = getattr(self, 'base_speed', None)
        current = getattr(self, 'current_speed', None)
        if base is None or current is None:
            return 1.0
        try:
            base = float(base)
            if base == 0:
                return 1.0
            return max(0.25, min(3.0, float(current) / base))
        except (TypeError, ValueError):
            return 1.0

    def set_neural_drive(self, action: str, duration: float = 3.0, target=None,
                         priority: str = None):
        """Give the squid a short-lived movement intent.

        priority is DRIVE_URGE (output bindings) or DRIVE_DECISION
        (DecisionEngine). A decision can never displace an urge that is still
        running - that is what makes an urge irresistible. Drives expire on
        their own so a one-shot firing produces a burst of behaviour rather
        than a state the squid can never leave.

        Returns the active drive, which is the existing one if this call was
        outranked.
        """
        priority = priority or self.DRIVE_DECISION
        current = self.get_neural_drive()
        if current is not None:
            here = self._DRIVE_RANK.get(priority, 1)
            there = self._DRIVE_RANK.get(current.get('priority'), 1)
            if here < there:
                return current  # outranked by an urge still in force

        self.neural_drive = {
            'action': action,
            'expires': time.time() + max(0.1, float(duration)),
            'target': target,
            'priority': priority,
        }
        return self.neural_drive

    def has_urge(self) -> bool:
        """True while an output binding's urge is overriding everything else."""
        drive = self.get_neural_drive()
        return bool(drive) and drive.get('priority') == self.DRIVE_URGE

    def flee_from_center(self):
        """Bolt away from the middle of the tank.

        DecisionEngine calls this; it was never defined, so the whole fleeing
        branch raised AttributeError the moment anything selected it.
        """
        cx = self.ui.window_width / 2.0
        cy = self.ui.window_height / 2.0
        sx = self.squid_x + self.squid_width / 2.0
        sy = self.squid_y + self.squid_height / 2.0
        away = (sx + (sx - cx) * 4.0, sy + (sy - cy) * 4.0)

        self.is_fleeing = True
        self.current_speed = self.base_speed * 2
        return self.set_neural_drive('flee', duration=4.0, target=away,
                                     priority=self.DRIVE_DECISION)

    def throw_poop(self, direction="right"):
        """Delegate to PoopInteractionManager, mirroring throw_rock.

        DecisionEngine calls s.throw_poop(); the method lives on the manager,
        not on Squid, so that branch raised AttributeError too.
        """
        manager = getattr(self.tamagotchi_logic, 'poop_interaction', None)
        if manager is None or not hasattr(manager, 'throw_poop'):
            return False
        return manager.throw_poop(direction)

    def get_neural_drive(self):
        """The active drive, or None once it has expired."""
        drive = getattr(self, 'neural_drive', None)
        if not drive:
            return None
        if time.time() >= drive.get('expires', 0):
            self.neural_drive = None
            return None
        return drive

    def clear_neural_drive(self):
        self.neural_drive = None

    def _steer_by_neural_drive(self, drive) -> bool:
        """Point the squid according to `drive`.

        Returns True when the drive has taken control of this tick's heading,
        in which case move_squid skips its own food/random selection. The
        existing position, boundary and animation code then runs unchanged.
        """
        action = drive.get('action')
        target = drive.get('target')

        if action == 'wander':
            if self.is_venturing():
                # Exploring, drawn by another aquarium: out of the nearest side.
                from .venturing import way_out
                _side, (tx, ty) = way_out(self.squid_x, self.squid_y, self.squid_width,
                                          self.squid_height, self.ui.window_width)
                self.status = "venturing out"
                self.squid_direction = ("right" if tx > self.squid_x + self.squid_width / 2.0
                                        else "left")
                return True
            self.move_randomly()
            return True

        if action == 'flee':
            self.is_fleeing = True
            self.current_speed = self.base_speed * 2
            if random.random() < 0.35:
                self.change_direction()
            return True

        target_point = self._resolve_drive_target(action, target)
        if target_point is None:
            return False

        tx, ty = target_point
        cx = self.squid_x + self.squid_width / 2.0
        cy = self.squid_y + self.squid_height / 2.0
        dx, dy = tx - cx, ty - cy

        if abs(dx) < 5 and abs(dy) < 5:
            return True  # arrived; hold position this tick

        if abs(dx) >= abs(dy):
            self.squid_direction = "right" if dx > 0 else "left"
        else:
            self.squid_direction = "down" if dy > 0 else "up"
        return True

    def _resolve_drive_target(self, action, target):
        """Turn a drive target into an (x, y) scene point, or None."""
        if target is not None:
            try:
                if hasattr(target, 'sceneBoundingRect'):
                    c = target.sceneBoundingRect().center()
                    return (c.x(), c.y())
                if isinstance(target, QtCore.QPointF):
                    return (target.x(), target.y())
                if isinstance(target, (tuple, list)) and len(target) >= 2:
                    return (float(target[0]), float(target[1]))
            except Exception:
                return None

        if action == 'seek_food':
            visible = self.get_visible_food()
            if visible:
                closest = min(visible, key=lambda f: self.distance_to(f[0], f[1]))
                self.pursuing_food = True
                return (closest[0], closest[1])
        return None

    def move_squid(self):
        """
        Move the squid with comprehensive debug logging and multiplayer boundary check
        """
        # Check if movement is allowed
        if not getattr(self, 'can_move', True):
            return
        
        # Check if multiplayer is available and enabled
        if hasattr(self.tamagotchi_logic, 'plugin_manager'):
            pm = self.tamagotchi_logic.plugin_manager
            multiplayer_enabled = 'multiplayer' in pm.get_enabled_plugins()
        else:
            multiplayer_enabled = False
        
        if self.animation_speed == 0:
            #print("Animation speed is 0, no movement")
            return

        if self.is_sleeping:
            #print("Squid is sleeping, limited movement")
            previous_x, previous_y = self.squid_x, self.squid_y
            if self.squid_y < self.ui.window_height - 120 - self.squid_height:
                self.squid_y += self.base_vertical_speed * self.animation_speed
                self.squid_item.setPos(self.squid_x, self.squid_y)
            self._track_position_delta(previous_x, previous_y)
            self.current_frame = (self.current_frame + 1) % 2
            self.update_squid_image()
            return
        

        current_time = QtCore.QTime.currentTime().msecsSinceStartOfDay()

        # ---- Heading arbitration: urge > innate food reflex > decision ----
        drive = self.get_neural_drive()
        steered = False

        # 1. An urge from an output binding is irresistible.
        if drive is not None and drive.get('priority') == self.DRIVE_URGE:
            steered = self._steer_by_neural_drive(drive)

        visible_food = None if steered else self.get_visible_food()

        if visible_food:
            # 2. Innate reflex: the squid sees food in its view cone and goes
            #    for it. Hard-wired - it needs no brain and it interrupts
            #    whatever the DecisionEngine was deliberating about.
            closest_food = min(visible_food, key=lambda f: self.distance_to(f[0], f[1]))
            self.pursuing_food = True
            self.target_food = closest_food
            self.move_towards(closest_food[0], closest_food[1])
        elif steered:
            pass  # the urge already chose a heading this tick
        elif drive is not None and self._steer_by_neural_drive(drive):
            pass  # 3. deliberate behaviour from the DecisionEngine
        elif self.pursuing_food:
            self.pursuing_food = False
            self.target_food = None
            self.move_randomly()
        else:
            if current_time - self.last_view_cone_change > self.view_cone_change_interval:
                self.change_view_cone_direction()
                self.last_view_cone_change = current_time
            self.move_randomly()

        # Store previous position for distance calculation
        prev_x, prev_y = self.squid_x, self.squid_y

        # Calculate new position
        squid_x_new = self.squid_x
        squid_y_new = self.squid_y

        # current_speed used to be written in five places and read in none;
        # movement always used base_squid_speed, so "flee at double speed" and
        # the startle speed boost were both invisible. It is now a real factor.
        h_speed = self.base_squid_speed * self.speed_multiplier() * self.animation_speed
        v_speed = self.base_vertical_speed * self.speed_multiplier() * self.animation_speed

        if visible_food:
            # No further than the food. A full stroke at 2x speed is longer
            # than the squid, which could swim past its meal and back for good.
            h_speed = min(h_speed, abs(closest_food[0] - (self.squid_x + self.squid_width // 2)))
            v_speed = min(v_speed, abs(closest_food[1] - (self.squid_y + self.squid_height // 2)))

        if self.squid_direction == "left":
            squid_x_new -= h_speed
        elif self.squid_direction == "right":
            squid_x_new += h_speed
        elif self.squid_direction == "up":
            squid_y_new -= v_speed
        elif self.squid_direction == "down":
            squid_y_new += v_speed

        # The tank's edges stop the squid - unless, with multiplayer on, its own
        # network is taking it out (src/venturing.py): then it may reach the
        # side it is heading for, and leaves there (check_boundary_exit).
        venturing = multiplayer_enabled and self.is_venturing()
        if venturing:
            squid_x_new = max(0, min(self.ui.window_width - self.squid_width, squid_x_new))
            squid_y_new = max(50, min(self.ui.window_height - 120 - self.squid_height, squid_y_new))
        else:
            if squid_x_new < 50:
                squid_x_new = 50
                self.change_direction()
            elif squid_x_new > self.ui.window_width - 50 - self.squid_width:
                squid_x_new = self.ui.window_width - 50 - self.squid_width
                self.change_direction()

            if squid_y_new < 50:
                squid_y_new = 50
                self.change_direction()
            elif squid_y_new > self.ui.window_height - 120 - self.squid_height:
                squid_y_new = self.ui.window_height - 120 - self.squid_height
                self.change_direction()

        # Update squid position
        self.squid_x = squid_x_new
        self.squid_y = squid_y_new

        self._track_position_delta(prev_x, prev_y)

        # Update animation frame and image
        if self.squid_direction in ["left", "right", "up", "down"]:
            self.current_frame = (self.current_frame + 1) % 2
            self.squid_item.setPixmap(self.current_image())

        # Set new position and update related elements
        self.squid_item.setPos(self.squid_x, self.squid_y)
        self.update_view_cone()
        self.update_head_icon_positions()

        # Leaving, if it is venturing out and has reached the side.
        if venturing:
            self.check_boundary_exit()

    def move_towards(self, x, y):
        dx = x - (self.squid_x + self.squid_width // 2)
        dy = y - (self.squid_y + self.squid_height // 2)

        if abs(dx) > abs(dy):
            self.squid_direction = "right" if dx > 0 else "left"
        else:
            self.squid_direction = "down" if dy > 0 else "up"

    def _track_position_delta(self, previous_x, previous_y):
        """Record the actual distance moved at a coordinate update boundary."""
        distance = math.hypot(
            self.squid_x - previous_x,
            self.squid_y - previous_y,
        )
        track_distance = getattr(
            getattr(self, 'tamagotchi_logic', None),
            'track_distance',
            None,
        )
        if distance > 0 and track_distance:
            track_distance(distance)
        return distance

    def move_towards_position(self, target_pos):
        dx = target_pos.x() - (self.squid_x + self.squid_width // 2)
        dy = target_pos.y() - (self.squid_y + self.squid_height // 2)

        if abs(dx) > abs(dy):
            self.squid_direction = "right" if dx > 0 else "left"
        else:
            self.squid_direction = "down" if dy > 0 else "up"

        self.move_squid()

    def eat(self, food_item):
        """Eat a food item. Returns True if it was eaten.

        A squid that has reproduced does not eat. The food stays where it is
        and the squid's own hunger keeps rising by the ordinary rule - the
        refusal is a fact about its body, not a decision taken for its brain,
        which may well go on wanting the food.
        """
        if not self.lifecycle.can_eat:
            return False

        # FIX: Force synchronous vision for a short time to prevent "ghost" food
        # This prevents the vision worker from reporting the just-eaten food as visible
        # before it has processed the scene update.
        self._force_sync_vision_until = time.time() + 0.5

        effects = {}

        # Basic effects for all food types
        effects['hunger'] = max(-20, -self.hunger)
        effects['happiness'] = min(10, 100 - self.happiness)

        # Determine food type and effects
        is_sushi = getattr(food_item, 'is_sushi', False)
        food_name = "sushi" if is_sushi else "cheese"
        
        # Satisfaction boost (stronger for sushi)
        effects['satisfaction'] = min(15 if is_sushi else 10, 100 - self.satisfaction)

        # Personality-based reward points
        reward_points = 2  # Default for all food
        if is_sushi and self.personality in [Personality.GREEDY, Personality.STUBBORN]:
            reward_points = 3  # Extra reward for favorite food
            effects['satisfaction'] = min(20, 100 - self.satisfaction)  # Even bigger boost

        # Trigger hook if tamagotchi_logic exists
        if hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
            if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                self.tamagotchi_logic.plugin_manager.trigger_hook(
                    "on_feed", 
                    squid=self,
                    food_item=food_item,
                    food_type=food_name,
                    effects=effects
                )
        
        # Set eating state BEFORE applying effects
        self.is_eating = True
        self.status = f"eating {food_name}"  # Use lowercase for consistency
        self.statistics_window.award(75)
        
        # Apply all stat changes
        for attr, change in effects.items():
            setattr(self, attr, getattr(self, attr) + change)

        # Start a timer to reset the status after 1 second
        QTimer.singleShot(1000, self.finish_eating)

        # Innate reflex: eating is an unconditioned positive. The squid does
        # not have to accumulate statistics to discover that food helps - a
        # real animal is born knowing. Personality colours how hard it lands,
        # and the change is recorded in the ledger like any other.
        reflex = getattr(self, 'hebbian_learning', None)
        if reflex is not None:
            try:
                reflex.learn_from_eating()
            except Exception as e:
                print(f"[Reflex] learn_from_eating failed: {type(e).__name__}: {e}")

        # Memory system
        formatted_effects = ', '.join(f"{attr.capitalize()} {'+' if val >= 0 else ''}{val:.2f}" 
                            for attr, val in effects.items())
        self.memory_manager.add_short_term_memory('food', food_name, 
            f"Ate {food_name}: {formatted_effects}")

        # Neurogenesis tracking
        if hasattr(self.tamagotchi_logic, 'neurogenesis_triggers'):
            triggers = self.tamagotchi_logic.neurogenesis_triggers
            current = triggers['positive_outcomes']
            triggers['positive_outcomes'] = min(current + reward_points, 5)

            # Food writes this trigger outside track_neurogenesis_triggers().
            # Preserve its live maximum before the same simulation tick can
            # decay the value.
            statistics = getattr(self, 'statistics', None)
            if statistics:
                statistics.observe_neurogenesis_peaks(
                    statistics.peak_novelty,
                    statistics.peak_stress,
                    triggers['positive_outcomes'],
                )

        # Visual/behavioral effects
        self.tamagotchi_logic.remove_food(food_item)

        # --- FIX Clear vision cache immediately ---
        # This prevents the squid from "seeing" the ghost of the food it just ate
        # and getting stuck in 'pursuing_food' mode at the top of the screen.
        self._cached_visible_food = []
        self._cached_can_see_food = False
        # --- FIX END ---

        self.show_eating_effect()
        self.start_poop_timer()
        self.pursuing_food = False
        self.target_food = None

        # Add tracking (added in 2.4.4)
        if hasattr(self.tamagotchi_logic, 'track_food_consumed'):
            self.tamagotchi_logic.track_food_consumed(food_item)

        # Personality reactions (with enhanced messages)
        if self.personality == Personality.GREEDY:
            self.eat_greedily(food_item)
            if is_sushi:
                self.tamagotchi_logic.show_message("Greedy squid devours sushi voraciously!")
        elif self.personality == Personality.STUBBORN:
            if not is_sushi:
                self.react_stubborn_eating()
            else:
                self.tamagotchi_logic.show_message("Stubborn squid happily accepts sushi")
        return True

    def eat_greedily(self, food_item):
        # Update status to show greedy eating (lowercase for consistency)
        self.status = "eating greedily"
        food_type = "sushi" if getattr(food_item, 'is_sushi', False) else "cheese"

        # Reduce hunger more than usual
        self.hunger = max(0, self.hunger - 25)

        # Increase happiness more
        self.happiness = min(100, self.happiness + 15)

        # Increase satisfaction significantly
        self.satisfaction = min(100, self.satisfaction + 20)

        # Slightly increase anxiety (from overeating)
        self.anxiety = min(100, self.anxiety + 5)

        # Note: Food is already removed in eat() method, don't remove again
        # self.tamagotchi_logic.remove_food(food_item)  # REMOVED - already done
        #print(f"The greedy squid enthusiastically ate the {food_type}")
        
        # These are already called in eat() method, but safe to call again
        self.show_eating_effect()
        # Poop timer already started in eat(), don't restart
        # self.start_poop_timer()  # Already called
        
        # These should already be set in eat(), but ensure they're cleared
        self.pursuing_food = False
        self.target_food = None

        # Occasionally show a message
        if random.random() < 0.2:  # 20% chance to show a message
            self.tamagotchi_logic.show_message("Nom nom! Greedy squid devours the food!")

        # Check if there's more food nearby
        if self.check_for_more_food():
            if random.random() < 0.1:  # 10% chance to show this message
                self.tamagotchi_logic.show_message("Greedy squid looks around for more food...")
        else:
            if random.random() < 0.1:  # 10% chance to show this message
                self.tamagotchi_logic.show_message("Greedy squid is satisfied... for now.")

    def react_stubborn_eating(self):
        if self.hunger > 80:  # Extremely hungry
            self.happiness = max(0, self.happiness - 5)
            self.tamagotchi_logic.show_message("Stubborn squid reluctantly eats non-sushi food.")
        else:
            self.tamagotchi_logic.show_message("Stubborn squid ignores non-sushi food.")

    def check_for_more_food(self):
        for food_item in self.tamagotchi_logic.food_items:
            if self.is_food_nearby(food_item):
                return True
        return False

    def is_food_nearby(self, food_item):
        food_x, food_y = food_item.pos().x(), food_item.pos().y()
        squid_center_x = self.squid_x + self.squid_width // 2
        squid_center_y = self.squid_y + self.squid_height // 2
        distance = math.sqrt((squid_center_x - food_x)**2 + (squid_center_y - food_y)**2)
        return distance < 100  # Adjust the distance threshold as needed
    
    def process_squid_detection(self, peer_id, is_visible=True):
        """Another squid has come into view, or gone out of it.

        What this NO LONGER does is reach into the squid's drives and add 15
        curiosity and 10 anxiety. That was a rule outside the network deciding
        how meeting a squid feels, which is exactly the shape of thing the
        decision engine stopped doing in v5: it made the reaction the same for
        every squid and put it somewhere no experience could ever change it.

        What happens instead is that the arrival is reported to the senses.
        Novelty goes through external_stimulus, which is the channel every
        other new thing in the tank already uses, and a genuinely startling
        arrival fires the startle reflex - a pathway with synapses on it, which
        personality already tilts and learning can still move. Whether the
        squid is curious or frightened is then something its own network works
        out, and two squid can answer differently.

        Args:
            peer_id (str): persistent identity of the detected squid
            is_visible (bool): Whether the squid is currently visible
        """
        # Only react if the squid is not sleeping
        if self.is_sleeping:
            return

        peer_id = str(peer_id)
        if not hasattr(self, '_seen_squids'):
            self._seen_squids = set()

        if is_visible:
            first_sight = peer_id not in self._seen_squids
            if not first_sight:
                return
            self._seen_squids.add(peer_id)

            # A squid appearing is a new object in the world. Reported through
            # the sense that already means that, rather than as a stat edit.
            logic = getattr(self, 'tamagotchi_logic', None)
            hooks = getattr(logic, 'brain_hooks', None)
            if hooks is not None and hasattr(hooks, 'on_object_spawned'):
                hooks.on_object_spawned('squid')

            # Show that it has noticed. Purely a display, and separate from
            # the real curious state - see show_noticed_squid_icon.
            self.show_noticed_squid_icon()

            # A reflex, not a rule: is_startled drives act_flee through an
            # ordinary synapse that INNATE_PERSONALITY_BIAS has already tilted,
            # so a timid squid and a stubborn one respond differently to the
            # same arrival without anything here knowing that they should.
            if random.random() < 0.3:  # 30% chance
                if logic is not None and hasattr(logic, 'startle_squid'):
                    logic.startle_squid(source="detected_squid")
        else:
            self._seen_squids.discard(peer_id)

    #: How long the "I have noticed another squid" icon stays up.
    NOTICED_SQUID_ICON_MS = 3000

    def show_noticed_squid_icon(self):
        """Flash the exclamation icon on first sight of another squid.

        This shares the curious icon's ARTWORK and nothing else. It is its own
        mental state, so turning it on and off cannot disturb the real curious
        state - a squid that happens to be genuinely curious when a visitor
        arrives keeps being curious for exactly as long as it would have.

        Shown once per individual per first sighting: process_squid_detection
        only reaches here on the first sight of a given peer, and the squid
        forgets a peer when it loses track of it, so a visitor that comes back
        later is noticed again.
        """
        manager = getattr(self, 'mental_state_manager', None)
        if manager is None or not hasattr(manager, 'set_state'):
            return
        try:
            manager.set_state("noticed_squid", True)
            QtCore.QTimer.singleShot(self.NOTICED_SQUID_ICON_MS,
                                     self.hide_noticed_squid_icon)
        except Exception as exc:
            print(f"[Squid] could not show the noticed-squid icon: {exc}")

    def hide_noticed_squid_icon(self):
        manager = getattr(self, 'mental_state_manager', None)
        if manager is None or not hasattr(manager, 'set_state'):
            return
        try:
            manager.set_state("noticed_squid", False)
        except Exception:
            pass

    def react_to_rock_throw(self, source_node_id, is_target=False):
        """
        React to a rock being thrown by another squid
        
        Args:
            source_node_id (str): ID of the squid that threw the rock
            is_target (bool): Whether this squid is the apparent target
        """
        # Only react if the squid is not sleeping
        if self.is_sleeping:
            return
        
        # Base reaction - increase anxiety
        self.anxiety = min(100, self.anxiety + 5)
        
        # Add memory
        self.memory_manager.add_short_term_memory(
            'observation', 'rock_throw',
            f"Observed squid {source_node_id[-4:]} throw a rock"
        )
        
        # Strong reaction if targeted
        if is_target:
            # Get startled
            if hasattr(self.tamagotchi_logic, 'startle_squid'):
                self.tamagotchi_logic.startle_squid(source="targeted_by_rock")
            
            # Significantly increase anxiety
            self.anxiety = min(100, self.anxiety + 20)
            
            # Decrease happiness
            self.happiness = max(0, self.happiness - 10)
            
            # Add memory of being targeted
            self.memory_manager.add_short_term_memory(
                'social', 'targeted',
                f"Was targeted by rock from squid {source_node_id[-4:]}"
            )
            
            # Higher chance for this memory to go to long-term
            if random.random() < 0.5:  # 50% chance
                self.memory_manager.transfer_to_long_term_memory(
                    'social', 'targeted'
                )


    def investigate_food(self, food_item):
        self.status = "Investigating food"
        self.tamagotchi_logic.show_message("Stubborn squid investigates the food...")

        # Move towards the food
        food_pos = food_item.pos()
        self.move_towards_position(food_pos)

        # Wait for a moment (might need to implement a delay here)

        self.tamagotchi_logic.show_message("Stubborn squid ignored the food")
        self.status = "I don't like that food"

    def consume_food(self, food_item):
        if not self.lifecycle.can_eat:
            return
        self.status = "Ate food"
        self.hunger = max(0, self.hunger - 20)
        self.happiness = min(100, self.happiness + 10)
        self.satisfaction = min(100, self.satisfaction + 15)
        self.anxiety = max(0, self.anxiety - 10)
        self.tamagotchi_logic.remove_food(food_item)
        #print("The squid ate the food")
        self.show_eating_effect()
        self.start_poop_timer()
        self.pursuing_food = False
        self.target_food = None

        # Occasionally show a message based on personality
        if random.random() < 0.25:  # 25% chance to show a message
            if self.personality == Personality.STUBBORN and getattr(food_item, 'is_sushi', False):
                self.tamagotchi_logic.show_message("Nom nom! Stubborn squid enjoys the sushi!")
            elif self.personality == Personality.GREEDY:
                food_type = "sushi" if getattr(food_item, 'is_sushi', False) else "cheese"
                self.tamagotchi_logic.show_message(f"Nom nom! Greedy squid gobbles up the {food_type}!")
            else:
                self.tamagotchi_logic.show_message("Nom nom! Squid enjoys the meal!")

    def start_poop_timer(self):
        poop_delay = random.randint(11000, 30000)
        #print("Poop random timer started")
        self.poop_timer = QtCore.QTimer()
        self.poop_timer.setSingleShot(True)
        self.poop_timer.timeout.connect(self.create_poop)
        self.poop_timer.start(poop_delay)

    def create_poop(self):
        created = self.tamagotchi_logic.spawn_poop(
            self.squid_x + self.squid_width // 2,
            self.squid_y + self.squid_height,
        )
        # Add tracking
        if created and hasattr(self.tamagotchi_logic, 'track_poop_created'):
            self.tamagotchi_logic.track_poop_created()
        return created

    def show_eating_effect(self):
        if not self.is_debug_mode():
            return

        effect_item = QtWidgets.QGraphicsEllipseItem(self.squid_x, self.squid_y, self.squid_width, self.squid_height)
        effect_item.setBrush(QtGui.QBrush(QtGui.QColor(255, 255, 0, 100)))
        effect_item.setPen(QtGui.QPen(QtCore.Qt.NoPen))
        self.ui.scene.addItem(effect_item)

        opacity_effect = QtWidgets.QGraphicsOpacityEffect()
        effect_item.setGraphicsEffect(opacity_effect)

        self.eating_animation = QtCore.QPropertyAnimation(opacity_effect, b"opacity")
        self.eating_animation.setDuration(1000)
        self.eating_animation.setStartValue(2.5)
        self.eating_animation.setEndValue(0.0)
        self.eating_animation.setEasingCurve(QtCore.QEasingCurve.InQuad)

        self.eating_animation.finished.connect(lambda: self.ui.scene.removeItem(effect_item))

        self.eating_animation.start()

    def is_debug_mode(self):
        return self.tamagotchi_logic.debug_mode
    

    def change_to_rps_image(self):
        from .display_scaling import DisplayScaling
        self.rps_image = DisplayScaling.to_points(
            QtGui.QPixmap(os.path.join("images", "squid_rps_frame.png")))
        self.squid_item.setPixmap(self.rps_image)

    def restore_normal_image(self):
        self.squid_item.setPixmap(self.current_image())

    def should_hoard_decorations(self):
        """Check if this personality type should hoard items"""
        return self.personality in [Personality.GREEDY, Personality.STUBBORN]

    def organize_decorations(self):
        target_corner = (50, 50)  # Top-left corner coordinates
        
        # Get nearby decorations (filter by rocks/plants if needed)
        decorations = [
            d for d in self.tamagotchi_logic.get_nearby_decorations(self.squid_x, self.squid_y) 
            if getattr(d, 'category', None) in ['rock', 'plant']
        ]
        
        if decorations:
            closest = min(decorations, key=lambda d: self.distance_to(d.pos().x(), d.pos().y()))
            
            # Move toward the decoration
            if self.distance_to(closest.pos().x(), closest.pos().y()) > 50:
                self.move_towards(closest.pos().x(), closest.pos().y())
                return "approaching_decoration"
            
            # Push toward hoard corner
            push_direction = 1 if target_corner[0] > closest.pos().x() else -1
            self.push_decoration(closest, push_direction)
            
            # Personality-specific effects
            self.satisfaction = min(100, self.satisfaction + 10)
            if self.personality == Personality.GREEDY:
                self.tamagotchi_logic.show_message("Greedy squid hoards treasures!")
            
            return "hoarding"
        return "nothing_to_hoard"

    def go_to_sleep(self):
        if not self.is_sleeping:
            self.is_sleeping = True
            self.squid_direction = "down"
            self.status = "sleeping"
            self.anxiety = max(0, self.anxiety - (1.5 * self.tamagotchi_logic.simulation_speed)) # Anxiety reduction test
            
            # Trigger hook if tamagotchi_logic exists
            if hasattr(self, 'tamagotchi_logic') and self.tamagotchi_logic:
                if hasattr(self.tamagotchi_logic, 'plugin_manager'):
                    self.tamagotchi_logic.plugin_manager.trigger_hook(
                        "on_sleep", 
                        squid=self
                    )
            
            # Clear all short-term memories when the squid goes to sleep
            self.memory_manager.clear_short_term_memory()

            self.tamagotchi_logic.show_message("Squid is sleeping...")

    def wake_up(self):
        self.is_sleeping = False
        self.sleepiness = 0
        self.happiness = min(100, self.happiness + 20)
        self.status = "roaming"
        self.squid_direction = "left"
        self.update_squid_image()
        self.tamagotchi_logic.show_message("Squid woke up!")

    def update_squid_image(self):
        self.squid_item.setPixmap(self.current_image())

    def current_image(self):
        """
        Return the current image of the squid, with tint applied using
        CompositionMode_SourceAtop to tint all non-transparent pixels.
        """
        # 1. Select the base image based on status/direction
        if hasattr(self, 'startled_transition') and self.startled_transition:
            base_image = self.startled_image
        elif hasattr(self, 'status') and self.status == "startled" and not self.is_sleeping:
            direction = "left" if random.random() < 0.5 else "right"
            base_image = self.images[f"{direction}{self.current_frame + 1}"]
        elif self.is_sleeping:
            base_image = self.images[f"sleep{self.current_frame + 1}"]
        elif self.squid_direction == "left":
            base_image = self.images[f"left{self.current_frame + 1}"]
        elif self.squid_direction == "right":
            base_image = self.images[f"right{self.current_frame + 1}"]
        elif self.squid_direction == "up":
            base_image = self.images[f"up{self.current_frame + 1}"]
        else:
            base_image = self.images["left1"]

        # 2. Washed with its colour, if the player gave it one - drawn the
        #    same way in every tank it is ever seen in (src/tint.py).
        if not self.tint_color:
            return base_image
        from .tint import tinted
        return tinted(base_image, self.tint_color)

    def move_randomly(self):
        if random.random() < 0.20:
            self.change_direction()

    def get_food_position(self):
        if self.tamagotchi_logic.food_items:
            closest_food = min(self.tamagotchi_logic.food_items,
                               key=lambda food: self.distance_to(food.pos().x(), food.pos().y()))
            return closest_food.pos().x(), closest_food.pos().y()
        else:
            return -1, -1

    def distance_to(self, x, y):
        return math.sqrt((self.squid_x - x)**2 + (self.squid_y - y)**2)

    def change_direction(self):
        directions = ["left", "right", "up", "down"]
        new_direction = random.choice(directions)
        while new_direction == self.squid_direction:
            new_direction = random.choice(directions)
        self.squid_direction = new_direction

    def toggle_view_cone(self):
        self.view_cone_visible = not self.view_cone_visible
        if self.view_cone_visible:
            self.update_view_cone()
        else:
            self.remove_view_cone()

    def update_view_cone(self):
        if self.view_cone_visible:
            if self.view_cone_item is None:
                self.view_cone_item = QtWidgets.QGraphicsPolygonItem()
                self.view_cone_item.setPen(QtGui.QPen(QtCore.Qt.yellow))
                self.view_cone_item.setBrush(QtGui.QBrush(QtGui.QColor(255, 255, 0, 50)))
                self.ui.scene.addItem(self.view_cone_item)

            squid_center_x = self.squid_x + self.squid_width // 2
            squid_center_y = self.squid_y + self.squid_height // 2

            if self.pursuing_food and self.target_food:
                dx = self.target_food[0] - squid_center_x
                dy = self.target_food[1] - squid_center_y
                self.current_view_angle = math.atan2(dy, dx)

            cone_length = max(self.ui.window_width, self.ui.window_height)

            cone_points = [
                QtCore.QPointF(squid_center_x, squid_center_y),
                QtCore.QPointF(squid_center_x + math.cos(self.current_view_angle - self.view_cone_angle/2) * cone_length,
                               squid_center_y + math.sin(self.current_view_angle - self.view_cone_angle/2) * cone_length),
                QtCore.QPointF(squid_center_x + math.cos(self.current_view_angle + self.view_cone_angle/2) * cone_length,
                               squid_center_y + math.sin(self.current_view_angle + self.view_cone_angle/2) * cone_length)
            ]

            cone_polygon = QtGui.QPolygonF(cone_points)
            self.view_cone_item.setPolygon(cone_polygon)
        else:
            self.remove_view_cone()

    def remove_view_cone(self):
        if self.view_cone_item is not None:
            self.ui.scene.removeItem(self.view_cone_item)
            self.view_cone_item = None

    def show_sick_icon(self):
        if self.sick_icon_item is None:
            from .display_scaling import DisplayScaling
            sick_icon_pixmap = DisplayScaling.to_points(
                QtGui.QPixmap(os.path.join("images", "sick.png")))
            self.sick_icon_item = QtWidgets.QGraphicsPixmapItem(sick_icon_pixmap)
            self.sick_icon_item.setZValue(500)  # Below DIRTY text (z=1000) but above decorations
            self.ui.scene.addItem(self.sick_icon_item)
        self.update_sick_icon_position()

    def hide_sick_icon(self):
        if self.sick_icon_item is not None:
            self.ui.scene.removeItem(self.sick_icon_item)
            self.sick_icon_item = None

    def update_sick_icon_position(self):
        self.place_head_icon(self.sick_icon_item)

    def is_near_plant(self):
        if self.tamagotchi_logic is None:
            return False

        nearby_decorations = self.tamagotchi_logic.get_nearby_decorations(self.squid_x, self.squid_y)
        return any(decoration.category == 'plant' for decoration in nearby_decorations)

    def move_towards_plant(self):
        if self.tamagotchi_logic is None:
            return

        nearby_decorations = self.tamagotchi_logic.get_nearby_decorations(self.squid_x, self.squid_y)
        plants = [d for d in nearby_decorations if d.category == 'plant']

        if plants:
            closest_plant = min(plants, key=lambda p: self.distance_to(p.pos().x(), p.pos().y()))
            self.move_towards(closest_plant.pos().x(), closest_plant.pos().y())
        else:
            self.move_randomly()

    def should_organize_decorations(self):
        return (self.curiosity > 70 and
                self.satisfaction < 80 and
                self.personality in [Personality.ADVENTUROUS, Personality.ENERGETIC])

    def organize_decorations(self):
        target_corner = (50, 50)  # Top-left corner
        decorations = self.tamagotchi_logic.get_nearby_decorations(self.squid_x, self.squid_y)

        if decorations:
            closest = min(decorations, key=lambda d: self.distance_to(d.pos().x(), d.pos().y()))
            self.move_towards(closest.pos().x(), closest.pos().y())

            if self.distance_to(closest.pos().x(), closest.pos().y()) < 50:
                self.push_decoration(closest, direction=1 if random.random() < 0.5 else -1)
                self.satisfaction = min(100, self.satisfaction + 5)
                return "organizing decorations"
        return "searching for decorations"

    def interact_with_rocks(self):
        rocks = [d for d in self.tamagotchi_logic.get_nearby_decorations(self.squid_x, self.squid_y)
                 if d.category == 'rock']
        if rocks:
            self.push_decoration(random.choice(rocks), random.choice([-1, 1]))
            self.satisfaction = min(100, self.satisfaction + 8)
            self.happiness = min(100, self.happiness + 5)
            return "interacting with rocks"
        return "no rocks nearby"

    def can_pick_up_rock(self, rock_item):
        """Check if squid can pick up this rock"""
        rock_rect = rock_item.sceneBoundingRect()
        rock_center = rock_rect.center()
        
        squid_rect = self.squid_item.sceneBoundingRect()
        squid_center = squid_rect.center()
        
        distance = math.sqrt((rock_center.x() - squid_center.x())**2 + 
                            (rock_center.y() - squid_center.y())**2)
        
        can_pick = (not self.carrying_rock and 
                    not self.is_sleeping and
                    distance < 50)
        
        print(f"Can pick up rock check:")
        print(f"- Rock center: ({rock_center.x():.1f}, {rock_center.y():.1f})")
        print(f"- Squid center: ({squid_center.x():.1f}, {squid_center.y():.1f})")
        print(f"- Distance: {distance:.1f}")
        print(f"- Carrying: {self.carrying_rock}")
        print(f"- Sleeping: {self.is_sleeping}")
        print(f"- Result: {can_pick}")
        
        return can_pick

    def pick_up_rock(self, item):
        """Delegate to interaction manager with random carry duration"""
        if not hasattr(self.tamagotchi_logic, 'rock_interaction'):
            return False
        return self.tamagotchi_logic.rock_interaction.attach_rock_to_squid(item)

    def throw_rock(self, direction=None, *, cause=None):
        """
        Delegate to interaction manager BUT capture result for RL reward.
        Returns:  bool  True = rock landed (success), False = fell out of bounds / no effect
        """
        if not hasattr(self.tamagotchi_logic, 'rock_interaction'):
            return False

        # --- Call the existing manager ---
        success = self.tamagotchi_logic.rock_interaction.throw_rock(direction, cause=cause)

        # --- Compute RL reward ---
        reward = 0.0
        if success:
            reward += 5.0                       # base success
            reward += self.happiness * 0.05     # happier squid → bigger reward
            reward += self.satisfaction * 0.05
            # memory boost
            rock_mem = self.memory_manager.get_short_term_memory('interaction', 'rock_throw')
            if rock_mem and isinstance(rock_mem, dict) and rock_mem.get('is_positive'):
                reward += 2.0
        else:
            return False   # no physical action: no invented learning outcome

        # --- Push reward into RL ---
        if hasattr(self.tamagotchi_logic, 'give_rl_reward'):
            self.tamagotchi_logic.give_rl_reward(reward)

        # --- Flag for neurogenesis / stats ---
        if hasattr(self.tamagotchi_logic, 'recent_positive_outcome'):
            self.tamagotchi_logic.recent_positive_outcome = success

        return success


    def update_rock_throw(self):
        if not self.rock_being_thrown or not self.rock_being_thrown.scene():
            self.rock_animation_timer.stop()
            return
        
        rock = self.rock_being_thrown
        current_pos = rock.pos()
        
        # Heavy rock physics - sink quickly with minimal bouncing
        self.rock_velocity_y += 2.0  # Strong gravity for quick sinking
        
        # Calculate new position
        new_x = current_pos.x() + self.rock_velocity_x
        new_y = current_pos.y() + self.rock_velocity_y
        
        # Get scene boundaries
        scene_rect = self.ui.scene.sceneRect()
        rock_rect = rock.boundingRect()
        
        # Stop at reachable depth (200px from bottom)
        max_y = self.ui.window_height - 200 - rock_rect.height()
        if new_y > max_y:
            new_y = max_y
            self.rock_animation_timer.stop()
            self.rock_being_thrown = None
            return
        
        # Minimal horizontal movement when sinking
        if abs(self.rock_velocity_y) > 1.0:  # If sinking fast
            self.rock_velocity_x *= 0.3  # Strong horizontal dampening
        
        # Basic wall collisions
        if new_x < scene_rect.left():
            new_x = scene_rect.left()
            self.rock_velocity_x *= -0.5  # Weak wall bounce
        elif new_x > scene_rect.right() - rock_rect.width():
            new_x = scene_rect.right() - rock_rect.width()
            self.rock_velocity_x *= -0.5
        
        # Update position
        rock.setPos(new_x, new_y)


    def check_rock_interaction(self):
        if not hasattr(self, 'tamagotchi_logic') or self.tamagotchi_logic is None:
            return False
            
        if not hasattr(self.tamagotchi_logic, 'config_manager'):
            return False
            
        config = self.tamagotchi_logic.config_manager.get_rock_config()
        
        decorations = self.tamagotchi_logic.get_nearby_decorations(
            self.squid_x, self.squid_y, 150)
        interactables = [d for d in decorations if d.category == 'rock']

        # Whether to throw, and whether to pick one up, is the squid's play
        # neuron's - not a roll of the dice (src/throwing.py).
        from .throwing import throw_or_drop
        brain = getattr(getattr(self.tamagotchi_logic, 'brain_window', None),
                        'brain_widget', None)
        playing = throw_or_drop(dict(getattr(brain, 'state', None) or {}))
        if (self.carrying_rock
                and self.rock_throw_cooldown == 0
                and not self.rock_decision_made):
            self.tamagotchi_logic.rock_interaction.check_rock_hold_time()
            return

        if (not self.carrying_rock
                and self.rock_throw_cooldown == 0
                and interactables
                and playing):
            target_item = min(interactables, key=lambda r: math.hypot(
                r.sceneBoundingRect().center().x() - self.squid_x,
                r.sceneBoundingRect().center().y() - self.squid_y))
            
            if self.pick_up_rock(target_item):
                mem_details = {
                    "item": getattr(target_item, 'filename', f'unknown_{target_item.category}'),
                    "position": (target_item.pos().x(), target_item.pos().y()),
                    "timestamp": datetime.now().isoformat()
                }
                self.memory_manager.add_short_term_memory(
                    'interaction', f'{target_item.category}_pickup', mem_details)
            else:
                print(f"[DEBUG] {target_item.category.capitalize()} pickup failed")

    def check_poop_interaction(self):
        """Periodic poop interaction check similar to rock interaction"""
        if not hasattr(self.tamagotchi_logic, 'poop_interaction'):
            return False
            
        config = self.tamagotchi_logic.config_manager.get_poop_config()
        
        decorations = self.tamagotchi_logic.get_nearby_decorations(
            self.squid_x, self.squid_y, 150)
        interactables = [d for d in decorations if d.category == 'poop']

        # If carrying poop and cooldown is done, potentially throw
        if (self.carrying_poop 
                and self.poop_throw_cooldown == 0 
                and random.random() < config['throw_prob']):
            direction = random.choice(["left", "right"])
            if self.throw_poop(direction):
                return

        # If not carrying poop and cooldown is done, potentially pick up
        if (not self.carrying_poop 
                and self.poop_throw_cooldown == 0 
                and interactables
                and random.random() < config['pickup_prob']):
            target_item = random.choice(interactables)
            
            if self.pick_up_poop(target_item):
                mem_details = {
                    "item": getattr(target_item, 'filename', 'unknown_poop'),
                    "position": (target_item.pos().x(), target_item.pos().y()),
                    "timestamp": datetime.now().isoformat()
                }
                self.memory_manager.add_short_term_memory(
                    'interaction', 'poop_pickup', mem_details)
            else:
                print(f"[DEBUG] Poop pickup failed")

    def get_center(self):
        """Return the center position of the squid"""
        return (self.squid_x + self.squid_width/2, 
                self.squid_y + self.squid_height/2)
    
    def move_toward_position(self, target_pos):
        """Move directly toward a QPointF or (x,y) position with rock interaction support"""
        # Handle both QPointF and tuple/position inputs
        if isinstance(target_pos, QtCore.QPointF):
            target_x, target_y = target_pos.x(), target_pos.y()
        else:
            target_x, target_y = target_pos
        
        # Get precise center positions using scene coordinates
        squid_rect = self.squid_item.sceneBoundingRect()
        squid_center_x = squid_rect.center().x()
        squid_center_y = squid_rect.center().y()
        
        dx = target_x - squid_center_x
        dy = target_y - squid_center_y
        distance = math.hypot(dx, dy)  # More efficient than math.sqrt
        
        if distance > 5:  # Small threshold to prevent micro-movements
            previous_x, previous_y = self.squid_x, self.squid_y

            # Normalize and scale by speed (removed temporary 1.5x boost)
            norm = max(distance, 0.1)  # Avoid division by zero
            move_x = (dx/norm) * self.base_squid_speed * self.animation_speed
            move_y = (dy/norm) * self.base_vertical_speed * self.animation_speed
            
            # Update position
            self.squid_x += move_x
            self.squid_y += move_y
            
            # Update direction - more precise handling
            if abs(move_x) > abs(move_y):
                self.squid_direction = "right" if move_x > 0 else "left"
            else:
                self.squid_direction = "down" if move_y > 0 else "up"
            
            # Enforce boundaries
            self.squid_x = max(50, min(self.squid_x, self.ui.window_width - 50 - self.squid_width))
            self.squid_y = max(50, min(self.squid_y, self.ui.window_height - 120 - self.squid_height))
            
            # Update graphics
            self.squid_item.setPos(self.squid_x, self.squid_y)
            self._track_position_delta(previous_x, previous_y)
            self.current_frame = (self.current_frame + 1) % 2
            self.update_squid_image()  # Changed to use method instead of direct pixmap set
        
        return distance

