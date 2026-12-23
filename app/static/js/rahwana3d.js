/* Rahwana 3D — figur wayang (potongan PNG bertebal) di hero landing page,
   dengan bulan & awan bergerak di belakangnya (lapisan dari app/static/img/hero/).
   Progressive enhancement: <img> asli tetap tampil sampai WebGL siap. */
// URL ber-versi (?v=) dikirim template lewat data-three / data-tex (lihat user/_3d.html).
// three.js hanya di-import di sini, jadi tetap satu salinan modul.
const panel = document.querySelector(".lp-kayon-panel");
const canvas = document.createElement("canvas");
const hasWebGL = !!document.createElement("canvas").getContext("webgl2");
let THREE;
if (panel && hasWebGL) {
  THREE = await import(panel.dataset.three || "./vendor/three.min.js");
  init(panel, canvas);
}

function init(panel, canvas) {
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  canvas.className = "lp-kayon-3d";
  canvas.setAttribute("aria-hidden", "true");

  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5)); // layar retina: cukup 1.5x, piksel jauh lebih sedikit
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 50);
  camera.position.set(0, -0.12, 4.6); // figur sedikit naik, sisakan ruang caption

  const puppet = new THREE.Group();
  const CAM_Y = camera.position.y, CAM_Z = camera.position.z;
  const H = 2.2; // tinggi figur di dunia 3D; semua lapisan berbagi kanvas 800x994 yang sama

  // Lapisan latar (hasil pecahan rahwana-cut.png). Di belakang figur, diskalakan
  // sesuai kedalaman agar saat diam posisinya tepat sama dengan gambar asli.
  // drift = ayunan horizontal (unit dunia), para = kekuatan parallax kursor.
  const DIR = "/static/img/hero/";
  const TEX = JSON.parse(panel.dataset.tex || "{}");
  const texUrl = (name) => TEX[name] || DIR + name + ".webp";
  const LAYERS_BG = [
    { file: "moon",    z: -0.8,  para: 0.10, moon: true },
    { file: "cloud-0", z: -0.35, para: 0.22, drift: 0.05, speed: 0.35, phase: 0 },
    { file: "cloud-1", z: -0.3,  para: 0.26, drift: 0.04, speed: 0.45, phase: 2 },
    { file: "cloud-2", z: -0.3,  para: 0.26, drift: 0.035, speed: 0.5, phase: 4 },
    { file: "cloud-3", z: -0.4,  para: 0.20, drift: 0.05, speed: 0.3, phase: 1 },
    { file: "ground",  z: -0.05, para: 0 },
  ];
  const backdrop = [];
  scene.add(puppet);

  const loader = new THREE.TextureLoader();
  const load = (url) => new Promise((ok, fail) => loader.load(url, (t) => {
    t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = Math.min(4, renderer.capabilities.getMaxAnisotropy());
    ok(t);
  }, undefined, fail));

  // data-figure = figur lain (mis. Sinta di /donasi). Bila file figur belum ada,
  // latar bulan & awan tetap tampil tanpa figur.
  const figure = load(panel.dataset.figure || texUrl("rahwana-figure")).catch(() =>
    panel.dataset.shape === "sinta" ? load(drawSinta().toDataURL()) : null);
  Promise.all([figure, ...LAYERS_BG.map((l) => load(texUrl(l.file)))]).then(([tex, ...bgTex]) => {
    const geo = new THREE.PlaneGeometry(H * 800 / 994, H); // semua lapisan 800x994

    LAYERS_BG.forEach((l, i) => {
      const mesh = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({
        map: bgTex[i], transparent: true, depthWrite: false,
      }));
      const k = (CAM_Z - l.z) / CAM_Z; // skala kompensasi perspektif
      mesh.scale.setScalar(k);
      mesh.position.set(0, CAM_Y * (1 - k), l.z);
      mesh.renderOrder = i;
      mesh.userData = { ...l, baseY: mesh.position.y, k };
      scene.add(mesh);
      backdrop.push(mesh);
    });

    // Ketebalan "kulit": tumpukan siluet gelap di belakang wajah depan.
    const LAYERS = 10, DEPTH = 0.07; // 10 lapis cukup untuk kesan tebal, lebih ringan dari 14
    for (let i = tex ? LAYERS : -1; i >= 0; i--) {
      const front = i === 0, back = i === LAYERS;
      const mat = new THREE.MeshBasicMaterial({
        map: tex, alphaTest: front ? 0.5 : 0.85, side: THREE.DoubleSide,
        color: front ? 0xffffff : back ? 0x9a7a5c : 0x4a3428,
      });
      const m = new THREE.Mesh(geo, mat);
      m.position.z = -i * (DEPTH / LAYERS);
      puppet.add(m);
    }
    puppet.position.z = DEPTH / 2;

    resize();
    panel.classList.add("is-3d");
    if (reduceMotion) return render();
    // Hemat baterai: animasi berhenti saat panel di luar layar atau tab tersembunyi.
    let onScreen = true;
    const sync = () => renderer.setAnimationLoop(onScreen && !document.hidden ? tick : null);
    new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; sync(); }).observe(panel);
    document.addEventListener("visibilitychange", sync);
    sync();
  }).catch((e) => console.warn("rahwana3d:", e)); // gagal muat: <img> asli tetap tampil

  // Interaksi: miring mengikuti kursor, drag untuk memutar.
  let tiltX = 0, tiltY = 0, spin = 0, spinVel = 0, dragX = null;
  panel.addEventListener("pointermove", (e) => {
    const r = panel.getBoundingClientRect();
    tiltY = ((e.clientX - r.left) / r.width - 0.5) * 0.6;
    tiltX = ((e.clientY - r.top) / r.height - 0.5) * 0.3;
    if (dragX !== null) { spinVel = (e.clientX - dragX) * 0.01; spin += spinVel; dragX = e.clientX; }
  });
  panel.addEventListener("pointerdown", (e) => { dragX = e.clientX; panel.setPointerCapture(e.pointerId); });
  const endDrag = () => { dragX = null; };
  panel.addEventListener("pointerup", endDrag);
  panel.addEventListener("pointercancel", endDrag);
  panel.addEventListener("pointerleave", () => { tiltX = tiltY = 0; });

  // Dibatasi ~30 FPS. f = jumlah "frame 60 FPS" yang lewat, supaya kecepatan gerak tetap sama.
  const t0 = performance.now();
  let last = t0;
  const ease = (k, f) => 1 - Math.pow(1 - k, f);
  function tick(now = performance.now()) {
    if (now - last < 32) return;
    const f = Math.min((now - last) / (1000 / 60), 4);
    last = now;
    const t = (now - t0) / 1000;
    if (dragX === null) { spin += spinVel * f; spinVel *= Math.pow(0.95, f); spin *= Math.pow(0.97, f); } // kembali menghadap depan
    const targetY = Math.sin(t * 0.6) * 0.25 + tiltY + spin;
    puppet.rotation.y += (targetY - puppet.rotation.y) * ease(0.08, f);
    puppet.rotation.x += (tiltX - puppet.rotation.x) * ease(0.08, f);
    puppet.position.y = Math.sin(t * 1.2) * 0.04;
    // Bulan & awan: bergerak pelan + parallax berlawanan arah kursor.
    for (const m of backdrop) {
      const d = m.userData;
      let x = -tiltY * d.para, y = d.baseY + tiltX * d.para * 0.5;
      if (d.moon) {
        y += Math.sin(t * 0.35) * 0.03;
        m.scale.setScalar(d.k * (1 + Math.sin(t * 0.5) * 0.012));
      } else if (d.drift) {
        x += Math.sin(t * d.speed + d.phase) * d.drift;
        y += Math.sin(t * d.speed * 1.7 + d.phase) * 0.012;
      }
      m.position.x += (x - m.position.x) * ease(0.06, f); // haluskan
      m.position.y += (y - m.position.y) * ease(0.06, f);
    }
    render();
  }

  function render() { renderer.render(scene, camera); }

  function resize() {
    const { width, height } = panel.getBoundingClientRect();
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    if (reduceMotion) render();
  }
  new ResizeObserver(resize).observe(panel);
  panel.prepend(canvas);
}

