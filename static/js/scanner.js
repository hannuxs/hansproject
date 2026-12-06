/* HANS Project — scan barcode dengan kamera HP/laptop.
   HPScan.open({ title, continuous, onCode(code) -> {ok: bool, text: string} })
   - Memakai BarcodeDetector bawaan browser bila ada (Chrome/Edge Android, macOS): cepat & banyak jenis barcode.
   - Selain itu (iPhone, Chrome Windows): pembaca EAN-13/UPC-A/EAN-8 sendiri (ean-decoder.js).
   - continuous: kamera tetap terbuka (kasir: scan barang satu per satu). Barcode yang sama baru dihitung lagi
     setelah sempat hilang dari kamera, jadi menahan HP di depan barcode tidak menambah berkali-kali.
   - Selalu ada kolom ketik manual (kamera ditolak / barcode rusak).
   Kamera hanya bisa dibuka di HTTPS (atau localhost). */
(function () {
  "use strict";

  var FORMATS = ["ean_13", "ean_8", "upc_a", "upc_e", "code_128", "code_39", "code_93", "itf", "codabar", "qr_code"];
  var INTERVAL = 120;      // ms antar-pembacaan (ringan untuk HP murah)
  var GONE_MS = 900;       // barcode dianggap sudah "hilang" dari kamera setelah ini
  var detectorPromise = null;

  function nativeDetector() {
    if (detectorPromise) return detectorPromise;
    detectorPromise = Promise.resolve(null);
    if ("BarcodeDetector" in window && window.BarcodeDetector.getSupportedFormats) {
      detectorPromise = window.BarcodeDetector.getSupportedFormats().then(function (list) {
        var formats = FORMATS.filter(function (f) { return list.indexOf(f) !== -1; });
        return formats.length ? new window.BarcodeDetector({ formats: formats }) : null;
      }).catch(function () { return null; });
    }
    return detectorPromise;
  }

  // Bunyi "bip" & getar kecil saat barcode terbaca (seperti scanner toko).
  var audio = null;
  function beep(ok) {
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      var osc = audio.createOscillator(), gain = audio.createGain();
      osc.frequency.value = ok ? 1760 : 330;
      gain.gain.value = 0.08;
      osc.connect(gain); gain.connect(audio.destination);
      osc.start(); osc.stop(audio.currentTime + (ok ? 0.08 : 0.25));
    } catch (e) { /* tanpa suara */ }
    if (navigator.vibrate) navigator.vibrate(ok ? 50 : [80, 60, 80]);
  }

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function buildDialog(title) {
    var d = el("dialog", "scan-dialog");
    d.setAttribute("aria-label", title);
    var head = el("div", "scan-head");
    head.appendChild(el("b", "", title));
    var close = el("button", "scan-close", "Tutup");
    close.type = "button";
    head.appendChild(close);
    var stage = el("div", "scan-stage");
    var video = el("video", "scan-video");
    video.setAttribute("playsinline", "");
    video.setAttribute("autoplay", "");
    video.muted = true;
    stage.appendChild(video);
    var frame = el("div", "scan-frame");
    frame.setAttribute("aria-hidden", "true");
    frame.appendChild(el("span", "scan-laser"));
    stage.appendChild(frame);
    var torch = el("button", "scan-torch", "Senter");
    torch.type = "button";
    torch.hidden = true;
    stage.appendChild(torch);
    var status = el("p", "scan-status", "Membuka kamera…");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    var manual = el("form", "scan-manual");
    var input = el("input");
    input.type = "text";
    input.autocomplete = "off";
    input.placeholder = "Atau ketik barcode / kode";
    input.setAttribute("aria-label", "Ketik barcode atau kode barang");
    var go = el("button", "scan-go", "OK");
    go.type = "submit";
    manual.appendChild(input);
    manual.appendChild(go);
    var log = el("ul", "scan-log");
    log.setAttribute("role", "list");
    d.appendChild(head);
    d.appendChild(stage);
    d.appendChild(status);
    d.appendChild(manual);
    d.appendChild(log);
    document.body.appendChild(d);
    return { dialog: d, close: close, video: video, torch: torch, status: status, manual: manual, input: input, log: log };
  }

  function open(opts) {
    opts = opts || {};
    var ui = buildDialog(opts.title || "Scan barcode");
    var stream = null, timer = 0, busy = false, closed = false, torchOn = false;
    var lastCode = "", lastSeen = 0, pending = "", canvas = null, ctx = null, detector = null;

    function setStatus(text, tone) {
      ui.status.textContent = text;
      ui.status.className = "scan-status" + (tone ? " is-" + tone : "");
    }

    function stop() {
      if (closed) return;
      closed = true;
      clearTimeout(timer);
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      stream = null;
      if (ui.dialog.open) ui.dialog.close();
      ui.dialog.remove();
      if (opts.onClose) opts.onClose();
    }

    function accept(code, source) {
      var result = opts.onCode ? opts.onCode(code, source) : { ok: true, text: code };
      result = result || { ok: true, text: code };
      beep(result.ok);
      setStatus(result.text, result.ok ? "ok" : "bad");
      if (opts.continuous) {
        var li = el("li", result.ok ? "is-ok" : "is-bad", result.text);
        ui.log.insertBefore(li, ui.log.firstChild);
        while (ui.log.children.length > 4) ui.log.removeChild(ui.log.lastChild);
      } else if (result.ok) {
        setTimeout(stop, 250);
      }
    }

    function seen(code) {
      var now = Date.now();
      if (code === lastCode && now - lastSeen < GONE_MS) { lastSeen = now; return; }
      lastCode = code; lastSeen = now;
      accept(code, "kamera");
    }

    function scanFrame() {
      if (closed) return;
      var v = ui.video;
      if (busy || v.readyState < 2 || !v.videoWidth) { timer = setTimeout(scanFrame, INTERVAL); return; }
      busy = true;
      var done = function () { busy = false; if (!closed) timer = setTimeout(scanFrame, INTERVAL); };
      if (detector) {
        detector.detect(v).then(function (found) {
          if (found && found.length) seen(String(found[0].rawValue || "").trim());
        }).catch(function () { /* frame dilewati */ }).then(done);
        return;
      }
      // Pembaca sendiri: ambil pita tengah gambar (tempat garis merah), perkecil, lalu baca.
      var vw = v.videoWidth, vh = v.videoHeight;
      var cropH = Math.round(vh * 0.36), scale = Math.min(1, 1000 / vw);
      var w = Math.round(vw * scale), h = Math.round(cropH * scale);
      if (!canvas) { canvas = document.createElement("canvas"); ctx = canvas.getContext("2d", { willReadFrequently: true }); }
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      ctx.drawImage(v, 0, Math.round((vh - cropH) / 2), vw, cropH, 0, 0, w, h);
      var r = window.HPEan ? window.HPEan.decodeImage(ctx.getImageData(0, 0, w, h)) : null;
      if (r) {
        // Satu garis saja belum cukup: minta konfirmasi dari frame berikutnya (mencegah salah baca).
        if (r.votes >= 2 || pending === r.code) { pending = ""; seen(r.code); } else pending = r.code;
      } else if (lastCode && Date.now() - lastSeen > GONE_MS) {
        lastCode = "";
      }
      done();
    }

    function startCamera() {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        setStatus(window.isSecureContext ? "Browser ini tidak bisa membuka kamera. Ketik barcode di bawah." :
          "Kamera hanya bisa dibuka lewat alamat https://. Ketik barcode di bawah.", "bad");
        ui.input.focus();
        return;
      }
      navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } }
      }).then(function (s) {
        if (closed) { s.getTracks().forEach(function (t) { t.stop(); }); return; }
        stream = s;
        ui.video.srcObject = s;
        var track = s.getVideoTracks()[0];
        var caps = track && track.getCapabilities ? track.getCapabilities() : {};
        if (caps.focusMode && caps.focusMode.indexOf("continuous") !== -1) {
          track.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(function () {});
        }
        if (caps.torch) {
          ui.torch.hidden = false;
          ui.torch.addEventListener("click", function () {
            torchOn = !torchOn;
            track.applyConstraints({ advanced: [{ torch: torchOn }] }).catch(function () {});
            ui.torch.setAttribute("aria-pressed", torchOn ? "true" : "false");
          });
        }
        return ui.video.play().catch(function () {}).then(nativeDetector).then(function (d) {
          detector = d;
          setStatus("Arahkan barcode ke garis merah" + (d ? "" : " (barcode mendatar)") + ".");
          scanFrame();
        });
      }).catch(function (err) {
        var denied = err && (err.name === "NotAllowedError" || err.name === "SecurityError");
        setStatus(denied ? "Izin kamera ditolak. Izinkan kamera untuk situs ini di pengaturan browser, atau ketik barcode di bawah."
          : "Kamera tidak bisa dibuka (" + (err && err.name || "galat") + "). Ketik barcode di bawah.", "bad");
        ui.input.focus();
      });
    }

    ui.close.addEventListener("click", stop);
    ui.dialog.addEventListener("cancel", function (ev) { ev.preventDefault(); stop(); });
    ui.dialog.addEventListener("close", stop);
    ui.manual.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var code = ui.input.value.trim();
      if (!code) return;
      ui.input.value = "";
      accept(code, "ketik");
    });

    ui.dialog.showModal();
    startCamera();
    return { close: stop };
  }

  window.HPScan = { open: open, beep: beep, hasCamera: !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia) };
})();
