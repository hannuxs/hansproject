/* HANS Project — layar kasir (subdomain toko /kasir/).
   - Data barang ada di <script type="application/json" id="pos-data"> (tanpa request tambahan).
   - Harga & total di layar hanya tampilan: server SELALU menghitung ulang dari database.
   - Setiap transaksi punya kode unik (key). Bila internet putus saat menekan Bayar lalu dicoba lagi,
     server mengenali kode yang sama, jadi transaksi tidak tercatat dua kali.
   - Keranjang disimpan sementara di sessionStorage supaya tidak hilang bila halaman termuat ulang.
   - Diskon di atas batas toko: kasir memilih alasan (satu ketukan), transaksi LANGSUNG tersimpan,
     pemilik menyetujui belakangan. Antrian tidak pernah menunggu pemilik.
   - Angka stok tidak dikirim ke layar kasir (hitung stok buta); hanya tanda "habis" / "sedikit".
   - Printer (printer.js, diatur di /kasir/printer/): struk dicetak langsung, bisa otomatis setelah bayar.
     Transaksi SUDAH tersimpan sebelum mencetak; printer bermasalah tidak pernah menahan antrian. */
(function () {
  "use strict";

  /* Konfirmasi untuk <form data-confirm="..."> (mis. tombol Keluar) */
  document.addEventListener("submit", function (ev) {
    var msg = ev.target.getAttribute && ev.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) ev.preventDefault();
  });

  var app = document.querySelector("[data-pos-app]");
  if (!app) return;
  var dataEl = document.getElementById("pos-data");
  var data = JSON.parse(dataEl.textContent);
  var tokenEl = app.querySelector("input[name=csrfmiddlewaretoken]");
  var STORE_KEY = "hp-kasir:" + location.host + ":" + (app.getAttribute("data-cashier") || "");
  var MAX_SHOWN = 240;

  // Barcode/kode -> barang. UPC-A (12 angka) dan EAN-13 berawalan 0 dianggap sama (scanner berbeda-beda).
  function codeKey(code) {
    var k = String(code || "").replace(/\s+/g, "").toUpperCase();
    if (/^0\d{12}$/.test(k)) k = k.slice(1);
    return k;
  }
  var byId = {}, byCode = {};
  data.products.forEach(function (p) {
    byId[p.id] = p;
    if (p.k) byCode[codeKey(p.k)] = p;
  });

  function $(sel) { return app.querySelector(sel); }
  function rupiah(n) { return "Rp" + Math.round(n || 0).toString().replace(/\B(?=(\d{3})+(?!\d))/g, "."); }
  function digits(v) { var d = String(v || "").replace(/\D/g, ""); return d ? parseInt(d.slice(0, 10), 10) : 0; }
  function newKey() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    var a = new Uint8Array(16); (window.crypto || window.msCrypto).getRandomValues(a);
    return Array.prototype.map.call(a, function (b) { return ("0" + b.toString(16)).slice(-2); }).join("");
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  var ui = {
    search: $("[data-search]"), cats: $("[data-cats]"), grid: $("[data-grid]"), gridEmpty: $("[data-grid-empty]"),
    gridMore: $("[data-grid-more]"), panel: $("[data-cart-panel]"), lines: $("[data-lines]"), cartEmpty: $("[data-cart-empty]"),
    clear: $("[data-clear]"), subtotal: $("[data-subtotal]"), discType: $("[data-disc-type]"), discValue: $("[data-disc-value]"),
    discRow: $("[data-disc-row]"), discount: $("[data-discount]"), total: $("[data-total]"), cash: $("[data-cash]"),
    paid: $("[data-paid]"), quick: $("[data-quick]"), change: $("[data-change]"), error: $("[data-error]"), pay: $("[data-pay]"),
    barCount: $("[data-bar-count]"), barTotal: $("[data-bar-total]"), openCart: $("[data-open-cart]"), closeCart: $("[data-close-cart]"),
    done: $("[data-done]"), doneNumber: $("[data-done-number]"), doneTotal: $("[data-done-total]"), donePaid: $("[data-done-paid]"),
    doneMethod: $("[data-done-method]"), doneChange: $("[data-done-change]"), doneReceipt: $("[data-done-receipt]"), newSale: $("[data-new]"),
    discReason: $("[data-disc-reason]"), discReasonSel: $("[data-disc-reason-select]"), discReasonText: $("[data-disc-reason-text]"),
    doneApproval: $("[data-done-approval]"), donePrint: $("[data-done-print]"), doneReceiptLabel: $("[data-done-receipt-label]"),
    doneBrowserRow: $("[data-done-browser-row]"), doneBrowser: $("[data-done-browser]"), doneSetup: $("[data-done-setup]")
  };
  var printer = window.HPPrinter || null;
  var DISC_LIMIT = data.disc_limit || 100;
  if (ui.discReasonSel) {
    (data.disc_reasons || []).concat(["Lainnya…"]).forEach(function (r, i, all) {
      var o = el("option", "", r);
      o.value = i === all.length - 1 ? "lainnya" : r;
      ui.discReasonSel.appendChild(o);
    });
  }

  /* ---------- Keadaan ---------- */
  var state = { cart: [], key: newKey(), category: 0, query: "", sending: false };

  function save() {
    try { sessionStorage.setItem(STORE_KEY, JSON.stringify({ cart: state.cart, key: state.key })); } catch (e) { /* abaikan */ }
  }
  function restore() {
    try {
      var saved = JSON.parse(sessionStorage.getItem(STORE_KEY) || "null");
      if (saved && Array.isArray(saved.cart)) {
        state.cart = saved.cart.filter(function (l) { return byId[l.id] && l.qty > 0; });
        if (saved.key && state.cart.length) state.key = saved.key;
      }
    } catch (e) { /* abaikan */ }
  }

  function lineOf(id) {
    for (var i = 0; i < state.cart.length; i++) if (state.cart[i].id === id) return state.cart[i];
    return null;
  }
  function setQty(id, qty) {
    qty = Math.max(0, Math.min(9999, qty));
    var line = lineOf(id);
    if (!line && qty > 0) state.cart.push({ id: id, qty: qty });
    else if (line && qty === 0) state.cart = state.cart.filter(function (l) { return l.id !== id; });
    else if (line) line.qty = qty;
    hideError();
    save();
    renderCart();
    renderGridBadges(id);
  }

  function totals() {
    var subtotal = 0, count = 0;
    state.cart.forEach(function (l) { subtotal += byId[l.id].p * l.qty; count += l.qty; });
    var type = ui.discType.value, value = digits(ui.discValue.value), discount = 0;
    if (type === "rp") discount = Math.min(value, subtotal);
    if (type === "persen") { value = Math.min(value, 100); discount = Math.floor(subtotal * value / 100); }
    var needsReason = discount > 0 && discount * 100 >= subtotal * DISC_LIMIT;
    return { subtotal: subtotal, count: count, discount: discount, total: subtotal - discount, type: type, value: value,
             needsReason: needsReason };
  }
  function discountReason() {
    if (!ui.discReasonSel) return "";
    var v = ui.discReasonSel.value;
    if (v === "lainnya") return ui.discReasonText.value.replace(/\s+/g, " ").trim().slice(0, 120);
    return v;
  }
  function method() {
    var checked = app.querySelector("input[name=pos-method]:checked");
    return checked ? checked.value : "tunai";
  }

  /* ---------- Katalog ---------- */
  function renderCats() {
    if (!data.categories.length) { ui.cats.hidden = true; return; }
    var all = [{ id: 0, n: "Semua" }].concat(data.categories);
    if (data.products.some(function (p) { return !p.c; })) all.push({ id: -1, n: "Lainnya" });
    all.forEach(function (c) {
      var b = el("button", "pos-cat", c.n);
      b.type = "button";
      b.setAttribute("aria-pressed", c.id === state.category ? "true" : "false");
      b.addEventListener("click", function () {
        state.category = c.id;
        Array.prototype.forEach.call(ui.cats.children, function (x) { x.setAttribute("aria-pressed", "false"); });
        b.setAttribute("aria-pressed", "true");
        renderGrid();
      });
      ui.cats.appendChild(b);
    });
  }

  function matches(p) {
    if (state.category > 0 && p.c !== state.category) return false;
    if (state.category === -1 && p.c) return false;
    if (!state.query) return true;
    return p.n.toLowerCase().indexOf(state.query) !== -1 || (p.k && p.k.toLowerCase() === state.query);
  }

  // Daftar barang digambar bertahap: 48 barang pertama langsung tampil, sisanya menyusul per frame.
  // Layar kasir cepat siap & pencarian cepat menanggapi di HP murah, tanpa beban tambahan saat barang diketuk.
  var FIRST_BATCH = 48, NEXT_BATCH = 64, gridToken = 0;
  function itemButton(p) {
    var b = el("button", "pos-item");
    b.type = "button";
    b.setAttribute("data-id", p.id);
    b.appendChild(el("span", "pos-item-name", p.n));
    b.appendChild(el("span", "pos-item-price", rupiah(p.p)));
    if (p.x || p.l) {
      b.appendChild(el("span", "pos-item-stock" + (p.x ? " is-out" : " is-low"), p.x ? "Stok tercatat habis" : "Sisa sedikit"));
    }
    var badge = el("span", "pos-item-qty");
    badge.setAttribute("aria-hidden", "true");
    b.appendChild(badge);
    renderGridBadge(b);
    return b;
  }
  function appendItems(list, from, to) {
    var frag = document.createDocumentFragment();
    for (var i = from; i < to; i++) frag.appendChild(itemButton(list[i]));
    ui.grid.appendChild(frag);
  }
  function renderGrid() {
    var found = data.products.filter(matches);
    var list = found.slice(0, MAX_SHOWN);
    var token = ++gridToken;
    ui.grid.textContent = "";
    appendItems(list, 0, Math.min(FIRST_BATCH, list.length));
    var next = function (from) {
      if (token !== gridToken || from >= list.length) return;
      appendItems(list, from, Math.min(from + NEXT_BATCH, list.length));
      requestAnimationFrame(function () { setTimeout(function () { next(from + NEXT_BATCH); }, 0); });
    };
    if (list.length > FIRST_BATCH) requestAnimationFrame(function () { setTimeout(function () { next(FIRST_BATCH); }, 0); });
    ui.gridEmpty.hidden = list.length > 0;
    ui.gridMore.hidden = found.length <= MAX_SHOWN;
  }

  // Animasi kecil saat barang diketuk. Web Animations berjalan di compositor (tanpa memaksa hitung ulang
  // tata letak seperti trik offsetWidth), jadi tetap mulus di HP murah.
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function bump(b) {
    if (reduceMotion) return;
    if (b.animate) {
      b.animate([{ transform: "scale(1)" }, { transform: "scale(0.95)" }, { transform: "scale(1)" }], { duration: 250, easing: "ease-out" });
    } else {
      b.classList.remove("bump"); void b.offsetWidth; b.classList.add("bump");
    }
  }

  function renderGridBadge(b) {
    var line = lineOf(parseInt(b.getAttribute("data-id"), 10));
    var badge = b.lastChild;
    badge.textContent = line ? line.qty : "";
    b.classList.toggle("in-cart", !!line);
    b.setAttribute("aria-label", b.firstChild.textContent + ", " + b.children[1].textContent +
      (b.children.length > 3 ? ", " + b.children[2].textContent : "") + (line ? ", di keranjang " + line.qty : ""));
  }
  // Tanpa id: semua tombol (setelah daftar digambar ulang). Dengan id: hanya tombol barang itu, supaya
  // setiap ketukan tetap ringan di HP murah walau ada ratusan barang.
  function renderGridBadges(id) {
    if (id !== undefined) {
      var one = ui.grid.querySelector('.pos-item[data-id="' + id + '"]');
      if (one) renderGridBadge(one);
      return;
    }
    Array.prototype.forEach.call(ui.grid.children, renderGridBadge);
  }

  ui.grid.addEventListener("click", function (ev) {
    var b = ev.target.closest(".pos-item");
    if (!b) return;
    var id = parseInt(b.getAttribute("data-id"), 10);
    var line = lineOf(id);
    setQty(id, (line ? line.qty : 0) + 1);
    bump(b);
  });

  ui.search.addEventListener("input", function () {
    state.query = ui.search.value.trim().toLowerCase();
    renderGrid();
  });
  ui.search.addEventListener("keydown", function (ev) {
    // Scanner barcode USB/Bluetooth mengetik kode lalu Enter: langsung masukkan ke keranjang.
    if (ev.key !== "Enter") return;
    ev.preventDefault();
    var raw = ui.search.value.trim();
    if (!raw) return;
    var p = byCode[codeKey(raw)];
    if (!p) {
      var list = data.products.filter(matches);
      if (list.length === 1) p = list[0];
    }
    if (p) {
      toast(addProduct(p));
      ui.search.value = ""; state.query = ""; renderGrid();
    } else if (/^[0-9]{6,}$/.test(raw)) {
      toast({ ok: false, text: "Barcode " + raw + " belum terdaftar. Pemilik toko bisa menambahkannya di menu Barang." });
      ui.search.select();
    }
  });

  /* ---------- Barcode: kamera, scanner USB, pesan singkat ---------- */
  var toastEl = $("[data-toast]"), toastTimer = 0;
  function toast(result) {
    if (!toastEl || !result) return;
    toastEl.textContent = result.text;
    toastEl.classList.toggle("is-bad", !result.ok);
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.hidden = true; }, result.ok ? 2500 : 5000);
  }
  function addProduct(p) {
    var line = lineOf(p.id), qty = (line ? line.qty : 0) + 1;
    setQty(p.id, qty);
    var text = p.n + " +1 (jumlah " + qty + ") · " + rupiah(p.p);
    if (p.x) text += " · stok tercatat habis, beri tahu pemilik";
    return { ok: true, text: text };
  }
  function addByCode(code) {
    var p = byCode[codeKey(code)];
    if (!p) return { ok: false, text: "Barcode " + code + " belum terdaftar di toko ini." };
    return addProduct(p);
  }

  var scanBtn = $("[data-scan]");
  if (scanBtn) {
    if (!window.HPScan) scanBtn.hidden = true;
    scanBtn.addEventListener("click", function () {
      if (!window.HPScan) return;
      window.HPScan.open({
        title: "Scan barang",
        continuous: true,
        onCode: function (code) { var r = addByCode(code); toast(r); return r; },
        onClose: function () { ui.search.focus(); }
      });
    });
  }

  // Scanner USB/Bluetooth saat kursor TIDAK di kolom isian: huruf datang sangat cepat (< 50 ms) lalu Enter.
  var wedge = "", wedgeAt = 0;
  document.addEventListener("keydown", function (ev) {
    var t = ev.target;
    if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
    if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
    if (document.querySelector("dialog[open]")) return;
    var now = Date.now();
    if (now - wedgeAt > 80) wedge = "";
    wedgeAt = now;
    if (ev.key === "Enter") {
      if (wedge.length >= 4) { ev.preventDefault(); toast(addByCode(wedge)); }
      wedge = "";
    } else if (ev.key.length === 1) {
      wedge += ev.key;
    }
  });

  /* ---------- Keranjang ---------- */
  function renderCart() {
    var t = totals();
    ui.lines.textContent = "";
    var frag = document.createDocumentFragment();
    state.cart.forEach(function (l) {
      var p = byId[l.id];
      var li = el("li", "pos-line");
      var info = el("div", "pos-line-info");
      info.appendChild(el("b", "", p.n));
      info.appendChild(el("span", "muted", rupiah(p.p) + " × " + l.qty));
      li.appendChild(info);
      var ctr = el("div", "pos-qty");
      var minus = el("button", "pos-qty-btn", "−"); minus.type = "button"; minus.setAttribute("aria-label", "Kurangi " + p.n);
      minus.addEventListener("click", function () { setQty(l.id, l.qty - 1); });
      var input = el("input", "pos-qty-input"); input.type = "text"; input.inputMode = "numeric"; input.value = l.qty;
      input.setAttribute("aria-label", "Jumlah " + p.n);
      input.addEventListener("change", function () { setQty(l.id, digits(input.value)); });
      var plus = el("button", "pos-qty-btn", "+"); plus.type = "button"; plus.setAttribute("aria-label", "Tambah " + p.n);
      plus.addEventListener("click", function () { setQty(l.id, l.qty + 1); });
      ctr.appendChild(minus); ctr.appendChild(input); ctr.appendChild(plus);
      li.appendChild(ctr);
      li.appendChild(el("b", "pos-line-total", rupiah(p.p * l.qty)));
      frag.appendChild(li);
    });
    ui.lines.appendChild(frag);
    ui.cartEmpty.hidden = state.cart.length > 0;
    ui.clear.hidden = state.cart.length === 0;
    renderTotals(t);
  }

  function renderTotals(t) {
    t = t || totals();
    ui.subtotal.textContent = rupiah(t.subtotal);
    ui.discRow.hidden = t.discount === 0;
    ui.discount.textContent = "−" + rupiah(t.discount);
    ui.total.textContent = rupiah(t.total);
    ui.barCount.textContent = t.count + " barang";
    ui.barTotal.textContent = rupiah(t.total);
    var cash = method() === "tunai";
    ui.cash.hidden = !cash;
    var paid = digits(ui.paid.value);
    var short = cash && paid < t.total;
    ui.change.textContent = cash && paid >= t.total ? rupiah(paid - t.total) : "–";
    if (ui.discReason) {
      ui.discReason.hidden = !t.needsReason;
      ui.discReasonText.hidden = !t.needsReason || ui.discReasonSel.value !== "lainnya";
    }
    var noReason = t.needsReason && !discountReason();
    ui.pay.disabled = state.sending || !state.cart.length || short || noReason;
    ui.pay.textContent = !state.cart.length ? "Keranjang kosong" : noReason ? "Pilih alasan diskon" : short ? "Isi uang diterima"
      : "Selesaikan pembayaran " + rupiah(t.total);
    renderQuick(t.total);
  }

  var lastQuickTotal = -1;
  function renderQuick(total) {
    if (total === lastQuickTotal) return;
    lastQuickTotal = total;
    ui.quick.textContent = "";
    if (!total) return;
    var options = [total];
    [5000, 10000, 20000, 50000, 100000].forEach(function (step) {
      var v = Math.ceil(total / step) * step;
      if (v > total && options.indexOf(v) === -1) options.push(v);
    });
    options.sort(function (a, b) { return a - b; }).slice(0, 5).forEach(function (v, i) {
      var b = el("button", "pos-chip", i === 0 ? "Uang pas" : rupiah(v));
      b.type = "button";
      b.addEventListener("click", function () { ui.paid.value = v.toLocaleString("id-ID"); renderTotals(); });
      ui.quick.appendChild(b);
    });
  }

  function formatMoneyInput(input) {
    var v = digits(input.value);
    input.value = v ? v.toLocaleString("id-ID") : "";
  }

  ui.clear.addEventListener("click", function () {
    if (!window.confirm("Kosongkan keranjang?")) return;
    state.cart = []; save(); renderCart(); renderGridBadges();
  });
  ui.discType.addEventListener("change", function () {
    ui.discValue.hidden = !ui.discType.value;
    ui.discValue.placeholder = ui.discType.value === "persen" ? "Contoh: 10" : "Contoh: 5.000";
    if (!ui.discType.value) ui.discValue.value = "";
    else ui.discValue.focus();
    renderTotals();
  });
  ui.discValue.addEventListener("input", function () {
    if (ui.discType.value === "rp") formatMoneyInput(ui.discValue);
    renderTotals();
  });
  ui.paid.addEventListener("input", function () { formatMoneyInput(ui.paid); renderTotals(); });
  if (ui.discReasonSel) {
    ui.discReasonSel.addEventListener("change", function () {
      renderTotals();
      if (ui.discReasonSel.value === "lainnya") ui.discReasonText.focus();
    });
    ui.discReasonText.addEventListener("input", function () { renderTotals(); });
  }
  Array.prototype.forEach.call(app.querySelectorAll("input[name=pos-method]"), function (r) {
    r.addEventListener("change", function () { renderTotals(); if (method() === "tunai") ui.paid.focus(); });
  });

  /* Panel keranjang di HP */
  function openCart(open) {
    app.classList.toggle("cart-open", open);
    if (open) ui.panel.focus();
  }
  ui.openCart.addEventListener("click", function () { openCart(true); });
  ui.closeCart.addEventListener("click", function () { openCart(false); });
  document.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && !ui.done.open) openCart(false); });

  /* ---------- Bayar ---------- */
  function showError(msg) { ui.error.textContent = msg; ui.error.hidden = false; }
  function hideError() { ui.error.hidden = true; }

  ui.pay.addEventListener("click", function () {
    if (state.sending || !state.cart.length) return;
    var t = totals();
    if (t.type === "rp" && digits(ui.discValue.value) > t.subtotal) { showError("Diskon lebih besar dari total belanja."); return; }
    var payload = {
      key: state.key,
      items: state.cart.map(function (l) { return { id: l.id, qty: l.qty }; }),
      discount_type: t.discount ? t.type : "",
      discount_value: t.discount ? t.value : 0,
      discount_reason: t.needsReason ? discountReason() : "",
      method: method(),
      paid: method() === "tunai" ? digits(ui.paid.value) : t.total
    };
    state.sending = true;
    hideError();
    renderTotals(t);
    ui.pay.textContent = "Menyimpan…";
    fetch(data.pay_url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "Accept": "application/json", "X-CSRFToken": tokenEl ? tokenEl.value : "" },
      body: JSON.stringify(payload)
    }).then(function (res) {
      return res.json().catch(function () { return { ok: false, error: "Server sedang bermasalah (" + res.status + "). Coba lagi." }; });
    }).then(function (body) {
      state.sending = false;
      if (body.ok) { body.sale.duplicate = body.duplicate; finish(body.sale); return; }
      if (body.login) { window.location.reload(); return; }
      showError(body.error || "Transaksi gagal disimpan. Coba lagi.");
      renderTotals();
    }).catch(function () {
      state.sending = false;
      // Kode transaksi tetap sama: aman untuk menekan Bayar lagi.
      showError("Internet terputus. Periksa koneksi, lalu tekan tombol bayar lagi. Transaksi tidak akan tercatat dua kali.");
      renderTotals();
    });
  });

  function finish(sale) {
    ui.doneNumber.textContent = sale.number;
    ui.doneTotal.textContent = rupiah(sale.total);
    ui.donePaid.textContent = rupiah(sale.paid);
    ui.doneMethod.textContent = sale.method;
    ui.doneChange.textContent = rupiah(sale.change);
    ui.doneReceipt.href = sale.receipt_url + "?cetak=1";
    if (ui.doneApproval) ui.doneApproval.hidden = !sale.approval;
    var cfg = printer ? printer.load() : null;
    var direct = !!(cfg && printer.isDirect(cfg));
    lastEscpos = direct ? sale.escpos_url : "";
    ui.doneBrowser.href = sale.receipt_url + "?cetak=1";
    ui.doneBrowserRow.hidden = true;
    ui.doneSetup.hidden = !!cfg;
    ui.doneReceiptLabel.textContent = direct && cfg.auto ? "Cetak ulang struk" : "Cetak struk";
    printStatus("");
    state.cart = []; state.key = newKey();
    ui.paid.value = ""; ui.discType.value = ""; ui.discValue.value = ""; ui.discValue.hidden = true;
    if (ui.discReasonSel) { ui.discReasonSel.value = ""; ui.discReasonText.value = ""; }
    var cashRadio = app.querySelector("input[name=pos-method][value=tunai]");
    if (cashRadio) cashRadio.checked = true;
    save();
    openCart(false);
    renderCart();
    renderGridBadges();
    if (stampForm) stampReset(sale);
    ui.done.showModal();
    if (direct && cfg.auto) directPrint(true);   // masih dalam ketukan "Bayar"
  }

  /* ---------- Cetak langsung ke printer ---------- */
  var lastEscpos = "";
  function printStatus(text, kind) {
    ui.donePrint.textContent = text;
    ui.donePrint.className = "pos-print-status" + (kind ? " is-" + kind : "");
    ui.donePrint.hidden = !text;
  }
  function directPrint(gesture) {
    if (!lastEscpos) return;
    printStatus("Mencetak struk…", "busy");
    ui.doneBrowserRow.hidden = true;
    printer.printReceipt(lastEscpos, { gesture: gesture }).then(function (name) {
      printStatus(name === "RawBT" ? "Struk dikirim ke aplikasi RawBT." : "Struk terkirim ke printer.", "ok");
    }, function (err) {
      printStatus(printer.explain(err, (printer.load() || {}).method), "bad");
      ui.doneBrowserRow.hidden = false;
    });
  }
  ui.doneReceipt.addEventListener("click", function (ev) {
    if (!lastEscpos) return;   // tanpa printer langsung: buka struk & dialog cetak browser seperti biasa
    ev.preventDefault();
    directPrint(true);
  });

  /* ---------- Kartu stempel (dialog "Transaksi berhasil") ----------
     Kasir mengetik nomor HP pelanggan -> 1 stempel untuk struk ini (server menolak bila struk sudah diberi stempel). */
  var stampForm = data.stamp ? $("[data-stamp-form]") : null;
  var stampSale = null;
  if (stampForm) {
    var stampPhone = $("[data-stamp-phone]"), stampSubmit = $("[data-stamp-submit]");
    var stampResult = $("[data-stamp-result]"), stampRedeem = $("[data-stamp-redeem]");
    var stampBusy = false;

    var stampShow = function (text, bad) {
      stampResult.textContent = text;
      stampResult.classList.toggle("is-error", !!bad);
      stampResult.hidden = !text;
    };
    var stampCard = function (card) {
      if (!card) { stampRedeem.hidden = true; return ""; }
      stampRedeem.hidden = !card.full;
      stampRedeem.textContent = "Tukar hadiah: " + card.reward;
      return card.stamps + "/" + card.required + " stempel. " +
        (card.full ? "Kartu penuh, hadiah siap ditukar!" : "Kurang " + card.left + " lagi.");
    };
    var stampPost = function (action) {
      if (stampBusy) return;
      var phone = stampPhone.value.trim();
      if (!phone) { stampShow("Isi nomor HP pelanggan dulu.", true); stampPhone.focus(); return; }
      stampBusy = true;
      stampSubmit.disabled = true; stampRedeem.disabled = true;
      fetch(data.stamp.url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "Accept": "application/json", "X-CSRFToken": tokenEl ? tokenEl.value : "" },
        body: JSON.stringify({ action: action, phone: phone, sale: stampSale })
      }).then(function (res) {
        return res.json().catch(function () { return { ok: false, error: "Server sedang bermasalah (" + res.status + ")." }; });
      }).then(function (body) {
        stampBusy = false; stampRedeem.disabled = false;
        if (body.login) { window.location.reload(); return; }
        if (!body.ok) { stampSubmit.disabled = false; stampShow(body.error || "Gagal. Coba lagi.", true); return; }
        if (action === "tambah") stampSubmit.textContent = "Diberikan"; else stampSubmit.disabled = false;
        stampShow((body.message ? body.message + " " : "") + stampCard(body.card), false);
      }).catch(function () {
        stampBusy = false; stampSubmit.disabled = false; stampRedeem.disabled = false;
        stampShow("Internet terputus. Coba lagi.", true);
      });
    };
    stampForm.addEventListener("submit", function (ev) { ev.preventDefault(); stampPost("tambah"); });
    stampRedeem.addEventListener("click", function () {
      if (window.confirm("Tukar hadiah \"" + data.stamp.reward + "\" sekarang? Stempel berkurang " + data.stamp.required + ".")) stampPost("tukar");
    });
    var stampReset = function (sale) {
      stampSale = sale.id || null;
      stampPhone.value = ""; stampSubmit.disabled = false; stampSubmit.textContent = "+1 stempel";
      stampRedeem.hidden = true; stampShow("");
    };
  }

  /* Dialog ditutup (tombol "Transaksi baru", Esc, atau tombol kembali HP): siap transaksi berikutnya. */
  ui.done.addEventListener("close", function () { ui.search.focus(); });

  /* ---------- Mulai ---------- */
  if (printer) printer.warm();   // sambung ulang printer diam-diam (tanpa jendela pilih perangkat)
  restore();
  renderCats();
  renderGrid();
  renderCart();
  app.classList.add("ready");
})();
