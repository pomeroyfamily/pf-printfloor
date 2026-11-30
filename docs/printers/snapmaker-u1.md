# Snapmaker U1

Driver `snapmaker.u1`. Connects to Moonraker over HTTP (port 80). Local network only.

## Camera: stock firmware vs. extended firmware

| | Stock firmware | Extended firmware (paxx12) |
|---|---|---|
| Card and camera wall | Still pictures, about 1–3 per second | Still pictures, about 3 per second, 1080p |
| Popup | Same pictures | Same, plus **Smooth video** |
| Setup | None | Install the firmware on the printer |

- **Stock:** the U1 only makes camera pictures while it's asked for them every few seconds. The dashboard does
  that only while a camera is open.
- **Extended firmware:** the community
  [Snapmaker U1 Extended Firmware](https://github.com/paxx12-snapmaker-u1/SnapmakerU1-Extended-Firmware)
  by paxx12 adds a real camera stream. The dashboard finds it by itself (no setting), and the camera popup gets a
  **Smooth video** button: full frame-rate WebRTC video straight from the printer, **home network only** (it
  doesn't go through the dashboard, so it doesn't work over a remote connection to the dashboard).
- The extended firmware is not made by Snapmaker or by this project. Read its instructions and keep the stock
  firmware file so you can go back.

## Remote Screen (extended firmware)

The extended firmware can show the printer's touchscreen in a browser, with touch control
(`http://<printer>/screen/`). When it's turned on and running, the U1's card gets a **Remote Screen** button (a
monitor icon next to the camera). It opens the printer's screen in a window inside the dashboard, live, and **taps,
drags and swipes go to the printer**, just like touching the real screen. It goes through the dashboard, so it also
works away from home. **Open on the printer** in that window opens the printer's own page instead (home network
only).

**Touch control is real control.** Anyone who can open your dashboard can use the printer's screen through it:
cancel a print, move the axes, start a print. Keep the dashboard behind a sign-in (for example Cloudflare Access)
if it's reachable from the internet.

- Turn it on in the printer's Firmware Config page (`http://<printer>/firmware-config/` → Web → **Remote Screen
  Access**), then reboot the printer once it's done printing. A reboot ends a running print.
- The dashboard checks every 5 minutes and after the printer reconnects, so the button shows up within a few
  minutes of the reboot. Turned off again, the button goes away the same way.
- The firmware's docs don't mention a password for this page unless you turn on the Firmware Config web sign-in,
  so anyone on your home network can use the touchscreen.

**If extended-firmware pictures come back empty** (black or no picture) after installing it: in the printer's
camera settings set the camera to **Internal**, save, then set it back to **Paxx12** and save.

## Status

- Polled every 3 seconds. Shows Offline about 10 seconds after it disappears.
- **Pause reasons** come from the printer (for example "Paused: filament tangled (Toolhead 2)") and are only shown
  while it's paused or in error, because the U1 can keep the message after resuming.
- **Prints the printer stops itself** (for example "Corexy home is unstable" while homing at the start) are reported
  by the U1 as *cancelled*, the same as one you cancel. The dashboard tells them apart by the printer's error and
  shows them as **Failed: Stopped by the printer: …**, counts them as failed in the success rate, and sends the
  Failed notification. Prints you cancel stay Cancelled.
- **Name:** "Use the printer's name" follows Moonraker's device name, or the host name if there is none.
- **Uptime:** real uptime from Moonraker, read every 5 minutes.
