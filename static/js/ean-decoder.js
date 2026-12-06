/* HANS Project — pembaca barcode EAN-13 / UPC-A / EAN-8 dari gambar kamera (tanpa pustaka luar).
   Dipakai bila browser tidak punya BarcodeDetector (iPhone/Safari, Chrome di Windows).
   Cara kerja: beberapa garis mendatar di tengah gambar -> hitam/putih dengan ambang lokal -> lebar garis
   -> cocokkan dengan pola EAN -> cek angka kontrol. Barcode harus kira-kira mendatar (boleh terbalik).
   HPEan.decodeImage(imageData) -> "8992761111113" atau null. */
(function (root) {
  "use strict";

  // Pola modul EAN (1 = hitam) -> lebar 4 garis (dimulai dari warna pertama pola).
  var L = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"];
  var PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"];
  function runs(bits) {
    var out = [], n = 1;
    for (var i = 1; i < bits.length; i++) {
      if (bits[i] === bits[i - 1]) n++; else { out.push(n); n = 1; }
    }
    out.push(n);
    return out;
  }
  var R = L.map(function (c) { return c.replace(/./g, function (b) { return b === "0" ? "1" : "0"; }); });
  var G = R.map(function (c) { return c.split("").reverse().join(""); });
  // Semua pola 4 garis: kiri (L & G, mulai putih) dan kanan (R, mulai hitam) punya bentuk lebar yang sama.
  var LEFT = [], RIGHT = [];
  for (var d = 0; d < 10; d++) {
    LEFT.push({ digit: d, parity: "L", w: runs(L[d]) });
    LEFT.push({ digit: d, parity: "G", w: runs(G[d]) });
    RIGHT.push({ digit: d, w: runs(R[d]) });
  }

  function checkDigitOk(code) {
    var sum = 0, n = code.length;
    for (var i = 0; i < n - 1; i++) sum += (+code[n - 2 - i]) * (i % 2 === 0 ? 3 : 1);
    return (10 - sum % 10) % 10 === +code[n - 1];
  }

  // Cocokkan 4 lebar garis dengan pola terdekat. Utamanya memakai jarak antar tepi yang sama (garis+celah),
  // yang tidak berubah walau gambar buram membuat garis hitam tampak lebih tebal. Pasangan yang jarak tepinya
  // sama (1/7, 2/8) dibedakan dari lebar garis aslinya. Kembalikan {p, err} atau null.
  function bestMatch(widths, patterns) {
    var total = widths[0] + widths[1] + widths[2] + widths[3];
    var unit = total / 7, best = null, bestErr = 1e9;
    var e0 = (widths[0] + widths[1]) / unit, e1 = (widths[1] + widths[2]) / unit, e2 = (widths[2] + widths[3]) / unit;
    for (var i = 0; i < patterns.length; i++) {
      var w = patterns[i].w;
      var edgeErr = Math.abs(e0 - w[0] - w[1]) + Math.abs(e1 - w[1] - w[2]) + Math.abs(e2 - w[2] - w[3]);
      var rawErr = 0;
      for (var k = 0; k < 4; k++) rawErr += Math.abs(widths[k] / unit - w[k]);
      var err = edgeErr + 0.35 * rawErr;
      if (err < bestErr) { bestErr = err; best = patterns[i]; }
    }
    if (!best || bestErr > 1.8) return null;
    return { p: best, err: bestErr };
  }

  function guardOk(widths, unit) {
    for (var i = 0; i < widths.length; i++) {
      var m = widths[i] / unit;
      if (m < 0.3 || m > 2.3) return false;
    }
    return true;
  }

  // runsArr: lebar garis bergantian; dark: warna garis pertama (true = hitam). Cari EAN mulai tiap garis hitam.
  function decodeRuns(runsArr, firstDark) {
    for (var s = firstDark ? 0 : 1; s < runsArr.length - 42; s += 2) {
      // Zona tenang sebelum barcode: celah putih minimal ~3x lebar garis pembatas.
      var r13 = tryEan(runsArr, s, 13), r8;
      if (r13) return r13;
      r8 = tryEan(runsArr, s, 8);
      if (r8) return r8;
    }
    return null;
  }

  function tryEan(a, s, kind) {
    var half = kind === 13 ? 6 : 4, count = 3 + half * 4 + 5 + half * 4 + 3, modules = kind === 13 ? 95 : 67;
    if (s + count > a.length) return null;
    var total = 0;
    for (var i = 0; i < count; i++) total += a[s + i];
    var unit = total / modules;
    if (unit < 0.9) return null;
    var quietBefore = s > 0 ? a[s - 1] : 99, quietAfter = s + count < a.length ? a[s + count] : 99;
    if (quietBefore < unit * 3 || quietAfter < unit * 3) return null;
    if (!guardOk(a.slice(s, s + 3), unit)) return null;
    var p = s + 3, digits = [], parity = "", err = 0, m;
    for (i = 0; i < half; i++, p += 4) {
      m = bestMatch(a.slice(p, p + 4), LEFT);
      if (!m) return null;
      if (kind === 8 && m.p.parity !== "L") return null;
      digits.push(m.p.digit); parity += m.p.parity; err += m.err;
    }
    if (!guardOk(a.slice(p, p + 5), unit)) return null;
    p += 5;
    for (i = 0; i < half; i++, p += 4) {
      m = bestMatch(a.slice(p, p + 4), RIGHT);
      if (!m) return null;
      digits.push(m.p.digit); err += m.err;
    }
    if (!guardOk(a.slice(p, p + 3), unit)) return null;
    var code;
    if (kind === 13) {
      var first = PARITY.indexOf(parity);
      if (first < 0) return null;
      code = first + digits.join("");
    } else {
      code = digits.join("");
    }
    return checkDigitOk(code) ? { code: code, err: err } : null;
  }

  // Minimum/maksimum dalam jendela +-win (antrian monoton, O(n)).
  function slidingExtreme(arr, win, out, isMin) {
    var n = arr.length, q = new Int32Array(n), qh = 0, qt = 0, right = 0;
    for (var i = 0; i < n; i++) {
      var hiEdge = Math.min(n - 1, i + win);
      while (right <= hiEdge) {
        while (qt > qh && (isMin ? arr[q[qt - 1]] >= arr[right] : arr[q[qt - 1]] <= arr[right])) qt--;
        q[qt++] = right++;
      }
      while (q[qh] < i - win) qh++;
      out[i] = arr[q[qh]];
    }
  }

  // Satu baris piksel abu-abu -> kode (atau null). Ambang lokal supaya tahan bayangan/cahaya tidak rata.
  function decodeLine(gray) {
    var n = gray.length, win = Math.max(6, Math.round(n / 24)), i;
    var lo = 255, hi = 0;
    for (i = 0; i < n; i++) { if (gray[i] < lo) lo = gray[i]; if (gray[i] > hi) hi = gray[i]; }
    var range = hi - lo;
    if (range < 40) return null; // tidak ada kontras: bukan barcode
    // Ambang = tengah antara terang & gelap di sekitar titik itu (tahan blur & cahaya tidak rata).
    // Area tanpa tepi (beda terang-gelap kecil) dianggap putih, supaya zona tenang tidak jadi bintik.
    var localMin = new Float32Array(n), localMax = new Float32Array(n);
    slidingExtreme(gray, win, localMin, true);
    slidingExtreme(gray, win, localMax, false);
    var sums = new Float64Array(n + 1);
    for (i = 0; i < n; i++) sums[i + 1] = sums[i] + gray[i];
    // Beberapa cara hitam/putih dicoba bergantian; hasil hanya diterima bila pola & angka kontrolnya sah.
    // 0 = tengah terang/gelap sekitar (tahan cahaya tidak rata); >0 = rata-rata jendela kecil (tahan blur:
    // celah putih sempit yang kabur tetap lebih terang dari sekitarnya).
    var modes = [0, 2, 3, 5, 8];
    for (var mi = 0; mi < modes.length; mi++) {
      var bits = binarize(gray, modes[mi], localMin, localMax, sums, range);
      var code = decodeBits(bits);
      if (code) return code;
    }
    return null;
  }

  function binarize(gray, half, localMin, localMax, sums, range) {
    var n = gray.length, bits = new Uint8Array(n);
    for (var i = 0; i < n; i++) {
      var span = localMax[i] - localMin[i];
      if (span <= range * 0.25) continue; // tidak ada tepi di sekitar: putih
      var t;
      if (half === 0) t = (localMin[i] + localMax[i]) / 2;
      else {
        var a = Math.max(0, i - half), b = Math.min(n, i + half + 1);
        t = (sums[b] - sums[a]) / (b - a);
      }
      bits[i] = gray[i] < t ? 1 : 0;
    }
    return bits;
  }

  function decodeBits(bits) {
    var n = bits.length, widths = [], firstDark = bits[0] === 1, len = 1, i;
    for (i = 1; i < n; i++) {
      if (bits[i] === bits[i - 1]) len++; else { widths.push(len); len = 1; }
    }
    widths.push(len);
    var r = decodeRuns(widths, firstDark);
    if (r) return r.code;
    // Barcode terbalik (HP dipegang terbalik): baca dari kanan.
    r = decodeRuns(widths.slice().reverse(), bits[n - 1] === 1);
    return r ? r.code : null;
  }

  // imageData (RGBA) -> kode. Membaca beberapa garis di tengah; hasil dihitung bila >= 2 garis setuju,
  // atau satu garis saja bila hanya itu yang terbaca (pemanggil tetap meminta konfirmasi dari frame berikutnya).
  function decodeImage(img, lines) {
    var w = img.width, h = img.height, data = img.data;
    lines = lines || 11;
    var votes = {}, best = null, bestVotes = 0;
    var gray = new Float32Array(w);
    for (var li = 0; li < lines; li++) {
      var y = Math.round(h * (0.2 + 0.6 * li / (lines - 1)));
      var row = y * w * 4;
      for (var x = 0; x < w; x++) {
        var o = row + x * 4;
        gray[x] = data[o] * 0.299 + data[o + 1] * 0.587 + data[o + 2] * 0.114;
      }
      var code = decodeLine(gray);
      if (code) {
        votes[code] = (votes[code] || 0) + 1;
        if (votes[code] > bestVotes) { bestVotes = votes[code]; best = code; }
      }
    }
    return best ? { code: best, votes: bestVotes } : null;
  }

  var api = { decodeLine: decodeLine, decodeImage: decodeImage, checkDigitOk: checkDigitOk };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.HPEan = api;
})(this);
