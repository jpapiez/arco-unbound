// Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
// The colour files of the display's designs in the browser: the same reading, checking and writing as
// arcoscreen/lookfile.py (tests/test_theme_painter.py compares both). No page elements in here.
(function (root) {
  'use strict';
  var D = root.ARCO_LOOK, RE = /^#[0-9a-f]{6}$/i;

  function copy(o) { return JSON.parse(JSON.stringify(o)); }
  function of(look) { return D.designs[look.design]; }
  function standard(design) { var s = D.designs[design].sets; return copy(s[Object.keys(s)[0]]); }

  function parts(c) { return [1, 3, 5].map(function (k) { return parseInt(c.substr(k, 2), 16); }); }
  function luminance(c) {
    var p = parts(c).map(function (v) {
      var x = v / 255;
      return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2];
  }
  function contrast(a, b) {
    var x = luminance(a), y = luminance(b);
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  }
  // white or nearly black, whichever is easier to read on this ground
  function readable(ground) { return contrast('#ffffff', ground) >= contrast('#101820', ground) ? '#ffffff' : '#101820'; }
  function even(x) {                                       // a half goes to the even number, as in Python
    var n = Math.floor(x);
    return x - n === 0.5 ? n + n % 2 : Math.round(x);
  }
  function mix(a, b, share) {
    var p = parts(a), q = parts(b);
    return '#' + p.map(function (v, i) { return (256 + even(v * share + q[i] * (1 - share))).toString(16).slice(1); }).join('');
  }

  // the colours of a menu key: ground, text and (Unbound, Graphite) symbol
  function tile(look, name) {
    var c = look.colours, tone = of(look).tones[name];
    if (look.tiles[name]) { return look.tiles[name]; }
    if (look.design === 'flexit') { return name === 'print' ? [c.c_ha, c.c_sh] : [c.c_ka, c.c_sk]; }
    if (name === 'print') { return [c.aa, c.on, c.on]; }
    return tone ? [mix(tone, c.cc, 0.14), c.tx, tone] : [look.design === 'unbound' ? c.cc : c.dd, c.tx, c.ic];
  }

  // {variable of the display: colour}, what the display is told
  function values(look) {
    var c = copy(look.colours), out = {}, pre = of(look).prefix;
    function two(i) { return (i < 10 ? '0' : '') + i; }
    if (look.design === 'flexit') {
      c.c_pr = look.bars ? c.c_zl : c.c_fe;
      if (!look.bars) { ['c_fe', 'c_b1', 'c_b2', 'c_b3', 'c_zs'].forEach(function (k) { c[k] = c.c_zl; }); }
      c.c_wb = c.c_fe;                                     // the wall on the print page
      for (var n = 11; n > 1; n--) {
        var wall = mix(c.c_ha, c.c_fe, n / 20);
        if (contrast(c.c_sl, wall) >= D.figures) { c.c_wb = wall; break; }
      }
      D.tiles.forEach(function (name, i) { var t = tile(look, name); c['c_g' + two(i)] = t[0]; c['c_s' + two(i)] = t[1]; });
      return c;
    }
    D.tiles.forEach(function (name, i) {
      var t = tile(look, name);
      c['g' + two(i)] = t[0]; c['s' + two(i)] = t[1]; c['i' + two(i)] = t[2]; c['l' + two(i)] = mix(t[2], c.cc, 0.45);
    });
    ['b1', 'b2', 'b3', 'aa'].forEach(function (k) { var v = c[k] || c.aa; c['g' + k] = mix(v, c.cc, 0.14); c['l' + k] = mix(v, c.cc, 0.45); });
    if (c.be) {
      [['be', 'cc'], ['gr', 'be'], ['ed', 'cc'], ['ed', 'be'], ['ho', 'cc'], ['ho', 'be']].forEach(function (p, k) {
        c['m' + k] = mix(c[p[0]], c[p[1]], 0.375); c['m' + (k + 6)] = mix(c[p[0]], c[p[1]], 0.625);
      });
    }
    Object.keys(c).forEach(function (k) { out[pre + k] = c[k]; });
    return out;
  }

  // -> [{text, ground, value, least, tile}] for every text that is too hard to read
  function problems(look) {
    var out = [], c = look.colours;
    of(look).pairs.concat(of(look).bars && look.bars ? D.bar_pairs : []).forEach(function (p) {
      var q = contrast(c[p[0]], c[p[1]]), least = p[2] || D.least;
      if (q < least) { out.push({text: p[0], ground: p[1], value: q, least: least}); }
    });
    Object.keys(look.tiles).forEach(function (name) {
      if (name === 'print' && look.design !== 'flexit') { return; }
      var q = contrast(look.tiles[name][1], look.tiles[name][0]);
      if (q < D.least) { out.push({tile: name, value: q, least: D.least}); }
    });
    return out;
  }

  // -> {look, bad: [lines]}; an entry with a mistake keeps the built-in value here, so the rest is not lost
  function parse(text, design) {
    var look = standard(design), d = D.designs[design], bad = [], section = '', tiles = {};
    text.replace(/^\ufeff/, '').split(/\r?\n/).forEach(function (raw) {
      var line = raw.replace(/(^|\s);.*$/, '').trim(), m;
      if (!line || line[0] === '#') { return; }
      if ((m = /^\[(.+)\]$/.exec(line))) { section = m[1]; return; }
      m = /^([^=:]+?)\s*[=:]\s*(.*)$/.exec(line);
      var key = m && m[1].toLowerCase(), value = m && m[2].trim(), id = section + '.' + key;
      if (!m) {
        bad.push(line);
      } else if (d.sizes && id === 'look.button_text' && D.sizes.indexOf(value.toLowerCase()) >= 0) {
        look.size = value.toLowerCase();
      } else if (d.bars && id === 'bars.show' && /^(yes|no)$/i.test(value)) {
        look.bars = value.toLowerCase() === 'yes';
      } else if (section === 'tiles' && D.tiles.indexOf(key) >= 0) {
        var all = value.split(',').map(function (p) { return p.trim().toLowerCase(); });
        if (all.length > d.most || !all.every(function (p) { return RE.test(p); })) { bad.push(line); } else { tiles[key] = all; }
      } else if (d.keys[section] && d.keys[section][key] && RE.test(value)) {
        look.colours[d.keys[section][key]] = value.toLowerCase();
      } else {
        bad.push(line);
      }
    });
    Object.keys(tiles).forEach(function (k) { look.tiles[k] = tiles[k].concat(tile(look, k).slice(tiles[k].length)); });
    return {look: look, bad: bad};
  }

  function pad(s, n) { while (s.length < n) { s += ' '; } return s; }
  function template(look) {
    var d = of(look), out = [d.header];
    if (d.sizes) {
      out.push('[look]', pad('button_text', 12) + ' = ' + pad(look.size, 9) +
        ' ; text on the keys: small, normal or large. A text too long for its key is shown smaller.');
    }
    Object.keys(d.keys).forEach(function (section) {
      out.push('', '[' + section + ']');
      if (section === 'bars') { out.push(pad('show', 12) + ' = ' + pad(look.bars ? 'yes' : 'no', 9) + ' ; yes or no'); }
      Object.keys(d.keys[section]).forEach(function (key) {
        var note = ['areas', 'print_page', 'printer'].indexOf(section) >= 0 ? d.notes[key] : null;
        out.push(pad(key, 12) + ' = ' + look.colours[d.keys[section][key]] + (note ? '   ; ' + note : ''));
      });
    });
    out.push('', '# single menu keys: ' + (d.most === 2 ? 'ground, text and symbol' : 'ground, text, symbol') +
      '. Take the # in front of a line away to use it.', '[tiles]');
    D.groups.forEach(function (g) {
      out.push('# ' + g[0]);
      g[1].forEach(function (name) {
        out.push((look.tiles[name] ? '' : '#') + pad(name, 12) + ' = ' + tile(look, name).join(', '));
      });
    });
    return out.join('\n') + '\n';
  }

  root.ArcoColours = {standard: standard, copy: copy, contrast: contrast, readable: readable, tile: tile, values: values,
    problems: problems, parse: parse, template: template, valid: function (c) { return RE.test(c); }};
})(typeof window === 'undefined' ? globalThis : window);
