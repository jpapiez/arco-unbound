#!/bin/bash
# install-katapult.sh — flash the Katapult bootloader onto the MKS_THR (STM32F103) ONCE.
# Permanently fixes the factory-firmware revert + allows future flashing WITHOUT BOOT0.
# Physically required: the BOOT0 button on the toolhead. On the printer:  bash scripts/install-katapult.sh
set -e
KATAPULT_DIR="${ARCO_KATAPULT_DIR:-/home/mks/katapult}"

# Called by flash_mcus.sh from the display (ARCO_MCU_UI=display): fd 3 carries "::<event>" lines to
# arcoscreen, stdin brings the owner's answers, nothing is read from a terminal and root comes from the
# root-owned helper (see flash_mcus.sh). At the terminal everything below is as it always was.
UI="${ARCO_MCU_UI:-term}"
ev(){ [ "$UI" = display ] || return 0; printf '::%s\n' "$*" >&3; echo "  [display] $*"; }
ask(){ local a=""; ev "ask $1"; read -r a || a=""; echo "  answer to $1: ${a:-<none>}"; [ "$a" = yes ]; }

# The kit's MCU flash state lives in <home>/.arco-unbound, beside display-flash.state and the display's
# mcuflash.json -- the owner's home, also under sudo (flash_mcus.sh works it out the same way).
ARCO_HOME="$HOME"
if [ -n "${SUDO_USER:-}" ]; then
  _h=$(getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6) || _h=""
  [ -n "$_h" ] && ARCO_HOME="$_h"
fi
# before the cd into katapult below; shell words only, so the tool check further down still gets to speak
_d="${0%/*}"; [ "$_d" = "$0" ] && _d=.
SELF_DIR="$(cd "$_d" 2>/dev/null && pwd)" || SELF_DIR="$_d"
KIT_STATE="$ARCO_HOME/.arco-unbound"
MARK="$KIT_STATE/katapult-f103.done"
# The toolhead without firmware (2026-11-30). From the mass erase on, the F103 holds nothing a power-cycle could
# bring back: a write error, a Katapult that stays silent or a session that drops left an empty toolhead, and
# the old message advised a power-cycle. Recorded before the erase and read by flash_mcus.sh (end of run) and the
# display (it offers the toolhead flash again); only flash_mcus.sh removes it, once the Klipper firmware is
# written and verified. First word: "erased" (nothing on it), "katapult" (Katapult answered, firmware missing).
F103_STATE="$KIT_STATE/f103-flash.state"
_kit_file(){   # <file> <text>: written as the owner, also when this runs under sudo
  mkdir -p "$KIT_STATE" 2>/dev/null && printf '%s\n' "$2" > "$1" 2>/dev/null || return 1
  if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then chown "$SUDO_USER": "$KIT_STATE" "$1" 2>/dev/null; fi
  return 0
}
ERASED=0
toolhead_empty_msg(){
  echo ""
  echo "!! The toolhead (F103) is erased and has no working firmware now. A power-cycle does NOT help."
  echo "   Run the toolhead flash again, the full way with BOOT and RESET (Katapult first, then the firmware):"
  echo "     on the display:  More -> Power -> Flash MCU firmware, Toolhead (F103)"
  echo "     over SSH:        bash $SELF_DIR/flash_mcus.sh --install-katapult f103"
  echo "   Until then Klipper cannot reach the toolhead."
}

# Not while a print is running: step 3 stops Klipper (scripts/_print-guard.sh). Asked first, before the
# build -- unless flash_mcus.sh called us: it asked already, and Klipper is down by now, on purpose.
if [ "${ARCO_KATAPULT_INLINE:-0}" != 1 ]; then
  if . "$(dirname "$0")/_print-guard.sh" 2>/dev/null; then
    if ! arco_refuse_if_printing "installing Katapult stops Klipper"; then ev "fail printing"; exit 1; fi
  else
    echo "!! scripts/_print-guard.sh is missing -- could not check whether a print is running."
  fi
fi