/* Sinta prosedural: siluet wayang digambar di kanvas 800x994 (ukuran sama dengan lapisan hero),
   lalu dipakai sebagai tekstur figur -> dapat efek tebal/putar seperti Rahwana. Build three.js
   di repo ini minimal (tanpa Shape/lampu), jadi digambar lewat Canvas 2D. Dipakai bila PNG figur tak ada. */
function drawSinta() {
  const cv = document.createElement("canvas");
  cv.width = 800; cv.height = 994;
  const c = cv.getContext("2d");
  const K = 451.8; // satuan figur -> piksel; (0,0) = tengah kanvas, y ke atas
  const X = (x) => 400 + x * K, Y = (y) => 497 - y * K;
  const C = { dark: "#4a3428", cloth: "#7a4a36", skin: "#e2c29a", hair: "#23160f", gold: "#b08d57", lotus: "#e39aa6" };
  c.lineJoin = "round"; c.lineCap = "round";
  c.translate(400, 930); c.scale(0.9, 0.9); c.translate(-400, -930); // sisakan ruang di atas mahkota
  const fill = (color, draw, line = true) => {
    c.beginPath(); draw(); c.fillStyle = color; c.fill();
    if (line) { c.lineWidth = 3; c.strokeStyle = C.hair; c.stroke(); }
  };
  const ell = (x, y, rx, ry, rot = 0) => () => c.ellipse(X(x), Y(y), rx * K, ry * K, rot, 0, Math.PI * 2);
  const poly = (pts) => () => pts.forEach(([x, y], i) => (i ? c.lineTo(X(x), Y(y)) : c.moveTo(X(x), Y(y))));
  const mirror = (pts) => [...pts, ...pts.map(([x, y]) => [-x, y]).reverse()];
  const curve = (a, b, d, n = 16) => Array.from({ length: n + 1 }, (_, i) => {
    const t = i / n, u = 1 - t;
    return [u * u * a[0] + 2 * u * t * b[0] + t * t * d[0], u * u * a[1] + 2 * u * t * b[1] + t * t * d[1]];
  });
  const strip = (pts, w0, w1 = w0) => { // pita selebar w mengikuti titik
    const L = [], R = [];
    pts.forEach(([x, y], i) => {
      const [ax, ay] = pts[Math.max(i - 1, 0)], [bx, by] = pts[Math.min(i + 1, pts.length - 1)];
      const n = Math.hypot(bx - ax, by - ay) || 1, w = (w0 + (w1 - w0) * i / (pts.length - 1)) / 2;
      L.push([x - (by - ay) / n * w, y + (bx - ax) / n * w]); R.push([x + (by - ay) / n * w, y - (bx - ax) / n * w]);
    });
    return poly([...L, ...R.reverse()]);
  };

  // rambut belakang + sanggul
  fill(C.hair, ell(0, 0.69, 0.155, 0.2)); fill(C.hair, ell(0, 0.97, 0.075, 0.07));
  // lengan kiri menjuntai, lengan kanan menekuk memegang teratai
  fill(C.skin, strip(curve([-0.16, 0.38], [-0.4, 0.1], [-0.3, -0.22]), 0.07, 0.04));
  const armR = curve([0.16, 0.38], [0.42, 0.18], [0.3, 0.0]);
  fill(C.skin, strip(armR, 0.07, 0.04));
  // rok mengembang + pinggiran emas + lipatan
  fill(C.dark, () => {
    c.moveTo(X(-0.13), Y(-0.12));
    c.bezierCurveTo(X(-0.17), Y(-0.45), X(-0.5), Y(-0.65), X(-0.44), Y(-0.95));
    c.lineTo(X(0.44), Y(-0.95));
    c.bezierCurveTo(X(0.5), Y(-0.65), X(0.17), Y(-0.45), X(0.13), Y(-0.12));
    c.closePath();
  });
  fill(C.gold, poly([[-0.445, -0.95], [0.445, -0.95], [0.455, -0.87], [-0.455, -0.87]]));
  for (const x of [-0.26, -0.13, 0, 0.13, 0.26]) fill(C.cloth, poly([[x - 0.014, -0.86], [x + 0.014, -0.86], [x + 0.009, -0.3], [x - 0.009, -0.3]]), false);
  // badan atas + sabuk emas
  fill(C.cloth, poly(mirror([[0.13, -0.12], [0.15, 0.12], [0.2, 0.3], [0.17, 0.42]])));
  fill(C.gold, poly(mirror([[0.138, -0.14], [0.14, -0.06]])));
  // selendang emas menyilang bahu kiri -> pinggul kanan
  fill(C.gold, strip(curve([-0.17, 0.4], [0.02, 0.25], [0.22, -0.16]), 0.06));
  // leher, wajah, poni, mahkota
  fill(C.skin, poly(mirror([[0.04, 0.42], [0.035, 0.53]])));
  fill(C.skin, ell(0, 0.68, 0.115, 0.15));
  fill(C.hair, () => { c.ellipse(X(0), Y(0.74), 0.118 * K, 0.07 * K, 0, Math.PI, 0); c.closePath(); });
  fill(C.gold, poly([[-0.125, 0.8], [-0.13, 0.9], [-0.07, 0.86], [-0.035, 1.0], [0, 0.88], [0.035, 1.0], [0.07, 0.86], [0.13, 0.9], [0.125, 0.8]]));
  // wajah: mata, alis, bibir
  for (const x of [-0.045, 0.045]) { fill(C.hair, ell(x, 0.675, 0.026, 0.009), false); fill(C.hair, strip(curve([x - 0.03, 0.71], [x, 0.725], [x + 0.03, 0.71], 6), 0.008), false); }
  fill(C.cloth, ell(0, 0.6, 0.022, 0.009), false);
  // teratai
  const [hx, hy] = armR[armR.length - 1];
  fill(C.gold, strip(curve([hx, hy], [hx + 0.03, hy + 0.1], [hx + 0.02, hy + 0.2]), 0.016));
  for (const a of [-0.9, -0.45, 0.45, 0.9, 0]) {
    c.save(); c.translate(X(hx + 0.02), Y(hy + 0.21)); c.rotate(a);
    fill(C.lotus, () => c.ellipse(0, -0.07 * K, 0.035 * K, 0.08 * K, 0, 0, Math.PI * 2));
    c.restore();
  }
  fill(C.gold, ell(hx + 0.02, hy + 0.23, 0.02, 0.02));
  return cv;
}
