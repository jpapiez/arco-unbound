// Copyright (C) 2026  Arco Unbound contributors — AGPL-3.0, see LICENSE.
// Draws a page of the display from what the display itself draws there (pages.<language>.js): rectangles, circles, lines and
// characters, each with the name of its colour. So a page looks here as it does on the printer, in any colours.
(function (root) {
  'use strict';
  var P = null, W = 800, H = 480, DOTS = 36, atlas = null, line = null;

  function pixels(src) {
    return new Promise(function (ok, no) {
      var im = new Image();
      im.onload = function () {
        var c = document.createElement('canvas'), x = c.getContext('2d', {willReadFrequently: true});
        c.width = im.width; c.height = im.height; x.drawImage(im, 0, 0);
        ok(x.getImageData(0, 0, im.width, im.height));
      };
      im.onerror = function () { no(new Error('the characters could not be read')); };
      im.src = src;
    });
  }
  function ready(pages) {
    P = pages;
    return Promise.all([pixels(P.glyphs), pixels(P.line)]).then(function (r) { atlas = r[0]; line = r[1]; });
  }
  function rgb(c) { return [parseInt(c.substr(1, 2), 16), parseInt(c.substr(3, 2), 16), parseInt(c.substr(5, 2), 16)]; }
  function colourOf(o) { return o[0] === 't' ? o[8] : o[0] === 'p' ? null : o[o.length - 1]; }

  // colours: {variable: '#rrggbb'}; place(variable) -> number of the spot it is the ground of, 0 for texts and symbols,
  // null for what has no entry. -> {image, spots: number of the spot at every pixel}
  function draw(page, colours, place, pressed) {
    var img = new ImageData(W, H), A = img.data, S = new Uint16Array(W * H), clip = [0, 0, W, H];
    for (var i = 3; i < A.length; i += 4) { A[i] = 255; }

    function dot(x, y, c, share, spot) {
      if (x < clip[0] || y < clip[1] || x >= clip[2] || y >= clip[3]) { return; }
      var k = (y * W + x) * 4;
      for (var n = 0; n < 3; n++) { A[k + n] = A[k + n] * (1 - share) + c[n] * share; }
      if (spot >= 0 && share > 0.5) { S[y * W + x] = spot; }
    }
    function text(o, c, spot) {
      var g = P.fonts[o[1]], X = o[2], Y = o[3];
      Array.from(o[9]).forEach(function (ch) {
        var q = g[ch];
        if (!q) { return; }
        // the part on the bed: characters of 3 px height that go on in the next row at the edge of their field
        if (o[1] === DOTS && X + q[4] > o[4] + o[6]) { X = o[2]; Y += q[3]; }
        X -= q[5];
        for (var y = 0; y < q[3]; y++) {
          if (Y + y < o[5] || Y + y >= o[5] + o[7]) { continue; }
          for (var x = 0; x < q[2]; x++) {
            var a = atlas.data[((q[1] + y) * atlas.width + q[0] + x) * 4];
            if (a && X + x >= o[4] && X + x < o[4] + o[6]) { dot(X + x, Y + y, c, a / 255, spot); }
          }
        }
        X += q[5] + q[4];
      });
    }
    function shape(o) {
      // a line between two keys: not beside a key with a ground of its own
      if (o[0] === 's') {
        if (o.slice(5, -1).some(function (g) { return colours[g] !== colours.n_cc; })) { return; }
        o = ['f'].concat(o.slice(1, 5), o.slice(-1));
      }
      var name = colourOf(o), x, y;
      if (o[0] === 'p') {
        for (y = 0; y < o[4]; y++) {
          for (x = 0; x < o[3]; x++) {
            var k = ((o[6] + y) * line.width + o[5] + x) * 4;
            dot(o[1] + x, o[2] + y, [line.data[k], line.data[k + 1], line.data[k + 2]], 1, -1);
          }
        }
        return;
      }
      var fixed = name[0] === '#', c = rgb(fixed ? name : colours[name] || '#ff00ff'), at = fixed ? null : place(name);
      // small fixed things (the part on the bed, a spool's filament) lie on something that can be clicked
      var spot = at === 0 ? -1 : at === null ? (o[0] === 'f' && o[3] * o[4] > 900 ? 0 : -1) : at;
      if (o[0] === 't') {
        text(o, c, spot);
      } else if (o[0] === 'f') {
        for (y = o[2]; y < o[2] + o[4]; y++) { for (x = o[1]; x < o[1] + o[3]; x++) { dot(x, y, c, 1, spot); } }
      } else if (o[0] === 'c') {
        for (y = -o[3]; y <= o[3]; y++) {
          for (x = -o[3]; x <= o[3]; x++) { if (x * x + y * y <= o[3] * o[3] + o[3]) { dot(o[1] + x, o[2] + y, c, 1, spot); } }
        }
      } else if (o[0] === 'l') {
        var n = Math.max(Math.abs(o[3] - o[1]), Math.abs(o[4] - o[2]), 1);
        for (x = 0; x <= n; x++) { dot(Math.round(o[1] + (o[3] - o[1]) * x / n), Math.round(o[2] + (o[4] - o[2]) * x / n), c, 1, spot); }
      }
    }
    page.draw.forEach(shape);
    if (pressed) {
      var k = page.key;
      clip = [k[0], k[1], k[0] + k[2], k[1] + k[3]];
      page.down.forEach(shape);
    }
    return {image: img, spots: S};
  }

  // the piece grown (on = 1) or shrunk (on = 0) by r pixels to each side
  function grow(M, r, on) {
    [[1, W, H, W], [W, H, W, 1]].forEach(function (d) {              // along the rows, then along the columns
      var from = M.slice(), step = d[0], long = d[1];
      for (var k = 0; k < d[2]; k++) {
        for (var i = 0, at = k * d[3]; i < long; i++) {
          if (from[at + i * step] !== on) { continue; }
          for (var j = Math.max(0, i - r); j <= Math.min(long - 1, i + r); j++) { M[at + j * step] = on; }
        }
      }
    });
  }
  // a frame around every piece of one spot; narrow gaps in it (the layers of the print page, the turns on a spool) are bridged
  function frame(out, spot) {
    var S = out.spots, A = out.image.data, M = new Uint8Array(W * H);
    for (var i = 0; i < M.length; i++) { M[i] = S[i] === spot ? 1 : 0; }
    grow(M, 3, 1); grow(M, 3, 0);
    function is(x, y) { return x >= 0 && y >= 0 && x < W && y < H && M[y * W + x] === 1; }
    function paint(x, y, v) { var k = (y * W + x) * 4; A[k] = A[k + 1] = A[k + 2] = v; }
    for (var y = 0; y < H; y++) {
      for (var x = 0; x < W; x++) {
        if (!is(x, y)) { continue; }
        if (!is(x - 2, y) || !is(x + 2, y) || !is(x, y - 2) || !is(x, y + 2)) { paint(x, y, 255); }
        else if (!is(x - 4, y) || !is(x + 4, y) || !is(x, y - 4) || !is(x, y + 4)) { paint(x, y, 0); }
      }
    }
  }
  function uses(page, names) {
    return page.draw.some(function (o) { var c = colourOf(o); return c && names.indexOf(c) >= 0; });
  }

  root.ArcoPicture = {ready: ready, draw: draw, frame: frame, uses: uses, width: W, height: H};
})(window);
