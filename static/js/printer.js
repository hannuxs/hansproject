/* HANS Project — cetak struk LANGSUNG ke printer thermal dari browser (tanpa dialog cetak).

   Kenapa: dialog cetak Android hanya menampilkan printer yang punya "layanan cetak" (Mopria / plugin pabrik).
   Kebanyakan printer thermal murah tidak punya, jadi tidak muncul. Di sini struk dikirim sebagai perintah
   ESC/POS (dibuat server: /kasir/struk/<id>/escpos/) lewat salah satu jalur:

   - serial : Web Serial. Android (Chrome 138+): printer Bluetooth biasa (SPP) yang sudah dipasangkan.
              Komputer: port COM (kabel USB-serial atau Bluetooth yang sudah dipasangkan).
   - ble    : Web Bluetooth, printer Bluetooth jenis BLE.
   - usb    : WebUSB, kabel USB / OTG (di Windows printer yang sudah memakai driver tidak bisa diambil alih).
   - rawbt  : aplikasi Android RawBT (cadangan bila browser tidak bisa menyambung sendiri).
   - dialog : dialog cetak browser biasa (komputer dengan driver, iPhone/AirPrint).

   Pengaturan disimpan di perangkat ini saja (localStorage), bukan di server. Browser mewajibkan kasir
   memilih printer sendiri sekali (jendela pilih perangkat); sesudahnya printer disambung ulang otomatis
   bila browser mengizinkan (serial & USB selalu; BLE tergantung versi Chrome).
   Gagal cetak TIDAK pernah membatalkan transaksi: transaksi sudah tersimpan sebelum struk dicetak. */
