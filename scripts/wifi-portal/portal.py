#!/usr/bin/env python3
# portal.py — Arco Unbound WiFi captive portal (the phone route; the display has its own Wi-Fi page).
# Serves a small responsive page (logo + network list + password + country) on the setup AP.
# On submit: writes wpa_supplicant-wlan0.conf and reboots so the printer joins the WiFi.
#
# Run as root (it writes the wpa config + reboots). Started by wifi-portal.sh. Stdlib only.
#
# Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
import json, os, sys, subprocess, threading, time, html, hashlib, glob, tempfile, socket
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

# The network names come from `wpa_cli scan_results` / `iw scan`, which print them escaped (Caf\xc3\xa9, Home\"Net).
# arcoscreen/ssidtext.py turns that back into the real bytes -- the same module the display uses (2026-12-14, audit 5
# W5-1): the escaped text went into the Wi-Fi file as the name, the printer never joined, and the portal came back
# after every restart. Found through the kit folder this file sits in (scripts/wifi-portal/ -> the kit), not through
# the current directory, so it works however the portal is started.
_KIT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
# This runs as root; a cache file written into the display's folder would belong to root, and the display (its own
# user) could then never write its cache there again.
sys.dont_write_bytecode = True


def _load_ssidtext():
    """ssidtext.py loaded by its path, as this one file (2026-12-14, audit 5 S5-5). This runs as root, and the kit
    folder belongs to the printer's user: putting the kit on sys.path ran arcoscreen/__init__.py as well, and any
    file of a standard module's name dropped into the kit folder (traceback.py, imported only when a save fails)
    would have been run as root in place of the real one. wifi-portal.sh starts this with python3 -I, so the folder
    of this script is not on sys.path either."""
    spec = importlib.util.spec_from_file_location('arco_portal_ssidtext',
                                                  os.path.join(_KIT, 'arcoscreen', 'ssidtext.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ssidtext = _load_ssidtext()

PORT = 80
# The pre-scan list, written by wifi-portal.sh into the private directory it makes for its run and names in
# ARCO_PORTAL_RUN_DIR (2026-12-14). It used to be a fixed name in /tmp, where any user could have put a list of
# their own first. Started by hand without that variable, the portal looks in /run/arco-portal, which only
# root can create; no list there means no names to pick from, and a network can still be typed in.
RUN_DIR = os.environ.get("ARCO_PORTAL_RUN_DIR") or "/run/arco-portal"
NETWORKS_FILE = os.path.join(RUN_DIR, "arco-wifi-networks.json")
WPA_CONF = "/etc/wpa_supplicant/wpa_supplicant-wlan0.conf"
# Records that a network was chosen HERE, so a stale WiFi file left on the USB stick cannot overwrite it
# on the next boot (see apply-selfflash-seed.sh).
PORTAL_MARK = os.environ.get("ARCO_PORTAL_MARK", "/var/lib/arco-unbound/portal-configured")
# Same list apply-selfflash-seed.sh consults: WiFi files from the stick that must not be applied again.
SEED_STAMP  = os.environ.get("ARCO_SEED_STAMP", "/var/lib/arco-unbound/seed-applied")
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "assets", "logo.png")

PAGE = """<!DOCTYPE html><html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>Arco Unbound — WiFi Setup</title>
<style>
  :root{ --blue:#2747e0; --blue2:#1b34b8; --ink:#0d1330; --bg:#eef1fb; --card:#fff; }
  *{box-sizing:border-box;margin:0;padding:0;font-family:'Segoe UI',system-ui,Arial,sans-serif}
  body{background:linear-gradient(160deg,#dfe6fb,#eef1fb 60%);color:var(--ink);min-height:100vh;
       display:flex;align-items:center;justify-content:center;padding:18px}
  .card{background:var(--card);width:100%;max-width:430px;border-radius:20px;
        box-shadow:0 18px 50px rgba(27,52,184,.18);overflow:hidden}
  .head{background:#fff;padding:18px 20px 6px;text-align:center}
  .head img{max-width:100%;height:auto}
  .body{padding:8px 22px 24px}
  h1{font-size:17px;text-align:center;color:var(--blue2);margin:4px 0 2px;letter-spacing:.2px}
  p.sub{text-align:center;color:#6b7390;font-size:12.5px;margin-bottom:16px}
  label{display:block;font-size:12px;font-weight:700;color:#444c6e;margin:14px 0 5px;text-transform:uppercase;letter-spacing:.4px}
  select,input{width:100%;padding:13px 14px;border:2px solid #d7ddf5;border-radius:12px;font-size:15px;background:#f7f9ff;color:var(--ink)}
  select:focus,input:focus{outline:none;border-color:var(--blue)}
  .row{display:flex;gap:8px;align-items:center}
  .pw-toggle{font-size:12px;color:var(--blue);background:none;border:none;cursor:pointer;white-space:nowrap;padding:6px}
  button.go{width:100%;margin-top:20px;padding:14px;border:none;border-radius:12px;background:var(--blue);
            color:#fff;font-size:16px;font-weight:800;letter-spacing:.4px;cursor:pointer;
            box-shadow:0 8px 18px rgba(39,71,224,.35);transition:transform .05s,background .2s}
  button.go:hover{background:var(--blue2)} button.go:active{transform:translateY(1px)}
  button.go:disabled{background:#9aa6e0;box-shadow:none;cursor:default}
  .refresh{display:block;margin:10px auto 0;font-size:12px;color:var(--blue);background:none;border:none;cursor:pointer}
  .msg{margin-top:14px;padding:12px 14px;border-radius:12px;font-size:13.5px;display:none}
  .msg.ok{display:block;background:#e7f7ec;color:#1c7a3f;border:1px solid #b6e6c6}
  .msg.err{display:block;background:#fdecec;color:#b3261e;border:1px solid #f3c2c0}
  .foot{text-align:center;color:#9aa1bd;font-size:11px;padding:0 0 18px}
</style></head><body>
  <div class="card">
    <div class="head"><img src="/logo.png" alt="Arco Unbound — Bookworm Edition"></div>
    <div class="body">
      <h1>WiFi Setup</h1>
      <p class="sub">Choose your network and connect — the printer restarts and joins it.</p>
      <form id="f">
        <label for="ssid">Network</label>
        <select id="ssid" name="ssid" onchange="toggleManual()"></select>
        <input id="ssidm" type="text" placeholder="Network name (SSID)" autocomplete="off" style="display:none;margin-top:8px">
        <button type="button" class="refresh" onclick="loadNets()">&#x21bb; rescan networks</button>
        <label for="psk">Password</label>
        <div class="row">
          <input id="psk" name="psk" type="password" autocomplete="off" placeholder="WiFi password">
          <button type="button" class="pw-toggle" onclick="tog()">show</button>
        </div>
        <label for="cc">Country (WiFi region)</label>
        <select id="cc" name="cc" onchange="toggleCC()">
          <option value="" disabled selected>Select your country…</option>
          <option value="AR">Argentina (AR)</option>
          <option value="AU">Australia (AU)</option>
          <option value="AT">Austria (AT)</option>
          <option value="BE">Belgium (BE)</option>
          <option value="BR">Brazil (BR)</option>
          <option value="CA">Canada (CA)</option>
          <option value="CL">Chile (CL)</option>
          <option value="CN">China (CN)</option>
          <option value="CZ">Czechia (CZ)</option>
          <option value="DK">Denmark (DK)</option>
          <option value="FI">Finland (FI)</option>
          <option value="FR">France (FR)</option>
          <option value="DE">Germany (DE)</option>
          <option value="GR">Greece (GR)</option>
          <option value="HK">Hong Kong (HK)</option>
          <option value="HU">Hungary (HU)</option>
          <option value="IN">India (IN)</option>
          <option value="ID">Indonesia (ID)</option>
          <option value="IE">Ireland (IE)</option>
          <option value="IL">Israel (IL)</option>
          <option value="IT">Italy (IT)</option>
          <option value="JP">Japan (JP)</option>
          <option value="MY">Malaysia (MY)</option>
          <option value="MX">Mexico (MX)</option>
          <option value="NL">Netherlands (NL)</option>
          <option value="NZ">New Zealand (NZ)</option>
          <option value="NO">Norway (NO)</option>
          <option value="PH">Philippines (PH)</option>
          <option value="PL">Poland (PL)</option>
          <option value="PT">Portugal (PT)</option>
          <option value="RO">Romania (RO)</option>
          <option value="SA">Saudi Arabia (SA)</option>
          <option value="SG">Singapore (SG)</option>
          <option value="ZA">South Africa (ZA)</option>
          <option value="KR">South Korea (KR)</option>
          <option value="ES">Spain (ES)</option>
          <option value="SE">Sweden (SE)</option>
          <option value="CH">Switzerland (CH)</option>
          <option value="TW">Taiwan (TW)</option>
          <option value="TH">Thailand (TH)</option>
          <option value="TR">Turkey (TR)</option>
          <option value="UA">Ukraine (UA)</option>
          <option value="AE">United Arab Emirates (AE)</option>
          <option value="GB">United Kingdom (GB)</option>
          <option value="US">United States (US)</option>
          <option value="__manual__">Other… (enter code)</option>
        </select>
        <input id="ccm" type="text" maxlength="2" placeholder="2-letter WiFi code (e.g. AU)" autocomplete="off"
               style="display:none;margin-top:8px;text-transform:uppercase">
        <button type="submit" class="go" id="go">Connect</button>
      </form>
      <div class="msg" id="msg"></div>
    </div>
    <div class="foot">Arco Unbound &middot; Bookworm Edition</div>
  </div>
<script>
async function loadNets(){
  const sel=document.getElementById('ssid'); sel.innerHTML='<option>scanning…</option>';
  let n=[];
  try{const r=await fetch('/networks');n=await r.json();}catch(e){n=[];}
  sel.innerHTML='';
  n.forEach(s=>{if(!s||!s.hex)return;const o=document.createElement('option');o.value=s.hex;o.textContent=s.name;sel.appendChild(o);});
  const om=document.createElement('option');om.value='__manual__';
  om.textContent=n.length?'✏️ Other / hidden network…':'✏️ Enter network name manually…';
  sel.appendChild(om);
  if(!n.length) sel.value='__manual__';
  toggleManual();
}
function toggleManual(){
  const man=document.getElementById('ssid').value==='__manual__';
  const m=document.getElementById('ssidm'); m.style.display=man?'block':'none'; if(man) m.focus();
}
function toggleCC(){
  const man=document.getElementById('cc').value==='__manual__';
  const m=document.getElementById('ccm'); m.style.display=man?'block':'none'; if(man) m.focus();
}
function tog(){const p=document.getElementById('psk');p.type=p.type==='password'?'text':'password';}
document.getElementById('f').addEventListener('submit',async e=>{
  e.preventDefault();const go=document.getElementById('go');const m=document.getElementById('msg');
  const sel=document.getElementById('ssid');let ssid=sel.value;const psk=document.getElementById('psk').value;
  let field='ssid_hex',name=sel.selectedIndex>=0?sel.options[sel.selectedIndex].textContent:'';
  if(ssid==='__manual__'){ssid=document.getElementById('ssidm').value.trim();field='ssid';name=ssid;}
  if(!ssid||(field==='ssid_hex'&&!/^([0-9a-f]{2})+$/.test(ssid))){m.className='msg err';m.textContent='Please pick or type a network name.';return;}
  let cc=document.getElementById('cc').value;
  if(cc==='__manual__'){cc=document.getElementById('ccm').value.trim().toUpperCase();}
  if(!/^[A-Z]{2}$/.test(cc)){m.className='msg err';m.textContent='Please select your country (or pick "Other" and enter your 2-letter WiFi code) — a wrong region stops the printer joining your network.';return;}
  go.disabled=true;go.textContent='Connecting…';
  try{const r=await fetch('/connect',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
      body:field+'='+encodeURIComponent(ssid)+'&psk='+encodeURIComponent(psk)+'&cc='+encodeURIComponent(cc)});
    if(r.ok){m.className='msg ok';m.textContent='Saved! The printer restarts and joins "'+name+'". '+
      'Then connect this phone back to that network and open http://unbound.local — '+
      'Mainsail is there. You can close this page.';}
    else{const why=await r.text();m.className='msg err';
         m.textContent=why&&why.length>3?why:'Could not save — try again.';
         go.disabled=false;go.textContent='Connect';}
  }catch(e){m.className='msg ok';m.textContent='Rebooting… you can close this page.';}
});
loadNets();
</script></body></html>"""

def read_networks():
    try:
        with open(NETWORKS_FILE) as f:
            return json.load(f)
    except Exception:
        return []


def raw_ssid(ssid):
    """the name as bytes: a name picked from the list already is (decoded from the scan), a typed one is text"""
    return bytes(ssid) if isinstance(ssid, (bytes, bytearray)) else str(ssid).encode('utf-8')


def page_networks(entries):
    """The list for the page: [{'name': what is shown, 'hex': the real bytes}], each network once. The page sends
    the hex of the one picked back (ssid_hex), so no name passes through the browser as text and back. Entries in
    the old form (plain strings, as wpa_cli printed them) are decoded the same way; the all-zero name a hidden
    network shows in a scan and anything not usable as a name are left out (2026-12-14)."""
    out, seen = [], set()
    for e in entries if isinstance(entries, list) else []:
        try:
            raw = bytes.fromhex(e.get('hex', '')) if isinstance(e, dict) else \
                ssidtext.decode_scan(e) if isinstance(e, str) else b''
        except (ValueError, TypeError, AttributeError):
            continue
        if not ssidtext.usable(raw) or raw in seen:
            continue
        seen.add(raw)
        out.append({'name': ssidtext.label(raw), 'hex': raw.hex()})
    return out


def networks_json(data):
    """wifi-portal.sh's pre-scan, one name per line as wpa_cli / iw print them -> the JSON list for the page.
    Bytes in, so nothing is lost on the way; only the line break is taken off (a space at the end belongs to the
    name: wpa_cli prints it as it is)."""
    lines = [l[:-1] if l.endswith(b'\r') else l for l in data.split(b'\n')]
    return json.dumps(page_networks([l.decode('utf-8', 'surrogateescape') for l in lines if l]))


def needs_hex(value):
    """True when wpa_supplicant's quoted form cannot carry the value: a double quote or a backslash (it reads
    no escapes there, the value runs to the last quote on the line) or a control character.

    Everything else is written quoted, exactly as before -- the form every existing installation runs with.
    Hex is the exception for the values the quoted form got wrong."""
    return any(c in SPECIAL or ord(c) < 32 or ord(c) == 127 for c in value)


def is_raw_key(psk):
    """a passphrase that already is 64 hex digits: a finished key, valid only without quotes"""
    return len(psk) == 64 and all(c in '0123456789abcdefABCDEF' for c in psk)


def wpa_ssid(ssid):
    """The SSID in wpa_supplicant's unquoted hex form -- used only where the quoted form cannot work
    (needs_hex): wpa_supplicant reads no escapes inside ssid="..." or psk="...", the value runs to the last
    double quote on the line. The escaping this portal used to do put its backslashes INTO the name and the
    key, and a password with a quote or a backslash never connected. Hex has nothing to quote."""
    return raw_ssid(ssid).hex()


def wpa_psk(ssid, psk):
    """The 256-bit key as 64 hex digits: PBKDF2-HMAC-SHA1 over passphrase and SSID, 4096 rounds, 32 bytes --
    exactly what wpa_supplicant computes from psk="...". A passphrase that already IS 64 hex digits is a
    finished key and is written as it is (in lower case)."""
    if len(psk) == 64 and all(c in '0123456789abcdefABCDEF' for c in psk):
        return psk.lower()
    return hashlib.pbkdf2_hmac('sha1', psk.encode('utf-8'), raw_ssid(ssid), 4096, 32).hex()


def ssid_label(ssid):
    """A comment line naming the network for whoever reads the file; wpa_supplicant ignores it. Readers
    that look for ssid="..." (the installer's Wi-Fi carry-over, for one) still see a network in the block.
    Left out when the name holds control characters, which a comment line cannot carry safely, and when it is no
    valid UTF-8 (2026-12-14: a name picked from the list arrives as its bytes)."""
    text = ssidtext.text_of(raw_ssid(ssid))
    return '    # ssid="%s" (the network name; the line below is the same name in hex)\n' % text \
        if text is not None and text.isprintable() else ''


SPECIAL = chr(34) + chr(92)          # the double quote and the backslash


def valid_ssid(ssid):
    """wpa_supplicant allows at most 32 BYTES; more is a parse error, i.e. the whole file is refused."""
    return 0 < len(raw_ssid(ssid)) <= 32


def valid_psk(psk):
    """wpa_supplicant validates the WHOLE config file: one bad passphrase and it exits 255, systemd's
    start limit keeps it down for the rest of the boot, and the printer has no WiFi at all — not even
    the network it had before. Seen on hardware with a 5-character password. So refuse it here and say
    why, instead of writing a file that takes the radio down."""
    if psk == '':
        return True                                   # open network -> key_mgmt=NONE
    if len(psk) == 64 and all(c in '0123456789abcdefABCDEF' for c in psk):
        return True                                   # raw PSK
    # BYTES, not characters: wpa_supplicant counts bytes, so a 63-character passphrase with umlauts is
    # over the limit and would be rejected despite passing a naive length check.
    return 8 <= len(psk.encode('utf-8')) <= 63


def retire_stick_wifi():
    """Mark the WiFi files currently on the USB stick as spent, by CONTENT.

    The stick can still hold WiFi from before this moment — the flasher captures one when the flash is
    armed, and the user may have left a wifi-seed.txt — and first boot would otherwise apply those over
    what was just typed here, one per boot, bringing this portal back each time. That is exactly what
    happened on hardware: the portal appeared once per stale file.

    Recording DIGESTS, not a timestamp, is deliberate. The first version compared modification times and
    it never worked: the stick is FAT, Windows writes FAT timestamps in local time and Linux reads them
    as UTC, so a file the user made on their PC looks hours into the future. A seed the user adds AFTER
    this has different contents, so it is not on the list and still applies — the rescue path lives.
    """
    stamped = 0
    # Same candidates apply-selfflash-seed.sh scans, and overridable the same way, so the two cannot
    # disagree about where the stick is — if they did, this would retire nothing and the stale file
    # would win on the next boot, which is the bug this function exists to prevent.
    dirs = os.environ.get('ARCO_USB_DIRS')
    dirs = dirs.split() if dirs else glob.glob('/media/*') + glob.glob('/mnt/*') + \
        glob.glob('/run/media/*/*') + ['/home/mks/printer_data/gcodes/USB']
    for d in dirs:
        for pat in ('wifi-seed.txt', '.arco-wifi.conf'):
            p = os.path.join(d, pat)
            try:
                if not os.path.isfile(p):
                    continue
                with open(p, 'rb') as f:
                    dg = hashlib.sha256(f.read()).hexdigest()
                os.makedirs(os.path.dirname(SEED_STAMP), exist_ok=True)
                with open(SEED_STAMP, 'a') as f:
                    f.write(dg + '\n')
                stamped += 1
                print('[portal] retired %s (already superseded by what you just entered)' % p, flush=True)
            except Exception as e:
                print('[portal] WARNING could not retire %s (%s) — it could overwrite this network on the '
                      'next boot' % (p, e), flush=True)
    try:
        os.makedirs(os.path.dirname(PORTAL_MARK), exist_ok=True)
        with open(PORTAL_MARK, 'w') as f:
            f.write('network set via the setup portal at %s (%d stick file(s) retired)\n'
                    % (time.strftime('%Y-%m-%dT%H:%M:%S%z'), stamped))
    except Exception:
        pass


def write_wpa(ssid, psk, cc='00'):
    cc = (cc or '').strip().upper()
    if len(cc) != 2 or not cc.isalpha():
        cc = '00'   # world roaming — permissive fallback if the country field was blank/invalid
    body = 'ctrl_interface=/run/wpa_supplicant\nupdate_config=1\ncountry=%s\n\nnetwork={\n' % cc
    # ssid may be bytes (picked from the list) or text (typed). Quoted only when ssidtext.quotable() says the name
    # is text the quoted form carries as it is; a name that is no valid UTF-8 or holds a control character, a quote
    # or a backslash goes in as hex (2026-12-14).
    raw = raw_ssid(ssid)
    if not ssidtext.quotable(raw) or needs_hex(psk or ''):
        body += ssid_label(raw)
        body += '    ssid=%s\n' % wpa_ssid(raw)
        if psk:
            body += '    psk=%s\n' % wpa_psk(raw, psk)
    else:
        body += '    ssid=%s\n' % ssidtext.conf_value(raw)
        if psk and is_raw_key(psk):
            body += '    psk=%s\n' % psk.lower()        # a finished 64-digit key is never quoted
        elif psk:
            body += '    psk="%s"\n' % psk
    if not psk:
        body += '    key_mgmt=NONE\n'
    # "Other / hidden network" takes a name that is not broadcast, and without scan_ssid=1 wpa_supplicant never
    # finds such a network: the first start saw no SSID and came back to this portal, every time (2026-12-14).
    # A visible network joins with it as well, so every network written here gets it.
    body += '    scan_ssid=1\n'
    body += '}\n'
    replace_file(WPA_CONF, body.encode('utf-8'))        # the label comment may hold any name
    retire_stick_wifi()


def replace_file(path, data):
    """Put `data` in place of `path` the way apply-selfflash-seed.sh's take_over_wpa does (2026-12-14, audit 5 W5-9):
    a new file beside the old one, created 0600 (mkstemp: O_CREAT|O_EXCL, never through a link), written, synced,
    read back, renamed over the old one, and the directory synced. The portal used to open the file with 'w': cut to
    nothing, written, no sync, 0644 until the chmod after it. A power cut in the two seconds before the restart
    ("the printer restarts", so the plug is pulled) left an empty or half file, and a half file can keep
    wpa_supplicant from starting at all. Any failure raises (the page says why) and leaves the old file as it was."""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix='.wpa-portal.', dir=d)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        with open(tmp, 'rb') as f:
            if f.read() != data:
                raise OSError('the new Wi-Fi file reads back different from what was written')
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    try:
        dfd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass                                            # a directory that cannot be synced (not on every system)