# One MCU flash at a time: the same lock as flash_mcus.sh, so a second SSH session or the display cannot
# reset the toolhead while this writes it. When flash_mcus.sh called us (ARCO_KATAPULT_INLINE) it holds
# that lock already and we run under it; taking it again here would only find it held by our caller.
# The lock file as fd 9, opened exactly as scripts/flash_mcus.sh does (see the comment there): an existing
# file read-only, since fs.protected_regular refuses O_CREAT on another user's file in a sticky directory.
# ARCO_MCU_LOCKS (space-separated paths) is for the tests only (2026-12-14), as in flash_mcus.sh.
mcu_lock_open(){
  local L
  for L in ${ARCO_MCU_LOCKS:-/run/lock/arco-mcuflash.lock /tmp/arco-mcuflash.lock}; do
    if [ -e "$L" ]; then
      { exec 9<"$L"; } 2>/dev/null && return 0
    elif { exec 9>>"$L"; } 2>/dev/null; then
      chmod 0644 "$L" 2>/dev/null
      return 0
    elif [ -e "$L" ]; then                 # created by the other side in the same instant
      { exec 9<"$L"; } 2>/dev/null && return 0
    fi
  done
  return 1
}
if [ "${ARCO_KATAPULT_INLINE:-0}" != 1 ]; then
  mcu_lock_open
  if ! flock -n 9; then
    echo "Another MCU flash is running (from the display or another SSH session) -- wait for it."
    ev "fail busy"; exit 1
  fi
fi

echo "=== Prerequisites ==="
if [ "$UI" = display ]; then
  # no apt from the display (it needs a password and a network): the image ships these
  for t in stm32flash python3 git make; do
    command -v "$t" >/dev/null 2>&1 || { echo "  missing: $t"; ev "fail katapult-tools"; exit 1; }
  done
  echo "  stm32flash / python3 / git / make present"
else
  sudo apt install -y stm32flash python3-serial git build-essential >/dev/null
  echo "  stm32flash / python3-serial / git / build-essential ok"
fi
ev "step f103 katapult-build"

echo "=== 1) Get Katapult ==="
if [ ! -d "$KATAPULT_DIR" ]; then
  git clone https://github.com/Arksine/katapult "$KATAPULT_DIR" || { ev "fail katapult-clone"; exit 1; }
else
  echo "  $KATAPULT_DIR already exists"
fi
cd "$KATAPULT_DIR"

echo "=== 2) Configure ==="
# The image ships a complete, correct .config for THIS toolhead, built from this same Katapult
# version. Opening menuconfig on top of it asked the owner to confirm six values that were already
# right — six chances to mistype, in a step whose mistakes only surface two steps later as
# "Error sending CONNECT", by which point nobody suspects a menu they clicked through.
#
# So: verify what is there, and only fall back to the menu if it is missing or wrong.
# The values are checked by SYMBOL, not by what the menu labels them. Note that Katapult's
# "8KiB offset" is CONFIG_STM32_APP_START_2000 / CONFIG_LAUNCH_APP_ADDRESS=0x8002000 --
# FLASH_APPLICATION_ADDRESS is 0x8000000 here, because that is where KATAPULT ITSELF lives. Reading
# that as the app offset is the obvious mistake, and it would fail a correct config.
WANT="CONFIG_MACH_STM32F103=y
CONFIG_STM32_CLOCK_REF_8M=y
CONFIG_STM32_APP_START_2000=y
CONFIG_STM32_SERIAL_USART1=y
CONFIG_SERIAL_BAUD=250000
CONFIG_LAUNCH_APP_ADDRESS=0x8002000"

# A freshly cloned katapult has no .config, and then the menu would open after all — which is exactly
# the case this is meant to remove. The kit carries the known-good one, so lay it down first.
SEED="$(cd "$(dirname "$0")/.." && pwd)/config/templates/katapult-f103.config"
if [ ! -f .config ] && [ -f "$SEED" ]; then
  cp "$SEED" .config
  echo "  no .config (fresh clone) — installed the kit's known-good one"
fi

need_menu=0
if [ ! -f .config ]; then
  echo "  no .config here and none in the kit — the menu is needed"
  need_menu=1
else
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    if grep -qxF "$line" .config; then
      printf '  ok       %s\n' "$line"
    else
      printf '  WRONG    %s   (found: %s)\n' "$line" "$(grep -E "^${line%%=*}=" .config || echo 'not set')"
      need_menu=1
    fi
  done <<< "$WANT"
fi

if [ "$need_menu" = 0 ]; then
  echo "  the shipped configuration is correct for this toolhead — skipping menuconfig."
  echo "  (to inspect or change it anyway: cd $KATAPULT_DIR && make menuconfig)"
  make clean
  make olddefconfig
