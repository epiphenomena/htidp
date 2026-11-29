// QR codes: drawing one as SVG, and reading one from the camera.
import qrcode from "../vendor/qrcode.mjs";

const SVG = "http://www.w3.org/2000/svg";

export function qrSvg(text, label) {
  const qr = qrcode(0, "M");
  qr.addData(text);
  qr.make();
  const n = qr.getModuleCount();
  const quiet = 2;
  let d = "";
  for (let y = 0; y < n; y++) {
    for (let x = 0; x < n; x++) if (qr.isDark(y, x)) d += `M${x + quiet} ${y + quiet}h1v1h-1z`;
  }
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", `0 0 ${n + quiet * 2} ${n + quiet * 2}`);
  svg.setAttribute("shape-rendering", "crispEdges");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", label || "QR code");
  const path = document.createElementNS(SVG, "path");
  path.setAttribute("d", d);
  path.setAttribute("fill", "#000");
  svg.appendChild(path);
  return svg;
}

let jsQRLoading = null;
function loadJsQR() {
  if (self.jsQR) return Promise.resolve(self.jsQR);
  jsQRLoading ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = new URL("../vendor/jsQR.js", import.meta.url).href;
    s.onload = () => resolve(self.jsQR);
    s.onerror = () => reject(new Error("The QR reader did not load."));
    document.head.appendChild(s);
  });
  return jsQRLoading;
}

// Start the camera in `video` and call onText with the first QR code read. Answers stop().
export async function scan(video, onText) {
  const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
  video.srcObject = stream;
  video.setAttribute("playsinline", "");
  video.muted = true;
  await video.play();
  let stopped = false;
  const stop = () => {
    stopped = true;
    for (const t of stream.getTracks()) t.stop();
    video.srcObject = null;
  };
  let detect;
  if ("BarcodeDetector" in self && (await BarcodeDetector.getSupportedFormats?.())?.includes("qr_code")) {
    const det = new BarcodeDetector({ formats: ["qr_code"] });
    detect = async () => (await det.detect(video))[0]?.rawValue;
  } else {
    const jsQR = await loadJsQR();
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    detect = async () => {
      const w = video.videoWidth, hgt = video.videoHeight;
      if (!w || !hgt) return null;
      const scale = Math.min(1, 640 / Math.max(w, hgt));
      canvas.width = Math.round(w * scale);
      canvas.height = Math.round(hgt * scale);
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
      return jsQR(img.data, img.width, img.height, { inversionAttempts: "dontInvert" })?.data;
    };
  }
  const tick = async () => {
    if (stopped) return;
    try {
      const text = await detect();
      if (text && !stopped) { stop(); onText(text); return; }
    } catch { /* a frame that could not be read */ }
    setTimeout(tick, 180);
  };
  tick();
  return stop;
}