def reboot_later():
    time.sleep(2)
    subprocess.call(['systemctl', 'stop', 'arco-wifi-portal-ap.service'])  # tear down AP (best effort)
    subprocess.call(['reboot'])

# The access point is open, so anything in radio range can talk to this server (2026-12-14, audit 5 W5-5). A POST
# with Content-Length -1 made rfile.read(-1) read until the connection closed, a huge length read that much into
# memory, and a connection that sent nothing was held for ever: the memory ran full, the portal died, and after its
# third death wifi-portal.sh gave up until the next power-on. The form is a few hundred bytes; MAX_BODY is ample.
MAX_BODY = 4096
CLIENT_TIMEOUT = 15             # s a connection may stay silent before it is closed
MAX_CLIENTS = 16                # connections served at the same time; more are closed at once
# s a connection may last in all (2026-12-14). CLIENT_TIMEOUT counts per read only: a client that sends one byte
# every few seconds kept its connection, and sixteen of them held every slot, so no phone got the page. The page,
# the list, the logo and the form each take a fraction of a second; a connection still open after this is cut.
CONN_DEADLINE = 30


class H(BaseHTTPRequestHandler):
    timeout = CLIENT_TIMEOUT

    def _send(self, code, body, ctype='text/html; charset=utf-8'):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code); self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
    def do_GET(self):
        p = self.path.split('?')[0]
        if p == '/' or p == '/index.html':
            self._send(200, PAGE)
        elif p == '/logo.png':
            try:
                with open(LOGO, 'rb') as f: self._send(200, f.read(), 'image/png')
            except Exception: self._send(404, b'')
        elif p == '/networks':
            self._send(200, json.dumps(page_networks(read_networks())), 'application/json')
        else:
            # captive-portal detection -> redirect to the portal
            self.send_response(302); self.send_header('Location', 'http://192.168.4.1/'); self.end_headers()
    def do_POST(self):
        if self.path.split('?')[0] != '/connect':
            self._send(404, b''); return
        try:
            n = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError):
            n = -1
        if not 0 < n <= MAX_BODY:
            print('[portal] REJECTED: a request body of %d bytes' % n, flush=True)
            self.close_connection = True
            self._send(413, 'The request is too large.'); return
        body = self.rfile.read(n)
        if len(body) != n:
            # the connection ended before the whole form came (closed, or cut at CONN_DEADLINE): never a half
            # password into the Wi-Fi file
            print('[portal] REJECTED: %d of %d bytes of the form arrived' % (len(body), n), flush=True)
            self.close_connection = True
            return
        d = parse_qs(body.decode('utf-8', 'replace'))
        ssid = (d.get('ssid', ['']) [0]).strip(); psk = (d.get('psk', ['']) [0])
        cc = (d.get('cc', ['']) [0]).strip()
        # A network picked from the list comes back as the hex of its real bytes (page_networks), a typed one as
        # text (2026-12-14). The hex wins when both are there.
        picked = (d.get('ssid_hex', ['']) [0]).strip()
        if picked:
            try:
                ssid = bytes.fromhex(picked)
            except ValueError:
                print('[portal] REJECTED: ssid_hex is not hex', flush=True)
                self._send(400, 'Please pick the network again.'); return
        # Say WHY on the server side as well. A rejection used to be visible only to the phone, as
        # "Could not save — try again" — which tells whoever is holding it nothing, and tells the log
        # nothing at all. Reported on hardware: the first submit fails and an identical retry works.
        if not ssid:
            print('[portal] REJECTED: no ssid in the submission', flush=True)
            self._send(400, 'no ssid'); return
        if not valid_ssid(ssid):
            print('[portal] REJECTED: SSID is %d bytes' % len(raw_ssid(ssid)), flush=True)
            self._send(400, 'A network name can be at most 32 bytes (letters outside A-Z count as 2 to 4).')
            return
        if not valid_psk(psk):
            print('[portal] REJECTED: passphrase is %d characters' % len(psk), flush=True)
            self._send(400, 'A WiFi password must be 8 to 63 characters (yours is %d). '
                            'Leave it empty only for an open network.' % len(psk)); return
        try:
            write_wpa(ssid, psk, cc)
            print('[portal] accepted ssid=%r cc=%r psk=%s — rebooting shortly'
                  % (ssidtext.label(raw_ssid(ssid)), cc,'set' if psk else 'EMPTY (open network)'), flush=True)
            self._send(200, 'ok')
            threading.Thread(target=reboot_later, daemon=True).start()
        except Exception as e:
            import traceback
            print('[portal] FAILED to save: %r' % (e,), flush=True)
            traceback.print_exc()
            self._send(500, str(e))

