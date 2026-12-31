# Changelog

## 3.5.1

- **Squids grow up!**
   - A squid hatches small and is full size after six minutes, a minute for each year
   - A squid that is still growing makes a smaller ink cloud
   - `hatchling_size` and `growing_seconds` in `config.ini` change this, or turn it off
- **An egg hatches in one unbroken scene**
   - When its parent dies the egg grows and moves to the middle, a step a second, and cracks there, and the hatchling appears in its shell
   - No squid inks while an egg is on the screen
- Sleep heals a fed, healthy squid a little, but never above 90 health
- Fixed: the text of an achievement always fits in its pop-up
- The Smoke Screen achievement has a cloud for its icon, not a heart
- German is complete: 493 missing texts added, and a squid is now a "Kalmar"
- Fixed: the FEED, CLEAN and MEDICINE buttons no longer disappear when a new squid hatches
- Fixed: cleaning removes every poop, also at the left edge of the tank and in saved games, where some could never be cleaned
- Fixed: a sleeping squid keeps its own size and colour
- Fixed: a squid stops at its food instead of swimming past it at higher speeds
- Fixed: a crash at startup when run from source with the newest PyQt5
- Fixed: the game starts on Python 3.9 again
- New example squid: Cuthbert
- Updated squid facts

Thanks to [Joshua-Anojulu](https://github.com/Joshua-Anojulu) for the growing, sleeping, food and Python 3.9 changes.

## 3.5.0

Everything since 3.2.0.

### Multiplayer over the internet

- **Friend codes.** Two players anywhere can link their tanks: each presses
  *Get my code* in the Friends window, sends the code to the other, and enters
  the other's. Codes are 15 letters and digits in three groups, such as
  `4KQ7M-2D0HX-9T1VB`; a mistyped code is refused rather than followed, and
  *Copy code* puts it on the clipboard. A direct IP address works too.
- **Phones and computers together.** The Android game now uses the same
  network as the desktop game. A phone's squid can visit a computer's tank and
  a computer's squid can visit a phone's, with the same codes. The phone has a
  new *Menu > Friends (internet play)* screen.
- **Up to four squid in a tank:** the resident and three visitors.
- **A squid keeps its colour** in other tanks: a pink squid is pink wherever
  it visits.
- **Visitors' names** above their heads are easier to read.
- **Safer by default.** A tank ignores anyone on the internet who does not
  show its code's invitation, and stops accepting codes for a minute if
  somebody starts guessing.
- **Fixed:** a friend who was also on your home network could be let in twice,
  which broke the visit.
- **Fixed:** a tank whose squid was away could "remember" meeting a visitor it
  never saw.
- `Dosidicus --network-self-test` checks that multiplayer works in your copy
  of the game, without opening a window.

Linking tanks only makes a visit possible. Each squid still decides for itself
whether to go. The steps are in `plugins/multiplayer/README`.

### The squid's mind

- **Learning now improves the squid.** Actions are taught by what they lead
  to, and neurons are grown only for something the squid could not otherwise
  represent.
- **Its own model of its world.** The squid forms beliefs about what its
  actions cause, acts on them, and drops the ones it finds to be wrong. They
  are shown in plain words.
- **It sees plants.** The old plant-distance sense is replaced by
  `can_see_plant`, grown the first time the squid sees one.
- **Aggression is a statistic** once the squid has grown the neuron for it. It
  appears beside Sleepiness, with a border that flashes for five seconds.
- **A grown neuron swells into place** in the brain view, as hatching ones do.
- **One journey view** through a squid's life, with going online marked as the
  choice it is.

### Three save slots

- **Choose a slot** when the game starts, after choosing your language: three
  tanks, each with its own squid. An empty slot is green and says *New game*;
  a slot in use is orange and carries its squid's name. *File > Save slots*
  opens the same chooser while you play.
- **Each slot is its own tank,** with its own decorations, headstones and
  achievements. Opening another slot saves the squid you leave, exactly where
  it is.
- **Death, eggs and New Game stay in their slot.** An heir hatches in its
  parent's slot; *New game* replaces only the squid in the slot being played.
- **A slot is named after its squid.** Rename the squid and its slot is
  renamed with it; the save file keeps the squid's uuid as its name.
- **Delete** removes one slot's squid, after asking twice. The squid being
  played cannot be deleted from the chooser.
- **On the phone too:** *Menu > Save slots* is the same chooser. A phone's
  existing squid becomes the squid in slot 1.
- **Saves are the files they always were:** a zip named after the squid's
  uuid in the saves folder. Saves from earlier versions, and hatchlings from
  the Squid Breeder dropped into that folder, take a free slot by themselves.
- **Fixed:** a game that started from a save was never autosaved; only a
  newly hatched one was.
- **Fixed:** a hatchling forgot who its parents were the first time its save
  was loaded.

### The laboratory: studying squid from their saves

- **Every save now carries the squid's life in order** (`timeline.json`):
  each neuron it grew and why, each connection it formed and how, what it came
  to believe and gave up believing, every squid it met, every fight, its
  mating, its egg and its death.
- **`extras/Laboratory.html`** reads one save or many, in a web browser, with
  nothing installed and nothing sent anywhere:
  - *History*: a ribbon through the squid's life with a slider that steps
    through every event and redraws the brain as it was at that moment.
  - *Strata*: the same life as layers, oldest at the bottom.
  - *Why*: why each neuron and each connection is as it is.
  - *Family*, *Compare* (two or more squid side by side) and *Session*.
- **The Squid Breeder breeds as the game does** and can save the child as a
  hatchling the game opens, with its parents and every inherited synapse on
  record.
- **One trainer.** `python headless/headless_trainer.py --serve` shows the
  headless trainer working, in a browser: the brain as it trains, each neuron
  it grows and why, with pause, step and speed. The old browser step trainer
  is gone; it had its own copy of the brain and had fallen behind.
- **The Save Viewer** shows everything a save now holds, and all the browser
  tools work with no internet connection.
- The Neuron Laboratory inside the game (double-click a neuron) is unchanged:
  it studies one living neuron and can change it. The two name each other.

- **The tools come with the game.** Every build ships the `extras` folder,
  and *View > Life History* opens the Laboratory page in your web browser.
  (The menu entry is not called a laboratory, so it is not mistaken for the
  Neuron Laboratory beside it.)

`extras/README.md` says what each tool is for.

### The tank

- **Every score change floats up out of the squid:** gains in green, losses in
  red, in a larger, shadowed font.
- **One icon above the squid's head at a time,** sitting just above it. The
  neurogenesis icon always takes priority.
- **Feed, Clean and Medicine** span the window, are a little taller, and are
  pastel green, blue and red.
- **The message banner** sits flush with the bottom of the window.
- **Headstones** can be moved but never resized or removed. The squid is
  always drawn in front of them and can push them about like any decoration.
- **The squid, food and decorations scale with the tank,** so the squid is the
  same share of the tank on every screen.

### The same on every system

- **One look on Windows, macOS and Linux (X11 and Wayland):** the game's own
  font (Fio UI), style, sizes and emoji, so windows, menus and buttons match
  to the pixel.
- **Windows open in the same places.** The aquarium opens at the top left and
  stays on top for its first five seconds.
- **The brain view fits its window,** rescales when the window is resized, and
  draws back as the squid grows new neurons.
- **Brain tab buttons:** a plain black-and-white brain for the Brain Designer,
  a floppy disk for *Load brain*, grouped closer together.
- **On a Mac, shortcuts use Control** and are spelled out ("Ctrl+Shift+B"), so
  menus read the same everywhere.
- **Fixed:** the game did not start on macOS when its emoji font was refused
  by the system.
- **Fixed:** the game crashed on Windows consoles that cannot print emoji.
- **Fixed:** on a Mac that had run an earlier version, the game could fail to
  open at all because of a leftover link in its settings folder.

### Builds and releases

- **One Mac download for every Mac:** a universal DMG for Apple Silicon and
  Intel, ad-hoc signed and started on both before it is published.
- **A build run by hand is a release.** Running *Build (Nuitka)* from the
  Actions tab publishes one GitHub release with every artifact: Windows x64
  and ARM64, the macOS apps and DMGs, Linux, and the signed Android APK.
- **A built game never writes into its own folder,** which had broken the
  Mac app's signature.
- **Every build checks its own multiplayer networking** inside the compiled
  game on Windows, macOS and Linux.

### Known limits

- Internet play has been tested through simulated home routers, not yet on
  real ones. Some routers and many mobile-data connections cannot be got
  through; on a phone, use Wi-Fi.
- The phone's internet play has been tested as the real app on Linux, not yet
  on a device.
- On Wayland the compositor decides where windows open.
- Friend codes from earlier builds (20 characters) no longer work.
