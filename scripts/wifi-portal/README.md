# Arco Unbound WiFi captive portal

A small first-boot WiFi onboarding for a **phone**: the user picks a network on a phone page, the printer
reboots and joins it. The printer's display has its own WiFi page (arcoscreen); this portal is the way that
works without the display, and it never draws on the panel.

## Flow
1. First boot: `arco-firstrun.service` runs `arco-firstrun.sh` (SSH keys, resize, USB automount, guards,
   WiFi seeds from the stick, WiFi first when there is one, then it waits while arcoscreen flashes the
   display firmware).
2. **Not online** (no WiFi configured, or it does not connect) **and no display to set it up on** (none
   connected, or its flash failed) → `wifi-portal.sh` starts the AP **`Arco-Unbound-Setup`** + the captive
   portal (`portal.py`). With a working display the first-run setup on the display does the WiFi instead;
   the portal is not started then.
3. The user connects a phone to that AP → the portal pops up (logo + network list + password + country).
4. On **Connect**: `portal.py` writes `wpa_supplicant-wlan0.conf` (mode 0600) and **reboots**. Name and
   password are written quoted as before; only when one of them holds a double quote, a backslash or a
   control character do both go out in wpa_supplicant's hex form (`ssid=<hex>`, `psk=<64 hex digits>`).
5. After the reboot `arco-firstrun.sh` runs again, finds the printer online and **disables itself**.
   Mainsail is then at `http://unbound.local`.

## Files
- `portal.py`      — the web server + the responsive page (logo, network dropdown, password, country)
- `wifi-portal.sh` — pre-scans WiFi, brings up hostapd + dnsmasq on `wlan0` 192.168.4.1, frees :80 (stops
  nginx; the reboot brings it back), runs portal.py; diagnosis goes to `arco-wifi-portal.log` on the stick
- `test-portal.sh` — tries the portal on a working printer with a safety net that restores the WiFi on the
  next boot (needs root on the printer; there is no offline test)
- `../arco-firstrun.sh` + `../../system/arco-firstrun.service` — the orchestrator

## Enabling it when building the image
```bash
sudo apt install -y hostapd dnsmasq                # prerequisites baked into the image
sudo cp ~/arco-unbound/system/arco-firstrun.service /etc/systemd/system/
sudo systemctl enable arco-firstrun.service
sudo systemctl disable hostapd dnsmasq             # we start them manually from wifi-portal.sh
```
Then sanitize + image as usual (the firstrun service fires on the recipient's first boot).

## Needs testing on real hardware
AP mode + the scan→AP handoff on the AP6212/brcmfmac, hostapd channel, and the captive-portal popup
behave differently per phone OS. Test the full cycle (AP up → portal → submit → reboot → online) on an
actual Arco before shipping an image.
