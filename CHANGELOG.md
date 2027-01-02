# Changelog

What changed in each release, newest first. Updating: see [Updating](README.md#updating) in the README.

## 0.36.1

- Printers with several toolheads: a hot nozzle on a parked head now holds off the automatic power cycle, and gives the warning before power is
  cut, the same as the head in use.

## 0.36.0

- **Sovol M1D.** Add it from Add printer > Sovol, by searching the network or by its IP address. State, progress, all seven nozzles (T0 to
  T6, as the printer numbers them), bed, chamber, camera, pause / resume / stop. Each head shows the color and material the sliced file gives it.
  Written from what Sovol and owners publish; not tried on a real one yet.
- Klipper: a chamber heater can't be set above 100 °C from here.

## 0.35.1

- The order of the apps at the top is followed on wide screens too: PrintFloor always came first there, whatever you chose.

## 0.35.0

- **The apps at the top, in your order.** With apps of your own, Settings > General has a list to move them in, PrintFloor and the
  pages apps add themselves included. Until you move one, the order is the one in `PF_APPS`.
- **Opens on.** With apps of your own in the app switch, choose what this address shows first: PrintFloor or one of them
  (Settings > General > The apps at the top). Each address has its own choice, so the address you use away from home can open on another app than
  the one on your own network. Floor then has the address `#floor`.

## 0.34.0

- **Printer details, tidied up.** The IP address is at the top, one tap copies it. Under it: what the printer is doing with its
  controls (Pause, Resume, Stop, More controls, Camera, Remote Screen, power), next to the filament. Everything else is in rows
  that open, each showing its main fact while closed. Rows you leave open stay open, for every printer.
- Details keeps updating after you press one of its buttons; it used to stop until you clicked elsewhere.

## 0.33.2

- Your own apps: an app's address opened by itself (`/notes/`, from a bookmark or a link) now opens inside PrintFloor, with the
  app switch and the same look. On https and localhost; on a plain-http address the browser doesn't say how a page is opened.

## 0.33.1

- Phones: the time left shows in full in the Lanes view. The buttons moved under the picture and the text.

## 0.33.0

- Your own apps can have more than one button in the menu: a page of an app that answers `GET api/shell-pages` gets its own,
  right after the app's (see [Your own apps](README.md) in the README, `PF_APPS`). Nothing to set.

## 0.32.1

- **Installed as an app, it opens once** (Chrome and Edge on a computer): starting it again brings the open window to the front
  and leaves you where you were. An app installed earlier may need to be opened twice, or installed again, to pick this up.

## 0.32.0

- **Many tabs no longer lock the page up.** All the tabs of a browser share one live connection. Before, each tab held its
  own, a browser allows only 6 to one plain-http address, and then nothing would load.
- Pages and data are sent compressed, and the browser keeps scripts and styles until an update: much quicker on a phone
  or a weak signal.
- Your own apps answer faster through PrintFloor: its connections to them are used again.
- An open page goes live again by itself after the server it listens to was restarted.

## 0.31.0

- AMS slots: tap one and a box opens with its type and color; Save sends both and closes. Closing it with changes asks first.
- Temperatures, fans and speed: a number you typed but didn't send says "Not set yet", survives updates, and closing asks first. Enter sends it.
- On a phone the control panel's title no longer slides under the clock.

## 0.30.0

- **Phones: two lines at the top instead of a crowd.** The app you're in (tap its name to switch), search and Settings;
  then how many printers are printing, paused, finished… (tap one to see just those) and one **Filter** button that holds
  view, cameras, sort, group, filters and job history.
- A printer that is getting ready says "Getting ready…" instead of "No job running".
- The README describes PrintFloor as it is now: it controls printers, not only watches them. New screenshots.

## 0.29.1

- Camera full screen can be left on an iPad.

## 0.29.0

- One Settings page, by topic, for PrintFloor and your own apps, with a search.

## 0.28.0

- Every app's version in Settings, and a Reload button when an open app was updated.

## 0.27.0

- Search everything (Ctrl+K) across PrintFloor and your own apps. Short app names on the tabs.

## 0.26.0

- One look for every app: shared colors, buttons, menus and messages. The app switch stays put on phones.

## 0.25.1

- A print that finishes, fails or is cancelled while PrintFloor is off (an update, a restart) is now recorded, and
  alerted, as soon as it's back. Before, it stayed "running" in the history and no one was told.

## 0.25.0

- Windows offered updates can include apps installed next to PrintFloor (listed in `apps.txt` by their own
  installer): the offer names each app's version and installer, and one **Update** click installs PrintFloor and
  those apps in turn. An app is only updated where it's installed and older than offered; when only an app has an
  update the button says **Update <App> to X**. "Offer update" takes an optional PrintQueue version.

## 0.24.0

- **The new look is the only look.** Settings › Labs › Try the new look is gone; every browser gets it (and the
  apps inside PrintFloor follow). Lanes is always available.

## 0.23.1

- Tap a **Paused** / **Failed** status to read why (when the printer gives a reason): the pill shows a small ⓘ and
  opens a box with the reason, the job, and a Details button. Phones have no hover, so the tooltip wasn't reachable.

## 0.23.0

- Windows: **offered updates**. When the maintainer offers a version (the new "Offer update" workflow writes
  `windows.json` on the `updates` branch), PrintFloor for Windows shows **Update to …** in the top bar. One click
  downloads that version's installer from its GitHub release, checks its SHA-256, and runs it; the page comes back
  by itself on the new version. Releases that aren't offered never show up. PrintFloor checks every 6 hours and on
  start; `PF_UPDATES=0` turns it off. Docker and command-line installs are unchanged.
- Uninstalling on Windows also removes the update task and downloaded installers.
- Windows installer: waits for PrintFloor to really exit before replacing or removing its files (an uninstall
  right after an update could leave the program folder behind).

## 0.22.1

- Windows: the page is read as UTF-8. Windows' own code page turned the page's ✕, … and › into garbled
  characters (âœ•). A test now checks every text read and write in the app says UTF-8, and that the page keeps
  its symbols.

## 0.22.0

- **PrintFloor for Windows:** `PrintFloor-Setup-<version>.exe` on each release. Nothing else to install first (no
  Python, no Docker). It runs as a Windows service (starts with the computer), opens itself to the home network in
  Windows Firewall, and adds PrintFloor to the Start menu and desktop. Running a newer installer updates it;
  printers and settings (`%ProgramData%\PrintFloor`) are kept on update and uninstall. Built and tested on Windows
  by GitHub Actions (install, update, uninstall).
- Your own apps can also be listed in `apps.txt` in the data folder (same `key|Name|http://address` form, one per
  line), so an app installed on the same computer can add itself without changing PrintFloor's settings.

## 0.21.2

- New look: the top bar stays put when you scroll the printers (it scrolled away on wide screens since 0.18.0). Screen test added (both looks, wide, desktop and phone).

## 0.21.1

- New look: a camera's full-screen button only moved the camera window to the top-left corner. It now fills the screen as in the old look. Screen test added (both looks).

## 0.21.0

- New look: the shadcn/ui style. Outline buttons, grey tab strips for Sort, the views and the app switch, cards with a thin border and 14px corners, square-cornered icon buttons, quieter menus. Plain CSS; the old look is unchanged.

## 0.20.10

- Demo mode: `PF_DEMO_PRINTERS=<n>` (up to 500) tries PrintFloor with a big farm: the nine demo printers repeated, one with a very long name.
- Screen tests: a 60-printer farm in every view at desktop, laptop and phone widths, both looks: everything fits, nothing is cut off, the page loads in under 5 s and live updates never freeze it for more than 0.4 s.

## 0.20.9

- Keyboard: Tab goes through the top bar in the order you see it (rows top to bottom, left to right) in every layout, then on through the printers. Before, it jumped around (the app switch came last, backwards).
- Keyboard: closing a popup puts focus back on the button that opened it (or the Settings button), so Tab carries on from there.
- Readable text: "Live", lane titles, problem labels and a switched-off printer's note are a little darker (lighter in dark mode) to meet the WCAG AA contrast ratio; the Add printer button has a name for screen readers.
- Fixed a stylesheet that was missing a closing brace since 0.10.0: some styles (Browse, Add printer's cloud box) applied on phones only.
- Tests: tab order, focus rings, popups from the keyboard (focus in, Tab stays in, Esc closes, focus back), an automatic accessibility check (axe-core), and every stylesheet closes what it opens.

## 0.20.8

- Camera popup: a camera whose picture doesn't change (a dark chamber, an idle printer) no longer sits on "Connecting to the camera…". The live stream now shows the first picture right away and repeats the last one while nothing changes.
- Demo mode: pretend cameras (a picture of each print on the bed) and a pretend U1 Remote Screen, so they can be tried, and tested, without a printer.
- Screen tests: the camera wall, the camera popup (‹ › and arrow keys) and the Remote Screen popup.

## 0.20.7

- New look: an app (PrintQueue…) now fills the window below the top bar. Before, it was a full window tall, so the whole page scrolled too, the top bar scrolled away, and the bottom of the app's popups (Add / Save) sat below the window.
- Screen test: with an app showing, the page itself never scrolls and the app ends at the bottom of the window.

## 0.20.6

- List view: turns into two lines whenever the list itself is too narrow for its columns, so an open sidebar no longer pushes the buttons past the right edge (it did at 1440px in the classic look).
- Screen tests (`tests/ui`): every view, popup, toolbar menu and Settings flyout is opened in a real browser, in both looks, at phone to desktop widths, dark and light, with a mouse and by touch. A pull request that makes anything run off the screen, get cut off, scroll sideways or throw an error fails its checks.

## 0.20.5

- Settings menu: clicking an app (PrintFloor, PrintQueue…) no longer closes the flyout that pointing at it just opened.
- New look: app flyouts open to the left of the menu instead of off the screen; no stray scroll bar in the menu.
- Short windows: a flyout no longer runs past the top or bottom of the window.

## 0.20.4

- List view: below 1200px wide (laptops, tablets) each printer now takes two lines, so the buttons and columns no longer run off the right edge.
- Lanes on phones: cards fit the screen and the size slider and view switch wrap, so the page no longer scrolls sideways.

## 0.20.3

- **New look: one top bar for every app.** With PrintQueue (or another app) open, PrintFloor's bar keeps its
  shape: the app switch doesn't move, and the app's own toolbar continues it as the second row (same color,
  padding and line), like PrintFloor's Filters / views row.

## 0.20.2

- **Preview pictures on light gray.** Dark models (black or dark gray filament) were hard to see on the dark card
  color. Pictures now sit on a light gray in dark mode (and a softer gray in light mode), on the cards, in Lanes,
  in Details and in the big preview. Empty plates keep the card's own color.

## 0.20.1

- **Fix (Bambu):** PrintFloor forgot that Developer Mode is on every time the printer's connection dropped (and on
  every restart), so Details kept asking you to press **Check Developer Mode**. A1 / P1 printers often never report
  it themselves and reconnect often. Once a command (or the check) shows it's on, PrintFloor now keeps that, saved
  with the printer. If the printer later refuses a command, it switches back to off.

## 0.20.0

New look, Lanes view:
- **Bigger cards:** bigger pictures, name, job, percent and time.
- **Card size slider** (A–A, next to the views, Lanes only): makes the cards, pictures and text bigger together,
  up to 1.6×. Remembered per browser.
- **Fix:** a lane only scrolls left and right; it no longer scrolls up and down too. Cards with many buttons put
  them in two columns instead of overflowing.

## 0.19.2

- **Fix (phones):** with another app open (PrintQueue, PrintHub, …) the top bar kept an empty space where
  PrintFloor's View row was, and Settings sat alone on its own line. The empty space is gone and Settings sits
  next to the app switch.

## 0.19.1

- **Fix (phones):** the Settings menu ran off the bottom of the screen and wouldn't scroll, so the bottom rows
  (Appearance, Try the new look) couldn't be reached. It now fits the screen and scrolls inside itself, and stays
  on screen on narrow phones.

## 0.19.0

New look only (Settings → Labs → Try the new look):
- **Details is a centered card**, not a side panel. What needs you comes first: a banner with the problem
  (filament ran out, first layer failed) and where it stopped. Then the job and the controls side by side, this
  printer's usage and recent jobs, temperatures, fans and filament; settings (connection, camera, location, tags,
  remove) at the bottom.
