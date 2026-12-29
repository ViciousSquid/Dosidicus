# File: mp_plugin_logic.py

from __future__ import annotations

import os
# import sys # sys.path is handled in main.py
import inspect # For _find_tamagotchi_logic
import json
import uuid
import time
# import socket # Network operations are in NetworkNode
import threading
import queue # For plugin's own internal queuing if different from NetworkNode's
import random
import traceback # For logging exceptions
import math
from typing import Dict, List, Any, Tuple
from PyQt5 import QtCore, QtGui, QtWidgets

# --- Local Imports ---
import logging # Added for logger
from . import mp_constants # Access constants like mp_constants.PLUGIN_NAME
from .mp_network_node import NetworkNode
from .remote_entity_manager import RemoteEntityManager # Ensure this is imported if type hinting or direct use
from .squid_multiplayer_autopilot import RemoteSquidController # Ensure this for autopilot logic
from .asset_paths import resolve_local_asset, is_inside_assets
from src import fighting
from src.social_knowledge import fight_thoughts, think
from src.lifecycle import MULTIPLAYER_RISK_NOTICE, MULTIPLAYER_RISK_TITLE
from src.vision_cone import VIEW_CONE_ANGLE, in_view_cone
from .remote_protocol import CONSEQUENCE_FIGHT, CONSEQUENCE_HIT
from .identity import SquidIdentity
from .consent import ConsentPolicy, ConsentDecision, MODE_OPEN, REASON_CLOSED
from .peer_ledger import PeerLedger
from .encounter import (EncounterSession, drive_snapshot, active_social_neurons,
                        perceive_recognition, remember_fight)
from .encounter_sensors import ConspecificView
from .host_body import HostBody, DEFAULT_MATING_CHANCE, DEFAULT_MATING_CONTACT_SECONDS
from .visitor_mind import VisitorMind
from .remote_protocol import (
    ActionIntent, PerceptionFrame, ProtocolError, VisitEnd,
    END_EJECTED, ROUND_TRIP_INTERVAL, new_visit_id,
)

# TamagotchiLogic is imported in main.py and should be in sys.path
# If type hinting is needed here and main.py's import might not be seen by linters:
try:
    from src.tamagotchi_logic import TamagotchiLogic
except ImportError:
    TamagotchiLogic = None


