// written by tools/gen_web_look.py from arcoscreen/lookfile.py. Do not edit.
window.ARCO_LOOK = {
 "tiles": [
  "move",
  "fans",
  "filament",
  "calibrate",
  "more",
  "print",
  "console",
  "maintenance",
  "files",
  "settings",
  "system",
  "history",
  "macros",
  "power",
  "language",
  "wifi",
  "theme",
  "setup",
  "usb_update",
  "updates",
  "privacy",
  "reset",
  "bed_mesh",
  "input_shaper",
  "bed_screws",
  "z_tilt",
  "pid"
 ],
 "groups": [
  [
   "home page",
   [
    "move",
    "fans",
    "filament",
    "calibrate",
    "more",
    "print"
   ]
  ],
  [
   "More",
   [
    "console",
    "maintenance",
    "files",
    "settings",
    "system",
    "history",
    "macros",
    "power"
   ]
  ],
  [
   "settings page (system: see More)",
   [
    "language",
    "wifi",
    "theme",
    "setup"
   ]
  ],
  [
   "system page (console, maintenance: see More)",
   [
    "usb_update",
    "updates",
    "privacy",
    "reset"
   ]
  ],
  [
   "calibrate page",
   [
    "bed_mesh",
    "input_shaper",
    "bed_screws",
    "z_tilt",
    "pid"
   ]
  ]
 ],
 "sizes": [
  "small",
  "normal",
  "large"
 ],
 "least": 4.5,
 "figures": 4.0,
 "bar_pairs": [
  [
   "c_sl",
   "c_b1"
  ],
  [
   "c_sl",
   "c_b2"
  ],
  [
   "c_sl",
   "c_b3"
  ]
 ],
 "designs": {
  "unbound": {
   "title": "Unbound",
   "file": "arcoscreen_unbound.cfg",
   "prefix": "n_",
   "keys": {
    "areas": {
     "background": "bg",
     "bar": "bb",
     "card": "cc",
     "line": "cl",
     "key": "dd",
     "main_action": "aa",
     "pressed": "ah",
     "inactive": "di"
    },
    "text": {
     "normal": "tx",
     "muted": "mu",
     "symbol": "ic",
     "on_main_action": "on"
    },
    "printer": {
     "spool": "re",
     "spool_in_use": "ic2",
     "tube": "dm",
     "tube_in_use": "tu",
     "head": "hb",
     "head_idle": "pa",
     "fan": "hd",
     "nozzle": "so",
     "hot": "ho",
     "bed": "be",
     "bed_grid": "gr",
     "bed_edge": "ed",
     "frame": "ln"
    }
   },
   "most": 3,
   "sizes": false,
   "bars": false,
   "pairs": [
    [
     "tx",
     "bg",
     4.5
    ],
    [
     "tx",
     "bb",
     4.5
    ],
    [
     "tx",
     "cc",
     4.5
    ],
    [
     "tx",
     "dd",
     4.5
    ],
    [
     "mu",
     "bg",
     3
    ],
    [
     "mu",
     "cc",
     3
    ],
    [
     "on",
     "aa",
     2
    ],
    [
     "on",
     "ah",
     2
    ]
   ],
   "tones": {},
   "notes": {
    "background": "behind everything",
    "bar": "top bar and the strip with the side keys",
    "line": "lines between keys, in lists and around fields",
    "key": "keys and key strips that lie on a card",
    "main_action": "the key that matters most: Print, Next, Yes",
    "pressed": "a key under the finger, the chosen one of several",
    "inactive": "symbols of what is off",
    "hot": "nozzle and bed while they are heated",
    "head_idle": "print head and bed while they are cold",
    "card": "fields, and what the keys lie on"
   },
   "header": "# Colours of the display design \"Unbound\" -- change a value, save: the display takes it within a few seconds.\n# Choose the design on the display: Settings -> Theme -> Unbound.\n# Colours are written like #2450d6. What stands after a ; is a note. Delete a line to get the built-in value back.\n# A mistake, or a text that would be hard to read on its ground, and the display keeps the built-in colours; the\n# console says which line it was. The emergency stop and Stop print are always red.\n",
   "sets": {
    "blue": {
     "design": "unbound",
     "size": "normal",
     "bars": true,
     "colours": {
      "bg": "#0b1638",
      "bb": "#0b1638",
      "cc": "#111f50",
      "cl": "#2b3f86",
      "dd": "#1b2d6c",
      "aa": "#3a5fe6",
      "ah": "#5d7ff2",
      "di": "#3a4e92",
      "tx": "#ffffff",
      "mu": "#9db0e0",
      "ic": "#c6d4ff",
      "on": "#ffffff",
      "re": "#3a54ab",
      "ic2": "#c6d4ff",
      "dm": "#2b3f86",
      "tu": "#c6d4ff",
      "hb": "#c6d4ff",
      "pa": "#7f97dc",
      "hd": "#1d2f6e",
      "so": "#8fa9ee",
      "ho": "#ffb05c",
      "be": "#4a67c6",
      "gr": "#6f8ce0",
      "ed": "#2f4797",
      "ln": "#5b78cf"
     },
     "tiles": {}
    },
    "petrol": {
     "design": "unbound",
     "size": "normal",
     "bars": true,
     "colours": {
      "bg": "#08262b",
      "bb": "#08262b",
      "cc": "#0e363d",
      "cl": "#1f5a64",
      "dd": "#17505a",
      "aa": "#0f8f8c",
      "ah": "#2bb3ad",
      "di": "#3d6b73",
      "tx": "#ffffff",
      "mu": "#9cc6c9",
      "ic": "#bfeceb",
      "on": "#ffffff",
      "re": "#2f7681",
      "ic2": "#bfeceb",
      "dm": "#1f5a64",
      "tu": "#bfeceb",
      "hb": "#bfeceb",
      "pa": "#77a9ae",
      "hd": "#0e3f47",
      "so": "#84c1c4",
      "ho": "#ffb05c",
      "be": "#357f8a",
      "gr": "#5fa8b0",
      "ed": "#1f5a64",
      "ln": "#4d939b"
     },
     "tiles": {}
    },
    "grey": {
     "design": "unbound",
     "size": "normal",
     "bars": true,
     "colours": {
      "bg": "#16181c",
      "bb": "#16181c",
      "cc": "#22252b",
      "cl": "#3b404a",
      "dd": "#343943",
      "aa": "#3a5fe6",
      "ah": "#5d7ff2",
      "di": "#565c68",
      "tx": "#ffffff",
      "mu": "#a9afbb",
      "ic": "#dfe3ea",
      "on": "#ffffff",
      "re": "#5a616e",
      "ic2": "#dfe3ea",
      "dm": "#3b404a",
      "tu": "#dfe3ea",
      "hb": "#dfe3ea",
      "pa": "#99a0ad",
      "hd": "#2a2e36",
      "so": "#aab1bd",
      "ho": "#ffb05c",
      "be": "#5f6674",
      "gr": "#858d9c",
      "ed": "#3b404a",
      "ln": "#79808e"
     },
     "tiles": {}
    }
   }
  },
  "graphite": {
   "title": "Graphite",
   "file": "arcoscreen_graphite.cfg",
   "prefix": "g_",
   "keys": {
    "areas": {
     "background": "bg",
     "bar": "bb",
     "card": "cc",
     "line": "cl",
     "key": "dd",
     "main_action": "aa",
     "pressed": "ah",
     "inactive": "di"
    },
    "text": {
     "normal": "tx",
     "muted": "mu",
     "symbol": "ic",
     "on_main_action": "on"
    },
    "temperatures": {
     "nozzle": "b1",
     "bed": "b2",
     "chamber": "b3"
    }
   },
   "most": 3,
   "sizes": false,
   "bars": false,
   "pairs": [
    [
     "tx",
     "bg",
     4.5
    ],
    [
     "tx",
     "bb",
     4.5
    ],
    [
     "tx",
     "cc",
     4.5
    ],
    [
     "tx",
     "dd",
     4.5
    ],
    [
     "mu",
     "bg",
     3
    ],
    [
     "mu",
     "cc",
     3
    ],
    [
     "on",
     "aa",
     2
    ],
    [
     "on",
     "ah",
     2
    ]
   ],
   "tones": {
    "move": "#22c3e6",
    "fans": "#22c3e6",
    "filament": "#a46cff",
    "calibrate": "#3ddc84",
    "more": "#7c8cff",
    "console": "#3ddc84",
    "maintenance": "#ffc23d",
    "files": "#22c3e6",
    "settings": "#ffc23d",
    "system": "#7c8cff",
    "history": "#ff7a1a",
    "macros": "#a46cff",
    "power": "#ff5a5f",
    "language": "#22c3e6",
    "wifi": "#3ddc84",
    "theme": "#ff5fa2",
    "setup": "#ffc23d",
    "usb_update": "#22c3e6",
    "updates": "#a46cff",
    "privacy": "#3ddc84",
    "reset": "#ff5a5f",
    "bed_mesh": "#3ddc84",
    "input_shaper": "#3ddc84",
    "bed_screws": "#3ddc84",
    "z_tilt": "#3ddc84",
    "pid": "#3ddc84"
   },
   "notes": {
    "background": "behind everything",
    "bar": "top bar and the strip with the side keys",
    "line": "lines around cards and keys",
    "key": "keys without a colour of their own",
    "main_action": "the key that matters most: Print, Next, Yes",
    "pressed": "a key under the finger, the chosen one of several",
    "inactive": "symbols of what is off",
    "hot": "nozzle and bed while they are heated",
    "head_idle": "print head and bed while they are cold"
   },
   "header": "# Colours of the display design \"Graphite\" -- change a value, save: the display takes it within a few seconds.\n# Choose the design on the display: Settings -> Theme -> Graphite.\n# Colours are written like #2450d6. What stands after a ; is a note. Delete a line to get the built-in value back.\n# A mistake, or a text that would be hard to read on its ground, and the display keeps the built-in colours; the\n# console says which line it was. The emergency stop and Stop print are always red.\n",
   "sets": {
    "colourful": {
     "design": "graphite",
     "size": "normal",
     "bars": true,
     "colours": {
      "bg": "#17191d",
      "bb": "#0e0f12",
      "cc": "#23262c",
      "cl": "#3a3e47",
      "dd": "#2c3038",
      "aa": "#ff6a13",
      "ah": "#ff9248",
      "di": "#4a4f59",
      "tx": "#ffffff",
      "mu": "#b4b9c3",
      "ic": "#d0d4dc",
      "on": "#ffffff",
      "b1": "#ff6a3d",
      "b2": "#ffc23d",
      "b3": "#22c3e6"
     },
     "tiles": {}
    },
    "plain": {
     "design": "graphite",
     "size": "normal",
     "bars": true,
     "colours": {
      "bg": "#17191d",
      "bb": "#0e0f12",
      "cc": "#23262c",
      "cl": "#3a3e47",
      "dd": "#2c3038",
      "aa": "#ff6a13",
      "ah": "#ff9248",
      "di": "#4a4f59",
      "tx": "#ffffff",
      "mu": "#b4b9c3",
      "ic": "#d0d4dc",
      "on": "#ffffff",
      "b1": "#ff6a3d",
      "b2": "#ffc23d",
      "b3": "#22c3e6"
     },
     "tiles": {
      "move": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "fans": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "filament": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "calibrate": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "more": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "console": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "maintenance": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "files": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "settings": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "system": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "history": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "macros": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "power": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "language": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "wifi": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "theme": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "setup": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "usb_update": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "updates": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "privacy": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "reset": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "bed_mesh": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "input_shaper": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "bed_screws": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "z_tilt": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ],
      "pid": [
       "#2c3038",
       "#ffffff",
       "#d0d4dc"
      ]
     }
    },
    "blue": {
     "design": "graphite",
     "size": "normal",
     "bars": true,
     "colours": {
      "bg": "#17191d",
      "bb": "#0e0f12",
      "cc": "#23262c",
      "cl": "#3a3e47",
      "dd": "#2c3038",
      "aa": "#2f6bff",
      "ah": "#6a95ff",
      "di": "#4a4f59",
      "tx": "#ffffff",
      "mu": "#b4b9c3",
      "ic": "#d0d4dc",
      "on": "#ffffff",
      "b1": "#ff6a3d",
      "b2": "#ffc23d",
      "b3": "#22c3e6"
     },
     "tiles": {
      "move": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "fans": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "filament": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "calibrate": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "more": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "console": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "maintenance": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "files": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "settings": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "system": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "history": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "macros": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "power": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "language": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "wifi": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "theme": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "setup": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "usb_update": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "updates": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "privacy": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "reset": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "bed_mesh": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "input_shaper": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "bed_screws": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "z_tilt": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ],
      "pid": [
       "#262d3b",
       "#ffffff",
       "#8fb0ff"
      ]
     }
    }
   }
  },
  "flexit": {
   "title": "Flexit",
   "file": "arcoscreen_flexit.cfg",
   "prefix": "",
   "keys": {
    "areas": {
     "left": "c_zl",
     "right": "c_zr",
     "card": "c_fe",
     "tile": "c_ka",
     "main_action": "c_ha",
     "pressed": "c_ge"
    },
    "text": {
     "left": "c_sl",
     "left_muted": "c_sm",
     "right": "c_sr",
     "tile": "c_sk",
     "main_action": "c_sh",
     "pressed": "c_sg"
    },
    "bars": {
     "nozzle": "c_b1",
     "bed": "c_b2",
     "chamber": "c_b3",
     "target_mark": "c_zs"
    },
    "print_page": {
     "button": "c_pb",
     "button_text": "c_pt"
    }
   },
   "most": 2,
   "sizes": true,
   "bars": true,
   "pairs": [
    [
     "c_sl",
     "c_zl",
     4.5
    ],
    [
     "c_sm",
     "c_zl",
     4.5
    ],
    [
     "c_sl",
     "c_fe",
     4.5
    ],
    [
     "c_sm",
     "c_fe",
     4.5
    ],
    [
     "c_sr",
     "c_zr",
     4.5
    ],
    [
     "c_sk",
     "c_ka",
     4.5
    ],
    [
     "c_sh",
     "c_ha",
     4.5
    ],
    [
     "c_sg",
     "c_ge",
     4.5
    ],
    [
     "c_pt",
     "c_pb",
     4.5
    ]
   ],
   "tones": {},
   "notes": {
    "left": "start page, print page, reading pages, the strip with the side keys",
    "right": "behind the keys of all other pages",
    "card": "the fields of the start page and the print page",
    "tile": "keys without a colour of their own",
    "main_action": "the key that matters most: Print, Next, Yes",
    "pressed": "a key under the finger",
    "button": "Tune on the print page and the keys on dark pages"
   },
   "header": "# Colours of the display design \"Flexit\" -- change a value, save: the display takes it within a few seconds.\n# Choose the design on the display: Settings -> Theme -> Flexit.\n# Colours are written like #2450d6. What stands after a ; is a note. Delete a line to get the built-in value back.\n# A mistake, or a text that would be hard to read on its ground, and the display keeps the built-in colours; the\n# console says which line it was. The emergency stop and Stop print are always red.\n",
   "sets": {
    "lime": {
     "design": "flexit",
     "size": "normal",
     "bars": true,
     "colours": {
      "c_zl": "#0c0e0d",
      "c_zr": "#121512",
      "c_fe": "#1b1f1d",
      "c_ka": "#29302c",
      "c_ha": "#b8f04a",
      "c_ge": "#dcf7a8",
      "c_sl": "#ffffff",
      "c_sm": "#9aa69f",
      "c_sr": "#ffffff",
      "c_sk": "#ffffff",
      "c_sh": "#101312",
      "c_sg": "#101312",
      "c_b1": "#c2410c",
      "c_b2": "#8a6400",
      "c_b3": "#0f766e",
      "c_zs": "#ffffff",
      "c_pb": "#29302c",
      "c_pt": "#ffffff"
     },
     "tiles": {}
    },
    "bright": {
     "design": "flexit",
     "size": "normal",
     "bars": true,
     "colours": {
      "c_zl": "#101312",
      "c_zr": "#e9ede6",
      "c_fe": "#232927",
      "c_ka": "#ffffff",
      "c_ha": "#b8f04a",
      "c_ge": "#dcf7a8",
      "c_sl": "#ffffff",
      "c_sm": "#a3b0a8",
      "c_sr": "#101312",
      "c_sk": "#101312",
      "c_sh": "#101312",
      "c_sg": "#101312",
      "c_b1": "#c2410c",
      "c_b2": "#8a6400",
      "c_b3": "#0f766e",
      "c_zs": "#ffffff",
      "c_pb": "#232927",
      "c_pt": "#ffffff"
     },
     "tiles": {}
    },
    "steel": {
     "design": "flexit",
     "size": "normal",
     "bars": true,
     "colours": {
      "c_zl": "#1a222d",
      "c_zr": "#d7dce2",
      "c_fe": "#2a3543",
      "c_ka": "#f7f8fa",
      "c_ha": "#2450d6",
      "c_ge": "#7ea2ff",
      "c_sl": "#ffffff",
      "c_sm": "#a9b6c6",
      "c_sr": "#1a222d",
      "c_sk": "#1a222d",
      "c_sh": "#ffffff",
      "c_sg": "#101820",
      "c_b1": "#b8560f",
      "c_b2": "#85690f",
      "c_b3": "#2c6f6b",
      "c_zs": "#ffffff",
      "c_pb": "#2a3543",
      "c_pt": "#ffffff"
     },
     "tiles": {}
    },
    "plain": {
     "design": "flexit",
     "size": "normal",
     "bars": false,
     "colours": {
      "c_zl": "#1a222d",
      "c_zr": "#d7dce2",
      "c_fe": "#2a3543",
      "c_ka": "#f7f8fa",
      "c_ha": "#2450d6",
      "c_ge": "#7ea2ff",
      "c_sl": "#ffffff",
      "c_sm": "#a9b6c6",
      "c_sr": "#1a222d",
      "c_sk": "#1a222d",
      "c_sh": "#ffffff",
      "c_sg": "#101820",
      "c_b1": "#b8560f",
      "c_b2": "#85690f",
      "c_b3": "#2c6f6b",
      "c_zs": "#ffffff",
      "c_pb": "#2a3543",
      "c_pt": "#ffffff"
     },
     "tiles": {}
    },
    "blue": {
     "design": "flexit",
     "size": "normal",
     "bars": false,
     "colours": {
      "c_zl": "#0a1330",
      "c_zr": "#0a1330",
      "c_fe": "#1f3170",
      "c_ka": "#152250",
      "c_ha": "#2f52d6",
      "c_ge": "#a9c0ff",
      "c_sl": "#ffffff",
      "c_sm": "#93a5d2",
      "c_sr": "#ffffff",
      "c_sk": "#ffffff",
      "c_sh": "#ffffff",
      "c_sg": "#0a1330",
      "c_b1": "#c2410c",
      "c_b2": "#8a6400",
      "c_b3": "#0f766e",
      "c_zs": "#ffffff",
      "c_pb": "#152250",
      "c_pt": "#ffffff"
     },
     "tiles": {}
    },
    "graphite": {
     "design": "flexit",
     "size": "normal",
     "bars": true,
     "colours": {
      "c_zl": "#0e0f12",
      "c_zr": "#17191d",
      "c_fe": "#23262c",
      "c_ka": "#2c3038",
      "c_ha": "#ff7a1a",
      "c_ge": "#d0d4dc",
      "c_sl": "#ffffff",
      "c_sm": "#b4b9c3",
      "c_sr": "#ffffff",
      "c_sk": "#ffffff",
      "c_sh": "#17191d",
      "c_sg": "#0e0f12",
      "c_b1": "#b8450f",
      "c_b2": "#85690f",
      "c_b3": "#1d6f80",
      "c_zs": "#ffffff",
      "c_pb": "#2c3038",
      "c_pt": "#ffffff"
     },
     "tiles": {
      "move": [
       "#1f3f47",
       "#22d3ee"
      ],
      "fans": [
       "#1f3f47",
       "#22d3ee"
      ],
      "filament": [
       "#372c49",
       "#c9a6ff"
      ],
      "calibrate": [
       "#24432f",
       "#3ddc84"
      ],
      "more": [
       "#2e3149",
       "#a3adff"
      ],
      "console": [
       "#24432f",
       "#3ddc84"
      ],
      "maintenance": [
       "#463a1e",
       "#ffc23d"
      ],
      "files": [
       "#4a2f1c",
       "#ff9a52"
      ],
      "settings": [
       "#4a2a3c",
       "#ff8fc0"
      ],
      "system": [
       "#2e3149",
       "#a3adff"
      ],
      "history": [
       "#1f3f47",
       "#22d3ee"
      ],
      "macros": [
       "#372c49",
       "#c9a6ff"
      ],
      "power": [
       "#4a2528",
       "#ff9a9d"
      ],
      "language": [
       "#1f3f47",
       "#22d3ee"
      ],
      "wifi": [
       "#24432f",
       "#3ddc84"
      ],
      "theme": [
       "#4a2a3c",
       "#ff8fc0"
      ],
      "setup": [
       "#463a1e",
       "#ffc23d"
      ],
      "usb_update": [
       "#1f3f47",
       "#22d3ee"
      ],
      "updates": [
       "#372c49",
       "#c9a6ff"
      ],
      "privacy": [
       "#24432f",
       "#3ddc84"
      ],
      "reset": [
       "#4a2528",
       "#ff9a9d"
      ],
      "bed_mesh": [
       "#1f3f47",
       "#22d3ee"
      ],
      "input_shaper": [
       "#372c49",
       "#c9a6ff"
      ],
      "bed_screws": [
       "#463a1e",
       "#ffc23d"
      ],
      "z_tilt": [
       "#24432f",
       "#3ddc84"
      ],
      "pid": [
       "#4a2f1c",
       "#ff9a52"
      ]
     }
    }
   }
  }
 }
};
