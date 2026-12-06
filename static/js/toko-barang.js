/* Halaman Barang pemilik toko: scan barcode dengan kamera, pilih semua untuk cetak label.
   - [data-scan-open="<url cari>"]: scan -> buka barang yang sudah ada / formulir barang baru berisi barcode itu.
     data-scan-auto: langsung dibuka (setelah "Simpan & scan lagi").
   - [data-barcode-scan]: scan -> isi kolom barcode di formulir barang. */
(function () {
  "use strict";
  var scan = window.HPScan;

  var opener = document.querySelector("[data-scan-open]");
  if (opener && scan && scan.hasCamera) {
    opener.hidden = false;
    var go = function () {
      scan.open({
        title: "Scan barcode barang",
        onCode: function (code) {
          window.location.href = opener.getAttribute("data-scan-open") + "?kode=" + encodeURIComponent(code);
          return { ok: true, text: "Barcode " + code + " terbaca. Membuka barang…" };
        }
      });
    };
    opener.addEventListener("click", go);
    if (opener.hasAttribute("data-scan-auto")) go();
  }

  var fill = document.querySelector("[data-barcode-scan]");
  var input = document.querySelector("[data-barcode-input]");
  if (fill && input && scan && scan.hasCamera) {
    fill.hidden = false;
    fill.addEventListener("click", function () {
      scan.open({
        title: "Scan barcode di kemasan",
        onCode: function (code) {
          input.value = code;
          input.dispatchEvent(new Event("input", { bubbles: true }));
          var auto = document.querySelector("input[name=auto_barcode]");
          if (auto) auto.checked = false;
          return { ok: true, text: "Barcode " + code + " terisi." };
        },
        onClose: function () {
          var name = document.querySelector("input[name=name]");
          if (input.value && name && !name.value) name.focus(); else input.focus();
        }
      });
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-needs-camera]"), function (b) {
    b.hidden = !(scan && scan.hasCamera);
  });

  // Pilih semua barang di halaman ini (cetak label).
  var all = document.querySelector("[data-check-all]");
  if (all) {
    all.addEventListener("change", function () {
      Array.prototype.forEach.call(document.querySelectorAll("[data-label-form] input[name=id]"), function (c) {
        c.checked = all.checked;
      });
    });
  }
  var labelForm = document.querySelector("[data-label-form]");
  if (labelForm) {
    labelForm.addEventListener("submit", function (ev) {
      if (!labelForm.querySelector("input[name=id]:checked")) {
        ev.preventDefault();
        var counting = ev.submitter && ev.submitter.hasAttribute("data-count-submit");
        window.alert(counting ? "Centang dulu barang yang ingin dihitung stoknya." : "Centang dulu barang yang ingin dicetak labelnya.");
      }
    });
  }
})();
