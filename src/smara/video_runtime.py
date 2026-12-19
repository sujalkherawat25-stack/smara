"""The page-side parts of Smara's video maker, kept as text so the packaged app needs no extra files.

SEEK_JS is added to every composition page: it moves the whole page to an exact time before each frame is captured, so
CSS animations, scene windows and the page's own drawing land on the same picture every time (no real clock involved).
ENCODER_HTML runs in a second page of the same headless browser: it encodes the captured frames as H.264 and builds,
levels and encodes the sound track as AAC, with WebCodecs. TEMPLATE_HTML is the starter composition the agent copies.
"""

SEEK_JS = r"""
(() => {
  // A fixed random sequence: the same composition gives the same video every time.
  let seed = 20261202;
  Math.random = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
  const num = (v, d) => (v === undefined || v === '' || isNaN(+v)) ? d : +v;
  window.__smaraSeek = async (t) => {
    const root = document.documentElement;
    root.style.setProperty('--t', String(t));
    for (const el of document.querySelectorAll('[data-from]')) {
      const from = num(el.dataset.from, 0), to = num(el.dataset.to, Infinity);
      const fadeIn = num(el.dataset.fade, num(el.dataset.fadeIn, 0)), fadeOut = num(el.dataset.fadeOut, 0);
      const on = t >= from && t < to;
      el.style.visibility = on ? 'visible' : 'hidden';
      if (fadeIn || fadeOut) {
        let o = 1;
        if (fadeIn) o = Math.min(o, Math.max(0, (t - from) / fadeIn));
        if (fadeOut && isFinite(to)) o = Math.min(o, Math.max(0, (to - t) / fadeOut));
        el.style.opacity = String(on ? o : 0);
      }
      const local = Math.max(0, t - from);
      el.style.setProperty('--lt', String(local));
      el.style.setProperty('--p', String(isFinite(to) && to > from ? Math.min(1, local / (to - from)) : 0));
    }
    for (const a of document.getAnimations()) {
      const target = a.effect && a.effect.target;
      const host = target && target.closest ? target.closest('[data-from]') : null;
      const local = host ? t - num(host.dataset.from, 0) : t;
      a.pause();
      a.currentTime = Math.max(0, local * 1000);
    }
    for (const v of document.querySelectorAll('video')) { v.pause(); }
    if (typeof window.onFrame === 'function') await window.onFrame(t);
    const pending = [...document.images].filter(i => !i.complete).map(i => i.decode().catch(() => {}));
    if (pending.length) await Promise.all(pending);
    return true;
  };
  window.__smaraReady = async () => {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    if (typeof window.onReady === 'function') await window.onReady();
    for (const a of document.getAnimations()) a.pause();
    return { scenes: document.querySelectorAll('[data-from]').length, width: innerWidth, height: innerHeight };
  };
})();
"""