elif [ "$UI" = display ]; then
  echo "  the Katapult configuration does not match this toolhead -- the menu needs SSH: unbound -> 1"
  ev "fail katapult-config"; exit 1
else
  cat <<'TXT'
----------------------------------------------------------------------
 The configuration is missing or does not match this toolhead.
 In the menuconfig that follows, set EXACTLY:
   Micro-controller Architecture .... STMicroelectronics STM32
   Processor model .................. STM32F103
   Clock Reference .................. 8 MHz crystal
   Application start offset ......... 8KiB
   Communication interface .......... Serial (on USART1 PA10/PA9)
   Baud rate ........................ 250000
 Then save & exit (Q, then Y).
----------------------------------------------------------------------
TXT
  read -rp "   Press ENTER to open menuconfig..."
  make clean
  make menuconfig
fi
make
[ -f out/katapult.bin ] || { echo "ERROR: out/katapult.bin was not built."; exit 1; }

echo "=== 3) Stop Klipper + put toolhead into the ROM bootloader ==="
# Stop everything that can hold an MCU serial port, not just Klipper. flash_mcus.sh was fixed for
# exactly this and this script never got the same treatment: systemctl returns as soon as the unit
# reports stopped, but the kernel releases the fds a beat later, and a port that is still held is the
# most likely reason a flash silently does not take. Say so here rather than failing cryptically two
# steps later with "Error sending CONNECT", which reads as a hardware or timing problem and sends
# people back to the buttons.
# Never leave the printer down. From here on Klipper is stopped and the display paused, and this script
# runs under `set -e`: a failed erase, a Ctrl+C at the "press ENTER" below or an SSH session that drops
# ended it right there, with both left down (audit 2026-11-26). The handler puts back what this run
# stopped. Not when flash_mcus.sh called us (ARCO_KATAPULT_INLINE): it stopped them and has its own handler.
# No password may be needed here -- the terminal can be gone: sudo -n, then the display's root helper.
KLIPPER_WAS_ACTIVE=0
systemctl is-active --quiet klipper 2>/dev/null && KLIPPER_WAS_ACTIVE=1
DISPLAY_WAS_ACTIVE=0
STOPPED=0; RESTORED=0
_put_back(){
  local rc=$?
  trap - EXIT; trap '' INT TERM HUP PIPE
  set +e
  # after the erase only the toolhead flash brings the F103 back -- said also when flash_mcus.sh called us
  [ "$rc" != 0 ] && [ "$ERASED" = 1 ] && toolhead_empty_msg
  if [ "$STOPPED" = 1 ] && [ "$RESTORED" = 0 ] && [ "${ARCO_KATAPULT_INLINE:-0}" != 1 ]; then
    echo ""
    echo "!! install-katapult.sh ended before it was done (exit $rc) -- putting back what it stopped."
    if [ "$ERASED" = 0 ]; then
      echo "   If the toolhead was already put into its bootloader (BOOT + RESET), switch the printer off"
      echo "   and on again: until then Klipper cannot reach the toolhead."
    fi
    if [ "$KLIPPER_WAS_ACTIVE" = 1 ]; then
      if [ "$(id -u)" = 0 ]; then systemctl start klipper
      elif sudo -n systemctl start klipper 2>/dev/null; then :
      elif sudo -n /usr/local/sbin/arco-mcuflash klipper-start 2>/dev/null; then :
      else echo "   Klipper could NOT be started from here -- run:  sudo systemctl start klipper"; fi
    fi
    if [ "$DISPLAY_WAS_ACTIVE" = 1 ]; then _display_ctl start || true; fi
  fi
  exit "$rc"
}
trap _put_back EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
trap 'exit 141' PIPE

echo "  stopping Klipper (frees the MCU serial ports) and pausing the display..."
# Stopping klippy is what frees /dev/ttyS0 — it is the process holding it for [mcu MKS_THR]. The
# fuser check below is what proves the port is actually free; that is the guard that matters.
# (An attempt to mask the unit as well was removed: systemd does not restart an explicitly stopped
# service, and klipper.service is a regular file in /etc/systemd/system, where mask wants to place
# its symlink, so it refuses outright.)
if [ "$UI" = display ]; then
  sudo -n /usr/local/sbin/arco-mcuflash klipper-stop 2>/dev/null || true
