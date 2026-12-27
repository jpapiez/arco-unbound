// Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
// Loaded by Mainsail and Fluidd (scripts/setup-theme-painter.sh adds the line to the page they get from nginx). It waits
// for the console line of the macro UNBOUND_THEME_PAINTER on the connection the interface has open anyway, and lays the
// Theme Painter over the interface. It asks nothing of the printer and changes nothing.
(function () {
  'use strict';
  var LINE = /^[/ ]*arcoscreen-theme open(?: (\w+))?\s*$/, PAGE = '/server/theme-painter/', Base = window.WebSocket, box = null;
  if (!Base || window.__themePainterPopup) { return; }
  window.__themePainterPopup = true;
  var UI = /fluidd/i.test(document.title) ? 'fluidd' : 'mainsail';       // before the interface puts the printer's name there

  function close() { if (box) { box.remove(); box = null; } }
  function open(theme) {
    if (box || document.visibilityState === 'hidden') { return; }
    box = document.createElement('div');
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-label', 'Theme Painter');
    box.style.cssText = 'position:fixed;inset:0;z-index:100000;background:rgba(0,0,0,.6);display:flex;align-items:center;justify-content:center';
    var frame = document.createElement('iframe');
    frame.src = PAGE + '?popup=1&ui=' + UI + (theme ? '&theme=' + theme : '');
    frame.title = 'Theme Painter';
    frame.style.cssText = 'border:0;background:#14171c;width:min(1240px,100vw);height:min(800px,100%);box-shadow:0 12px 48px rgba(0,0,0,.5)';
    box.addEventListener('click', function (e) { if (e.target === box) { frame.contentWindow.postMessage('theme-painter-ask-close', location.origin); } });
    box.appendChild(frame);
    document.body.appendChild(box);
    frame.focus();
  }

  window.addEventListener('message', function (e) {
    if (e.origin === location.origin && e.data === 'theme-painter-close') { close(); }
  });
  function heard(e) {
    if (typeof e.data !== 'string' || e.data.length > 4000 || e.data.indexOf('arcoscreen-theme open') < 0) { return; }
    try {
      var m = JSON.parse(e.data), hit = m.method === 'notify_gcode_response' && LINE.exec(String(m.params[0]));
      if (hit) { open(hit[1]); }
    } catch (err) { /* not for us */ }
  }
  window.WebSocket = class extends Base {
    constructor(...args) {
      super(...args);
      this.addEventListener('message', heard);
    }
  };
})();
