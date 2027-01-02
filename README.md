# PF PrintFloor

**Pomeroy Family PrintFloor**: a self-hosted web dashboard to **watch and control** a mixed 3D-printer farm (Bambu Lab,
Snapmaker U1 / Klipper, Elegoo Centauri Carbon and Anycubic Kobra) from one page, on a computer or a phone.

- **Watch**: live status, cameras, job history, and alerts on your phone.
- **Control**: start a print, pause, resume and stop it, change light, speed, temperatures and fans, set what's loaded in
  the AMS, and switch a printer's smart plug. What each printer allows is in [Supported printers](#supported-printers).
  Anything that stops a print or cuts power asks first.
- **One place**: your own web apps can open inside it, with one search and one Settings page for all.

![PF PrintFloor dashboard, full cards](docs/screenshots/dashboard-full.png)

> Early release, shared for testing. Feedback and bug reports are welcome in
> [Issues](https://github.com/pomeroyfamily/pf-printfloor/issues).

## Contents

- [Features](#features)
- [Supported printers](#supported-printers)
- [Requirements](#requirements)
- [Try it without a printer](#try-it-without-a-printer)
- [Installation](#installation)
  - [Windows (easiest)](#windows-easiest)
  - [Docker](#docker)
  - [Command line (Windows, Mac, Linux)](#command-line-windows-mac-linux)
  - [Build the image yourself](#build-the-image-yourself)
- [Updating](#updating)
- [Configuration](#configuration)
- [Using the dashboard](#using-the-dashboard)
  - [Install it as an app](#install-it-as-an-app-ipad-iphone-desktop)
  - [On a phone](#on-a-phone)
  - [Your own apps](#your-own-apps)
- [Remote access and security](#remote-access-and-security)
- [Behavior notes and known limitations](#behavior-notes-and-known-limitations)
- [Diagnostic tools](#diagnostic-tools)
- [Development](#development)
- [Project layout](#project-layout)
- [Contributing](#contributing)
- [License](#license)

## Features

**Watch**

- **Live status per printer**: state, progress, time left and finish time, layer, temperatures, fans, errors.
- **Why a print paused or failed**, in plain words: on the card, and when you tap the Paused / Failed label.
- **Filament**: AMS / Canvas / U1 toolhead colors and materials, with the active slot highlighted.
- **Four views**: Full cards, Compact cards, **Lanes** (grouped, each lane scrolls sideways, card size slider) and a List.
- **Find what you need**: filter by status, location, maker, model and tags; sort by your own order (drag and drop), time
  left, name or status; group by status, maker, model or location.
- **Cameras**: from each card, full screen, a camera wall, and **Fit to screen** for a TV at a show. External camera
  address per printer.
- **Job history and usage**: total hours, jobs, success rate, per-printer history, imported from the printer's own
  history where available. Prints that ended while PrintFloor was off are recorded too.
- **Alerts** to each person's own app (ntfy, Telegram, Discord, email, Pushover and more): finished, paused, failed,
  offline mid-print, started; per person and per printer ([guide](docs/notifications.md)).
- **Uptime / last reboot** where the printer allows it (see [notes](#uptime-and-reboot-detection)), and a **firmware
  update** notice for Bambu printers.

**Control**

- **Pause, resume and stop** from Details or the camera popup. Stop asks first.
- **Control panel** (sliders button on the card, or More controls… in Details): **start a print** from the printer's own
  files or from a mapped drive, pick which AMS slot prints each color, and set the light, speed, temperatures, fans and
  what's loaded in each AMS slot. Bambu Lab in Developer Mode, and Klipper / U1
  ([notes](#printer-control)).
- **U1 touchscreen** in the browser, with the [extended firmware](docs/printers/snapmaker-u1.md).
- **Smart plugs (Govee)**: on/off per printer, emergency stop with typed confirmation, optional automatic daily power
  cycle ([guide](docs/govee.md)).

**Around it**

- **Remote Bambu printers** through the Bambu cloud when they aren't on the local network (status only).
- **[Your own apps](#your-own-apps)** inside PrintFloor: same address, one search (Ctrl+K), one Settings page.
- **AI connector (MCP)**: ask Claude, ChatGPT and others about your printers. This one *is* read-only: an assistant can look,
  not touch ([guide](docs/ai-connector.md)).
- **Light / Dark / Auto** appearance, and a keyboard-friendly, installable page for phones and tablets.

### Screenshots

Taken from [demo mode](#try-it-without-a-printer), with pretend printers.

| | |
|---|---|
| ![Light theme](docs/screenshots/dashboard-light.png) **Light theme** (Settings → General: Auto, Light or Dark) | ![Lanes view](docs/screenshots/lanes-view.png) **Lanes**: one lane per status, maker, model or location |
| ![Compact view](docs/screenshots/compact-view.png) **Compact**: more printers on one screen | ![List view](docs/screenshots/list-view.png) **List**, sortable by any column |
| ![Camera wall](docs/screenshots/camera-wall.png) **Cameras**: every camera at once | ![Details panel](docs/screenshots/details-panel.png) **Details**: job, progress, print hours and history |
| ![Settings](docs/screenshots/settings.png) **Settings**, by topic, with a search | ![Add printer](docs/screenshots/add-printer.png) **Add printer**: from your Bambu account, a network search, or by address |

**On a phone**:

| | | |
|---|---|---|
| ![Phone, dark theme](docs/screenshots/phone-dark.png) | ![Phone, filter and view](docs/screenshots/phone-filter.png) | ![Phone, light theme](docs/screenshots/phone-light.png) |

## Supported printers

| Printer | Driver | Connection | Control | Camera | Pause reason | Uptime / reboot |
|---|---|---|---|---|---|---|
| [Bambu Lab X1 Carbon](docs/printers/bambu-lab.md) | `bambu.x1c` | Local MQTT, or Bambu cloud | **Full** in [Developer Mode](#printer-control) | Yes, ~10 fps video (turn on LAN Mode Liveview) | Yes | Reboot detection |
| [Bambu Lab P1P](docs/printers/bambu-lab.md) | `bambu.p1p` | Local MQTT, or Bambu cloud | **Full** in [Developer Mode](#printer-control) | Yes (~0.5–2 fps stills) | Yes | Reboot detection |
| [Bambu Lab A1 / A1 Mini](docs/printers/bambu-lab.md) | `bambu.a1`, `bambu.a1mini` | Local MQTT, or Bambu cloud | **Full** in [Developer Mode](#printer-control) | Yes (~0.5–2 fps stills) | Yes | Reboot detection |
| [Snapmaker U1](docs/printers/snapmaker-u1.md) | `snapmaker.u1` | Moonraker HTTP (local only) | **Full** | Yes; smooth video with [extended firmware](docs/printers/snapmaker-u1.md#camera-stock-firmware-vs-extended-firmware) | Yes | Real uptime |
| [Sovol M1D](docs/printers/sovol-m1d.md) (not tried on a real one yet) | `sovol.m1d` | Moonraker HTTP (local only) | **Full** | Yes | Yes (if reported) | Real uptime |
| [Generic Klipper](docs/printers/klipper.md) | `klipper.generic` | Moonraker HTTP (local only) | **Full** | External URL | Yes (if reported) | Real uptime |
| [Elegoo Centauri Carbon](docs/printers/elegoo-centauri-carbon.md) | `elegoo.cc1` | SDCP WebSocket (local only) | Pause / resume / stop | Yes (MJPEG, [viewer limit](docs/printers/elegoo-centauri-carbon.md#camera)) | No (shown as "Paused") | Reboot detection |
| [Anycubic Kobra S1 / S1 Max](docs/printers/anycubic.md) (experimental) | `anycubic.kobra_s1`, `anycubic.kobra_s1_max`, `anycubic.other_kobra` | Printer's LAN Mode (MQTT, local), or [Anycubic cloud](docs/printers/anycubic.md#anycubic-cloud) (unofficial, your own credentials, read-only) | Pause / resume / stop (LAN Mode); none through the cloud | Yes (FLV video, LAN Mode only) | Error code if reported | No |
| [Anycubic Kobra with Rinkhals](docs/printers/anycubic.md#rinkhals-community-firmware) (experimental) | `anycubic.rinkhals` | Moonraker HTTP (local only) | **Full** | External URL | Yes (if reported) | Real uptime |

**Full** control: start a print, pause, resume, stop, light, speed, temperatures and fans (AMS slots on Bambu).

**Printer notes** (cameras, quirks, what each one can and can't report): click a printer above, or
[Bambu Lab](docs/printers/bambu-lab.md) · [Snapmaker U1](docs/printers/snapmaker-u1.md) ·
[Elegoo Centauri Carbon](docs/printers/elegoo-centauri-carbon.md) · [Generic Klipper](docs/printers/klipper.md) ·
[Anycubic Kobra](docs/printers/anycubic.md) (LAN Mode has no password and turns off the Anycubic app: read it first).

## Requirements

- **Windows 10 or 11 (64-bit)** with the installer below, or **Docker**, or **Python 3.11+** to run it directly.
- A computer that stays on, on the **same network as the printers** (a home server or NAS, a Raspberry Pi 4/5, a mini PC).
- Finding printers by itself uses network broadcasts (Bambu SSDP on UDP 2021/1990, U1 mDNS, Elegoo UDP 3000),
  so in Docker it needs **host networking**. Without it you can still add printers by IP address.
- Optional: a Bambu Lab account (cover images for cloud prints, print hours, cloud connection for remote
  printers, automatic access-code recovery) and a Govee API key (smart plugs).

## Try it without a printer

Demo mode fills an empty dashboard with pretend printers (printing, paused, finished, failed, idle, offline), so you
can look around before adding real ones. Nothing is sent to any printer, and the demo printers never appear in Add
printer.

```sh
docker run --rm -p 8765:8765 -e PF_DEMO=1 ghcr.io/pomeroyfamily/pf-printfloor:latest
```

Then open `http://localhost:8765`. Without a volume nothing is kept: stop it (Ctrl+C) and it's gone. From the command
line: `PF_DEMO=1 .venv/bin/python -m app` with an empty data folder. Demo printers are only added when the dashboard
has no printers, so turning it on for a real setup changes nothing.

## Installation

After installing, open `http://<that computer's IP>:8765` and press **Add printer**. Later it's the **+** at the
top, or **Settings** (⚙) → Printers → Add printer.
Everything you set up is kept in one data folder; updates never touch it.

### Windows (easiest)

1. Download `PrintFloor-Setup-<version>.exe` from the
   [latest release](https://github.com/pomeroyfamily/pf-printfloor/releases/latest).
2. Run it. Windows may show *"Windows protected your PC"* the first time (the installer isn't code-signed yet):
   click **More info** → **Run anyway**, then **Yes** to let it install.
3. Click through and choose **Open PrintFloor now**.

That's all: nothing else to install. PrintFloor runs in the background as a Windows service and starts with the
computer. Open it from the **PrintFloor** icon on the desktop or in the Start menu, or from a phone on the same Wi-Fi
at `http://<this computer's name>:8765`. If phones can't reach it, set the computer's network to **Private**
(Windows Settings → Network & internet → your network): the installer opens PrintFloor to private (home) networks
only.

- **Update:** when the maintainer offers a new version, an **Update to …** button shows in PrintFloor's top bar:
  click it and PrintFloor updates itself and comes back in about a minute. Not every release is offered, only the
  ones marked for Windows. Apps installed next to PrintFloor by their own installer can be updated with the same click. You can also run a newer installer yourself any time. Printers and settings are kept
  either way. To turn the update check off, add `<env name="PF_UPDATES" value="0"/>` (see below).
- **Uninstall:** Windows Settings → Apps → PrintFloor. It asks whether to delete your printers and settings
  (kept unless you say yes).
- Your data: `C:\ProgramData\PrintFloor` (`logs\` has the service logs).
- Settings from [Configuration](#configuration) go in `C:\Program Files\PrintFloor\PrintFloorService.xml` as
  `<env name="..." value="..."/>` lines; then restart the PrintFloor service (Services app, or
  `"C:\Program Files\PrintFloor\PrintFloorService.exe" restart` as administrator).

### Docker

A ready-made image is published for x86-64 and ARM64 (Raspberry Pi): `ghcr.io/pomeroyfamily/pf-printfloor`.

With Docker Compose, download [`docker-compose.yml`](docker-compose.yml), set your time zone in it, then:

```sh
docker compose up -d
```

Or with plain Docker:

```sh
docker run -d --name pf-printfloor --network host --restart unless-stopped \
  -e TZ=America/Los_Angeles -v printfloor-data:/data ghcr.io/pomeroyfamily/pf-printfloor:latest
```

**Where your data lives.** By default in the Docker volume `printfloor-data`: nothing to prepare, Docker creates
it. (`printfloor-data:` with nothing after it at the bottom of the compose file is intentional.) It's kept when
you update, but `docker compose down -v` or removing the app's volumes deletes it.

To keep it in a folder you choose instead (easier to back up and snapshot, e.g. on a NAS):

1. Create the folder and make it writable by user `568`, which the container runs as:
   `sudo mkdir -p /path/to/folder && sudo chown 568:568 /path/to/folder`
   (TrueNAS: a dataset with the **Apps** permission preset does the same.)
2. In `docker-compose.yml`, replace `- printfloor-data:/data` with `- /path/to/folder:/data` and delete the
   `volumes:` block at the bottom.

If the container keeps restarting with `unable to open database file` in its log, the folder isn't writable by
568 (step 1).

**Docker Desktop (Windows / Mac):** host networking may not be available, so printer discovery may not work.
Use port mapping instead (replace `--network host` with `-p 8765:8765`) and add printers by IP address. Running
from the command line (below) avoids this.

### Command line (Windows, Mac, Linux)

Needs Python 3.11 or newer.

```sh
git clone https://github.com/pomeroyfamily/pf-printfloor.git
cd pf-printfloor
python -m venv .venv
```

Then install and start it:

| | Windows (PowerShell) | Mac / Linux |
|---|---|---|
| Install | `.venv\Scripts\pip install -r requirements.txt` | `.venv/bin/pip install -r requirements.txt` |
| Start | `.venv\Scripts\python -m app` | `.venv/bin/python -m app` |

Start it from the project folder. Data is stored in `data/` there (change with `PRINTER_DASH_DATA`). Stop it with
Ctrl+C. On Windows, allow Python through the firewall when asked, or discovery can't hear the printers.

### Build the image yourself

From the project folder:

```sh
docker build -t pf-printfloor:local .
```

Then use `image: pf-printfloor:local` in `docker-compose.yml` (and `pull_policy: never`), or `pf-printfloor:local`
in the `docker run` command. After pulling new source, build again and recreate the container
(`docker compose up -d`).

**NAS app screens and Docker managers** (Portainer and similar): use the same settings as `docker-compose.yml`:
host networking, a writable folder or volume mounted at `/data`, and `PRINTER_DASH_PORT` if 8765 is taken.

## Updating

Your printers, sign-ins, history and settings are in the data folder / volume and are kept. The app upgrades its
database by itself when it starts.

| Installed with | Update |
|---|---|
| Docker Compose | `docker compose pull && docker compose up -d` |
| Docker | `docker pull ghcr.io/pomeroyfamily/pf-printfloor:latest`, then `docker rm -f pf-printfloor` and the same `docker run` command as before |
| Command line | `git pull`, then the Install command again, then start it |
| Built yourself | `git pull`, then the build command again, then `docker compose up -d` |

If the page looks unchanged afterwards, reload it once (Ctrl+F5).

To stay on one version, use a version tag instead of `latest`, e.g. `ghcr.io/pomeroyfamily/pf-printfloor:0.14.2`
(or `0.14` for the newest fix of that version). What changed in each release: [CHANGELOG.md](CHANGELOG.md); every release is on the
[Releases](https://github.com/pomeroyfamily/pf-printfloor/releases) page.

## Configuration

Environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `PRINTER_DASH_DATA` | `./data` (`/data` in Docker) | Data folder: SQLite database and thumbnails. Keep it on a local disk, not a network share. |
| `PRINTER_DASH_PORT` | `8765` | Port the web server listens on. |
| `PRINTER_DASH_HOST` | `0.0.0.0` | Address to listen on. |
| `PRINTER_DASH_LOG` | `INFO` | Log level. |
| `PRINTER_DASH_ALLOWED_HOSTS` | *(empty)* | Extra names the dashboard answers to, comma-separated, e.g. `printfloor.example.com` or `*.example.com`. **Needed when you reach it by a public domain name** (Cloudflare Tunnel, reverse proxy). IP addresses, `localhost`, single-word names (`truenas`) and `.local` / `.lan` / `.home.arpa` / `.internal` names always work. See [Remote access and security](#remote-access-and-security). |
| `TZ` | `UTC` | Time zone; used for the automatic power cycle if none is set in the app. |
| `PF_PATHS` | *(empty)* | Your model folders, for **Browse** in a printer's control panel (start a file from your drive): how your computers show a folder = where it's mounted in the container, e.g. `'Y:\=/models'`; several separated by `;`. Browse shows them as drives (`Y:\`) with List or Icons view. Mount the folder read-only (`- /path/to/models:/models:ro`). The older name `PQ_PATHS` works too. |
| `PF_DEMO` | *(off)* | `1` fills an **empty** dashboard with pretend printers to try it out ([Try it without a printer](#try-it-without-a-printer)). |
| `PF_UPDATES` | *(on for the Windows installer)* | `0` turns off the check for offered updates (Windows only; see [Windows (easiest)](#windows-easiest)). |
| `PF_APPS` | *(empty)* | Optional: your own web apps shown inside PrintFloor, each as a button in the app switch. `key\|Name\|http://address` entries separated by `;`, e.g. `'notes\|Notes\|http://192.168.0.20:8080'`. Names that start with Print are shown without it (PrintQueue: Queue). Each app is passed through at `/<key>/` on PrintFloor's own address, so it opens in the same tab, follows PrintFloor's Light / Dark choice and its address shows in the browser (reload, bookmarks, back work). See [Your own apps](#your-own-apps). |

Everything else is set in the app, under **Settings** (⚙ at the top). "Find a setting" searches it.

| Topic | What's there |
|---|---|
| **General** | Dashboard name and banner, Light / Dark / Auto, every app's version with a Reload, About |
| **Printers** | Add and edit printers, locations, tags, **Bambu account** (email code or authenticator app), **Govee plugs** ([walkthrough](docs/govee.md)) |
| **Alerts** | People, their notification addresses and what each one hears about ([guide](docs/notifications.md)) |
| **Connections** | The AI connector ([guide](docs/ai-connector.md)) |

Your own apps can add their settings to the same page. Sign-ins and keys are stored on the server only and never shown again.

## Using the dashboard

- **Details** (button on every card): everything about one printer, plus its settings: name, IP, access code,
  location, connection mode (Bambu), camera URL, tags, plug, automatic power cycle, card position, remove.
- **Paused / Failed label**: tap or hover it to see why.
- **Card bottom line** shows, most important first: "Last seen …" when offline, the automatic power cycle
  ("Reboot in 12 min", with pause / restart buttons), or uptime ("Up 3 d 4 h").
- **Filters** button: tick what to show under Status, Location, Maker, Model and Tags. Ticks in the same section
  mean "any of these"; ticks in different sections must all match. What's picked shows as chips next to the
  buttons (✕ removes one, **Clear all** removes them all). **Manage locations…** is at the bottom.
- **Group** button: **None**, **Status**, **Maker**, **Model** or **Location**. Each group gets its own lane with a
  title and count; click the title to fold it (remembered per browser, per kind of grouping). Under **Order** in
  the same menu, ▲/▼ move a lane (e.g. Paused first, or Snapmaker above Bambu Lab); remembered per browser. Grouped by status,
  printers move lanes on their own as their status changes. Sorting and dragging cards work within a lane; move
  a printer to another location in Details.
- **Views**: Full, Compact, Lanes and List, at the right of the top bar. The slider next to them sets the card size in Lanes.
- **Cameras** button: the camera wall; it follows the current filters.
  - **Fit to screen** (on the wall): the cameras you choose fill the whole screen in the best rows and columns for
    their count, with name and progress on each, for a TV at a show. **Choose cameras** picks them (remembered
    per browser). The buttons and mouse pointer hide after 3 seconds; move the mouse or tap to bring them back.
    Esc (twice if the browser is in full screen) or **Exit** leaves it.
- **Camera popup**: the full-screen button (or double-click the picture) fills the screen with one camera.
  While a print runs, **Pause / Resume / Stop** sit under the picture, so you can act on what you see.
- **Control** (in Details, while a print runs): **Pause**, **Resume** and **Stop**. Stop asks for confirmation.
  The answer from the printer shows next to the buttons.
- **Control panel** (the sliders button on a card): start a print, light, speed, temperatures, fans and AMS slots
  ([details](#printer-control)).
- **Power button** on a card (only when a plug is assigned): green = on, red = off, yellow = plug not online.
- **Printer alerts** (Settings → Alerts): add people, paste each one's notification address, and tick which events they
  get, for all printers or per printer. Step by step: [docs/notifications.md](docs/notifications.md).
- **AI connector (MCP)** (Settings → Connections): lets an AI assistant that supports MCP connectors (Claude, ChatGPT and others)
  read printer status, job history, stats and camera snapshots, so you can ask it from any chat. Read-only. Step by
  step: [docs/ai-connector.md](docs/ai-connector.md).
- **Search everything** (magnifier, or Ctrl+K; shown when you have your own apps): printers and everything in your apps.
- **Live** (next to the name; a green dot on a phone): shows when the page last heard from the dashboard server; double-click it to reload.

Filters, sort, view and grouping are remembered **per browser**. The dashboard name, locations, printers and
all other settings are **shared** by every browser.

### Install it as an app (iPad, iPhone, desktop)

The dashboard can sit on your home screen and open full screen, without the browser bars. It's the same
dashboard, using your dashboard name and the PF PrintFloor icon.

- **iPad / iPhone (Safari):** open the dashboard → **Share** → **Add to Home Screen** → **Add**. Works on your
  local network address (for example `http://192.168.1.50:8765`).
- **Android (Chrome):** menu (⋮) → **Add to Home screen** or **Install app**.
- **Desktop (Chrome / Edge):** the install icon in the address bar. Chrome and Edge only offer this on
  `https://` or `localhost`; on a plain `http://` network address use a bookmark instead.

Opening the installed app again brings its open window to the front (Chrome and Edge on a computer).

In the installed app there's no browser reload button: use **Settings → General → Reload**. Renaming the
dashboard later doesn't rename an icon already on the home screen; remove it and add it again.

### On a phone

Two lines stay at the top. The first has the app you're in (tap it to switch, when you have your own apps), search and
Settings. The second has how many printers are printing, paused, finished and so on: tap one to see just those, tap it
again for all. **Filter** at the end of that line has everything else: view, cameras, sort, group, filters and job history.

### Your own apps

`PF_APPS` adds your own web apps to the app switch (PrintFloor | your apps). A bare `floor` entry sets where
PrintFloor's own button goes, e.g. `'queue|Queue|http://…;floor;notes|Notes|http://…'` gives Queue | PrintFloor | Notes. Each one opens under PrintFloor's header
in the same tab and keeps its place when you switch away and back. **Settings** shows every app's
version with a **Reload**, plus any settings the app adds itself (below).

Apps can also be listed in `apps.txt` in PrintFloor's data folder, one `key|Name|http://address` per line (`#` for
notes). It's read when PrintFloor starts, after `PF_APPS` (which wins if both use the same key), so an app installed
on the same computer can add itself.

What an app needs to look right inside PrintFloor:

- **Relative links** (`api/items`, not `/api/items`): PrintFloor serves it at `/<key>/`. Its own redirects and
  cookies are moved under `/<key>/` automatically.
- Optional: hide its own title bar when the address has `?shell=1`.
- Optional: hash routes (`#/calendar`) — PrintFloor shows them in its address (`/#notes/calendar`).
- Optional: be found by **Search everything** (the magnifier in the top bar, or Ctrl+K): answer `GET api/find?q=words`
  with `{"items": [{"kind": "Note", "title": "Paint colors", "sub": "Garage", "to": "#/note/7"}]}`. `to` is one of the
  app's hash routes. PrintFloor asks every app at once and shows what comes back with its own printers; an app that
  has no `api/find` is left out, and one that answers 401 gets "Log in to … to search it".
- Optional: show its version in PrintFloor's Settings (General): answer `GET api/version` (or
  `api/status`) with `{"version": "1.2.3"}`.
- Optional: read the theme from `localStorage["theme"]` (`light`, `dark`, anything else = follow the system).
  PrintFloor also sets `data-theme` on the app's `<html>` when you change it.
- Optional link to another app: `window.top.pfShell?.open("notes", "#/page")`.
- Optional: give one of its pages a button of its own in the menu, right after the app's. Answer `GET api/shell-pages`, without
  a login, with `{"pages": [{"key": "notes", "name": "Notes", "path": "notes"}]}`. The button opens `/<app>/notes?shell=1`; the
  key has to be one no app uses.
- Optional: put the app's settings on PrintFloor's **Settings** page. Answer `GET api/settings-pages` with
  `{"pages": [{"id": "ink", "topic": "ink", "name": "Ink", "about": "Colors and pens", "order": 45, "title": "Ink colors", "words": "pen"}]}`,
  and when the app's page is opened with `?set=ink`, show only that part of its settings (PrintFloor makes the frame as tall
  as the page). Pages with the same `topic` share one entry; PrintFloor's own topics are `general`, `printers`, `people` and
  `connections`. `words` are extra words "Find a setting" matches. An app that isn't there, or has none, adds nothing.
  The older `window.top.pfShell?.setMenu?.(window, [{ label: "Categories", run: () => openCategories() }])` still works.

PrintFloor's request checks (names it answers to, cross-site writes) apply to the apps too. Logins stay the app's own.

## Remote access and security

The dashboard has **no login of its own**, and it can pause and stop prints and switch printers off through their
plugs. Anyone who can reach the page can use it.

- On the home network, treat it like any other unauthenticated LAN service.
- **Do not expose it to the internet without authentication.** A Cloudflare Tunnel with **Cloudflare Access**
  in front works well: create a self-hosted Access application for the hostname with an *Allow* policy listing
  specific email addresses, and turn on **Protect with Access** (JWT validation) on the tunnel's published
  application. Press Enter after pasting the AUD tag; the field takes a list.
- **Reached by a domain name** (e.g. `printfloor.example.com` through a tunnel or proxy): add that name to
  `PRINTER_DASH_ALLOWED_HOSTS`. Otherwise the dashboard answers "doesn't answer to the name …". This blocks
  *DNS rebinding*, where a web page you visit points its own domain at the dashboard's address to control it.
- The U1 "Smooth video" button connects directly to the printer and only works on the home network.
- **U1 Remote Screen** (extended firmware) passes taps through to the printer's touchscreen: anyone who can open
  the dashboard can operate those printers' screens. Keep the dashboard behind a sign-in if it's on the internet.
- The **AI connector** is off until you turn it on. When on, `/mcp` answers anyone with its token, read-only;
  behind Cloudflare Access only that path is let through ([docs/ai-connector.md](docs/ai-connector.md)).

What the dashboard does to protect itself:
- **Secrets stay on the server:** Bambu access codes, the Bambu account token, the Govee API key, notification
  addresses and passwords or tokens in camera URLs are stored in the data folder and never sent to the browser.
- **Secrets only go where they were entered:** changing a printer's address requires typing its access code / API
  key again. A Bambu printer that announces a new address is only followed automatically if it presents the same
  certificate it had before.
- **Other websites can't use it through your browser:** changes coming from another site are refused, the page
  can't be shown inside another site, and a content security policy limits what the page may load.
- **Printer data is treated as untrusted:** colours, names and messages from printers are checked or escaped, and
  message and file sizes are capped.

## Behavior notes and known limitations

These are deliberate rules or printer quirks that can look odd.

### Status and connections

- **How fast a printer shows Offline** after it disappears: Bambu ~30–90 s (connection drop or 90 s of
  silence), U1 ~10 s (polled every 3 s), CC ~20 s (polled every 15 s). The dashboard keeps retrying
  (up to once a minute) and the card recovers by itself.
- **"Last seen"** is the last time the printer itself reported, not when the dashboard gave up. It is saved, so
  it survives a dashboard restart.
- **Bambu P1P / A1** send changes only; a full refresh is requested at most every 5 minutes because the P1P lags
  when asked more often. The X1C sends full reports.
- **Bambu filament remaining %** is not available over the local connection (the printer reports 0 on
  firmware 01.12 even when the screen shows a value), so it is hidden.
- **CC Canvas filament** is read every 5 minutes while idle and every 2 minutes while printing (disable the
  printing reads with the `canvas_while_printing` setting). Between reads, the last values are shown.
- **CC pause reasons are not available**: the printer does not report why it paused over the network (checked
  during a real "filament or spool may be jammed" pause). The card just says "Paused".
- **U1 pause reasons** come from `print_stats.exception` (e.g. "Paused: filament tangled (Toolhead 2)") and are
  only shown while the printer is paused or in error, because the U1 may keep the message after resuming.
- **Bambu pause reasons** come from the printer's stage or error code; texts are from the ha-bambulab table.
  An unknown code shows no text rather than a guess.

### Printer names

- **"Use the printer's name"** (Details → Edit): the card shows the name the printer reports and follows it when
  you rename the printer (Bambu Studio / Handy, Fluidd / Mainsail, the printer's screen). Name sources: Bambu = its
  network announcement (heard on this network only), U1 / Klipper = Moonraker's `device_name`, or the host name
  if there is none; CC = the name it reports.
- A printer added with the name left blank follows its own name from the start. **Typing a name** turns following
  off; ticking the box turns it back on and takes the printer's current name at once.
- A printer that never reports a name keeps the one it has.
- **Job history shows each printer's current name**, including jobs from before a rename (history follows the
  printer, not its name). The CSV export does the same.

### Bambu access codes

- The LAN **access code changes** when a Bambu printer is set up again (new Wi-Fi, removed and re-added in Bambu
  Handy). The card then shows **Access code rejected**.
- With a **linked Bambu account**, the dashboard fixes this by itself: on a rejected code it reads the printer's
  current code from the account (at most every 5 minutes per printer), connects with it and saves it.
- Without a linked account, enter the new code in Details → Edit (on the printer: Settings → WLAN / Network shows
  it).

### Bambu printer on a new address

- A new Wi-Fi network or DHCP lease can give a printer a **new IP address** (the card shows `unreachable` / `No route
  to host`). Bambu printers announce their address on the network, and the dashboard follows a printer it knows
  (same serial number) to the new one by itself. Details shows "changed from … on …".
- Because the access code is sent to that address, it only moves when **all** of these hold: the announcement
  came from the new address itself, the old address no longer answers, and the new address presents a certificate
  issued to the printer's serial number. Otherwise it stays put (see the log) and you can change it in Details.
- A host **name** (e.g. `p1.local`) is never replaced, only IP addresses. Printers away from this network (cloud
  connection) aren't heard, so nothing changes for them.

### Bambu account sign-in

- When Bambu stops accepting the saved sign-in (anywhere: cover images, cloud connection, access-code recovery,
  Add printer), the dashboard **remembers it**, also across restarts: the Settings button gets an orange dot and Settings →
  Bambu account says to sign in again. Until then those cloud features are off. Signing in again clears it.

### Bambu cloud connection (remote printers)

- Each Bambu has **Connection: Automatic / This network only / Bambu cloud only** (Details). Default: Automatic.
- **Automatic** uses the local connection. If that fails for **2 minutes**, and a Bambu account is linked, and the
  printer is on that account and not marked offline there, it switches to the cloud. While on the cloud it checks
  the local network every **10 minutes** and switches back when the printer answers.
- While on the cloud the card shows a **"via cloud"** tag, the **camera button is hidden** and previews only come
  from the account (cloud-started prints); files can't be read from the printer.
- Your home printers can briefly show "via cloud" if the machine running the dashboard loses them on the network; they switch back within
  10 minutes.
- The cloud connection details come from community projects and have only been tested against a stand-in
  server so far. The printer must stay in normal cloud mode (not LAN Only).

### Printer control

- The buttons only show while a print is running or paused; the dashboard checks the state again before sending.
- **Klipper / U1**: Moonraker's pause, resume and cancel (your `PAUSE` / `RESUME` / `CANCEL_PRINT` macros run).
- **Centauri Carbon**: SDCP commands, on a short connection of their own. If open slicers hold all of the
  printer's connection slots, the button says so; try again.
- **Bambu Lab**: only over the home network, and only with the printer in **Developer Mode** (on the printer:
  Settings → Network → LAN Only Mode, then Developer Mode). Bambu's current firmware refuses commands from other
  apps otherwise. Developer Mode keeps the printer off the Bambu cloud (no Bambu Handy or MakerWorld printing).
  Printers reached through the Bambu cloud show the buttons greyed out.
- The AI connector stays read-only: it can't pause or stop anything.
- **Developer Mode is detected** from the printer's own report (`print.fun`, or `flag3` on firmware that leaves it
  empty). Off: the Control section in Details says so. Not reported, or reported off while the printer's screen says
  on: **Check Developer Mode** in Details sends the external spool's own settings back unchanged, which only
  Developer Mode accepts. A command that goes through wins over the report until the printer reconnects.
- **Control panel** (shown only when the printer takes commands):
  - **Start a print**: a file already on the printer (Bambu: SD card and its cache folder; Klipper: its G-code
    files), or one from a mapped drive (Browse; needs `PF_PATHS`), which is copied to the printer first. Bambu needs a
    *sliced* 3MF (in the slicer: Export plate sliced file); Klipper needs G-code. Pick the plate and, on Bambu, which
    AMS slot prints each filament (filled in by matching material and color). Start asks first.
  - **Light** and **speed** (Silent / Standard / Sport / Ludicrous) on Bambu; speed % on Klipper.
  - **Temperatures** and **fans**: target values (0 = off).
  - **AMS slots** (Bambu): material and color of what's loaded, like setting it on the printer's screen.
  - Bambu commands follow the community's protocol notes (OpenBambuAPI, ha-bambulab), not Bambu documentation.

### Cameras

- **P1P / A1 / A1 Mini** cameras send still pictures, about 0.5–2 per second. There is no video stream on these
  models; smooth video needs an external camera.
- **X1C** sends real video (RTSPS, port 322) that browsers can't play, so the dashboard turns it into pictures
  (about 10 a second) while someone is watching. Turn on **LAN Mode Liveview** in the printer's network settings
  (LAN Only Mode is not needed); restart the printer if the camera still says the port is closed.
- **U1 stock firmware**: the camera only produces pictures while it is asked every few seconds, ~1–3 fps.
- **U1 with the [extended firmware](docs/printers/snapmaker-u1.md#camera-stock-firmware-vs-extended-firmware)**
  (paxx12): snapshots plus an optional "Smooth video" (WebRTC, home network only).
- **CC**: the stream is switched on when someone watches and off again 10 seconds after the last viewer leaves.
  The printer allows only a few viewers at once, including Elegoo's apps
  ([details](docs/printers/elegoo-centauri-carbon.md#camera)).
- Streams run only while a card, popup or the camera wall is open; a background browser tab stops pulling frames.

### Uptime and reboot detection

- **U1 / Klipper**: real uptime from Moonraker (`/machine/proc_stats`, read every 5 minutes).
- **Bambu**: no uptime is reported. A reboot is detected when the report counter (`sequence_id`) starts over
  (a drop of more than 50, seen twice in a row). The time shown is when the dashboard noticed, usually within a
  minute. A Bambu shows **no uptime until the first reboot the dashboard has seen**. A reboot while the dashboard
  was down is caught when it comes back and dated then; it corrects itself on the next reboot.
- **Centauri Carbon**: no uptime or counter. After power-on its position reads exactly `0,0,0` until it moves;
  homing gives a real position. Moved/homed → `0,0,0` is treated as a reboot, dated when noticed. A reboot
  followed by a move before the dashboard's next poll (15 s) is missed.

### Smart plugs (Govee)

Setup (getting the API key, linking it, matching plugs to printers) and troubleshooting:
**[docs/govee.md](docs/govee.md)**.

- **Rate limit**: Govee allows about 10,000 requests a day. Background polling stops after 3,000 of the
  dashboard's own requests (or when fewer than 2,000 remain), so on/off and emergency stop always have room.
- **Plug state** is read every 5 minutes for printers that are not online. An online printer's plug is assumed to
  be on (except for 5 minutes after the dashboard turned it off) and is read every 30 minutes, so an unplugged
  plug shows as offline.
- **Emergency stop**: turning a plug off while the printer is printing, paused, receiving a file, has a hot
  nozzle (> 50 °C), is installing a firmware update or drying in the AMS requires typing the printer's name.
- **Turn on waits 15 seconds** after a turn off (the power supply must discharge).
- Every command is **checked by reading the plug back**, and re-sent once if it didn't switch. If the plug
  can't be read, the result is shown as "unconfirmed".

### Automatic power cycle

Optional per printer, **off by default**, only when a plug is assigned (Details → Power). Plug off, 15 s, plug on.
It runs only when **all** of these hold:

- A print has happened since the last reboot.
- The printer is online and **Finished or Idle**. Failed, cancelled, paused or error never qualify:
  someone should look at those first.
- It has been in that state for the configured **idle minutes** (the countdown).
- Nozzle under 50 °C; not printing, preparing or receiving a file; no firmware update or AMS drying in progress
  (Bambu; any unrecognized update state counts as "updating").
- The plug is on. A plug that is already off is never switched on.
- The daily time has come (local time zone), **unless the printer rebooted less than 12 hours before it**.
  If more than **24 hours** have passed since the last reboot (for example a long print ran through the daily
  time), it runs at the first moment the rules allow.

Other details:

- "Last reboot" = the latest of the dashboard's power cycles (manual or automatic) and the printer's own boot
  time where it can be detected (see above). Turning a printer back on from the dashboard counts as a power cycle.
- **Pause** skips the next cycle and clears itself at the following daily time. **Restart countdown** starts the
  idle minutes again. Anyone viewing the dashboard can use both.
- Printers are cycled **at least a minute apart**.
- If the dashboard or the machine running it restarts in the middle of a cycle, the plug is turned back on at startup. The "on" step
  retries for about 3 minutes; if it still fails the card shows "Reboot failed" and it tries again after 30 minutes.
- Turning it on for a printer sets the starting point to "now", so the first cycle is at a daily time at least
  12 hours later.
- The time zone is taken from the first browser that saves these settings, else `TZ`, else UTC.

### History and usage

- An imported job (from the printer's own history) is merged with a tracked job if it has the same id or started
  within 15 minutes of it.
- Bambu account print hours are in seconds on the X1C and minutes on the P1P / A1 / A1 Mini.
- The usage check against Bambu counters counts finished prints only, because the printer's counter does.

### Other

- **Firmware update available** is shown for Bambu printers only (confirmed on the X1C). It is a notice; updates
  are applied on the printer.
- **New-printer alerts** (a "!" on Settings when a new printer is found) are designed but not built yet.

## Diagnostic tools

Read-only scripts in [`tools/`](tools). Run them inside the container from the project folder, for example:

```sh
docker exec -i pf-printfloor python - "Centauri Carbon" \
    < tools/pause_probe.py > pause_CC.json
```

| Script | What it does |
|---|---|
| `pause_probe.py` | Dumps everything a U1 or CC reports (use while paused, or before/after a reboot). |
| `bambu_seq_probe.py` | Prints a Bambu's report counters (reboot detection check). |
| `x1c_camera_probe.py` | Checks whether the X1C camera stream (RTSPS 322) answers (if the camera won't show). |
| `camera_probe.py` | Measures camera frame rates per printer. |
| `govee_probe.py` | Lists Govee plugs and their state (key typed at a hidden prompt). |
| `ftp_range_check.py` | Checks Bambu FTPS ranged reads (thumbnail download). |
| `gen_bambu_filaments.py` | Regenerates the Bambu filament preset table. |

None of them change anything on a printer or plug; secrets are never printed.

## Development

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt     # Windows: .\.venv\Scripts\pip ...
.venv/bin/python -m pytest -q                      # runs against in-process fake printers
.venv/bin/python -m app                            # http://localhost:8765
```

The pictures in this file come from demo mode: `python tools/make_screenshots.py` takes them all again.

Releasing: set the version in `pyproject.toml` and `app/__init__.py`, then publish a GitHub release with a new tag
`vX.Y.Z` and add the release's section of `CHANGELOG.md`, or press **Generate release notes** (merged pull requests are sorted into sections by label, see
`.github/release.yml`). GitHub runs the tests, starts the
built container once as a check, and only then publishes the image (`X.Y.Z`, `X.Y` and `latest`). If the release
changes the database, first add an upgrade fixture with `tools/make_upgrade_fixture.py`, so
`tests/test_upgrade.py` proves older data still opens.

Watch one printer from the terminal (prints the normalized status every 5 s):

```sh
python -m app.cli drivers
python -m app.cli watch --driver bambu.x1c --host 10.0.0.90 --code <access code>
```

Tests use real status dumps from printers, with serials and addresses replaced (`tests/fixtures/`), and fake printers / clouds (`tests/fakes/`).

## Project layout

```
app/
  web.py                 FastAPI app: REST API, server-sent events, static files
  manager.py             runs the drivers, history, plugs, locations, reboot tracking
  models.py              one normalized status model for every printer
  store.py               SQLite: printers and app settings (secrets kept out of the UI view)
  history.py             job history, usage, audit against the printers' own counters
  cameras.py             camera sources and the shared frame hub
  plugs.py               Govee client, rate budget, power actions and log
  autocycle.py           automatic power cycle scheduler
  notify.py              notifications: events, who gets what, sending through Apprise
  mcp.py                 AI connector: read-only MCP server at /mcp, token handling
  shell.py               your own apps inside PrintFloor (PF_APPS): pass-through at /<key>/
  demo.py                demo mode (PF_DEMO=1): pretend printers for trying it out and for screenshots
  updates.py             offered updates (Windows)
  remote_screen.py       the U1's touchscreen in the browser
  guard.py               which names it answers to, cross-site checks
  files.py               file locations (PF_PATHS): Browse in the control panel
  cloud/bambu.py         optional Bambu account link (covers, devices, cloud MQTT login)
  drivers/
    base.py              lifecycle, reconnect/backoff, live vs poll mode
    bambu/               X1C, P1P, A1, A1 Mini (MQTT, FTPS thumbnails, error texts)
    klipper/             Snapmaker U1, generic Klipper (Moonraker)
    sdcp/                Elegoo Centauri Carbon (SDCP, Canvas)
  discovery/             Bambu SSDP listener, U1 / Klipper network search
  transports/            MQTT, FTPS, HTTP, WebSocket, TLS helpers
  static/                index.html, app.js, look-b.css, and pf-ui.* shared with your own apps (no build step)
docker-compose.yml       Docker Compose for any machine
Dockerfile               the image
.github/workflows/       tests on every change; tested image published for each release
tests/                   pytest suite, fixtures, fakes
tools/                   diagnostic probes
```

Class rule: printers that share a **protocol** get a family base class with a child per model. Shared
**transports** are helpers, not parent classes.

## Contributing

Bug reports and ideas: open an [issue](https://github.com/pomeroyfamily/pf-printfloor/issues). Include the
printer model and firmware, and what the card showed. Code changes: see [CONTRIBUTING.md](CONTRIBUTING.md).
Security problems: please report them privately, see [SECURITY.md](SECURITY.md).

Never include access codes, tokens, API keys, serial numbers or IP addresses from your own setup in issues,
logs or test files.

## License

[MIT](LICENSE). Third-party data is listed below.

## Third-party data

Bambu error texts come from [ha-bambulab](https://github.com/greghesp/ha-bambulab) (MIT). See
[`LICENSES-THIRD-PARTY.md`](LICENSES-THIRD-PARTY.md).