ENCODER_HTML = r"""<!doctype html><html><head><meta charset="utf-8"><title>encoder</title></head><body><script>
const b64 = (buf) => { const u = new Uint8Array(buf); let s = ''; for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); return btoa(s); };
const unb64 = (s) => { const bin = atob(s); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return u; };
const out = { video: [], audio: [] };
let venc = null, vdesc = null, vfps = 30, vErr = null;

async function pickCodec(w, h, fps, bitrate) {
  for (const codec of ['avc1.640033', 'avc1.64002a', 'avc1.640028', 'avc1.4d0033', 'avc1.4d0028', 'avc1.42003e', 'avc1.42002a']) {
    const cfg = { codec, width: w, height: h, bitrate, framerate: fps, avc: { format: 'avc' }, bitrateMode: 'variable' };
    try { const r = await VideoEncoder.isConfigSupported(cfg); if (r.supported) return cfg; } catch (e) {}
  }
  throw new Error('This browser cannot make H.264 video');
}
window.startVideo = async (w, h, fps, bitrate) => {
  if (!('VideoEncoder' in window)) throw new Error('This browser has no video encoder (WebCodecs)');
  vfps = fps;
  const cfg = await pickCodec(w, h, fps, bitrate);
  venc = new VideoEncoder({
    output: (chunk, meta) => {
      if (meta && meta.decoderConfig && meta.decoderConfig.description && !vdesc) vdesc = meta.decoderConfig.description;
      const data = new Uint8Array(chunk.byteLength); chunk.copyTo(data);
      out.video.push([b64(data), chunk.timestamp, chunk.duration || Math.round(1e6 / fps), chunk.type === 'key']);
    },
    error: (e) => { vErr = String(e && e.message || e); },
  });
  venc.configure(cfg);
  return cfg.codec;
};
window.addFrame = async (jpeg, index) => {
  if (vErr) throw new Error(vErr);
  const bitmap = await createImageBitmap(new Blob([unb64(jpeg)], { type: 'image/jpeg' }));
  const frame = new VideoFrame(bitmap, { timestamp: Math.round(index * 1e6 / vfps), duration: Math.round(1e6 / vfps) });
  venc.encode(frame, { keyFrame: index % Math.max(1, Math.round(vfps * 2)) === 0 });
  frame.close(); bitmap.close();
  while (venc.encodeQueueSize > 6) await new Promise(r => setTimeout(r, 2));
  return true;
};
window.finishVideo = async () => {
  await venc.flush(); venc.close();
  if (vErr) throw new Error(vErr);
  if (!vdesc) throw new Error('The encoder gave no H.264 header');
  return { description: b64(vdesc instanceof ArrayBuffer ? vdesc : vdesc.buffer.slice(vdesc.byteOffset, vdesc.byteOffset + vdesc.byteLength)), count: out.video.length };
};
window.take = (kind, n) => out[kind].splice(0, n);

// ------------------------------------------------------------------ sound
const SR = 48000;
const midi = (n) => 440 * Math.pow(2, (n - 69) / 12);
let rnd = 7;
const rand = () => { rnd = (rnd * 1664525 + 1013904223) >>> 0; return rnd / 4294967296; };

function noiseBuffer(ctx, seconds) {
  const b = ctx.createBuffer(1, Math.max(1, Math.round(seconds * SR)), SR); const d = b.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = rand() * 2 - 1; return b;
}
function impulse(ctx, seconds, decay) {
  const b = ctx.createBuffer(2, Math.round(seconds * SR), SR);
  for (let c = 0; c < 2; c++) { const d = b.getChannelData(c); for (let i = 0; i < d.length; i++) d[i] = (rand() * 2 - 1) * Math.pow(1 - i / d.length, decay); }
  return b;
}
function tone(ctx, dest, f, t, len, o) {
  o = o || {};
  const osc = ctx.createOscillator(); osc.type = o.type || 'sine'; osc.frequency.setValueAtTime(f, t);
  if (o.to) osc.frequency.exponentialRampToValueAtTime(o.to, t + (o.glide || len));
  if (o.detune) osc.detune.value = o.detune;
  const g = ctx.createGain(); const v = o.vol === undefined ? 0.2 : o.vol, a = o.attack || 0.005, r = o.release || Math.min(0.3, len);
  g.gain.setValueAtTime(0.0001, t); g.gain.linearRampToValueAtTime(v, t + a);
  if (o.decay) g.gain.setTargetAtTime(0.0001, t + a, o.decay); else { g.gain.setValueAtTime(v, Math.max(t + a, t + len - r)); g.gain.linearRampToValueAtTime(0.0001, t + len); }
  let node = osc;
  if (o.lowpass) { const f2 = ctx.createBiquadFilter(); f2.type = 'lowpass'; f2.frequency.value = o.lowpass; osc.connect(f2); node = f2; }
  node.connect(g); g.connect(dest); osc.start(t); osc.stop(t + len + 0.05);
}
function noise(ctx, dest, t, len, o) {
  o = o || {};
  const src = ctx.createBufferSource(); src.buffer = noiseBuffer(ctx, len + 0.1);
  const f = ctx.createBiquadFilter(); f.type = o.filter || 'bandpass'; f.frequency.setValueAtTime(o.freq || 1000, t); f.Q.value = o.q || 0.7;
  if (o.sweepTo) f.frequency.exponentialRampToValueAtTime(o.sweepTo, t + len);
  const g = ctx.createGain(); const v = o.vol === undefined ? 0.2 : o.vol, a = o.attack || 0.003;
  g.gain.setValueAtTime(0.0001, t); g.gain.linearRampToValueAtTime(v, t + a);
  if (o.decay) g.gain.setTargetAtTime(0.0001, t + a, o.decay); else { g.gain.setValueAtTime(v, t + Math.max(a, len - (o.release || 0.05))); g.gain.linearRampToValueAtTime(0.0001, t + len); }
  src.connect(f); f.connect(g); g.connect(dest); src.start(t); src.stop(t + len + 0.05);
}
const MOODS = {
  warm:   { bar: 4.0, chords: [[48, 55, 60, 64], [45, 52, 57, 60], [41, 48, 53, 57], [43, 50, 55, 59]], pluck: 'arp', beat: 1.0 },
  nostalgic: { bar: 4.4, chords: [[45, 52, 57, 60], [41, 48, 53, 57], [48, 55, 60, 64], [43, 50, 55, 59]], pluck: 'box', beat: 1.1 },
  sad:    { bar: 4.8, chords: [[45, 52, 57, 60], [41, 48, 53, 57], [38, 45, 50, 53], [40, 47, 52, 56]], pluck: 'box', beat: 1.2 },
  happy:  { bar: 2.4, chords: [[48, 55, 60, 64], [43, 50, 55, 59], [45, 52, 57, 60], [41, 48, 53, 57]], pluck: 'arp8', beat: 0.6, kick: true },
  upbeat: { bar: 2.0, chords: [[50, 57, 62, 66], [47, 54, 59, 62], [43, 50, 55, 59], [45, 52, 57, 61]], pluck: 'arp8', beat: 0.5, kick: true },
  tense:  { bar: 3.2, chords: [[38, 45, 50, 51], [38, 45, 50, 53]], pluck: 'pulse', beat: 0.8 },
  calm:   { bar: 5.0, chords: [[48, 55, 60, 64], [41, 48, 53, 57], [45, 52, 57, 60], [43, 50, 55, 62]] },
  tanpura:{ bar: 3.0, tanpura: true },
};
function music(ctx, dest, mood, start, end) {
  const m = MOODS[mood] || MOODS.warm;
  const bus = ctx.createGain(); bus.gain.value = 1; bus.connect(dest);
  if (m.tanpura) {
    for (let t = start; t < end - 0.2; t += 0.75) {
      const step = Math.round((t - start) / 0.75) % 4; const n = [43, 48, 48, 36][step];
      for (const [h, v] of [[1, 0.09], [2, 0.05], [3, 0.03], [4, 0.02], [5, 0.012]]) tone(ctx, bus, midi(n) * h, t, Math.min(3.2, end - t), { vol: v, attack: 0.02, decay: 1.1 });
    }
    return;
  }
  let i = 0;
  for (let t = start; t < end - 0.1; t += m.bar, i++) {
    const chord = m.chords[i % m.chords.length]; const len = Math.min(m.bar + 1.2, end - t);
    for (const n of chord) for (const d of [-7, 7]) tone(ctx, bus, midi(n), t, len, { type: 'sawtooth', vol: 0.018, attack: 1.0, release: 1.2, detune: d, lowpass: 900 });
    tone(ctx, bus, midi(chord[0] - 12), t, len, { vol: 0.07, attack: 0.6, release: 1.0 });
    if (m.pluck) {
      const steps = m.pluck === 'arp8' ? Math.round(m.bar / (m.beat / 2)) : Math.round(m.bar / m.beat);
      const gap = m.bar / steps;
      for (let k = 0; k < steps; k++) {
        const tt = t + k * gap; if (tt >= end - 0.05) break;
        if (m.pluck === 'pulse') { tone(ctx, bus, midi(chord[0] - 12), tt, 0.4, { vol: 0.12, decay: 0.12 }); continue; }
        const note = chord[(k * (m.pluck === 'box' ? 3 : 1)) % chord.length] + (m.pluck === 'box' ? 24 : 12);
        tone(ctx, bus, midi(note), tt, 1.6, { vol: m.pluck === 'box' ? 0.05 : 0.04, decay: m.pluck === 'box' ? 0.5 : 0.3 });
        if (m.pluck === 'box') tone(ctx, bus, midi(note) * 3, tt, 0.8, { vol: 0.012, decay: 0.2 });
      }
    }
    if (m.kick) for (let tt = t; tt < Math.min(t + m.bar, end - 0.1); tt += m.beat) tone(ctx, bus, 120, tt, 0.3, { to: 45, glide: 0.12, vol: 0.25, decay: 0.08 });
  }
}
const SFX = {
  chime: (c, d, t) => { tone(c, d, 1318.5, t, 0.9, { vol: 0.18, decay: 0.25 }); tone(c, d, 1975.5, t + 0.12, 1.0, { vol: 0.16, decay: 0.3 }); },
  pop: (c, d, t) => tone(c, d, 700, t, 0.12, { to: 220, glide: 0.08, vol: 0.25, decay: 0.04 }),
  tick: (c, d, t) => { noise(c, d, t, 0.03, { filter: 'highpass', freq: 3000, vol: 0.25, decay: 0.006 }); tone(c, d, 2400, t, 0.03, { vol: 0.06, decay: 0.008 }); },
  clock: (c, d, t, len) => { for (let k = 0; k < Math.max(1, Math.round(len)); k++) SFX.tick(c, d, t + k); },
  whoosh: (c, d, t, len) => noise(c, d, t, len || 0.7, { freq: 300, sweepTo: 3500, q: 1.2, vol: 0.3, attack: (len || 0.7) * 0.6, release: (len || 0.7) * 0.4 }),
  rise: (c, d, t, len) => { len = len || 2; tone(c, d, 180, t, len, { to: 900, glide: len, type: 'sawtooth', vol: 0.05, attack: len * 0.9, release: 0.1, lowpass: 1800 }); noise(c, d, t, len, { freq: 400, sweepTo: 5000, vol: 0.12, attack: len * 0.9, release: 0.1 }); },
  impact: (c, d, t) => { tone(c, d, 70, t, 1.4, { to: 35, glide: 1.0, vol: 0.5, decay: 0.35 }); noise(c, d, t, 0.6, { filter: 'lowpass', freq: 900, vol: 0.35, decay: 0.12 }); },
  heartbeat: (c, d, t, len) => { for (let k = 0; k < Math.max(1, Math.round((len || 1) / 1.0)); k++) { tone(c, d, 62, t + k, 0.3, { vol: 0.5, decay: 0.07 }); tone(c, d, 55, t + k + 0.28, 0.3, { vol: 0.38, decay: 0.07 }); } },
  rain: (c, d, t, len) => { noise(c, d, t, len || 4, { filter: 'lowpass', freq: 2800, vol: 0.09, attack: 0.8, release: 0.8 }); noise(c, d, t, len || 4, { filter: 'highpass', freq: 5000, vol: 0.03, attack: 0.8, release: 0.8 }); },
  applause: (c, d, t, len) => { len = len || 3; for (let k = 0; k < len * 90; k++) noise(c, d, t + rand() * len, 0.04, { freq: 1200 + rand() * 1800, q: 1.5, vol: 0.05 + rand() * 0.06, decay: 0.012 }); },
  typing: (c, d, t, len) => { len = len || 2; for (let k = 0; k < len * 9; k++) noise(c, d, t + k / 9 + rand() * 0.04, 0.03, { filter: 'highpass', freq: 2500 + rand() * 1500, vol: 0.12, decay: 0.008 }); },
  buzz: (c, d, t) => { for (const s of [0, 0.6]) tone(c, d, 150, t + s, 0.4, { type: 'square', vol: 0.06, lowpass: 400, attack: 0.01, release: 0.02 }); },
  shutter: (c, d, t, len) => { len = len || 1.2; for (let k = 0; k < len * 22; k++) noise(c, d, t + k / 22, 0.05, { freq: 900, q: 2, vol: 0.08, decay: 0.02 }); },
  bell: (c, d, t) => { for (const [h, v] of [[1, 0.16], [2.76, 0.07], [5.4, 0.04]]) tone(c, d, 880 * h, t, 2.5, { vol: v, decay: 0.7 }); },
  ding: (c, d, t) => tone(c, d, 1760, t, 0.8, { vol: 0.14, decay: 0.2 }),
};

// ITU-R BS.1770 K-weighting at 48 kHz (the published coefficients), the same measure ffmpeg's ebur128 uses.
function biquad(x, b, a) {
  const y = new Float32Array(x.length); let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
  for (let i = 0; i < x.length; i++) { const v = b[0] * x[i] + b[1] * x1 + b[2] * x2 - a[1] * y1 - a[2] * y2; x2 = x1; x1 = x[i]; y2 = y1; y1 = v; y[i] = v; }
  return y;
}
const SHELF = [[1.53512485958697, -2.69169618940638, 1.19839281085285], [1, -1.69065929318241, 0.73248077421585]];
const HIGHPASS = [[1, -2, 1], [1, -1.99004745483398, 0.99007225036621]];
async function loudness(buffer) {
  const block = Math.round(0.4 * SR), hop = Math.round(0.1 * SR);
  const chans = []; for (let c = 0; c < buffer.numberOfChannels; c++) chans.push(biquad(biquad(buffer.getChannelData(c), SHELF[0], SHELF[1]), HIGHPASS[0], HIGHPASS[1]));
  const k = { length: buffer.length };
  const powers = [];
  for (let s = 0; s + block <= k.length; s += hop) { let p = 0; for (const ch of chans) { let sum = 0; for (let i = s; i < s + block; i++) sum += ch[i] * ch[i]; p += sum / block; } powers.push(p); }
  const lufs = (p) => -0.691 + 10 * Math.log10(p);
  let gated = powers.filter(p => lufs(p) > -70); if (!gated.length) return -Infinity;
  const rel = lufs(gated.reduce((a, b) => a + b, 0) / gated.length) - 10;
  gated = gated.filter(p => lufs(p) > rel); if (!gated.length) return -Infinity;
  return lufs(gated.reduce((a, b) => a + b, 0) / gated.length);
}

window.makeAudio = async (spec) => {
  const total = Math.max(0.1, spec.duration); const length = Math.round(total * SR);
  const ctx = new OfflineAudioContext(2, length, SR);
  const voiceBus = ctx.createGain(), musicBus = ctx.createGain(), sfxBus = ctx.createGain(), reverb = ctx.createConvolver(), wet = ctx.createGain();
  reverb.buffer = impulse(ctx, 2.4, 3); wet.gain.value = 0.22;
  const mg = ctx.createGain();       // the music's duck control
  voiceBus.connect(ctx.destination); sfxBus.connect(ctx.destination); musicBus.connect(mg); mg.connect(ctx.destination);
  mg.connect(reverb); sfxBus.connect(reverb); reverb.connect(wet); wet.connect(ctx.destination);
  const spans = []; const notes = [];
  for (const tr of spec.tracks) {
    const start = Math.max(0, +tr.start || 0); const vol = tr.volume === undefined ? 1 : +tr.volume;
    if (tr.kind === 'file') {
      let buf;
      try { buf = await ctx.decodeAudioData(unb64(tr.data).buffer); } catch (e) { throw new Error('Could not read the sound file ' + tr.name); }
      const src = ctx.createBufferSource(); src.buffer = buf;
      const g = ctx.createGain(); const end = Math.min(total, tr.end === undefined ? start + buf.duration : +tr.end);
      const fi = +tr.fade_in || 0, fo = +tr.fade_out || 0;
      g.gain.setValueAtTime(fi ? 0.0001 : vol, start); if (fi) g.gain.linearRampToValueAtTime(vol, start + fi);
      if (fo) { g.gain.setValueAtTime(vol, Math.max(start, end - fo)); g.gain.linearRampToValueAtTime(0.0001, end); }
      if (tr.rate) src.playbackRate.value = +tr.rate;
      src.connect(g); g.connect(tr.role === 'voice' ? voiceBus : tr.role === 'sfx' ? sfxBus : musicBus);
      src.start(start, +tr.offset || 0); src.stop(end);
      if (tr.role === 'voice') spans.push([start, end]);
      notes.push({ name: tr.name, start, end: +end.toFixed(2) });
    } else if (tr.kind === 'music') {
      const g = ctx.createGain(); g.gain.value = vol; g.connect(musicBus);
      const end = Math.min(total, tr.end === undefined ? total : +tr.end);
      music(ctx, g, tr.mood, start, end);
      const fi = tr.fade_in === undefined ? 1.0 : +tr.fade_in, fo = tr.fade_out === undefined ? 1.5 : +tr.fade_out;
      g.gain.setValueAtTime(0.0001, start); g.gain.linearRampToValueAtTime(vol, start + Math.max(0.01, fi));
      g.gain.setValueAtTime(vol, Math.max(start, end - fo)); g.gain.linearRampToValueAtTime(0.0001, end);
    } else if (tr.kind === 'sfx') {
      const g = ctx.createGain(); g.gain.value = vol; g.connect(sfxBus);
      const make = SFX[tr.name]; if (!make) throw new Error('Unknown sound effect ' + tr.name);
      make(ctx, g, start, tr.length === undefined ? undefined : +tr.length);
    } else if (tr.kind === 'silence') {
      // A hard quiet moment: everything but the voice drops out (the freeze-frame beat).
      const s = start, e = Math.min(total, +tr.end || start + 1);
      for (const bus of [musicBus, sfxBus]) { bus.gain.setValueAtTime(1, Math.max(0, s - 0.08)); bus.gain.linearRampToValueAtTime(0.0001, s); bus.gain.setValueAtTime(0.0001, e); bus.gain.linearRampToValueAtTime(1, e + 0.25); }
    }
  }
  // Music steps back while someone speaks.
  const duck = spec.duck === undefined ? 0.35 : +spec.duck;
  spans.sort((a, b) => a[0] - b[0]);
  const merged = []; for (const [s, e] of spans) { if (merged.length && s - 0.6 <= merged[merged.length - 1][1]) merged[merged.length - 1][1] = Math.max(merged[merged.length - 1][1], e); else merged.push([s, e]); }
  for (const [s, e] of merged) { mg.gain.setValueAtTime(1, Math.max(0, s - 0.25)); mg.gain.linearRampToValueAtTime(duck, s); mg.gain.setValueAtTime(duck, e); mg.gain.linearRampToValueAtTime(1, e + 0.4); }
  const mixed = await ctx.startRendering();
  const before = await loudness(mixed);
  const target = spec.target_lufs === undefined ? -14 : +spec.target_lufs;
  // Level to the target, with a soft limiter keeping peaks under -1 dB. The limiter takes a little loudness back, so
  // measure again and correct once more from the original mix.
  const original = [mixed.getChannelData(0).slice(), mixed.getChannelData(1).slice()];
  let gain = isFinite(before) ? Math.min(10, Math.pow(10, (target - before) / 20)) : 1;
  // Ceiling -2.5 dB on samples: AAC and the peaks between samples add up to about 1.5 dB, so the file stays under -1 dB true peak.
  let peak = 0, after = before; const knee = 0.55, room = 0.75 - knee;
  for (let pass = 0; pass < 3; pass++) {
    peak = 0;
    for (let c = 0; c < 2; c++) { const d = mixed.getChannelData(c), o = original[c]; for (let i = 0; i < d.length; i++) { let x = o[i] * gain; const a = Math.abs(x); if (a > knee) x = Math.sign(x) * (knee + room * Math.tanh((a - knee) / room)); d[i] = x; if (Math.abs(x) > peak) peak = Math.abs(x); } }
    after = await loudness(mixed);
    if (!isFinite(after) || Math.abs(after - target) < 0.3) break;
    gain = Math.min(10, gain * Math.pow(10, (target - after) / 20));
  }
  // AAC
  let adesc = null, aErr = null;
  const aenc = new AudioEncoder({ output: (chunk, meta) => { if (meta && meta.decoderConfig && meta.decoderConfig.description && !adesc) adesc = meta.decoderConfig.description; const data = new Uint8Array(chunk.byteLength); chunk.copyTo(data); out.audio.push([b64(data), chunk.timestamp, chunk.duration || 0, true]); }, error: (e) => { aErr = String(e && e.message || e); } });
  const acfg = { codec: 'mp4a.40.2', sampleRate: SR, numberOfChannels: 2, bitrate: 192000 };
  const ok = await AudioEncoder.isConfigSupported(acfg); if (!ok.supported) throw new Error('This browser cannot make AAC sound');
  aenc.configure(acfg);
  const L = mixed.getChannelData(0), R = mixed.getChannelData(1); const step = 1024 * 16;
  for (let s = 0; s < length; s += step) {
    const n = Math.min(step, length - s); const planar = new Float32Array(n * 2); planar.set(L.subarray(s, s + n), 0); planar.set(R.subarray(s, s + n), n);
    const data = new AudioData({ format: 'f32-planar', sampleRate: SR, numberOfFrames: n, numberOfChannels: 2, timestamp: Math.round(s * 1e6 / SR), data: planar });
    aenc.encode(data); data.close();
    while (aenc.encodeQueueSize > 8) await new Promise(r => setTimeout(r, 2));
  }
  await aenc.flush(); aenc.close(); if (aErr) throw new Error(aErr);
  const desc = adesc ? b64(adesc instanceof ArrayBuffer ? adesc : adesc.buffer.slice(adesc.byteOffset, adesc.byteOffset + adesc.byteLength)) : null;
  return { description: desc, count: out.audio.length, lufs_before: isFinite(before) ? +before.toFixed(1) : null, lufs: isFinite(after) ? +after.toFixed(1) : null,
           peak_db: peak > 0 ? +(20 * Math.log10(peak)).toFixed(1) : null, files: notes };
};
</script></body></html>"""

