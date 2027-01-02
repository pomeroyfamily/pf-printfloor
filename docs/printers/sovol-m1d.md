# Sovol M1D

Driver `sovol.m1d`. One fixed toolhead (T0) and a changer with six more (T1 to T6). It runs Klipper with Moonraker, so it connects over
HTTP on the local network: no account, nothing to install on the printer.

**Written before one was here to try.** If something is missing or wrong, please open an issue.

- **Add it:** Add printer > Sovol > Find on my network, or type its IP address (on the printer's screen, in the network settings).
- **Nozzles:** numbered T0 to T6, as on the printer.
- **Filament:** the printer doesn't report what is loaded. While it prints, each head shows the color and material from the sliced file. Colors
  sent to another head on the printer's screen are followed.
- **Camera:** the one on the printer's own web page (Mainsail).
- **Temperatures:** set from here up to 320 °C for a nozzle, 130 °C for the bed and 100 °C for the chamber.
