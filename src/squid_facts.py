import random

SQUID_FACTS = [
    "Dosidicus gigas is the scientific name for the Humboldt squid.",
    "Humboldt squid can reach a mantle length of 1.5 m (5 ft).",
    "Cephalopods have a hard, parrot-like beak!",
    "Cephalopod blood is blue because it contains copper.",
    "Humboldt squid thrive in the ocean's Oxygen Minimum Zone.",
    "A squid's beak is made of hard chitin and is incredibly strong.",
    "Some squid can reach speeds of 25 km/h!",
    "Humboldt squid sometimes eat members of their own species.",
    "The Kraken is a legendary, ship-sinking gigantic squid",
    "Cephalopods are among the fastest-growing marine invertebrates.",
    "Giant squid can reach lengths of around 13 m (43 ft).",
    "Squids use jet propulsion to move quickly through the water.",
    "Squids breathe using gills located inside their mantle.",

    "Three hearts: two pump blood to the gills, one to the body!",
    "Squids have 8 arms and 2 specialised feed tentacles.",
    "A squid's brain is shaped like a doughnut!",
    "Squid's oesophagus passes through the middle of its brain!",
    "Squids have enormous eyes relative to their body size.",
    "Internal structure called a pen supports a squid's body.",
    "Some squid have toothed suckers to grip slippery prey.",
    "Squids can change colour in fractions of a second!",
    "Some deep-sea squid produce their own light.",
    "Some squid use glowing light to hide from predators",
    "Squid ink creates decoy clouds to confuse predators.",
    "Some squid can detach arms to escape predators!",
    "Cephalopods display colour but have limited colour vision.",
    "Some squid can launch themselves out of the water and glide!",
    "Flying squid can glide through air for over 30 metres!",
    "Squids can swim backwards using jet propulsion.",
    "Humboldt squid sometimes hunt together in groups.",
    "Some squid use glowing tentacles to lure unsuspecting prey!",
    "Squids can squeeze through surprisingly narrow gaps.",

    "Bobtail squid use glowing bacteria as camouflage",
    "Glass squid are almost completely transparent!",
    "The vampire squid is not a true squid!",
]


def get_random_fact():
    """Return a random squid fact."""
    return random.choice(SQUID_FACTS)
