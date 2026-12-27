// Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
// The Theme Painter: choose one of the display's themes, click on its pages, change the colours. The colour files are
// read from and written to the printer through Moonraker (same address, nothing leaves the network).
(function () {
  'use strict';
  var D = window.ARCO_LOOK, C = window.ArcoColours, Pic = window.ArcoPicture, Words = window.ArcoWords, t = Words.t, P = null;
  function T(words) { return words; }              // marks words that are translated where they are shown
  var $ = function (id) { return document.getElementById(id); };
  var PAGES = [['home', T('Home')], ['printing', T('Printing')], ['temps', T('Temperatures')], ['ams', T('AMS')], ['more', T('More')],
    ['settings', T('Settings')], ['system', T('System')], ['calib', T('Calibrate')]];
  var SETS = {lime: T('Lime'), bright: T('Bright'), steel: T('Steel'), plain: T('Plain'), blue: T('Blue'), graphite: T('Graphite'), petrol: T('Petrol'), grey: T('Grey'), colourful: T('Colourful')};

  // What can be clicked in each theme: title, note, [label, variable] and further variables drawn in this colour.
  // The first entry is the ground, the second what stands on it.
  var ALL = T('Text (all pages)'), QUIET = T('Quiet text (all pages)');
  var PAINTED = {
    background: [T('Background'), T('Behind everything'), [[T('Ground'), 'bg'], [ALL, 'tx'], [QUIET, 'mu']]],
    bar: [T('Bars'), T('Top bar and the strip with the side keys'), [[T('Ground'), 'bb'], [ALL, 'tx']]],
    card: [T('Card'), T('Fields that show something'), [[T('Ground'), 'cc'], [ALL, 'tx'], [QUIET, 'mu'], [T('Line around it'), 'cl']], ['cl']],
    key: [T('Common key'), T('All keys without colours of their own'), [[T('Ground'), 'dd'], [ALL, 'tx'], [T('Symbol'), 'ic']]],
    main: [T('Main key'), T('The key that matters most: Print, Next, Yes. Also the progress bar'), [[T('Ground'), 'aa'], [T('Text and symbol'), 'on']], ['gaa', 'laa']],
    pressed: [T('Pressed key'), T('A key while the finger is on it, and the chosen one of several'), [[T('Ground'), 'ah'], [T('Text and symbol'), 'on']]],
    inactive: [T('Off'), T('Symbols of what is off'), [[T('Colour'), 'di'], [ALL, 'tx']]]
  };
  var SPOTS = {
    unbound: Object.assign({}, PAINTED, {
      card: [T('Card'), T('Fields, and what the keys lie on'), [[T('Ground'), 'cc'], [ALL, 'tx'], [QUIET, 'mu'], [T('Lines'), 'cl']], ['cl']],
      key: [T('Common key'), T('Keys and key strips that lie on a card'), [[T('Ground'), 'dd'], [ALL, 'tx'], [T('Symbol'), 'ic']]],
      bed: [T('Print bed'), T('On the start page, the temperature page and under the print'), [[T('Bed'), 'be'], [T('Grid'), 'gr'], [T('Edge'), 'ed']], ['gr', 'ed', 'm0', 'm1', 'm2', 'm3', 'm6', 'm7', 'm8', 'm9']],
      hot: [T('Heated'), T('Nozzle and edge of the bed while they are heated, and the layer being printed'), [[T('Colour'), 'ho'], [ALL, 'tx']], ['m4', 'm5', 'm10', 'm11']],
      head: [T('Print head'), T('Cold parts have the colour called Cold'), [[T('Head'), 'hb'], [T('Fan'), 'hd'], [T('Nozzle'), 'so'], [T('Cold'), 'pa'], [T('Rail'), 'ln']], ['hd', 'so', 'pa', 'ln']],
      spool: [T('Spools'), T('The spools of the AMS: ready and in use'), [[T('Spool'), 're'], [T('Spool in use'), 'ic2']], ['ic2']],
      tube: [T('Tubes'), T('From the spools to the print head'), [[T('Tube'), 'dm'], [T('Tube in use'), 'tu']], ['tu']]
    }),
    graphite: Object.assign({}, PAINTED, {
      nozzle: [T('Nozzle'), T('Everything that belongs to the nozzle temperature'), [[T('Colour'), 'b1'], [ALL, 'tx']], ['gb1', 'lb1']],
      bed: [T('Bed'), T('Everything that belongs to the bed temperature'), [[T('Colour'), 'b2'], [ALL, 'tx']], ['gb2', 'lb2']],
      chamber: [T('Chamber'), T('Everything that belongs to the chamber temperature'), [[T('Colour'), 'b3'], [ALL, 'tx']], ['gb3', 'lb3']]
    }),
    flexit: {
      left: [T('First ground'), T('Start page, print page, reading pages and the side keys'), [[T('Ground'), 'c_zl'], [T('Text'), 'c_sl'], [T('Quiet text'), 'c_sm']], ['c_pr']],
      right: [T('Second ground'), T('Behind the keys of all other pages'), [[T('Ground'), 'c_zr'], [T('Text'), 'c_sr']]],
      card: [T('Card'), T('The fields of the start page and the print page'), [[T('Ground'), 'c_fe'], [T('Text'), 'c_sl'], [T('Quiet text'), 'c_sm']]],
      key: [T('Common key'), T('All keys without colours of their own'), [[T('Ground'), 'c_ka'], [T('Text and symbol'), 'c_sk']]],
      main: [T('Main key'), T('The key that matters most: Print, Next, Yes. Also the loaded spool and the layers on the print page'), [[T('Ground'), 'c_ha'], [T('Text and symbol'), 'c_sh']], ['c_wb']],
      pressed: [T('Pressed key'), T('A key while the finger is on it'), [[T('Ground'), 'c_ge'], [T('Text and symbol'), 'c_sg']]],
      nozzle: [T('Nozzle bar'), T('Its text has the text colour of the first ground'), [[T('Bar'), 'c_b1'], [T('Text'), 'c_sl'], [T('Mark of the target'), 'c_zs']], ['c_zs']],
      bed: [T('Bed bar'), T('Its text has the text colour of the first ground'), [[T('Bar'), 'c_b2'], [T('Text'), 'c_sl'], [T('Mark of the target'), 'c_zs']]],
      chamber: [T('Chamber bar'), T('Its text has the text colour of the first ground'), [[T('Bar'), 'c_b3'], [T('Text'), 'c_sl']]],
      dark: [T('Keys on dark pages'), T('Pause, Tune and others while printing'), [[T('Ground'), 'c_pb'], [T('Text and symbol'), 'c_pt']]]
    }
  };
  // per theme: the colours on the page, what is on the printer (look and text of the file), changed?
  var mine = {}, now = 'unbound', spot = 'main', page = 'home', drawn = null, live = false;
  Object.keys(D.designs).forEach(function (n) { var s = C.standard(n); mine[n] = {look: s, saved: C.copy(s), file: null, dirty: false, note: ['', '']}; });

  function me() { return mine[now]; }
  function look() { return mine[now].look; }
  function design() { return D.designs[now]; }
  function col(v) { return look().colours[v]; }
  function isTile(id) { return id.slice(0, 6) === 'tiles.'; }
  function label(name) { return P.labels[name]; }
  function title(id) { return isTile(id) ? t('Key: %s', label(id.slice(6))) : t(SPOTS[now][id][0]); }
  function ids() { return Object.keys(SPOTS[now]).concat(D.tiles.map(function (t) { return 'tiles.' + t; })); }
  function say(text, kind, theme) {
    mine[theme || now].note = [text, kind || ''];
    $('state').textContent = me().note[0]; $('state').className = me().note[1];
  }

  // ------------------------------------------------------------------ the picture
  function grounds(id) {                          // the variables of the display that are drawn as this spot's ground
    var pre = design().prefix;
    if (isTile(id)) {
      var k = D.tiles.indexOf(id.slice(6)), n = (k < 10 ? '0' : '') + k;
      return now === 'flexit' ? ['c_g' + n] : [pre + 'g' + n, pre + 'l' + n];
    }
    var s = SPOTS[now][id];
    return [s[2][0][1]].concat(s[3] || []).map(function (v) { return pre + v; });
  }
  function places() {
    var out = {};
    ids().forEach(function (id, i) { grounds(id).forEach(function (v) { out[v] = i + 1; }); });
    return function (v) { return out[v] || 0; };
  }
  function sheet(name) { var s = P.designs[now]; return (s[look().size] || s.normal)[name]; }
  function draw() {
    if (live) {
      drawn = Pic.draw(sheet(page), C.values(look()), places(), spot === 'pressed');
      Pic.frame(drawn, ids().indexOf(spot) + 1);
      $('panel').getContext('2d').putImageData(drawn.image, 0, 0);
    }
    press('tabs', 'page', page); press('themes', 'theme', now); press('sizes', 'size', look().size);
    Array.prototype.forEach.call($('themes').children, function (b) {
      b.textContent = D.designs[b.dataset.theme].title + (mine[b.dataset.theme].dirty ? ' •' : '');
      b.title = mine[b.dataset.theme].dirty ? t('has changes that are not saved') : '';
    });
    $('bars').checked = look().bars; $('sizerow').hidden = !design().sizes; $('barsrow').hidden = !design().bars;
  }
  function press(box, key, value) {
    Array.prototype.forEach.call($(box).children, function (b) { b.setAttribute('aria-pressed', String(b.dataset[key] === value)); });
  }

  // ------------------------------------------------------------------ the fields
  function fieldList() {
    if (!isTile(spot)) { return SPOTS[now][spot][2]; }
    return design().most === 2 ? [[T('Ground'), 0], [T('Text and symbol'), 1]] : [[T('Ground'), 0], [T('Text'), 1], [T('Symbol and line'), 2]];
  }
  function value(which) { return typeof which === 'number' ? C.tile(look(), spot.slice(6))[which] : col(which); }
  function set(which, c) {
    if (typeof which === 'number') {               // the first change gives the key colours of its own
      var name = spot.slice(6);
      look().tiles[name] = C.tile(look(), name).slice();
      look().tiles[name][which] = c;
    } else {
      look().colours[which] = c;
    }
    changed(); about();
  }
  function changed() { me().dirty = true; draw(); check(); buttons(); }

  function about() {
    $('name').textContent = title(spot);
    $('ownrow').hidden = !isTile(spot);
    if (isTile(spot)) {
      var own = !!look().tiles[spot.slice(6)], toned = !!design().tones[spot.slice(6)];
      $('own').checked = own;
      $('note').textContent = own ? t('It has colours of its own. Untick to go back.')
        : toned ? t('It has its built-in colours. A change here is only for this key.')
        : spot === 'tiles.print' ? t('It has the colours of the main key. A change here is only for this key.')
        : now === 'unbound' ? t('It lies on a card and has its colour. A change here is only for this key.')
        : t('It has the colours of the common key. A change here is only for this key.');
    } else {
      $('note').textContent = t(SPOTS[now][spot][1]);
    }
  }
  function fields() {
    about();
    $('fields').replaceChildren();
    fieldList().forEach(function (f, i) {
      var row = document.createElement('div'), name = document.createElement('label'), pick = document.createElement('input'), hex = document.createElement('input');
      row.className = 'field';
      name.textContent = t(f[0]); name.htmlFor = 'c' + i;
      pick.type = 'color'; pick.id = 'c' + i; pick.value = value(f[1]);
      hex.type = 'text'; hex.maxLength = 7; hex.value = value(f[1]); hex.setAttribute('aria-label', t(f[0]) + ' #rrggbb'); hex.spellcheck = false;
      pick.addEventListener('input', function () { hex.value = pick.value; hex.classList.remove('wrong'); set(f[1], pick.value.toLowerCase()); });
      hex.addEventListener('input', function () {
        var v = (hex.value.trim()[0] === '#' ? '' : '#') + hex.value.trim().toLowerCase();
        hex.classList.toggle('wrong', !C.valid(v));
        if (C.valid(v)) { pick.value = v; set(f[1], v); }
      });
      row.append(name, pick, hex);
      $('fields').append(row);
    });
  }
  function touches(p, id) {                       // does the finding belong to what is chosen?
    if (p.tile) { return id === 'tiles.' + p.tile; }
    return !isTile(id) && SPOTS[now][id][2][0][1] === p.ground;
  }
  function check() {
    var bad = C.problems(look()), here = bad.filter(function (p) { return touches(p, spot); });
    var box = $('read');
    box.className = bad.length ? 'bad' : '';
    box.replaceChildren();
    if (here.length) {
      var p = here[0], ground = p.tile ? look().tiles[p.tile][0] : col(p.ground), b = document.createElement('button');
      var word = p.tile ? T('Text') : (SPOTS[now][spot][2].filter(function (f) { return f[1] === p.text; })[0] || [T('Text')])[0];
      box.append(t('Hard to read: %s (contrast %s, at least %s).', t(word), (Math.floor(p.value * 10) / 10).toFixed(1), p.least));
      b.type = 'button'; b.textContent = t('Choose a readable colour');
      b.addEventListener('click', function () {
        var c = C.readable(ground);
        if (p.tile) { look().tiles[p.tile][1] = c; } else { look().colours[p.text] = c; }
        changed(); fields();
      });
      box.append(b);
    } else if (bad.length) {
      box.append(t('Texts that are hard to read: %s, marked with ! in the list. The display would not take the file.', bad.length));
    } else {
      box.append(t('Every text is easy to read.'));
    }
    chips(bad);
  }
  function chips(bad) {
    var old = $('chips').scrollTop;
    $('chips').replaceChildren.apply($('chips'), ids().map(function (id) {
      var b = document.createElement('button'), f = isTile(id) ? null : SPOTS[now][id][2], c = f ? [col(f[0][1])] : C.tile(look(), id.slice(6));
      b.type = 'button'; b.textContent = f ? title(id) : label(id.slice(6));
      b.style.background = c[0]; b.style.color = f || C.contrast(c[1], c[0]) < 3 ? C.readable(c[0]) : c[1];
      b.setAttribute('aria-pressed', String(id === spot));
      b.classList.toggle('warn', bad.some(function (p) { return touches(p, id); }));
      b.addEventListener('click', function () { choose(id, true); });
      return b;
    }));
    $('chips').scrollTop = old;
  }
  function choose(id, turn) {
    spot = id;
    if (turn && id !== 'pressed' && !Pic.uses(sheet(page), grounds(id))) {     // turn to a page that shows it
      var p = PAGES.filter(function (x) { return Pic.uses(sheet(x[0]), grounds(id)); })[0];
      if (p) { page = p[0]; }
    }
    draw(); fields(); check();
  }
  function theme(name) {
    now = name;
    if (!isTile(spot) && !SPOTS[now][spot]) { spot = 'main'; }
    say(me().note[0], me().note[1]);
    $('sets').replaceChildren();
    Object.keys(design().sets).forEach(function (s) {
      button($('sets'), t(SETS[s] || s), {}, function () { me().look = C.copy(design().sets[s]); me().dirty = true; all(); });
    });
    all();
  }

  // ------------------------------------------------------------------ drawing all of it
  function buttons() {
    $('save').disabled = !!C.problems(look()).length;
    $('undo').disabled = !me().dirty;
  }
  function all() { draw(); fields(); check(); buttons(); }
  function button(parent, words, data, click) {
    var b = document.createElement('button');
    b.type = 'button'; b.textContent = words; Object.assign(b.dataset, data); b.addEventListener('click', click);
    parent.append(b);
  }

  // ------------------------------------------------------------------ the printer
  function fetchFile(name) {
    return fetch('/server/files/config/' + D.designs[name].file + '?t=' + Date.now(), {cache: 'no-store'}).then(function (r) {
      if (r.status === 404) { return null; }
      if (!r.ok) { throw new Error(t('the printer answered %s', r.status)); }
      return r.text();
    });
  }
  function why(e) {
    return / 40[13]\b|^40[13]$/.test(e.message) ? t('the printer asks for a login. Use Save as file and upload it under Machine')
      : e.message === 'Failed to fetch' || /NetworkError|Load failed/.test(e.message) ? t('the printer cannot be reached') : e.message;
  }
  function load(name) {
    var m = mine[name];
    say(t('Loading …'), '', name);
    return fetchFile(name).then(function (text) {
      var r = C.parse(text || '', name);
      m.file = text; m.look = r.look; m.saved = C.copy(r.look); m.dirty = false;
      if (r.bad.length) {
        say(t('Lines with a mistake in the file on the printer, left out here: %s. The first: %s', r.bad.length, r.bad[0]), 'bad', name);
      } else {
        say(text === null ? t('No colour file on the printer yet: these are the built-in colours.') : t('Colours of the printer.'), '', name);
      }
    }).catch(function (e) { say(t('Not loaded: %s.', why(e)), 'bad', name); }).then(function () { if (name === now) { all(); } });
  }
  function save() {
    var name = now, m = mine[name], sent = C.copy(m.look), text = C.template(sent);
    $('save').disabled = true;
    say(t('Saving …'));
    return fetchFile(name).then(function (there) {
      if (there !== m.file && there !== text && !window.confirm(t('The colour file on the printer was changed by someone else since this page read it. Replace it?'))) {
        throw new Error(t('kept the file on the printer'));
      }
      var form = new FormData();
      form.append('root', 'config');
      form.append('file', new File([text], D.designs[name].file, {type: 'text/plain'}));
      return fetch('/server/files/upload', {method: 'POST', body: form});
    }).then(function (r) {
      if (!r.ok) { throw new Error(t('the printer answered %s', r.status)); }
      m.file = text; m.saved = sent; m.dirty = C.template(m.look) !== text;
      say(t('Saved. When this theme is on the display, it takes the colours in a few seconds.'), 'good', name);
    }).catch(function (e) { say(t('Not saved: %s.', why(e)), 'bad', name); }).then(function () { draw(); buttons(); });
  }
  function show() {
    var name = now;
    fetch('/printer/gcode/script?script=' + encodeURIComponent('UNBOUND_THEME_PAINTER THEME=' + name + ' SHOW=1'), {method: 'POST'}).then(function (r) {
      if (!r.ok) { throw new Error(t('the printer answered %s', r.status)); }
      say(t(mine[name].dirty ? T('The display changes to %s, without the changes you have not saved.') : T('The display changes to %s.'), D.designs[name].title), 'good', name);
    }).catch(function (e) { say(t('Not changed: %s.', why(e)), 'bad', name); });
  }
  function mayLose() { return !me().dirty || window.confirm(t('Your changes to %s are not saved. Drop them?', design().title)); }
  function anyDirty() { return Object.keys(mine).some(function (n) { return mine[n].dirty; }); }
  function close() {
    if (!anyDirty() || window.confirm(t('Your changes are not saved. Drop them?'))) { window.parent.postMessage('theme-painter-close', location.origin); }
  }

  // ------------------------------------------------------------------ start
  $('panel').addEventListener('click', function (e) {
    var b = $('panel').getBoundingClientRect(), x = Math.floor((e.clientX - b.left) / b.width * 800), y = Math.floor((e.clientY - b.top) / b.height * 480);
    var n = drawn && drawn.spots[Math.min(479, Math.max(0, y)) * 800 + Math.min(799, Math.max(0, x))];
    if (n) { choose(ids()[n - 1]); }
  });
  $('own').addEventListener('change', function () {
    var name = spot.slice(6);
    if ($('own').checked) { look().tiles[name] = C.tile(look(), name).slice(); } else { delete look().tiles[name]; }
    changed(); fields();
  });
  $('bars').addEventListener('change', function () { look().bars = $('bars').checked; changed(); });
  $('save').addEventListener('click', save);
  $('show').addEventListener('click', show);
  $('undo').addEventListener('click', function () { me().look = C.copy(me().saved); me().dirty = false; all(); say(t('Changes dropped.')); });
  $('again').addEventListener('click', function () { if (mayLose()) { load(now); } });
  $('down').addEventListener('click', function () {
    var a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([C.template(look())], {type: 'text/plain'})); a.download = design().file; a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
  });
  $('up').addEventListener('change', function () {
    var f = $('up').files[0];
    if (!f || !mayLose()) { $('up').value = ''; return; }
    f.text().then(function (text) {
      var of = /display design "(\w+)"/.exec(text), other = of && Object.keys(D.designs).filter(function (n) { return D.designs[n].title === of[1]; })[0];
      if (other && other !== now) { theme(other); if (!mayLose()) { $('up').value = ''; return; } }
      var r = C.parse(text, now);
      me().look = r.look; me().dirty = true; all(); $('up').value = '';
      say(r.bad.length ? t('Opened. Lines with a mistake, left out: %s. The first: %s', r.bad.length, r.bad[0]) : t('Opened %s. Not saved to the printer yet.', f.name), r.bad.length ? 'bad' : '');
    });
  });
  if (window.parent !== window && /popup=1/.test(location.search)) {
    $('close').hidden = false;
    $('close').addEventListener('click', close);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { close(); } });
    window.addEventListener('message', function (e) { if (e.origin === location.origin && e.data === 'theme-painter-ask-close') { close(); } });
  }
  window.addEventListener('beforeunload', function (e) { if (anyDirty()) { e.preventDefault(); } });
  function start(lang) {
    P = window.ARCO_PAGES;
    document.body.classList.remove('wait');
    document.documentElement.lang = {zh_hans: 'zh-Hans', zh_hant: 'zh-Hant'}[lang] || lang;
    document.querySelectorAll('[data-t]').forEach(function (e) { e.firstChild.textContent = t(e.dataset.t); });
    document.querySelectorAll('[data-label]').forEach(function (e) { e.setAttribute('aria-label', t(e.dataset.label)); });
    Object.keys(D.designs).forEach(function (n) { button($('themes'), D.designs[n].title, {theme: n}, function () { theme(n); }); });
    PAGES.forEach(function (p) { button($('tabs'), t(p[1]), {page: p[0]}, function () { page = p[0]; draw(); }); });
    D.sizes.forEach(function (s) { button($('sizes'), t(s), {size: s}, function () { look().size = s; changed(); }); });
    var wish = (/[?&]theme=(\w+)/.exec(location.search) || [])[1];
    theme(D.designs[wish] ? wish : 'unbound');
    Pic.ready(P).then(function () { live = true; draw(); }, function (e) { say(t('No picture: %s. The colours can be changed all the same.', e.message), 'bad'); });
    Object.keys(D.designs).forEach(load);
  }
  Words.choose((/[?&]ui=(\w+)/.exec(location.search) || [])[1]).then(function (lang) {
    var s = document.createElement('script');      // the display's pages in this language
    s.src = 'pages.' + lang + '.js';
    s.onload = function () { start(lang); };
    s.onerror = function () { say(t('the printer cannot be reached'), 'bad'); };
    document.head.appendChild(s);
  });
})();