else
  sudo systemctl stop klipper 2>/dev/null || true
fi
STOPPED=1
# arcoscreen (systemd USER service of mks) holds no MCU port, but it keeps sending G-code through
# Moonraker and would paint error pages while the toolhead sits in a bootloader. Paused, and started
# again at the end -- unless flash_mcus.sh called us: it paused it already and resumes it itself.
_display_ctl(){   # start|stop|is-active
  local uid; uid=$(id -u mks 2>/dev/null || echo 1000)
  if [ "$(id -u)" = 0 ]; then
    sudo -u mks XDG_RUNTIME_DIR="/run/user/$uid" systemctl --user "$1" arcoscreen 2>/dev/null
  else
    systemctl --user "$1" arcoscreen 2>/dev/null
  fi
}
if [ "$UI" = term ] && [ "${ARCO_DISPLAY_PAUSED:-0}" != 1 ] && _display_ctl is-active >/dev/null; then
  DISPLAY_WAS_ACTIVE=1; _display_ctl stop || true
fi
sleep 2
# Ends here, as flash_mcus.sh does (2026-12-14): the old warning went on to the BOOT/RESET question and the erase with
# Klipper on the port. Nothing is touched yet; the handler above starts what it stopped again.
if systemctl is-active --quiet klipper 2>/dev/null; then
  echo "!! Klipper is STILL running — 'sudo systemctl stop klipper' may have failed (sudo?)."
  echo "   Nothing was changed on the toolhead. Stop Klipper by hand, then run this again."
  ev "fail klipper-running"; exit 1
fi
if command -v fuser >/dev/null 2>&1 && fuser /dev/ttyS0 >/dev/null 2>&1; then
  echo "!! WARNING: something still holds /dev/ttyS0:"
  fuser -v /dev/ttyS0 2>&1 | sed 's/^/     /'
  echo "   Flashing with the port held will fail. Close it, then re-run."
fi
if [ "$UI" = display ]; then
  # the display shows the photo and the order (hold BOOT, tap RESET, let go of BOOT) and answers "yes"
  ask katapult-buttons || { echo "  cancelled on the display"; ev "fail katapult-cancelled"; exit 1; }
else
cat <<'TXT'
----------------------------------------------------------------------
 Put the MKS_THR into the ROM bootloader. The printer stays ON for this.

   1. Press and HOLD the BOOT button.
   2. Tap RESET  (press and release it) while BOOT is still held.
   3. Let go of BOOT.
   4. Press ENTER here.

 No hurry — once RESET is back up the chip stays in the bootloader.
----------------------------------------------------------------------
TXT
# No "immediately": the BOOT pins are latched on the fourth rising edge of SYSCLK after reset release
# (ST), so the boot mode is decided half a microsecond after RESET comes back up and the chip then
# stays in the ROM bootloader until something resets it again. Confirmed in practice on 2026-07-29 —
# the write that follows runs ~40 s at 9600 baud, which a three-second window could never have allowed.
read -rp "   Done? Press ENTER to erase and flash: "
fi

echo "=== 4) MASS-ERASE @9600 (essential!) ==="
# Without mass-erase, Katapult jumps into MKS bootloader leftovers @0x8002000
# -> flashtool later reports 'Error sending CONNECT'. 9600 because of cable signal quality.
ev "step f103 katapult-erase"
# Is the ROM bootloader there at all? (2026-12-14) stm32flash without an action only connects and reads the chip's
# id. The most common miss -- BOOT not held during RESET -- leaves the old firmware running: nothing answers here,
# nothing is erased, and no "erased" record may say otherwise (it used to be written first and the display then
# called an untouched toolhead empty on every start). A second connect to a bootloader that already answered is
# taken by stm32flash with a warning, so the erase below connects as before.
if ! stm32flash -b 9600 /dev/ttyS0; then
  echo "  The toolhead's ROM bootloader did not answer: BOOT was probably not held while RESET was tapped."
  echo "  Nothing was erased or written -- the toolhead still runs the firmware it had."
  echo "  Run this again and hold BOOT, tap RESET, then let go of BOOT."
  ev "fail katapult-noboot"; exit 1
