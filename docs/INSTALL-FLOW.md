# Arco Unbound — install flow

The install as diagrams, from the USB stick to a printer that prints. The steps for owners are in
[QUICKSTART.md](QUICKSTART.md); the flasher is explained in [selfflash/README.md](../selfflash/README.md).

> 🛑 **Do not install KAOS.** It is currently no longer supported and must not be installed on Arco Unbound: it is
> incompatible with the new scripts and the new software.

## 1. USB install (from stock Buster, Arco Unleashed or Arco Unbound)

```mermaid
flowchart TD
    A[Extract Arco-Unbound-USB.zip<br/>to a FAT32 stick] --> B[Plug in, SSH as mks]
    B --> C["sudo sh install-unbound.sh"]
    C --> D{Payload SHA-256<br/>matches?}
    D -- no --> D1[Stop: copy the file again<br/>nothing changed]
    D -- yes --> E[Unpack to ~/selfflash<br/>start the tool]
    E --> M{Menu}
    M -- 1 Check --> K[Verify image + checksum<br/>show target eMMC] --> M
    M -- 2 Back up --> BK[Arm backup, reboot]
    BK --> BK2[initramfs copies the eMMC<br/>to the stick, split for FAT32] --> BK3[Reboot into the old system] --> M
    M -- 4 Cancel --> X[Disarm, rebuild initramfs]
    M -- 3 Install --> V[Verify image, detect eMMC,<br/>work out the Wi-Fi]
    V --> Y{"One summary:<br/>risk, target, image, Wi-Fi<br/>type yes"}
    Y -- no --> M
    Y -- yes --> AR[Write parameters, build initramfs,<br/>stop the display host, reboot]
    AR --> S{Image still<br/>on the stick?}
    S -- no --> S1[Flasher stands down<br/>old system boots]
    S -- yes --> W[initramfs: verify again,<br/>write the eMMC, progress on the display]
    W --> FB[Reboot into Arco Unbound]
```

Pulling the stick and power-cycling is the escape hatch at every point **before** "write the eMMC".

Wi-Fi for the new system, first match wins: `no_wifi.txt` → `wifi-seed.txt` → the network the printer uses
now → nothing. With `no_wifi.txt` or nothing, the Wi-Fi is set up on the display at the first boot. The
phone portal only comes up when there is no working display (see the diagram below). A `wifi-seed.txt` beside
`no_wifi.txt` stays on the stick but is not used at the first boot either.

## 2. First boot

`arco-firstrun.service` runs once as root; `arcoscreen` starts in parallel as a user service and is the
only program that writes to the panel.

```mermaid
flowchart TD
    A[Boot] --> B[SSH host keys, grow the filesystem,<br/>USB automount]
    B --> C[optimize-boot.sh:<br/>guards, units, hostname unbound, banner]
    C --> D[Stick: Wi-Fi seed, the installer's display choice]
    D --> N{Wi-Fi configured?}
    N -- yes --> O[Join it, wait until online<br/>up to 90 s, longer while joining]
    N -- no --> E
    O --> E[Release the display:<br/>arcoscreen flashes it if needed]
    E --> F[Wait while the display flashes<br/>about 10 min, up to 30]
    F --> W{Online?}
    W -- yes --> H[Disable firstrun - done]
    W -- no --> X{Display working?}
    X -- yes --> V[First-run setup on the display<br/>until online or Done]
    V --> H
    X -- no --> P[Portal Arco-Unbound-Setup<br/>phone: choose network] --> R[Reboot] --> A
```

From the end of the installer until the display flash starts, about 3 minutes, the display keeps the installer's
picture with a moving bar: first *System written*, then *Preparing the display update*.

The display shows its first-run setup on every fresh install (language, country, time zone, theme, Wi-Fi),
also when the Wi-Fi came from the stick; the Wi-Fi page then shows the network already joined.

Coming from stock Buster, the MCUs still run the old firmware: after the setup on the display, the display
offers the MCU flash itself (it waits for the display flash and the setup first); over SSH it is `unbound` → `1`.

## 3. Display firmware check (every arcoscreen start)

The image carries `firmware/display/arco-unbound.tft` and its `VERSION`. The state file is
`~/.arco-unbound/display-flash.state` (`<state> <attempts>`).

```mermaid
flowchart TD
    A[arcoscreen starts] --> B{Kit has a .tft<br/>and VERSION?}
    B -- no --> Z[Nothing to do]
    B -- yes --> C{State}
    C -- "running, 3 attempts" --> F1[Mark failed<br/>use unbound → d]
    C -- running --> FL[Flash again from the start]
    C -- other --> Q[Ask the panel its version]
    Q --> FO{State foreign?}
    FO -- yes --> FO1{Panel = kit version?}
    FO1 -- yes --> DN[State done]
    FO1 -- no --> LA[Leave it alone<br/>owner flashed it on purpose]
    FO -- no --> V{Panel answers<br/>a version?}
    V -- "= kit version" --> DN
    V -- "other Unbound version" --> PR{Printing?}
    PR -- yes --> LT[Ask again next start]
    PR -- no --> ASK[Offer the update on the display] -->|confirmed| FL
    V -- "no answer<br/>(factory firmware, update mode)" --> FA{failed, 3 attempts?}
    FA -- yes --> F1
    FA -- no --> FL
    FL --> RS[State running, attempts +1<br/>230400 baud, about 10 min<br/>failed: 115200, about 15 min]
    RS -->|ok| DN2[State done, panel restarts]
    RS -->|error| FD[State failed]
    RS -->|power lost| A
```

Flashing by hand: `unbound` → `d`, or `bash ~/arco-unbound/scripts/display-flash.sh [file.tft]` (stops
and restarts the display service around it). A file that is not the kit's own firmware ends in the state
`foreign`, so arcoscreen does not overwrite it — that is how the factory firmware goes back before a
return to Buster.

## 4. Updates

```mermaid
flowchart LR
    A[Mainsail/Fluidd update manager<br/>or unbound → 6] --> B[git pull of ~/arco-unbound<br/>on the chosen channel]
    B --> C[Next Klipper start: guards]
    C --> D[Extras copied into Klipper,<br/>AddOn.cfg merged - your on/off kept,<br/>update entry, theme, macro groups]
    B --> E{New display firmware<br/>in the update?}
    G[USB update package<br/>System → USB on the display] --> B
    E -- yes --> F[Next arcoscreen start:<br/>offered on the display,<br/>never during a print]
```

The display firmware is part of git (`firmware/display/arco-unbound.tft` and `VERSION`), so an update brings
code and display firmware together; the display then offers the new version once (about 10 minutes).