- **Camera popup:** bigger, with ‹ › arrows (or the arrow keys) to step to the next printer's camera without
  closing it. Pause / Stop stay under the picture.
- **Lanes cards:** the Controls button opens Details (controls at the top).
- **List:** grouped by status by default, so the Status column is gone.

## 0.18.0

- **New look: a top bar instead of the sidebar** on wide screens. The logo, the app switch (PrintFloor, PrintQueue,
  PrintHub, PrintLibrary) in the middle, + Add printer and Settings on the right; Filters / Group / Sort and the
  view switch (Full, Compact, Lanes, List, Cameras) on a second row. It doesn't fold away. Phones keep their own
  layout. With the new look off, nothing changes.
- **Fix:** the Try the new look switch was nearly invisible in dark mode when off.

## 0.17.0

- **Labs (new look): Lanes view.** With Try the new look on, the view switch gets **Lanes**: one horizontal lane
  per status (or per maker / model / location if you group by those), printers side by side, every lane the same
  height. Each card shows the picture, job, percent, time left and a bar in the filament color, with Camera,
  Controls and Plug buttons down its end. A problem (filament ran out, first layer failed) shows as a chip you can
  click for Details; clicking the card opens Details too. Fold a lane with its arrow.

## 0.16.0

- **Labs: Try the new look.** Settings → Labs has a switch that previews the next PrintFloor design (calmer
  colors, blue accents, the Inter typeface) in this browser only. It's off unless you turn it on; turn it off to go
  back. More of the new design (lanes, card buttons, overlays) arrives behind the same switch in later releases.