class PortalServer(ThreadingHTTPServer):
    """ThreadingHTTPServer with at most MAX_CLIENTS connections at a time (2026-12-14, audit 5 W5-5): one thread per
    connection, and an open access point lets anyone open as many as they like. One over the limit is closed at
    once instead of getting a thread; the page of a phone that tries again gets a free one within CONN_DEADLINE at
    the latest, however slowly the connections that hold them send."""
    daemon_threads = True

    def __init__(self, *a, **k):
        self._slots = threading.BoundedSemaphore(MAX_CLIENTS)
        ThreadingHTTPServer.__init__(self, *a, **k)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            ThreadingHTTPServer.process_request(self, request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        # The overall deadline: the socket is shut down from a timer, which wakes the read the handler waits in.
        cut = threading.Timer(CONN_DEADLINE, self._cut, (request,))
        cut.daemon = True
        cut.start()
        try:
            ThreadingHTTPServer.process_request_thread(self, request, client_address)
        finally:
            cut.cancel()
            self._slots.release()

    def handle_error(self, request, client_address):
        # A connection cut at the deadline, or dropped by the phone, ends in a broken pipe or a reset: no traceback
        # into the portal's log (on the stick) for that. Anything else is printed as before.
        if isinstance(sys.exc_info()[1], OSError):
            return
        ThreadingHTTPServer.handle_error(self, request, client_address)

    @staticmethod
    def _cut(request):
        try:
            request.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass                                        # already closed: the connection ended in time


def bind_server():
    """Bind :80, and be loud instead of dying quietly if it is taken.

    Port 80 is not automatically ours. This project's own setup-nginx-ports.sh puts Mainsail on :80
    (the factory Arco URL every owner has bookmarked), so on a real printer nginx already holds it. An
    unguarded bind then raises EADDRINUSE, this process dies in its first millisecond, wifi-portal.sh
    returns, and because that script runs under a Type=oneshot unit, systemd tears down the cgroup and
    reaps hostapd with it. Observed on hardware: the access point vanished the instant it had come up.
    wifi-portal.sh frees the port before starting us; this is the second line of defence.
    """
    for attempt in (1, 2, 3):
        try:
            return PortalServer(('0.0.0.0', PORT), H)
        except OSError as e:
            print('[portal] cannot bind :%d (%s)' % (PORT, e), flush=True)
            if attempt == 1:
                # Mainsail is unreachable during setup anyway (no network yet), and a successful
                # submit reboots the printer, which brings nginx back.
                print('[portal] stopping nginx to free the port', flush=True)
                try:
                    subprocess.call(['systemctl', 'stop', 'nginx'])
                except Exception as ee:      # no systemd (or no systemctl) must not abort the retry
                    print('[portal] could not run systemctl: %s' % ee, flush=True)
            time.sleep(2)
    return None


if __name__ == '__main__':
    if sys.argv[1:] == ['--networks-json']:
        # wifi-portal.sh's pre-scan on stdin -> the page's list on stdout (2026-12-14); no server in this mode
        sys.stdout.write(networks_json(sys.stdin.buffer.read()) + '\n')
        raise SystemExit(0)
    srv = bind_server()
    if srv is None:
        print('[portal] giving up: port %d stays occupied. To see who holds it: ss -lptn "sport = :%d"'
              % (PORT, PORT), flush=True)
        raise SystemExit(3)
    print('[portal] listening on :%d' % PORT, flush=True)
    srv.serve_forever()
