# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
"""arcoscreen - the display host of Arco Unbound: drives the Arco's touch panel running the Arco Unbound display
firmware (firmware/display/, own licence) and talks to Klipper through Moonraker.

Layers:  tjc (panel protocol)  ->  panel (desired-state renderer)  ->  ownpanel (OwnScreen: start-up, Moonraker,
         frames, navigation, status bar, main loop) with one mixin per area: ownwifi, ownsystem, ownfirmware, ownboot,
         ownklipper, ownfiles, ownams, ownsaver, ownsound, ownmaint, ownpages, ownprint, ownviews, ownlist, update
         moonraker (Unix-socket JSON-RPC)   light (chamber light)   mdns (.local names)
Interface data: own_hmi.py (page ids, component names, picture table), generated from the display project.
"""
__version__ = '0.1.0'                # the kit's version is ../VERSION (updatepkg.detect_unbound)