- **Fix:** an update now always reloads the theme stylesheet too, so no more Shift+F5 after updating.

## 0.15.1

- **Fix:** in a medium-size window (between phone and sidebar width) the header no longer squeezes the dashboard
  name to a letter per line and stacks Filters / Group / Sort down the side. The name, the buttons and the toolbar
  now each get their own row.

## 0.15.0

- **Your own apps can put their settings in PrintFloor's Settings menu** (`pfShell.setMenu`, see "Your own apps" in
  the README). They show in the app's flyout, above **Reload**.
- The app flyouts no longer have **Open on its own**.

## 0.14.6

- **Demo mode** shows real-looking model pictures (gears, planter, keychains, phone stand, sign, cable clips, vase)
  instead of plain coloured squares. New README screenshots, taken from it.

## 0.14.5

- **Fix:** the Settings menu opens beside the sidebar instead of inside it. It was cut off at the sidebar's edge:
  Appearance was clipped, and the app flyouts (PrintFloor, PrintQueue, …) were hidden, so clicking them seemed to do
  nothing.

## 0.14.4

- The folded sidebar keeps **+** (Add printer) and **Settings** visible; **Add printer** also sits at the bottom of the
  open sidebar, right above Settings.
- **Demo mode** (`PF_DEMO=1`): an empty dashboard gets pretend printers, so you can try PrintFloor before adding a real
  one. New README screenshots, taken from it.