class MultiplayerPlugin:
    def __init__(self):
        # --- Initialize logger attribute ---
        self.logger = None 

        # --- Locks for thread safety ---
        self.network_lock = threading.RLock()
        self.remote_squids_lock = threading.RLock()
        self.remote_objects_lock = threading.RLock()

        # --- Core Components ---
        self.network_node: NetworkNode | None = None
        self.plugin_manager = None # Set by plugin system or during setup
        self.tamagotchi_logic: TamagotchiLogic | None = None # Set during setup

        # --- Timers and Threads ---
        self.sync_thread: threading.Thread | None = None
        self.sync_timer = None
        self._last_world_sync = 0.0
        self.message_process_timer: QtCore.QTimer | None = None
        self.controller_update_timer: QtCore.QTimer | None = None
        self.controller_creation_timer: QtCore.QTimer | None = None
        self.cleanup_timer_basic: QtCore.QTimer | None = None
        self.connection_timer_basic: QtCore.QTimer | None = None

        # --- State and Data ---
        self.remote_squids: Dict[str, Dict[str, Any]] = {}
        self.remote_objects: Dict[str, Dict[str, Any]] = {}
        self._peers_heard: set = set()  # node ids a heartbeat has come from
        self._peers_last_heard: Dict[str, float] = {}  # node id -> last heartbeat
        self._asked_to_visit = ''   # the one host this squid last asked to visit
        self._fight_starts: Dict[str, Dict[str, Any]] = {}  # fight id -> who started it, why
        self.remote_squid_controllers: Dict[str, Any] = {} # Should be RemoteSquidController
        self.pending_controller_creations: List[Dict[str, Any]] = []
        self.connection_lines: Dict[str, QtWidgets.QGraphicsLineItem] = {}
        self.last_message_times: Dict[str, float] = {}

        # --- Encounters ---
        # Identity is the squid's own persistent uuid, not node_id: node_id is
        # regenerated every setup and cannot answer "is this the same squid I
        # met last week".
        self.local_identity: SquidIdentity | None = None
        self.peer_identities: Dict[str, SquidIdentity] = {}   # node_id -> identity
        self.consent_policy = ConsentPolicy(mode=MODE_OPEN)
        self.conspecific_view = ConspecificView()
        self.peer_ledger: PeerLedger | None = None
        self.open_encounters: Dict[str, EncounterSession] = {}   # peer uuid -> session

        # --- The remote-mind round trip ---
        # host_body is this tank acting as a visiting squid's body; visitor_mind
        # is this squid's brain while its body is in someone else's tank. Both
        # exist at once because every instance is both a host and a potential
        # visitor.
        self.host_body: HostBody | None = None
        self.visitor_mind: VisitorMind | None = None
        self.visit_node_ids: Dict[str, str] = {}   # peer uuid -> node_id
        self._fight_cooldown_until: Dict[str, float] = {}   # peer uuid -> time
        self._last_round_trip = 0.0

        # --- Configuration ---
        self.MULTICAST_GROUP = mp_constants.MULTICAST_GROUP
        self.MULTICAST_PORT = mp_constants.MULTICAST_PORT
        self.SYNC_INTERVAL = mp_constants.SYNC_INTERVAL
        # MODIFIED for testing: Force full opacity
        self.REMOTE_SQUID_OPACITY = 1.0 # Was mp_constants.REMOTE_SQUID_OPACITY
        self.SHOW_REMOTE_LABELS = mp_constants.SHOW_REMOTE_LABELS
        self.SHOW_CONNECTION_LINES = mp_constants.SHOW_CONNECTION_LINES

        # --- UI Elements ---
        self.config_dialog: QtWidgets.QDialog | None = None
        self.status_widget: Any | None = None # Should be MultiplayerStatusWidget
        self.status_bar: Any | None = None

        # --- Flags ---
        self.is_setup = False
        # 1. Try to get the global flag from config.ini
        try:
            self.debug_mode = self.plugin_manager.config_manager.get_debug_flag("multiplayer_debug", fallback=False)
        except Exception:
            # 2. Any problem (no ConfigManager, no key, etc.) → stay quiet
            self.debug_mode = False

        # 3. Push the value to every sub-component that cares
        if self.network_node:
            self.network_node.debug_mode = self.debug_mode
        if getattr(self, 'entity_manager', None):
            self.entity_manager.debug_mode = self.debug_mode
        self.last_controller_update = time.time() 
        self.entity_manager: RemoteEntityManager | None = None # Added type hint
        self.config_manager = None # Placeholder, ensure this is set if used (e.g. in handle_squid_exit_message print)

    def _initialize_remote_entity_manager(self):
        """
        Initializes the RemoteEntityManager instance.
        This method encapsulates the logic for creating and configuring
        the RemoteEntityManager.
        """
        if not self.logger:
            # This case should ideally not happen if logger is set up in __init__ or early setup
            print("MPPluginLogic ERRA: Logger not available for _initialize_remote_entity_manager")
            self.entity_manager = None
            return

        if self.tamagotchi_logic and \
           hasattr(self.tamagotchi_logic, 'user_interface') and \
           self.tamagotchi_logic.user_interface and \
           hasattr(self.tamagotchi_logic.user_interface, 'image_cache'): # Check for image_cache

            ui = self.tamagotchi_logic.user_interface
            try:
                self.entity_manager = RemoteEntityManager(
                    scene=ui.scene,
                    window_width=ui.window_width,
                    window_height=ui.window_height,
                    #image_cache=ui.image_cache,  # Pass the image_cache instance
                    debug_mode=self.debug_mode, # self.debug_mode should be set in MpPluginLogic
                    logger=self.logger.getChild("RemoteEntityManager") # Pass a child logger
                )
                self.entity_manager.resident_frame = self._resident_swim_frame
                self.logger.info("RemoteEntityManager initialized successfully.")
            except ImportError: # Should not happen if imports are correct at file top
                self.logger.error("RemoteEntityManager import failed during initialization. Visuals for remote entities will be basic or non-functional.", exc_info=True)
                self.entity_manager = None
                # self.initialize_remote_representation() # Call your fallback if RemoteEntityManager fails
            except Exception as e_rem:
                self.logger.error(f"Error initializing RemoteEntityManager: {e_rem}", exc_info=True)
                self.entity_manager = None
                # self.initialize_remote_representation() # Call your fallback
        else:
            self.logger.warning("User interface, TamagotchiLogic, or ImageCache not available for RemoteEntityManager setup. Remote visuals may be limited or non-functional.")
            self.entity_manager = None
            # self.initialize_remote_representation() # Call your fallback


    def debug_autopilot_status(self):
        """Debug the status of all autopilot controllers for remote squids."""
        if not self.logger: # Safeguard
            print("Multiplayer ERRA: Logger not initialized in debug_autopilot_status")
            return

        if not hasattr(self, 'remote_squid_controllers') or not self.remote_squid_controllers:
            self.logger.debug("No remote squid controllers are currently active.")
            return

        self.logger.debug(f"\n=== AUTOPILOT DEBUG ({len(self.remote_squid_controllers)} controllers) ===")
        for node_id, controller in self.remote_squid_controllers.items():
            squid_name = node_id[-6:]
            self.logger.debug(f"Squid {squid_name}:")
            self.logger.debug(f"  State: {getattr(controller, 'state', 'N/A')}")
            squid_data = getattr(controller, 'squid_data', {})
            pos_x = squid_data.get('x', 0.0)
            pos_y = squid_data.get('y', 0.0)
            self.logger.debug(f"  Position: ({pos_x:.1f}, {pos_y:.1f})")
            self.logger.debug(f"  Direction: {squid_data.get('direction', 'N/A')}")
            self.logger.debug(f"  Home Dir: {getattr(controller, 'home_direction', 'N/A')}")
            time_away = getattr(controller, 'time_away', 0.0)
            max_time = getattr(controller, 'max_time_away', 0.0)
            self.logger.debug(f"  Time Away: {time_away:.1f}s / {max_time:.1f}s")
            food_count = getattr(controller, 'food_eaten_count', 0)
            rock_count = getattr(controller, 'rock_interaction_count', 0)
            self.logger.debug(f"  Activities: {food_count} food, {rock_count} rocks")
            target_obj = getattr(controller, 'target_object', None)
            self.logger.debug(f"  Target: {'Yes (' + type(target_obj).__name__ + ')' if target_obj else 'No'}")
        self.logger.debug("=====================================\n")


    # NOTE: this used to be defined INSIDE debug_autopilot_status(), one
    # indent level too deep - so it was a local function that method built
    # and threw away, and MultiplayerPlugin had no enable() at all.
    def enable(self):
        self.logger.info("Attempting to enable Multiplayer...")
        if not self.confirm_risk_once():
            self.logger.info("Multiplayer left off: the player did not accept the risk.")
            return False

        # --- NEW: Debug log all key objects ---
        self.logger.debug(f"[ENABLE] status_widget: {self.status_widget}")
        self.logger.debug(f"[ENABLE] entity_manager: {self.entity_manager}")
        self.logger.debug(f"[ENABLE] network_node: {self.network_node}")
        self.logger.debug(f"[ENABLE] tamagotchi_logic: {self.tamagotchi_logic}")
        self.logger.debug(f"[ENABLE] config_manager: {getattr(self, 'config_manager', None)}")
        # --- END DEBUG LOG ---

        # Plugin already set up?
        if not self.is_setup:
            self.logger.info("Multiplayer plugin is not set up. Calling setup()...")
            # Assuming self.plugin_manager and self.tamagotchi_logic_ref are available
            if not self.setup(self.plugin_manager, self.tamagotchi_logic_ref): # Pass necessary args
                self.logger.error("Multiplayer setup failed during enable(). Cannot enable.")
                return False
        else:
            self.logger.info("Multiplayer is already marked as set up. Re-enabling components.")

        # --- BEGIN NEW/MODIFIED SECTION ---
        # Ensure network node is ready and listening
        if self.network_node:
            # Ensure the socket structure is initialized (it should be by NetworkNode.__init__ or a previous setup)
            # but a re-check or re-init if disconnected can be robust.
            if not self.network_node.is_connected:
                self.logger.info("NetworkNode socket not connected, attempting to initialize in enable()...")
                if not self.network_node.initialize_socket_structure():
                    self.logger.error("Failed to initialize NetworkNode socket in enable(). Cannot proceed with enabling multiplayer.")
                    # Potentially set self.enabled = False or similar state management
                    return False # Or handle error appropriately

            # Explicitly start the listener thread if it's not already active
            if not self.network_node.is_listening():
                self.logger.info("NetworkNode listener not active, starting it explicitly in enable()...")
                if not self.network_node.start_listening():
                    self.logger.error("Failed to start NetworkNode listener in enable(). Multiplayer might not receive messages.")
                    # Decide if this is a fatal error for enabling or just a warning
                    # For now, let's treat it as potentially non-fatal but log an error.
                    # Depending on requirements, you might return False here.
                else:
                    self.logger.info(">>>>>> NetworkNode listener started successfully!")
            else:
                self.logger.info("NetworkNode listener was already active.")
        else:
            self.logger.error("NetworkNode not found after setup in enable(). Cannot enable multiplayer fully.")
            # Potentially set self.enabled = False
            return False # This is likely a critical failure
        # --- END NEW/MODIFIED SECTION ---

        # Resume original enable logic:
        # For example, re-initialize UI components, timers, etc.
        # Ensure any components that were disabled are re-enabled.

        # Re-initialize or ensure timers are running (if they were stopped in disable)
        if self.message_process_timer:
            if not self.message_process_timer.isActive():
                self.message_process_timer.start(50)
                self.logger.info("Message processing timer restarted.")
        else:
            self.logger.warning("message_process_timer is None in enable(). Skipping.")

        self.start_sync_timer()

        # Update status widget if applicable
        if self.status_widget:
            try:
                self.status_widget.update_status("Enabled", True)
                current_ip = self.network_node.local_ip if self.network_node else "N/A"
                if hasattr(self.status_widget, 'set_ip_address'):
                    self.status_widget.set_ip_address(current_ip)
                else:
                    self.logger.warning("status_widget has no set_ip_address method.")
            except Exception as e:
                self.logger.error(f"Error updating status_widget in enable(): {e}", exc_info=True)
        else:
            self.logger.warning("status_widget is None in enable(). Skipping UI update.")

        self.enabled = True # Mark as enabled
        self.logger.info("Multiplayer enabled successfully.")
        return True

    #: Asked once, the first time multiplayer is enabled on this installation.
    RISK_TITLE = MULTIPLAYER_RISK_TITLE
    RISK_NOTICE = MULTIPLAYER_RISK_NOTICE

    def confirm_risk_once(self) -> bool:
        """Ask before multiplayer first goes on. True means go ahead.

        Encounters change a squid for good, and can end its life (see
        src/lifecycle.py). Only a yes is remembered (config.ini), so it is
        asked once per installation; a no leaves multiplayer off, and the
        question is asked again the next time it is switched on.
        """
        from src.config_manager import ConfigManager
        config = ConfigManager()
        if config.get_multiplayer_risk_notice_shown():
            return True
        ui = getattr(self.tamagotchi_logic, 'user_interface', None)
        answer = QtWidgets.QMessageBox.question(
            getattr(ui, 'window', None), self.RISK_TITLE,
            f"{self.RISK_TITLE}\n\n{self.RISK_NOTICE}",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No)
        if answer != QtWidgets.QMessageBox.Yes:
            return False
        config.set_multiplayer_risk_notice_shown()
        return True

    def disable(self):
        """Disables the multiplayer plugin and cleans up resources."""
        if self.sync_timer is not None:
            self.sync_timer.stop()
        if not self.logger: # Should be set by now
             print("Multiplayer ERRA: Logger not set in disable()") # Fallback to print if logger is broken
             return
        self.logger.info(f"Disabling {mp_constants.PLUGIN_NAME}...")
        if self.network_node and self.network_node.is_connected:
            self.network_node.send_message(
                'player_leave',
                {'node_id': self.network_node.node_id, 'reason': 'plugin_disabled'}
            )

        # A squid that is away when the plugin stops has to come home. Its
        # body is on someone else's machine and its brain is here; leaving it
        # in that state is the one unrecoverable failure this design has.
        if self.visitor_mind is not None and self.visitor_mind.perception.away:
            self.visitor_mind.end_visit(reason='departed', notify=True)
        if self.host_body is not None:
            for actor in list(self.host_body.visitors.values()):
                self.end_visit_as_host(actor, reason='ejected')

        # Close whatever encounters were still open, so an experience the
        # squid was in the middle of having is not simply lost.
        for peer_uuid in list(self.open_encounters):
            try:
                self.close_encounter(peer_uuid)
            except Exception as exc:
                self.logger.error(f"Could not close encounter with {peer_uuid}: {exc}")
        self.conspecific_view.clear()
        self._peers_last_heard.clear()
        self._perceive_aquariums()          # no aquarium is nearby any more

        self.cleanup()

        if self.status_widget: self.status_widget.hide()
        if self.status_bar:
            if hasattr(self.status_bar, 'update_network_status'): self.status_bar.update_network_status(False)
            if hasattr(self.status_bar, 'update_peers_count'): self.status_bar.update_peers_count(0)

        self.logger.info(f"{mp_constants.PLUGIN_NAME} disabled.")

    def setup(self, plugin_manager_instance, tamagotchi_logic_instance):
        """
        Sets up the multiplayer plugin. Called when the plugin is first loaded or enabled.
        Args:
            plugin_manager_instance: A reference to the main plugin manager.
            tamagotchi_logic_instance: A reference to the core tamagotchi logic.
        """
        self.plugin_manager = plugin_manager_instance

        # --- BEGIN LOGGER INITIALIZATION ---
        if hasattr(self.plugin_manager, 'logger') and self.plugin_manager.logger is not None:
            self.logger = self.plugin_manager.logger.getChild(mp_constants.PLUGIN_NAME) # Get a child logger is good practice
        else:
            logger_name = f"{mp_constants.PLUGIN_NAME}_Plugin"
            self.logger = logging.getLogger(logger_name)
            if not self.logger.hasHandlers():
                handler = logging.StreamHandler()
                formatter = logging.Formatter('%(asctime)s - %(name)s - [%(levelname)s] - %(message)s')
                handler.setFormatter(formatter)
                self.logger.addHandler(handler)
            # Initial level, might be changed by debug_mode later
            self.logger.setLevel(logging.INFO) 
            self.logger.warning(
                "PluginManager did not provide a valid logger. Using fallback logger."
            )
        
        self.logger.info(f"Initializing setup for {mp_constants.PLUGIN_NAME}...")
        # --- END LOGGER INITIALIZATION ---
        
        # Attempt to get config_manager from plugin_manager if available (for the print in handle_squid_exit)
        if hasattr(plugin_manager_instance, 'config_manager'):
             self.config_manager = plugin_manager_instance.config_manager
        elif hasattr(tamagotchi_logic_instance, 'config_manager'): # Check on tamagotchi_logic as well
             self.config_manager = tamagotchi_logic_instance.config_manager
        else:
             self.logger.warning("ConfigManager not found for debug print in handle_squid_exit_message.")
             # Create a dummy if needed for the print to not error out, or handle it in the print
             class DummyConfigManager:
                 def get_node_id(self): return "UnknownNodeID_Setup" # Differentiate if needed
             if not hasattr(self, 'config_manager') or self.config_manager is None : # Set only if not already set
                self.config_manager = DummyConfigManager()


        self.tamagotchi_logic = tamagotchi_logic_instance

        if not TamagotchiLogic: # Class itself
            self.logger.critical("TamagotchiLogic module was not loaded (import failed). Cannot complete setup.")
            return False

        if self.tamagotchi_logic is None: # Instance
            self.logger.warning("TamagotchiLogic instance was not directly passed or was None. Attempting to find it via PluginManager.")
            if hasattr(self.plugin_manager, 'core_game_logic'):
                self.tamagotchi_logic = self.plugin_manager.core_game_logic
            elif hasattr(self.plugin_manager, 'tamagotchi_logic'): # Common attribute name
                self.tamagotchi_logic = self.plugin_manager.tamagotchi_logic
            else: # Fallback deep search
                self.tamagotchi_logic = self._find_tamagotchi_logic(self.plugin_manager)

        if not self.tamagotchi_logic:
            self.logger.critical("TamagotchiLogic instance not found. Plugin functionality will be severely limited.")
            # return False # Decided to proceed with limited functionality if UI parts are missing
        else:
            self.debug_mode = getattr(self.tamagotchi_logic, 'debug_mode', False)
            if self.logger and hasattr(self.logger, 'setLevel'): # Make sure logger has setLevel
                 self.logger.setLevel(logging.DEBUG if self.debug_mode else logging.INFO)
            self.logger.info(f"TamagotchiLogic instance found. Debug mode: {self.debug_mode}")

        node_id_val = f"squid_{uuid.uuid4().hex[:6]}"
        self.network_node = NetworkNode(node_id_val, logger=self.logger)
        self.network_node.debug_mode = self.debug_mode # Pass debug mode to network node
        self._restore_friends()

        # START LISTENING.
        #
        # Nothing did. NetworkNode.__init__ builds the socket, binds it and
        # joins the multicast group - which is why the dashboard said
        # "Connected" - but the thread that actually READS the socket is
        # started by start_listening(), and the only call to it in this plugin
        # had ended up inside debug_autopilot_status(), which returns early
        # whenever there are no remote controllers. There never are at
        # startup, so the listener never started.
        #
        # Sending was unaffected, so every instance broadcast happily into a
        # group nobody was reading. incoming_queue stayed empty, known_nodes
        # stayed empty, and no peer was ever detected - on one machine or
        # across a LAN.
        if not self.network_node.is_listening():
            if self.network_node.start_listening():
                self.logger.info(
                    f"[MCAST] Listening for peers on {self.MULTICAST_GROUP}:{self.MULTICAST_PORT}")
            else:
                self.logger.error(
                    "[MCAST] Could not start the listener thread. This instance "
                    "can send but will never see another squid.")

        if self.tamagotchi_logic: # Ensure tamagotchi_logic exists before setting attribute
            setattr(self.tamagotchi_logic, 'multiplayer_network_node', self.network_node)

        if not self.message_process_timer:
            self.message_process_timer = QtCore.QTimer()
            self.message_process_timer.timeout.connect(self._process_network_node_queue)
            self.message_process_timer.start(50) # Process queue every 50ms

        if not self.controller_update_timer:
            self.controller_update_timer = QtCore.QTimer()
            self.controller_update_timer.timeout.connect(self.update_remote_controllers)
            self.controller_update_timer.start(50) # Update controllers every 50ms

        if not self.controller_creation_timer:
             self._setup_controller_creation_timer() # For deferred controller creation

        self._register_hooks() # Register message handlers

        # Clear previous state
        self.remote_squids.clear()
        self.remote_objects.clear()
        self.connection_lines.clear()
        self.remote_squid_controllers.clear()
        self.last_controller_update = time.time()


        # === MODIFIED RemoteEntityManager Instantiation Block START ===
        if self.tamagotchi_logic and \
           hasattr(self.tamagotchi_logic, 'user_interface') and \
           self.tamagotchi_logic.user_interface:

            ui = self.tamagotchi_logic.user_interface # This is the GameWindow instance

            # Removed check for ui.image_cache as it's no longer passed or needed by RemoteEntityManager
            try:
                # RemoteEntityManager should be imported at the top of mp_plugin_logic.py
                self.entity_manager = RemoteEntityManager(
                    scene=ui.scene,
                    window_width=ui.window_width,
                    window_height=ui.window_height,
                    # image_cache=ui.image_cache,  # <<< THIS LINE IS REMOVED
                    debug_mode=self.debug_mode, # Correct: Pass the debug_mode boolean
                    logger=self.logger.getChild("RemoteEntityManager") # Good practice for logger
                )
                self.entity_manager.resident_frame = self._resident_swim_frame
                self.logger.info("RemoteEntityManager initialized.")
            except ImportError: # Should be caught if RemoteEntityManager isn't imported
                self.logger.error("RemoteEntityManager class import failed. Visuals for remote entities will be basic or non-functional.", exc_info=True)
                self.entity_manager = None
                self.initialize_remote_representation() # Your fallback
            except Exception as e_rem:
                self.logger.error(f"Error initializing RemoteEntityManager: {e_rem}", exc_info=True)
                self.entity_manager = None
                self.initialize_remote_representation() # Your fallback
        else:
            self.logger.warning("User interface or TamagotchiLogic not available for RemoteEntityManager setup. Remote visuals may be limited.")
            self.entity_manager = None
            self.initialize_remote_representation() # Your fallback
        # === MODIFIED RemoteEntityManager Instantiation Block END ===

        self.initialize_status_ui() # Initialize status widget or bar

        # --- Encounters: make another squid something the brain can sense ---
        self.install_encounter_sensors()

        if self.tamagotchi_logic and hasattr(self.tamagotchi_logic, 'show_message') and self.network_node:
            self.tamagotchi_logic.show_message(f"Multiplayer active! Node ID: {self.network_node.node_id}")

        node_ip = self.network_node.local_ip if self.network_node else "N/A"
        node_port = self.MULTICAST_PORT # Use the constant
        self.logger.info(f"Setup complete. Node: {node_id_val} on IP: {node_ip}. Listening for multicast on port: {node_port}")
        self.is_setup = True
        self.start_sync_timer()
        return True

    def _network_health_check(self):
        """Keep the connection lines fresh, and the listener alive.

        NetworkNode.watchdog_check() existed and nothing called it, so a
        listener thread that died stayed dead for the rest of the session.
        """
        if self.network_node is not None:
            try:
                self.network_node.watchdog_check()
            except Exception as exc:
                self.logger.error(f"Listener watchdog failed: {exc}")
        self.update_connection_lines()

    def _process_network_node_queue(self, **kwargs):
        """Called by a QTimer to process messages from the NetworkNode's incoming_queue."""
        if not self.logger: return
        if self.network_node and self.plugin_manager:
            try:
                self.network_node.process_messages(self.plugin_manager)
            except Exception as e:
                if self.debug_mode:
                    self.logger.error(f"Error in _process_network_node_queue: {e}", exc_info=True)

    def setup_minimal_network(self):
        """(Helper) Creates a basic network interface if one is required but not found."""
        if not self.logger: return
        self.logger.info("Setting up minimal network interface...")
        class MinimalNetworkInterface:
            def create_socket(self, socket_type='udp'):
                import socket
                return socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if self.plugin_manager:
            self.plugin_manager.plugins['network_interface'] = {
                'instance': MinimalNetworkInterface(), 'name': 'Minimal Network Interface', 'version': '0.1'
            }
            self.logger.info("Minimal network interface registered.")

    def update_remote_squid_image(self, remote_squid_display_data: Dict, direction: str):
        """Updates the visual image of a remote squid based on its direction."""
        if not self.logger: return False
        visual_item = remote_squid_display_data.get('visual')
        if not visual_item or not isinstance(visual_item, QtWidgets.QGraphicsPixmapItem):
            return False
        try:
            base_image_path = "images"
            squid_image_file = f"{direction.lower()}1.png"
            full_image_path = os.path.join(base_image_path, squid_image_file)
            squid_pixmap = QtGui.QPixmap(full_image_path)
            if squid_pixmap.isNull():
                fallback_path = os.path.join(base_image_path, "right1.png") # Default fallback
                squid_pixmap = QtGui.QPixmap(fallback_path)
                if squid_pixmap.isNull() and self.debug_mode:
                    self.logger.warning(f"Could not load squid image '{full_image_path}' or fallback '{fallback_path}'.")
                    # Create a colored square as an ultimate fallback if even "right1.png" fails
                    squid_pixmap = QtGui.QPixmap(60,40) # Default size
                    squid_color = remote_squid_display_data.get('data',{}).get('color',(128,128,128))
                    squid_pixmap.fill(QtGui.QColor(*squid_color))

            visual_item.setPixmap(squid_pixmap)
            return True
        except Exception as e:
            if self.debug_mode:
                self.logger.error(f"Error updating remote squid image for direction '{direction}': {e}", exc_info=True)
            return False

    # =====================================================================
    # ENCOUNTERS
    # =====================================================================

    def install_encounter_sensors(self) -> bool:
        """Set up encounters, for this squid as host and as visitor.

        No sense organ is added to the brain for another squid: the squid sees
        one with its ordinary vision, and the neurons that stand for other
        squid are the ones neurogenesis grows when they first matter
        (brain_constants.SOCIAL_SENSORS, SOCIAL_NEURONS). What this does
        register is where the squid's EXISTING senses point while it is away.
        """
        if not self.tamagotchi_logic or not self.plugin_manager:
            return False
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        self.local_identity = SquidIdentity.from_squid(squid)

        memory_manager = getattr(squid, 'memory_manager', None)
        self.peer_ledger = PeerLedger(memory_manager)

        # This squid's brain, for when its body is in someone else's tank.
        self.visitor_mind = VisitorMind(
            tamagotchi_logic=self.tamagotchi_logic,
            peer_ledger=self.peer_ledger,
            send=self._send, logger=self.logger)
        self.visitor_mind.on_fight = self.announce_fight
        # This tank, for when it is hosting someone else's squid. It is the
        # authority on matings in this tank and records them through the
        # core lifecycle before the visitor is told.
        lifecycle_config = getattr(self.tamagotchi_logic, 'lifecycle_config', None) or {}
        self.host_body = HostBody(
            tamagotchi_logic=self.tamagotchi_logic,
            conspecific_view=self.conspecific_view,
            logger=self.logger,
            mating_chance=lifecycle_config.get('mating_chance', DEFAULT_MATING_CHANCE),
            mating_contact_seconds=lifecycle_config.get(
                'mating_contact_seconds', DEFAULT_MATING_CONTACT_SECONDS),
            on_mating=self.record_mating)
        # One fight cloud when a contest breaks out between two squid here.
        self.conspecific_view.on_contest = self.show_fight_cloud

        # Published the way latest_vision_result is, so the engine's own
        # actuator can consult it through getattr and run without it.
        self.tamagotchi_logic.conspecific_view = self.conspecific_view

        registered = []

        # While the squid is away, three of its BUILT-IN senses report the
        # host tank instead of this one. Registered as plugin handlers, which
        # take precedence in BrainNeuronHooks, and each wraps the original so
        # the squid keeps one set of sense organs for its whole life - they
        # simply point somewhere else for the duration of a visit.
        try:
            from src.brain_neuron_hooks import BrainNeuronHooks
        except ImportError:
            from brain_neuron_hooks import BrainNeuronHooks
        builtin = BrainNeuronHooks(self.tamagotchi_logic).handlers
        for name, handler in self.visitor_mind.sensor_overrides(builtin).items():
            self.plugin_manager.register_neuron_handler(
                neuron_name=name, handler=handler,
                plugin_name=mp_constants.PLUGIN_NAME,
                metadata={'description': f'{name} (host tank while visiting)',
                          'category': 'visiting', 'source': 'plugin'})
            registered.append(name)

        self.logger.info(f"Senses that point at the host tank while visiting: {', '.join(registered)}")
        return True

    # ------------------------------------------------------------------
    # The remote-mind round trip
    # ------------------------------------------------------------------
    def _send(self, message_type: str, payload: Dict) -> bool:
        """One place messages leave this instance, so failure is one shape."""
        if not self.network_node:
            return False
        try:
            return bool(self.network_node.send_message(message_type, payload))
        except Exception as exc:
            self.logger.error(f"Could not send {message_type}: {exc}")
            return False

    def run_round_trip(self) -> None:
        """One behavioural cadence, for both roles this instance plays.

        As a HOST: tell each visitor what it can see, and report anything that
        happened to it. As a VISITOR: ask this squid's own brain what it wants
        and post that to whoever is hosting it.

        Runs on ROUND_TRIP_INTERVAL, which is the agreed cadence rather than
        the sync interval, so behaviour and rendering can be paced separately.
        """
        now = time.time()
        if now - self._last_round_trip < ROUND_TRIP_INTERVAL:
            return
        self._last_round_trip = now

        if self.host_body is not None:
            for actor, reason in self.host_body.tick():
                self.end_visit_as_host(actor, reason)
            for actor in list(self.host_body.visitors.values()):
                node_id = self.visit_node_ids.get(actor.uuid)
                if node_id and self.entity_manager is not None:
                    self.entity_manager.follow_body(node_id, actor.x, actor.y, actor.facing)
                self._send('perception_frame',
                           self.host_body.build_frame(actor).to_payload())
                for consequence in self.host_body.drain_consequences(actor):
                    self._send('consequence', consequence.to_payload())
            # Both squid show that they have noticed each other. The
            # resident's own icon comes from process_squid_detection; this is
            # the visitor's, drawn above its body here because its real squid
            # is hidden at home for the duration of the visit.
            for actor in self.host_body.drain_first_sightings():
                node_id = self.visit_node_ids.get(actor.uuid)
                if node_id and self.entity_manager:
                    self.entity_manager.show_notice_icon(node_id)

        if self.visitor_mind is not None:
            self.visitor_mind.tick()

    def handle_visit_response(self, node, message: Dict, addr) -> bool:
        """The host has answered this squid's arrival.

        Accepted, the squid's brain switches its senses to the host's frames.
        Refused, it comes straight back - the alternative is a squid that has
        left its own tank and been let into nobody else's.
        """
        if self.visitor_mind is None:
            return False
        payload = message.get('payload') or {}
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        mine = self.network_node is not None and payload.get('to') == self.network_node.node_id
        if squid is None or not (payload.get('peer_uuid') == str(getattr(squid, 'uuid', ''))
                                 or (mine and not payload.get('accepted'))):
            return False          # somebody else's answer
        if self._asked_to_visit and message.get('node_id') != self._asked_to_visit:
            return False          # a tank it did not ask to visit

        if payload.get('accepted'):
            host_identity = self.peer_identities.get(message.get('node_id'))
            self.visitor_mind.begin_visit(host_identity)
            self.logger.info(f"Entry accepted; awaiting perception from the host.")
            return True

        self.logger.info(f"Entry refused ({payload.get('reason')}); coming home.")
        self.visitor_mind.end_visit(reason='departed', notify=False)
        return True

    def _from_my_host(self, message: Dict) -> bool:
        """Did this come from the one tank this squid asked to visit?

        Visit ids travel in the open, so without this a visitor would adopt
        the first frame any host sent - another squid's visit included.
        """
        return not self._asked_to_visit or message.get('node_id') == self._asked_to_visit

    def _from_visitor(self, actor, message: Dict) -> bool:
        """Did this come from the node this visitor arrived from?"""
        node = self.visit_node_ids.get(actor.uuid)
        return not node or message.get('node_id') == node

    def handle_perception_frame(self, node, message: Dict, addr) -> bool:
        """A host is telling this squid what it can see over there."""
        if self.visitor_mind is None or not self._from_my_host(message):
            return False
        return self.visitor_mind.on_perception_frame(message.get('payload') or {})

    def handle_action_intent(self, node, message: Dict, addr) -> bool:
        """A visiting squid's brain has decided something. Carry it out.

        Validated, then dispatched. This instance never works out what the
        visitor should do - it does not have the visitor's brain, drives or
        memory and cannot ask for them.
        """
        if self.host_body is None:
            return False
        payload = message.get('payload') or {}
        try:
            intent = ActionIntent.from_payload(payload)
        except ProtocolError as exc:
            self.logger.warning(f"Rejected an action intent: {exc}")
            return False
        for actor in self.host_body.visitors.values():
            if actor.visit_id == intent.visit_id:
                if not self._from_visitor(actor, message):
                    return False
                return self.host_body.apply_intent(actor, intent)
        return False

    def handle_consequence(self, node, message: Dict, addr) -> bool:
        """The host is reporting what actually happened to this squid."""
        if self.visitor_mind is None or not self._from_my_host(message):
            return False
        return self.visitor_mind.on_consequence(
            message.get('payload') or {}) is not None

    def handle_visit_end(self, node, message: Dict, addr) -> bool:
        """Either side has ended a visit."""
        payload = message.get('payload') or {}
        handled = False
        if self.visitor_mind is not None and self._from_my_host(message):
            handled = self.visitor_mind.on_visit_end(payload)
        if not handled and self.host_body is not None:
            try:
                ending = VisitEnd.from_payload(payload)
            except ProtocolError:
                return False
            for actor in list(self.host_body.visitors.values()):
                if actor.visit_id == ending.visit_id and self._from_visitor(actor, message):
                    self.end_visit_as_host(actor, ending.reason, notify=False)
                    return True
        return handled

    def end_visit_as_host(self, actor, reason: str = END_EJECTED,
                          notify: bool = True) -> None:
        """Take a visitor's body out of this tank, and say so."""
        if self.host_body is None:
            return
        # Whatever happened to it last - an 'ejected' for a silent link, a
        # hit - goes out before its body does; it was being dropped.
        for consequence in self.host_body.drain_consequences(actor):
            self._send('consequence', consequence.to_payload())
        if notify:
            self._send('visit_end',
                       VisitEnd(actor.visit_id, reason).to_payload())
        self.host_body.remove(actor.uuid)
        self.visit_node_ids.pop(actor.uuid, None)
        node_id = next((n for n, i in self.peer_identities.items()
                        if i and i.uuid == actor.uuid), None)
        if node_id and self.entity_manager:
            try:
                self.entity_manager.remove_remote_squid(node_id)
            except Exception as exc:
                self.logger.error(f"Could not remove a departed visitor: {exc}")
        self.close_encounter(actor.uuid)
        self.logger.info(f"Visit by {actor.identity} ended: {reason}")

    # ------------------------------------------------------------------
    # Reproduction, and what a resident's death means for visits
    # ------------------------------------------------------------------
    def record_mating(self, actor, mating_id: str) -> bool:
        """HostBody has resolved a mating with this tank's resident.

        Recorded in the core lifecycle - which lays the egg and saves, as one
        record - and only then in the encounter. HostBody tells the visitor
        afterwards, and only if this returned True, so the visitor can never
        hear about a mating this tank did not keep.
        """
        logic = self.tamagotchi_logic
        if logic is None or not hasattr(logic, 'record_reproduction'):
            return False
        if not logic.record_reproduction(mating_id, actor.identity.uuid,
                                         actor.identity.name):
            return False
        session = self.open_encounters.get(actor.uuid)
        if session is None:
            squid = getattr(logic, 'squid', None)
            summary = self.peer_ledger.summary(actor.uuid) if self.peer_ledger else None
            session = EncounterSession(
                actor.identity, drive_snapshot(squid),
                first_meeting=(summary is None or summary.encounters == 0))
            self.open_encounters[actor.uuid] = session
        session.note_mated(mating_id)
        self.logger.info(f"Mating {mating_id} with {actor.identity} recorded")
        try:
            self.show_mating_heart(actor)
        except Exception as exc:
            self.logger.error(f"Could not draw the mating heart: {exc}")
        return True

    def handle_rock_hit(self, target_uuid='', throw=None, **_kw) -> bool:
        """Route a physical impact to the body that lives on each peer."""
        if self.host_body is None:
            return False
        throw = throw or {}
        throw_id = throw.get('throw_id')
        if not isinstance(throw_id, str) or not throw_id:
            return False
        resident = self.tamagotchi_logic.squid
        source_uuid = throw.get('source_uuid', str(resident.uuid))
        target = self.host_body.visitor(target_uuid)
        source = self.host_body.visitor(source_uuid)
        identity = source.identity if source else SquidIdentity.from_payload(throw.get('source_identity') or {})
        if target is None and (target_uuid != str(resident.uuid)
                or identity is None or identity.uuid != source_uuid):
            return False
        hits = getattr(self, '_reported_rock_hits', None)
        if hits is None:
            self._reported_rock_hits = hits = set()
        key = (throw_id, target_uuid)
        if key in hits:
            return False
        hits.add(key)
        what = 'poop' if throw.get('what') == 'poop' else 'rock'
        fact = {'what': what, 'speed': round(float(throw.get('speed', 0.) or 0.), 1),
                'throw_id': throw_id}
        if target is not None:
            self.host_body._report(target, CONSEQUENCE_HIT,
                                   dict(fact, taken=True, peer_uuid=source_uuid))
        else:
            feel = getattr(self.tamagotchi_logic, 'feel_rock_hit', None)
            if callable(feel):
                feel(throw)  # the core hook may already have delivered it
            else:
                from src.throwing import feel_hit
                feel_hit(resident, what, startle=lambda source:
                         self.tamagotchi_logic.startle_squid(source=source))
        if source is not None:
            self.host_body._report(source, CONSEQUENCE_HIT,
                                   dict(fact, taken=False, peer_uuid=target_uuid))
        # Only the resident's OWN encounter is recorded here. A visitor
        # records its experience at home, never in a surrogate host brain.
        peer = source if target is None else (target if source_uuid == str(resident.uuid) else None)
        if peer is not None:
            session = self.open_encounters.get(peer.uuid)
            if session is None:
                session = EncounterSession(peer.identity, drive_snapshot(resident))
                self.open_encounters[peer.uuid] = session
            session.note_hit(taken=target is None, what=what)
        elif target is None and identity is not None:
            # A rock remains physical after its thrower has left. Keep this
            # later impact against its source; do not resurrect a visit.
            session = EncounterSession(identity, drive_snapshot(resident))
            session.note_hit(taken=True, what=what)
            record = session.close(drives=drive_snapshot(resident))
            if self.peer_ledger is not None:
                self.peer_ledger.record(record)
        return True

    def handle_gamete(self, node=None, message=None, addr=None, **_kw) -> bool:
        """A visitor has sent its half of the hatchling's weights.

        Kept only for this tank's own egg, from that very mating, from the
        squid this resident mated with - and once (Lifecycle.add_genes).
        """
        from .remote_protocol import Gamete
        payload = (message or {}).get('payload') if isinstance(message, dict) else None
        try:
            gamete = Gamete.from_payload(payload)
        except ProtocolError as exc:
            self.logger.warning(f"Rejected a gamete: {exc}")
            return False
        actor = next((a for a in (self.host_body.visitors.values() if self.host_body else [])
                      if a.visit_id == gamete.visit_id), None)
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        lifecycle = getattr(squid, 'lifecycle', None)
        if actor is None or lifecycle is None or lifecycle.mating_id != gamete.mating_id \
                or lifecycle.mate_uuid != actor.uuid or not self._from_visitor(actor, message or {}):
            return False
        keep = getattr(self.tamagotchi_logic, 'add_mate_genes', None)
        if not callable(keep) or not keep(gamete.mating_id, actor.identity.name, gamete.genes):
            return False
        self.logger.info(f"Kept {actor.identity}'s half of the egg's weights "
                         f"({len(gamete.genes)} synapses)")
        return True

    def show_mating_heart(self, actor) -> bool:
        """A mating here: draw ONE beating heart over the pair.

        Called once the mating is recorded, so the heart only ever marks a
        mating this tank kept. A drawing and nothing else, like the fight
        cloud.
        """
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        show = getattr(self.entity_manager, 'show_mating_heart', None)
        if squid is None or not callable(show):
            return False
        width = float(getattr(squid, 'squid_width', 0.0))
        height = float(getattr(squid, 'squid_height', 0.0))
        rx = float(getattr(squid, 'squid_x', 0.0)) + width / 2
        ry = float(getattr(squid, 'squid_y', 0.0)) + height / 2
        # The visitor where it is drawn, or where its body is if not drawn yet.
        node_id = self.visit_node_ids.get(actor.uuid)
        remote = getattr(self.entity_manager, 'remote_squids', None) or {}
        visual = (remote.get(node_id) or {}).get('visual')
        if visual is not None and visual.scene() is not None:
            centre = visual.sceneBoundingRect().center()
            vx, vy = centre.x(), centre.y()
        else:
            vx, vy = actor.x + width / 2, actor.y + height / 2
        return show(actor.uuid, (rx + vx) / 2, (ry + vy) / 2)

    def _resident_swim_frame(self):
        """The frame the resident is drawn with (0 or 1): visitors swim on
        the other one (RemoteEntityManager._swim)."""
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        return getattr(squid, 'current_frame', None)

    def handle_resident_died(self, **kwargs) -> None:
        """This tank's resident has died. End every visit to it.

        Visitors go home with an ordinary visit_end, their encounters are
        written down, and nothing is left pointing at a squid that is about
        to be replaced by its hatchling.
        """
        if self.host_body is not None:
            for actor in list(self.host_body.visitors.values()):
                self.end_visit_as_host(actor, reason=END_EJECTED)
        # It may have died while away visiting: its own visit ends too.
        if self.visitor_mind is not None and self.visitor_mind.perception.away:
            self.visitor_mind.end_visit(reason='departed', notify=True)
        for peer_uuid in list(self.open_encounters):
            self.close_encounter(peer_uuid)
        self.conspecific_view.clear()

    def _resident_is_dead(self) -> bool:
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        lifecycle = getattr(squid, 'lifecycle', None)
        return bool(lifecycle is not None and lifecycle.is_dead)

    #: Two squid this close, with a contest between them, are about to fight.
    FIGHT_CLOUD_RANGE = 250.0
    #: After a fight starts, the same pair cannot start another for this long.
    #: Two squid still face to face are otherwise just in contact - which is
    #: where a mating can happen. The same pause the mobile game uses.
    FIGHT_COOLDOWN = 25.0

    def show_fight_cloud(self, peer_uuid: str) -> bool:
        """A contest has broken out here: draw ONE cloud over the pair.

        Called by ConspecificView.on_contest, on the thread that resolved the
        contest - the visitor's intent being applied, or the resident's own
        actuator - so the drawing happens on Qt's thread. Only when the two
        squid are both in this tank and close; a contest over an object from
        across the tank is not a fight.
        """
        if not peer_uuid or self.entity_manager is None:
            return False
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        presence = self.conspecific_view.presences.get(peer_uuid)
        if squid is None or presence is None:
            return False
        if getattr(squid, 'is_transitioning', False):
            return False            # the resident is away; nobody to fight here
        # A contact or a contest is not a fight. One squid has to start it:
        # the one whose own aggression neuron is the more aggro, if it is
        # more aggro than placid (src/fighting.py). Neither? They are just
        # in contact - playing, competing, perhaps mating.
        start = self._who_starts_a_fight(peer_uuid)
        if start is None:
            return False
        now = self.host_body.clock() if self.host_body is not None else time.time()
        if now < self._fight_cooldown_until.get(peer_uuid, 0.0):
            return False
        rx = float(getattr(squid, 'squid_x', 0.0)) + float(getattr(squid, 'squid_width', 0.0)) / 2
        ry = float(getattr(squid, 'squid_y', 0.0)) + float(getattr(squid, 'squid_height', 0.0)) / 2
        if math.hypot(presence.x - rx, presence.y - ry) > self.FIGHT_CLOUD_RANGE:
            return False
        sequence = getattr(self.entity_manager, 'start_fight_sequence', None)
        actor = self.host_body.visitor(peer_uuid) if self.host_body is not None else None
        if callable(sequence) and actor is not None:
            already_busy = actor.body_busy_until > self.host_body.clock()
            fight_id = str(uuid.uuid4())
            # A fight over an object opens with the object flashing dark red
            # (RemoteEntityManager.CONTEST_LEAD_MS) before the bodies close in.
            contested = getattr(presence, 'contested_item', None)
            lead = getattr(self.entity_manager, 'CONTEST_LEAD_MS', 0) / 1000.0 \
                if contested is not None else 0.0
            started = sequence(peer_uuid, self.visit_node_ids.get(peer_uuid), squid, actor,
                               on_finished=lambda: self.resolve_fight(actor, fight_id),
                               contested=contested)
            if started and not already_busy:
                self._fight_starts[fight_id] = start
                actor.body_busy_until = self.host_body.clock() + lead + 3.2
                self._fight_cooldown_until[peer_uuid] = now + self.FIGHT_COOLDOWN
            return started
        shown = self.entity_manager.show_fight_cloud(
            peer_uuid, (rx + presence.x) / 2, (ry + presence.y) / 2)
        if shown:
            self._fight_cooldown_until[peer_uuid] = now + self.FIGHT_COOLDOWN
        return shown

    def _resident_brain_state(self) -> Dict[str, float]:
        brain = getattr(getattr(self.tamagotchi_logic, 'brain_window', None),
                        'brain_widget', None)
        return dict(getattr(brain, 'state', None) or {})

    def _who_starts_a_fight(self, peer_uuid: str):
        """Which squid starts a fight with the other, and why - or None.

        Read from each squid's own aggression neuron: the resident's here, the
        visitor's from its latest intent (worked out on its own machine).
        """
        actor = self.host_body.visitor(peer_uuid) if self.host_body is not None else None
        mine, why = fighting.fight_predisposition(self._resident_brain_state())
        intent = getattr(actor, 'last_intent', None)
        theirs = float(getattr(intent, 'aggression', 0.0) or 0.0)
        if max(mine, theirs) < fighting.AGGRESSION_THRESHOLD:
            return None
        if mine >= theirs:
            # What the other squid had just done, if it had just taken
            # something: not what decided the fight - its own aggression did
            # that - but what it was aggressive ABOUT, for the record.
            taken = self.conspecific_view.provocation(peer_uuid) \
                if hasattr(self.conspecific_view, 'provocation') else None
            if taken is not None:
                why = dict(why, provoked_by=taken['what'])
            return {'attacker': 'resident', 'why': why}
        return {'attacker': 'visitor', 'why': {'aggression': round(theirs, 1)}}

    def resolve_fight(self, actor, fight_id):
        """Resolve a completed scuffle once, in the host that owns its bodies.

        Not a coin flip: each side's ability - its body, its experience and
        how hard its network commits - decides it (src/fighting.py), with a
        little luck. The whole of it is recorded: who started it and why,
        both sides' abilities, the chance, the consequences.
        """
        if self.host_body is None or self.host_body.visitor(actor.uuid) is not actor:
            return False
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        stats = getattr(squid, 'statistics', None)
        if stats is None or self._resident_is_dead():
            return False
        start = self._fight_starts.pop(fight_id, None) or {'attacker': 'visitor', 'why': {}}
        resident_attacks = start['attacker'] == 'resident'
        fit, fit_why = fighting.squid_fitness(squid)
        mine = fighting.side(self._resident_brain_state(), fit, fit_why,
                             attacking=resident_attacks)
        intent = actor.last_intent
        their_commit = (getattr(intent, 'aggression', 0.0) if not resident_attacks
                        else getattr(intent, 'defence', 0.0))
        their_fit = float(getattr(intent, 'fitness', 1.0) or 0.0) if intent else 1.0
        theirs = {'role': 'defender' if resident_attacks else 'attacker',
                  'fitness': their_fit, 'commitment': round(float(their_commit or 0.0), 1),
                  'committed_by': 'defence' if resident_attacks else 'aggression',
                  'ability': fighting.fighting_ability(their_fit, their_commit or 0.0)}
        record = fighting.resolve_fight(mine, theirs)
        won = record['first_won']
        if not stats.record_fight_result(fight_id, won):
            return False
        record.update(fight_id=fight_id, opponent=actor.identity.name,
                      opponent_uuid=actor.uuid, why=start['why'],
                      consequences=fighting.apply_consequences(squid, won))
        brain = getattr(getattr(self.tamagotchi_logic, 'brain_window', None),
                        'brain_widget', None)
        for thought in fight_thoughts(record, 'first'):
            think(self.tamagotchi_logic, thought)
        if brain is not None:
            record['aggression_rose'] = fighting.scar(
                brain, won, f"{'won' if won else 'lost'} a fight with {actor.identity.name}")
        remember_fight(getattr(squid, 'memory_manager', None), record, me='first')
        session = self.open_encounters.get(actor.uuid)
        if session is not None:
            session.note_fight(won)       # remembered against that individual
        self.announce_fight(won)
        for _ in range(3):
            self.host_body._report(actor, CONSEQUENCE_FIGHT, {
                'fight_id': fight_id, 'won': not won,
                'you_started': not resident_attacks,
                'chance': round(1.0 - record['first_chance'], 3),
                'their_ability': mine['ability'], 'your_ability': theirs['ability']})
        message = f"{squid.name}: {fighting.describe(record, 'first')}"
        if hasattr(self.tamagotchi_logic, 'show_message'):
            self.tamagotchi_logic.show_message(message)
        return True

    def announce_fight(self, won: bool) -> None:
        """This tank's squid has fought, as host or as visitor. Once per fight.

        Lets other plugins (achievements) count it; changes nothing here.
        """
        if self.plugin_manager is None:
            return
        self.plugin_manager.trigger_hook(
            "on_fight", tamagotchi_logic=self.tamagotchi_logic,
            squid=getattr(self.tamagotchi_logic, 'squid', None), won=bool(won))

    def shutdown(self) -> None:
        """Called by PluginManager.unload_plugin, e.g. on New Game.

        There was no shutdown, so unloading the plugin left its socket open,
        its listener and sync threads running, and any visit in progress
        pointing at a squid that had been replaced. Disabling is the one path
        that already ends visits on both sides and closes the node.
        """
        if self.logger is None or not self.is_setup:
            return
        self.disable()

    def _resident_is_away(self) -> bool:
        """Is this tank's own squid out visiting another tank?"""
        mind = getattr(self, 'visitor_mind', None)
        return bool(mind is not None and getattr(mind.perception, 'away', False))

    def update_encounters(self) -> None:
        """Open, feed and close encounters. Called on the sync tick.

        This does not decide anything. It notices that another squid is
        present, records what this squid did while it was, and writes down how
        the drives moved - which is the evidence the existing learning systems
        already work from.
        """
        if not self.tamagotchi_logic or self.peer_ledger is None:
            return
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        if squid is None:
            return

        now = time.time()
        self.conspecific_view.prune(now)
        drives = drive_snapshot(squid)
        action = getattr(squid, 'status', '') or ''

        # Anything the actuator did since the last tick belongs to whichever
        # encounter is open with that peer.
        for contest in self.conspecific_view.drain_contests():
            session = self.open_encounters.get(contest.get('peer_uuid', ''))
            if session is None or not contest.get('taken'):
                continue
            # Which way the object went is the whole difference between a good
            # encounter and a bad one, and it is an objective fact about the
            # tank rather than an interpretation of it.
            if contest.get('by') == 'peer':
                session.note_item_lost()
            else:
                session.note_item_taken()

        # A squid that is out visiting is not in its own tank. Whoever is in
        # that tank is not with it, and nothing that happens there is its
        # experience: it opens no encounter, and one it was in ended when it
        # swam out. (It used to go on "meeting" a visitor to its empty tank,
        # and came to remember an encounter with a squid it had never seen.)
        away = self._resident_is_away()
        present = {}
        for presence in self.conspecific_view.presences.values():
            if away or now - presence.last_update > 3.0:
                continue
            present[presence.uuid] = presence
        if away:
            for uuid_key in list(self.open_encounters):
                self.close_encounter(uuid_key, drives, now)

        self._perceive_visitors(squid, present)

        for uuid_key, presence in present.items():
            session = self.open_encounters.get(uuid_key)
            if session is None:
                summary = self.peer_ledger.summary(uuid_key)
                session = EncounterSession(
                    presence.identity, drives,
                    first_meeting=(summary.encounters == 0), now=now)
                self.open_encounters[uuid_key] = session
                self.logger.info(
                    f"Encounter opened with {presence.identity} "
                    f"(first meeting: {session.first_meeting})")
            proximity = max(0.0, 100.0 - presence.distance / 4.0)
            session.observe(drives=drives, action=action,
                            peer_action=presence.status,
                            proximity=proximity, visible=True, now=now)

        for uuid_key, session in list(self.open_encounters.items()):
            if not session.should_close(now):
                continue
            # Closed on its own terms, which includes a visitor that has been
            # here longer than MAX_ENCOUNTER_DURATION. A peer that is STILL
            # present simply starts a fresh encounter on the next tick, so a
            # squid that shares its tank for an hour accumulates experiences
            # rather than one enormous unwritten one.
            self.close_encounter(uuid_key, drives, now)

    def visit_destination(self, now: float | None = None) -> str:
        """The aquarium a squid venturing out asks to visit: the one heard
        most recently, if any was heard within venturing.HEARD_WITHIN."""
        from src.venturing import HEARD_WITHIN
        now = time.time() if now is None else now
        heard = {node: at for node, at in self._peers_last_heard.items()
                 if now - at <= HEARD_WITHIN}
        return max(heard, key=heard.get) if heard else ''

    def address_exit(self, exit_data: Dict[str, Any]) -> bool:
        """Address a departure to one host (exit_data['to']).

        A squid_exit is multicast, and every host used to admit whatever it
        heard: with three tanks or more, one squid got a body in two of them.
        Now only the host it names takes it in, and only that host's answer is
        taken (handle_visit_response). False when no aquarium is nearby.
        """
        destination = self.visit_destination()
        if not destination:
            return False
        exit_data['to'] = destination
        self._asked_to_visit = destination
        return True

    def _perceive_aquariums(self, now: float | None = None) -> None:
        """Whether another aquarium is nearby: a peer heard on the network
        lately (src/venturing.py). The first time, the squid grows the sense
        for it (aquarium_nearby); whether it then ventures out is its own."""
        from src.venturing import peer_heard
        brain = getattr(getattr(self.tamagotchi_logic, 'brain_window', None),
                        'brain_widget', None)
        if hasattr(brain, 'perceive'):
            brain.perceive('aquarium_heard',
                           peer_heard(self._peers_last_heard,
                                      time.time() if now is None else now))

    def _perceive_visitors(self, squid, present) -> None:
        """What the resident's own senses make of the squid in its tank.

        Whether it sees one, and how close, is its vision's (TamagotchiLogic).
        Who it is looking at - the nearest visitor in its view cone - and
        what it remembers of that individual comes from here, from its own
        memory; so does feeling a scuffle it is in.
        """
        brain = getattr(getattr(self.tamagotchi_logic, 'brain_window', None),
                        'brain_widget', None)
        if not hasattr(brain, 'perceive'):
            return
        looked_at = ''
        if not getattr(squid, 'is_transitioning', False) and present:
            half_w = float(getattr(squid, 'squid_width', 0.0)) / 2
            half_h = float(getattr(squid, 'squid_height', 0.0)) / 2
            cx = float(getattr(squid, 'squid_x', 0.0)) + half_w
            cy = float(getattr(squid, 'squid_y', 0.0)) + half_h
            angle = float(getattr(squid, 'current_view_angle', 0.0))
            ui = getattr(self.tamagotchi_logic, 'user_interface', None)
            reach = math.hypot(float(getattr(ui, 'window_width', 1280)),
                               float(getattr(ui, 'window_height', 900)))
            in_view = [p for p in present.values()
                       if in_view_cone(cx, cy, angle, VIEW_CONE_ANGLE, reach,
                                       p.x + half_w, p.y + half_h)]
            if in_view:
                looked_at = min(in_view, key=lambda p: math.hypot(
                    p.x + half_w - cx, p.y + half_h - cy)).uuid
        perceive_recognition(brain, self.peer_ledger, looked_at)
        clock = self.host_body.clock() if self.host_body is not None else time.time()
        fighting = self.host_body is not None and any(
            clock < actor.body_busy_until for actor in self.host_body.visitors.values())
        brain.perceive('in_fight', 100.0 if fighting else 0.0)

    def close_encounter(self, peer_uuid: str, drives: Dict[str, float] | None = None,
                        now: float | None = None) -> None:
        """Finish an encounter and file it as an experience."""
        session = self.open_encounters.pop(peer_uuid, None)
        if session is None:
            return
        squid = getattr(self.tamagotchi_logic, 'squid', None)
        if drives is None:
            drives = drive_snapshot(squid)
        if not session.is_memorable(now):
            self.logger.debug(f"Encounter with {session.peer} too brief to remember.")
            return
        record = session.close(drives=drives, now=now,
                               related_neurons=list(self._active_encounter_neurons()))
        if self.peer_ledger.record(record):
            self.logger.info(f"Encounter remembered: {record.describe()}")
            self.peer_ledger.count_first_meeting(getattr(squid, 'statistics', None))
            # How it went moves how the squid meets ANY squid, strangers too
            # (src/social_learning.py), recorded on each synapse it moves.
            from src.social_learning import learn_from_encounter
            brain = getattr(getattr(self.tamagotchi_logic, 'brain_window', None),
                            'brain_widget', None)
            if brain is not None and hasattr(brain, 'apply_weight_change'):
                learn_from_encounter(brain, record.valence, record.outcome, record.peer.name)
            if hasattr(self.tamagotchi_logic, 'show_message'):
                self.tamagotchi_logic.show_message(
                    f"Your squid remembers a {record.outcome} encounter with {record.peer.name}.")

    def perceive_remote_squid(self, remote_node_id: str, squid_data: Dict) -> bool:
        """Tell the local squid's senses where another squid is.

        Position only, plus who it is and what it is visibly doing. Nothing
        about the other squid's brain crosses this line, because nothing about
        it needs to: the local squid can see a squid, not its intentions.
        """
        if not squid_data or self.peer_ledger is None:
            return False
        local_squid = getattr(self.tamagotchi_logic, 'squid', None)
        if local_squid is None:
            return False

        identity = self.peer_identities.get(remote_node_id)
        if identity is None:
            identity = SquidIdentity.from_payload(squid_data.get('identity') or {})
            if identity is None:
                # No usable identity: still perceptible as A squid, but not
                # recognisable as a PARTICULAR one, so it gets a per-node
                # stand-in that will never match a remembered individual.
                return False
            self.peer_identities[remote_node_id] = identity

        try:
            peer_x = float(squid_data.get('x', 0.0))
            peer_y = float(squid_data.get('y', 0.0))
        except (TypeError, ValueError):
            return False

        self.conspecific_view.observe_peer(
            identity,
            x=peer_x, y=peer_y,
            observer_x=getattr(local_squid, 'squid_x', 0.0),
            observer_y=getattr(local_squid, 'squid_y', 0.0),
            facing=getattr(local_squid, 'squid_direction', 'right'),
            status=str(squid_data.get('status', ''))[:32],
        )
        return True

    def _active_encounter_neurons(self) -> List[str]:
        """The neurons involved in having this encounter, if they were active.

        Stored on the memory as related_neurons, which the Memory tab already
        knows how to show, so an encounter memory can point at the structure
        that was involved in having it: the social senses and neurons the
        squid grew.
        """
        brain_window = getattr(self.tamagotchi_logic, 'brain_window', None)
        return active_social_neurons(getattr(brain_window, 'brain_widget', None))


    def handle_squid_interaction(self, local_squid, remote_node_id, remote_squid_data):
        """Handles interactions between the local squid and a detected remote squid."""
        if not self.logger: return
        if not local_squid or not remote_squid_data or not self.tamagotchi_logic: return
        local_pos = (local_squid.squid_x, local_squid.squid_y)
        remote_pos = (remote_squid_data.get('x',0.0), remote_squid_data.get('y',0.0))
        distance = math.hypot(local_pos[0] - remote_pos[0], local_pos[1] - remote_pos[1])
        interaction_distance_threshold = 80 # Example threshold
        if distance < interaction_distance_threshold:
            if hasattr(local_squid, 'memory_manager') and hasattr(local_squid.memory_manager, 'add_short_term_memory'):
                local_squid.memory_manager.add_short_term_memory(
                    category='social', event_type='squid_meeting',
                    description=f"Met squid {remote_node_id[-6:]} from another tank.",
                    importance=5
                )
            self.attempt_gift_exchange(local_squid, remote_node_id)

    def attempt_gift_exchange(self, local_squid, remote_node_id: str):
        """Allows squids to exchange a random decoration item if conditions are met."""
        if not self.logger: return False
        if random.random() > 0.15: return False # 15% chance
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return False
        ui = self.tamagotchi_logic.user_interface
        local_decorations = [
            item for item in ui.scene.items()
            if isinstance(item, QtWidgets.QGraphicsPixmapItem) and
               getattr(item, 'category', '') == 'decoration' and
               item.isVisible() and not getattr(item, 'is_foreign', False) and # Not already from remote
               not getattr(item, 'is_gift_from_remote', False) # Not a gift they received
        ]
        if not local_decorations: return False
        gift_to_send_away = random.choice(local_decorations)
        
        # Simulate receiving a gift (create a new decoration)
        received_gift_item = self.create_gift_decoration(remote_node_id)
        
        if received_gift_item: # If a gift was successfully created for the local scene
            # Make the local squid's chosen decoration disappear (sent away)
            gift_to_send_away.setVisible(False)
            # Optionally, remove it from the scene after a delay or permanently
            QtCore.QTimer.singleShot(15000, lambda item=gift_to_send_away: self._remove_gifted_item_from_scene(item))

            if hasattr(local_squid, 'memory_manager'):
                local_squid.memory_manager.add_short_term_memory(
                    'social', 'decoration_exchange',
                    f"Exchanged decorations with squid {remote_node_id[-6:]}!", importance=7
                )
            if hasattr(self.tamagotchi_logic, 'show_message'):
                self.tamagotchi_logic.show_message(f"🎁 Your squid exchanged gifts with {remote_node_id[-6:]}!")
            return True
        return False

    def _remove_gifted_item_from_scene(self, item_to_remove):
        """Safely removes an item from the scene if it's still present."""
        if not self.logger: return
        if item_to_remove and self.tamagotchi_logic and hasattr(self.tamagotchi_logic, 'user_interface'):
            scene = self.tamagotchi_logic.user_interface.scene
            if item_to_remove in scene.items():
                scene.removeItem(item_to_remove)
                if self.debug_mode: self.logger.debug(f"Removed gifted item '{getattr(item_to_remove,'filename','N/A')}' from scene.")

    def create_stolen_rocks(self, local_squid, num_rocks: int, entry_position: tuple):
        """Creates rock items in the local scene, representing rocks 'stolen' by the local squid from a remote tank."""
        if not self.logger: return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface') or num_rocks <= 0:
            return
        ui = self.tamagotchi_logic.user_interface
        scene = ui.scene
        rock_image_files = []
        search_paths = [os.path.join("images", "decoration"), "images"] # Common paths for rocks
        for path in search_paths:
            if os.path.exists(path):
                for filename in os.listdir(path):
                    if 'rock' in filename.lower() and filename.lower().endswith(('.png', '.jpg')):
                        rock_image_files.append(os.path.join(path, filename))
        
        if not rock_image_files: # Fallback if no specific rocks found
            rock_image_files.append(os.path.join("images", "rock.png")) # Assume a default rock image

        entry_x, entry_y = entry_position
        for i in range(num_rocks):
            try:
                chosen_rock_file = random.choice(rock_image_files)
                # Scatter rocks around the entry point
                angle_offset = random.uniform(-math.pi / 4, math.pi / 4) 
                angle = (i * (2 * math.pi / num_rocks)) + angle_offset 
                dist = random.uniform(60, 100) # Distance from entry point
                rock_x = entry_x + dist * math.cos(angle)
                rock_y = entry_y + dist * math.sin(angle)

                rock_pixmap = QtGui.QPixmap(chosen_rock_file)
                if rock_pixmap.isNull(): continue # Skip if image fails to load

                rock_graphics_item = None
                if hasattr(ui, 'ResizablePixmapItem'): # Check if custom item class exists
                    rock_graphics_item = ui.ResizablePixmapItem(rock_pixmap, chosen_rock_file)
                else:
                    rock_graphics_item = QtWidgets.QGraphicsPixmapItem(rock_pixmap)
                    setattr(rock_graphics_item, 'filename', chosen_rock_file) # Store filename if not ResizablePixmapItem
                
                setattr(rock_graphics_item, 'category', 'rock')
                setattr(rock_graphics_item, 'can_be_picked_up', True)
                setattr(rock_graphics_item, 'is_stolen_from_remote', True)
                setattr(rock_graphics_item, 'is_foreign', True) # Mark as foreign for tinting
                rock_graphics_item.setPos(rock_x, rock_y)
                scene.addItem(rock_graphics_item)
                self.apply_foreign_object_tint(rock_graphics_item) # Apply a visual tint

                # Simple fade-in for stolen rocks (no complex animation for static testing)
                rock_graphics_item.setOpacity(0.2) # Start slightly transparent
                # Removed QPropertyAnimation for opacity for static testing
                rock_graphics_item.setOpacity(1.0) # Make fully visible immediately


            except Exception as e:
                if self.debug_mode: self.logger.error(f"Error creating stolen rock visuals: {e}", exc_info=True)
        
        if hasattr(local_squid, 'memory_manager'):
            local_squid.memory_manager.add_short_term_memory(
                'achievement', 'rock_heist',
                f"Brought back {num_rocks} rocks from an adventure!", importance=8
            )

    def apply_foreign_object_tint(self, q_graphics_item: QtWidgets.QGraphicsPixmapItem):
        """Applies a visual tint to indicate an object is from a remote instance."""
        if not self.logger: return
        if not isinstance(q_graphics_item, QtWidgets.QGraphicsPixmapItem): return
        
        existing_effect = q_graphics_item.graphicsEffect()
        if isinstance(existing_effect, QtWidgets.QGraphicsColorizeEffect):
            # Update existing effect if it's already the right type
            existing_effect.setColor(QtGui.QColor(255, 120, 120, 200)) # Tint color (e.g., reddish)
            existing_effect.setStrength(0.3) # Tint strength
        else:
            # Create and apply new effect
            colorize_effect = QtWidgets.QGraphicsColorizeEffect()
            colorize_effect.setColor(QtGui.QColor(255, 120, 120, 200)) 
            colorize_effect.setStrength(0.3)
            q_graphics_item.setGraphicsEffect(colorize_effect)
        setattr(q_graphics_item, 'is_foreign', True) # Ensure flag is set


    def show_network_dashboard(self):
        """Displays a dialog with detailed network status and peer information."""
        if not self.logger: return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface') or not self.network_node:
            self.logger.warning("Cannot show network dashboard - UI or NetworkNode missing.")
            return

        parent_window = self.tamagotchi_logic.user_interface.window
        dashboard_dialog = QtWidgets.QDialog(parent_window)
        dashboard_dialog.setWindowTitle("Multiplayer Network Dashboard")
        dashboard_dialog.setMinimumSize(550, 450)

        main_layout = QtWidgets.QVBoxLayout(dashboard_dialog)

        # Connection Info Group
        conn_info_group = QtWidgets.QGroupBox("My Connection")
        conn_info_form = QtWidgets.QFormLayout(conn_info_group)
        node_id_label = QtWidgets.QLabel(self.network_node.node_id)
        ip_label = QtWidgets.QLabel(self.network_node.local_ip)
        status_val_label = QtWidgets.QLabel() # Will be updated
        conn_info_form.addRow("Node ID:", node_id_label)
        conn_info_form.addRow("Local IP:", ip_label)
        conn_info_form.addRow("Status:", status_val_label)
        main_layout.addWidget(conn_info_group)

        # Peers Group
        peers_group = QtWidgets.QGroupBox("Detected Peers")
        peers_layout = QtWidgets.QVBoxLayout(peers_group)
        peers_table_widget = QtWidgets.QTableWidget()
        peers_table_widget.setColumnCount(4)
        peers_table_widget.setHorizontalHeaderLabels(["Node ID", "IP Address", "Last Seen", "Status"])
        peers_table_widget.horizontalHeader().setStretchLastSection(True)
        peers_table_widget.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        peers_table_widget.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        peers_layout.addWidget(peers_table_widget)
        main_layout.addWidget(peers_group)
        
        # Network Stats Group (Conceptual)
        stats_group = QtWidgets.QGroupBox("Network Statistics (Conceptual)")
        stats_form = QtWidgets.QFormLayout(stats_group)
        # These read the real counters now. Both rows used to name attributes
        # NetworkNode has never had, so they showed "N/A" - and an instance
        # that was sending into a group it never listened to looked exactly
        # like a healthy one.
        sent_label = QtWidgets.QLabel("0")
        received_label = QtWidgets.QLabel("0")
        listening_label = QtWidgets.QLabel("unknown")
        stats_form.addRow("Messages Sent:", sent_label)
        stats_form.addRow("Messages Received:", received_label)
        stats_form.addRow("Listener:", listening_label)
        main_layout.addWidget(stats_group)


        def refresh_dashboard_data():
            # Update connection status
            is_connected = self.network_node.is_connected
            status_val_label.setText("Connected" if is_connected else "Disconnected")
            status_val_label.setStyleSheet("color: green; font-weight: bold;" if is_connected else "color: red; font-weight: bold;")

            # Traffic, so "am I actually hearing anything" is answerable at a
            # glance. Received sitting at 0 while Sent climbs means this
            # instance is talking and not listening.
            node = self.network_node
            sent_label.setText(str(getattr(node, 'messages_sent', 0)))
            received_label.setText(str(getattr(node, 'messages_received', 0)))
            if node is not None and node.is_listening():
                listening_label.setText("running")
                listening_label.setStyleSheet("color: green;")
            else:
                listening_label.setText("NOT RUNNING - no peer can be seen")
                listening_label.setStyleSheet("color: red; font-weight: bold;")

            # Update peers table
            peers_table_widget.setRowCount(0) # Clear table
            if self.network_node: # Check if network_node still exists
                for row, (node_id, (ip, last_seen, _)) in enumerate(self.network_node.known_nodes.items()):
                    peers_table_widget.insertRow(row)
                    peers_table_widget.setItem(row, 0, QtWidgets.QTableWidgetItem(node_id))
                    peers_table_widget.setItem(row, 1, QtWidgets.QTableWidgetItem(ip))
                    time_delta_secs = time.time() - last_seen
                    time_ago_str = f"{int(time_delta_secs)}s ago"
                    peers_table_widget.setItem(row, 2, QtWidgets.QTableWidgetItem(time_ago_str))
                    
                    peer_status_str = "Active" if time_delta_secs < 20 else "Inactive" # Example threshold
                    status_cell_item = QtWidgets.QTableWidgetItem(peer_status_str)
                    status_cell_item.setForeground(QtGui.QBrush(QtGui.QColor("green" if peer_status_str == "Active" else "gray")))
                    peers_table_widget.setItem(row, 3, status_cell_item)
            peers_table_widget.resizeColumnsToContents()
        
        refresh_dashboard_data() # Initial population

        # Buttons
        button_box = QtWidgets.QDialogButtonBox()
        refresh_btn = button_box.addButton("Refresh", QtWidgets.QDialogButtonBox.ActionRole)
        close_btn = button_box.addButton(QtWidgets.QDialogButtonBox.Close)
        refresh_btn.clicked.connect(refresh_dashboard_data)
        close_btn.clicked.connect(dashboard_dialog.accept)
        main_layout.addWidget(button_box)

        dashboard_dialog.exec_()


    def initialize_status_ui(self):
        """Initializes UI components for displaying multiplayer status."""
        if not self.logger: return
        try:
            if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'):
                self.logger.warning("Status UI cannot be initialized - user_interface not found.")
                return

            ui = self.tamagotchi_logic.user_interface
            try:
                from plugins.multiplayer.multiplayer_status_widget import MultiplayerStatusWidget
                if not hasattr(ui, '_mp_status_widget_instance_'): # Create if not exists
                    ui._mp_status_widget_instance_ = MultiplayerStatusWidget(ui.window)
                    # Position the widget (example: top-right corner)
                    ui._mp_status_widget_instance_.move(
                        ui.window.width() - ui._mp_status_widget_instance_.width() - 15, 15
                    )
                    ui._mp_status_widget_instance_.hide() # Initially hidden
                
                self.status_widget = ui._mp_status_widget_instance_
                if self.network_node and hasattr(self.status_widget, 'set_network_node_reference'):
                    self.status_widget.set_network_node_reference(self.network_node)
                self.logger.info("Dedicated status widget initialized.")

            except ImportError:
                self.logger.info("MultiplayerStatusWidget not found. Will attempt fallback status bar integration.")
                self.initialize_status_bar() # Fallback
            except Exception as e_msw:
                self.logger.error(f"Error initializing MultiplayerStatusWidget: {e_msw}. Using fallback.", exc_info=True)
                self.initialize_status_bar() # Fallback

        except Exception as e:
            self.logger.error(f"Could not initialize status UI: {e}", exc_info=True)
    
    def initialize_status_bar(self): # Added stub, assuming it was missing
        """Fallback to initialize status bar component if dedicated widget fails."""
        if not self.logger: return
        self.logger.info("Attempting to initialize fallback status bar component.")
        # Implementation for status_bar initialization would go here
        # For now, just log that it's a fallback
        if self.tamagotchi_logic and hasattr(self.tamagotchi_logic, 'user_interface') and \
           hasattr(self.tamagotchi_logic.user_interface, 'statusBar'): # Example access
            self.status_bar = self.tamagotchi_logic.user_interface.statusBar()
            # Example: Add a permanent widget or label to the status bar
            # if self.status_bar and not hasattr(self, '_mp_status_label_basic'):
            #     self._mp_status_label_basic = QtWidgets.QLabel("MP: Disconnected")
            #     self.status_bar.addPermanentWidget(self._mp_status_label_basic)
            self.logger.info("Fallback status bar component obtained.")
        else:
            self.logger.warning("Fallback status bar component could not be obtained.")


    def _find_tamagotchi_logic(self, search_object, depth=0, visited_ids=None):
        """Recursively searches for an attribute named 'tamagotchi_logic'."""
        if not self.logger: return None # Should not happen if called after setup
        if visited_ids is None: visited_ids = set()
        
        if id(search_object) in visited_ids or depth > 6: # Prevent deep recursion / cycles
            return None
        visited_ids.add(id(search_object))

        # Direct check: Is the search_object itself the TamagotchiLogic instance?
        if TamagotchiLogic and isinstance(search_object, TamagotchiLogic):
            return search_object
        
        # Check for a 'tamagotchi_logic' attribute specifically
        if hasattr(search_object, 'tamagotchi_logic'):
            tl_attr = getattr(search_object, 'tamagotchi_logic')
            if TamagotchiLogic and isinstance(tl_attr, TamagotchiLogic):
                return tl_attr
        
        # Iterate through attributes if it's not a basic type or module
        try:
            for attr_name in dir(search_object):
                if attr_name.startswith('_'): continue # Skip private/magic attributes

                try:
                    attr_value = getattr(search_object, attr_name)
                    
                    # Avoid recursing into very common or problematic types
                    if attr_value is None or isinstance(attr_value, (int, str, bool, float, list, dict, set, tuple, bytes)):
                        continue
                    if inspect.ismodule(attr_value) or inspect.isbuiltin(attr_value) or inspect.isroutine(attr_value):
                        continue
                    # Be careful with Qt parent traversals to avoid excessive depth or cycles
                    if isinstance(attr_value, (QtWidgets.QWidget, QtCore.QObject)):
                         if depth > 2 and attr_name in ['parent', 'parentWidget', 'parentItem']: # Limit depth for parent attributes
                            continue
                            
                    found_logic = self._find_tamagotchi_logic(attr_value, depth + 1, visited_ids)
                    if found_logic: return found_logic
                except (AttributeError, RecursionError, TypeError, ReferenceError): # Catch errors during getattr or recursion
                    continue
        except (RecursionError, TypeError, ReferenceError): # Catch errors from dir() or initial checks
            pass # Could happen with problematic objects
            
        return None

    def _animate_remote_squid_entry(self, squid_graphics_item, status_text_item, entry_direction_str):
        """MODIFIED: Animates (or rather, just shows) the visual entry of a remote squid."""
        if not self.logger: return
        if not squid_graphics_item: return

        # Directly set opacity to full (or the plugin's setting)
        squid_graphics_item.setOpacity(self.REMOTE_SQUID_OPACITY) # REMOTE_SQUID_OPACITY is 1.0 for testing
        squid_graphics_item.setScale(1.0) # Ensure normal scale

        if squid_graphics_item.graphicsEffect(): # Remove any prior effect
            squid_graphics_item.setGraphicsEffect(None)

        if status_text_item:
            status_text_item.setOpacity(1.0) # Make status text fully visible
            if status_text_item.graphicsEffect(): # Remove any prior effect
                status_text_item.setGraphicsEffect(None)
        
        if self.debug_mode:
            self.logger.debug(f"Static display for remote squid entry: {entry_direction_str}")


    def get_opposite_direction(self, direction_str: str) -> str:
        """Returns the opposite of a given cardinal direction string."""
        opposites = {'left': 'right', 'right': 'left', 'up': 'down', 'down': 'up'}
        return opposites.get(direction_str.lower(), 'right') # Default if unknown

    def create_entry_effect(self, center_x: float, center_y: float, direction_str: str = ""):
        """Creates a visual effect at the point where a remote squid enters the scene.
           MODIFIED: This effect will be static or very simple for testing."""
        if not self.logger: return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return
        scene = self.tamagotchi_logic.user_interface.scene

        # Simplified static indicator (e.g., a small, briefly visible circle or text)
        # For testing, we can even skip this visual flourish if the goal is just to see the squid.
        if self.debug_mode:
            self.logger.debug(f"Skipping dynamic entry effect for static testing at ({center_x},{center_y}).")
        
        # If you still want a minimal static cue:
        # arrival_text_str = "New Visitor"
        # arrival_text_item = scene.addText(arrival_text_str)
        # arrival_font = QtGui.QFont("Fio UI", 10, QtGui.QFont.Bold)
        # arrival_text_item.setFont(arrival_font)
        # text_metrics = QtGui.QFontMetrics(arrival_font)
        # text_rect = text_metrics.boundingRect(arrival_text_str)
        # arrival_text_item.setDefaultTextColor(QtGui.QColor(255, 215, 0)) # Gold
        # arrival_text_item.setPos(center_x - text_rect.width() / 2, center_y - 60) # Position above entry
        # arrival_text_item.setZValue(100)
        # arrival_text_item.setVisible(True)
        # # Timer to remove it after a short period if desired, or let it persist.
        # QtCore.QTimer.singleShot(3000, lambda: scene.removeItem(arrival_text_item) if arrival_text_item.scene() else None)

    def _setup_controller_immediately(self, node_id: str, squid_initial_data: Dict):
        """Creates and initializes a RemoteSquidController."""
        if not self.logger: return
        try:
            # from plugins.multiplayer.squid_multiplayer_autopilot import RemoteSquidController # Already at top
            pass # Ensure it's imported
        except ImportError:
            if self.debug_mode: self.logger.error("RemoteSquidController module not found. Remote squids will not be autonomous.")
            return

        if node_id in self.remote_squid_controllers:
            if self.debug_mode: self.logger.debug(f"Controller for squid {node_id[-6:]} already exists. Updating its data.")
            # Ensure squid_data includes x,y if updating position via controller
            self.remote_squid_controllers[node_id].squid_data.update(squid_initial_data)
            # Potentially trigger a state re-evaluation in the controller if data changed significantly
            # self.remote_squid_controllers[node_id].evaluate_state() # If such a method exists
            return

        if self.debug_mode: self.logger.info(f"Creating autopilot controller for remote squid {node_id[-6:]}.")
        try:
            controller_instance = RemoteSquidController(
                squid_data=squid_initial_data, # This now contains x,y from entry_details if available
                scene=self.tamagotchi_logic.user_interface.scene,
                plugin_instance=self, # Pass self (MultiplayerPlugin instance)
                debug_mode=self.debug_mode,
                remote_entity_manager=self.entity_manager # Pass the entity manager
            )
            self.remote_squid_controllers[node_id] = controller_instance
            if self.debug_mode: self.logger.info(f"Controller for {node_id[-6:]} created. Initial state: {getattr(controller_instance, 'state', 'N/A')}")
        except Exception as e_create:
            self.logger.error(f"Failed to create RemoteSquidController for {node_id[-6:]}: {e_create}", exc_info=True)
            return
            
        # Ensure the controller update timer is running
        if self.controller_update_timer and not self.controller_update_timer.isActive():
            self.controller_update_timer.start()
            if self.debug_mode: self.logger.debug("Restarted controller update timer.")


    def handle_squid_exit_message(self, node: Any, message: Dict, addr: tuple):
        """
        We just received a 'squid_exit' multicast.
        Draw the giant exit-arrow and then create / update the remote squid visual.
        """
        # ----- basic sanity / logging -----
        node_id_for_print = (getattr(self, 'config_manager', None) and
                            getattr(self.config_manager, 'get_node_id', None) and
                            self.config_manager.get_node_id()) or \
                            (self.network_node and self.network_node.node_id) or "UnknownNode_HandleExit"

        if self.debug_mode:
            print(f"DEBUG_STEP_1: Node {node_id_for_print} - handle_squid_exit_message CALLED. "
                f"Message type: {message.get('type')}")

        if not self.logger:
            print("MPPluginLogic ERRA: Logger not available in handle_squid_exit_message")
            return False

        try:
            self.logger.info(f"MY NODE ID {self.network_node.node_id if self.network_node else 'Unknown'} - "
                            f"Received squid_exit message: {message} from {addr}")

            exit_payload_outer = message.get('payload', {})
            exit_payload_inner = exit_payload_outer.get('payload')  # actual exit_data
            if not exit_payload_inner:
                self.logger.warning("squid_exit message missing nested 'payload' key.")
                return False

            source_node_id = exit_payload_inner.get('node_id')
            if not source_node_id:
                self.logger.warning("squid_exit inner payload missing 'node_id'.")
                return False

            # ignore our own broadcast
            if self.network_node and source_node_id == self.network_node.node_id:
                self.logger.debug(f"Ignoring own squid_exit broadcast for {source_node_id}.")
                return False
            # ...and one addressed to another tank (address_exit). Without
            # 'to' (an older client) any host that hears it may answer.
            addressed_to = exit_payload_inner.get('to')
            if addressed_to and self.network_node and addressed_to != self.network_node.node_id:
                self.logger.debug(f"squid_exit from {source_node_id} is for {addressed_to}.")
                return False

            # ---------- HOST CONSENT ----------
            # Entry used to be unconditional: any squid_exit on the multicast
            # group put a visitor in the tank. The host decides now, and a
            # refusal is where the visit ends - no body is created, so a
            # refused visitor cannot enter.
            visitor_identity = SquidIdentity.from_payload(
                exit_payload_inner.get('identity') or {})
            # Already here, from that same tank: its home did not hear the
            # answer and is asking again. Say yes again - and nothing else.
            # Admitting it a second time gave it a second visit, and its
            # home went on following the first.
            visitor_uuid = getattr(visitor_identity, 'uuid', '') or ''
            if (visitor_uuid and self.host_body is not None
                    and visitor_uuid in self.host_body.visitors
                    and self.visit_node_ids.get(visitor_uuid) == source_node_id):
                if self.network_node:
                    self.network_node.send_message('visit_response', {
                        'accepted': True, 'reason': REASON_ACCEPTED,
                        'peer_uuid': visitor_uuid, 'to': source_node_id})
                return True
            current = len(self.host_body.visitors) if self.host_body else 0
            if self._resident_is_dead():
                # Nobody to visit: the tank is waiting for its egg to hatch.
                decision = ConsentDecision(
                    False, REASON_CLOSED,
                    getattr(visitor_identity, 'uuid', '') or '')
            else:
                decision = self.consent_policy.evaluate(
                    visitor_identity, current_visitors=current)
            if not decision.accepted:
                self.logger.info(
                    f"Refused entry to {visitor_identity or source_node_id}: {decision.reason}")
                if self.network_node:
                    # Addressed to the node too: a refusal for an identity it
                    # could not read has no uuid to address, and was ignored -
                    # the squid kept asking every few seconds.
                    self.network_node.send_message(
                        'visit_response', dict(decision.to_payload(), to=source_node_id))
                return False
            self.peer_identities[source_node_id] = visitor_identity
            if self.network_node:
                self.network_node.send_message(
                    'visit_response', dict(decision.to_payload(), to=source_node_id))

            # ========== NEW: SHOW THE BIG EXIT ARROW ==========
            exit_dir = exit_payload_inner.get('direction', 'right')
            if self.debug_mode:
                self.logger.debug(f"Showing exit arrow for direction: {exit_dir}")
            self._show_exit_arrow(exit_dir)
            # ===================================================

            # create / update the remote squid visual
            if self.entity_manager:
                update_success = self.entity_manager.update_remote_squid(
                    source_node_id, exit_payload_inner, is_new_arrival=True
                )
                if update_success and self.host_body is not None:
                    # A BODY, not a brain. The visitor is given a position in
                    # this tank and nothing that decides what to do with it -
                    # that stays on the visitor's own machine, and arrives as
                    # action intents. Before Stage 1 this built a
                    # RemoteSquidController: a four-state policy running here,
                    # standing in for a brain that was running perfectly well
                    # somewhere else. Nothing stands in for it now.
                    entry_details = self.entity_manager.get_last_calculated_entry_details(source_node_id)
                    entry_x, entry_y = self.calculate_entry_position(exit_dir)
                    if entry_details:
                        entry_x, entry_y = entry_details['entry_pos']

                    visit_id = new_visit_id(
                        str(getattr(self.local_identity, 'uuid', '')),
                        visitor_identity.uuid)
                    actor = self.host_body.admit(visitor_identity, visit_id,
                                                 entry_x, entry_y)
                    self.visit_node_ids[visitor_identity.uuid] = source_node_id
                    # A squid appearing in the tank catches the resident's
                    # eye: its view cone swings onto the newcomer, so it is
                    # seen (or not) through vision like anything else.
                    resident = getattr(self.tamagotchi_logic, 'squid', None)
                    visual = getattr(self.entity_manager, 'remote_squids', {}).get(
                        source_node_id, {}).get('visual')
                    if visual is not None:
                        # Who that drawn squid is, for aiming at it and for a
                        # rock that strikes it (src/interactions.py).
                        visual.squid_name = visitor_identity.name
                        visual.peer_uuid = visitor_identity.uuid
                    if hasattr(resident, 'notice'):
                        resident.notice(visual)
                    # The squid this resident mated with is back. Tell it
                    # again, in case it never heard; it files the mating once.
                    lifecycle = getattr(getattr(self.tamagotchi_logic, 'squid', None),
                                        'lifecycle', None)
                    if (lifecycle is not None and lifecycle.mating_id
                            and lifecycle.mate_uuid == visitor_identity.uuid):
                        self.host_body.announce_mating(actor, lifecycle.mating_id)
                    # First frame straight away, so the visitor's brain has
                    # something to decide from without waiting a cadence.
                    self._send('perception_frame',
                               self.host_body.build_frame(actor).to_payload())
                    self.logger.info(
                        f"Visitor {visitor_identity} admitted as visit {visit_id}")
                else:
                    self.logger.warning(f"Failed to create/update remote squid {source_node_id} in entity_manager.")
            else:
                self.logger.error("Remote entity manager (self.entity_manager) not found!")

            return True

        except Exception as e:
            self.logger.error(f"Error in handle_squid_exit_message: {e}", exc_info=True)
            return False

    def _setup_controller_creation_timer(self):
        """(Fallback) Sets up a QTimer to process pending controller creations."""
        if not self.logger: return
        if self.controller_creation_timer and self.controller_creation_timer.isActive():
            return # Already running
        if not self.controller_creation_timer:
            self.controller_creation_timer = QtCore.QTimer()
            self.controller_creation_timer.timeout.connect(self._process_pending_controller_creations)
        self.controller_creation_timer.start(300) # Check every 300ms
        if self.debug_mode: self.logger.debug("Fallback controller creation timer started.")

    def _process_pending_controller_creations(self):
        """(Fallback) Processes remote squids waiting for controllers."""
        if not self.logger: return
        if not hasattr(self, 'pending_controller_creations') or not self.pending_controller_creations:
            return

        items_to_process = list(self.pending_controller_creations) # Copy for safe iteration
        self.pending_controller_creations.clear() # Clear original list

        for creation_task in items_to_process:
            node_id = creation_task.get('node_id')
            squid_data = creation_task.get('squid_data')
            if not node_id or not squid_data: continue

            if node_id not in self.remote_squid_controllers:
                if self.debug_mode: self.logger.debug(f"Fallback: Creating controller for squid {node_id[-6:]}.")
                self._setup_controller_immediately(node_id, squid_data)
            elif self.debug_mode:
                self.logger.debug(f"Fallback: Controller for {node_id[-6:]} already exists, skipping duplicate creation.")


    def update_remote_controllers(self):
        """Called by a QTimer to update RemoteSquidController instances."""
        if not self.logger:
            return

        # ----  TRACE  ----
        if self.debug_mode:
            print(f"TRACE ++++ MP_PLUGIN_LOGIC: update_remote_controllers METHOD ENTERED. "
                f"Num controllers: {len(self.remote_squid_controllers)} ++++")
            self.logger.info("DEBUG_MPL_UPDATE: At start of update_remote_controllers. "
                            "Current controllers: %s. Dict size: %s",
                            list(self.remote_squid_controllers.keys()),
                            len(self.remote_squid_controllers))
        # -----------------

        if not hasattr(self, 'remote_squid_controllers') or not self.remote_squid_controllers:
            return

        current_time = time.time()
        delta_time = current_time - self.last_controller_update
        if delta_time <= 0.001:
            return
        self.last_controller_update = current_time

        for node_id, controller in list(self.remote_squid_controllers.items()):
            try:
                if self.debug_mode:
                    print(f"++++ MP_PLUGIN_LOGIC: Attempting to call update() for controller {node_id[-4:]} ++++")
                controller.update(delta_time)
            except Exception as e:
                self.logger.error(f"++++ MP_PLUGIN_LOGIC: Error updating controller for {node_id[-6:]}: {e}", exc_info=True)


    def calculate_entry_position(self, entry_side_direction: str) -> tuple:
        """Calculates X,Y coordinates for a squid entering this local screen."""
        if not self.logger: return (100,100) # Default fallback
        if not self.tamagotchi_logic or not self.tamagotchi_logic.user_interface:
            return (100, 100) # Fallback if UI not available
        
        window_w = self.tamagotchi_logic.user_interface.window_width
        window_h = self.tamagotchi_logic.user_interface.window_height
        margin = 70 # How far from the edge it should appear

        if entry_side_direction == 'left':   return (margin, window_h / 2)
        elif entry_side_direction == 'right':return (window_w - margin, window_h / 2)
        elif entry_side_direction == 'up':   return (window_w / 2, margin)
        elif entry_side_direction == 'down': return (window_w / 2, window_h - margin)
        
        return (window_w / 2, window_h / 2) # Default to center if direction unknown


    def apply_remote_experiences(self, local_squid, activity_summary: Dict):
        """Applies summarized experiences from a remote journey to the local squid."""
        if not self.logger: return
        if not local_squid or not activity_summary: return

        food_eaten = activity_summary.get('food_eaten', 0)
        rocks_interacted = activity_summary.get('rock_interactions', 0)
        rocks_brought_back = activity_summary.get('rocks_stolen', 0)
        time_away_seconds = activity_summary.get('time_away', 0)
        time_str = f"{int(time_away_seconds/60)}m {int(time_away_seconds%60)}s"
        
        journey_desc = f"Returned from a {time_str} journey to another tank. "

        if hasattr(local_squid, 'memory_manager'):
            mm = local_squid.memory_manager
            if food_eaten > 0:
                journey_desc += f"Ate {food_eaten} snacks there. "
                local_squid.hunger = max(0, local_squid.hunger - 10 * food_eaten) # Reduce hunger
                mm.add_short_term_memory('travel', 'ate_on_trip', f"Found {food_eaten} yummy treats on my trip!", 5)
            if rocks_interacted > 0:
                journey_desc += f"Played with {rocks_interacted} interesting rocks. "
                local_squid.happiness = min(100, local_squid.happiness + 3 * rocks_interacted) # Increase happiness
                mm.add_short_term_memory('travel', 'played_on_trip', f"Played with {rocks_interacted} cool rocks elsewhere!", 4)
            
            mm.add_short_term_memory('travel', 'completed_journey', journey_desc, importance=7)

            if food_eaten > 1 or rocks_interacted > 3 or rocks_brought_back > 0:
                mm.add_short_term_memory('emotion', 'happy_return', "It's great to be back home after an exciting adventure!", 6)
            else:
                mm.add_short_term_memory('emotion', 'calm_return', "Returned home. It was a quiet trip.", 3)

        if hasattr(local_squid, 'curiosity'): # Reduce curiosity after travel
            local_squid.curiosity = max(0, local_squid.curiosity - 25)

    def create_exit_effect(self, center_x: float, center_y: float, direction_str: str = ""):
        """Creates a visual effect when a local squid exits the screen.
           MODIFIED: This effect will be static or very simple for testing."""
        if not self.logger: return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return
        # scene = self.tamagotchi_logic.user_interface.scene # Scene not used if no visual effects

        # Simplified static indicator (e.g., a small, briefly visible circle or text)
        if self.debug_mode:
            self.logger.debug(f"Skipping dynamic exit effect for static testing at ({center_x},{center_y}).")

    from PyQt5 import QtCore, QtGui, QtWidgets

    def _show_exit_arrow(self, exit_direction: str):
        """
        Draw a big arrow flush with the screen edge the squid just left through.
        exit_direction : 'left' | 'right' | 'up' | 'down'
        """
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'):
            return
        ui = self.tamagotchi_logic.user_interface
        scene = ui.scene
        w, h = ui.window_width, ui.window_height
        colour = QtGui.QColor(255, 200, 0, 200)   # juicy orange
        pen = QtGui.QPen(colour, 16)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        pen.setJoinStyle(QtCore.Qt.RoundJoin)

        # ---------- geometry ----------
        shaft_len = min(w, h) * 0.55          # long shaft
        head_len  = shaft_len * 0.30          # arrow-head
        shaft_wid = 24                        # visual thickness

        if exit_direction == 'left':          # leaving LEFT edge → arrow points LEFT
            shaft = QtCore.QLineF(shaft_len, h/2, 0, h/2)
            head1 = QtCore.QLineF(head_len,  h/2 - head_len*0.6, 0, h/2)
            head2 = QtCore.QLineF(head_len,  h/2 + head_len*0.6, 0, h/2)
        elif exit_direction == 'right':       # leaving RIGHT edge → arrow points RIGHT
            shaft = QtCore.QLineF(w - shaft_len, h/2, w, h/2)
            head1 = QtCore.QLineF(w - head_len,  h/2 - head_len*0.6, w, h/2)
            head2 = QtCore.QLineF(w - head_len,  h/2 + head_len*0.6, w, h/2)
        elif exit_direction == 'up':          # leaving TOP edge → arrow points UP
            shaft = QtCore.QLineF(w/2, shaft_len, w/2, 0)
            head1 = QtCore.QLineF(w/2 - head_len*0.6, head_len, w/2, 0)
            head2 = QtCore.QLineF(w/2 + head_len*0.6, head_len, w/2, 0)
        else:                                 # leaving BOTTOM edge → arrow points DOWN
            shaft = QtCore.QLineF(w/2, h - shaft_len, w/2, h)
            head1 = QtCore.QLineF(w/2 - head_len*0.6, h - head_len, w/2, h)
            head2 = QtCore.QLineF(w/2 + head_len*0.6, h - head_len, w/2, h)

        # ---------- draw ----------
        group = QtWidgets.QGraphicsItemGroup()
        group.setZValue(1000)  # on top of everything
        for line in (shaft, head1, head2):
            group.addToGroup(scene.addLine(line, pen))
        scene.addItem(group)

        # ---------- fade & self-destruct ----------
        def fade():
            opacity = group.opacity()
            if opacity > 0.01:
                group.setOpacity(max(0, opacity - 0.04))
            else:
                scene.removeItem(group)
                fade_timer.stop()
                fade_timer.deleteLater()

        # Parented to the scene: a timer only this closure referred to was
        # garbage-collected, and the arrow stayed up for good.
        fade_timer = QtCore.QTimer(scene)
        fade_timer.timeout.connect(fade)
        fade_timer.start(40)  # ~25 fps → gone in ~2 s

    def handle_squid_return(self, node: NetworkNode, message: Dict, addr: tuple):
        """Handles a 'squid_return' message for the player's own squid."""
        if not self.logger: return
        try:
            return_payload = message.get('payload', {})
            returning_node_id = return_payload.get('node_id')

            if not self.network_node or returning_node_id != self.network_node.node_id:
                if self.debug_mode:
                    expected_id = self.network_node.node_id if self.network_node else "N/A"
                    self.logger.debug(f"Squid_return message ignored. Expected node '{expected_id}', got '{returning_node_id}'.")
                return

            local_squid = self.tamagotchi_logic.squid
            if not local_squid or not local_squid.squid_item:
                if self.debug_mode: self.logger.debug("Local squid or its visual item not found for return.")
                return

            activity_summary = return_payload.get('activity_summary', {})
            entry_side = return_payload.get('return_direction', 'left') 
            entry_coords = self.calculate_entry_position(entry_side)

            local_squid.squid_x, local_squid.squid_y = entry_coords[0], entry_coords[1]
            local_squid.squid_item.setPos(local_squid.squid_x, local_squid.squid_y)
            if hasattr(local_squid, 'set_in_tank'):
                local_squid.set_in_tank(True)        # and its head icons with it
            else:
                local_squid.squid_item.setVisible(True)
            local_squid.squid_item.setOpacity(1.0)
            if local_squid.squid_item.graphicsEffect():
                local_squid.squid_item.graphicsEffect().setEnabled(False)
                local_squid.squid_item.setGraphicsEffect(None)

            self.apply_remote_experiences(local_squid, activity_summary)

            # --- MODIFICATION FOR DETAILED ITEM RECREATION ---
            carried_items_details_list = activity_summary.get('carried_items_details', [])
            num_items_brought_back = len(carried_items_details_list) # Or use 'rocks_stolen' if it reliably matches the list length

            if num_items_brought_back > 0:
                self.logger.info(f"Local squid returned carrying {num_items_brought_back} item(s). Details: {carried_items_details_list}")
                # We'll create/modify this method in the next step:
                self.recreate_carried_items_in_tank(local_squid, carried_items_details_list, entry_coords)
                
                if hasattr(self.tamagotchi_logic, 'show_message'):
                    self.tamagotchi_logic.show_message(f"Your squid returned with {num_items_brought_back} item(s) from its adventure!")
            else:
                # ... (existing message for no items stolen) ...
                if hasattr(self.tamagotchi_logic, 'show_message'):
                    journey_time_sec = activity_summary.get('time_away', 0)
                    time_str = f"{int(journey_time_sec/60)}m {int(journey_time_sec%60)}s"
                    self.tamagotchi_logic.show_message(f"Welcome back! Your squid explored for {time_str}.")
            
            local_squid.can_move = True
            if hasattr(local_squid, 'is_transitioning'): local_squid.is_transitioning = False
            local_squid.status = "just returned home"

            if self.debug_mode: self.logger.debug(f"Local squid '{getattr(local_squid,'name','')}' returned to {entry_coords} from {entry_side}. Brought back {num_items_brought_back} items.")

        except Exception as e:
            self.logger.error(f"Handling local squid's return failed: {e}", exc_info=True)

    def recreate_carried_items_in_tank(self, local_squid, carried_items_data_list: List[Dict], entry_position: tuple):
        """
        Recreates items in the local scene based on detailed data brought back by the squid.
        The first item is given to the squid to carry; subsequent items are placed in the tank.
        """
        if not self.logger:
            print("MPPluginLogic ERRA: Logger not available in recreate_carried_items_in_tank")
            return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface') or not carried_items_data_list:
            self.logger.warning("Cannot recreate carried items: TamagotchiLogic, UI, or item data missing.")
            return
        
        ui = self.tamagotchi_logic.user_interface
        scene = ui.scene
        entry_x, entry_y = entry_position

        self.logger.info(f"Recreating {len(carried_items_data_list)} item(s) brought back by squid {local_squid.name if hasattr(local_squid, 'name') else 'N/A'}.")

        item_successfully_given_to_squid_to_carry = False

        for i, item_data in enumerate(carried_items_data_list):
            try:
                original_filename = item_data.get('original_filename')
                original_category = item_data.get('original_category', 'decoration') # Default if not specified
                item_scale = item_data.get('scale', 1.0)
                # Use original_zValue if provided, otherwise default (e.g. for decorations)
                # Add a small positive bias if it's going to be carried to appear above squid if at same base Z
                item_z_value = item_data.get('zValue', 0) 


                if not original_filename:
                    self.logger.warning(f"Skipping item recreation: 'original_filename' missing in item data: {item_data}")
                    continue

                # --- Asset Path Resolution ---
                # original_filename arrives from another machine. It is used
                # ONLY to pick a file out of this installation's own asset
                # directories: resolve_local_asset takes the basename and then
                # verifies the resolved path really is inside those roots, so
                # a name like '../../etc/passwd.png' resolves to nothing.
                # This used to end with the remote value used verbatim as a
                # relative path, which resolved wherever the sender liked.
                item_image_path = resolve_local_asset(original_filename)

                if not item_image_path:
                    self.logger.warning(f"No local asset matches remote item name '{original_filename}'. Falling back to the default rock.")
                    # Fallback to a generic rock image if specific image not found
                    item_image_path = os.path.join("images", "rock.png") # Default fallback
                    if not (os.path.exists(item_image_path)
                            and is_inside_assets(item_image_path)):
                        self.logger.error(f"Default fallback image 'images/rock.png' also not found. Cannot recreate item.")
                        continue # Skip this item
                    original_category = 'rock' # Override category if using fallback rock

                self.logger.info(f"Attempting to recreate item {i+1}: Path='{item_image_path}', Category='{original_category}', Scale={item_scale:.2f}")

                pixmap = QtGui.QPixmap(item_image_path)
                if pixmap.isNull():
                    self.logger.error(f"Failed to load QPixmap for item image: '{item_image_path}'")
                    continue

                # --- Item Creation ---
                created_item_visual = None
                if hasattr(ui, 'ResizablePixmapItem'):
                    created_item_visual = ui.ResizablePixmapItem(pixmap, item_image_path)
                else:
                    created_item_visual = QtWidgets.QGraphicsPixmapItem(pixmap)
                    setattr(created_item_visual, 'filename', item_image_path)
                
                setattr(created_item_visual, 'category', original_category)
                created_item_visual.setScale(item_scale)
                # ZValue for carried item will be handled by squid logic to be on top
                # ZValue for placed items will use item_z_value
                # setattr(created_item_visual, 'original_zValue', item_z_value) # Store for later placement

                setattr(created_item_visual, 'is_stolen_from_remote', True)
                setattr(created_item_visual, 'is_foreign', True)
                self.apply_foreign_object_tint(created_item_visual)
                
                # Add to scene so it's managed by Qt, positions will be updated
                scene.addItem(created_item_visual)

                if not item_successfully_given_to_squid_to_carry and hasattr(local_squid, 'start_carrying_item'):
                    # The first successfully created item is given to the squid to carry
                    created_item_visual.setZValue(local_squid.squid_item.zValue() + 0.1) # Ensure it's visually above squid slightly
                    local_squid.start_carrying_item(created_item_visual)
                    item_successfully_given_to_squid_to_carry = True
                    self.logger.info(f"Squid '{local_squid.name}' is now carrying '{os.path.basename(item_image_path)}'.")
                else:
                    # Subsequent items, or if squid can't carry, place them in the tank
                    if not hasattr(local_squid, 'start_carrying_item'):
                         self.logger.warning(f"Squid object does not have 'start_carrying_item' method. Placing item '{os.path.basename(item_image_path)}' near entry.")
                    else:
                        self.logger.info(f"Placing additional item '{os.path.basename(item_image_path)}' directly in tank.")

                    created_item_visual.setZValue(item_z_value) # Use its original/default Z for placed items
                    
                    # Scatter these additional items around the entry point
                    angle_offset = random.uniform(-math.pi / 2, math.pi / 2) 
                    # Use 'i' to ensure different angle for each subsequent item
                    angle = (i * (math.pi / max(1, len(carried_items_data_list) -1 ))) + angle_offset 
                    dist_from_entry = random.uniform(80, 150) # Slightly further for placed items
                    
                    item_x = entry_x + dist_from_entry * math.cos(angle)
                    item_y = entry_y + dist_from_entry * math.sin(angle)
                    
                    item_w = pixmap.width() * item_scale
                    item_h = pixmap.height() * item_scale
                    # Basic boundary check
                    item_x = max(item_w/2, min(item_x, ui.window_width - item_w/2))
                    item_y = max(item_h/2, min(item_y, ui.window_height - item_h/2))

                    created_item_visual.setPos(item_x - item_w/2, item_y - item_h/2)
                    created_item_visual.setOpacity(1.0) # Ensure visible

                # Add memory for each successfully recreated item
                if hasattr(local_squid, 'memory_manager'):
                    local_squid.memory_manager.add_short_term_memory(
                        'achievement', f'brought_back_{original_category}',
                        f"Brought back a {os.path.basename(item_image_path)} from an adventure!", importance=6
                    )

            except Exception as e:
                self.logger.error(f"Error processing and recreating a carried item from data '{item_data}': {e}", exc_info=True)

    def _create_arrival_animation(self, graphics_item: QtWidgets.QGraphicsPixmapItem):
        """MODIFIED: Creates a simple fade-in animation (now static) for newly arrived remote items."""
        if not self.logger: return
        if not graphics_item: return
        try:
            # For static testing, just ensure opacity and scale are correct
            target_opacity = self.REMOTE_SQUID_OPACITY # Should be 1.0
            if hasattr(graphics_item, 'is_remote_clone') and getattr(graphics_item, 'is_remote_clone'):
                # Cloned objects might have a slightly different base opacity if desired, but for squid, full.
                pass #  target_opacity *= 0.75 (example if clones were different)
            
            graphics_item.setOpacity(target_opacity)
            graphics_item.setScale(1.0) # Ensure normal scale

            if graphics_item.graphicsEffect(): # Remove any prior opacity effect
                graphics_item.setGraphicsEffect(None)

        except Exception as e:
            if self.debug_mode: self.logger.warning(f"Simple static arrival display error: {e}")
            if graphics_item: graphics_item.setOpacity(self.REMOTE_SQUID_OPACITY) # Fallback


    def _reset_remote_squid_style(self, node_id_or_item):
        """Resets the visual style of a remote squid to default (static, full opacity)."""
        if not self.logger: return
        node_id = None
        squid_display_data = None

        if isinstance(node_id_or_item, str): # If node_id is passed
            node_id = node_id_or_item
            squid_display_data = self.remote_squids.get(node_id)
        elif isinstance(node_id_or_item, QtWidgets.QGraphicsPixmapItem): # If visual item is passed
            for nid, s_data in self.remote_squids.items():
                if s_data.get('visual') == node_id_or_item:
                    node_id = nid
                    squid_display_data = s_data
                    break
        
        if not squid_display_data: return # Squid not found

        visual_item = squid_display_data.get('visual')
        status_text_item = squid_display_data.get('status_text')
        id_text_item = squid_display_data.get('id_text')

        if visual_item:
            visual_item.setZValue(5) # Default Z-order for remote squids
            visual_item.setOpacity(self.REMOTE_SQUID_OPACITY) # Ensure full opacity
            visual_item.setScale(1.0) # Ensure normal scale
            if visual_item.graphicsEffect(): # Remove any effects (like shadow or previous opacity effects)
                visual_item.setGraphicsEffect(None)
        
        # Reset status text style
        if status_text_item:
            current_status_from_data = squid_display_data.get('data', {}).get('status', 'visiting')
            status_text_item.setPlainText(current_status_from_data)
            status_text_item.setDefaultTextColor(QtGui.QColor(200, 200, 200, 220)) # Default color
            status_text_item.setFont(QtGui.QFont("Fio UI", 9)) # Default font
            status_text_item.setZValue(6) # Above squid

        # Reset ID text style (usually less dynamic)
        if id_text_item:
            id_text_item.setDefaultTextColor(QtGui.QColor(200, 200, 200, 180))
            id_text_item.setFont(QtGui.QFont("Fio UI", 8))
            id_text_item.setZValue(6)


    def register_menu_actions(self, main_ui_window: QtWidgets.QMainWindow, target_menu: QtWidgets.QMenu):
        """Registers menu actions related to the multiplayer plugin."""
        if not self.logger: return

        about_action = QtWidgets.QAction(f"About {mp_constants.PLUGIN_NAME}...", main_ui_window)
        about_action.triggered.connect(self.show_about_dialog)
        target_menu.addAction(about_action)

        config_action = QtWidgets.QAction("Network Settings...", main_ui_window)
        config_action.triggered.connect(self.show_config_dialog)
        target_menu.addAction(config_action)

        dashboard_action = QtWidgets.QAction("Network Dashboard...", main_ui_window)
        dashboard_action.triggered.connect(self.show_network_dashboard)
        target_menu.addAction(dashboard_action)

        friends_action = QtWidgets.QAction("Friends (internet play)...", main_ui_window)
        friends_action.triggered.connect(self.show_friends_dialog)
        target_menu.addAction(friends_action)
        
        target_menu.addSeparator()

        refresh_connections_action = QtWidgets.QAction("Refresh Connections", main_ui_window)
        refresh_connections_action.triggered.connect(self.refresh_connections)
        target_menu.addAction(refresh_connections_action)

        # Toggle for connection lines
        self.mp_menu_toggle_connection_lines_action = QtWidgets.QAction("Show Connection Lines", main_ui_window)
        self.mp_menu_toggle_connection_lines_action.setCheckable(True)
        self.mp_menu_toggle_connection_lines_action.setChecked(self.SHOW_CONNECTION_LINES)
        self.mp_menu_toggle_connection_lines_action.triggered.connect(self.toggle_connection_lines)
        target_menu.addAction(self.mp_menu_toggle_connection_lines_action)
        
        if self.debug_mode: # Debug specific actions
            target_menu.addSeparator()
            debug_autopilot_action = QtWidgets.QAction("Debug Autopilot Status", main_ui_window)
            debug_autopilot_action.triggered.connect(self.debug_autopilot_status)
            target_menu.addAction(debug_autopilot_action)


    # ------------------------------------------------------------------
    # Friends over the internet. Linking two tanks only makes a meeting
    # possible: each squid still decides for itself whether to go
    # (src/venturing.py), and the tank still admits at most three visitors.
    # ------------------------------------------------------------------
    def _config(self):
        return getattr(self.tamagotchi_logic, 'config_manager', None)

    def listening_port(self) -> int:
        return int(getattr(self.network_node, 'port', mp_constants.MULTICAST_PORT))

    def _restore_friends(self) -> None:
        """Friends added in an earlier session are friends still."""
        config = self._config()
        if config is None or self.network_node is None \
                or not hasattr(config, 'get_multiplayer_friends'):
            return
        for ip, port, invitation in config.get_multiplayer_friends():
            try:
                self.network_node.add_friend(ip, port, invitation)
            except ValueError:
                break

    def _remember_friends(self) -> None:
        config = self._config()
        if config is None or self.network_node is None \
                or not hasattr(config, 'set_multiplayer_friends'):
            return
        # Only the ones the player added. Someone who joined with this tank's
        # code is let in for as long as they keep showing it, not for ever.
        config.set_multiplayer_friends(
            [(ip, port, peer.get('invitation', 0))
             for (ip, port), peer in self.network_node.direct_peers.items()
             if not peer.get('theirs')])

    def friends(self):
        """The tanks this one is linked to, for the Friends window."""
        if self.network_node is None:
            return []
        return [{'ip': ip, 'port': port, 'last_heard': peer.get('last_heard', 0.0),
                 'theirs': bool(peer.get('theirs'))}
                for (ip, port), peer in self.network_node.direct_peers.items()]

    def connect_to_friend(self, text: str):
        """Link to a friend's tank from their friend code or IP address.
        Returns (ok, what to tell the player)."""
        from .friend_link import FriendCodeError, parse_friend
        if self.network_node is None:
            return False, "Multiplayer is not running."
        try:
            where = parse_friend(text)
            self.network_node.add_friend(where.ip, where.port, where.invitation)
        except (FriendCodeError, ValueError) as exc:
            return False, str(exc).capitalize() + "."
        self._remember_friends()
        # Say hello straight away rather than waiting for the next heartbeat:
        # it is this first message that opens the way through a router.
        try:
            self.network_node.send_message('heartbeat', {
                'node_id': self.network_node.node_id, 'status': 'alive',
                'squid_pos': None})
        except Exception:
            pass
        if where.invitation:
            return True, (f"Linked to {where.ip}:{where.port}. If their tank "
                          f"does not answer, ask them to enter your code too.")
        return True, (f"Linked to {where.ip}:{where.port}. Without a friend "
                      f"code they have to add your address as well before "
                      f"either tank will listen to the other.")

    def forget_friend(self, ip: str, port: int = None) -> bool:
        if self.network_node is None:
            return False
        gone = self.network_node.remove_friend(ip, port)
        if gone:
            self._remember_friends()
        return gone

    def friend_code(self) -> str:
        return self.network_node.friend_code() if self.network_node is not None else ''

    def friend_code_known(self) -> bool:
        """Has the tank found the address it is seen at from outside?"""
        return bool(getattr(self.network_node, 'public_endpoint', None))

    def find_friend_code(self) -> str:
        """Find the tank's outside address (one question to a public STUN
        server) and return the friend code built from it."""
        if self.network_node is None:
            return ''
        config = self._config()
        server = (config.get_multiplayer_stun_server()
                  if hasattr(config, 'get_multiplayer_stun_server')
                  else 'stun.l.google.com:19302')
        if server:
            host, _, port = server.partition(':')
            self.network_node.find_public_endpoint(host, int(port or 3478))
        return self.network_node.friend_code()

    def friend_code_note(self) -> str:
        if self.friend_code_known():
            ip, port = self.network_node.public_endpoint
            return (f"This code points at {ip}:{port}, the address your tank is "
                    f"seen at from the internet. Give it only to someone you "
                    f"would give that address to.")
        return ("Your internet address could not be found (offline, or the "
                "address server is blocked), so this code points at your "
                "address on your own network. It will work for a friend on "
                "the same network or VPN; for anyone else, give them your "
                "public IP address instead and forward the port.")

    def new_friend_code(self) -> str:
        return self.network_node.new_friend_code() if self.network_node is not None else ''

    def show_friends_dialog(self):
        from .friends_dialog import FriendsDialog
        parent = getattr(getattr(self.tamagotchi_logic, 'user_interface', None),
                         'window', None)
        dialog = getattr(self, '_friends_dialog', None)
        if dialog is None:
            dialog = self._friends_dialog = FriendsDialog(self, parent)
        dialog.show()
        dialog.raise_()

    def update_menu_states(self):
        """Updates the state of checkable menu items."""
        if hasattr(self, 'mp_menu_toggle_connection_lines_action'):
            self.mp_menu_toggle_connection_lines_action.setChecked(self.SHOW_CONNECTION_LINES)


    def show_about_dialog(self):
        """Displays an 'About' dialog."""
        if not self.logger: return
        parent_window = None
        if self.tamagotchi_logic and hasattr(self.tamagotchi_logic, 'user_interface'):
            parent_window = self.tamagotchi_logic.user_interface.window
        
        node_id_str = getattr(self.network_node, 'node_id', "N/A") if self.network_node else "N/A"
        ip_str = getattr(self.network_node, 'local_ip', "N/A") if self.network_node else "N/A"
        status_str = "Connected" if self.network_node and self.network_node.is_connected else "Disconnected"

        about_text_content = (
            f"<h3>{mp_constants.PLUGIN_NAME}</h3>"
            f"<p><b>Version:</b> {mp_constants.PLUGIN_VERSION}<br>"
            f"<b>Author:</b> {mp_constants.PLUGIN_AUTHOR}</p>"
            f"<p>{mp_constants.PLUGIN_DESCRIPTION}</p><hr>"
            f"<p><b>Node ID:</b> {node_id_str}<br>"
            f"<b>Local IP:</b> {ip_str}<br>"
            f"<b>Status:</b> {status_str}</p>"
        )
        QtWidgets.QMessageBox.about(parent_window, f"About {mp_constants.PLUGIN_NAME}", about_text_content)


    def show_config_dialog(self):
        """Displays the configuration dialog for multiplayer settings."""
        if not self.logger: return
        try:
            from .multiplayer_config_dialog import MultiplayerConfigDialog
        except ImportError:
            self.logger.error("MultiplayerConfigDialog class/file not found.")
            parent_win = self.tamagotchi_logic.user_interface.window if self.tamagotchi_logic and hasattr(self.tamagotchi_logic, 'user_interface') else None
            QtWidgets.QMessageBox.critical(parent_win, "Configuration Error", "The multiplayer settings dialog could not be loaded.")
            return

        parent_window = None
        if self.tamagotchi_logic and hasattr(self.tamagotchi_logic, 'user_interface'):
            parent_window = self.tamagotchi_logic.user_interface.window

        current_settings = {
            'multicast_group': self.MULTICAST_GROUP, 'port': self.MULTICAST_PORT,
            'sync_interval': self.SYNC_INTERVAL, 'remote_opacity': self.REMOTE_SQUID_OPACITY,
            'show_labels': self.SHOW_REMOTE_LABELS, 'show_connections': self.SHOW_CONNECTION_LINES,
            'debug_mode': self.debug_mode,
            'auto_reconnect': self.network_node.auto_reconnect if self.network_node else True,
            'use_compression': self.network_node.use_compression if self.network_node else True
        }
        
        if not self.config_dialog or not self.config_dialog.isVisible(): # Create new or reuse
            self.config_dialog = MultiplayerConfigDialog(
                plugin_instance=self, parent=parent_window, initial_settings=current_settings
            )
        else:
            self.config_dialog.load_settings(current_settings) # Update existing dialog with current settings
        
        self.config_dialog.exec_() # Show as modal dialog

    def toggle_connection_lines(self, checked_state: bool):
        """Toggles the visibility of connection lines."""
        if not self.logger: return
        self.SHOW_CONNECTION_LINES = checked_state
        
        # This will be handled by entity_manager's update_settings or fallback update_connection_lines
        if getattr(self, 'entity_manager', None):
            self.entity_manager.update_settings(show_connections=self.SHOW_CONNECTION_LINES)
        else: # Fallback if no entity manager
            if hasattr(self.tamagotchi_logic, 'user_interface') and self.tamagotchi_logic.user_interface:
                scene = self.tamagotchi_logic.user_interface.scene
                for line_item in self.connection_lines.values():
                    if line_item in scene.items(): # Check if item is still in scene
                        line_item.setVisible(self.SHOW_CONNECTION_LINES)
                if not self.SHOW_CONNECTION_LINES: # If hiding, remove them
                    for node_id_key in list(self.connection_lines.keys()):
                        line_to_remove = self.connection_lines.pop(node_id_key)
                        if line_to_remove in scene.items():
                            scene.removeItem(line_to_remove)
            self.update_connection_lines() # Trigger an update to draw/remove lines

        if hasattr(self.tamagotchi_logic, 'show_message'):
            self.tamagotchi_logic.show_message(f"Connection lines to remote squids {'shown' if checked_state else 'hidden'}.")


    def refresh_connections(self):
        """Manually triggers a network presence announcement."""
        if not self.logger: return
        if not self.network_node:
            msg = "Multiplayer: Network component not initialized. Cannot refresh."
            if hasattr(self.tamagotchi_logic, 'show_message'): self.tamagotchi_logic.show_message(msg)
            else: self.logger.warning(msg)
            return

        if not self.network_node.is_connected:
            if self.debug_mode: self.logger.debug("Attempting to reconnect before refresh...")
            self.network_node.try_reconnect() # Attempt reconnect if not connected

        message_to_show = ""
        if self.network_node.is_connected:
            self.network_node.send_message(
                'heartbeat',
                {'node_id': self.network_node.node_id, 'status': 'active_refresh_request'}
            )
            message_to_show = "Multiplayer: Sent network heartbeat. Checking for peers..."
        else:
            message_to_show = "Multiplayer: Network disconnected. Could not send heartbeat."

        if hasattr(self.tamagotchi_logic, 'show_message'):
            self.tamagotchi_logic.show_message(message_to_show)
        elif self.debug_mode or not self.network_node.is_connected: # Log if no UI message or on error
            self.logger.info(message_to_show)

        # Update UI status
        current_peers_count = len(self.network_node.known_nodes if self.network_node else {})
        if self.status_widget:
            self.status_widget.update_peers(self.network_node.known_nodes if self.network_node else {})
            self.status_widget.add_activity(f"Connections refreshed. {current_peers_count} peers currently detected.")
        elif self.status_bar: # Fallback to basic status bar
            if hasattr(self.status_bar, 'update_peers_count'): self.status_bar.update_peers_count(current_peers_count)
            if hasattr(self.status_bar, 'showMessage'): self.status_bar.showMessage(f"Refreshed. {current_peers_count} peers.", 3000)


    def initialize_remote_representation(self):
        """(Fallback) Initializes basic timers for managing remote entity visuals if entity_manager is not used."""
        if not self.logger: return
        if self.entity_manager: # If entity_manager is active, it handles these.
            if self.debug_mode: self.logger.debug("RemoteEntityManager is active, skipping fallback timers.")
            return

        if not self.cleanup_timer_basic:
            self.cleanup_timer_basic = QtCore.QTimer()
            self.cleanup_timer_basic.timeout.connect(self.cleanup_stale_nodes) # Fallback cleanup
            self.cleanup_timer_basic.start(7500) # Check every 7.5s
        
        if not self.connection_timer_basic:
            self.connection_timer_basic = QtCore.QTimer()
            self.connection_timer_basic.timeout.connect(self._network_health_check)
            self.connection_timer_basic.start(1200) # Update lines every 1.2s


    def cleanup_stale_nodes(self):
        """(Fallback) Removes visuals of remote nodes that haven't sent updates, used if entity_manager is None."""
        if not self.logger: return
        if self.entity_manager: return # entity_manager handles its own cleanup

        if not self.network_node: return
        current_time = time.time()
        stale_threshold_seconds = 45.0 # Example: 45 seconds timeout
        
        nodes_to_remove_ids = []
        # Check known_nodes from NetworkNode
        for node_id, (_, last_seen_time, _) in list(self.network_node.known_nodes.items()):
            if current_time - last_seen_time > stale_threshold_seconds:
                nodes_to_remove_ids.append(node_id)
        
        for node_id_to_remove in nodes_to_remove_ids:
            if self.debug_mode: self.logger.debug(f"Basic Cleanup: Node {node_id_to_remove[-6:]} timed out. Removing.")
            if node_id_to_remove in self.network_node.known_nodes:
                del self.network_node.known_nodes[node_id_to_remove]
            
            # Remove visual representation using this plugin's direct management
            self.remove_remote_squid(node_id_to_remove) # This uses self.remote_squids
            
            if node_id_to_remove in self.remote_squid_controllers: # Also remove controller
                del self.remote_squid_controllers[node_id_to_remove]

        # Update UI status
        if self.network_node: # Check again as it might be cleaned up
            peers_now = self.network_node.known_nodes if self.network_node else {}
            if self.status_widget: self.status_widget.update_peers(peers_now)
            elif self.status_bar and hasattr(self.status_bar, 'update_peers_count'): self.status_bar.update_peers_count(len(peers_now))


    def update_connection_lines(self):
        """(Fallback) Updates visual lines connecting local squid to remote squids if entity_manager is None."""
        if not self.logger: return
        if self.entity_manager: return # entity_manager handles its own connection lines

        if not self.SHOW_CONNECTION_LINES or not self.tamagotchi_logic or \
           not self.tamagotchi_logic.squid or not self.tamagotchi_logic.user_interface or \
           not self.tamagotchi_logic.squid.squid_item: # Ensure all parts exist
            # Clear existing lines if not showing or prerequisites missing
            if hasattr(self.tamagotchi_logic, 'user_interface') and self.tamagotchi_logic.user_interface:
                scene = self.tamagotchi_logic.user_interface.scene
                for node_id_key in list(self.connection_lines.keys()):
                    line_to_remove = self.connection_lines.pop(node_id_key)
                    if line_to_remove in scene.items(): scene.removeItem(line_to_remove)
            return

        ui = self.tamagotchi_logic.user_interface
        scene = ui.scene
        local_squid_visual = self.tamagotchi_logic.squid.squid_item
        local_rect = local_squid_visual.boundingRect()
        local_center_pos = local_squid_visual.pos() + local_rect.center() # Center of local squid

        active_remote_node_ids = set()
        for node_id, remote_squid_info in self.remote_squids.items(): # Iterate this plugin's remote_squids
            remote_visual = remote_squid_info.get('visual')
            if not remote_visual or not remote_visual.isVisible() or remote_visual not in scene.items():
                continue # Skip if no visual or not in scene
            
            active_remote_node_ids.add(node_id)
            remote_rect = remote_visual.boundingRect()
            remote_center_pos = remote_visual.pos() + remote_rect.center() # Center of remote squid

            line_color_data = remote_squid_info.get('data', {}).get('color', (100, 100, 255)) # Use squid's color
            try:
                pen_color = QtGui.QColor(*line_color_data, 120) # Add alpha
            except TypeError:
                pen_color = QtGui.QColor(100,100,255,120) # Default color

            pen = QtGui.QPen(pen_color)
            pen.setWidth(2)
            pen.setStyle(QtCore.Qt.DashLine) # Dashed line style

            if node_id in self.connection_lines: # Update existing line
                line = self.connection_lines[node_id]
                if line not in scene.items(): scene.addItem(line) # Re-add if removed somehow
                line.setLine(local_center_pos.x(), local_center_pos.y(), remote_center_pos.x(), remote_center_pos.y())
                line.setPen(pen)
                line.setVisible(True)
            else: # Create new line
                line = QtWidgets.QGraphicsLineItem(
                    local_center_pos.x(), local_center_pos.y(), remote_center_pos.x(), remote_center_pos.y()
                )
                line.setPen(pen)
                line.setZValue(-10) # Draw behind other items
                scene.addItem(line)
                self.connection_lines[node_id] = line
        
        # Remove lines for squids that are no longer active/present
        for node_id_key in list(self.connection_lines.keys()):
            if node_id_key not in active_remote_node_ids:
                line_to_remove = self.connection_lines.pop(node_id_key)
                if line_to_remove in scene.items():
                    scene.removeItem(line_to_remove)


    def _register_hooks(self):
        """Registers handlers for network message types with the plugin manager."""
        if not self.logger: return
        if not self.plugin_manager:
            self.logger.error("Cannot register hooks, plugin_manager is not set.")
            return

        hook_handlers = {
            # The hook name generated by NetworkNode is "on_network_squid_exit"
            # The subscribe_to_hook call should match this.
            "on_network_squid_exit": self.handle_squid_exit_message,
            "on_network_object_sync": self.handle_object_sync,
            "on_network_heartbeat": self.handle_heartbeat,
            "on_network_state_update": self.handle_state_update, # Generic state update
            # Not listened for: squid_return, rock_throw and squid_move. Nothing
            # sends them since the remote mind replaced the copied visitor, and
            # each acted on whatever any peer said - squid_return moved this
            # squid and rewrote its drives from an untrusted summary;
            # rock_throw loaded an image from a path the peer chose.
            # The remote-mind round trip. Four messages, two roles: this
            # instance is a host to other people's squid and the home of its
            # own, so it subscribes to both directions.
            "on_network_perception_frame": self.handle_perception_frame,
            "on_network_action_intent": self.handle_action_intent,
            "on_network_consequence": self.handle_consequence,
            "on_network_visit_end": self.handle_visit_end,
            "on_network_visit_response": self.handle_visit_response,
            "on_network_gamete": self.handle_gamete,
            # Not a network message: a rock the resident threw struck a squid.
            "on_rock_hit": self.handle_rock_hit,
            # Not a network message: the core tells plugins its squid died.
            "on_squid_died": self.handle_resident_died,
        }

        for hook_name_to_register, handler_method_to_call in hook_handlers.items():
            if hook_name_to_register == "on_network_squid_exit": 
                node_id_for_print_hook = "UnknownNode_HookReg"
                if self.network_node: node_id_for_print_hook = self.network_node.node_id
                print(f"DEBUG_STEP_2B: MultiplayerPluginLogic {node_id_for_print_hook} is subscribing '{handler_method_to_call.__name__}' to hook: '{hook_name_to_register}'")

            self.plugin_manager.register_hook(hook_name_to_register) 
            self.plugin_manager.subscribe_to_hook(
                hook_name_to_register, 
                mp_constants.PLUGIN_NAME, 
                handler_method_to_call
            )
        
        # This hook is for the QTimer-based processing of the network queue, not direct network messages.
        # If _process_network_node_queue is solely called by its QTimer, this pre_update might be redundant.
        # However, it doesn't hurt to have it as a fallback or for other potential uses.
        self.plugin_manager.register_hook("pre_update") 
        self.plugin_manager.subscribe_to_hook("pre_update", mp_constants.PLUGIN_NAME, self._process_network_node_queue)

        if self.debug_mode: self.logger.debug("Network message hooks and pre_update hook registered.")


    def pre_update(self, *args, **kwargs):
        """Called by game's main update loop if subscribed to 'pre_update' hook."""
        # Current design uses QTimer for _process_network_node_queue.
        # This method can be used for other periodic tasks if needed.
        pass 


    def start_sync_timer(self):
        """Drive the real remote-mind round trip on Qt's owning thread.

        No sync timer was ever constructed, so enable() skipped this path and
        admitted visitors never received another frame or sent an intent.
        Reading bodies/scenes and resolving contacts also belongs on this thread.
        """
        if self.sync_timer is None:
            self.sync_timer = QtCore.QTimer()
            self.sync_timer.setInterval(max(50, int(ROUND_TRIP_INTERVAL * 1000)))
            self.sync_timer.timeout.connect(self.sync_game_state)
        if not self.sync_timer.isActive():
            self.sync_timer.start()

    def sync_game_state(self):
        """Collects and sends current local game state."""
        if not self.logger: return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'squid') or \
           not self.network_node or not self.network_node.is_connected:
            return # Prerequisites not met

        try:
            # Encounters are advanced on the same tick the state goes out, so
            # "how long was that squid here" is measured on the same clock the
            # rest of multiplayer runs on.
            try:
                self._perceive_aquariums()
                self.update_encounters()
            except Exception as exc:
                self.logger.error(f"Encounter update failed: {exc}", exc_info=True)

            try:
                self.run_round_trip()
            except Exception as exc:
                self.logger.error(f"Remote-mind round trip failed: {exc}", exc_info=True)

            now = time.time()
            if now - self._last_world_sync < self.SYNC_INTERVAL:
                return
            self._last_world_sync = now
            squid_current_state = self._get_squid_state()
            objects_current_state = self._get_objects_state() # Get state of syncable objects

            sync_payload = {
                'squid': squid_current_state,
                'objects': objects_current_state,
                'node_info': {'id': self.network_node.node_id, 'ip': self.network_node.local_ip}
            }
            self.network_node.send_message('object_sync', sync_payload) # Use 'object_sync' for combined state
            
            # Send heartbeat periodically as well
            time_now = time.time()
            if time_now - self.last_message_times.get('heartbeat_sent', 0) > 8.0: # Every 8 seconds
                heartbeat_payload = {
                    'node_id': self.network_node.node_id, 'status': 'active',
                    'squid_pos': (squid_current_state['x'], squid_current_state['y']) # Include position in heartbeat
                }
                self.network_node.send_message('heartbeat', heartbeat_payload)
                self.last_message_times['heartbeat_sent'] = time_now
        except Exception as e:
            self.logger.error(f"ERROR during sync_game_state: {e}", exc_info=True)


    def _get_squid_state(self) -> Dict:
        """Compiles and returns a dictionary of the local squid's current state."""
        if not self.logger: return {}
        if not self.tamagotchi_logic or not self.tamagotchi_logic.squid or not self.network_node:
            return {} # Not enough info to build state

        squid = self.tamagotchi_logic.squid
        view_direction_rad = self.get_actual_view_direction(squid) # Get view cone direction

        # --- Logging for sent direction ---
        if self.debug_mode:
            self.logger.debug(f"Sending squid state: NodeID={self.network_node.node_id}, Direction={squid.squid_direction}, X={squid.squid_x:.1f}, Y={squid.squid_y:.1f}")

        return {
            'x': squid.squid_x, 
            'y': squid.squid_y, 
            'direction': squid.squid_direction,  # General movement/logic direction
            'image_direction_key': squid.squid_direction, # Explicit key for visual rendering direction
            'looking_direction': view_direction_rad, # For view cone
            'view_cone_angle': getattr(squid, 'view_cone_angle_rad', math.radians(60)),
            # No drives: hunger, happiness and the rest are private cognitive
            # state (remote_protocol.FORBIDDEN_KEYS), seen by no other tank.
            'status': getattr(squid, 'status', "idle"), # Current action/status
            'carrying_rock': getattr(squid, 'carrying_rock', False),
            'is_sleeping': getattr(squid, 'is_sleeping', False),
            'color': self.get_squid_color(), # Get consistent color based on node ID
            'node_id': self.network_node.node_id, # Include node_id for identification
            'view_cone_visible': getattr(squid, 'view_cone_visible', False), # Is view cone active
            'squid_width': getattr(squid, 'squid_width', 60), # For rendering remote squid
            'squid_height': getattr(squid, 'squid_height', 40), # For rendering remote squid
            # Who this is, as opposed to which socket it came from. node_id is
            # regenerated every setup; squid.uuid is written into the save file
            # and restored from it, so it is what makes "the same squid again"
            # a question with an answer.
            'identity': self._identity_now(squid),
        }


    def get_actual_view_direction(self, squid_instance) -> float:
        """Determines the squid's current viewing direction in radians."""
        if hasattr(squid_instance, 'current_view_angle_radians'): # If a dynamic view angle exists
            return squid_instance.current_view_angle_radians
        
        # Fallback to movement direction if no specific view angle
        direction_to_radians_map = {
            'right': 0.0, 
            'left': math.pi, 
            'up': 1.5 * math.pi, # -math.pi/2 or 3*math.pi/2
            'down': 0.5 * math.pi  # math.pi/2
        }
        return direction_to_radians_map.get(getattr(squid_instance, 'squid_direction', 'right'), 0.0)


    def _identity_now(self, squid):
        """Who this squid is, as of now - read afresh, so a colour the
        player gives it after going online is the colour others see."""
        identity = SquidIdentity.from_squid(squid) or self.local_identity
        if identity is not None:
            self.local_identity = identity
        return identity.to_payload() if identity else None

    def get_squid_color(self) -> tuple:
        """Generates a persistent color (R,G,B) for the local squid based on its node ID."""
        if not hasattr(self, '_local_squid_color_cache'): # Cache to avoid recalculation
            node_id_str = "default_node" # Fallback
            if self.network_node and self.network_node.node_id:
                node_id_str = self.network_node.node_id
            
            # Simple hash-like function to generate color from node_id
            hash_value = 0
            for char_code in node_id_str.encode('utf-8'): # Use byte values of chars
                hash_value = (hash_value * 37 + char_code) & 0xFFFFFF # Keep it within 24-bit color range
            
            r = (hash_value >> 16) & 0xFF
            g = (hash_value >> 8) & 0xFF
            b = hash_value & 0xFF
            
            # Ensure colors are reasonably bright and distinct
            r = max(80, min(r, 220)) 
            g = max(80, min(g, 220))
            b = max(80, min(b, 220))
            
            self._local_squid_color_cache = (r, g, b)
        return self._local_squid_color_cache


    def _get_objects_state(self) -> List[Dict]:
        """
        Collects and returns a list of syncable game object states.
        MODIFIED: Returns an empty list to prevent general mirroring of local items.
        Items will now only transfer between instances via the explicit "stealing/carrying" mechanic.
        """
        if not self.logger: 
            # This check is good practice, though an empty list is returned anyway.
            print("MPPluginLogic ERRA: Logger not available in _get_objects_state")
            return [] 
        
        # To stop broadcasting general local items like rocks, food, decorations, etc.,
        # simply return an empty list. The 'object_sync' message will still send squid state
        # and any other essential global state, but not these common environmental items.
        if self.debug_mode:
            self.logger.debug("_get_objects_state: Intentionally returning empty list to prevent general item mirroring.")
        
        return []   # Return an empty list (do not sync decoration items)

    def _determine_object_type(self, scene_item: QtWidgets.QGraphicsItem) -> str:
        """Determines a string type for a scene item based on attributes or filename."""
        # Prioritize explicit 'category' or 'object_type' attributes
        if hasattr(scene_item, 'category') and isinstance(getattr(scene_item, 'category'), str):
            return getattr(scene_item, 'category')
        if hasattr(scene_item, 'object_type') and isinstance(getattr(scene_item, 'object_type'), str):
            return getattr(scene_item, 'object_type')

        # Fallback to filename analysis if it's a QGraphicsPixmapItem with a filename
        if isinstance(scene_item, QtWidgets.QGraphicsPixmapItem) and hasattr(scene_item, 'filename'):
            filename_lower = getattr(scene_item, 'filename', '').lower()
            if not filename_lower: return 'unknown_pixmap' # If filename is empty

            if 'rock' in filename_lower: return 'rock'
            if any(food_kw in filename_lower for food_kw in ['food', 'sushi', 'apple', 'cheese', 'berry']): return 'food'
            if 'poop' in filename_lower: return 'poop'
            # Check common decoration paths or keywords
            if os.path.join("images", "decoration") in filename_lower.replace("\\", "/") or \
               any(kw in filename_lower for kw in ['decor', 'plant', 'toy', 'shell', 'coral', 'starfish', 'gem']):
                return 'decoration'
                
        return 'generic_item' # Default if type cannot be determined


    def handle_object_sync(self, node: NetworkNode, message: Dict, addr: tuple):
        """Handles incoming 'object_sync' messages from remote peers."""
        if not self.logger: return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return

        try:
            sync_payload = message.get('payload', {})
            remote_squid_state = sync_payload.get('squid', {}) # Data about the sender's squid
            remote_objects_list = sync_payload.get('objects', []) # List of objects from sender
            source_node_info = sync_payload.get('node_info', {})
            sender_node_id = source_node_info.get('id') or remote_squid_state.get('node_id') # Get sender's ID

            if not sender_node_id:
                if self.debug_mode: self.logger.warning("Received object_sync with no identifiable sender node_id.")
                return
            
            if self.network_node and sender_node_id == self.network_node.node_id: return # Ignore own sync messages

            # Update the visual of the remote squid based on their state
            if remote_squid_state:
                # If entity_manager exists, it will handle the update. Otherwise, basic update.
                if self.entity_manager:
                    self.entity_manager.update_remote_squid(sender_node_id, remote_squid_state, is_new_arrival=False)
                else:
                    self.update_remote_squid(sender_node_id, remote_squid_state, is_new_arrival=False) # Fallback

            # Process remote objects
            if remote_objects_list:
                active_cloned_ids_for_this_sender = set()
                for remote_obj_data in remote_objects_list:
                    if not all(k in remote_obj_data for k in ['id', 'type', 'x', 'y', 'filename']):
                        if self.debug_mode: self.logger.debug(f"Skipping incomplete remote object data from {sender_node_id}: {remote_obj_data.get('id', 'No ID')}")
                        continue
                    
                    original_id_from_sender = remote_obj_data['id']
                    # Create a unique ID for the clone in this instance's scene
                    clone_id = f"clone_{sender_node_id}_{original_id_from_sender}"
                    active_cloned_ids_for_this_sender.add(clone_id)
                    
                    # Process (create or update) the visual clone of the remote object
                    self.process_remote_object(remote_obj_data, sender_node_id, clone_id)
                
                # Cleanup: Remove clones of objects that are no longer in the sender's sync list
                with self.remote_objects_lock: # Ensure thread safety for self.remote_objects
                    ids_to_remove = [
                        obj_id for obj_id, obj_info in self.remote_objects.items()
                        if obj_info.get('source_node') == sender_node_id and obj_id not in active_cloned_ids_for_this_sender
                    ]
                    for obj_id_to_remove in ids_to_remove:
                        self.remove_remote_object(obj_id_to_remove) # Method to remove visual and from dict

            # Tell the local squid it can see another squid. Keyed on the
            # PERSISTENT identity, not the node id: "have I seen this one
            # before" has to survive the sender restarting.
            if self.tamagotchi_logic.squid and remote_squid_state:
                identity = self.peer_identities.get(sender_node_id)
                if identity is not None:
                    self.tamagotchi_logic.squid.process_squid_detection(
                        identity.uuid, is_visible=True)
        except Exception as e:
            if self.debug_mode: self.logger.error(f"Handling object_sync from {addr} failed: {e}", exc_info=True)


    def process_remote_object(self, remote_obj_data: Dict, source_node_id: str, clone_id: str):
        """
        Creates or updates a visual clone of a remote object in the local scene.
        MODIFIED: Selectively ignores common environmental items to prevent general mirroring.
        """
        if not self.logger: 
            print("MPPluginLogic ERRA: Logger not available in process_remote_object") # Basic fallback print
            return 

        # --- NEW: SELECTIVE PROCESSING TO PREVENT MIRRORING OF COMMON LOCAL ITEMS ---
        # The 'type' field in remote_obj_data is set by _determine_object_type 
        # from _get_objects_state on the sender's side.
        item_type_from_remote = remote_obj_data.get('type', 'unknown').lower()
        
        # Define types that should NOT be mirrored through general sync.
        # These items should be local to each tank unless explicitly carried over.
        types_to_ignore_for_mirroring = ['rock', 'urchin', 'food', 'poop', 'decoration'] 

        if item_type_from_remote in types_to_ignore_for_mirroring:
            # If a mirrored clone of this type of item already exists in our scene 
            # (e.g., from before this filtering logic was active, or if the other client is still sending),
            # we should remove it to enforce the non-mirroring rule.
            if clone_id in self.remote_objects: # self.remote_objects tracks visual clones this instance created
                if self.debug_mode:
                    self.logger.debug(f"process_remote_object: Removing existing undesired mirrored clone '{clone_id}' (type: '{item_type_from_remote}') from node {source_node_id}.")
                self.remove_remote_object(clone_id) # This method should handle removal from scene and self.remote_objects
            
            if self.debug_mode:
                self.logger.debug(f"process_remote_object: Ignoring general sync for remote object type '{item_type_from_remote}' (Original ID: {remote_obj_data.get('id', 'N/A')}, Clone ID: {clone_id}) from node {source_node_id}. This item type should only transfer via explicit stealing/carrying.")
            return # Stop further processing for this item, thus preventing its mirroring.
        # --- END NEW SELECTIVE PROCESSING ---

        # Original continuation of the method for item types that ARE allowed to be mirrored,
        # or for other types of shared objects if you have any.
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): 
            self.logger.warning("process_remote_object: TamagotchiLogic or UI not available, cannot process item further.")
            return
        
        scene = self.tamagotchi_logic.user_interface.scene
        
        # The rest of this method is the original logic for creating/updating clones.
        # It will now only apply to items NOT filtered out by the block above.
        # For example, if you had a special shared item type like 'portal' or 'shared_toy'
        # that you *did* want mirrored, its processing would continue here.

        # One definition of "which local file does this remote name mean" -
        # see asset_paths.resolve_local_asset. It takes the basename and then
        # verifies the resolved path is genuinely inside this installation's
        # asset directories, so nothing a peer sends can name a file outside
        # them.
        base_filename = remote_obj_data.get('filename', 'unknown_sync_item.png')
        resolved_filename = resolve_local_asset(base_filename)
        if not resolved_filename:
            if self.debug_mode: self.logger.warning(f"process_remote_object: Image for allowed sync item '{base_filename}' (type: '{item_type_from_remote}') not found in local assets for clone '{clone_id}'. Skipping visual.")
            return

        # Thread safety for self.remote_objects dictionary
        with self.remote_objects_lock: 
            if clone_id in self.remote_objects: # If clone already exists, update it
                existing_clone_info = self.remote_objects[clone_id]
                visual_item = existing_clone_info['visual']
                
                # Update existing visual item's properties
                visual_item.setPos(remote_obj_data['x'], remote_obj_data['y'])
                visual_item.setScale(remote_obj_data.get('scale', 1.0))
                visual_item.setZValue(remote_obj_data.get('zValue', -5)) # Default Z for background items
                visual_item.setVisible(not remote_obj_data.get('is_being_carried', False)) # Hide if carried by remote squid
                
                existing_clone_info['last_update'] = time.time()
                existing_clone_info['data'] = remote_obj_data # Store latest data
                
                # Ensure tint is applied if it's meant to be foreign (clones always are)
                if not getattr(visual_item, 'is_foreign', False): # Should always be true for clones
                     self.apply_foreign_object_tint(visual_item)
                if self.debug_mode:
                    self.logger.debug(f"process_remote_object: Updated mirrored clone '{clone_id}' (type: '{item_type_from_remote}') from {source_node_id}.")

            else: # New clone for an allowed item type, create it
                if remote_obj_data.get('is_being_carried', False): # Don't create visual if it's being carried by the remote squid
                    if self.debug_mode:
                        self.logger.debug(f"process_remote_object: Item '{clone_id}' (type: '{item_type_from_remote}') is being carried remotely. Not creating visual clone yet.")
                    return

                try:
                    pixmap = QtGui.QPixmap(resolved_filename)
                    if pixmap.isNull():
                        if self.debug_mode: self.logger.error(f"process_remote_object: Failed to load QPixmap for allowed remote object '{resolved_filename}'.")
                        return
                    
                    cloned_visual = QtWidgets.QGraphicsPixmapItem(pixmap)
                    cloned_visual.setPos(remote_obj_data['x'], remote_obj_data['y'])
                    cloned_visual.setScale(remote_obj_data.get('scale', 1.0))
                    # Cloned objects are typically less prominent than remote squids themselves
                    cloned_visual.setOpacity(self.REMOTE_SQUID_OPACITY * 0.65) # Example: Slightly more transparent
                    cloned_visual.setZValue(remote_obj_data.get('zValue', -5)) # Default Z for background items
                    
                    setattr(cloned_visual, 'filename', resolved_filename) 
                    setattr(cloned_visual, 'is_remote_clone', True) # Mark as a clone from a remote instance
                    setattr(cloned_visual, 'original_id_from_sender', remote_obj_data['id'])
                    
                    self.apply_foreign_object_tint(cloned_visual) # Apply visual tint
                    scene.addItem(cloned_visual)
                    
                    self.remote_objects[clone_id] = {
                        'visual': cloned_visual, 
                        'type': item_type_from_remote, # Store the determined type
                        'source_node': source_node_id, 
                        'last_update': time.time(), 
                        'data': remote_obj_data # Store all received data
                    }
                    if self.debug_mode:
                        self.logger.debug(f"process_remote_object: Created new mirrored clone '{clone_id}' (type: '{item_type_from_remote}') from {source_node_id}.")
                except Exception as e_create_clone:
                    if self.debug_mode: self.logger.error(f"process_remote_object: Creating visual clone for allowed item '{clone_id}' failed: {e_create_clone}", exc_info=True)


    def handle_heartbeat(self, node: NetworkNode, message: Dict, addr: tuple):
        """Handles heartbeat messages from other peers."""
        if not self.logger: return
        if not self.network_node: return # This instance's network node must exist

        sender_node_id = message.get('payload', {}).get('node_id') # Heartbeat payload contains sender's ID
        if not sender_node_id or sender_node_id == self.network_node.node_id: return # Ignore own or invalid heartbeats

        # Update UI (status widget or bar) with known peers
        first_heard = sender_node_id not in self._peers_heard
        self._peers_heard.add(sender_node_id)
        self._peers_last_heard[sender_node_id] = time.time()
        if self.status_widget:
            self.status_widget.update_peers(self.network_node.known_nodes) # known_nodes is updated by NetworkNode
            if first_heard:
                self.status_widget.add_activity(f"Peer {sender_node_id[-6:]} detected via heartbeat.")
        elif self.status_bar and hasattr(self.status_bar, 'update_peers_count'):
            self.status_bar.update_peers_count(len(self.network_node.known_nodes))

        # A heartbeat says a peer is online, not that its squid is here. It
        # used to draw a grey squid in this tank for every peer, every 8
        # seconds, at the position the squid has in its own tank - and the
        # resident sees what is drawn. A squid is in this tank when its
        # owner sends it and this host admits it (handle_squid_exit_message).


    def update_remote_squid(self, remote_node_id: str, squid_data_dict: Dict, is_new_arrival=False, high_visibility=False):
        """Updates or creates the visual representation of a remote squid.
           This method now primarily defers to self.entity_manager if available."""
        if not self.logger: return False

        # Perception first: this is the one place every remote squid position
        # passes through, so it is where the local brain gets told that
        # another squid is there.
        self.perceive_remote_squid(remote_node_id, squid_data_dict)
        
        if self.entity_manager:
            # entity_manager.update_remote_squid will handle all visual creation and updates
            # Pass is_new_arrival along, high_visibility is implicitly handled by static display now
            success = self.entity_manager.update_remote_squid(remote_node_id, squid_data_dict, is_new_arrival)
            if success and is_new_arrival:
                # If entity_manager handled it, log for clarity, autopilot logic is in handle_squid_exit.
                if self.debug_mode: self.logger.debug(f"RemoteEntityManager handled update/creation for {remote_node_id}.")
            elif not success:
                 if self.debug_mode: self.logger.warning(f"RemoteEntityManager failed to update/create {remote_node_id}.")
            return success

        # --- Fallback logic if entity_manager is NOT available (original basic logic) ---
        self.logger.warning("entity_manager NOT found. Using fallback remote squid update logic.")
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return False
        if not squid_data_dict or not all(key in squid_data_dict for key in ['x', 'y', 'direction']):
            if self.debug_mode: self.logger.warning(f"Fallback: Insufficient data for remote squid {remote_node_id}.")
            return False
        
        scene = self.tamagotchi_logic.user_interface.scene
        with self.remote_squids_lock: # Ensure lock for fallback access too
            existing_squid_display = self.remote_squids.get(remote_node_id)
            if existing_squid_display:
                visual = existing_squid_display.get('visual')
                id_text = existing_squid_display.get('id_text')
                status_text = existing_squid_display.get('status_text')

                if visual:
                    visual.setPos(squid_data_dict['x'], squid_data_dict['y'])
                    visual.setOpacity(self.REMOTE_SQUID_OPACITY) # Fallback ensure opacity
                    visual.setScale(1.0) # Fallback ensure scale
                    self.update_remote_squid_image(existing_squid_display, squid_data_dict['direction'])
                
                new_status_str = "ARRIVING" if is_new_arrival else squid_data_dict.get('status', 'active')
                if id_text: id_text.setPos(squid_data_dict['x'], squid_data_dict['y'] - 50) # Adjust as needed
                if status_text:
                    status_text.setPlainText(new_status_str)
                    status_text.setPos(squid_data_dict['x'], squid_data_dict['y'] - 35) # Adjust
                    # Static text styling, no animation-dependent changes
                    status_text.setDefaultTextColor(QtGui.QColor(200,200,200,230))
                    status_text.setFont(QtGui.QFont("Fio UI", 9))
                    if is_new_arrival: # Slight emphasis for new arrivals' status
                        status_text.setDefaultTextColor(QtGui.QColor(255, 223, 0)) # Gold
                        status_text.setFont(QtGui.QFont("Fio UI", 10, QtGui.QFont.Bold))

                existing_squid_display['data'] = squid_data_dict
                existing_squid_display['last_update'] = time.time()
            else: # New squid, fallback creation
                try:
                    initial_direction = squid_data_dict.get('direction', 'right')
                    # Attempt to load image, fallback to placeholder
                    base_image_path = "images"
                    squid_image_file = f"{initial_direction.lower()}1.png"
                    full_image_path = os.path.join(base_image_path, squid_image_file)
                    
                    squid_pixmap = QtGui.QPixmap(full_image_path)
                    if squid_pixmap.isNull():
                        self.logger.warning(f"Fallback: Image {full_image_path} not found. Using color placeholder.")
                        squid_width = squid_data_dict.get('squid_width', 60)
                        squid_height = squid_data_dict.get('squid_height', 40)
                        squid_pixmap = QtGui.QPixmap(int(squid_width), int(squid_height))
                        squid_color_tuple = squid_data_dict.get('color', (100,150,255)) # Default color
                        squid_pixmap.fill(QtGui.QColor(*squid_color_tuple))

                    visual = QtWidgets.QGraphicsPixmapItem(squid_pixmap)
                    visual.setPos(squid_data_dict['x'], squid_data_dict['y'])
                    visual.setOpacity(self.REMOTE_SQUID_OPACITY) # Full opacity (1.0)
                    visual.setScale(1.0) # Normal scale
                    visual.setZValue(5) # Default Z order
                    scene.addItem(visual)

                    # ID Text
                    display_id_str = f"{remote_node_id[-6:]}" # Show last 6 chars of ID
                    id_text = scene.addText(display_id_str) # Basic text item
                    id_text.setPos(squid_data_dict['x'], squid_data_dict['y'] - 50) # Position above visual
                    id_text.setFont(QtGui.QFont("Fio UI", 8))
                    id_text.setDefaultTextColor(QtGui.QColor(200,200,200,180)) # Semi-transparent white
                    id_text.setZValue(6) # Above squid visual
                    id_text.setVisible(self.SHOW_REMOTE_LABELS)

                    # Status Text
                    status_str = "ARRIVING" if is_new_arrival else squid_data_dict.get('status', 'active')
                    status_text = scene.addText(status_str)
                    status_text.setPos(squid_data_dict['x'], squid_data_dict['y'] - 35) # Position above visual
                    status_text.setFont(QtGui.QFont("Fio UI", 9))
                    status_text.setDefaultTextColor(QtGui.QColor(200,200,200,230))
                    if is_new_arrival: # Emphasize for new arrivals
                        status_text.setDefaultTextColor(QtGui.QColor(255, 215, 0)) # Gold
                        status_text.setFont(QtGui.QFont("Fio UI", 10, QtGui.QFont.Bold))
                    status_text.setZValue(6) # Above squid visual
                    status_text.setVisible(self.SHOW_REMOTE_LABELS)
                    
                    new_squid_display_data = {
                        'visual': visual, 'id_text': id_text, 'status_text': status_text,
                        'view_cone': None, 'last_update': time.time(), 'data': squid_data_dict
                    }
                    self.remote_squids[remote_node_id] = new_squid_display_data
                    # update_remote_squid_image is implicitly handled by direct pixmap load or placeholder
                    if self.debug_mode: self.logger.debug(f"Fallback: Created static remote squid visual for {remote_node_id}.")

                except Exception as e_create_squid_fb:
                    self.logger.error(f"Fallback: Creating remote squid visual for {remote_node_id} failed: {e_create_squid_fb}", exc_info=True)
                    if remote_node_id in self.remote_squids: del self.remote_squids[remote_node_id] # Cleanup partial creation
                    return False
        return True


    def _create_enhanced_arrival_animation(self, squid_visual_item: QtWidgets.QGraphicsPixmapItem, at_x: float, at_y: float):
        """MODIFIED: Creates a more prominent visual animation (now static) for newly arriving remote squids."""
        if not self.logger: return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return
        # scene = self.tamagotchi_logic.user_interface.scene # Scene not used if no visual effects

        if squid_visual_item:
            squid_visual_item.setOpacity(self.REMOTE_SQUID_OPACITY) # Ensure full visibility (1.0)
            squid_visual_item.setScale(1.0) # Ensure normal scale
            if squid_visual_item.graphicsEffect(): # Remove any prior effect
                 squid_visual_item.setGraphicsEffect(None)
        
        if self.debug_mode:
            self.logger.debug(f"Static display for enhanced arrival at ({at_x}, {at_y}).")


    def handle_remote_squid_return(self, remote_node_id: str, controller: Any): # Type hint for controller if available
        """Initiates the process for a remote squid (controlled by autopilot) to return to its home instance."""
        if not self.logger: return
        if self.debug_mode: self.logger.debug(f"Remote squid {remote_node_id[-6:]} is being returned home by its controller.")

        activity_summary_data = controller.get_summary() # Get summary of activities from controller
        home_direction_for_exit = controller.home_direction # Direction it should exit this screen

        # If entity_manager is handling visuals, tell it to start the removal process
        if self.entity_manager and hasattr(self.entity_manager, 'initiate_squid_departure_animation'):
            self.entity_manager.initiate_squid_departure_animation(
                remote_node_id,
                lambda: self.complete_remote_squid_return(remote_node_id, activity_summary_data, home_direction_for_exit)
            )
            if hasattr(self.tamagotchi_logic, 'show_message'):
                 self.tamagotchi_logic.show_message(f"👋 Visitor squid {remote_node_id[-6:]} is heading back home!")
            return

        # Fallback: Basic immediate removal or simple fade if no entity_manager animation
        remote_squid_display_info = self.remote_squids.get(remote_node_id)
        if not remote_squid_display_info or not remote_squid_display_info.get('visual'):
            if self.debug_mode: self.logger.warning(f"Visual for returning remote squid {remote_node_id[-6:]} not found. Completing return directly.")
            self.complete_remote_squid_return(remote_node_id, activity_summary_data, home_direction_for_exit)
            return

        visual_item = remote_squid_display_info['visual']
        status_text = remote_squid_display_info.get('status_text')
        if status_text: # Update status text
            status_text.setPlainText("RETURNING HOME...")
            status_text.setDefaultTextColor(QtGui.QColor(255, 165, 0)) # Orange
            status_text.setFont(QtGui.QFont("Fio UI", 10, QtGui.QFont.Bold))
        
        # For static testing, remove immediately after sending message
        self.logger.info(f"Static removal for remote squid {remote_node_id[-6:]} returning home.")
        self.complete_remote_squid_return(remote_node_id, activity_summary_data, home_direction_for_exit)
        
        if hasattr(self.tamagotchi_logic, 'show_message'):
            self.tamagotchi_logic.show_message(f"👋 Visitor squid {remote_node_id[-6:]} is heading back home!")


    def complete_remote_squid_return(self, remote_node_id: str, activity_summary: Dict, exit_direction: str):
        """Finalizes the return of a remote squid: sends message and removes local visuals."""
        if not self.logger: return
        try:
            # Send 'squid_return' message to the network so the original instance knows its squid is back
            if self.network_node and self.network_node.is_connected:
                return_message_payload = {
                    'node_id': remote_node_id, # ID of the squid that is returning
                    'activity_summary': activity_summary, # What it did on this instance
                    'return_direction': exit_direction # How it should re-enter its home screen
                }
                self.network_node.send_message('squid_return', return_message_payload)
                if self.debug_mode:
                    rocks = activity_summary.get('rocks_stolen',0)
                    self.logger.info(f"Sent 'squid_return' for {remote_node_id[-6:]} (summary: {rocks} rocks). Exit dir: {exit_direction}")
            
            # Remove the remote squid's visual representation from this instance
            if self.entity_manager:
                self.entity_manager.remove_remote_squid(remote_node_id)
            else: # Fallback
                self.remove_remote_squid(remote_node_id) # This plugin's method for basic removal

            # Remove its controller
            if remote_node_id in self.remote_squid_controllers:
                del self.remote_squid_controllers[remote_node_id]
                if self.debug_mode: self.logger.info(f"Removed controller for returned remote squid {remote_node_id[-6:]}.")
        except Exception as e:
            self.logger.error(f"Completing remote squid return for {remote_node_id[-6:]} failed: {e}", exc_info=True)


    def update_remote_view_cone(self, remote_node_id: str, remote_squid_data: Dict):
        """Updates the visual representation of a remote squid's view cone.
           This is the mp_plugin_logic's own implementation, potentially a fallback if entity_manager is not used
           or if this plugin needs to draw cones for controllers it manages directly."""
        if not self.logger: return
        
        # If entity_manager is present and handles view cones, defer to it.
        if self.entity_manager and hasattr(self.entity_manager, 'update_remote_view_cone'):
            # Ensure entity_manager's update_remote_view_cone is compatible or adapt the call
            # This assumes entity_manager.update_remote_view_cone(node_id, data) signature
            self.entity_manager.update_remote_view_cone(remote_node_id, remote_squid_data)
            return

        # --- Fallback or direct implementation if no entity_manager for this ---
        if not self.SHOW_REMOTE_LABELS: # View cones are often tied to label visibility
            if remote_node_id in self.remote_squids and self.remote_squids[remote_node_id].get('view_cone'):
                self._remove_view_cone_for_squid(remote_node_id) # Helper to remove existing cone
            return

        if remote_node_id not in self.remote_squids or not self.tamagotchi_logic or \
           not hasattr(self.tamagotchi_logic, 'user_interface'):
            return

        scene = self.tamagotchi_logic.user_interface.scene
        squid_display_info = self.remote_squids[remote_node_id] # This plugin's own remote_squids dict
        
        # Remove existing cone if any
        self._remove_view_cone_for_squid(remote_node_id) 
        
        if not remote_squid_data.get('view_cone_visible', False): # If cone should not be visible
            return

        # Get squid's visual item from this plugin's tracking (if fallback)
        visual_item = squid_display_info.get('visual') 
        if not visual_item: 
            if self.debug_mode: self.logger.warning(f"Fallback: No visual item for {remote_node_id} to draw view cone.")
            return

        # Use visual item's current position and size for cone origin
        squid_center_x = visual_item.pos().x() + visual_item.boundingRect().width() / 2
        squid_center_y = visual_item.pos().y() + visual_item.boundingRect().height() / 2
        
        looking_direction_rad = remote_squid_data.get('looking_direction', 0.0) # In radians
        view_cone_angle_rad = remote_squid_data.get('view_cone_angle', math.radians(50)) # Default cone angle
        cone_half_angle = view_cone_angle_rad / 2.0
        cone_length = 150 # Length of the cone

        # Calculate points of the cone triangle
        point1_origin = QtCore.QPointF(squid_center_x, squid_center_y)
        point2_edge1 = QtCore.QPointF(
            squid_center_x + cone_length * math.cos(looking_direction_rad - cone_half_angle),
            squid_center_y + cone_length * math.sin(looking_direction_rad - cone_half_angle)
        )
        point3_edge2 = QtCore.QPointF(
            squid_center_x + cone_length * math.cos(looking_direction_rad + cone_half_angle),
            squid_center_y + cone_length * math.sin(looking_direction_rad + cone_half_angle)
        )
        
        cone_polygon = QtGui.QPolygonF([point1_origin, point2_edge1, point3_edge2])
        new_cone_item = QtWidgets.QGraphicsPolygonItem(cone_polygon)
        
        squid_color = remote_squid_data.get('color', (150, 150, 255)) # Use squid's color for cone
        try:
            cone_q_color = QtGui.QColor(*squid_color)
        except TypeError:
            cone_q_color = QtGui.QColor(150,150,255) # Fallback color

        new_cone_item.setPen(QtGui.QPen(QtGui.QColor(cone_q_color.red(), cone_q_color.green(), cone_q_color.blue(), 0))) # Transparent border
        new_cone_item.setBrush(QtGui.QBrush(QtGui.QColor(cone_q_color.red(), cone_q_color.green(), cone_q_color.blue(), 25))) # Semi-transparent fill
        new_cone_item.setZValue(visual_item.zValue() - 1) # Draw behind squid
        
        scene.addItem(new_cone_item)
        squid_display_info['view_cone'] = new_cone_item # Store reference


    def _remove_view_cone_for_squid(self, remote_node_id: str):
        """Safely removes a view cone for a specific remote squid (used by fallback logic)."""
        if not self.logger: return
        # This check is for this plugin's remote_squids dictionary
        if remote_node_id in self.remote_squids and self.tamagotchi_logic and hasattr(self.tamagotchi_logic.user_interface, 'scene'):
            squid_display_info = self.remote_squids[remote_node_id]
            cone_item = squid_display_info.get('view_cone')
            if cone_item and cone_item.scene(): # Check if it has a scene before removing
                self.tamagotchi_logic.user_interface.scene.removeItem(cone_item)
            squid_display_info['view_cone'] = None # Clear reference


    def create_gift_decoration(self, from_remote_node_id: str) -> QtWidgets.QGraphicsPixmapItem | None:
        """Creates a new decoration item representing a received gift."""
        if not self.logger: return None
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return None
        
        ui = self.tamagotchi_logic.user_interface
        scene = ui.scene
        
        available_decoration_images = []
        decoration_image_dirs = [os.path.join("images", "decoration"), "images"] # Search paths
        for img_dir in decoration_image_dirs:
            if os.path.exists(img_dir):
                for filename in os.listdir(img_dir):
                    if filename.lower().endswith(('.png', '.jpg', '.gif')) and \
                       any(kw in filename.lower() for kw in ['decor', 'plant', 'toy', 'shell', 'coral', 'starfish', 'gem']): # Keywords for decorations
                        available_decoration_images.append(os.path.join(img_dir, filename))
        
        if not available_decoration_images: # Fallback if no specific decorations found
            default_gift_img = os.path.join("images", "plant.png") # Example default
            if not os.path.exists(default_gift_img):
                if self.debug_mode: self.logger.warning("Default gift image 'plant.png' not found. Cannot create gift.")
                return None
            available_decoration_images.append(default_gift_img)

        chosen_gift_image_path = random.choice(available_decoration_images)
        
        try:
            gift_pixmap = QtGui.QPixmap(chosen_gift_image_path)
            if gift_pixmap.isNull():
                if self.debug_mode: self.logger.error(f"Failed to load gift image '{chosen_gift_image_path}'.")
                return None

            gift_item = None
            if hasattr(ui, 'ResizablePixmapItem'): # Use custom item if available
                gift_item = ui.ResizablePixmapItem(gift_pixmap, chosen_gift_image_path)
            else: # Use standard QGraphicsPixmapItem
                gift_item = QtWidgets.QGraphicsPixmapItem(gift_pixmap)
                setattr(gift_item, 'filename', chosen_gift_image_path) # Store filename

            setattr(gift_item, 'category', 'decoration')
            setattr(gift_item, 'is_gift_from_remote', True) # Mark as a received gift
            setattr(gift_item, 'received_from_node', from_remote_node_id) # Store sender
            gift_item.setToolTip(f"A surprise gift from tank {from_remote_node_id[-6:]}!")

            # Position the gift randomly but within bounds
            item_width = gift_pixmap.width() * gift_item.scale() # Account for scale
            item_height = gift_pixmap.height() * gift_item.scale()
            max_placement_x = ui.window_width - item_width - 30 # 30px margin
            max_placement_y = ui.window_height - item_height - 30
            gift_pos_x = random.uniform(30, max(30, max_placement_x))
            gift_pos_y = random.uniform(30, max(30, max_placement_y))
            gift_item.setPos(gift_pos_x, gift_pos_y)
            
            self.apply_foreign_object_tint(gift_item) # Apply tint to show it's from remote
            scene.addItem(gift_item)
            
            # Static display for gift, no complex animation
            gift_item.setOpacity(0.0) # Start transparent
            # MODIFIED: For static testing, make it immediately visible
            gift_item.setOpacity(1.0)


            # Optional: Add a temporary "🎁 Gift!" text label above it
            gift_indicator_label = scene.addText("🎁 Gift!")
            label_font = QtGui.QFont("Fio UI", 10, QtGui.QFont.Bold)
            gift_indicator_label.setFont(label_font)
            gift_indicator_label.setDefaultTextColor(QtGui.QColor(255, 100, 100)) # Bright color
            label_x = gift_pos_x + (item_width / 2) - (gift_indicator_label.boundingRect().width() / 2)
            label_y = gift_pos_y - gift_indicator_label.boundingRect().height() - 5 # Above gift
            gift_indicator_label.setPos(label_x, label_y)
            gift_indicator_label.setZValue(gift_item.zValue() + 1) # Ensure label is on top
            # Make label disappear after a few seconds
            QtCore.QTimer.singleShot(4000, lambda item=gift_indicator_label: item.scene().removeItem(item) if item.scene() else None)

            return gift_item
        except Exception as e_gift:
            if self.debug_mode: self.logger.error(f"Error creating gift decoration: {e_gift}", exc_info=True)
            return None


    def remove_remote_squid(self, node_id_to_remove: str):
        """Removes visual components of a specific remote squid (used by fallback or direct management)."""
        if not self.logger: return
        if node_id_to_remove not in self.remote_squids: return # Not in this plugin's tracking
        
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return
        scene = self.tamagotchi_logic.user_interface.scene

        with self.remote_squids_lock: # Thread safety for self.remote_squids
            squid_display_elements = self.remote_squids.pop(node_id_to_remove, None)
        
        if squid_display_elements:
            visual_keys = ['visual', 'view_cone', 'id_text', 'status_text']
            for key in visual_keys:
                item_to_remove = squid_display_elements.get(key)
                if item_to_remove and item_to_remove.scene(): # Check if item has a scene
                    scene.removeItem(item_to_remove)
            
            # Remove associated connection line if managed by this plugin directly
            if node_id_to_remove in self.connection_lines:
                line = self.connection_lines.pop(node_id_to_remove)
                if line.scene(): scene.removeItem(line)
            
            if self.debug_mode: self.logger.debug(f"Fallback: Removed all visuals for remote squid {node_id_to_remove[-6:]}.")

        # Update UI status if network_node is still valid
        if self.network_node: 
            if self.status_widget: self.status_widget.update_peers(self.network_node.known_nodes if self.network_node else {})
            elif self.status_bar and hasattr(self.status_bar, 'update_peers_count'): self.status_bar.update_peers_count(len(self.network_node.known_nodes if self.network_node else {}))


    def remove_remote_object(self, full_clone_id: str):
        """Removes a specific cloned remote object (used by fallback or direct management)."""
        if not self.logger: return
        if full_clone_id not in self.remote_objects: return # Not in this plugin's tracking
        
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return
        scene = self.tamagotchi_logic.user_interface.scene

        with self.remote_objects_lock: # Thread safety for self.remote_objects
            object_clone_info = self.remote_objects.pop(full_clone_id, None)
        
        if object_clone_info:
            visual_item = object_clone_info.get('visual')
            if visual_item and visual_item.scene(): # Check if item has a scene
                scene.removeItem(visual_item)
            
            if self.debug_mode: self.logger.debug(f"Fallback: Removed remote object clone: {full_clone_id}.")


    def throw_rock_network(self, rock_graphics_item: QtWidgets.QGraphicsPixmapItem, direction_thrown: str):
        """Broadcasts a 'rock_throw' event when the local squid throws a rock."""
        if not self.logger: return
        if not self.network_node or not self.network_node.is_connected or not rock_graphics_item:
            return # Prerequisites not met

        try:
            rock_filename = getattr(rock_graphics_item, 'filename', "default_rock.png") # Get filename
            initial_pos = rock_graphics_item.pos() # Position when thrown
            
            rock_throw_payload = {
                'rock_data': {
                    'filename': rock_filename, 
                    'direction': direction_thrown,
                    'initial_pos_x': initial_pos.x(), 
                    'initial_pos_y': initial_pos.y(),
                    'scale': rock_graphics_item.scale() if hasattr(rock_graphics_item, 'scale') else 1.0,
                }
            }
            self.network_node.send_message('rock_throw', rock_throw_payload) # Send message
            if self.debug_mode:
                self.logger.debug(f"Broadcasted local rock throw: {os.path.basename(rock_filename)} towards {direction_thrown}.")
        except Exception as e_throw:
            if self.debug_mode: self.logger.error(f"Broadcasting rock throw failed: {e_throw}", exc_info=True)


    def cleanup(self):
        """Cleans up all resources used by the multiplayer plugin."""
        if self.logger is None: 
            emergency_logger = logging.getLogger(f"{mp_constants.PLUGIN_NAME}_CleanupEmergency")
            if not emergency_logger.hasHandlers(): emergency_logger.addHandler(logging.StreamHandler())
            emergency_logger.setLevel(logging.INFO)
            self.logger = emergency_logger
            self.logger.warning("Logger was None at the start of cleanup. Using emergency logger.")

        self.logger.info(f"Initiating {mp_constants.PLUGIN_NAME} cleanup...")
        self.is_setup = False # Mark as not setup to stop background threads/timers

        # Stop all QTimers
        timers_to_manage = [
            'message_process_timer', 'controller_update_timer', 'controller_creation_timer',
            'cleanup_timer_basic', 'connection_timer_basic', 'sync_timer'
        ]
        for timer_attr_name in timers_to_manage:
            timer_instance = getattr(self, timer_attr_name, None)
            if timer_instance and isinstance(timer_instance, QtCore.QTimer) and timer_instance.isActive():
                timer_instance.stop()
                if self.debug_mode: self.logger.debug(f"Stopped timer '{timer_attr_name}'.")
            setattr(self, timer_attr_name, None) # Clear reference

        # Sync thread is a daemon, will exit with app. Signal it to stop if it checks is_setup.
        if self.sync_thread and self.sync_thread.is_alive():
             if self.debug_mode: self.logger.info("Sync thread was active during cleanup. As a daemon, it will exit with app or when its loop condition (is_setup) fails.")
        self.sync_thread = None # Clear reference
        
        # NetworkNode cleanup
        if self.network_node:
            nn_ref = self.network_node # Temporary reference for cleanup
            self.network_node = None # Nullify early to prevent re-use during its own shutdown

            if nn_ref.is_connected: # Send leave message if connected
                try:
                    nn_ref.send_message(
                        'player_leave',
                        {'node_id': nn_ref.node_id, 'reason': 'plugin_unloaded_or_disabled'}
                    )
                except Exception as e_leave: # Socket might already be closed
                    if self.debug_mode: self.logger.error(f"Error sending player_leave message (socket may be closed): {e_leave}", exc_info=False) # No exc_info if expected
            
            # Stop and join the listener before closing its socket. Closing
            # only the socket left the reconnect loop running through New Game.
            nn_ref.close()

        # Cleanup visuals if entity_manager is not handling it or as a final sweep
        if self.entity_manager:
            self.entity_manager.cleanup_all() # Tell entity_manager to clean its own entities
        else: # Fallback: this plugin cleans its own directly managed visuals
            if self.tamagotchi_logic and hasattr(self.tamagotchi_logic, 'user_interface'):
                with self.remote_squids_lock:
                    for node_id_key in list(self.remote_squids.keys()): self.remove_remote_squid(node_id_key)
                with self.remote_objects_lock:
                    for clone_id_key in list(self.remote_objects.keys()): self.remove_remote_object(clone_id_key)
        
        self.remote_squids.clear()
        self.remote_objects.clear()
        self.connection_lines.clear() # Should be empty if lines removed correctly
        self.remote_squid_controllers.clear()

        # Update UI status
        if self.status_widget:
             if hasattr(self.status_widget, 'update_connection_status'): self.status_widget.update_connection_status(False)
             if hasattr(self.status_widget, 'update_peers'): self.status_widget.update_peers({})
             if hasattr(self.status_widget, 'add_activity'): self.status_widget.add_activity(f"{mp_constants.PLUGIN_NAME} has been shut down.")
        elif self.status_bar: # Fallback
            if hasattr(self.status_bar, 'update_network_status'): self.status_bar.update_network_status(False)
            if hasattr(self.status_bar, 'update_peers_count'): self.status_bar.update_peers_count(0)
            if hasattr(self.status_bar, 'showMessage'): self.status_bar.showMessage(f"{mp_constants.PLUGIN_NAME} plugin shut down.", 5000)
        
        self.logger.info(f"{mp_constants.PLUGIN_NAME} plugin cleanup process completed.")


    def handle_squid_move(self, node: NetworkNode, message: Dict, addr: tuple):
        """Handles discrete 'squid_move' messages (less frequent than full sync)."""
        if not self.logger: return
        
        payload = message.get('payload', {})
        sender_node_id = payload.get('node_id') # Assume payload contains node_id
        
        if not sender_node_id: 
            sender_node_id = message.get('node_id') # Fallback if NetworkNode added it to top level
            if not sender_node_id:
                if self.debug_mode: self.logger.warning("squid_move message missing sender_node_id.")
                return

        if self.network_node and sender_node_id == self.network_node.node_id: return # Ignore own move messages

        # Defer to entity_manager if available for visual updates
        if self.entity_manager:
            # Ensure payload matches what entity_manager.update_remote_squid expects
            # It needs x, y, direction, and other relevant fields from _get_squid_state
            self.entity_manager.update_remote_squid(sender_node_id, payload, is_new_arrival=False)
        elif sender_node_id in self.remote_squids: # Fallback basic update
            current_display_data = self.remote_squids[sender_node_id]
            visual = current_display_data.get('visual')
            if visual and all(k in payload for k in ['x', 'y', 'direction']):
                visual.setPos(payload['x'], payload['y'])
                self.update_remote_squid_image(current_display_data, payload['direction']) # Update image based on direction
            
            # Update stored data for this squid
            if 'data' in current_display_data:
                current_display_data['data'].update(payload) # Merge new data
                current_display_data['last_update'] = time.time()


    def handle_rock_throw(self, node: NetworkNode, message: Dict, addr: tuple):
        """Handles 'rock_throw' messages from remote players, creating a visual effect."""
        if not self.logger: return
        if not self.tamagotchi_logic or not hasattr(self.tamagotchi_logic, 'user_interface'): return
        
        scene = self.tamagotchi_logic.user_interface.scene
        payload_outer = message.get('payload', {}) # Payload from NetworkNode (contains original sender's payload)
        rock_throw_data = payload_outer.get('rock_data', {}) # Actual rock data
        
        # Get sender_node_id (NetworkNode should add this based on sender's address if not in payload)
        sender_node_id = payload_outer.get('node_id') or message.get('node_id') 
        
        if not rock_throw_data or not sender_node_id: 
            if self.debug_mode: self.logger.warning(f"Incomplete rock_throw message: data={rock_throw_data}, sender={sender_node_id}")
            return
        
        if self.network_node and sender_node_id == self.network_node.node_id: return # Ignore own rock throws

        if self.debug_mode: self.logger.debug(f"Received rock_throw from {sender_node_id[-6:]}, data: {rock_throw_data}")

        # Create visual for the thrown rock
        rock_filename = rock_throw_data.get('filename', os.path.join("images","rock.png")) # Default rock image
        try:
            pixmap = QtGui.QPixmap(rock_filename)
            if pixmap.isNull(): # Fallback if specified image fails
                pixmap = QtGui.QPixmap(os.path.join("images","rock.png")) 
            
            thrown_rock_item = QtWidgets.QGraphicsPixmapItem(pixmap)
            initial_x = rock_throw_data.get('initial_pos_x', scene.width()/2) # Default to center
            initial_y = rock_throw_data.get('initial_pos_y', scene.height()/2)
            thrown_rock_item.setPos(initial_x, initial_y)
            thrown_rock_item.setScale(rock_throw_data.get('scale', 0.8)) # Use scale from payload
            thrown_rock_item.setZValue(20) # High Z-value to be visible
            
            self.apply_foreign_object_tint(thrown_rock_item) # Mark as from remote
            scene.addItem(thrown_rock_item)
            
            # Static display for testing - no animation
            # The rock will just appear and then be removed if it goes off-screen or by other logic.
            # For a simple effect, you could make it disappear after a short time.
            if self.debug_mode: self.logger.debug(f"Static remote rock '{os.path.basename(rock_filename)}' displayed from {sender_node_id[-6:]}.")
            QtCore.QTimer.singleShot(1500, lambda item=thrown_rock_item: item.scene().removeItem(item) if item.scene() else None)


        except Exception as e_rock_throw_vis:
            if self.debug_mode: self.logger.error(f"Error visualizing remote rock throw: {e_rock_throw_vis}", exc_info=True)


    def handle_state_update(self, node: NetworkNode, message: Dict, addr: tuple):
        """Handles generic 'state_update' messages. Could be used for various game events."""
        if not self.logger: return
        
        payload = message.get('payload', {})
        # Sender ID might be in top-level message from NetworkNode or within payload
        sender_node_id = message.get('node_id') or payload.get('node_id') 

        if self.debug_mode: self.logger.debug(f"Received generic 'state_update' from {sender_node_id[-6:] if sender_node_id else 'Unknown'}. Payload: {payload}")
        
        # Example: If state_update contains specific info about a remote squid's special action
        # if sender_node_id and 'special_action' in payload:
        #     action_type = payload['special_action']
        #     if self.entity_manager and hasattr(self.entity_manager, 'trigger_remote_squid_special_effect'):
        #         self.entity_manager.trigger_remote_squid_special_effect(sender_node_id, action_type, payload)
        #     elif self.debug_mode:
        #         self.logger.info(f"Remote squid {sender_node_id[-6:]} performed special action: {action_type}")

        # Add more specific logic here based on the content and purpose of 'state_update' messages.