TEMPLATE_HTML = r"""<!doctype html>
<html lang="hi"><head><meta charset="utf-8">
<title>__TITLE__</title>
<!--
  Smara video composition. Rendered with video_render; preview frames with video_stills.
  HOW TIME WORKS (no real clock is used):
  - Any element with data-from / data-to (seconds) shows only in that window. data-fade="0.4" fades it in,
    data-fade-out="0.4" fades it out. Use one <section class="scene"> per shot.
  - CSS animations inside an element with data-from start at that element's data-from (scene time). Use
    animation-delay for later moments inside the shot. Elements outside any data-from run on the whole video's time.
  - CSS variables: --t (video seconds, on <html>), --lt (seconds since the scene started) and --p (0..1 through the
    scene) on every data-from element, for calc() effects.
  - For drawing in JS (canvas, counters), set window.onFrame = (t) => { ... } and draw for time t. Never use
    setTimeout, setInterval or requestAnimationFrame for motion; they are not captured. Math.random is fixed per render.
  - Pictures: only files inside the project folder (relative paths). No internet: web fonts and links do not load.
    Hindi text: use the "Nirmala UI" font, which every Windows PC has.
  SAFE ZONES for 1080x1920 reels: keep words between 230px and 1500px from the top; Instagram and WhatsApp cover the
  bottom ~380px and top ~200px.
-->
<style>
  :root { --w: __W__px; --h: __H__px; --ink: #fff8ef; --accent: #ffb547; --teal: #1fb5a6; --night: #12141f;
          font-family: "Nirmala UI", "Segoe UI", system-ui, sans-serif; }
  html, body { margin: 0; width: var(--w); height: var(--h); overflow: hidden; background: var(--night); color: var(--ink); }
  .scene { position: absolute; inset: 0; overflow: hidden; }
  .fill { position: absolute; inset: 0; }
  .center { display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; }
  /* camera moves */
  .kenburns { animation: kb 7s linear both; transform-origin: 50% 40%; }
  @keyframes kb { from { transform: scale(1.0) } to { transform: scale(1.14) translateY(-2%) } }
  .push-in { animation: push 4s cubic-bezier(.3,0,.2,1) both; }
  @keyframes push { from { transform: scale(1) } to { transform: scale(1.25) } }
  .shake { animation: shake .5s linear both; }
  @keyframes shake { 0%,100% { transform: translate(0,0) } 20% { transform: translate(-14px,6px) } 40% { transform: translate(12px,-8px) } 60% { transform: translate(-8px,4px) } 80% { transform: translate(6px,-3px) } }
  /* text in */
  .fade-up { animation: fadeUp .9s cubic-bezier(.2,.7,.2,1) both; }
  @keyframes fadeUp { from { opacity: 0; transform: translateY(40px) } to { opacity: 1; transform: none } }
  .pop { animation: pop .45s cubic-bezier(.2,1.6,.4,1) both; }
  @keyframes pop { from { opacity: 0; transform: scale(.6) } to { opacity: 1; transform: none } }
  .type { overflow: hidden; white-space: nowrap; animation: type 1.6s steps(28) both; }
  @keyframes type { from { max-width: 0 } to { max-width: 100% } }
  /* looks */
  .sepia { filter: sepia(.85) contrast(1.05) brightness(.92); }
  .grey { filter: grayscale(1) brightness(.9); }
  .vignette { position: absolute; inset: 0; pointer-events: none; background: radial-gradient(ellipse at 50% 45%, transparent 45%, rgba(0,0,0,.65) 100%); }
  .grain { position: absolute; inset: -10%; pointer-events: none; opacity: .13; mix-blend-mode: overlay; animation: grain .5s steps(5) infinite;
           background-image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='300' height='300'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='3'/></filter><rect width='300' height='300' filter='url(%23n)'/></svg>"); }
  @keyframes grain { 0% { transform: translate(0,0) } 25% { transform: translate(-3%,2%) } 50% { transform: translate(2%,-3%) } 75% { transform: translate(-2%,-1%) } 100% { transform: translate(1%,3%) } }
  /* words */
  .title { font-size: 96px; font-weight: 800; line-height: 1.15; letter-spacing: -1px; text-shadow: 0 6px 30px rgba(0,0,0,.6); }
  .sub { font-size: 46px; opacity: .85; margin-top: 24px; }
  .caption { position: absolute; left: 70px; right: 70px; top: 1290px; text-align: center; font-size: 52px; font-weight: 700; line-height: 1.3;
             padding: 14px 24px; border-radius: 22px; background: rgba(0,0,0,.42); text-shadow: 0 2px 8px rgba(0,0,0,.8); }
  .label { position: absolute; left: 60px; top: 210px; font-size: 26px; opacity: .7; padding: 6px 14px; border-radius: 999px; background: rgba(0,0,0,.35); }
  /* phone chat */
  .phone { position: absolute; left: 160px; top: 330px; width: 760px; height: 1180px; border-radius: 70px; background: #0d1117; box-shadow: 0 30px 80px rgba(0,0,0,.6);
           border: 14px solid #222; overflow: hidden; display: flex; flex-direction: column; gap: 22px; padding: 120px 34px 34px; box-sizing: border-box; }
  .bubble { max-width: 82%; font-size: 36px; line-height: 1.35; padding: 20px 26px; border-radius: 30px; animation: pop .4s cubic-bezier(.2,1.5,.4,1) both; }
  .bubble.me { align-self: flex-end; background: #1f6f5f; border-bottom-right-radius: 8px; }
  .bubble.them { align-self: flex-start; background: #262b36; border-bottom-left-radius: 8px; }
</style></head>
<body>
  <!-- Shot 1 (0 - 3.5 s): hook. Its words are on screen from the very first frame (no fade-in): the first frame is the cover. -->
  <section class="scene center" data-from="0" data-to="3.5" style="background: linear-gradient(160deg,#1b1f3a,#3a1f2b)">
    <div class="fill kenburns" style="background: radial-gradient(circle at 30% 30%, rgba(255,181,71,.35), transparent 55%)"></div>
    <div class="title">__TITLE__</div>
    <div class="sub fade-up" style="animation-delay:.5s">पहली लाइन यहाँ</div>
  </section>

  <!-- Shot 2 (3.5 - 7 s): a chat on the phone. Bubbles appear one after another. -->
  <section class="scene" data-from="3.5" data-to="7" data-fade="0.3" style="background: linear-gradient(180deg,#10141f,#1c2333)">
    <div class="phone">
      <div class="bubble me" style="animation-delay:.3s">यहाँ मालिक का सवाल</div>
      <div class="bubble them" style="animation-delay:1.4s">यहाँ असली जवाब (शब्दशः)</div>
    </div>
  </section>

  <!-- Shot 3 (7 - 10 s): end card. -->
  <section class="scene center" data-from="7" data-to="10" data-fade="0.4" style="background: #0f1a1a">
    <div class="title pop" style="color: var(--accent)">Smara</div>
    <div class="sub fade-up" style="animation-delay:.6s">आख़िरी लाइन</div>
  </section>

  <!-- Captions: one per spoken line, timed to the voice. -->
  <div class="caption" data-from="0.4" data-to="3.3">यहाँ पहली बोली गई लाइन</div>

  <div class="grain"></div>
  <div class="vignette"></div>
  <script>
    // Optional drawing for exact time t (seconds). Example: nothing.
    window.onFrame = (t) => {};
  </script>
</body></html>
"""
