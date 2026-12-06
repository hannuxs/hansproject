/* HANS Project — halaman /kasir/printer/: "Hubungkan printer" (sekali per perangkat).
   Kasir menjawab satu pertanyaan (Bluetooth / kabel / tidak tahu), lalu aplikasi mencoba cara yang cocok
   satu per satu: satu ketukan per cara (browser mewajibkan kasir memilih printernya sendiri), struk tes keluar,
   kasir menjawab "keluar?" Bila tidak, lanjut ke cara berikutnya. Semua percobaan tercatat di "Hasil percobaan". */
(function () {
  "use strict";
  var P = window.HPPrinter;
  var root = document.querySelector("[data-printer-app]");
  if (!root || !P) return;

  function $(sel) { return root.querySelector(sel); }
  function $$(sel) { return Array.prototype.slice.call(root.querySelectorAll(sel)); }
  var env = P.env, M = P.methods;
  var testUrl = root.getAttribute("data-test-url");
  var posUrl = root.getAttribute("data-pos-url");
  var defaultCols = parseInt(root.getAttribute("data-default-cols"), 10) || 32;

  function testBytes(method) {
    return P.fetchBytes(testUrl + "&cara=" + encodeURIComponent(M[method].label));
  }

  /* ---------- Perangkat & browser ---------- */
  var envEl = $("[data-env]"), notesEl = $("[data-env-notes]");
  function note(text) {
    var li = document.createElement("li");
    li.textContent = text;
    notesEl.appendChild(li);
    notesEl.hidden = false;
  }
  var usable = Object.keys(M).filter(function (m) { return M[m].ok; }).map(function (m) { return M[m].label; });
  envEl.textContent = env.device + " · " + env.browser + ". Cara cetak yang bisa dipakai: " + usable.join(", ") + ".";
  if (env.ios) {
    note("iPhone/iPad hanya bisa mencetak ke printer AirPrint lewat dialog cetak. Printer thermal Bluetooth belum bisa dipakai dari iPhone: pakai HP Android atau komputer.");
  } else if (!env.secure) {
    note("Alamat halaman ini tidak memakai https, jadi cetak langsung tidak tersedia. Buka kasir dari alamat resmi toko.");
  } else if (env.android && (env.samsung || env.firefox || !env.chrome)) {
    note("Pakai Google Chrome supaya bisa mencetak langsung ke printer Bluetooth atau kabel.");
  } else if (env.android && !env.serial) {
    note("Chrome Anda versi " + env.chrome + ". Perbarui Chrome di Play Store (minimal versi 138) supaya printer Bluetooth biasa bisa dipakai.");
  }
  if (env.ble && navigator.bluetooth.getAvailability) {
    navigator.bluetooth.getAvailability().then(function (on) {
      if (!on) note("Bluetooth di perangkat ini mati atau tidak ada. Nyalakan Bluetooth untuk printer tanpa kabel.");
    }, function () { /* abaikan */ });
  }

  /* ---------- Status printer tersimpan ---------- */
  var statusEl = $("[data-status]"), emptyEl = $("[data-empty]"), msgEl = $("[data-st-msg]");
  var setCols = $("[data-set-cols]"), setCopies = $("[data-set-copies]"), setAuto = $("[data-set-auto]");

  function msg(text, bad) {
    msgEl.textContent = text || "";
    msgEl.classList.toggle("is-error", !!bad);
    msgEl.hidden = !text;
  }

  function render() {
    var cfg = P.load();
    statusEl.hidden = !cfg;
    emptyEl.hidden = !!cfg;
    if (!cfg) return;
    var direct = P.isDirect(cfg);
    $("[data-st-method]").textContent = M[cfg.method].label + (M[cfg.method].ok ? "" : " (tidak didukung browser ini)");
    $("[data-st-name]").textContent = cfg.name || "-";
    $("[data-settings]").hidden = !direct;
    setCols.value = String(cfg.cols || defaultCols);
    setCopies.value = String(cfg.copies || 1);
    setAuto.checked = !!cfg.auto;
    var connRow = $("[data-st-conn-row]");
    connRow.hidden = !direct || cfg.method === "rawbt";
    if (!connRow.hidden) {
      $("[data-st-conn]").textContent = "Memeriksa…";
      P.warm().then(function (ok) {
        $("[data-st-conn]").textContent = ok ? "Siap" : "Tersambung saat mencetak (mungkin perlu memilih printer sekali)";
      });
    }
  }

  function onSetting() {
    var cfg = P.update({ cols: parseInt(setCols.value, 10), copies: parseInt(setCopies.value, 10), auto: setAuto.checked });
    msg(cfg ? "Tersimpan." : "Gagal menyimpan. Pastikan browser tidak dalam mode penyamaran.", !cfg);
  }
  [setCols, setCopies, setAuto].forEach(function (input) { input.addEventListener("change", onSetting); });

  $("[data-test-again]").addEventListener("click", function () {
    var cfg = P.load();
    if (!cfg) return;
    if (!P.isDirect(cfg)) { window.print(); return; }
    msg("Mencetak struk tes…");
    P.sendBytes(testBytes(cfg.method), { gesture: true }).then(function (name) {
      msg("Struk tes terkirim ke " + name + ".");
    }, function (err) { msg(P.explain(err, cfg.method), true); });
  });

  $("[data-forget]").addEventListener("click", function () {
    if (!window.confirm("Lupakan printer di perangkat ini? Struk akan dicetak lewat dialog cetak browser.")) return;
    P.forget();
    msg("");
    render();
  });

  /* ---------- Wizard ---------- */
  var wizard = $("[data-wizard]"), logWrap = $("[data-log-wrap]"), logEl = $("[data-log]");
  var tryErr = $("[data-try-error]"), goBtn = $("[data-try-go]");
  var wiz = { order: [], i: 0, method: "", conn: null, cols: defaultCols, adopted: false };

  function step(name) {
    $$("[data-step]").forEach(function (el) { el.hidden = el.getAttribute("data-step") !== name; });
    var h = wizard.querySelector('[data-step="' + name + '"] .pr-h');
    if (h) h.focus();
  }

  /* Satu baris per percobaan; hasilnya (berhasil / tidak keluar) memperbarui baris yang sama. */
  var lastLog = null;
  function log(method, state, text, update) {
    var li = update && lastLog ? lastLog : document.createElement("li");
    li.className = "is-" + state;
    li.textContent = "";
    var b = document.createElement("b");
    b.textContent = M[method].label + ": ";
    li.appendChild(b);
    li.appendChild(document.createTextNode(text));
    li.setAttribute("data-m", method);
    if (!li.parentNode) logEl.appendChild(li);
    lastLog = li;
    logWrap.hidden = false;
  }

  function closeTemp() {
    if (wiz.conn && !wiz.adopted && wiz.conn.close) wiz.conn.close();
    wiz.conn = null; wiz.method = "";
  }

  function start() {
    closeTemp();
    wiz.adopted = false;
    logEl.textContent = "";
    lastLog = null;
    logWrap.hidden = true;
    statusEl.hidden = true;
    emptyEl.hidden = true;
    wizard.hidden = false;
    msg("");
    if (env.ios) { wiz.order = P.plan(""); tryMethod(0); }
    else step("ask");
    wizard.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  $$("[data-start]").forEach(function (b) { b.addEventListener("click", start); });

  $$("[data-kind]").forEach(function (b) {
    b.addEventListener("click", function () {
      wiz.order = P.plan(b.getAttribute("data-kind"));
      tryMethod(0);
    });
  });

  function tryMethod(i) {
    wiz.i = i;
    if (i >= wiz.order.length) { step("fail"); return; }
    var m = wiz.order[i];
    $("[data-try-count]").textContent = "Cara " + (i + 1) + " dari " + wiz.order.length;
    $("[data-try-label]").textContent = M[m].label;
    $("[data-try-help]").textContent = M[m].help;
    $("[data-try-go-label]").textContent = m === "dialog" ? "Buka dialog cetak" : m === "rawbt" ? "Cetak tes lewat RawBT" : "Cari printer & cetak tes";
    $("[data-try-skip]").hidden = wiz.order.length === 1;
    tryErr.hidden = true;
    step("try");
  }

  function printTest() {
    var m = wiz.order[wiz.i];
    if (m === "dialog") { window.print(); return Promise.resolve(); }
    return testBytes(m).then(function (bytes) { return wiz.conn.send(bytes); });
  }

  goBtn.addEventListener("click", function () {
    var m = wiz.order[wiz.i];
    goBtn.disabled = true;
    tryErr.hidden = true;
    // Jendela pilih perangkat harus dibuka langsung dari ketukan ini.
    var picking = m === "dialog" ? Promise.resolve(null)
      : wiz.conn && wiz.method === m ? Promise.resolve(wiz.conn) : P.pick(m);
    picking.then(function (conn) {
      if (conn && wiz.conn && wiz.conn !== conn) closeTemp();
      wiz.conn = conn; wiz.method = m;
      return printTest();
    }).then(function () {
      goBtn.disabled = false;
      log(m, "wait", m === "dialog" ? "dialog cetak dibuka" : "struk tes dikirim ke " + wiz.conn.name);
      step("confirm");
    }, function (err) {
      goBtn.disabled = false;
      var text = P.explain(err, m);
      tryErr.textContent = text;
      tryErr.hidden = false;
      log(m, "bad", text);
    });
  });

  $("[data-try-skip]").addEventListener("click", function () {
    var m = wiz.order[wiz.i];
    if (!lastLog || lastLog.getAttribute("data-m") !== m) log(m, "skip", "dilewati");
    closeTemp();
    tryMethod(wiz.i + 1);
  });

  $("[data-retry]").addEventListener("click", function () {
    var m = wiz.order[wiz.i];
    printTest().then(null, function (err) {
      log(m, "bad", P.explain(err, m), true);
      tryErr.textContent = P.explain(err, m);
      tryErr.hidden = false;
      step("try");
    });
  });

  $("[data-no]").addEventListener("click", function () {
    log(wiz.order[wiz.i], "bad", "struk tidak keluar atau berantakan", true);
    closeTemp();
    tryMethod(wiz.i + 1);
  });

  $("[data-yes]").addEventListener("click", function () {
    var m = wiz.order[wiz.i];
    log(m, "ok", "berhasil, struk tes keluar", true);
    if (m === "dialog") { finish(); return; }
    step("width");
  });

  $$("[data-cols]").forEach(function (b) {
    b.addEventListener("click", function () {
      wiz.cols = parseInt(b.getAttribute("data-cols"), 10) || defaultCols;
      finish();
    });
  });

  function finish() {
    var m = wiz.order[wiz.i];
    var direct = M[m].direct;
    $("[data-fin-summary]").textContent = direct
      ? "Struk akan dicetak langsung lewat " + M[m].label + (wiz.conn ? " (" + wiz.conn.name + ")" : "") + ", kertas " + (wiz.cols === 32 ? "58" : "80") + " mm."
      : "Struk dicetak lewat dialog cetak browser. Pilih printer struk di dialog setiap mencetak.";
    $("[data-fin-auto-row]").hidden = !direct;
    step("finish");
  }

  $$("[data-fin-save]").forEach(function (b) {
    b.addEventListener("click", function () {
      var m = wiz.order[wiz.i];
      var direct = M[m].direct;
      var cfg = {
        method: m,
        name: wiz.conn ? wiz.conn.name : M[m].label,
        info: wiz.conn ? wiz.conn.info : {},
        cols: direct ? wiz.cols : defaultCols,
        auto: direct && $("[data-fin-auto]").checked,
        copies: 1,
        at: new Date().toISOString()
      };
      if (!P.adopt(cfg, wiz.conn)) {
        window.alert("Gagal menyimpan pengaturan. Pastikan browser tidak dalam mode penyamaran.");
        return;
      }
      wiz.adopted = true;
      if (b.getAttribute("data-fin-save") === "kasir") { window.location.href = posUrl; return; }
      wizard.hidden = true;
      render();
      msg("Printer tersimpan.");
      statusEl.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

  $("[data-restart]").addEventListener("click", start);
  $("[data-cancel]").addEventListener("click", function () {
    closeTemp();
    wizard.hidden = true;
    render();
  });

  render();
})();