## 0.14.3

- **Add printer** opens on the maker you used last here, or Bambu Lab, instead of the experimental Anycubic option.
- README matches what PrintFloor does now (pause / stop / start, smart plugs) and the new Settings location.
- New `SECURITY.md` (report security problems privately) and `CONTRIBUTING.md`.

## 0.14.2

- **Fix:** Dark picked in Settings now gets the Violet Studio colours (it brought back the old grey dark theme).

## 0.14.1

- **Fix:** no more half-updated pages after an update. The browser checks for new styles and scripts on every load,
  so a new version never shows with an old cached stylesheet (a huge lock icon, old colours). After updating to this
  version, clear the browser's cached files once (or Ctrl+F5); from then on it takes care of itself.

## 0.14.0

- **The sidebar folds away** when you're not using it and opens when you point at it (tap it on a touch screen).
  The padlock keeps it open (remembered per browser).

## 0.13.0

- **New look: Violet Studio**, with light and dark themes and a sidebar for the view, filter, group and sort buttons;
  Settings is at the bottom of the sidebar.
- **Fix:** `PF_APPS` no longer warns about the bare `floor` entry.

## 0.12.0

- **Your own apps inside PrintFloor** (`PF_APPS`): other web apps as buttons in an app switch, opened in the same tab.
- **Anycubic Kobra (experimental)**: LAN Mode, Rinkhals community firmware, detection of which one a printer uses,
  and an unofficial, read-only Anycubic cloud connection with your own credentials. Read
  [the Anycubic notes](docs/printers/anycubic.md) first.
- The print queue moved out of PrintFloor into a separate app.

Older releases: see the [Releases](https://github.com/pomeroyfamily/pf-printfloor/releases) page and the merged
pull requests.
