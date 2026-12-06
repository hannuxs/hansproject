/* Struk: tombol "Cetak struk" dan cetak otomatis bila dibuka dengan ?cetak=1 (dari layar kasir).
   Di kasir, bila perangkat ini punya printer langsung (printer.js), struk dikirim langsung ke printer;
   dialog cetak browser tetap ada di tombol "Dialog cetak". */
(function () {
  "use strict";
  var btn = document.querySelector("[data-print]");
  var browserBtn = document.querySelector("[data-print-browser]");
  var statusEl = document.querySelector("[data-print-status]");
  var setup = document.querySelector("[data-print-setup]");
  var P = window.HPPrinter;
  var url = document.body.getAttribute("data-escpos");
  var direct = !!(P && url && P.isDirect());
  var auto = /[?&]cetak=1(?:&|$)/.test(location.search);

  function status(text, bad) {
    statusEl.textContent = text;
    statusEl.classList.toggle("is-error", !!bad);
    statusEl.hidden = !text;
  }
  function printDirect(gesture) {
    status("Mencetak struk…");
    P.printReceipt(url, { gesture: gesture }).then(function (name) {
      status(name === "RawBT" ? "Struk dikirim ke aplikasi RawBT." : "Struk terkirim ke printer.");
    }, function (err) { status(P.explain(err, (P.load() || {}).method), true); });
  }

  if (direct) {
    btn.textContent = "Cetak ke printer";
    btn.addEventListener("click", function () { printDirect(true); });
    browserBtn.hidden = false;
    browserBtn.addEventListener("click", function () { window.print(); });
    if (auto) printDirect(false);
    return;
  }
  if (setup && P && !P.load()) setup.hidden = false;
  if (btn) btn.addEventListener("click", function () { window.print(); });
  if (auto) {
    window.addEventListener("load", function () { setTimeout(function () { window.print(); }, 250); });
  }
})();
