import configparser
import os
import random
import sys
from ast import literal_eval

class ConfigManager:
    """
    Configuration manager for Dosidicus-2.
    
    Handles loading/saving of config.ini and provides typed accessors
    for all configuration values including animation styles.
    """
    
    # Available animation styles - UPDATED to include all styles
    ANIMATION_STYLES = ['vibrant', 'subtle', 'neural', 'none', 'electric', 'zen', 'neon']
    
    def __init__(self, config_filename="config.ini"):
        # Check if we are running as a frozen executable (Auto-Py-To-Exe)
        if getattr(sys, 'frozen', False):
            # If frozen, the config file should be next to the .exe
            base_path = os.path.dirname(sys.executable)
        else:
            # If running from source (Dev), we are in /src/config_manager.py
            # So we need to go up one level to find config.ini
            current_dir = os.path.dirname(os.path.abspath(__file__))
            base_path = os.path.dirname(current_dir) # Go up to parent folder

        self.config_path = os.path.join(base_path, config_filename)
        
        self.config = configparser.ConfigParser()
        # Cache for get_neurogenesis_config() – rebuilt lazily and invalidated
        # whenever the config is reloaded or saved. Avoids ~50 configparser
        # parses on every simulation tick (this getter is called per-frame).
        self._neuro_config_cache = None
        self.load_config()

    def load_config(self):
        if not os.path.exists(self.config_path):
            self.create_default_config()
        self.config.read(self.config_path)
        # Config values may have changed on disk – drop the cached dict.
        self._neuro_config_cache = None

    def create_default_config(self):
        
        self.config['General'] = {
            'language': 'en'
        }

        # Debug section
        self.config['Debug'] = {
            'multiplayer_debug': 'False'
        }

        # Rock Interactions
        self.config['RockInteractions'] = {
            'pickup_probability': '0.7',
            'throw_probability': '0.4',
            'min_carry_duration': '4.0',
            'max_carry_duration': '10.0',
            'cooldown_after_throw': '10.0',
            'happiness_boost': '9',
            'satisfaction_boost': '11',
            'anxiety_reduction': '9',
            'memory_decay_rate': '0.98',
            'max_rock_memories': '10'
        }

        # Poop Interactions - NEW SECTION
        self.config['PoopInteractions'] = {
            'pickup_probability': '0.2',
            'throw_probability': '0.3',
            'min_carry_duration': '2.0',
            'max_carry_duration': '9.0',
            'cooldown_after_throw': '10.0',
        }

        # Decorations Message System - NEW SECTION
        self.config['Decorations'] = {
            'message_enabled': 'True',
            'message_max_shows': '3',
            'message_min_interval': '120.0',  # 2 minutes in seconds
            'message_max_interval': '300.0'   # 5 minutes in seconds
        }

        # Neurogenesis
        self.config['Neurogenesis'] = {
            'enabled': 'True',
            'showmanship': 'True',
            'pruning_enabled': 'True',  # NEW KEY
            'cooldown': '60.0',
            'per_type_cooldown': '30.0',
            'max_novelty_neurons': '5',  # NEW KEY
            'pattern_threshold': '3',  # NEW KEY
            'experience_buffer_size': '30',  # NEW KEY
            'min_utility_for_keep': '0.2',  # NEW KEY
            'max_neurons': '100',
            'initial_neuron_count': '7',
            'max_hebbian_pairs': '2'
        }

        # Specialist Neuron Cap (Important!)
        self.config['Neurogenesis.SpecialisationCaps'] = {
            'novelty_object_investigation': '8',
        }

        # Neurogenesis Triggers
        self.config['Neurogenesis.Novelty'] = {
            'enabled': 'True',
            'threshold': '3.0',
            'decay_rate': '0.85',
            'max_counter': '10.0',
            'min_curiosity': '0.3',
            'adventurous_modifier': '1.2',
            'timid_modifier': '0.8'
        }

        self.config['Neurogenesis.Stress'] = {
            'enabled': 'True',
            'threshold': '2.0',
            'decay_rate': '0.85',
            'max_counter': '10.0',
            'min_anxiety': '0.4',
            'timid_modifier': '1.5',
            'energetic_modifier': '0.7'
        }

        self.config['Neurogenesis.Reward'] = {
            'enabled': 'True',
            'threshold': '2.5',
            'decay_rate': '0.85',
            'max_counter': '8.0',
            'min_satisfaction': '0.5',
            'boost_multiplier': '1.1'
        }

        # Neuron Properties
        self.config['Neurogenesis.NeuronProperties'] = {
            'base_activation': '0.5',
            'position_variance': '75',
            'default_connections': 'True',
            'connection_strength': '0.35',
            'reciprocal_strength': '0.15',
            'randomize_start_positions': 'True',  # NEW KEY
            'canvas_padding': '60',  # NEW KEY
            'centering_force': '0.02',  # NEW KEY
            'force_bounds': 'True'  # NEW KEY
        }

        # Appearance
        self.config['Neurogenesis.Appearance'] = {
            'novelty_color': '255,255,150',
            'stress_color': '255,150,150',
            'reward_color': '150,255,150',
            'novelty_shape': 'triangle',
            'stress_shape': 'square',
            'reward_shape': 'circle'
        }

        # Visual Effects
        self.config['Neurogenesis.VisualEffects'] = {
            'highlight_duration': '5.0',
            'highlight_radius': '40',
            'pulse_effect': 'True',
            'pulse_speed': '0.5',
            'animation_style': 'pattern_1'  # NEW KEY
        }

        # Hebbian Learning - NEW SECTION
        self.config['Hebbian'] = {
            'learning_interval': '30',
            'base_learning_rate': '0.1',
            'weight_decay': '0.01',
            'min_weight': '-1.0',
            'max_weight': '1.0',
            'max_hebbian_pairs': '2'
        }

        # Link Blink - NEW SECTION
        self.config['LinkBlink'] = {
            'interval_min': '8.0',
            'interval_max': '20.0',
            'blink_duration': '2.0'
        }

        # ----------  ANIMATION STYLES  ----------
        # All animation style configurations - UPDATED
        self.config['Animation'] = {
            'style': 'vibrant'
        }

        self.config['Animation.Electric'] = {
            'use_thick_lines': 'True',
            'line_base_width': '2.5',
            'line_colour_positive': '0,255,255',
            'line_colour_negative': '255,0,255',
            'line_alpha': '255'
        }

        self.config['Animation.Zen'] = {
            'use_thick_lines': 'False',
            'line_base_width': '1.0',
            'line_colour_positive': '60,60,60',
            'line_colour_negative': '120,120,120',
            'line_alpha': '120'
        }

        self.config['Animation.Neon'] = {
            'use_thick_lines': 'True',
            'line_base_width': '1.8',
            'line_colour_positive': '0,255,120',
            'line_colour_negative': '255,50,205',
            'line_alpha': '240'
        }

        # Display Settings
        self.config['Display'] = {
            'neuron_label_font_size': '6',
            'neuron_radius': '14',  # Updated to match current default
            'connection_line_width': '1.5',
            'button_font_size': '16',
            'button_width': '140',
            'button_height': '60',
            'button_spacing': '20',
            'brain_tool_width': '800',
            'brain_tool_height': '900'
        }

        # Designer Settings
        self.config['Designer'] = {
            'designer_min_neuron_distance': '100',
            'designer_max_neuron_distance': '600'
        }

        with open(self.config_path, 'w') as f:
            self.config.write(f)

    def get_hebbian_pairs_per_cycle(self):
        """Return the number of neuron pairs that should be updated each Hebbian cycle."""
        # Check Hebbian section first, fallback to Neurogenesis
        if self.config.has_section('Hebbian'):
            return self.config.getint('Hebbian', 'max_hebbian_pairs', fallback=2)
        return self.config.getint('Neurogenesis', 'max_hebbian_pairs', fallback=2)

    def get_showmanship_enabled(self):
        """Return whether showmanship is enabled.

        Purely presentational. When enabled, a grown neuron gets an evocative
        name drawn from its specialisation ("anxiety_reduction") instead of the
        systematic one ("stress_anxiety_regulation"). It changes nothing about
        when or why a neuron is created.
        """
        return self.config.getboolean('Neurogenesis', 'showmanship', fallback=True)


    def get_lifecycle_config(self):
        """Reproduction and parental starvation. See src/lifecycle.py.

        Every value falls back to lifecycle.DEFAULT_CONFIG, so a config.ini
        written before the section existed behaves exactly as the defaults.
        """
        from .lifecycle import DEFAULT_CONFIG
        values = dict(DEFAULT_CONFIG)
        if self.config.has_section('Lifecycle'):
            for key, default in DEFAULT_CONFIG.items():
                try:
                    values[key] = self.config.getfloat('Lifecycle', key, fallback=default)
                except ValueError:
                    values[key] = default
        values['mating_chance'] = max(0.0, min(1.0, values['mating_chance']))
        values['mating_contact_seconds'] = max(0.0, values['mating_contact_seconds'])
        values['starvation_hunger'] = max(0.0, min(100.0, values['starvation_hunger']))
        values['neglect_hunger'] = max(0.0, min(100.0, values['neglect_hunger']))
        values['neglect_seconds'] = max(0.0, values['neglect_seconds'])
        values['sickness_seconds'] = max(0.0, values['sickness_seconds'])
        values['maturity_seconds'] = max(0.0, values['maturity_seconds'])
        values['hatchling_size'] = max(0.2, min(1.0, values['hatchling_size']))
        values['growing_seconds'] = max(0.0, values['growing_seconds'])
        return values

    def get_multiplayer_risk_notice_shown(self):
        """Whether the player has been told multiplayer can cost the squid its life."""
        return self.config.getboolean('Multiplayer', 'risk_notice_shown', fallback=False)

    def set_multiplayer_risk_notice_shown(self, shown=True):
        if not self.config.has_section('Multiplayer'):
            self.config.add_section('Multiplayer')
        self.config.set('Multiplayer', 'risk_notice_shown', str(bool(shown)))
        self._save_config()

    def get_multiplayer_friends(self):
        """Tanks the player linked to over the internet, as
        [(ip, port, invitation)] - so a friend added once is still a friend
        the next time the game is started."""
        raw = self.config.get('Multiplayer', 'friends', fallback='')
        friends = []
        for entry in raw.split(','):
            parts = entry.strip().split(':')
            if len(parts) < 2:
                continue
            try:
                friends.append((parts[0], int(parts[1]),
                                int(parts[2]) if len(parts) > 2 else 0))
            except ValueError:
                continue
        return friends

    def set_multiplayer_friends(self, friends):
        if not self.config.has_section('Multiplayer'):
            self.config.add_section('Multiplayer')
        self.config.set('Multiplayer', 'friends', ','.join(
            f"{ip}:{int(port)}:{int(invitation)}" for ip, port, invitation in friends))
        self._save_config()

    def get_multiplayer_stun_server(self):
        """host:port of the server asked "what is my address?" when the
        player wants a friend code. Empty turns the question off."""
        return self.config.get('Multiplayer', 'stun_server',
                               fallback='stun.l.google.com:19302').strip()

    def get_facts_enabled(self):
        return self.config.getboolean('Facts', 'enabled', fallback=True)

    def get_fact_interval_ms(self):
        mins = self.config.getint('Facts', 'interval_minutes', fallback=5)
        return mins * 60 * 1000

    def get_fact_display_ms(self):
        secs = self.config.getint('Facts', 'display_seconds', fallback=18)
        return secs * 1000

    def get_rock_config(self):
        return {
            'pickup_prob': float(self.config['RockInteractions']['pickup_probability']),
            'throw_prob': float(self.config['RockInteractions']['throw_probability']),
            'min_carry_duration': float(self.config['RockInteractions']['min_carry_duration']),
            'max_carry_duration': float(self.config['RockInteractions']['max_carry_duration']),
            'cooldown_after_throw': float(self.config['RockInteractions']['cooldown_after_throw']),
            'happiness_boost': int(self.config['RockInteractions']['happiness_boost']),
            'satisfaction_boost': int(self.config['RockInteractions']['satisfaction_boost']),
            'anxiety_reduction': int(self.config['RockInteractions']['anxiety_reduction']),
            'memory_decay_rate': float(self.config['RockInteractions']['memory_decay_rate']),
            'max_rock_memories': int(self.config['RockInteractions']['max_rock_memories'])
        }
    
    def get_poop_config(self):
        """NEW METHOD: Get poop interaction configuration"""
        # Fallback dictionary in case section is missing
        defaults = {
            'pickup_prob': 0.2,
            'throw_prob': 0.3,
            'min_carry_duration': 2.0,
            'max_carry_duration': 9.0,
            'cooldown_after_throw': 10.0,
        }

        if self.config.has_section('PoopInteractions'):
            section = self.config['PoopInteractions']
            return {
                'pickup_prob': float(section.get('pickup_probability', defaults['pickup_prob'])),
                'throw_prob': float(section.get('throw_probability', defaults['throw_prob'])),
                'min_carry_duration': float(section.get('min_carry_duration', defaults['min_carry_duration'])),
                'max_carry_duration': float(section.get('max_carry_duration', defaults['max_carry_duration'])),
                'cooldown_after_throw': float(section.get('cooldown_after_throw', defaults['cooldown_after_throw']))
            }
        return defaults
    
    def get_decorations_config(self):
        """NEW METHOD: Get decorations message system configuration"""
        return {
            'message_enabled': self.config.getboolean('Decorations', 'message_enabled', fallback=True),
            'message_max_shows': self.config.getint('Decorations', 'message_max_shows', fallback=3),
            'message_min_interval': self.config.getfloat('Decorations', 'message_min_interval', fallback=120.0),
            'message_max_interval': self.config.getfloat('Decorations', 'message_max_interval', fallback=300.0)
        }
    
    def get_specialisation_caps(self):
        """Return dict {specialisation_name: int_max}"""
        caps = {}
        if self.config.has_section('Neurogenesis.SpecialisationCaps'):
            for spec, val in self.config.items('Neurogenesis.SpecialisationCaps'):
                caps[spec] = int(val)
        return caps

    def get_neurogenesis_config(self):
        """Returns the complete neurogenesis configuration as a dictionary.

        The result is memoised because this method rebuilds a large nested
        dictionary from ~50 configparser lookups, and it is called on every
        simulation tick (via the input-neuron hooks and output monitor).
        The cache is invalidated in load_config()/_save_config() whenever the
        underlying configuration changes.
        """
        if self._neuro_config_cache is not None:
            return self._neuro_config_cache

        self._neuro_config_cache = {
            'general': {
                'enabled': self.config.getboolean('Neurogenesis', 'enabled', fallback=True),
                'showmanship': self.config.getboolean('Neurogenesis', 'showmanship', fallback=True),
                'pruning_enabled': self.config.getboolean('Neurogenesis', 'pruning_enabled', fallback=True),  # NEW KEY
                'cooldown': self.config.getfloat('Neurogenesis', 'cooldown', fallback=60.0),
                'per_type_cooldown': self.config.getfloat('Neurogenesis', 'per_type_cooldown', fallback=30.0),
                'max_novelty_neurons': self.config.getint('Neurogenesis', 'max_novelty_neurons', fallback=5),  # NEW KEY
                'pattern_threshold': self.config.getint('Neurogenesis', 'pattern_threshold', fallback=3),  # NEW KEY
                'experience_buffer_size': self.config.getint('Neurogenesis', 'experience_buffer_size', fallback=30),  # NEW KEY
                'min_utility_for_keep': self.config.getfloat('Neurogenesis', 'min_utility_for_keep', fallback=0.2),  # NEW KEY
                'max_neurons': self.config.getint('Neurogenesis', 'max_neurons', fallback=100),
                'initial_neuron_count': self.config.getint('Neurogenesis', 'initial_neuron_count', fallback=7),
                'max_hebbian_pairs': self.config.getint('Neurogenesis', 'max_hebbian_pairs', fallback=2)
            },
            'triggers': {
                'novelty': {
                    'enabled': self.config.getboolean('Neurogenesis.Novelty', 'enabled', fallback=True),
                    'threshold': self.config.getfloat('Neurogenesis.Novelty', 'threshold', fallback=3.0),
                    'decay_rate': self.config.getfloat('Neurogenesis.Novelty', 'decay_rate', fallback=0.85),
                    'max_counter': self.config.getfloat('Neurogenesis.Novelty', 'max_counter', fallback=10.0),
                    'min_curiosity': self.config.getfloat('Neurogenesis.Novelty', 'min_curiosity', fallback=0.3),
                    'personality_modifiers': {
                        'adventurous': self.config.getfloat('Neurogenesis.Novelty', 'adventurous_modifier', fallback=1.2),
                        'timid': self.config.getfloat('Neurogenesis.Novelty', 'timid_modifier', fallback=0.8)
                    }
                },
                'stress': {
                    'enabled': self.config.getboolean('Neurogenesis.Stress', 'enabled', fallback=True),
                    'threshold': self.config.getfloat('Neurogenesis.Stress', 'threshold', fallback=2.0),
                    'decay_rate': self.config.getfloat('Neurogenesis.Stress', 'decay_rate', fallback=0.85),
                    'max_counter': self.config.getfloat('Neurogenesis.Stress', 'max_counter', fallback=10.0),
                    'min_anxiety': self.config.getfloat('Neurogenesis.Stress', 'min_anxiety', fallback=0.4),
                    'personality_modifiers': {
                        'timid': self.config.getfloat('Neurogenesis.Stress', 'timid_modifier', fallback=1.5),
                        'energetic': self.config.getfloat('Neurogenesis.Stress', 'energetic_modifier', fallback=0.7)
                    }
                },
                'reward': {
                    'enabled': self.config.getboolean('Neurogenesis.Reward', 'enabled', fallback=True),
                    'threshold': self.config.getfloat('Neurogenesis.Reward', 'threshold', fallback=2.5),
                    'decay_rate': self.config.getfloat('Neurogenesis.Reward', 'decay_rate', fallback=0.85),
                    'max_counter': self.config.getfloat('Neurogenesis.Reward', 'max_counter', fallback=8.0),
                    'min_satisfaction': self.config.getfloat('Neurogenesis.Reward', 'min_satisfaction', fallback=0.5),
                    'boost_multiplier': self.config.getfloat('Neurogenesis.Reward', 'boost_multiplier', fallback=1.1)
                }
            },
            'neuron_properties': {
                'base_activation': self.config.getfloat('Neurogenesis.NeuronProperties', 'base_activation', fallback=0.5),
                'position_variance': self.config.getint('Neurogenesis.NeuronProperties', 'position_variance', fallback=75),
                'default_connections': self.config.getboolean('Neurogenesis.NeuronProperties', 'default_connections', fallback=True),
                'connection_strength': self.config.getfloat('Neurogenesis.NeuronProperties', 'connection_strength', fallback=0.35),
                'reciprocal_strength': self.config.getfloat('Neurogenesis.NeuronProperties', 'reciprocal_strength', fallback=0.15),
                'randomize_start_positions': self.config.getboolean('Neurogenesis.NeuronProperties', 'randomize_start_positions', fallback=True),  # NEW KEY
                'canvas_padding': self.config.getint('Neurogenesis.NeuronProperties', 'canvas_padding', fallback=60),  # NEW KEY
                'centering_force': self.config.getfloat('Neurogenesis.NeuronProperties', 'centering_force', fallback=0.02),  # NEW KEY
                'force_bounds': self.config.getboolean('Neurogenesis.NeuronProperties', 'force_bounds', fallback=True)  # NEW KEY
            },
            'designer': {
                'min_neuron_distance': self.config.getint('Designer', 'designer_min_neuron_distance', fallback=100),
                'max_neuron_distance': self.config.getint('Designer', 'designer_max_neuron_distance', fallback=600)
            },
            'appearance': {
                'colors': {
                    'novelty': [int(x) for x in self.config.get('Neurogenesis.Appearance', 'novelty_color', fallback='255,255,150').split(',')],
                    'stress': [int(x) for x in self.config.get('Neurogenesis.Appearance', 'stress_color', fallback='255,150,150').split(',')],
                    'reward': [int(x) for x in self.config.get('Neurogenesis.Appearance', 'reward_color', fallback='150,255,150').split(',')]
                },
                'shapes': {
                    'novelty': self.config.get('Neurogenesis.Appearance', 'novelty_shape', fallback='triangle'),
                    'stress': self.config.get('Neurogenesis.Appearance', 'stress_shape', fallback='square'),
                    'reward': self.config.get('Neurogenesis.Appearance', 'reward_shape', fallback='circle')
                }
            },
            'visual_effects': {
                'highlight_duration': self.config.getfloat('Neurogenesis.VisualEffects', 'highlight_duration', fallback=5.0),
                'highlight_radius': self.config.getint('Neurogenesis.VisualEffects', 'highlight_radius', fallback=40),
                'pulse_effect': self.config.getboolean('Neurogenesis.VisualEffects', 'pulse_effect', fallback=True),
                'pulse_speed': self.config.getfloat('Neurogenesis.VisualEffects', 'pulse_speed', fallback=0.5),
                'animation_style': self.config.get('Neurogenesis.VisualEffects', 'animation_style', fallback='pattern_1')  # NEW KEY
            }
        }
        return self._neuro_config_cache

    def get_hebbian_config(self):
        """NEW METHOD: Get Hebbian learning configuration"""
        return {
            'learning_interval': self.config.getint('Hebbian', 'learning_interval', fallback=30),
            'base_learning_rate': self.config.getfloat('Hebbian', 'base_learning_rate', fallback=0.1),
            'weight_decay': self.config.getfloat('Hebbian', 'weight_decay', fallback=0.01),
            'min_weight': self.config.getfloat('Hebbian', 'min_weight', fallback=-1.0),
            'max_weight': self.config.getfloat('Hebbian', 'max_weight', fallback=1.0),
            'max_hebbian_pairs': self.config.getint('Hebbian', 'max_hebbian_pairs', fallback=2)
        }

    def get_linkblink_config(self):
        """NEW METHOD: Get link blink animation configuration"""
        return {
            'interval_min': self.config.getfloat('LinkBlink', 'interval_min', fallback=8.0),
            'interval_max': self.config.getfloat('LinkBlink', 'interval_max', fallback=20.0),
            'blink_duration': self.config.getfloat('LinkBlink', 'blink_duration', fallback=2.0)
        }

    def get_random_carry_duration(self):
        """Returns random duration between min and max carry duration"""
        config = self.get_rock_config()
        return random.uniform(config['min_carry_duration'], config['max_carry_duration'])

    def _parse_config_value(self, value):
        """Parse configuration values that might contain comments"""
        # Remove everything after comment markers
        for comment_marker in [';', '#', '//']:
            if comment_marker in value:
                value = value.split(comment_marker)[0]
        
        value = value.strip()
        
        # Try to convert to appropriate type
        if value.lower() == 'true':
            return True
        elif value.lower() == 'false':
            return False
        elif value.isdigit():
            return int(value)
        try:
            return float(value)
        except ValueError:
            return value

    # =========================================================================
    # ANIMATION STYLE CONFIGURATION
    # =========================================================================
    
    def get_animation_style(self) -> str:
        """
        Get the current animation style name.
        
        Returns one of: 'vibrant', 'subtle', 'neural', 'none', 'electric', 'zen', 'neon'
        """
        from .animation_styles import DEFAULT_ANIMATION_STYLE
        if not self.config.has_section('Animation'):
            return DEFAULT_ANIMATION_STYLE
        return self.config.get('Animation', 'style',
                               fallback=DEFAULT_ANIMATION_STYLE).lower()
    
    def set_animation_style(self, style_name: str) -> bool:
        """
        Set the animation style and save to config.
        
        Args:
            style_name: One of 'vibrant', 'subtle', 'neural', 'electric', 'zen', 'neon'
            
        Returns:
            True if style was set, False if invalid style name
        """
        style_lower = style_name.lower()
        if style_lower not in self.ANIMATION_STYLES:
            print(f"⚠️ Invalid animation style: {style_name}. "
                  f"Available: {self.ANIMATION_STYLES}")
            return False
        
        if not self.config.has_section('Animation'):
            self.config.add_section('Animation')
        
        self.config.set('Animation', 'style', style_lower)
        self._save_config()
        return True
    
    def get_animation_config(self, style_name: str = None) -> dict:
        """
        Get animation configuration for a specific style.
        
        This provides config values that can override the dataclass defaults
        in animation_styles.py, allowing user customization via config.ini.
        
        Args:
            style_name: Style to get config for (defaults to current style)
            
        Returns:
            Dictionary of animation parameters
        """
        if style_name is None:
            style_name = self.get_animation_style()
        
        section_name = f'Animation.{style_name.capitalize()}'
        
        # Default values for each style
        defaults = {
            'vibrant': {
                'use_thick_lines': 'True',
                'pulse_colour': '255,220,50',
                'pulse_alpha': '240',
                'pulse_duration': '1.8',
                'pulse_speed': '1.0',
                'line_base_width': '1.5',
                'line_colour_positive': '50,220,50',
                'line_colour_negative': '255,60,60',
                'line_alpha': '220',
            },
            'subtle': {
                'use_thick_lines': 'False',
                'pulse_colour': '200,200,150',
                'pulse_alpha': '160',
                'pulse_duration': '2.5',
                'pulse_speed': '0.8',
                'line_base_width': '0.8',
                'line_colour_positive': '80,160,80',
                'line_colour_negative': '180,80,80',
                'line_alpha': '140',
            },
            'neural': {
                'use_thick_lines': 'False',
                'pulse_colour': '180,230,255',
                'pulse_alpha': '200',
                'pulse_duration': '0.9',
                'pulse_speed': '1.1',
                'line_base_width': '1.0',
                'line_colour_positive': '100,200,255',
                'line_colour_negative': '255,120,100',
                'line_alpha': '180',
                'neural_base_colour_positive': '100,200,255',
                'neural_base_colour_negative': '255,120,100',
                'neural_base_alpha': '180',
            },
            'electric': {
                'use_thick_lines': 'True',
                'pulse_colour': '255,255,255',
                'pulse_alpha': '255',
                'pulse_duration': '0.15',
                'pulse_speed': '4.0',
                'line_base_width': '2.5',
                'line_colour_positive': '0,255,255',
                'line_colour_negative': '255,0,255',
                'line_alpha': '255',
            },
            'zen': {
                'use_thick_lines': 'False',
                'pulse_colour': '200,200,200',
                'pulse_alpha': '120',
                'pulse_duration': '3.0',
                'pulse_speed': '0.5',
                'line_base_width': '1.0',
                'line_colour_positive': '60,60,60',
                'line_colour_negative': '120,120,120',
                'line_alpha': '120',
            },
            'neon': {
                'use_thick_lines': 'True',
                'pulse_colour': '255,255,255',
                'pulse_alpha': '255',
                'pulse_duration': '0.3',
                'pulse_speed': '3.5',
                'line_base_width': '1.8',
                'line_colour_positive': '0,255,120',
                'line_colour_negative': '255,50,205',
                'line_alpha': '240',
            }
        }
        
        style_defaults = defaults.get(style_name.lower(), defaults['vibrant'])
        
        # Override with config file values if section exists
        if self.config.has_section(section_name):
            for key in style_defaults:
                if self.config.has_option(section_name, key):
                    style_defaults[key] = self.config.get(section_name, key)
        
        return style_defaults
    
    def get_available_animation_styles(self) -> list:
        """Return list of available animation style names."""
        return list(self.ANIMATION_STYLES)
    
    def get_display_config(self):
        """Get display configuration settings"""
        return {
            'neuron_label_font_size': self.config.getint('Display', 'neuron_label_font_size', fallback=6),
            'neuron_radius': self.config.getint('Display', 'neuron_radius', fallback=14),
            'connection_line_width': self.config.getfloat('Display', 'connection_line_width', fallback=1.5),
            'button_font_size': self.config.getint('Display', 'button_font_size', fallback=16),
            'button_width': self.config.getint('Display', 'button_width', fallback=140),
            'button_height': self.config.getint('Display', 'button_height', fallback=60),
            'button_spacing': self.config.getint('Display', 'button_spacing', fallback=20),
            # Size the Brain Tool window opens at. It remains freely resizable.
            'brain_tool_width': self.config.getint('Display', 'brain_tool_width', fallback=800),
            'brain_tool_height': self.config.getint('Display', 'brain_tool_height', fallback=900)
        }
    
    def is_designer_position_valid(self, x, y, existing_positions, center_x=0, center_y=0):
        """
        Checks if a position is valid based on designer config constraints.
        
        Args:
            x, y: The proposed coordinates.
            existing_positions: List of tuples [(x,y), ...] or objects with .x, .y attributes.
            center_x, center_y: The origin point to measure max distance from (default 0,0).
            
        Returns:
            True if valid, False if it violates designer constraints.
        """
        import math
        
        # Load constraints from the new Designer section
        min_dist = self.config.getint('Designer', 'designer_min_neuron_distance', fallback=100)
        max_dist = self.config.getint('Designer', 'designer_max_neuron_distance', fallback=600)

        # 1. Check Max Distance (Radius from center)
        dist_from_center = math.sqrt((x - center_x)**2 + (y - center_y)**2)
        if dist_from_center > max_dist:
            return False

        # 2. Check Min Distance (Proximity to other neurons)
        for pos in existing_positions:
            # Handle both tuples and objects with .x .y attributes
            if hasattr(pos, 'x') and hasattr(pos, 'y'):
                ex, ey = pos.x, pos.y
            else:
                ex, ey = pos[0], pos[1]
                
            dist_to_neighbor = math.sqrt((x - ex)**2 + (y - ey)**2)
            if dist_to_neighbor < min_dist:
                return False

        return True


    def _save_config(self):
        """Save the current configuration to file."""
        # Settings may have been mutated before this call – drop the cache so
        # the next get_neurogenesis_config() rebuild reflects the new values.
        self._neuro_config_cache = None
        try:
            with open(self.config_path, 'w') as f:
                self.config.write(f)
        except Exception as e:
            print(f"⚠️ Failed to save config: {e}")

    def get_language(self):
        if not self.config.has_section('General'):
            return 'en'
        return self.config.get('General', 'language', fallback='en').lower()