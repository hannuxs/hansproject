/* SIM: formulir KK + anggota.
   - Baris anggota kosong disembunyikan; tombol "Tambah baris anggota" memunculkannya satu per satu.
   - Nama kepala keluarga tampil otomatis dari anggota yang Hubungan-nya "Kepala Keluarga".
   Tanpa JavaScript semua baris tampil dan formulir tetap bisa disimpan. */
(function () {
  "use strict";
  var KEPALA = "Kepala Keluarga";
  document.querySelectorAll("[data-kk-editor]").forEach(function (editor) {
    var rows = Array.prototype.slice.call(editor.querySelectorAll("[data-member-row]"));
    var blank = rows.filter(function (r) { return r.hasAttribute("data-blank"); });
    var addWrap = editor.querySelector("[data-member-add-wrap]");
    var addBtn = editor.querySelector("[data-member-add]");
    var nameOut = editor.querySelector("[data-kepala-name]");

    // Sisakan satu baris kosong (atau baris pertama bila semua kosong) supaya formulir ringkas.
    blank.slice(1).forEach(function (r) { r.hidden = true; });
    function refreshAdd() {
      var hidden = rows.filter(function (r) { return r.hidden; });
      if (addWrap) addWrap.hidden = hidden.length === 0;
    }
    refreshAdd();
    if (addBtn) {
      addBtn.addEventListener("click", function () {
        var next = rows.filter(function (r) { return r.hidden; })[0];
        if (!next) return;
        next.hidden = false;
        var input = next.querySelector("[data-nama]");
        if (input) input.focus();
        refreshAdd();
      });
    }

    function refreshKepala() {
      var head = null;
      rows.forEach(function (r) {
        var rel = r.querySelector("[data-hubungan]");
        var del = r.querySelector("input[type=checkbox][name$='-DELETE']");
        var isHead = !!(rel && rel.value === KEPALA && !(del && del.checked));
        var tag = r.querySelector("[data-kepala-tag]");
        if (tag) tag.hidden = !isHead;
        if (isHead && !head) head = r;
      });
      if (!nameOut) return;
      var name = head ? (head.querySelector("[data-nama]") || {}).value || "" : "";
      name = name.trim().toUpperCase();
      nameOut.textContent = name || nameOut.getAttribute("data-empty") || "";
      nameOut.classList.toggle("is-empty", !name);
    }
    editor.addEventListener("input", function (ev) {
      if (ev.target.matches("[data-nama]")) refreshKepala();
    });
    editor.addEventListener("change", function (ev) {
      if (ev.target.matches("[data-hubungan], input[type=checkbox]")) refreshKepala();
    });
    refreshKepala();
  });

  /* Tombol yang butuh waktu (mis. Baca ulang otomatis): tandai sedang bekerja & cegah klik ganda. */
  document.addEventListener("submit", function (ev) {
    var btn = ev.target.querySelector && ev.target.querySelector("button[data-busy]");
    if (!btn || ev.defaultPrevented) return;
    var label = btn.querySelector("span");
    if (label) label.textContent = btn.getAttribute("data-busy");
    btn.setAttribute("aria-disabled", "true");
    setTimeout(function () { btn.disabled = true; }, 0);
  });
})();

/* SIM: kecilkan foto KK/KTP di HP sebelum diunggah, lalu kirim dengan tanda kemajuan.
   - Foto kamera (3-5 MB) dikecilkan ke sisi terpanjang 2600 px, WebP kualitas 0,8 (±300 KB; JPEG bila
     browser tidak bisa membuat WebP). Teruji: hasil baca KK sama persis dengan foto aslinya.
   - Dikirim dengan XMLHttpRequest supaya persentase unggahan terlihat (penting di sinyal lemah).
   Tanpa JavaScript, formulir tetap terkirim biasa. */
(function () {
  "use strict";
  var form = document.querySelector("[data-scan-form]");
  if (!form) return;
  var input = form.querySelector("input[type=file][data-resize]");
  var status = form.querySelector("[data-scan-status]");
  var button = form.querySelector("button[type=submit]");
  var maxSide = input ? parseInt(input.getAttribute("data-resize"), 10) || 2600 : 2600;
  var busy = false;

  function say(text) {
    if (!status) return;
    status.hidden = false;
    status.textContent = text;
  }

  function encode(canvas, type) {
    return new Promise(function (resolve) {
      canvas.toBlob(function (blob) { resolve(blob && blob.type === type ? blob : null); }, type, 0.8);
    });
  }

  function shrink(file) {
    if (!window.createImageBitmap || !/^image\/(jpeg|png|webp)$/.test(file.type)) return Promise.resolve(null);
    return createImageBitmap(file).then(function (bmp) {
      var scale = Math.min(1, maxSide / Math.max(bmp.width, bmp.height));
      if (scale >= 1 && file.size < 1.5 * 1024 * 1024) { bmp.close && bmp.close(); return null; }
      var canvas = document.createElement("canvas");
      canvas.width = Math.round(bmp.width * scale);
      canvas.height = Math.round(bmp.height * scale);
      canvas.getContext("2d").drawImage(bmp, 0, 0, canvas.width, canvas.height);
      if (bmp.close) bmp.close(); // lepaskan memori gambar asli secepatnya (HP RAM kecil)
      return encode(canvas, "image/webp").then(function (blob) {
        return blob || encode(canvas, "image/jpeg");
      }).then(function (blob) {
        canvas.width = canvas.height = 0;
        if (!blob || blob.size >= file.size) return null;
        return new File([blob], blob.type === "image/webp" ? "foto.webp" : "foto.jpg", { type: blob.type });
      });
    }).catch(function () { return null; });
  }

  function send(file) {
    var data = new FormData(form);
    if (file) data.set(input.name, file, file.name);
    var xhr = new XMLHttpRequest();
    xhr.open("POST", form.action || location.href);
    xhr.upload.addEventListener("progress", function (ev) {
      if (!ev.lengthComputable) return;
      var pct = Math.round((ev.loaded / ev.total) * 100);
      say(pct < 100 ? "Mengunggah foto… " + pct + "%" : "Foto terkirim. Membaca isi dokumen… (beberapa detik)");
    });
    xhr.addEventListener("load", function () {
      if (xhr.responseURL && xhr.responseURL.split("?")[0] !== (form.action || location.href).split("?")[0]) {
        location.replace(xhr.responseURL); // berhasil: buka hasil scan
        return;
      }
      // Ditolak (mis. kuota habis / bukan gambar): tampilkan halaman berisi pesannya.
      document.open();
      document.write(xhr.responseText);
      document.close();
    });
    xhr.addEventListener("error", function () {
      busy = false;
      if (button) button.disabled = false;
      say("Gagal mengirim. Periksa sinyal internet, lalu tekan Unggah lagi.");
    });
    xhr.send(data);
  }

  form.addEventListener("submit", function (event) {
    if (busy || !input || !input.files || !input.files.length || !window.FormData) {
      if (status) status.hidden = false;
      return;
    }
    event.preventDefault();
    busy = true;
    if (button) button.disabled = true;
    say("Menyiapkan foto…");
    shrink(input.files[0]).then(send);
  });
})();