fi
# Recorded BEFORE the erase: a power cut or a dropped session in the middle of it leaves the toolhead as empty as
# a finished erase does. The Katapult record goes with it -- whatever it said, this board no longer carries it.
rm -f "$MARK" 2>/dev/null || true
_kit_file "$F103_STATE" "erased $(date '+%F %T') -- firmware missing, run the toolhead flash again" \
  || echo "  (could not write $F103_STATE)"
ERASED=1
stm32flash -b 9600 -o /dev/ttyS0 || { ev "fail katapult-erase"; exit 1; }

echo "=== 5) Flash Katapult, then jump straight into it ==="
# -g 0x8000000 executes at Katapult's own start address the moment the write verifies, so the chip is
# sitting in Katapult when this returns. Without it the F103 stays in the ROM bootloader, the firmware
# flash that follows cannot connect, and the owner meets a "flash didn't take" message for a step that
# was never going to work -- which is exactly what happened to the first owner through this path.
#
# The previous version avoided -g deliberately ("without -g") but never recorded why, so this keeps the
# old route as the fallback rather than assuming the note was groundless: if the jump does not take, we
# ask for the one RESET tap, as before. Either way the chip ends up in Katapult before we return.
ev "step f103 katapult-write"
stm32flash -b 9600 -v -w out/katapult.bin -g 0x8000000 /dev/ttyS0 || { ev "fail katapult-write"; exit 1; }
sleep 2

echo "=== 5b) Confirm Katapult is actually listening ==="
FT="$KATAPULT_DIR/scripts/flashtool.py"
# Katapult's status answer (version, block size, application start, MCU type) is what this toolhead says about
# itself over the UART; it goes into the record below, and flash_mcus.sh trusts the record only while the board
# gives the same answer (2026-11-30).
katapult_status(){ python3 "$FT" -s -d /dev/ttyS0 -b 250000 2>/dev/null; }
KANSWER=""
if KANSWER=$(katapult_status); then
  echo "  Katapult answered — no RESET needed, the firmware flash can go straight ahead."
else
  KANSWER=""
  echo "  Katapult did not answer after the jump (the -g route did not take on this board)."
  if [ "$UI" = display ]; then
    ask reset-once || true
  else
    echo "  Tap RESET ONCE on the toolhead — NO BOOT this time — then press ENTER."
    read -r || true
  fi
  if KANSWER=$(katapult_status); then
    echo "  Katapult answered."
  else
    # Not a success (2026-11-30): this used to go on to "Katapult installed" and write the record, and the next
    # run then skipped the installation for good -- also with --install-katapult. Katapult is written, but
    # without its answer nothing proves it runs; the toolhead flash again (ROM path) is the way out.
    echo "  Still no answer. Katapult is written, but something else holds the port or the reset"
    echo "  did not take. Check with:  fuser -v /dev/ttyS0"
    ev "fail katapult-silent"; exit 1
  fi
fi
_kit_file "$F103_STATE" "katapult $(date '+%F %T') -- Katapult answered, Klipper firmware missing" || true

# record that THIS toolhead's F103 now carries the Katapult bootloader, with its answer (consumed by
# flash_mcus.sh). Written as the owner (not root) so flash_mcus can read/refresh it. Stripped at imaging time.
_kit_file "$MARK" "$(date '+%F %T')
$(printf '%s\n' "$KANSWER" | grep -E '^(Software Version|Protocol Version|Block Size|Application Start|MCU type):')" \
  || true

echo ""
echo "=== Katapult installed ==="
echo " Future flashes need no BOOT button at all — flashtool.py -r asks the running"
echo " firmware to hand back to Katapult over the same serial line."
if [ "${ARCO_KATAPULT_INLINE:-0}" = 1 ]; then
  # Called from flash_mcus.sh, which flashes the firmware next. Do NOT start Klipper here: it would
  # open /dev/ttyS0 and reset the F103 straight back out of the Katapult we just jumped into, and the
  # caller would then have to stop it again — which is precisely the compensation flash_mcus.sh used
  # to carry. Leave the port free and the chip where it is.
  echo " Leaving Klipper stopped and the toolhead in Katapult — the firmware flash follows."
else
  echo " Now flash the Klipper firmware:  bash flash_mcus.sh f103"
  sudo systemctl start klipper
  if [ "$DISPLAY_WAS_ACTIVE" = 1 ]; then _display_ctl start || true; fi
  RESTORED=1
fi
