# Anycubic Kobra (S1, S1 Max and other Kobra OS printers)

> **Experimental.** Written from published protocol notes and tested against a fake printer only. If you try it on a
> real printer, please open an issue with what worked and what didn't.

PrintFloor can reach a Kobra in two ways. **Add printer → Anycubic → Find on my network** checks each printer and
tells you which one fits:

| Found | Use | What you get |
|---|---|---|
| Rinkhals installed | **Kobra with Rinkhals** | The Klipper driver: status, job, temperatures, pause / resume / stop |
| LAN Mode on | **Kobra S1 / S1 Max / Other Kobra (LAN Mode)** | Status, job, temperatures, fans, ACE slots, pause / resume / stop, camera |
| LAN Mode off | Turn LAN Mode on, or **From my Anycubic cloud** (unofficial, read-only) | The search says how to turn LAN Mode on |

## LAN Mode (stock firmware)

Turn it on at the printer: **Settings → Network → LAN Mode**, then **restart the printer** (the change only takes
effect after a restart).

Know before you turn it on:

- **The Anycubic app and cloud stop working** while LAN Mode is on. The two modes are exclusive.
- **There is no password.** In LAN Mode the printer hands its login to any device on your network that asks.
  Anyone on your network can watch and control it. Keep it on a network you trust.
- Anycubic officially supports LAN Mode only for Anycubic Slicer Next. Other software (PrintFloor included) uses it
  unofficially; a firmware update could change it.
- Other tools may also connect to the printer in LAN Mode at the same time (slicers, Home Assistant). It's not
  known how many the printer allows.

PrintFloor keeps the printer's login in memory only (it changes when the printer restarts) and never saves it.

Protocol facts come from [anycubic-lan](https://github.com/Nino6689/anycubic-lan) (MIT), captured on a Kobra S1,
firmware 2.7.2.7. The Kobra S1 Max (model 20029) is expected to behave the same; not confirmed.

## Rinkhals (community firmware)

[Rinkhals](https://github.com/rinkhals-community/Rinkhals) adds Moonraker (and Mainsail / Fluidd) next to the stock
Kobra OS. With it, PrintFloor uses its Klipper driver; LAN Mode isn't needed and the Anycubic app keeps working.

Know before you install it: it's unofficial firmware from the community, only for the firmware versions it lists,
installed at your own risk; a new Anycubic firmware has to wait for Rinkhals to support it.

## Anycubic cloud

For a printer with LAN Mode off and no Rinkhals: **Add printer → Anycubic → From my Anycubic cloud (unofficial)**.

Anycubic has no public API. Its cloud only accepts what Anycubic Slicer Next sends: Slicer Next's app ID, version and
secret, its TLS client certificate and key, the CA certificate, and your account token. **PrintFloor ships none of
these.** You paste your own, from your own Slicer Next, into PrintFloor.

Know before you use it:

- **It's unofficial.** Copying those values out of Slicer Next may be against Anycubic's terms of use. Your call.
- **It can stop working any day.** Anycubic can change its cloud or revoke those values.
- **Your account token is stored on the PrintFloor server** (never sent back to the browser). Anyone who can read
  the server's data folder could use it. Remove it any time (same screen → Remove the cloud login).
- **Read-only.** Status only: no pause / stop, no camera. For control use LAN Mode or Rinkhals.
- **One login, one connection:** all your cloud printers share one connection. Running other tools that use the same
  Slicer Next login at the same time may knock each other off.
- Not tested on a real account yet.

## Not supported

- Kobra 2 and older (no LAN Mode protocol).
