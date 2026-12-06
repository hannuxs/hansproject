/* Hitung stok buta: scan barang (kamera / pemindai USB) = tambah 1 pada barisnya.
   Pemindai USB mengetik barcode + Enter ke kolom yang sedang aktif; di sini barcode itu dikenali,
   angka di kolom dikembalikan, lalu barang yang benar ditambah 1. Enter biasa = pindah ke kolom berikutnya
   (bukan mengirim formulir tanpa sengaja). */
(function () {
  "use strict";
  var form = document.querySelector("[data-count-form]");
  if (!form) return;
  var inputs = Array.prototype.slice.call(form.querySelectorAll(".count-input"));
  var toastEl = document.querySelector("[data-toast]");
  var scan = window.HPScan;
  var MAX_LEN = 5; // jumlah hitungan wajar paling banyak 5 angka; lebih panjang = barcode

  function codeKey(code) {
    var k = String(code || "").replace(/\s+/g, "").toUpperCase();
    if (/^0\d{12}$/.test(k)) k = k.slice(1);
    return k;
  }
  var byCode = {};
  inputs.forEach(function (input) {
    var key = codeKey(input.getAttribute("data-code"));
    if (key) byCode[key] = input;
    input.setAttribute("data-good", input.value);
  });

  var toastTimer = 0;
  function toast(result) {
    if (!toastEl || !result) return;
    toastEl.textContent = result.text;
    toastEl.classList.toggle("is-bad", !result.ok);
    toastEl.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { toastEl.hidden = true; }, 3500);
  }

  function addOne(code) {
    var input = byCode[codeKey(code)];
    if (!input) return { ok: false, text: "Barcode " + code + " tidak ada di daftar hitung ini." };
    var n = (parseInt(input.value, 10) || 0) + 1;
    input.value = String(n);
    input.setAttribute("data-good", input.value);
    input.closest("tr").classList.add("is-counted");
    return { ok: true, text: input.getAttribute("data-name") + ": " + n };
  }

  inputs.forEach(function (input, i) {
    var lastKey = 0;
    input.addEventListener("keydown", function (ev) {
      if (ev.key.length === 1) {
        // Pemindai mengetik sangat cepat (< 60 ms per huruf). Awal rentetan = simpan angka sebelum barcode masuk.
        var now = Date.now();
        if (now - lastKey > 60) input.setAttribute("data-good", input.value);
        lastKey = now;
        return;
      }
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      var value = input.value.replace(/\s+/g, "");
      if (value.length > MAX_LEN) {
        var good = input.getAttribute("data-good") || "";
        var code = value.indexOf(good) === 0 ? value.slice(good.length) : value;
        input.value = good;
        toast(addOne(code));
        return;
      }
      var next = inputs[i + 1];
      if (next) next.focus();
    });
  });

  // Pemindai USB saat tidak ada kolom yang aktif.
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
      if (wedge.length >= 4) { ev.preventDefault(); toast(addOne(wedge)); }
      wedge = "";
    } else if (ev.key.length === 1) {
      wedge += ev.key;
    }
  });

  var btn = document.querySelector("[data-count-scan]");
  if (btn && scan && scan.hasCamera) {
    btn.hidden = false;
    btn.addEventListener("click", function () {
      scan.open({ title: "Scan barang yang dihitung", continuous: true, onCode: function (code) { return addOne(code); } });
    });
  }
})();