(function () {
  "use strict";

  var KEY = "hp-printer:" + location.host;
  var SPP = "00001101-0000-1000-8000-00805f9b34fb";
  // Layanan BLE yang umum di printer struk. Karakteristik tulisnya dicari otomatis.
  var BLE_SERVICES = [
    "000018f0-0000-1000-8000-00805f9b34fb",
    "e7810a71-73ae-499d-8c15-faa9aef0c3f2",
    "49535343-fe7d-4ae5-8fa9-9fafd205e455",
    "0000ff00-0000-1000-8000-00805f9b34fb",
    "0000ffe0-0000-1000-8000-00805f9b34fb",
    "0000fee7-0000-1000-8000-00805f9b34fb",
    "0000ae30-0000-1000-8000-00805f9b34fb"
  ];
  var BLE_WRITE = [
    "00002af1-0000-1000-8000-00805f9b34fb",
    "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
    "49535343-8841-43f4-a8d4-ecbe34729bb3",
    "0000ff02-0000-1000-8000-00805f9b34fb",
    "0000ffe1-0000-1000-8000-00805f9b34fb",
    "0000ae01-0000-1000-8000-00805f9b34fb"
  ];
  var BLE_CHUNK = 20;   // aman untuk semua printer BLE (MTU terkecil)
  var USB_CHUNK = 4096;

  /* ---------- Perangkat & browser ---------- */
  var ua = navigator.userAgent || "";
  var chromeMatch = ua.match(/Chrome\/(\d+)/);
  var env = {
    android: /Android/i.test(ua),
    ios: /iPhone|iPad|iPod/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1),
    chrome: chromeMatch ? parseInt(chromeMatch[1], 10) : 0,
    samsung: /SamsungBrowser/i.test(ua),
    firefox: /Firefox|FxiOS/i.test(ua),
    secure: !!window.isSecureContext,
    serial: "serial" in navigator,
    ble: "bluetooth" in navigator,
    usb: "usb" in navigator
  };
  env.direct = env.secure && !env.ios;   // iPhone/iPad: Apple tidak menyediakan Bluetooth/serial/USB untuk web
  env.device = env.ios ? "iPhone/iPad" : env.android ? "HP/tablet Android" : "Komputer";
  env.browser = env.samsung ? "Samsung Internet" : env.firefox ? "Firefox" : /Edg\//.test(ua) ? "Edge" :
    env.chrome ? "Chrome " + env.chrome : /Safari/.test(ua) ? "Safari" : "Browser lain";

  var METHODS = {
    serial: {
      label: env.android ? "Bluetooth biasa" : "Port serial / Bluetooth",
      direct: true, ok: env.direct && env.serial,
      help: env.android
        ? "Untuk kebanyakan printer thermal Bluetooth. Pasangkan (pairing) printer dulu di Pengaturan → Bluetooth HP (PIN biasanya 0000 atau 1234), lalu ketuk Cari printer dan pilih printernya."
        : "Untuk printer kabel USB-serial atau Bluetooth yang sudah dipasangkan di komputer. Ketuk Cari printer, lalu pilih port printernya."
    },
    ble: {
      label: "Bluetooth BLE", direct: true, ok: env.direct && env.ble,
      help: "Untuk printer Bluetooth jenis BLE. Nyalakan Bluetooth dan printer, ketuk Cari printer, lalu pilih nama printernya. Tidak perlu pairing."
    },
    usb: {
      label: env.android ? "Kabel USB (OTG)" : "Kabel USB langsung", direct: true, ok: env.direct && env.usb,
      help: env.android
        ? "Sambungkan printer ke HP dengan kabel OTG, nyalakan printer, lalu ketuk Cari printer."
        : "Sambungkan kabel USB printer, lalu ketuk Cari printer. Bila printer sudah memakai driver Windows, cara ini biasanya ditolak: pakai Dialog cetak."
    },
    rawbt: {
      label: "Aplikasi RawBT", direct: true, ok: env.android && !env.ios, external: true,
      help: "Cadangan bila cara lain gagal. Pasang aplikasi gratis RawBT dari Play Store dan atur printernya di RawBT, lalu ketuk Cetak tes. Bila RawBT belum terpasang, Play Store akan terbuka."
    },
    dialog: {
      label: "Dialog cetak browser", direct: false, ok: true,
      help: env.android
        ? "Memakai dialog cetak Android. Printer hanya muncul bila punya layanan cetak (mis. Mopria atau plugin dari pabrik printer)."
        : env.ios ? "Memakai dialog cetak iPhone/iPad. Hanya printer AirPrint yang muncul."
          : "Memakai dialog cetak browser dengan driver printer di komputer. Pilih printer struk Anda di dialog cetak."
    }
  };

  /* Urutan percobaan menurut jawaban kasir: "bt" (Bluetooth), "usb" (kabel), atau "" (tidak tahu). */
  function plan(kind) {
    var order;
    if (env.ios) order = ["dialog"];
    else if (env.android) order = { bt: ["serial", "ble", "rawbt", "dialog"], usb: ["usb", "rawbt", "dialog"] }[kind] ||
      ["serial", "ble", "usb", "rawbt", "dialog"];
    else order = { bt: ["serial", "ble", "dialog"], usb: ["dialog", "usb", "serial"] }[kind] ||
      ["dialog", "serial", "usb", "ble"];
    return order.filter(function (m) { return METHODS[m].ok; });
  }

  /* ---------- Kesalahan ---------- */
  function fail(code, cause) {
    var e = new Error(code);
    e.code = code;
    e.cause = cause;
    return e;
  }
  var MESSAGES = {
    gesture: "Printer belum tersambung. Ketuk tombol Cetak struk untuk menyambungkan.",
    NotFoundError: "Tidak ada printer yang dipilih. Pastikan printer menyala, lalu coba lagi.",
    "NotFoundError:serial": env.android
      ? "Tidak ada printer yang dipilih. Printer Bluetooth biasa harus dipasangkan (pairing) dulu di Pengaturan → Bluetooth HP supaya muncul di daftar."
      : "Tidak ada port yang dipilih. Pastikan printer menyala dan kabelnya/Bluetooth-nya sudah tersambung ke komputer.",
    "NotFoundError:ble": "Tidak ada printer yang dipilih. Pastikan Bluetooth dan printer menyala, dekatkan printer, lalu coba lagi.",
    "NotFoundError:usb": "Tidak ada printer yang dipilih. Pastikan kabel (OTG) tersambung dan printer menyala, lalu coba lagi.",
    SecurityError: "Browser tidak mengizinkan akses printer. Pakai Chrome dan buka alamat kasir yang benar (https).",
    NotAllowedError: "Izin printer ditolak. Coba lagi dan izinkan akses printer.",
    NetworkError: "Printer tidak menjawab. Pastikan printer menyala, dekat, dan tidak sedang tersambung ke HP lain.",
    InvalidStateError: "Printer sedang dipakai aplikasi atau tab lain. Tutup yang lain, lalu coba lagi.",
    "usb-claim": "Printer sedang dipakai driver komputer. Di laptop/PC, pakai cara Dialog cetak browser.",
    "usb-noout": "Perangkat yang dipilih bukan printer, atau jalur datanya tidak ditemukan.",
    "ble-nowrite": "Printer BLE ini memakai jalur data yang belum dikenali. Coba cara Bluetooth biasa atau RawBT.",
    login: "Sesi kasir habis. Muat ulang halaman, lalu masuk lagi.",
    server: "Struk tidak bisa diambil dari server. Periksa internet, lalu coba lagi.",
    none: "Belum ada printer langsung di perangkat ini."
  };
  function explain(err, method) {
    var code = (err && (err.code || err.name)) || "";
    if (typeof code !== "string") code = (err && err.name) || "";
    if (method && MESSAGES[code + ":" + method]) return MESSAGES[code + ":" + method];
    return MESSAGES[code] || ("Gagal mencetak" + (err && err.message ? " (" + err.message + ")" : "") + ".");
  }

  /* ---------- Jalur: Web Serial ---------- */
  function hex(n) { return ("000" + (n || 0).toString(16)).slice(-4); }
  function wrapSerial(port) {
    var raw = port.getInfo ? port.getInfo() : {};
    var info = { v: raw.usbVendorId || 0, p: raw.usbProductId || 0, b: raw.bluetoothServiceClassId ? String(raw.bluetoothServiceClassId) : "" };
    return {
      name: info.b ? "Printer Bluetooth" : info.v ? "Port USB " + hex(info.v) + ":" + hex(info.p) : "Port serial",
      info: info,
      send: async function (bytes) {
        if (!port.writable) {
          try { await port.open({ baudRate: 9600 }); }
          catch (e) { if (!port.writable) throw e; }   // sudah terbuka di tempat lain
        }
        var writer = port.writable.getWriter();
        try { await writer.write(bytes); } finally { writer.releaseLock(); }
      },
      close: async function () { try { await port.close(); } catch (e) { /* abaikan */ } }
    };
  }
  var drivers = {};
  drivers.serial = {
    pick: async function () {
      var opts = { allowedBluetoothServiceClassIds: [SPP] };
      if (env.android) opts.filters = [{ bluetoothServiceClassId: SPP }];
      return wrapSerial(await navigator.serial.requestPort(opts));
    },
    restore: async function (cfg) {
      var info = cfg.info || {};
      var ports = await navigator.serial.getPorts();
      var match = ports.filter(function (p) {
        var r = p.getInfo ? p.getInfo() : {};
        return (r.usbVendorId || 0) === info.v && (r.usbProductId || 0) === info.p &&
          (r.bluetoothServiceClassId ? String(r.bluetoothServiceClassId) : "") === info.b;
      });
      return match.length ? wrapSerial(match[0]) : null;
    }
  };

  /* ---------- Jalur: Web Bluetooth (BLE) ---------- */
  function wrapBle(device) {
    var ch = null;
    async function connect() {
      if (ch && device.gatt.connected) return ch;
      var server = await device.gatt.connect();
      var services;
      try { services = await server.getPrimaryServices(); }
      catch (e) { throw fail("ble-nowrite", e); }
      var all = [];
      for (var i = 0; i < services.length; i++) {
        try { all = all.concat(await services[i].getCharacteristics()); } catch (e) { /* lewati */ }
      }
      var writable = all.filter(function (c) { return c.properties.write || c.properties.writeWithoutResponse; });
      var known = writable.filter(function (c) { return BLE_WRITE.indexOf(c.uuid) >= 0; });
      ch = known[0] || writable[0] || null;
      if (!ch) throw fail("ble-nowrite");
      return ch;
    }
    return {
      name: device.name || "Printer BLE",
      info: { id: device.id, n: device.name || "" },
      send: async function (bytes) {
        var c = await connect();
        var quick = c.properties.writeWithoutResponse && c.writeValueWithoutResponse;
        for (var i = 0; i < bytes.length; i += BLE_CHUNK) {
          var part = bytes.slice(i, i + BLE_CHUNK);
          if (quick) await c.writeValueWithoutResponse(part);
          else if (c.writeValueWithResponse) await c.writeValueWithResponse(part);
          else await c.writeValue(part);
        }
      },
      close: async function () { if (device.gatt.connected) device.gatt.disconnect(); }
    };
  }
  drivers.ble = {
    pick: async function (cfg) {
      // Sambung ulang: tampilkan hanya printer yang sama supaya kasir tinggal mengetuk.
      var name = cfg && cfg.info && cfg.info.n;
      var opts = name ? { filters: [{ name: name }], optionalServices: BLE_SERVICES }
        : { acceptAllDevices: true, optionalServices: BLE_SERVICES };
      return wrapBle(await navigator.bluetooth.requestDevice(opts));
    },
    restore: async function (cfg) {
      if (!navigator.bluetooth.getDevices || !cfg.info) return null;
      var list = await navigator.bluetooth.getDevices();
      var device = list.filter(function (d) { return d.id === cfg.info.id; })[0];
      return device ? wrapBle(device) : null;
    }
  };

  /* ---------- Jalur: WebUSB ---------- */
  function wrapUsb(device) {
    var ep = null;
    async function open() {
      if (ep !== null && device.opened) return ep;
      if (!device.opened) await device.open();
      if (!device.configuration) await device.selectConfiguration(1);
      var best = null;
      device.configuration.interfaces.forEach(function (iface) {
        iface.alternates.forEach(function (alt) {
          var out = alt.endpoints.filter(function (e) { return e.direction === "out" && e.type === "bulk"; })[0];
          if (!out) return;
          var score = alt.interfaceClass === 7 ? 2 : alt.interfaceClass === 255 ? 1 : 0;  // 7 = kelas printer
          if (!best || score > best.score) best = { score: score, iface: iface.interfaceNumber, alt: alt.alternateSetting, ep: out.endpointNumber };
        });
      });
      if (!best) throw fail("usb-noout");
      try {
        await device.claimInterface(best.iface);
        if (best.alt) await device.selectAlternateInterface(best.iface, best.alt);
      } catch (e) { throw fail("usb-claim", e); }
      ep = best.ep;
      return ep;
    }
    return {
      name: device.productName || device.manufacturerName || "Printer USB",
      info: { v: device.vendorId, p: device.productId, s: device.serialNumber || "" },
      send: async function (bytes) {
        var endpoint = await open();
        for (var i = 0; i < bytes.length; i += USB_CHUNK) {
          await device.transferOut(endpoint, bytes.slice(i, i + USB_CHUNK));
        }
      },
      close: async function () { try { await device.close(); } catch (e) { /* abaikan */ } ep = null; }
    };
  }
  drivers.usb = {
    pick: async function () { return wrapUsb(await navigator.usb.requestDevice({ filters: [] })); },
    restore: async function (cfg) {
      var info = cfg.info || {};
      var list = await navigator.usb.getDevices();
      var device = list.filter(function (d) {
        return d.vendorId === info.v && d.productId === info.p && (!info.s || (d.serialNumber || "") === info.s);
      })[0];
      return device ? wrapUsb(device) : null;
    }
  };

  /* ---------- Jalur: aplikasi RawBT (Android) ---------- */
  function base64(bytes) {
    var bin = "";
    for (var i = 0; i < bytes.length; i += 0x8000) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(bin);
  }
  var rawbtConn = {
    name: "RawBT",
    info: {},
    send: async function (bytes) {
      // Membuka aplikasi RawBT dengan isi struk. Bila belum terpasang, Chrome membuka Play Store.
      location.href = "intent:base64," + base64(bytes) + "#Intent;scheme=rawbt;package=ru.a402d.rawbtprinter;end;";
    }
  };
  drivers.rawbt = {
    pick: async function () { return rawbtConn; },
    restore: async function () { return rawbtConn; }
  };

  /* ---------- Pengaturan per perangkat ---------- */
  function load() {
    try {
      var cfg = JSON.parse(localStorage.getItem(KEY) || "null");
      return cfg && METHODS[cfg.method] ? cfg : null;
    } catch (e) { return null; }
  }
  function save(cfg) {
    try { localStorage.setItem(KEY, JSON.stringify(cfg)); return true; } catch (e) { return false; }
  }
  function isDirect(cfg) {
    cfg = cfg || load();
    return !!(cfg && METHODS[cfg.method].direct && METHODS[cfg.method].ok);
  }

  /* ---------- Sambungan aktif & antrean cetak ---------- */
  var active = null, activeKey = "";
  var queue = Promise.resolve();
  function keyOf(cfg) { return cfg.method + ":" + JSON.stringify(cfg.info || {}); }

  function hasGesture() {
    return navigator.userActivation ? navigator.userActivation.isActive : true;
  }

  async function connection(cfg, allowPick) {
    var k = keyOf(cfg);
    if (active && activeKey === k) return active;
    var driver = drivers[cfg.method];
    var conn = null;
    try { conn = await driver.restore(cfg); } catch (e) { conn = null; }
    if (!conn) {
      if (!allowPick || !hasGesture()) throw fail("gesture");
      conn = await driver.pick(cfg);
    }
    active = conn; activeKey = k;
    return conn;
  }

  function drop() {
    if (active && active.close) active.close();
    active = null; activeKey = "";
  }

  /* Kirim byte ke printer tersimpan. Bila sambungan putus, coba sambung ulang sekali. */
  function sendBytes(bytesOrPromise, opts) {
    opts = opts || {};
    var cfg = load();
    if (!isDirect(cfg)) return Promise.reject(fail("none"));
    var job = queue.then(async function () {
      var conn = await connection(cfg, opts.gesture);   // dulu: jendela pilih perangkat butuh ketukan kasir
      var one = await bytesOrPromise;
      // Beberapa salinan dikirim sekaligus (RawBT hanya bisa dibuka sekali per ketukan).
      var copies = Math.min(Math.max(parseInt(cfg.copies, 10) || 1, 1), 3);
      var bytes = new Uint8Array(one.length * copies);
      for (var i = 0; i < copies; i++) bytes.set(one, i * one.length);
      try { await conn.send(bytes); }
      catch (e) {
        if (cfg.method === "rawbt") throw e;
        drop();
        conn = await connection(cfg, opts.gesture);
        await conn.send(bytes);
      }
      return conn.name;
    });
    queue = job.catch(function () { /* antrean tetap jalan */ });
    return job;
  }

  async function fetchBytes(url) {
    var res;
    try {
      res = await fetch(url, { credentials: "same-origin", headers: { "Accept": "application/json, application/octet-stream" } });
    } catch (e) { throw fail("server", e); }
    if (res.status === 401) throw fail("login");
    var type = res.headers.get("Content-Type") || "";
    if (!res.ok || type.indexOf("application/octet-stream") !== 0) throw fail("server");
    return new Uint8Array(await res.arrayBuffer());
  }

  function withCols(url, cols) {
    return url + (url.indexOf("?") < 0 ? "?" : "&") + "kolom=" + encodeURIComponent(cols || "");
  }

  /* Cetak struk transaksi (url = /kasir/struk/<id>/escpos/). opts.gesture: dipanggil dari ketukan kasir. */
  function printReceipt(url, opts) {
    var cfg = load();
    if (!isDirect(cfg)) return Promise.reject(fail("none"));
    // Struk diambil bersamaan dengan menyambung printer (lebih cepat).
    var bytes = fetchBytes(withCols(url, cfg.cols));
    bytes.catch(function () { /* ditangani di sendBytes */ });
    return sendBytes(bytes, opts);
  }

  /* Wizard: pilih printer untuk satu cara (butuh ketukan kasir), tanpa menyimpan pengaturan. */
  async function pick(method) {
    var cfg = load();
    var conn = await drivers[method].pick(cfg && cfg.method === method ? cfg : null);
    return conn;
  }

  /* Wizard selesai: simpan pengaturan dan pakai sambungan yang sudah terbuka. */
  function adopt(cfg, conn) {
    if (active && active !== conn) drop();
    if (!save(cfg)) return false;
    if (conn) { active = conn; activeKey = keyOf(cfg); }
    return true;
  }

  /* Ubah sebagian pengaturan (ukuran kertas, cetak otomatis, salinan) tanpa menyambung ulang. */
  function update(patch) {
    var cfg = load();
    if (!cfg) return null;
    Object.keys(patch).forEach(function (k) { cfg[k] = patch[k]; });
    return save(cfg) ? cfg : null;
  }

  function forget() {
    drop();
    try { localStorage.removeItem(KEY); } catch (e) { /* abaikan */ }
  }

  /* Sambung ulang diam-diam saat halaman dibuka (tanpa jendela pilih perangkat). */
  function warm() {
    var cfg = load();
    if (!isDirect(cfg) || cfg.method === "rawbt") return Promise.resolve(false);
    return connection(cfg, false).then(function () { return true; }, function () { return false; });
  }

  window.HPPrinter = {
    env: env,
    methods: METHODS,
    plan: plan,
    load: load,
    isDirect: isDirect,
    explain: explain,
    fetchBytes: fetchBytes,
    withCols: withCols,
    pick: pick,
    adopt: adopt,
    update: update,
    forget: forget,
    warm: warm,
    sendBytes: sendBytes,
    printReceipt: printReceipt
  };
})();
