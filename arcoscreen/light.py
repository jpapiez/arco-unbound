# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""Chamber light. On the Arco (MKS RK3328) it hangs directly on a host GPIO: gpiochip2, line 15, 1 = on.

Arco Unbound lets Klipper own that line (`[output_pin chamber_light]`, pin `rpi:gpiochip2/gpio15` through the host
MCU), so the display, Mainsail and macros all switch the same pin and see the same state: KlipperLight sends
`SET_PIN PIN=chamber_light` and reads the value back from Klipper's status. Light (gpioset) stays for --dry-run and
for printers without that section."""
import asyncio
import logging
import shutil

log = logging.getLogger('arcoscreen.light')


class Light(object):
    def __init__(self, chip='gpiochip2', line=15, dry_run=False):
        self.chip, self.line, self.dry_run = chip, line, dry_run
        self.on = None
        self.tool = shutil.which('gpioset')

    async def set(self, on):
        on = bool(on)
        if self.dry_run:
            log.info('[dry-run] light %s', 'on' if on else 'off')
        elif not self.tool:
            log.error('gpioset (libgpiod tools) not found - cannot switch the light')
            return False
        else:
            proc = await asyncio.create_subprocess_exec(self.tool, self.chip, '%d=%d' % (self.line, 1 if on else 0))
            if await proc.wait() != 0:
                log.error('gpioset failed for %s line %d', self.chip, self.line)
                return False
        self.on = on
        return True


class KlipperLight(object):
    """the light as a Klipper output_pin; `screen` is the OwnScreen (its mr and its merged Klipper state)"""
    OBJ = 'output_pin chamber_light'

    def __init__(self, screen):
        self.screen = screen

    @property
    def on(self):
        v = self.screen.state.get(self.OBJ, {}).get('value')
        return None if v is None else v > 0

    async def set(self, on):
        try:
            await self.screen.mr.call('printer.gcode.script',
                                      {'script': 'SET_PIN PIN=chamber_light VALUE=%d' % (1 if on else 0)})
        except Exception as e:
            log.error('SET_PIN chamber_light: %s', e)
            return False
        self.screen.state.setdefault(self.OBJ, {})['value'] = 1.0 if on else 0.0   # before the status update arrives
        return True
