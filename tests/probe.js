// Collects what an ordinary fingerprinting script would. Body of an async
// function; run through Marionette.js(). Returns a flat, JSON-safe object.
const hash = async data => {
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data;
  const d = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(d)].slice(0, 8).map(b => b.toString(16).padStart(2, "0")).join("");
};
const canvas = document.createElement("canvas");
canvas.width = 240; canvas.height = 60;
const c = canvas.getContext("2d");
c.fillStyle = "#f60"; c.fillRect(100, 1, 62, 20);
c.fillStyle = "#069"; c.font = "15px Arial"; c.fillText("Passerby probe, 1.2!", 2, 15);
c.fillStyle = "rgba(102,204,0,.7)"; c.fillText("Passerby probe, 1.2!", 4, 17);
const canvasHash = await hash(canvas.toDataURL());
const canvasAgain = await hash(canvas.toDataURL());

const gl = document.createElement("canvas").getContext("webgl");
const dbg = gl && gl.getExtension("WEBGL_debug_renderer_info");

const audio = new OfflineAudioContext(1, 5000, 44100);
const osc = audio.createOscillator(), comp = audio.createDynamicsCompressor();
osc.type = "triangle"; osc.frequency.value = 10000;
osc.connect(comp); comp.connect(audio.destination); osc.start(0);
const samples = (await audio.startRendering()).getChannelData(0);

// A font is present when text measures differently from every generic fallback.
const measure = document.createElement("canvas").getContext("2d");
const width = f => { measure.font = "72px " + f; return measure.measureText("mmmwwwlli10O").width; };
const fonts = (window.__probeFonts || []).filter(f =>
  ["monospace", "serif", "sans-serif"].every(g => width(`"${f}",${g}`) !== width(g)));

const iceLeak = await new Promise(done => {
  if (typeof RTCPeerConnection === "undefined") return done("unavailable");
  const seen = [], pc = new RTCPeerConnection();
  pc.createDataChannel("x");
  pc.onicecandidate = e => e.candidate ? seen.push(e.candidate.candidate) : (pc.close(), done(seen));
  pc.createOffer().then(o => pc.setLocalDescription(o));
  setTimeout(() => done(seen), 3000);
});
const intl = Intl.DateTimeFormat().resolvedOptions();
return {
  userAgent: navigator.userAgent, platform: navigator.platform, oscpu: navigator.oscpu,
  languages: navigator.languages.join(), intlLocale: intl.locale,
  timezone: intl.timeZone, offset: new Date(2026, 0, 15).getTimezoneOffset(),
  cores: navigator.hardwareConcurrency, touch: navigator.maxTouchPoints,
  screen: [screen.width, screen.height, screen.availWidth, screen.availHeight, screen.colorDepth].join(),
  outer: [outerWidth, outerHeight].join(), inner: [innerWidth, innerHeight].join(),
  dpr: devicePixelRatio, dark: matchMedia("(prefers-color-scheme: dark)").matches,
  glVendor: dbg && gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL),
  glRenderer: dbg && gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL),
  canvasHash, canvasStable: canvasHash === canvasAgain,
  audioHash: await hash(new Uint8Array(samples.buffer)),
  fonts: fonts.join(), gpc: navigator.globalPrivacyControl, dnt: navigator.doNotTrack,
  webrtc: iceLeak,
};
