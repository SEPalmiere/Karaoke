/* Palmiere_Karaoke — interface */
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt = t => { t = Math.max(0, t || 0); return String(Math.floor(t / 60)).padStart(2, '0') + ':' + String(Math.floor(t % 60)).padStart(2, '0'); };
async function api(url, opts = {}) {
  const r = await fetch(url, opts);
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new Error(m); }
  return r.json();
}
function toast(msg, ms = 3500) { const t = $('#toast'); t.textContent = msg; t.classList.add('on'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('on'), ms); }
let SONGS = [];
/* ajuste de sincronia da letra (latência do fone/Bluetooth). + = letra mais tarde */
let SYNC = 0; try { SYNC = +localStorage.getItem('pk_sync') || 0; } catch {}
function setSync(v) {
  SYNC = +v; try { localStorage.setItem('pk_sync', SYNC); } catch {}
  document.querySelectorAll('.sync').forEach(i => i.value = SYNC);
  document.querySelectorAll('.syncv').forEach(b => b.textContent = (SYNC > 0 ? '+' : '') + SYNC + ' ms');
}
document.querySelectorAll('.sync').forEach(i => i.oninput = e => setSync(e.target.value));
setSync(SYNC);

/* ---------------- abas ---------------- */
document.querySelectorAll('.tabbtn').forEach(b => b.onclick = () => {
  document.querySelectorAll('.tabbtn').forEach(x => x.classList.toggle('active', x === b));
  document.querySelectorAll('.tab').forEach(x => x.classList.toggle('active', x.id === 'tab-' + b.dataset.tab));
  if (b.dataset.tab !== 'karaoke') KP.stop(true);
  if (b.dataset.tab !== 'treino') TP.stop(true);
  if (b.dataset.tab !== 'aula') AP.stop(true);
  if (b.dataset.tab !== 'festa' && FP.playing) { FESTA.parando = true; FESTA.rodando = false; FP.stop(false); }
  if (b.dataset.tab === 'festa') renderFesta();
  if (b.dataset.tab === 'aula') aulaPerfil();
  if (b.dataset.tab === 'progresso') carregarProgresso();
  if (b.dataset.tab !== 'audio') window.AUDIO?.sair?.(); else window.AUDIO?.entrar?.();
  refreshSongs();
});

/* ---------------- microfone (AudioWorklet, com fallback para ScriptProcessor) ---------------- */
const WORKLET = `class PKRec extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Float32Array(4096); this.n = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) for (let i = 0; i < ch.length; i++) { this.buf[this.n++] = ch[i]; if (this.n === this.buf.length) { this.port.postMessage(this.buf.slice(0)); this.n = 0; } }
    return true;
  }
}
registerProcessor('pk-rec', PKRec);`;
/* configuração de áudio (guardada no navegador): microfone, saída, ganho, sensibilidade */
const MICCFG = (() => {
  const d = { entrada: '', saida: '', ganho_db: 0, eco: false, ruido: false, agc: false, limiar: 0.012 };
  try { return { ...d, ...JSON.parse(localStorage.getItem('pk_audio') || '{}') }; } catch { return d; }
})();
const salvarMicCfg = () => { try { localStorage.setItem('pk_audio', JSON.stringify(MICCFG)); } catch { } };
/* tradução dos erros do navegador para o que fazer de fato (Windows 11 + Chrome/Edge) */
function erroMic(e) {
  const n = e?.name || '';
  if (!window.isSecureContext) return 'O navegador só libera o microfone em endereço seguro: abra http://127.0.0.1:7865 ou http://localhost:7865 (não o IP da rede).';
  if (n === 'NoAPI') return 'Este navegador não oferece acesso ao microfone. Use o Chrome ou o Edge atualizados.';
  if (n === 'NotAllowedError' || n === 'SecurityError') return 'O microfone está bloqueado. Clique no cadeado ao lado do endereço → Microfone → Permitir, e recarregue. Confira também Windows → Configurações → Privacidade e segurança → Microfone.';
  if (n === 'NotFoundError') return 'Nenhum microfone encontrado. Conecte um e confira em Windows → Configurações → Sistema → Som → Entrada.';
  if (n === 'NotReadableError' || n === 'AbortError') return 'O microfone está ocupado ou travado. Feche Zoom, Teams, Discord, OBS ou outras abas que o usem e tente de novo.';
  if (n === 'OverconstrainedError') return 'O microfone escolhido não aceita esta configuração. Escolha outro na aba Áudio.';
  return e?.message || 'erro desconhecido';
}
/* a saída de som escolhida vale para TODOS os áudios da ferramenta (instrumental, guia, voz do professor) */
const _play = HTMLMediaElement.prototype.play;
HTMLMediaElement.prototype.play = function () {
  if (MICCFG.saida && this.setSinkId && this.sinkId !== MICCFG.saida) this.setSinkId(MICCFG.saida).catch(() => { });
  return _play.apply(this, arguments);
};
const Mic = {
  ctx: null, analyser: null, buf: null, chunks: [], recording: false, modo: '', stream: null, src: null, gain: null,
  sr: 48000, rotulo: '', aviso: '', _p: null,
  vivo() { return !!(this.ctx && this.stream && this.stream.getAudioTracks().some(t => t.readyState === 'live')); },
  async init() {
    if (this.vivo()) { if (this.ctx.state === 'suspended') await this.ctx.resume(); return; }
    return this._p || (this._p = this._abrir().finally(() => { this._p = null; }));
  },
  async _abrir() {
    this.fechar(); this.aviso = '';
    if (!navigator.mediaDevices?.getUserMedia) throw Object.assign(new Error('sem API'), { name: 'NoAPI' });
    const base = { echoCancellation: MICCFG.eco, noiseSuppression: MICCFG.ruido, autoGainControl: MICCFG.agc, channelCount: 1 };
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: MICCFG.entrada ? { ...base, deviceId: { exact: MICCFG.entrada } } : base });
    } catch (e) {
      if (MICCFG.entrada && (e.name === 'OverconstrainedError' || e.name === 'NotFoundError')) {
        MICCFG.entrada = ''; salvarMicCfg();                      // o microfone salvo sumiu: volta ao padrão do Windows
        stream = await navigator.mediaDevices.getUserMedia({ audio: base });
        this.aviso = 'O microfone escolhido não foi encontrado; usando o padrão do sistema.';
      } else throw e;
    }
    this.stream = stream; const tr = stream.getAudioTracks()[0];
    this.rotulo = tr?.label || ''; tr.onended = () => { this.fechar(); window.AUDIO?.aoPerder?.(); };
    this.ctx = new (window.AudioContext || window.webkitAudioContext)({ latencyHint: 'interactive' });
    this.sr = this.ctx.sampleRate;
    if (MICCFG.saida && this.ctx.setSinkId) this.ctx.setSinkId(MICCFG.saida).catch(() => { });
    if (this.ctx.state === 'suspended') await this.ctx.resume();
    this.src = this.ctx.createMediaStreamSource(stream);
    this.gain = this.ctx.createGain(); this.gain.gain.value = Math.pow(10, MICCFG.ganho_db / 20);
    this.analyser = this.ctx.createAnalyser(); this.analyser.fftSize = 2048; this.buf = new Float32Array(2048);
    this.src.connect(this.gain); this.gain.connect(this.analyser);
    const mute = this.ctx.createGain(); mute.gain.value = 0; mute.connect(this.ctx.destination);
    try {
      const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
      await this.ctx.audioWorklet.addModule(url); URL.revokeObjectURL(url);
      const node = new AudioWorkletNode(this.ctx, 'pk-rec', { numberOfInputs: 1, numberOfOutputs: 1, channelCount: 1 });
      node.port.onmessage = e => { if (this.recording) this.chunks.push(e.data); };
      this.gain.connect(node); node.connect(mute); this.modo = 'AudioWorklet';
    } catch (err) {                       // navegadores antigos
      console.warn('AudioWorklet indisponível, usando ScriptProcessor:', err);
      const proc = this.ctx.createScriptProcessor(4096, 1, 1);
      proc.onaudioprocess = e => { if (this.recording) this.chunks.push(new Float32Array(e.inputBuffer.getChannelData(0))); };
      this.gain.connect(proc); proc.connect(mute); this.modo = 'ScriptProcessor';
    }
  },
  fechar() {
    this.recording = false;
    try { this.stream?.getTracks().forEach(t => { t.onended = null; t.stop(); }); } catch { }
    try { this.ctx?.close(); } catch { }
    this.stream = this.ctx = this.analyser = this.src = this.gain = null;
  },
  async reabrir() { this.fechar(); await this.init(); },
  setGanho(db) { MICCFG.ganho_db = +db; salvarMicCfg(); if (this.gain) this.gain.gain.value = Math.pow(10, db / 20); },
  start() { this.chunks = []; this.recording = true; },
  stop() { this.recording = false; return encodeWav(this.chunks, this.sr, 16000); },
  pitch() { if (!this.analyser) return null; this.analyser.getFloatTimeDomainData(this.buf); return autoCorrelate(this.buf, this.sr); },
  medir() {                                    // rms e pico atuais (já com o ganho aplicado)
    if (!this.analyser) return null; this.analyser.getFloatTimeDomainData(this.buf);
    let s = 0, p = 0; for (let i = 0; i < this.buf.length; i++) { const v = this.buf[i]; s += v * v; const a = Math.abs(v); if (a > p) p = a; }
    const rms = Math.sqrt(s / this.buf.length);
    return { rms, pico: p, db: 20 * Math.log10(rms + 1e-9), dbPico: 20 * Math.log10(p + 1e-9) };
  },
  nivel() {                                    // volume da sua voz agora, 0–1 (−60 dB … −10 dB)
    const m = this.medir(); if (!m) return 0;
    return Math.max(0, Math.min(1, (m.db + 60) / 50));
  }
};

function encodeWav(chunks, srIn, srOut) {
  const len = chunks.reduce((a, c) => a + c.length, 0); const data = new Float32Array(len);
  let o = 0; for (const c of chunks) { data.set(c, o); o += c.length; }
  const ratio = srIn / srOut, n = Math.floor(len / ratio), out = new Int16Array(n);
  for (let i = 0; i < n; i++) {           // média da janela = filtro anti-aliasing simples
    const a = Math.floor(i * ratio), b = Math.max(a + 1, Math.floor((i + 1) * ratio)); let s = 0;
    for (let j = a; j < b && j < len; j++) s += data[j];
    out[i] = Math.max(-1, Math.min(1, s / (b - a))) * 32767;
  }
  const buf = new ArrayBuffer(44 + n * 2), dv = new DataView(buf);
  const w = (p, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(p + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); dv.setUint32(4, 36 + n * 2, true); w(8, 'WAVE'); w(12, 'fmt '); dv.setUint32(16, 16, true);
  dv.setUint16(20, 1, true); dv.setUint16(22, 1, true); dv.setUint32(24, srOut, true); dv.setUint32(28, srOut * 2, true);
  dv.setUint16(32, 2, true); dv.setUint16(34, 16, true); w(36, 'data'); dv.setUint32(40, n * 2, true);
  new Int16Array(buf, 44).set(out);
  return new Blob([buf], { type: 'audio/wav' });
}

function autoCorrelate(buf, sr) {
  let SIZE = buf.length, rms = 0;
  for (let i = 0; i < SIZE; i++) rms += buf[i] * buf[i];
  if (Math.sqrt(rms / SIZE) < MICCFG.limiar) return null;
  const maxLag = Math.min(SIZE >> 1, Math.floor(sr / 65)), c = new Float32Array(maxLag);
  for (let i = 0; i < maxLag; i++) { let s = 0; for (let j = 0; j < SIZE - i; j++) s += buf[j] * buf[j + i]; c[i] = s; }
  let d = 0; while (d < maxLag - 1 && c[d] > c[d + 1]) d++;
  let mv = -1, mp = -1; for (let i = d; i < maxLag; i++) if (c[i] > mv) { mv = c[i]; mp = i; }
  if (mp <= 0 || mv < c[0] * 0.5) return null;
  let T0 = mp; const x1 = c[mp - 1], x2 = c[mp], x3 = c[mp + 1] ?? x2, a = (x1 + x3 - 2 * x2) / 2, b = (x3 - x1) / 2;
  if (a) T0 -= b / (2 * a);
  const f = sr / T0; return f >= 65 && f <= 1100 ? f : null;
}

/* ---------------- palco (2ª tela) ---------------- */
const PALCO = 'BroadcastChannel' in window ? new BroadcastChannel('pk_palco') : null;
const palcoMsg = m => { try { PALCO && PALCO.postMessage(m); } catch { } };

/* ---------------- player compartilhado ---------------- */
/* idiomas das músicas */
const IDIOMAS = { pt: ['🇧🇷', 'Português'], en: ['🇺🇸', 'Inglês'], es: ['🇪🇸', 'Espanhol'], fr: ['🇫🇷', 'Francês'],
  it: ['🇮🇹', 'Italiano'], de: ['🇩🇪', 'Alemão'], ja: ['🇯🇵', 'Japonês'] };
const nomeIdioma = l => IDIOMAS[l] ? IDIOMAS[l].join(' ') : (l ? '🌐 ' + l : '');
/* 1ª voz (amarelo) × 2ª voz (azul, itálico) × as duas juntas (rosa) */
const semPar = t => String(t ?? '').replace(/[()\[\]（）]/g, '').trim();
const linhaVozes = l => !l ? '' : (l.palavras?.length && l.palavras.some(w => w.v && w.v !== 'p'))
  ? l.palavras.map(w => `<span class="t-${w.v || 'p'}">${esc(semPar(w.w))}</span>`).filter(x => !x.endsWith('></span>')).join(' ')
  : esc(semPar(l.texto));
const ROTULO_LIVE = p => p >= 85 ? ['Perfeito!', 'top'] : p >= 70 ? ['Ótimo!', 'bom'] : p >= 50 ? ['Bom', 'ok'] : ['Atenção à melodia', 'ruim'];
class Player {
  constructor(p, opts = {}) {
    this.p = p; this.wave = $(`#${p}Wave`); this.lyr = $(`#${p}Lyrics`); this.canvas = $(`#${p}Pitch`); this.timeEl = $(`#${p}Time`);
    this.liveEl = $(`#${p}Live`); this.palco = !!opts.palco; this.dueto = !!opts.dueto; this.cantor = '';
    this.ws = null; this.song = null; this.lines = []; this.ref = null; this.trail = []; this.playing = false; this.recording = false;
    this.endAt = null; this.rate = 1; this.onDone = null; this.lastLine = -99; this.frame = 0;
    this.tr = 0; this.parte = 'solo'; this.fx = null; this.busy = Promise.resolve(); this.carga = 0;
    this.guide = new Audio(); this.guide.preload = 'auto'; this.guide.volume = 0;
    this.other = new Audio(); this.other.preload = 'auto'; this.other.volume = 0.8;
    this.resetLive(); this.uEnv = []; this.nivelSuave = 0;
    this.loop = this.loop.bind(this); requestAnimationFrame(this.loop);
  }
  get refParte() { return this.parte === 'dueto_segunda' ? 'segunda' : 'principal'; }
  async load(slug) {
    this.stop(true); if (this.p === 'k') window.Mix?.limpar?.();
    const carga = ++this.carga;
    const d = await api(`/api/musicas/${slug}`);
    this.song = d; this.lines = d.legenda.linhas; this.tr = 0; this.parte = 'solo';
    this.ref = await api(`/api/musicas/${slug}/pitch`);
    this.montarCum(); this.prepararTrechos(d.duracao);
    if (this.ws) this.ws.destroy();
    this.ws = WaveSurfer.create({
      container: this.wave, height: 96, waveColor: 'rgba(255,255,255,.22)', progressColor: ['#ff4fd8', '#7a5cff'],
      cursorColor: '#ffe14d', cursorWidth: 2, barWidth: 3, barGap: 2, barRadius: 3, normalize: true,
      url: d.urls.instrumental, peaks: [d.peaks], duration: d.duracao, dragToSeek: true
    });
    this.ws.on('finish', () => this.finish());
    this.ws.on('interaction', () => this.syncGuide(true));
    this.fx = { instrumental: d.urls.instrumental, guia: d.urls.guia || d.urls.vocal, segunda: d.urls.segunda };
    this.aplicarFontes();
    $(`#${this.p}Title`).textContent = d.artista && d.artista !== 'Sem artista' ? `${d.artista} — ${d.titulo}` : d.titulo;
    $(`#${this.p}Lang`).textContent = nomeIdioma(d.idioma);
    this.lyr.classList.toggle('ja', d.idioma === 'ja');
    let lg = $(`#${this.p}VozLeg`);
    if (!lg) { lg = document.createElement('span'); lg.id = `${this.p}VozLeg`; lg.className = 'vozleg'; $(`#${this.p}Lang`).before(lg); }
    const vz = d.legenda.vozes || {};
    lg.innerHTML = vz.tem_segunda ? '<i class="c1"></i>1ª voz <i class="c2"></i>2ª voz <i class="c12"></i>juntas' : '';
    this.lastLine = -99; this.trail = []; this.resetLive();
    if (this.palco) palcoMsg({ tipo: 'musica', titulo: d.titulo, artista: d.artista, cantor: this.cantor });
    Extras.aoCarregar(this, carga);
    return d;
  }
  /* barra com todos os trechos cantados da música + onde você cantou (resolução de 0,25 s) */
  prepararTrechos(dur) {
    this.trechos = this.ref.trechos || []; this.uEnv = [];
    this.cantei = new Uint8Array(Math.ceil((dur || 1) * 4) + 1);
    if (!this.barra) {
      this.barra = document.createElement('canvas'); this.barra.className = 'trechosbar';
      this.barra.title = 'Trechos cantados (roxo) e onde você cantou (verde). Clique para ir ao ponto.';
      this.wave.after(this.barra);
      this.barra.onclick = e => {
        if (!this.ws || this.recording) return toast('Pare a gravação para navegar pela música.');
        const r = this.barra.getBoundingClientRect(); this.ws.setTime((e.clientX - r.left) / r.width * this.ws.getDuration()); this.syncGuide(true);
      };
    }
  }
  desenharBarra(t) {
    const c = this.barra; if (!c || !this.ws) return;
    const dpr = devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight, dur = this.ws.getDuration() || 1;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    const x = tt => tt / dur * W;
    g.fillStyle = 'rgba(255,255,255,.05)'; g.fillRect(0, H / 2 - 1, W, 2);
    for (const [a, b] of this.trechos) {
      const ativo = t >= a && t <= b;
      g.fillStyle = ativo ? 'rgba(255,79,216,.9)' : t > b ? 'rgba(122,92,255,.45)' : 'rgba(122,92,255,.8)';
      g.beginPath(); g.roundRect ? g.roundRect(x(a), 2, Math.max(2, x(b) - x(a)), H / 2 - 3, 3) : g.rect(x(a), 2, Math.max(2, x(b) - x(a)), H / 2 - 3); g.fill();
    }
    g.fillStyle = 'rgba(61,255,168,.85)';                     // onde você cantou
    const C = this.cantei, w = W / C.length;
    for (let i = 0; i < C.length; i++) if (C[i]) g.fillRect(i * w, H / 2 + 1, Math.max(1, w), H / 2 - 3);
    g.fillStyle = '#ffe14d'; g.fillRect(x(t) - 1, 0, 2, H);
  }
  montarCum() {
    const v = this.ref.voz || ''; this.cum = new Int32Array(v.length + 1);      // soma acumulada da voz real
    for (let i = 0; i < v.length; i++) this.cum[i + 1] = this.cum[i] + (v.charCodeAt(i) === 49 ? 1 : 0);
    this.prepararNotas();
  }
  /* Barras de nota amarradas à letra: cada palavra vira uma ou mais barras (uma por nota cantada dentro dela),
     então o gráfico de pitch e a letra usam exatamente os mesmos tempos. */
  prepararNotas() {
    const M = this.ref?.midi || [], fps = this.ref?.fps || 50, N = [];
    (this.lines || []).forEach((l, li) => {
      const ws = l.palavras?.length ? l.palavras : [{ w: l.texto, s: l.s, e: l.e }];
      for (const w of ws) {
        const a = Math.max(0, Math.floor(w.s * fps)), b = Math.min(M.length, Math.ceil(w.e * fps));
        let seg = null, gap = 0; const segs = [];
        for (let i = a; i < b; i++) {
          const m = M[i];
          if (m == null) { if (seg && ++gap > 3) { segs.push(seg); seg = null; } continue; }
          gap = 0;
          if (seg && Math.abs(m - seg.soma / seg.n) > 1.2) { segs.push(seg); seg = null; }      // mudou de nota dentro da palavra
          if (!seg) seg = { a: i, b: i + 1, soma: 0, n: 0 };
          seg.soma += m; seg.n++; seg.b = i + 1;
        }
        if (seg) segs.push(seg);
        let bons = segs.filter(x => x.n >= 4);                                                   // ignora deslizes < 80 ms
        if (!bons.length && segs.length) bons = [segs.reduce((x, y) => y.n > x.n ? y : x)];
        const txt = semPar(w.w);
        if (!bons.length) N.push({ s: w.s, e: w.e, m: null, w: txt, v: w.v || 'p', li });
        bons.forEach((x, k) => N.push({ s: Math.max(w.s, x.a / fps), e: Math.min(Math.max(w.e, x.b / fps), x.b / fps + 0.02), m: x.soma / x.n, w: k ? '' : txt, v: w.v || 'p', li }));
      }
    });
    N.sort((x, y) => x.s - y.s);
    let ant = null;                                   // direção da melodia: quantos semitons sobe/desce em relação à nota anterior
    for (const n of N) { if (n.m == null) continue; n.d = ant && n.s - ant.e < 1.2 ? Math.round(n.m - ant.m) : 0; ant = n; }
    this.notas = N;
  }
  /* próxima entrada de canto pela LETRA (mesma fonte da contagem 3-2-1) */
  proximaEntrada(t) {
    const a = this.clip ? this.clip[0] : 0, b = this.clip ? this.clip[1] : this.lines.length - 1;
    for (let i = a; i <= b; i++) if (this.lines[i].s > t) return this.lines[i].s;
    return null;
  }
  aplicarFontes() {
    const f = this.fx, t = this.ws ? this.ws.getCurrentTime() : 0;
    const guia = this.parte === 'dueto_segunda' ? f.segunda : f.guia;
    const outra = this.parte === 'dueto_principal' ? f.segunda : this.parte === 'dueto_segunda' ? f.guia : null;
    if (this.guide.getAttribute('src') !== guia) this.guide.src = guia;
    if (outra) { if (this.other.getAttribute('src') !== outra) this.other.src = outra; } else { this.other.removeAttribute('src'); this.other.load(); }
    try { this.guide.currentTime = t; if (outra) this.other.currentTime = t; } catch { }
  }
  /* transposição: troca instrumental e vozes pelas versões transpostas (geradas e guardadas no servidor) */
  setTransp(st) {
    st = +st || 0;
    const job = async () => {
      if (!this.song || st === this.tr) return;
      const slug = this.song.slug, carga = this.carga;
      const info = Extras.info(this.p);
      if (info) info.innerHTML = '<span class="spin"></span>Transpondo… (1ª vez pode levar ~1 min)';
      let r;
      try { r = await api(`/api/musicas/${slug}/transpor?st=${st}`); }
      catch (e) { if (info) info.textContent = '⚠ ' + e.message; throw e; }
      if (carga !== this.carga) return;            // outra música foi carregada nesse meio-tempo
      const t = this.ws.getCurrentTime(), tocando = this.playing;
      if (tocando) { this.ws.pause(); this.guide.pause(); this.other.pause(); }
      await this.ws.load(r.instrumental, [this.song.peaks], this.song.duracao);
      this.ws.setTime(t);
      this.fx = { instrumental: r.instrumental, guia: r.guia, segunda: r.segunda || this.fx.segunda };
      this.aplicarFontes(); this.tr = r.semitons;
      if (tocando) { this.ws.setPlaybackRate(this.rate, true); await this.ws.play(); this.guide.play().catch(() => { }); if (this.other.src) this.other.play().catch(() => { }); }
      if (info) info.textContent = st ? `Tom ${st > 0 ? '+' : ''}${st} aplicado` : 'Tom original';
    };
    this.busy = this.busy.then(job, job);
    return this.busy;
  }
  async setParte(parte) {
    if (!this.song) return;
    if (parte !== 'solo' && !this.fx.segunda) { toast('Esta música ainda não tem a segunda voz separada (abra uma aula ou use "Isolar voz principal").'); return false; }
    const antes = this.refParte; this.parte = parte;
    if (this.refParte !== antes) { this.ref = await api(`/api/musicas/${this.song.slug}/pitch?parte=${this.refParte}`); this.montarCum(); }
    this.aplicarFontes();
    if (this.playing) {                                   // troca no meio da música: sincroniza e toca na hora
      const t = this.ws.getCurrentTime();
      for (const a of [this.guide, this.other]) if (a.getAttribute('src')) { try { a.currentTime = t; a.playbackRate = this.rate; a.play().catch(() => { }); } catch { } }
    }
    return true;
  }
  syncGuide(force) {
    if (!this.ws) return; const t = this.ws.getCurrentTime();
    for (const a of [this.guide, this.other]) if (a.src && (force || Math.abs(a.currentTime - t) > 0.12)) { try { a.currentTime = t; } catch { } }
  }
  async play({ from = 0, to = null, record = true, rate = 1 } = {}) {
    await this.busy.catch(() => { });
    if (!this.ws || this.playing) return;
    try { await Mic.init(); if (Mic.aviso) toast(Mic.aviso, 5000); } catch (e) { if (record) toast('🎙 Microfone indisponível: ' + erroMic(e) + ' — abra a aba Áudio para testar.', 9000); record = false; }
    this.endAt = to; this.rate = rate; this.trail = []; this.uEnv = []; this.resetLive(); this.nvMax = 0; this.avisouMic = false;
    if (this.cantei && from < 1) this.cantei.fill(0);
    this.ws.setPlaybackRate(rate, true);
    for (const a of [this.guide, this.other]) { a.playbackRate = rate; a.preservesPitch = true; }
    this.ws.setTime(from); this.guide.currentTime = from; if (this.other.src) this.other.currentTime = from;
    await this.ws.play(); this.guide.play().catch(() => { }); if (this.other.src) this.other.play().catch(() => { });
    if (record && Mic.ctx) { Mic.start(); this.recStart = this.ws.getCurrentTime(); this.recording = true; }
    this.playing = true;
    this.sess = { inicio: from, t0: performance.now(), marcas: [], desvios: [] };
  }
  /* marcação ao vivo: "a letra está fora de sincronia aqui" */
  marcar(tipo = 'fora') {
    if (!this.playing || !this.sess) return;
    const t = this.ws.getCurrentTime(), L = this.lines[this.idxAtual];
    this.sess.marcas.push({ t: +t.toFixed(2), tl: +(t - SYNC / 1000).toFixed(2), tipo, linha: this.idxAtual, texto: L ? L.texto : null,
      sync_ms: SYNC, rate: this.rate, transpor: this.tr });
    const nome = { fora: 'fora de sincronia', adiantada: 'letra adiantada', atrasada: 'letra atrasada' }[tipo];
    toast(`📍 Marcado: ${nome} em ${fmt(t)} (${this.sess.marcas.length})`, 1800);
  }
  enviarSessao() {
    const S = this.sess; this.sess = null;
    if (!S || !this.song) return;
    const tocado = (performance.now() - S.t0) / 1000;
    if (tocado < 5 && !S.marcas.length) return;
    const ds = S.desvios, med = ds.length ? ds.reduce((a, b) => a + b, 0) / ds.length : 0;
    const sessao = { player: this.p, segundos: +tocado.toFixed(1), inicio: S.inicio, sync_ms: SYNC, rate: this.rate, transpor: this.tr, parte: this.parte,
      latencia_saida_ms: Mic.ctx ? Math.round(((Mic.ctx.outputLatency || 0) + (Mic.ctx.baseLatency || 0)) * 1000) : null,
      desvio_guia_medio_ms: Math.round(med * 1000), desvio_guia_max_ms: Math.round(Math.max(0, ...ds) * 1000),
      afinacao_ao_vivo: this.liveNota, captura: Mic.modo, navegador: navigator.userAgent.match(/(Chrome|Edg|Firefox)\/[\d.]+/)?.[0] || '', marcas: S.marcas };
    fetch(`/api/diagnostico/${this.song.slug}/sessao`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sessao }) }).catch(() => { });
  }
  stop(silent) {
    if (!this.ws) return null;
    this.clip = null; this.lastLine = -99;
    this.ws.pause(); this.guide.pause(); this.other.pause();
    const was = this.playing; this.playing = false;
    if (was) this.enviarSessao();
    let info = null;
    if (this.recording && this.p === 'k' && this.song && Mic.chunks.length) window.Mix?.novo({ chunks: Mic.chunks.slice(), sr: Mic.sr, inicio: this.recStart, taxa: this.rate, tr: this.tr, slug: this.song.slug,
      instr: this.fx?.instrumental, nome: `${this.song.artista} - ${this.song.titulo}`, lat: Mic.ctx ? (Mic.ctx.outputLatency || 0) + (Mic.ctx.baseLatency || 0) : 0 });
    if (this.recording) { info = { blob: Mic.stop(), inicio: this.recStart, taxa: this.rate, transpor: this.tr, parte: this.refParte }; this.recording = false; }
    if (!silent && was && this.onDone) this.onDone(info);
    return info;
  }
  finish() { this.stop(false); }
  lineAt(t) {
    const a = this.clip ? this.clip[0] : 0, b = this.clip ? this.clip[1] : this.lines.length - 1;
    let idx = a - 1; for (let i = a; i <= b; i++) { if (this.lines[i].s - 0.4 <= t) idx = i; else break; } return idx;
  }
  /* quanto da palavra já foi cantado: só avança nos quadros em que o cantor está realmente cantando */
  progresso(x, t) {
    if (t <= x.s) return 0;
    if (t >= x.e) return 1;
    const C = this.cum, fps = this.ref?.fps || 50;
    if (C && C.length > 1) {
      const n = C.length - 1, a = Math.min(n, Math.max(0, Math.floor(x.s * fps))), b = Math.min(n, Math.ceil(x.e * fps));
      const tot = C[b] - C[a];
      if (tot >= 3) return (C[Math.min(b, Math.max(a, Math.floor(t * fps)))] - C[a]) / tot;
      return 0;   // palavra sem voz detectada: não acende antes da hora
    }
    return (t - x.s) / Math.max(0.05, x.e - x.s);
  }
  renderLyrics(t) {
    const L = this.lines; if (!L.length) return;
    let idx = this.lineAt(t);
    const fimClip = this.clip ? this.clip[1] : L.length - 1;
    // pausa longa = 4 s ou mais sem letra: some a linha antiga e entra a contagem até o próximo trecho
    const pausa = idx >= 0 && t > L[idx].e + 1 && (idx >= fimClip || L[idx + 1].s - L[idx].e >= 4);
    const key = pausa ? -2 - idx : idx;
    if (key !== this.lastLine) {
      this.lastLine = key;
      if (idx < 0 || pausa) {
        const nx = idx < fimClip ? L[idx + 1] : null;
        this.lyr.innerHTML = `<div class="count" id="${this.p}Cd">♪ ♪ ♪</div><div class="cdhint" id="${this.p}CdH"></div><div class="next">${linhaVozes(nx)}</div>`;
        this.cur = null; this.cdTxt = ''; this.vis = { prev: '', next: nx ? nx.texto : '', words: null };
      } else {
        const w = L[idx].palavras?.length ? L[idx].palavras : [{ w: L[idx].texto, s: L[idx].s, e: L[idx].e }];
        const rom = w.some(x => x.r) ? `<div class="rom">${w.map(x => `<span>${esc(x.r || '')}</span>`).join('')}</div>` : '';
        this.lyr.innerHTML = `<div class="prev">${linhaVozes(L[idx - 1])}</div><div class="cur">${w.map(x => `<span class="v-${x.v || 'p'}">${esc(semPar(x.w))}</span>`).join('')}</div>${rom}<div class="next">${linhaVozes(L[idx + 1])}</div>`;
        this.cur = { spans: [...this.lyr.querySelectorAll('.cur span')], rom: [...this.lyr.querySelectorAll('.rom span')], words: w };
        this.vis = { prev: L[idx - 1]?.texto || '', next: L[idx + 1]?.texto || '', words: w };
      }
    }
    this.vis.cd = '';
    if (this.cur) this.cur.words.forEach((x, i) => {
      const p = this.progresso(x, t);
      this.cur.spans[i].style.setProperty('--p', (p * 100).toFixed(1) + '%');
      if (this.cur.rom[i]) this.cur.rom[i].classList.toggle('on', p > 0 && p < 1);     // romaji da sílaba cantada agora
    });
    else {
      const cd = $(`#${this.p}Cd`), nx = idx < fimClip ? L[idx + 1] : null;
      if (cd && nx) {
        const r = nx.s - t, num = r <= 3 && r > 0, txt = num ? String(Math.ceil(r)) : '♪ ♪ ♪';
        if (txt !== this.cdTxt) {                                  // 3 → 2 → 1: troca o número e refaz a animação
          this.cdTxt = txt; cd.textContent = txt; cd.classList.toggle('num', num);
          if (num) { cd.style.animation = 'none'; void cd.offsetWidth; cd.style.animation = ''; }
        }
        const h = $(`#${this.p}CdH`), ht = num ? 'prepare-se…' : (r > 3 ? `próximo trecho em ${Math.ceil(r)} s` : '');
        if (h && h.textContent !== ht) h.textContent = ht;
        this.vis.cd = txt;
      }
    }
    this.idxAtual = pausa ? -1 : idx;
  }
  refAt(t) { const M = this.ref?.midi; if (!M) return null; const r = M[Math.round(t * this.ref.fps)]; return r == null ? null : r + this.tr; }
  drawPitch(t) {
    const c = this.canvas; if (!c || !this.ref) return;
    const dpr = devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    const t0 = t - 3, t1 = t + 5, x = tt => (tt - t0) / (t1 - t0) * W, T = this.tr;
    const FX = 48, HP = H - FX;                                  // HP = área do pitch; FX = faixa de ritmo
    const lo = this.ref.lo + T, hi = this.ref.hi + T, y = m => HP - 8 - (m - lo) / (hi - lo) * (HP - 16);
    this.desenharRitmo(g, t, t0, t1, x, W, H, FX);
    g.strokeStyle = 'rgba(255,255,255,.04)'; g.lineWidth = 1;
    for (let m = Math.ceil(lo); m <= hi; m++) { g.beginPath(); g.moveTo(0, y(m)); g.lineTo(W, y(m)); g.stroke(); }
    const fps = this.ref.fps, M = this.ref.midi, a = Math.max(0, Math.floor(t0 * fps)), b = Math.min(M.length - 1, Math.ceil(t1 * fps));
    // curva real da melodia (fina, de fundo)
    g.lineWidth = 2; g.lineCap = 'round'; g.lineJoin = 'round'; g.strokeStyle = 'rgba(160,140,255,.28)';
    g.beginPath(); let pen = false;
    for (let i = a; i <= b; i++) { const m = M[i]; if (m == null) { pen = false; continue; } const X = x(i / fps), Y = y(m + T); if (!pen) { g.moveTo(X, Y); pen = true; } else g.lineTo(X, Y); }
    g.stroke();
    // barras de nota, uma por palavra/nota da letra, com o texto embaixo
    const COR = { p: [122, 92, 255], s: [92, 200, 255], ps: [255, 138, 216] }, BH = 11;
    const rr = (X, Y, w, h, r) => { g.beginPath(); g.roundRect ? g.roundRect(X, Y, w, h, r) : g.rect(X, Y, w, h); };
    let fimRotulo = [-1e9, -1e9];
    for (const n of this.notas || []) {
      if (n.e < t0 || n.s > t1) continue;
      if (this.clip && (n.li < this.clip[0] || n.li > this.clip[1])) continue;
      const X = x(n.s), Wd = Math.max(5, x(n.e) - X), c = COR[n.v] || COR.p;
      const passado = n.e < t, ativo = n.s <= t && t <= n.e;
      let Y = HP - 30;
      if (n.m != null) {
        Y = y(n.m + T);
        g.fillStyle = `rgba(${c},${passado ? .28 : ativo ? 1 : .8})`;
        if (ativo) { g.shadowColor = `rgb(${c})`; g.shadowBlur = 12; }
        rr(X, Y - BH / 2, Wd, BH, 5); g.fill(); g.shadowBlur = 0;
        if (ativo) { g.fillStyle = '#ffe14d'; rr(X, Y - BH / 2, Math.max(3, x(t) - X), BH, 5); g.fill(); }      // parte já cantada
        if (!passado && !ativo && n.d) {                           // a melodia sobe ▲ ou desce ▼ para chegar nesta nota
          g.font = 'bold 10px Outfit, system-ui, sans-serif'; g.fillStyle = n.d > 0 ? '#7fe0ff' : '#ff9ad5';
          g.fillText((n.d > 0 ? '▲' : '▼') + Math.abs(n.d), X, Y - BH / 2 - 4);
        }
      }
      if (n.w) {
        g.font = `${ativo ? 'bold ' : ''}12px Outfit, system-ui, sans-serif`;
        const lw = g.measureText(n.w).width, linha = X < fimRotulo[0] + 5 ? 1 : 0;                  // rótulos vizinhos alternam de linha
        const ly = Math.min(HP - 3, Y + BH / 2 + 13 + (linha && X < fimRotulo[1] + 5 ? 26 : linha * 13));
        g.fillStyle = passado ? 'rgba(236,233,247,.3)' : ativo ? '#ffe14d' : n.m == null ? 'rgba(236,233,247,.45)' : 'rgba(236,233,247,.9)';
        g.fillText(n.w, X, ly);
        fimRotulo[linha] = X + lw;
      }
    }
    // a sua voz (pontos) e o afinador: quanto falta para a nota certa
    let difs = [], ultimo = null;
    for (const [tt, m0] of this.trail) {
      const r = this.refAt(tt); const alvo = r != null ? r : (lo + hi) / 2;
      const m = m0 + 12 * Math.round((alvo - m0) / 12), ok = r != null && Math.abs(m - r) < 0.75;
      g.fillStyle = ok ? '#3dffa8' : '#ffb347'; g.beginPath(); g.arc(x(tt), y(m), 3.4, 0, 7); g.fill();
      if (r != null && tt > t - 0.3) { difs.push(m - r); ultimo = [m, r]; }
    }
    g.strokeStyle = '#ffe14d'; g.lineWidth = 2; g.beginPath(); g.moveTo(x(t), 0); g.lineTo(x(t), H); g.stroke();
    this.tom = null;
    if (this.playing && difs.length >= 2) {
      difs.sort((p, q) => p - q); const d = difs[difs.length >> 1];
      this.tomSuave = this.tomSuave == null ? d : 0.65 * this.tomSuave + 0.35 * d;
      const ds = this.tomSuave, ok = Math.abs(ds) < 0.6, st = Math.max(1, Math.round(Math.abs(ds)));
      this.tom = ok ? 0 : ds < 0 ? 1 : -1;
      const txt = ok ? '✔ no tom' : ds < 0 ? `⬆ SUBA o tom · ${st} semitom${st > 1 ? 's' : ''}` : `⬇ DESÇA o tom · ${st} semitom${st > 1 ? 's' : ''}`;
      const cor = ok ? '#3dffa8' : ds < 0 ? '#7fe0ff' : '#ff9ad5', X = x(t);
      if (!ok && ultimo) {                                         // seta da sua voz até a nota certa
        const y1 = y(ultimo[1] + ds), y2 = y(ultimo[1]), sn = y2 < y1 ? -1 : 1;
        g.strokeStyle = cor; g.fillStyle = cor; g.lineWidth = 3; g.beginPath(); g.moveTo(X + 9, y1); g.lineTo(X + 9, y2 - sn * 7); g.stroke();
        g.beginPath(); g.moveTo(X + 9, y2); g.lineTo(X + 3, y2 - sn * 9); g.lineTo(X + 15, y2 - sn * 9); g.closePath(); g.fill();
      }
      g.font = 'bold 13px Outfit, system-ui, sans-serif'; const w = g.measureText(txt).width + 16, px = Math.min(W - w - 6, X + 20);
      g.fillStyle = 'rgba(13,11,22,.88)'; rr(px, 6, w, 22, 11); g.fill();
      g.strokeStyle = cor; g.lineWidth = 1.5; rr(px, 6, w, 22, 11); g.stroke();
      g.fillStyle = cor; g.fillText(txt, px + 8, 21);
    } else if (!difs.length) this.tomSuave = null;
    this._rotulos?.();
  }
  /* faixa de ritmo: onda do cantor original (cima) × a sua (baixo), início ▶ e fim ■ de cada trecho */
  desenharRitmo(g, t, t0, t1, x, W, H, FX) {
    const y0 = H - FX / 2, A = FX / 2 - 4, env = this.ref.env || '', fps = this.ref.fps;
    g.fillStyle = 'rgba(255,255,255,.03)'; g.fillRect(0, H - FX, W, FX);
    g.strokeStyle = 'rgba(255,255,255,.08)'; g.beginPath(); g.moveTo(0, y0); g.lineTo(W, y0); g.stroke();
    // trechos: faixa de fundo + marcas de entrada e saída
    for (const [a, b] of this.trechos || []) {
      if (b < t0 || a > t1) continue;
      g.fillStyle = 'rgba(122,92,255,.08)'; g.fillRect(x(a), 0, x(b) - x(a), H);
      g.strokeStyle = 'rgba(61,255,168,.55)'; g.lineWidth = 2; g.beginPath(); g.moveTo(x(a), 0); g.lineTo(x(a), H); g.stroke();
      g.strokeStyle = 'rgba(255,79,100,.45)'; g.beginPath(); g.moveTo(x(b), H - FX); g.lineTo(x(b), H); g.stroke();
      g.font = 'bold 11px Outfit, system-ui, sans-serif'; g.fillStyle = '#3dffa8'; g.fillText('▶', x(a) + 3, H - FX + 11);
      g.fillStyle = '#ff6b81'; g.fillText('■', x(b) - 11, H - FX + 11);
    }
    // onda do cantor original (para cima)
    const a = Math.max(0, Math.floor(t0 * fps)), b = Math.min(env.length - 1, Math.ceil(t1 * fps));
    g.beginPath(); g.moveTo(x(a / fps), y0);
    for (let i = a; i <= b; i++) g.lineTo(x(i / fps), y0 - (env.charCodeAt(i) - 48) / 9 * A);
    g.lineTo(x(b / fps), y0); g.closePath(); g.fillStyle = 'rgba(122,92,255,.75)'; g.fill();
    // a sua onda (para baixo)
    const U = this.uEnv;
    if (U.length > 1) {
      g.beginPath(); g.moveTo(x(U[0][0]), y0);
      for (const [tt, v] of U) g.lineTo(x(tt), y0 + v * A);
      g.lineTo(x(U[U.length - 1][0]), y0); g.closePath(); g.fillStyle = 'rgba(61,255,168,.7)'; g.fill();
    }
    // situação agora: entra em… / cante! / pausa — e se você está junto
    const tr = (this.trechos || []), cur = tr.find(([s, e]) => t >= s && t <= e);
    const pl = this.proximaEntrada(t), pt = tr.find(([s]) => s > t), prox = pl != null ? [pl] : pt;
    const voce = this.playing && Mic.analyser ? this.nivelSuave > 0.32 : null;
    let txt, cor;
    if (cur) { txt = '🎤 CANTE'; cor = '#3dffa8'; }
    else if (prox && prox[0] - t <= 3) { txt = `entra em ${Math.ceil(prox[0] - t)}…`; cor = '#ffe14d'; }
    else { txt = '— pausa —'; cor = '#9a93b5'; }
    const pilula = (texto, yy, fonte, corT) => {
      g.font = fonte; const w = g.measureText(texto).width + 14;
      g.fillStyle = 'rgba(13,11,22,.82)'; g.beginPath(); g.roundRect ? g.roundRect(6, yy - 13, w, 19, 9) : g.rect(6, yy - 13, w, 19); g.fill();
      g.fillStyle = corT; g.fillText(texto, 13, yy + 1);
    };
    this._rotulos = () => {                       // desenhados por cima de tudo, no fim do drawPitch
      pilula(txt, 18, 'bold 13px Outfit, system-ui, sans-serif', cor);
      if (voce != null) {
        const certo = !!cur === voce, msg = voce ? (cur ? '✔ você está cantando junto' : '✖ pausa: espere a entrada') : (cur ? '✖ entre agora!' : '✔ pausa');
        pilula(msg, 41, '12px Outfit, system-ui, sans-serif', certo ? '#3dffa8' : '#ff6b81');
      }
    };
    g.font = '10px Outfit, system-ui, sans-serif'; g.fillStyle = '#9a93b5'; g.fillText('original', W - 52, H - FX + 11); g.fillText('você', W - 34, H - 4);
  }
  /* ---- nota ao vivo: % de quadros com voz de referência em que você estava afinado (±75 cents, oitava livre) ---- */
  resetLive() { this.live = { hit: 0, tot: 0, lh: 0, lt: 0, linha: -1, flash: '', flashAte: 0 }; this.pintarLive(); }
  contarLive(t, f) {
    const L = this.live, r = this.refAt(t);
    if (this.idxAtual !== L.linha) {                         // fechou uma frase: avaliação curta
      if (L.lt >= 15) { const p = Math.round(100 * L.lh / L.lt); const [txt, cls] = ROTULO_LIVE(p); L.flash = `<span class="fl ${cls}">${txt} ${p}%</span>`; L.flashAte = performance.now() + 2200; }
      L.linha = this.idxAtual; L.lh = 0; L.lt = 0;
    }
    if (r == null) return;
    L.tot++; L.lt++;
    if (f) { const m = 69 + 12 * Math.log2(f / 440), d = Math.abs(m - r - 12 * Math.round((m - r) / 12)); if (d < 0.75) { L.hit++; L.lh++; } }
  }
  get liveNota() { return this.live.tot >= 25 ? Math.round(100 * this.live.hit / this.live.tot) : null; }
  pintarLive() {
    if (!this.liveEl) return;
    const n = this.liveNota, fl = this.live.flashAte > performance.now() ? this.live.flash : '';
    const html = this.recording || n != null ? `<b>${n ?? '--'}</b><small>afinação ao vivo</small>${fl}` : '';
    if (html !== this._liveHtml) { this.liveEl.innerHTML = html; this._liveHtml = html; this.liveEl.classList.toggle('on', !!html); }
  }
  loop() {
    requestAnimationFrame(this.loop);
    if (!this.ws || this.wave.offsetParent === null) return;
    const t = this.ws.getCurrentTime(), tl = t - SYNC / 1000;
    if (this.playing) {
      if (this.endAt != null && t >= this.endAt) { this.finish(); return; }
      this.frame++;
      if (Mic.analyser) {
        const nv = Mic.nivel(); this.nivelSuave = 0.6 * this.nivelSuave + 0.4 * nv; this.nvMax = Math.max(this.nvMax || 0, nv);
        if (this.recording && !this.avisouMic && this.sess && performance.now() - this.sess.t0 > 12000 && this.nvMax < 0.12) { this.avisouMic = true; toast('🎙 Não estou ouvindo o seu microfone. Abra a aba 🎚️ Áudio, rode o teste e escolha o microfone certo.', 10000); }
        this.uEnv.push([tl, this.nivelSuave]);
        if (this.nivelSuave > 0.32 && this.cantei) { const k = Math.floor(tl * 4); if (k >= 0 && k < this.cantei.length) this.cantei[k] = 1; }
      }
      if (Mic.analyser && this.frame % 2 === 0) {
        const f = Mic.pitch();
        if (f) this.trail.push([tl, 69 + 12 * Math.log2(f / 440)]);
        if (this.recording) this.contarLive(tl, f);
      }
      if (this.frame % 20 === 0) {
        if (this.sess && this.guide.src && !this.guide.paused) this.sess.desvios.push(Math.abs(this.guide.currentTime - t));   // deriva do áudio-guia
        this.syncGuide(false);
      }
    }
    this.trail = this.trail.filter(z => z[0] > tl - 3.2 && z[0] <= tl + 0.05);
    if (this.uEnv.length && (this.uEnv[0][0] < tl - 3.2 || this.uEnv[this.uEnv.length - 1][0] > tl + 0.1)) this.uEnv = this.uEnv.filter(z => z[0] > tl - 3.2 && z[0] <= tl + 0.1);
    this.renderLyrics(tl); this.drawPitch(tl); this.desenharBarra(tl); this.pintarLive();
    this.timeEl.textContent = fmt(t) + ' / ' + fmt(this.ws.getDuration());
    if (this.palco && this.frame % 3 === 0 && this.vis) {
      const w = this.vis.words ? this.vis.words.map(x => ({ w: semPar(x.w), v: x.v || 'p', r: x.r || '', p: +this.progresso(x, tl).toFixed(3) })) : null;
      palcoMsg({ tipo: 'estado', titulo: this.song?.titulo, artista: this.song?.artista, cantor: this.cantor, t, dur: this.ws.getDuration(),
        prev: semPar(this.vis.prev), next: semPar(this.vis.next), words: w, cd: this.vis.cd, tom: this.recording ? this.tom : null, live: this.recording ? this.liveNota : null, tocando: this.playing });
    }
  }
}
const KP = new Player('k', { palco: true, dueto: true }), TP = new Player('t'), AP = new Player('a'), FP = new Player('f', { palco: true, dueto: true });

/* ---------------- render de nota ---------------- */
function scoreHTML(r) {
  const nomes = [['Afinação', 'afinacao'], ['Ritmo', 'ritmo'], ['Presença', 'presenca'], ['Estabilidade', 'estabilidade'], ['Dinâmica', 'dinamica']];
  return `<div class="scorewrap"><div class="ring" style="--v:${r.nota}"><span>${r.nota}</span></div><div class="bars">${nomes.map(([n, k]) =>
    `<div class="b"><span>${n}</span><div class="tr"><i style="width:${r.sub[k]}%"></i></div><b>${r.sub[k]}</b></div>`).join('')}</div></div>
    ${r.recorde ? '<p>🏆 <b>Novo recorde nesta música!</b></p>' : ''}
    <h3>Como melhorar</h3><ul class="tips">${r.dicas.map(d => `<li>${esc(d)}</li>`).join('')}</ul>`;
}
const corNota = n => n >= 80 ? 'rgba(61,255,168,.25)' : n >= 60 ? 'rgba(255,225,77,.22)' : 'rgba(255,79,100,.25)';
function modal(title, html) { $('#mTitle').textContent = title; $('#mBody').innerHTML = html; $('#scoreModal').classList.remove('hidden'); }
$('#mClose').onclick = () => $('#scoreModal').classList.add('hidden');

async function enviar(player, info, modo, extra = {}) {
  const fd = new FormData();
  fd.append('slug', player.song.slug); fd.append('modo', modo); fd.append('inicio', info.inicio); fd.append('taxa', info.taxa);
  fd.append('transpor', info.transpor || 0); fd.append('parte', info.parte || 'principal');
  for (const [k, v] of Object.entries(extra)) fd.append(k, v);
  fd.append('audio', info.blob, 'voz.wav');
  return api('/api/avaliar', { method: 'POST', body: fd });
}

/* ---------------- biblioteca ---------------- */
const flag = l => IDIOMAS[l]?.[0] || '🌐';
const semAc = t => (t || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
const letraAZ = a => { const c = semAc(a).replace(/^(the|a|an|o|os|as)\s+/, '')[0] || '#'; return /[a-z]/.test(c) ? c.toUpperCase() : '#'; };
function porArtista(lista) {            // lista já vem em ordem alfabética (artista, música) do servidor
  const g = new Map(); for (const s of lista) { if (!g.has(s.artista)) g.set(s.artista, []); g.get(s.artista).push(s); } return g;
}
function filtrar(q) { q = semAc(q); return q ? SONGS.filter(s => semAc(s.artista + ' ' + s.titulo).includes(q)) : SONGS; }
function gruposHTML(lista, item, extraClasse = '', resumoExtra = () => '') {
  return [...porArtista(lista)].map(([art, ms]) => `<details class="artista ${extraClasse}" open data-az="${letraAZ(art)}"><summary>${esc(art)} <small>${ms.length} ${ms.length > 1 ? 'músicas' : 'música'}</small>${resumoExtra(art)}</summary>${ms.map(item).join('')}</details>`).join('');
}
function optsPorArtista(primeira) {
  return `<option value="">${primeira}</option>` + [...porArtista(SONGS)].map(([art, ms]) =>
    `<optgroup label="${esc(art)}">${ms.map(s => `<option value="${s.slug}">${esc(s.titulo)}</option>`).join('')}</optgroup>`).join('');
}
async function refreshSongs() {
  try { SONGS = await api('/api/musicas'); } catch { return; }
  const pl = filtrar($('#pSearch').value);
  $('#pList').innerHTML = SONGS.length ? (gruposHTML(pl, s => `<div class="song" data-s="${s.slug}"><div class="t"><b>${flag(s.idioma)} ${esc(s.titulo)}</b><small>${fmt(s.duracao)} · ${s.n_linhas} linhas ${s.letra_verificada ? '<span class="ver">✔ letra conferida</span>' : ''}</small></div>
    <button title="Diagnóstico de sincronia" data-diag="${s.slug}">🩺</button><button title="Backup desta música (.zip)" data-bk="${s.slug}">⬇</button><button title="Artista e nome" data-info="${s.slug}">🏷️</button><button title="Revisar legenda" data-ed="${s.slug}">✏️</button><button title="Excluir" data-del="${s.slug}">🗑️</button></div>`, '', art => `<button class="bkart" title="Backup de todas as músicas de ${esc(art)}" data-bkart="${esc(art)}">⬇ artista</button>`) || '<p class="hint">Nada encontrado.</p>') : '<p class="hint">Nenhuma música preparada ainda.</p>';
  const kl = filtrar($('#kSearch').value);
  $('#kList').innerHTML = gruposHTML(kl, s => `<div class="song ${KP.song?.slug === s.slug ? 'active' : ''}" data-k="${s.slug}"><div class="t"><b>${flag(s.idioma)} ${esc(s.titulo)}</b><small>${fmt(s.duracao)}</small></div>${s.recorde ? `<span class="rec">🏆 ${s.recorde}</span>` : ''}</div>`)
    || `<p class="hint">${SONGS.length ? 'Nada encontrado.' : 'Prepare uma música na aba Preparação.'}</p>`;
  const tem = new Set(kl.map(s => letraAZ(s.artista)));
  $('#kAZ').innerHTML = SONGS.length > 8 ? '#ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('').map(c => `<button data-az="${c}" ${tem.has(c) ? '' : 'disabled'}>${c}</button>`).join('') : '';
  for (const [id, txt] of [['#tSong', '— escolha —'], ['#aSong', '— escolha ou deixe o professor escolher —'], ['#fSong', '— escolha a música —']]) {
    const sel = $(id), cur = sel.value; sel.innerHTML = optsPorArtista(txt); if (SONGS.some(s => s.slug === cur)) sel.value = cur;
  }
  try { const arts = await api('/api/artistas'); $('#dlArtistas').innerHTML = arts.map(a => `<option value="${esc(a)}">`).join(''); } catch { }
}
$('#kAZ').onclick = e => { const c = e.target.dataset.az; if (!c) return; document.querySelector(`#kList .artista[data-az="${c}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }); };
$('#pSearch').oninput = refreshSongs;
$('#kSearch').oninput = refreshSongs;
$('#pList').onclick = async e => {
  const ed = e.target.dataset.ed, del = e.target.dataset.del, info = e.target.dataset.info;
  if (e.target.dataset.diag) return abrirDiagnostico(e.target.dataset.diag);
  if (e.target.dataset.bk) return baixarBackup('slug=' + encodeURIComponent(e.target.dataset.bk));
  if (e.target.dataset.bkart) { e.preventDefault(); return baixarBackup('artista=' + encodeURIComponent(e.target.dataset.bkart)); }
  if (info) abrirInfo(info);
  if (ed) abrirEditor(ed);
  if (del && confirm('Excluir esta música e todos os seus arquivos?')) { await api('/api/musicas/' + del, { method: 'DELETE' }); toast('Música excluída.'); refreshSongs(); }
};
/* ---- artista / nome da música ---- */
let infoSlug = null;
function abrirInfo(slug, sugestao = {}) {
  const m = SONGS.find(x => x.slug === slug); if (!m) return;
  infoSlug = slug; $('#iArtist').value = sugestao.artista || (m.artista === 'Sem artista' ? '' : m.artista); $('#iTitle').value = sugestao.titulo || m.titulo;
  $('#infoModal').classList.remove('hidden'); $('#iArtist').focus();
}
document.querySelectorAll('#infoModal [data-close]').forEach(b => b.onclick = () => $('#infoModal').classList.add('hidden'));
async function renomearMusica(slug, artista, titulo) {
  const r = await api(`/api/musicas/${slug}/info`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ artista, titulo }) });
  if (r.slug !== slug) {
    if (editSlug === slug) editSlug = r.slug;
    for (const P of [KP, TP, AP]) if (P.song?.slug === slug) await P.load(r.slug);
    if (typeof AULA !== 'undefined' && AULA.slug === slug) AULA.slug = r.slug;
    FESTA.fila.forEach(x => { if (x.slug === slug) x.slug = r.slug; }); FESTA.placar.forEach(x => { if (x.slug === slug) x.slug = r.slug; }); salvarFesta();
    try { const v = localStorage.getItem('pk_tr_' + slug); if (v) { localStorage.setItem('pk_tr_' + r.slug, v); localStorage.removeItem('pk_tr_' + slug); } } catch { }
  }
  await refreshSongs(); return r.slug;
}
$('#iSave').onclick = async () => {
  try { await renomearMusica(infoSlug, $('#iArtist').value.trim(), $('#iTitle').value.trim()); $('#infoModal').classList.add('hidden'); toast('Música organizada por artista.'); }
  catch (e) { toast(e.message, 6000); }
};
$('#kList').onclick = async e => {
  const el = e.target.closest('[data-k]'); if (!el) return;
  try { await KP.load(el.dataset.k); refreshSongs(); } catch (err) { toast(err.message); }
};

/* ---------------- preparação ---------------- */
let ARQS = [];
const drop = $('#pDrop');
const EXT_AUDIO = /\.(mp3|wav|flac|m4a|ogg|oga|aac|wma|opus|webm|mp4)$/i;
function partesNome(nomeArq) {
  const nome = nomeArq.replace(/\.[^.]+$/, '').replace(/_/g, ' ')
    .replace(/\s*[\(\[][^\)\]]*(official|oficial|video|lyric|letra|audio|hd|4k|remaster)[^\)\]]*[\)\]]/ig, '')
    .replace(/^\s*\d{1,3}\s*[-._)]\s*/, '').trim();
  const m = nome.match(/^(.+?)\s+[-–—]\s+(.+)$/);
  return m ? { artista: m[1].trim(), titulo: m[2].trim() } : { artista: '', titulo: nome };
}
function escolher(lista) {
  const fs = [...(lista || [])].filter(f => EXT_AUDIO.test(f.name)).sort((a, b) => (a.webkitRelativePath || a.name).localeCompare(b.webkitRelativePath || b.name));
  if (!fs.length) return toast('Nenhum arquivo de áudio encontrado.');
  ARQS = fs; drop.classList.remove('pronto'); clearTimeout(resetarPreparo._h);
  const um = fs.length === 1;
  $('#pFileName').textContent = um ? '✔ ' + fs[0].name : `✔ ${fs.length} arquivos selecionados`;
  $('#pTitle').disabled = !um; $('#pLetra').disabled = !um;
  if (um) {
    const p = partesNome(fs[0].name);
    if (!$('#pTitle').value) $('#pTitle').value = p.titulo;
    if (!$('#pArtist').value && p.artista) $('#pArtist').value = p.artista;
    $('#pLoteHint').textContent = '';
  } else {
    $('#pTitle').value = '';
    const pasta = (fs[0].webkitRelativePath || '').split('/').slice(-2, -1)[0];
    if (!$('#pArtist').value && pasta && fs.every(f => !partesNome(f.name).artista)) $('#pArtist').value = pasta;
    $('#pLoteHint').innerHTML = `Lote: o nome de cada música vem do arquivo (<code>Artista - Música.mp3</code>). ` +
      `O campo Artista, se preenchido, vale para todos os arquivos sem artista no nome. A letra é buscada automaticamente.`;
  }
}
$('#pFile').onchange = e => escolher(e.target.files);
$('#pDir').onchange = e => escolher(e.target.files);
['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', async e => {
  const itens = [...(e.dataTransfer.items || [])].map(i => i.webkitGetAsEntry?.()).filter(Boolean);
  if (itens.some(i => i.isDirectory)) {                 // pasta arrastada: lê recursivamente
    const fs = [];
    const ler = ent => new Promise(res => {
      if (ent.isFile) ent.file(f => { fs.push(f); res(); }, () => res());
      else { const r = ent.createReader(), tudo = []; const lote = () => r.readEntries(async es => { if (!es.length) { for (const x of tudo) await ler(x); res(); } else { tudo.push(...es); lote(); } }, () => res()); lote(); }
    });
    for (const it of itens) await ler(it);
    return escolher(fs);
  }
  escolher(e.dataTransfer.files);
});
let MINHAS_TAREFAS = new Set(), ABRIR_AO_TERMINAR = null, POLL = null;
$('#pGo').onclick = async () => {
  if (!ARQS.length) return toast('Escolha um ou mais arquivos de áudio.');
  const lote = ARQS.slice(), um = lote.length === 1, artCampo = $('#pArtist').value.trim();
  $('#pGo').disabled = true;
  let enviados = 0;
  for (const f of lote) {
    const p = partesNome(f.name), fd = new FormData();
    fd.append('audio', f);
    fd.append('titulo', um ? ($('#pTitle').value.trim() || p.titulo) : p.titulo);
    fd.append('artista', um ? (artCampo || p.artista) : (p.artista || artCampo));
    fd.append('idioma', $('#pLang').value); fd.append('letra', um ? $('#pLetra').value : '');
    fd.append('auto_letra', $('#pAuto').checked ? 'true' : 'false');
    try {
      $('#pFileName').textContent = `Enviando ${++enviados}/${lote.length}: ${f.name}`;
      const { tarefa } = await api('/api/preparar', { method: 'POST', body: fd });
      MINHAS_TAREFAS.add(tarefa); if (um) ABRIR_AO_TERMINAR = tarefa;
      acompanharTarefas();
    } catch (e) { toast(`${f.name}: ${e.message}`, 6000); }
  }
  resetarPreparo(um ? '✔ Enviada! Já pode escolher a próxima música.' : `✔ ${lote.length} músicas na fila. Já pode escolher as próximas.`);
};
/* deixa a aba pronta para a próxima música (campos, seletores de arquivo e área de soltar) */
function resetarPreparo(msg = '') {
  ARQS = [];
  for (const id of ['#pFile', '#pDir']) { try { $(id).value = ''; } catch { } }   // permite escolher o mesmo arquivo de novo
  for (const id of ['#pTitle', '#pArtist', '#pLetra']) { $(id).value = ''; $(id).disabled = false; }
  $('#pLang').value = 'auto'; $('#pLoteHint').textContent = ''; $('#pGo').disabled = false;
  $('#pFileName').textContent = msg; drop.classList.toggle('pronto', !!msg);
  clearTimeout(resetarPreparo._h); resetarPreparo._h = setTimeout(() => { if (!ARQS.length) { $('#pFileName').textContent = ''; drop.classList.remove('pronto'); } }, 8000);
}
const ESTADO_TXT = { na_fila: '⏳', processando: '⚙️', concluida: '✅', erro: '⚠️' };
async function acompanharTarefas() {
  clearTimeout(POLL);
  let ts = [];
  try { ts = await api('/api/tarefas'); } catch { POLL = setTimeout(acompanharTarefas, 3000); return; }
  const vis = ts.filter(t => MINHAS_TAREFAS.has(t.id) || t.estado === 'processando' || t.estado === 'na_fila');
  const ativas = vis.filter(t => t.estado === 'na_fila' || t.estado === 'processando');
  $('#pTasks').innerHTML = vis.length ? `<div class="nowbar"><h3 style="margin:8px 0">Fila de preparação</h3><small class="hint">${ativas.length} em andamento</small>
    ${ativas.length ? '' : '<button class="btn mini" id="pTaskClr">Limpar</button>'}</div>` + vis.map(t => `<div class="task ${t.estado}">
      <div class="tl"><span>${ESTADO_TXT[t.estado] || ''} <b>${esc(t.nome || '')}</b></span><small>${esc(t.etapa)}</small></div>
      <div class="bar"><i style="width:${t.progresso}%"></i></div>
      ${t.estado === 'concluida' && t.slug ? `<div class="row2"><button class="btn mini" data-abrir="${t.slug}">✏️ Revisar letra</button><button class="btn mini" data-cantar="${t.slug}">🎤 Cantar agora</button><button class="btn mini" data-ok="${t.id}">✕</button></div>` : ''}
      ${t.estado === 'erro' ? `<button class="btn mini" data-ok="${t.id}">✕ Dispensar</button>` : ''}</div>`).join('') : '';
  $('#pTaskClr')?.addEventListener('click', () => { MINHAS_TAREFAS.clear(); acompanharTarefas(); });
  for (const t of vis) {
    if ((t.estado === 'concluida' || t.estado === 'erro') && !(acompanharTarefas.fim ||= {})[t.id]) acompanharTarefas.fim[t.id] = Date.now() / 1000;
    if (t.estado === 'concluida' && !t._visto && MINHAS_TAREFAS.has(t.id) && !(acompanharTarefas.vistos ||= new Set()).has(t.id)) {
      acompanharTarefas.vistos.add(t.id); await refreshSongs();
      toast(`✅ "${t.nome}" pronta! Já está no Karaokê.`, 5000);
      if (t.id === ABRIR_AO_TERMINAR) { ABRIR_AO_TERMINAR = null; if ($('#pAbrirRev').checked) abrirEditor(t.slug); }
      if (!ARQS.length) resetarPreparo('🎵 Pronto para preparar a próxima música — arraste ou clique aqui.');
    }
    if (t.estado === 'erro' && !(acompanharTarefas.erros ||= new Set()).has(t.id) && MINHAS_TAREFAS.has(t.id)) { acompanharTarefas.erros.add(t.id); toast(`${t.nome}: ${t.etapa}`, 8000); }
  }
  if (ativas.length) POLL = setTimeout(acompanharTarefas, 1500);
}
$('#pTasks').onclick = async e => {
  const d = e.target.dataset;
  if (d.abrir) abrirEditor(d.abrir);
  if (d.ok) { MINHAS_TAREFAS.delete(d.ok); acompanharTarefas(); }
  if (d.cantar) { document.querySelector('[data-tab=karaoke]').click(); try { await KP.load(d.cantar); refreshSongs(); } catch (err) { toast(err.message); } }
};
setInterval(() => {                                   // concluídas há mais de 2 min saem da lista sozinhas
  const agora = Date.now() / 1000; let mudou = false;
  for (const id of [...MINHAS_TAREFAS]) { const f = (acompanharTarefas.fim ||= {})[id]; if (f && agora - f > 120) { MINHAS_TAREFAS.delete(id); mudou = true; } }
  if (mudou) acompanharTarefas();
}, 15000);

/* ---------------- backup ---------------- */
function baixarBackup(q) {
  toast('Gerando o backup… o download começa em instantes (músicas grandes podem demorar).', 6000);
  const a = document.createElement('a'); a.href = '/api/backup?' + q; a.download = ''; document.body.appendChild(a); a.click(); a.remove();
}
$('#pBkAll').onclick = () => baixarBackup('tudo=1');
$('#pImp').onchange = async e => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return;
  const fd = new FormData(); fd.append('arquivo', f); fd.append('substituir', $('#pImpSub').checked ? 'true' : 'false');
  toast('Importando backup…', 8000);
  try {
    const r = await api('/api/backup/importar', { method: 'POST', body: fd });
    toast(`${r.importadas.length} música(s) importada(s)` + (r.puladas.length ? `; ${r.puladas.length} pulada(s) (já existiam ou inválidas).` : '.'), 7000);
    refreshSongs();
  } catch (err) { toast(err.message, 7000); }
};
let editSlug = null, editTitulo = '';
async function abrirEditor(slug) {
  const d = await api('/api/musicas/' + slug);
  editSlug = slug; $('#pEdTitle').textContent = d.titulo; $('#pLrc').value = d.lrc;
  $('#pLetraEd').value = d.letra || ''; $('#pAlDet').open = false; editTitulo = d.titulo;
  $('#pBusca').value = d.artista && d.artista !== 'Sem artista' ? `${d.artista} - ${d.titulo}` : d.titulo; $('#pBuscaMsg').classList.add('hidden'); $('#pManual').classList.add('hidden');
  $('#pVStatus').textContent = d.letra_verificada ? '✔ Letra já conferida' : '';
  $('#pVocal').src = d.urls.vocal; $('#pInst').src = d.urls.instrumental;
  $('#pEditor').classList.remove('hidden'); $('#pEditor').scrollIntoView({ behavior: 'smooth' });
}
$('#pStamp').onclick = () => {
  const ta = $('#pLrc'), v = ta.value, pos = ta.selectionStart;
  const a = v.lastIndexOf('\n', pos - 1) + 1, b = v.indexOf('\n', pos) < 0 ? v.length : v.indexOf('\n', pos);
  const t = $('#pVocal').currentTime, m = Math.floor(t / 60), s = (t - m * 60).toFixed(2).padStart(5, '0');
  const linha = v.slice(a, b).replace(/^\[\d+:\d+(\.\d+)?\]/, '');
  ta.value = v.slice(0, a) + `[${String(m).padStart(2, '0')}:${s}]` + linha + v.slice(b);
  ta.selectionStart = ta.selectionEnd = Math.min(ta.value.length, b + 12);
};
function msgBusca(html, erro) { const m = $('#pBuscaMsg'); m.innerHTML = html; m.classList.toggle('err', !!erro); m.classList.remove('hidden'); }
async function verificar(ok) { await api(`/api/musicas/${editSlug}/verificar`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ok }) }); refreshSongs(); }
$('#pOk').onclick = async () => { if (!editSlug) return; await verificar(true); $('#pVStatus').textContent = '✔ Letra conferida'; toast('Ótimo! Letra marcada como correta.'); };
$('#pBad').onclick = async () => { if (!editSlug) return; await verificar(false); $('#pVStatus').textContent = ''; $('#pAlDet').open = true; buscarLetra(); };
async function buscarLetra() {
  const b = $('#pBuscar'); b.disabled = true; b.textContent = '⏳ Buscando…';
  $('#pManual').classList.add('hidden');
  msgBusca('<span class="spin"></span>Procurando a letra oficial no LRCLIB…');
  try {
    const r = await api(`/api/musicas/${editSlug}/buscar_letra`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ consulta: $('#pBusca').value }) });
    if (r.encontrada) {
      $('#pLetraEd').value = r.letra;
      msgBusca(`✔ Encontrada: <b>${esc(r.artista)} – ${esc(r.faixa)}</b>${r.album ? ' (' + esc(r.album) + ')' : ''}. ${r.aviso ? '⚠ ' + esc(r.aviso) : ''} Sincronizando com o vocal…`);
      await alinharLetra(true);
      const m = SONGS.find(x => x.slug === editSlug);
      if (m && m.artista === 'Sem artista' && r.artista) {
        try { await renomearMusica(editSlug, r.artista, m.titulo); toast(`Música movida para o artista ${r.artista}.`, 5000); } catch { }
      }
    } else {
      const dica = !/ - /.test($('#pBusca').value) ? ' Dica: inclua o artista no formato <b>"Artista - Música"</b>.' : '';
      msgBusca((r.offline ? '⚠ O serviço de letras automático está fora do ar no momento (tentei 5 vezes).' :
        `⚠ A letra de <b>${esc(r.consulta)}</b> não foi encontrada.`) + dica +
        ' Abra no Letras.mus.br ou AZLyrics, copie a letra (Ctrl+A na letra, Ctrl+C) e clique em <b>📋 Colar letra copiada e alinhar</b>. Ou envie um arquivo .txt/.lrc.', true);
      $('#pManual').classList.remove('hidden');
    }
  } catch (e) { msgBusca('⚠ ' + esc(e.message) + ' — você pode colar ou enviar a letra manualmente.', true); $('#pManual').classList.remove('hidden'); }
  b.disabled = false; b.textContent = '🔎 Buscar letra';
}
$('#pBuscar').onclick = () => editSlug && buscarLetra();
$('#pLetras').onclick = () => window.open('https://www.letras.mus.br/?q=' + encodeURIComponent($('#pBusca').value || editTitulo), '_blank');
$('#pCola').onclick = async () => {
  let txt = '';
  try { txt = await navigator.clipboard.readText(); } catch { }
  if (!txt.trim()) { $('#pLetraEd').focus(); return toast('Não consegui ler a área de transferência: cole a letra no campo (Ctrl+V) e clique em Alinhar.', 6000); }
  $('#pLetraEd').value = txt; msgBusca('Letra colada. Sincronizando com o vocal…'); await alinharLetra(true);
};
$('#pAz').onclick = () => window.open('https://search.azlyrics.com/search.php?q=' + encodeURIComponent($('#pBusca').value || editTitulo), '_blank');
$('#pUp').onchange = async e => {
  const f = e.target.files[0]; e.target.value = ''; if (!f || !editSlug) return;
  const txt = await f.text();
  if (/\.lrc$/i.test(f.name) || /^\s*\[\d+:\d+/m.test(txt)) {   // legenda pronta: usa os tempos dela
    try {
      const r = await api(`/api/musicas/${editSlug}/legenda`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lrc: txt }) });
      $('#pLrc').value = txt; msgBusca(`✔ Legenda enviada aplicada (${r.linhas} linhas).`); recarregarPlayers();
    } catch (err) { msgBusca('⚠ ' + esc(err.message), true); }
  } else { $('#pLetraEd').value = txt; msgBusca('Letra carregada. Sincronizando com o vocal…'); await alinharLetra(true); }
};
function recarregarPlayers() { if (KP.song?.slug === editSlug) KP.load(editSlug); if (TP.song?.slug === editSlug) TP.load(editSlug); }
async function alinharLetra(auto) {
  if (!$('#pLetraEd').value.trim()) { toast('Cole a letra oficial primeiro.'); return; }
  const b = $('#pAlign'); b.disabled = true; b.textContent = '⏳ Alinhando (≈20–60 s)…';
  try {
    const r = await api(`/api/musicas/${editSlug}/alinhar`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ letra: $('#pLetraEd').value, idioma: $('#pLangEd').value, usar_base: $('#pUsarBase').checked }) });
    $('#pLrc').value = r.lrc; recarregarPlayers();
    const t = `Letra sincronizada: ${r.linhas} linhas` + (r.corrigidas ? `; ${r.corrigidas} palavras corrigidas pela transcrição` : '') + (r.baixa_confianca ? ` (${r.baixa_confianca} com baixa confiança — confira com ⏱).` : '.') + ' Confira e clique em ✅.';
    if (auto) msgBusca('✔ ' + t); else toast(t, 6000);
  } catch (e) { if (auto) msgBusca('⚠ ' + esc(e.message), true); else toast(e.message, 6000); }
  b.disabled = false; b.textContent = '🎯 Alinhar letra ao vocal';
}
$('#pAlign').onclick = () => editSlug && alinharLetra(false);
const _alinharAntigo = async () => {
  if (!editSlug) return;
  if (!$('#pLetraEd').value.trim()) return toast('Cole a letra oficial primeiro.');
  const b = $('#pAlign'); b.disabled = true; b.textContent = '⏳ Alinhando (≈20–60 s)…';
  try {
    const r = await api(`/api/musicas/${editSlug}/alinhar`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ letra: $('#pLetraEd').value, idioma: $('#pLangEd').value }) });
    $('#pLrc').value = r.lrc;
    toast(`Letra sincronizada: ${r.linhas} linhas` + (r.baixa_confianca ? ` (${r.baixa_confianca} com baixa confiança, confira com ⏱)` : '.'), 6000);
    if (KP.song?.slug === editSlug) KP.load(editSlug);
    if (TP.song?.slug === editSlug) TP.load(editSlug);
  } catch (e) { toast(e.message, 6000); }
  b.disabled = false; b.textContent = '🎯 Alinhar letra ao vocal';
};
$('#pSave').onclick = async () => {
  const b = $('#pSave'), semTempos = !/^\s*\[\d+:\d+/m.test($('#pLrc').value);
  b.disabled = true; b.textContent = semTempos ? '⏳ Sincronizando a letra (≈30–90 s)…' : '⏳ Salvando…';
  try {
    const r = await api(`/api/musicas/${editSlug}/legenda`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lrc: $('#pLrc').value }) });
    if (r.lrc) $('#pLrc').value = r.lrc;                       // mostra os tempos calculados
    recarregarPlayers();
    toast(r.modo === 'alinhada' ? `Letra sincronizada (${r.linhas} linhas) — ${r.metodo || ''}.` : `Legenda salva (${r.linhas} linhas); os tempos das linhas alteradas foram recalculados.`, 6000);
  } catch (e) { toast(e.message, 6000); }
  b.disabled = false; b.textContent = 'Salvar legenda';
};

/* ---------------- karaokê ---------------- */
$('#kGuide').oninput = e => KP.guide.volume = +e.target.value;
$('#kVol').oninput = e => KP.ws && KP.ws.setVolume(+e.target.value);
$('#kPlay').onclick = async () => {
  if (!KP.song) return toast('Escolha uma música na lista.');
  KP.guide.volume = +$('#kGuide').value; await KP.play({ from: 0, record: $('#kRec').checked });
  if (KP.ws) KP.ws.setVolume(+$('#kVol').value);
};
$('#kStop').onclick = () => KP.stop(false);
KP.onDone = async info => {
  if (!info) return;
  if (info.blob.size < 16000 * 2 * 5) return toast('Gravação curta demais para pontuar (mín. 5 s).');
  modal('Calculando sua nota…', '<p><span class="spin"></span>Comparando sua voz com o vocal original…</p>');
  try { const r = await enviar(KP, info, 'karaoke'); modal(`${KP.song.titulo}`, scoreHTML(r)); refreshSongs(); }
  catch (e) { modal('Não foi possível avaliar', `<p>${esc(e.message)}</p>`); }
};

/* ---------------- treino ---------------- */
let ultimo = null;
$('#tGuide').oninput = e => TP.guide.volume = +e.target.value;
$('#tSong').onchange = async e => {
  if (!e.target.value) return;
  try {
    const d = await TP.load(e.target.value);
    const ops = d.legenda.linhas.map((l, i) => `<option value="${i}">${i + 1}. ${esc(l.texto.slice(0, 48))}</option>`).join('');
    $('#tFrom').innerHTML = ops; $('#tTo').innerHTML = ops; $('#tDemoLine').innerHTML = ops;
    $('#tTo').value = Math.min(3, d.legenda.linhas.length - 1);
    $('#tResult').classList.add('hidden'); $('#tSpeak').disabled = true; ultimo = null;
  } catch (err) { toast(err.message); }
};
$('#tFrom').onchange = () => { if (+$('#tTo').value < +$('#tFrom').value) $('#tTo').value = $('#tFrom').value; $('#tDemoLine').value = $('#tFrom').value; };
$('#tSing').onclick = async () => {
  if (!TP.song) return toast('Escolha uma música.');
  const L = TP.lines, a = +$('#tFrom').value, b = Math.max(a, +$('#tTo').value);
  TP.guide.volume = +$('#tGuide').value;
  await TP.play({ from: Math.max(0, L[a].s - 1.5), to: L[b].e + 0.8, record: true, rate: +$('#tRate').value });
};
$('#tStop').onclick = () => TP.stop(false);
TP.onDone = async info => {
  if (!info) return;
  if (info.blob.size < 16000 * 2 * 2) return toast('Gravação curta demais.');
  $('#tResult').classList.remove('hidden');
  $('#tScore').innerHTML = '<p><span class="spin"></span>Analisando a fundo sua voz e consultando o professor…</p>'; $('#tCoach').textContent = ''; $('#tDeep').innerHTML = ''; $('#tLines').innerHTML = '';
  try {
    const r = await enviar(TP, info, 'treino', { idioma_prof: $('#tLangProf').value });
    ultimo = r; renderTreino(r); $('#tSpeak').disabled = false;
  } catch (e) { $('#tScore').innerHTML = `<p>${esc(e.message)}</p>`; }
};
function renderTreino(r) {
  $('#tScore').innerHTML = scoreHTML(r);
  $('#tCoach').textContent = r.professor || '';
  const p = r.profundo || {}, vv = p.vibrato_voce || {}, vo = p.vibrato_original || {};
  const sinal = v => (v > 0 ? '+' : '') + v;
  const it = [
    ['Tendência de afinação', `${sinal(r.detalhes.tendencia_cents)} cents`, r.detalhes.tendencia_cents > 15 ? 'acima da nota' : r.detalhes.tendencia_cents < -15 ? 'abaixo da nota' : 'centrada'],
    ['Notas afinadas', `${r.detalhes.notas_afinadas_pct}%`, 'dentro de ±50 cents'],
    ['Ritmo', `${sinal(Math.round(r.detalhes.desvio_ritmo_s * 1000))} ms`, '+ atrasado / − adiantado'],
    ['Sua extensão', p.extensao_voce || '-', `original: ${p.extensao_original || '-'}`],
    ['Oitava', p.oitava_relativa ? `${sinal(p.oitava_relativa)} oitava` : 'mesma', 'em relação ao original'],
    ['Vibrato', vv.com_vibrato ? `${vv.com_vibrato}/${vv.notas_longas} notas` : 'não detectado', vv.taxa_hz ? `${vv.taxa_hz} Hz · ${vv.extensao_cents} c (orig. ${vo.com_vibrato || 0}/${vo.notas_longas || 0})` : `original: ${vo.com_vibrato || 0}/${vo.notas_longas || 0}`],
    ['Ataque das notas', `${sinal(p.ataque_medio_cents ?? 0)} cents`, (p.ataque_medio_cents ?? 0) < -30 ? 'entra por baixo' : 'ok'],
    ['Final das frases', `${sinal(p.final_de_frase_cents ?? 0)} cents`, (p.final_de_frase_cents ?? 0) < -30 ? 'afinação cai no fim' : 'ok'],
  ];
  $('#tDeep').innerHTML = it.map(([a, b, c]) => `<div><small>${a}</small><b>${esc(b)}</b><small>${esc(c)}</small></div>`).join('');
  $('#tLines').innerHTML = r.linhas.map(l => `<div class="ln" data-i="${l.i}"><span class="n" style="background:${corNota(l.nota)}">${l.nota}</span><span>${esc(l.texto)}</span><small>${l.tendencia > 0 ? '+' : ''}${l.tendencia}c</small></div>`).join('');
  if (p.piores_linhas?.length) $('#tDemoLine').value = p.piores_linhas[0];
  drawCurve($('#tCurve'), r.curva);
}
$('#tLines').onclick = e => { const el = e.target.closest('[data-i]'); if (!el) return; $('#tFrom').value = el.dataset.i; $('#tTo').value = el.dataset.i; $('#tDemoLine').value = el.dataset.i; toast('Trecho selecionado — clique em "Cantar trecho".'); window.scrollTo({ top: 0, behavior: 'smooth' }); };
function drawCurve(c, cv) {
  const dpr = devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight; c.width = W * dpr; c.height = H * dpr;
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  const vals = cv.ref.concat(cv.usr).filter(v => v != null); if (!vals.length) return;
  const lo = Math.min(...vals) - 1, hi = Math.max(...vals) + 1, t0 = cv.t[0], t1 = cv.t[cv.t.length - 1] || t0 + 1;
  const x = t => 8 + (t - t0) / (t1 - t0) * (W - 16), y = m => H - 10 - (m - lo) / (hi - lo) * (H - 20);
  const linha = (arr, cor, lw) => { g.strokeStyle = cor; g.lineWidth = lw; g.lineCap = 'round'; g.beginPath(); let pen = false;
    arr.forEach((m, i) => { if (m == null) { pen = false; return; } if (!pen) { g.moveTo(x(cv.t[i]), y(m)); pen = true; } else g.lineTo(x(cv.t[i]), y(m)); }); g.stroke(); };
  linha(cv.ref, 'rgba(122,92,255,.75)', 6); linha(cv.usr, '#3dffa8', 2);
}
$('#tDemo').onclick = async () => {
  if (!TP.song) return toast('Escolha uma música.');
  const b = $('#tDemo'); b.disabled = true; b.textContent = '⏳ Gerando demonstração…';
  try {
    const r = await api('/api/demo', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ slug: TP.song.slug, linha: +$('#tDemoLine').value, idioma_prof: $('#tLangProf').value, genero: $('#tGen').value }) });
    const a = $('#tAudio'); a.classList.remove('hidden'); a.src = r.url; a.play();
  } catch (e) { toast(e.message); }
  b.disabled = false; b.textContent = '🎧 Demonstração da IA';
};
$('#tSpeak').onclick = async () => {
  if (!ultimo?.professor) return;
  const b = $('#tSpeak'); b.disabled = true; b.textContent = '⏳ Sintetizando voz…';
  try {
    const r = await api('/api/falar', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ texto: ultimo.professor, idioma: 'pt', genero: $('#tGen').value, idioma_musica: TP.song?.idioma || 'en' }) });
    const a = $('#tAudio'); a.classList.remove('hidden'); a.src = r.url; a.play();
  } catch (e) { toast(e.message); }
  b.disabled = false; b.textContent = '🗣️ Ouvir professor';
};

/* ---------------- status ---------------- */
(async () => {
  refreshSongs();
  try {
    await atualizarStatus(); setInterval(atualizarStatus, 15000);
  } catch { $('#status').textContent = 'servidor indisponível'; }
})();


/* =================== APRENDENDO A CANTAR =================== */
const AULA = { nivel: 'iniciante', plano: null, slug: null, atual: 0, feitos: new Set() };
const NIV_UI = { iniciante: { taxa: '0.8', guia: 0.6 }, praticante: { taxa: '0.9', guia: 0.3 }, veterano: { taxa: '1', guia: 0 } };
const jpost = (url, body) => api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const chaveProg = () => `pk_aula_${AULA.slug}_${AULA.nivel}`;

function setNivel(n) {
  AULA.nivel = n;
  document.querySelectorAll('#tab-aula .nivel').forEach(b => b.classList.toggle('on', b.dataset.n === n));
  const t = $('#tab-aula'); t.classList.remove('nivel-iniciante', 'nivel-praticante', 'nivel-veterano'); t.classList.add('nivel-' + n);
  $('#aRate').value = NIV_UI[n].taxa; $('#aGuide').value = NIV_UI[n].guia; AP.guide.volume = NIV_UI[n].guia;
  if (AULA.plano && AULA.plano.nivel !== n) toast('Nível alterado: clique em "Começar aula" para o professor refazer o plano.');
}
document.querySelectorAll('#tab-aula .nivel').forEach(b => b.onclick = () => setNivel(b.dataset.n));
$('#aGuide').oninput = e => AP.guide.volume = +e.target.value;
$('#aStop').onclick = () => AP.stop(false);

async function aulaPerfil() {
  try { const p = await api('/api/aula/perfil'); $('#aPerfil').textContent = p.tem_perfil ? `🎙️ Sua extensão medida: ${p.extensao} (${p.sessoes} sessões). O professor usa isso para ajustar o tom.` : '🎙️ Ainda não conheço sua extensão vocal: ela será medida automaticamente quando você praticar.'; } catch { }
}
$('#aRand').onclick = async () => {
  try { const r = await api(`/api/aula/sugerir?nivel=${AULA.nivel}&excluir=${$('#aSong').value || ''}`); $('#aSong').value = r.slug; const ms = SONGS.find(s => s.slug === r.slug); toast('O professor escolheu: ' + (ms ? `${ms.artista} — ${ms.titulo}` : r.slug)); }
  catch (e) { toast(e.message); }
};

$('#aStart').onclick = async () => {
  if (!$('#aSong').value) { await $('#aRand').onclick(); if (!$('#aSong').value) return; }
  const b = $('#aStart'); b.disabled = true; b.innerHTML = '<span class="spin"></span>O professor está estudando a música…';
  try {
    AULA.slug = $('#aSong').value;
    const [plano] = await Promise.all([jpost('/api/aula/plano', { slug: AULA.slug, nivel: AULA.nivel, idioma_prof: $('#aLangProf').value }), AP.load(AULA.slug)]);
    AULA.plano = plano; AULA.atual = 0;
    try { AULA.feitos = new Set(JSON.parse(localStorage.getItem(chaveProg()) || '[]')); } catch { AULA.feitos = new Set(); }
    $('#aRate').value = NIV_UI[AULA.nivel].taxa; $('#aGuide').value = plano.config.guia; AP.guide.volume = plano.config.guia;
    renderAula(); $('#aAula').classList.remove('hidden'); $('#aAula').scrollIntoView({ behavior: 'smooth' });
    if (!plano.llm) toast('LLM offline: aula montada com o roteiro automático do professor.', 6000);
  } catch (e) { toast(e.message, 6000); }
  b.disabled = false; b.textContent = '📚 Começar aula';
};

function renderAula() {
  const p = AULA.plano, a = p.analise, ad = a.adequacao || {};
  const it = [
    ['Tonalidade', a.tom, 'centro tonal da melodia', ''],
    ['Andamento', a.bpm ? a.bpm + ' BPM' : '—', 'batidas por minuto', ''],
    ['Tessitura', a.tessitura, 'região onde a voz mais fica', ''],
    ['Dificuldade', a.dificuldade + ' / 10', a.dificuldade < 4 ? 'tranquila' : a.dificuldade < 7 ? 'intermediária' : 'desafiadora', ''],
    ['Extremos', a.extremos, 'nota mais grave / mais aguda', 'av-tec'],
    ['Maior salto', a.maior_salto + ' semitons', `${a.saltos_grandes} saltos ≥ 5 semitons`, 'av-tec'],
    ['Notas longas', a.notas_longas, 'sustentadas por ≥ 1 s', 'av-tec'],
    ['Respirações curtas', a.respiracoes_curtas, 'menos de 0,35 s entre frases', 'av-vet'],
  ];
  if (ad.tem_perfil) it.push(['Sua voz', ad.voce, ad.texto, '']);
  $('#aAnalise').innerHTML = it.map(([t, v, d, c]) => `<div class="${c}"><small>${t}</small><b>${esc(v)}</b><small>${esc(d)}</small></div>`).join('');
  $('#aVisao').textContent = p.visao_geral;
  $('#aAquecLista').innerHTML = p.aquecimento.map(x => `<li>${esc(x)}</li>`).join('');
  $('#aFinal').textContent = p.dica_final;
  $('#aPassos').innerHTML = p.passos.map((ps, k) => `
    <div class="card passo ${AULA.feitos.has(ps.n) ? 'feito' : ''} ${k === AULA.atual ? 'atual' : ''}" id="ps${k}">
      <div class="ptop"><h3>Passo ${ps.n} — ${esc(ps.titulo)}</h3>
        <span class="chip">dificuldade ${ps.dificuldade}/10</span>
        <span class="chip av-tec">nota mais aguda ${esc(ps.nota_mais_alta)}</span>
        <span class="chip av-vet">salto máx. ${ps.maior_salto} st</span>
        ${AULA.feitos.has(ps.n) ? '<span class="chip ok">✔ concluído</span>' : ''}</div>
      <div class="letra">${ps.linhas.map(esc).join('\n')}</div>
      <div class="blocos">
        <div><small>🎵 Como cantar</small>${esc(ps.como_cantar)}</div>
        <div><small>🧠 Técnica</small>${esc(ps.tecnica)}</div>
        <div><small>🏋️ Exercício</small>${esc(ps.exercicio)}</div>
      </div>
      <div class="acoes">
        <button class="btn" data-ac="ouvir" data-k="${k}">🗣️ Ouvir explicação</button>
        <button class="btn" data-ac="modelo" data-k="${k}">🎧 Ouvir modelo</button>
        <button class="btn" data-ac="escutar" data-k="${k}">👂 Só escutar o trecho</button>
        <button class="btn primary" data-ac="praticar" data-k="${k}">🎤 Praticar (meta ${p.config.meta})</button>
      </div>
      <div class="res" id="pr${k}"></div>
    </div>`).join('');
  atualizarProgresso();
}
function atualizarProgresso() {
  const tot = AULA.plano.passos.length, f = AULA.plano.passos.filter(p => AULA.feitos.has(p.n)).length;
  $('#aProg').style.width = (f / tot * 100) + '%';
  $('#aProgTxt').textContent = `${f} de ${tot} passos concluídos` + (f === tot ? ' — 🎉 aula completa! Experimente cantar a música inteira no Karaokê.' : '');
}
function tocar(url) { const a = $('#aAudio'); a.classList.remove('hidden'); a.src = url; a.play(); }
async function falarProf(texto, btn) {
  const old = btn.textContent; btn.disabled = true; btn.textContent = '⏳ Sintetizando…';
  try { const r = await jpost('/api/falar', { texto, idioma: 'pt', genero: $('#aGen').value, idioma_musica: AP.song?.idioma || 'en' }); tocar(r.url); }
  catch (e) { toast(e.message); }
  btn.disabled = false; btn.textContent = old;
}
$('#aOuvirVisao').onclick = e => AULA.plano && falarProf(AULA.plano.visao_geral, e.target);
$('#aAquec').onclick = async () => {
  if (!AULA.plano) return;
  const b = $('#aAquec'); b.disabled = true; b.textContent = '⏳ Preparando o aquecimento…';
  try { const r = await jpost('/api/aula/aquecimento', { slug: AULA.slug, nivel: AULA.nivel, idioma_prof: $('#aLangProf').value, genero: $('#aGen').value }); tocar(r.url); toast(`Aquecimento em ${r.tom}: repita cada exercício no silêncio.`, 5000); }
  catch (e) { toast(e.message); }
  b.disabled = false; b.textContent = '▶ Aquecimento guiado';
};

let passoGravando = null;
$('#aPassos').onclick = async e => {
  const b = e.target.closest('[data-ac]'); if (!b) return;
  const k = +b.dataset.k, ps = AULA.plano.passos[k], L = AP.lines;
  AULA.atual = k; document.querySelectorAll('.passo').forEach((el, i) => el.classList.toggle('atual', i === k));
  const de = Math.max(0, L[ps.ini].s - 1.5), ate = L[ps.fim].e + 0.8;
  if (b.dataset.ac === 'ouvir') return falarProf(`${ps.titulo}. ${ps.como_cantar} ${AULA.nivel !== 'iniciante' ? ps.tecnica : ''} ${ps.exercicio}`, b);
  if (b.dataset.ac === 'modelo') {
    b.disabled = true; b.textContent = '⏳ Gerando modelo…';
    try { const r = await jpost('/api/demo', { slug: AULA.slug, linha: ps.ini, idioma_prof: $('#aLangProf').value, genero: $('#aGen').value }); tocar(r.url); }
    catch (err) { toast(err.message); }
    b.disabled = false; b.textContent = '🎧 Ouvir modelo'; return;
  }
  $('#aAudio').pause();
  if (AP.playing || CONTANDO) return;
  document.querySelector('#tab-aula .stage').scrollIntoView({ behavior: 'smooth', block: 'center' });
  const praticar = b.dataset.ac === 'praticar';
  // começa no início da frase: entrada instrumental curta, sem pegar o final da frase anterior
  const ant = ps.ini > 0 ? L[ps.ini - 1].e + 0.15 : 0;
  const inicio = Math.max(0, ant, L[ps.ini].s - 2.0);
  const fim = ps.fim + 1 < L.length ? Math.min(L[ps.fim].e + 0.8, L[ps.fim + 1].s - 0.1) : L[ps.fim].e + 0.8;
  mostrarLicao(ps, praticar);
  AP.stop(true); AP.clip = [ps.ini, ps.fim]; AP.ws.setTime(inicio); AP.lastLine = -99;
  if (praticar) { if (!(await contagem(3))) return; }
  passoGravando = praticar ? k : null;
  AP.guide.volume = +$('#aGuide').value;
  await AP.play({ from: inicio, to: fim, record: praticar, rate: +$('#aRate').value });
  AP.clip = [ps.ini, ps.fim];
};
let CONTANDO = false;
function contagem(n, p = 'a', msg = null) {
  return new Promise(res => {
    CONTANDO = true; const ov = $(`#${p}Count`), num = $(`#${p}CountN`); ov.classList.remove('hidden');
    if (msg != null) { const sm = ov.querySelector('small'); if (sm) sm.innerHTML = msg; }
    try { Mic.init(); } catch { }
    let i = n; num.textContent = i; palcoMsg({ tipo: 'contagem', n: i, msg });
    const tick = () => {
      i--; if (i > 0) { num.textContent = i; palcoMsg({ tipo: 'contagem', n: i, msg }); num.style.animation = 'none'; void num.offsetWidth; num.style.animation = ''; setTimeout(tick, 1000); }
      else { num.textContent = '🎤'; palcoMsg({ tipo: 'contagem', n: 0 }); setTimeout(() => { ov.classList.add('hidden'); CONTANDO = false; res(true); }, 350); }
    };
    setTimeout(tick, 1000);
  });
}
function mostrarLicao(ps, praticar) {
  const box = $('#aLicao');
  box.innerHTML = `<h4>${praticar ? '🎤 Praticando' : '👂 Ouvindo'} — Passo ${ps.n}: ${esc(ps.titulo)} <span class="chip">meta ${AULA.plano.config.meta}</span></h4>
    <div class="lt">${ps.linhas.map(esc).join('\n')}</div>
    <p><b>Como cantar:</b> ${esc(ps.como_cantar)}</p>
    <p class="av-tec"><b>Técnica:</b> ${esc(ps.tecnica)}</p>`;
  box.classList.remove('hidden');
}
AP.onDone = async info => {
  const k = passoGravando; passoGravando = null;
  setTimeout(() => { if (!AP.playing) $('#aLicao').classList.add('hidden'); }, 4000);
  if (k == null || !info) return;
  const ps = AULA.plano.passos[k], box = $('#pr' + k);
  box.scrollIntoView({ behavior: 'smooth', block: 'center' });
  if (info.blob.size < 16000 * 2 * 2) { box.innerHTML = '<p>Gravação curta demais.</p>'; return; }
  box.innerHTML = '<p><span class="spin"></span>O professor está ouvindo sua gravação…</p>';
  try {
    const fd = new FormData();
    Object.entries({ slug: AULA.slug, nivel: AULA.nivel, inicio: info.inicio, taxa: info.taxa, transpor: info.transpor || 0, idioma_prof: $('#aLangProf').value, passo: JSON.stringify(ps) }).forEach(([a, v]) => fd.append(a, v));
    fd.append('audio', info.blob, 'voz.wav');
    const r = await api('/api/aula/praticar', { method: 'POST', body: fd });
    if (r.aprovado) { AULA.feitos.add(ps.n); try { localStorage.setItem(chaveProg(), JSON.stringify([...AULA.feitos])); } catch { } }
    const det = r.detalhes, pf = r.profundo || {};
    box.innerHTML = `${scoreHTML({ ...r, dicas: [] }).replace('<h3>Como melhorar</h3><ul class="tips"></ul>', '')}
      <p class="aprov ${r.aprovado ? 'sim' : 'nao'}">${r.aprovado ? `✔ Meta do nível atingida (${r.meta})! Pode seguir para o próximo passo.` : `Meta do nível: ${r.meta}. Repita o trecho seguindo a correção abaixo.`}</p>
      <div class="coach">${esc(r.professor)}</div>
      <div class="deep av-tec"><div><small>Tendência</small><b>${det.tendencia_cents > 0 ? '+' : ''}${det.tendencia_cents} cents</b></div>
        <div><small>Ritmo</small><b>${Math.round(det.desvio_ritmo_s * 1000)} ms</b></div>
        <div class="av-vet"><small>Ataque / final</small><b>${pf.ataque_medio_cents ?? 0} / ${pf.final_de_frase_cents ?? 0} c</b></div>
        <div class="av-vet"><small>Vibrato</small><b>${pf.vibrato_voce?.com_vibrato || 0}/${pf.vibrato_voce?.notas_longas || 0} notas</b></div></div>
      <canvas class="curve" id="cv${k}"></canvas>
      <div class="acoes" style="margin-top:10px"><button class="btn" data-fala="${k}">🗣️ Ouvir correção</button>
        ${r.aprovado && k + 1 < AULA.plano.passos.length ? `<button class="btn primary" data-prox="${k + 1}">➡ Próximo passo</button>` : ''}</div>`;
    box.querySelector('[data-fala]').onclick = ev => falarProf(r.professor, ev.target);
    box.querySelector('[data-prox]')?.addEventListener('click', ev => { const n = +ev.target.dataset.prox; renderAula(); $('#ps' + n).scrollIntoView({ behavior: 'smooth' }); AULA.atual = n; });
    drawCurve($('#cv' + k), r.curva);
    $('#ps' + k).classList.toggle('feito', AULA.feitos.has(ps.n)); atualizarProgresso(); aulaPerfil();
  } catch (e) { box.innerHTML = `<p>${esc(e.message)}</p>`; }
};


/* =================== MEU PROGRESSO =================== */
const CATS = [['afinacao', 'Afinação', '#ff4fd8'], ['ritmo', 'Ritmo', '#ffe14d'], ['presenca', 'Presença', '#3dffa8'], ['estabilidade', 'Estabilidade', '#5cc8ff'], ['dinamica', 'Dinâmica', '#ffb347']];
const MODOS = { karaoke: '🎤 Karaokê', treino: '🎓 Treino', aula: '📚 Aula' };
const corV = v => v == null ? 'transparent' : v >= 80 ? 'rgba(61,255,168,.22)' : v >= 60 ? 'rgba(255,225,77,.18)' : 'rgba(255,79,100,.2)';
const dataBR = d => new Date(d).toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
let PROG = null, DET = { slug: null, hist: [], off: new Set() };

function linhasChart(c, series, opts = {}) {
  const dpr = devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight; c.width = W * dpr; c.height = H * dpr;
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  const n = Math.max(...series.map(s => s.v.length), 0); if (!n) { g.fillStyle = '#9a93b5'; g.font = '14px Outfit, system-ui, sans-serif'; g.fillText('Sem tentativas ainda.', 16, 30); return; }
  const L = 34, R = 12, T = 12, B = 22, x = i => L + (n === 1 ? (W - L - R) / 2 : i / (n - 1) * (W - L - R)), y = v => T + (1 - v / 100) * (H - T - B);
  g.font = '11px Outfit, system-ui, sans-serif'; g.fillStyle = '#9a93b5'; g.strokeStyle = 'rgba(255,255,255,.06)';
  for (const v of [0, 25, 50, 75, 100]) { g.beginPath(); g.moveTo(L, y(v)); g.lineTo(W - R, y(v)); g.stroke(); g.fillText(v, 6, y(v) + 4); }
  if (opts.meta) { g.setLineDash([5, 5]); g.strokeStyle = 'rgba(255,225,77,.5)'; g.beginPath(); g.moveTo(L, y(opts.meta)); g.lineTo(W - R, y(opts.meta)); g.stroke(); g.setLineDash([]); }
  for (const s of series) {
    g.strokeStyle = s.cor; g.lineWidth = s.w || 2; g.beginPath();
    s.v.forEach((v, i) => i ? g.lineTo(x(i), y(v)) : g.moveTo(x(i), y(v))); g.stroke();
    if (s.pontos) s.v.forEach((v, i) => { g.fillStyle = s.corPonto ? s.corPonto(i) : s.cor; g.beginPath(); g.arc(x(i), y(v), 3.5, 0, 7); g.fill(); });
  }
  if (opts.rotulos) { g.fillStyle = '#9a93b5'; const passo = Math.ceil(n / 8); opts.rotulos.forEach((r, i) => { if (i % passo === 0) g.fillText(r, x(i) - 14, H - 6); }); }
}
function spark(c, v) {
  const dpr = devicePixelRatio || 1, W = 110, H = 28; c.width = W * dpr; c.height = H * dpr;
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  if (v.length < 2) return; const x = i => 2 + i / (v.length - 1) * (W - 4), y = n => H - 3 - n / 100 * (H - 6);
  g.strokeStyle = v[v.length - 1] >= v[0] ? '#3dffa8' : '#ff6b81'; g.lineWidth = 1.6; g.beginPath();
  v.forEach((n, i) => i ? g.lineTo(x(i), y(n)) : g.moveTo(x(i), y(n))); g.stroke();
}

async function carregarProgresso() {
  try { PROG = await api('/api/progresso'); } catch (e) { return toast(e.message); }
  const G = PROG.global, comNota = PROG.musicas.filter(m => m.tentativas);
  const melhor = comNota.slice().sort((a, b) => b.melhor - a.melhor)[0];
  const nome = k => CATS.find(c => c[0] === k)?.[1] || '-';
  $('#gKpis').innerHTML = [
    ['Tentativas avaliadas', G.tentativas, `${G.semana || 0} nos últimos 7 dias`],
    ['Nota média geral', G.media ?? '—', 'todas as músicas e modos'],
    ['Melhor nota', melhor ? melhor.melhor : '—', melhor ? esc(melhor.titulo) : ''],
    ['Ponto forte', G.forte ? nome(G.forte) : '—', G.forte ? `média ${G.sub[G.forte]}` : ''],
    ['A desenvolver', G.fraco ? nome(G.fraco) : '—', G.fraco ? `média ${G.sub[G.fraco]}` : ''],
    ['Extensão vocal', G.extensao || '—', 'medida nas práticas'],
  ].map(([a, b, c]) => `<div class="kpi"><small>${a}</small><b>${b}</b><span>${c}</span></div>`).join('');
  linhasChart($('#gSerie'), [{ v: (G.serie || []).map(p => p.nota), cor: '#7a5cff', w: 2, pontos: true, corPonto: i => corV(G.serie[i].nota).replace(/[\d.]+\)$/, '1)') }], { rotulos: (G.serie || []).map(p => dataBR(p.data).slice(0, 5)) });
  $('#gSub').innerHTML = G.sub ? CATS.map(([k, n]) => `<div class="b"><span>${n}</span><div class="tr"><i style="width:${G.sub[k]}%"></i></div><b>${Math.round(G.sub[k])}</b></div>`).join('') : '<p class="hint">Cante e pontue alguma música para ver suas habilidades.</p>';
  const dicasCat = { afinacao: 'pratique os trechos difíceis no Treino com o guia vocal e observe a linha de pitch.', ritmo: 'acompanhe a letra que acende e marque o pulso com o pé antes das entradas.', presenca: 'cante todas as frases, mesmo baixinho — silêncios derrubam a nota.', estabilidade: 'faça o exercício de sustentação "sss" e notas longas no Aquecimento guiado.', dinamica: 'imite onde o cantor original cresce e recua na intensidade.' };
  $('#gDica').textContent = G.fraco ? `Foco sugerido: ${nome(G.fraco)} — ${dicasCat[G.fraco]}` : '';
  const ev = v => v > 0 ? `<span class="up">▲ ${v}</span>` : v < 0 ? `<span class="down">▼ ${Math.abs(v)}</span>` : '—';
  $('#gTab').innerHTML = `<tr><th>Artista</th><th>Música</th><th>Tentativas</th><th>1ª</th><th>Última</th><th>Melhor</th><th>Média</th><th>Melhor completa</th><th>Evolução</th>${CATS.map(c => `<th>${c[1]}</th>`).join('')}<th>Tendência</th><th>Último treino</th></tr>` +
    PROG.musicas.map(m => m.tentativas ? `<tr class="cl" data-s="${m.slug}"><td>${esc(m.artista)}</td><td><b>${esc(m.titulo)}</b></td><td>${m.tentativas}</td>
      ${[m.primeira, m.ultima, m.melhor, m.media, m.melhor_completa].map(v => `<td class="v" style="background:${corV(v)}">${v ?? '—'}</td>`).join('')}
      <td>${ev(m.evolucao)}</td>${CATS.map(([k]) => `<td class="v" style="background:${corV(m.sub[k])}">${Math.round(m.sub[k])}</td>`).join('')}
      <td><canvas class="spark" data-sp="${m.slug}"></canvas></td><td>${dataBR(m.ultima_data)}</td></tr>`
      : `<tr><td>${esc(m.artista)}</td><td>${esc(m.titulo)}</td><td colspan="${8 + CATS.length}" class="hint">ainda não pontuada</td></tr>`).join('');
  document.querySelectorAll('[data-sp]').forEach(c => spark(c, PROG.musicas.find(m => m.slug === c.dataset.sp).serie));
  if (DET.slug) abrirDetalhe(DET.slug);
}
$('#gTab').onclick = e => { const tr = e.target.closest('[data-s]'); if (tr) abrirDetalhe(tr.dataset.s); };
async function abrirDetalhe(slug) {
  DET.slug = slug; DET.hist = await api('/api/progresso/' + slug);
  const pm = PROG.musicas.find(m => m.slug === slug); $('#gDetTit').textContent = '📊 ' + (pm ? `${pm.artista} — ${pm.titulo}` : slug);
  $('#gDet').classList.remove('hidden'); desenharDetalhe();
  $('#gDet').scrollIntoView({ behavior: 'smooth' });
}
function desenharDetalhe() {
  const h = DET.hist.filter(x => !$('#gModo').value || x.modo === $('#gModo').value);
  const series = [{ k: 'nota', n: 'Nota geral', cor: '#ffffff', w: 3, v: h.map(x => x.nota), pontos: true }]
    .concat(CATS.map(([k, n, cor]) => ({ k, n, cor, w: 1.5, v: h.map(x => x.sub[k]) })));
  linhasChart($('#gHist'), series.filter(s => !DET.off.has(s.k)), { rotulos: h.map(x => dataBR(x.data).slice(0, 5)), meta: 80 });
  $('#gLeg').innerHTML = series.map(s => `<span class="sw ${DET.off.has(s.k) ? 'off' : ''}" data-k="${s.k}"><i style="background:${s.cor}"></i>${s.n}</span>`).join('') + '<span class="hint">· linha tracejada = 80 (nível veterano)</span>';
  $('#gTent').innerHTML = `<tr><th>Data</th><th>Modo</th><th>Trecho</th><th>Nota</th>${CATS.map(c => `<th>${c[1]}</th>`).join('')}<th>vs. anterior</th></tr>` +
    h.slice().reverse().map((x, i, arr) => { const ant = arr[i + 1]; const d = ant ? x.nota - ant.nota : null;
      return `<tr><td>${dataBR(x.data)}</td><td>${MODOS[x.modo] || x.modo}${x.nivel ? ' · ' + x.nivel : ''}</td><td>${esc(x.trecho)}</td>
      <td class="v" style="background:${corV(x.nota)}">${x.nota}</td>${CATS.map(([k]) => `<td class="v" style="background:${corV(x.sub[k])}">${x.sub[k]}</td>`).join('')}
      <td>${d == null ? '—' : d > 0 ? `<span class="up">+${d}</span>` : d < 0 ? `<span class="down">${d}</span>` : '0'}</td></tr>`; }).join('');
}
$('#gLeg').onclick = e => { const s = e.target.closest('[data-k]'); if (!s) return; DET.off.has(s.dataset.k) ? DET.off.delete(s.dataset.k) : DET.off.add(s.dataset.k); desenharDetalhe(); };
$('#gModo').onchange = desenharDetalhe;
$('#gZerar').onclick = async () => {
  if (!DET.slug || !confirm('Apagar todo o histórico de notas desta música?')) return;
  await api('/api/progresso/' + DET.slug, { method: 'DELETE' }); $('#gDet').classList.add('hidden'); DET.slug = null; carregarProgresso();
};

/* =================== CONTROLES EXTRAS: transposição (opcional), dueto, tela cheia / 2ª tela =================== */
const Extras = {
  montar(P) {
    const el = $(`#${P.p}Extras`); if (!el) return;
    const ops = [...Array(13)].map((_, i) => i - 6).map(v => `<option value="${v}" ${v === 0 ? 'selected' : ''}>${v > 0 ? '+' : ''}${v} st</option>`).join('');
    el.innerHTML = `
      <div class="grp"><label class="chk" title="Desligado = tom original da música"><input type="checkbox" id="${P.p}TrOn"> 🎚️ Transpor tom</label>
        <select id="${P.p}TrSt" title="semitons">${ops}</select>
        <button class="btn mini" id="${P.p}TrSug">✨ Sugerir para minha voz</button>
        <small class="trinfo" id="${P.p}TrInfo">Tom original</small></div>
      ${P.dueto ? `<div class="grp"><label>🎭 Parte<select id="${P.p}Parte"><option value="solo">Solo (voz principal)</option>
          <option value="dueto_principal">Dueto: eu = voz principal</option><option value="dueto_segunda">Dueto: eu = 2ª voz</option></select></label>
        <label class="slider">Outra voz<input type="range" id="${P.p}Outra" min="0" max="1" step="0.05" value="0.8"></label></div>` : ''}
      <div class="grp coro"><button class="btn mini toggle" id="${P.p}Coro" title="Tecla C · Ao cantar a 1ª voz, a 2ª voz (coro / backing vocal) da gravação original toca junto automaticamente">🎶 Coro original</button>
        <label class="slider">Volume do coro<input type="range" id="${P.p}CoroVol" min="0" max="1" step="0.05"></label>
        <small class="trinfo" id="${P.p}CoroInfo"></small></div>
      <div class="grp marcar"><span class="hint">Letra fora de sincronia?</span>
        <button class="btn mini" data-mk="adiantada" title="Tecla , (vírgula)">⏪ Adiantada</button>
        <button class="btn mini" data-mk="fora" title="Tecla M">📍 Marcar</button>
        <button class="btn mini" data-mk="atrasada" title="Tecla . (ponto)">⏩ Atrasada</button></div>
      ${P.palco ? `<div class="grp"><button class="btn mini" id="${P.p}Full">⛶ Tela cheia</button><button class="btn mini" id="${P.p}Tv">📺 Abrir na 2ª tela / TV</button></div>` : ''}`;
    el.querySelectorAll('[data-mk]').forEach(b => b.onclick = () => P.playing ? P.marcar(b.dataset.mk) : toast('Use durante a música, no momento em que notar a diferença.'));
    $(`#${P.p}Coro`).onclick = () => Coro.set(!Coro.ligado);
    $(`#${P.p}CoroVol`).value = Coro.vol;
    $(`#${P.p}CoroVol`).oninput = e => Coro.volume(+e.target.value);
    Coro.pintar(P);
    const on = $(`#${P.p}TrOn`), sel = $(`#${P.p}TrSt`);
    const salvar = () => { if (P.song) try { localStorage.setItem('pk_tr_' + P.song.slug, JSON.stringify({ on: on.checked, st: +sel.value })); } catch { } };
    const aplicar = st => P.setTransp(st).catch(e => toast(e.message, 6000));
    on.onchange = () => { salvar(); if (P.song) aplicar(on.checked ? +sel.value : 0); };
    sel.onchange = () => { salvar(); if (on.checked && P.song) aplicar(+sel.value); };
    $(`#${P.p}TrSug`).onclick = async () => {
      if (!P.song) return toast('Escolha uma música primeiro.');
      try {
        const r = await api(`/api/musicas/${P.song.slug}/sugestao_tom`);
        sel.value = r.semitons; salvar(); $(`#${P.p}TrInfo`).textContent = r.texto;
        if (on.checked) aplicar(r.semitons); else if (r.semitons) toast('Marque "Transpor tom" para aplicar a sugestão.', 5000);
      } catch (e) { toast(e.message); }
    };
    if (P.dueto) {
      $(`#${P.p}Parte`).onchange = async e => { const ok = await P.setParte(e.target.value); if (ok === false) e.target.value = 'solo'; };
      $(`#${P.p}Outra`).oninput = e => { P.other.volume = +e.target.value; if (P.parte === 'dueto_principal') Coro.volume(+e.target.value); };
    }
    if (P.palco) {
      $(`#${P.p}Full`).onclick = () => { const st = P.wave.closest('.stage'); document.fullscreenElement ? document.exitFullscreen() : st.requestFullscreen?.(); };
      $(`#${P.p}Tv`).onclick = () => window.open('/static/palco.html', 'pk_palco', 'width=1280,height=720');
    }
  },
  info(p) { return $(`#${p}TrInfo`); },
  aoCarregar(P) {
    const on = $(`#${P.p}TrOn`), sel = $(`#${P.p}TrSt`); if (!on) return;
    let pref = { on: false, st: 0 }; try { pref = JSON.parse(localStorage.getItem('pk_tr_' + P.song.slug)) || pref; } catch { }
    on.checked = !!pref.on; sel.value = pref.st || 0; $(`#${P.p}TrInfo`).textContent = 'Tom original';
    const pt = $(`#${P.p}Parte`); if (pt) pt.value = 'solo';
    if (pref.on && pref.st) P.setTransp(pref.st).catch(e => toast(e.message, 6000));
    Coro.pintar(P); Coro.info(P, '');
    if (Coro.ligado) Coro.aplicar(P);
  }
};

/* =================== CORO AUTOMÁTICO: ao cantar a 1ª voz, a 2ª voz original toca junto =================== */
const Coro = {
  ligado: (() => { try { return localStorage.getItem('pk_coro') === '1'; } catch { return false; } })(),
  vol: (() => { try { const v = localStorage.getItem('pk_coro_vol'); return v == null ? 0.8 : +v; } catch { return 0.8; } })(),
  isolando: new Set(),
  todos() { return [KP, TP, AP, FP]; },
  set(v) {
    this.ligado = v; try { localStorage.setItem('pk_coro', v ? '1' : '0'); } catch { }
    toast(v ? '🎶 Coro original LIGADO: a 2ª voz da gravação toca junto quando você canta a 1ª voz.' : 'Coro original desligado.', 4000);
    this.todos().forEach(P => { this.pintar(P); this.aplicar(P); });
  },
  volume(v) {
    this.vol = v; try { localStorage.setItem('pk_coro_vol', v); } catch { }
    this.todos().forEach(P => {
      if (P.parte === 'dueto_principal') P.other.volume = v;
      const s = $(`#${P.p}CoroVol`); if (s) s.value = v; const o = $(`#${P.p}Outra`); if (o && P.parte === 'dueto_principal') o.value = v;
    });
  },
  pintar(P) {
    const b = $(`#${P.p}Coro`); if (!b) return;
    b.classList.toggle('on', this.ligado); b.textContent = this.ligado ? '🎶 Coro original: LIGADO' : '🎶 Coro original: desligado';
    $(`#${P.p}CoroVol`)?.closest('label').classList.toggle('hidden', !this.ligado);
  },
  info(P, html) { const e = $(`#${P.p}CoroInfo`); if (e) e.innerHTML = html; },
  async aplicar(P) {
    if (!P.song) return;
    const sel = $(`#${P.p}Parte`);
    if (!this.ligado) {
      if (P.parte === 'dueto_principal') { await P.setParte('solo'); if (sel) sel.value = 'solo'; }
      this.info(P, ''); return;
    }
    if (P.parte === 'dueto_segunda') { this.info(P, 'Você está cantando a 2ª voz (a 1ª toca junto).'); return; }
    if (!P.fx.segunda) {                               // 2ª voz ainda não separada: separa agora, sozinho
      const slug = P.song.slug;
      if (this.isolando.has(slug)) return;
      this.isolando.add(slug);
      this.todos().filter(Q => Q.song?.slug === slug).forEach(Q => this.info(Q, '<span class="spin"></span>Separando a 2ª voz (30–90 s, só na 1ª vez)…'));
      try {
        const r = await api(`/api/musicas/${slug}/voz_principal`, { method: 'POST' });
        const d = await api(`/api/musicas/${slug}`);                 // letra com as cores da 2ª voz
        for (const Q of this.todos()) if (Q.song?.slug === slug) {
          Q.fx.segunda = r.urls.segunda; Q.fx.guia = r.urls.guia || Q.fx.guia;
          if (Q.tr) { const t = await api(`/api/musicas/${slug}/transpor?st=${Q.tr}`); Q.fx = { instrumental: t.instrumental, guia: t.guia, segunda: t.segunda }; }
          Q.song.legenda = d.legenda; Q.lines = d.legenda.linhas; Q.lastLine = -99;
          Q.ref = await api(`/api/musicas/${slug}/pitch`); Q.montarCum();
        }
      } catch (e) {
        this.todos().filter(Q => Q.song?.slug === slug).forEach(Q => this.info(Q, '⚠ ' + esc(e.message)));
        toast('Não foi possível separar a 2ª voz: ' + e.message, 8000); return;
      } finally { this.isolando.delete(slug); }
      if (!P.fx.segunda) { this.info(P, 'Esta música não tem 2ª voz separável.'); return; }
      this.todos().filter(Q => Q !== P && Q.song?.slug === slug).forEach(Q => this.aplicar(Q));
    }
    P.other.volume = this.vol;
    if (P.parte !== 'dueto_principal' && !(await P.setParte('dueto_principal'))) return;
    if (sel) sel.value = 'dueto_principal';
    this.info(P, '✔ 2ª voz original tocando junto');
  }
};
[KP, TP, AP, FP].forEach(P => Extras.montar(P));
document.addEventListener('keydown', e => {      // M , . = marcar dessincronia no player que estiver tocando
  if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) return;
  if (e.key.toLowerCase() === 'c' && !e.ctrlKey && !e.metaKey) { e.preventDefault(); return Coro.set(!Coro.ligado); }   // C = coro original
  const P = [KP, TP, AP, FP].find(x => x.playing); if (!P) return;
  const tipo = { m: 'fora', ',': 'adiantada', '.': 'atrasada' }[e.key.toLowerCase()];
  if (tipo) { e.preventDefault(); P.marcar(tipo); }
});
document.addEventListener('keydown', e => {      // F = tela cheia no Karaokê/Festa
  if (e.key.toLowerCase() !== 'f' || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) return;
  const P = $('#tab-festa').classList.contains('active') ? FP : $('#tab-karaoke').classList.contains('active') ? KP : null;
  if (P) $(`#${P.p}Full`)?.click();
});

/* =================== FESTA: cantores, fila, playlists e placar =================== */
const FESTA = (() => { let f = {}; try { f = JSON.parse(localStorage.getItem('pk_festa') || '{}'); } catch { } return { cantores: f.cantores || [], fila: f.fila || [], placar: f.placar || [], rodando: false, pulando: false, parando: false }; })();
let PLAYLISTS = [];
function salvarFesta() { try { localStorage.setItem('pk_festa', JSON.stringify({ cantores: FESTA.cantores, fila: FESTA.fila, placar: FESTA.placar })); } catch { } }
const nomeMusica = slug => { const m = SONGS.find(s => s.slug === slug); return m ? `${m.titulo} <small>· ${esc(m.artista)}</small>` : esc(slug); };
const MEDALHA = ['🥇', '🥈', '🥉'];
function ranking() {
  const g = new Map();
  for (const p of FESTA.placar) { if (!g.has(p.cantor)) g.set(p.cantor, []); g.get(p.cantor).push(p.nota); }
  return [...g].map(([c, ns]) => ({ cantor: c, media: Math.round(ns.reduce((a, b) => a + b, 0) / ns.length), melhor: Math.max(...ns), n: ns.length }))
    .sort((a, b) => b.media - a.media || b.melhor - a.melhor);
}
function renderFesta() {
  $('#fCantores').innerHTML = FESTA.cantores.map((c, i) => `<span class="chip cn">${esc(c)} <button data-rmc="${i}">✕</button></span>`).join('') || '<p class="hint">Adicione quem vai cantar.</p>';
  $('#fCantor').innerHTML = FESTA.cantores.map(c => `<option>${esc(c)}</option>`).join('') || '<option value="">(adicione cantores)</option>';
  if (SONGS.length) FESTA.fila = FESTA.fila.filter(x => SONGS.some(s => s.slug === x.slug));   // remove músicas excluídas
  $('#fFila').innerHTML = FESTA.fila.map((x, i) => `<div class="fitem ${i === 0 && FESTA.rodando ? 'agora' : ''}"><span class="n">${i + 1}</span>
      <div class="t"><b>${esc(x.cantor)}</b><span>${nomeMusica(x.slug)}</span></div>
      <button data-up="${i}" title="Subir">▲</button><button data-dn="${i}" title="Descer">▼</button><button data-rm="${i}" title="Remover">✕</button></div>`).join('')
    || '<p class="hint">A fila está vazia.</p>';
  const rk = ranking();
  $('#fRanking').innerHTML = rk.length ? `<tr><th></th><th>Cantor</th><th>Média</th><th>Melhor</th><th>Músicas</th></tr>` + rk.map((r, i) =>
    `<tr><td>${MEDALHA[i] || i + 1}</td><td><b>${esc(r.cantor)}</b></td><td class="v" style="background:${corV(r.media)}">${r.media}</td><td>${r.melhor}</td><td>${r.n}</td></tr>`).join('') : '<tr><td class="hint">Ninguém cantou ainda.</td></tr>';
  $('#fHist').innerHTML = FESTA.placar.slice().reverse().slice(0, 30).map(p => `<tr><td>${dataBR(p.data)}</td><td><b>${esc(p.cantor)}</b></td><td>${esc(p.titulo)}</td><td class="v" style="background:${corV(p.nota)}">${p.nota}</td></tr>`).join('');
  $('#fPl').innerHTML = PLAYLISTS.map(p => `<option value="${esc(p.nome)}">${esc(p.nome)} (${p.musicas.length})</option>`).join('') || '<option value="">(nenhuma playlist)</option>';
  $('#fGo').textContent = FESTA.rodando ? '⏸ Em andamento' : (FESTA.placar.length ? '▶ Continuar festa' : '▶ Começar festa');
  $('#fGo').disabled = FESTA.rodando;
}
async function carregarPlaylists() { try { PLAYLISTS = await api('/api/playlists'); } catch { PLAYLISTS = []; } renderFesta(); }
$('#fAddCantor').onclick = () => { const n = $('#fNome').value.trim(); if (!n) return; if (!FESTA.cantores.includes(n)) FESTA.cantores.push(n); $('#fNome').value = ''; salvarFesta(); renderFesta(); };
$('#fNome').onkeydown = e => { if (e.key === 'Enter') $('#fAddCantor').click(); };
$('#fCantores').onclick = e => { const i = e.target.dataset.rmc; if (i == null) return; FESTA.cantores.splice(+i, 1); salvarFesta(); renderFesta(); };
function proximoCantor() {                     // rodízio: quem cantou menos vai primeiro
  const c = FESTA.cantores; if (!c.length) return 'Convidado';
  const vezes = n => FESTA.fila.filter(x => x.cantor === n).length;
  return c.slice().sort((a, b) => vezes(a) - vezes(b))[0];
}
$('#fAdd').onclick = () => {
  const slug = $('#fSong').value; if (!slug) return toast('Escolha a música.');
  FESTA.fila.push({ slug, cantor: $('#fCantor').value || proximoCantor() }); salvarFesta(); renderFesta();
};
$('#fRand').onclick = () => {
  if (!SONGS.length) return toast('Prepare músicas primeiro.');
  const cs = FESTA.cantores.length ? FESTA.cantores : ['Convidado'];
  for (const c of cs) FESTA.fila.push({ slug: SONGS[Math.floor(Math.random() * SONGS.length)].slug, cantor: c });
  salvarFesta(); renderFesta();
};
$('#fFila').onclick = e => {
  const d = e.target.dataset, F = FESTA.fila, bloq = i => FESTA.rodando && i === 0;
  if (d.rm != null && !bloq(+d.rm)) F.splice(+d.rm, 1);
  if (d.up != null && +d.up > 0 && !bloq(+d.up - 1)) [F[+d.up - 1], F[+d.up]] = [F[+d.up], F[+d.up - 1]];
  if (d.dn != null && +d.dn < F.length - 1 && !bloq(+d.dn)) [F[+d.dn + 1], F[+d.dn]] = [F[+d.dn], F[+d.dn + 1]];
  salvarFesta(); renderFesta();
};
$('#fLimpar').onclick = () => { FESTA.fila = FESTA.rodando ? FESTA.fila.slice(0, 1) : []; salvarFesta(); renderFesta(); };
$('#fZerar').onclick = () => { if (confirm('Zerar o placar da festa?')) { FESTA.placar = []; salvarFesta(); renderFesta(); } };
$('#fPlAdd').onclick = () => {
  const p = PLAYLISTS.find(x => x.nome === $('#fPl').value); if (!p) return;
  for (const slug of p.musicas) FESTA.fila.push({ slug, cantor: proximoCantor() });
  salvarFesta(); renderFesta(); toast(`${p.musicas.length} músicas da playlist na fila.`);
};
$('#fPlSave').onclick = async () => {
  const nome = $('#fPlNome').value.trim(); if (!nome) return toast('Dê um nome à playlist.');
  const musicas = [...new Set(FESTA.fila.map(x => x.slug))]; if (!musicas.length) return toast('A fila está vazia.');
  try { PLAYLISTS = await api('/api/playlists', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nome, musicas }) }); $('#fPlNome').value = ''; renderFesta(); toast(`Playlist "${nome}" salva.`); }
  catch (e) { toast(e.message); }
};
$('#fPlDel').onclick = async () => {
  const nome = $('#fPl').value; if (!nome || !confirm(`Excluir a playlist "${nome}"?`)) return;
  PLAYLISTS = await api('/api/playlists/' + encodeURIComponent(nome), { method: 'DELETE' }); renderFesta();
};
$('#fGuide').oninput = e => FP.guide.volume = +e.target.value;

async function festaProxima() {
  if (!FESTA.rodando) return;
  if (!FESTA.fila.length) {
    FESTA.rodando = false; renderFesta();
    const rk = ranking(); palcoMsg({ tipo: 'fim', ranking: rk });
    $('#fCantando').innerHTML = rk.length ? `🎉 Fim da festa! Vencedor: <b>${esc(rk[0].cantor)}</b> (média ${rk[0].media})` : '🎉 Fila concluída!';
    return;
  }
  const item = FESTA.fila[0], m = SONGS.find(s => s.slug === item.slug);
  FP.cantor = item.cantor; renderFesta();
  try { await FP.load(item.slug); } catch (e) { toast(e.message); FESTA.fila.shift(); salvarFesta(); return festaProxima(); }
  $('#fCantando').innerHTML = `🎤 Agora: <b>${esc(item.cantor)}</b>` + (FESTA.fila[1] ? ` · Próximo: ${esc(FESTA.fila[1].cantor)}` : '');
  palcoMsg({ tipo: 'anuncio', cantor: item.cantor, titulo: m?.titulo, artista: m?.artista, proximo: FESTA.fila[1]?.cantor });
  await contagem(5, 'f', `<b>${esc(item.cantor)}</b> vai cantar <b>${esc(m?.titulo || '')}</b>`);
  if (!FESTA.rodando) return;
  FP.guide.volume = +$('#fGuide').value;
  await FP.play({ from: 0, record: true });
}
FP.onDone = async info => {
  if (FESTA.parando) { FESTA.parando = false; renderFesta(); return; }
  const item = FESTA.fila.shift(), pulou = FESTA.pulando; FESTA.pulando = false; salvarFesta(); renderFesta();
  if (item && info && !pulou && info.blob.size > 16000 * 2 * 15) {
    const m = SONGS.find(s => s.slug === item.slug), box = $('#fRes');
    box.innerHTML = `<span class="spin"></span>Calculando a nota de <b>${esc(item.cantor)}</b>…`; box.classList.remove('hidden');
    try {
      const r = await enviar(FP, info, 'festa');
      FESTA.placar.push({ cantor: item.cantor, slug: item.slug, titulo: m?.titulo || item.slug, nota: r.nota, data: new Date().toISOString() });
      salvarFesta(); renderFesta();
      const pos = ranking().findIndex(x => x.cantor === item.cantor) + 1;
      box.innerHTML = `<div class="who">${esc(item.cantor)}</div><div class="ring" style="--v:${r.nota}"><span>${r.nota}</span></div>
        <div class="msg">${ROTULO_LIVE(r.nota)[0]} · ${pos ? `${MEDALHA[pos - 1] || pos + 'º'} no placar` : ''}</div>`;
      palcoMsg({ tipo: 'nota', cantor: item.cantor, nota: r.nota, titulo: m?.titulo, posicao: pos });
    } catch (e) { box.textContent = 'Não foi possível avaliar: ' + e.message; }
    await new Promise(res => setTimeout(res, 7000));
    box.classList.add('hidden');
  }
  if (FESTA.rodando) festaProxima();
};
$('#fGo').onclick = async () => {
  if (!FESTA.fila.length) return toast('Adicione músicas à fila.');
  try { await Mic.init(); } catch (e) { toast('🎙 Microfone indisponível: ' + erroMic(e) + ' — abra a aba Áudio para testar.', 9000); }
  FESTA.rodando = true; renderFesta(); festaProxima();
};
$('#fSkip').onclick = () => {
  if (!FESTA.rodando) return;
  if (FP.playing) { FESTA.pulando = true; FP.stop(false); }
  else if (CONTANDO) toast('Aguarde a contagem terminar para pular.');
};
$('#fStop').onclick = () => {
  if (FP.playing) { FESTA.parando = true; FESTA.rodando = false; FP.stop(false); }
  FESTA.rodando = false; renderFesta(); $('#fCantando').textContent = 'Festa pausada. A música atual continua no topo da fila.';
};
carregarPlaylists();


/* =================== DIAGNÓSTICO DE SINCRONIA =================== */
let DIAG = null;
const GRAV = { alta: '🔴', media: '🟠', baixa: '🟡', ok: '🟢' };
const fmtT = t => { t = Math.max(0, +t || 0); return `${String(Math.floor(t / 60)).padStart(2, '0')}:${(t % 60).toFixed(1).padStart(4, '0')}`; };
function baixar(url) { const a = document.createElement('a'); a.href = url; a.download = ''; document.body.appendChild(a); a.click(); a.remove(); }
async function abrirDiagnostico(slug) {
  const card = $('#pDiag'); card.classList.remove('hidden'); $('#dGeral').innerHTML = ''; $('#dMus').classList.remove('hidden');
  $('#dResumo').innerHTML = '<span class="spin"></span>Analisando a sincronia…'; $('#dProbs').innerHTML = ''; $('#dLinhas').innerHTML = '';
  card.scrollIntoView({ behavior: 'smooth' });
  try { DIAG = await api('/api/diagnostico/' + slug); } catch (e) { $('#dResumo').textContent = '⚠ ' + e.message; return; }
  const r = DIAG, m = r.metricas;
  $('#dTit').textContent = `🩺 ${r.artista} — ${r.titulo}`;
  $('#dNota').style.setProperty('--v', r.nota_sincronia); $('#dNota').querySelector('span').textContent = r.nota_sincronia;
  $('#dResumo').innerHTML = `Nota de sincronia <b>${r.nota_sincronia}/100</b> · legenda: <b>${r.fonte_legenda === 'whisper' ? 'transcrição (Whisper)' : 'letra oficial alinhada'}</b>` +
    ` · ${m.palavras_com_voz_pct}% das palavras caem sobre voz · ${m.voz_coberta_pela_letra_pct}% da voz tem letra · deslocamento ${m.deslocamento_global_ms} ms · deriva ${m.deriva_ms_por_min} ms/min`;
  $('#dProbs').innerHTML = r.problemas.map(p => `<div class="prob ${p.gravidade}"><b>${GRAV[p.gravidade] || ''} ${esc(p.texto)}</b>${p.acao ? `<span>${esc(p.acao)}</span>` : ''}
    ${p.tipo === 'deslocamento' ? `<button class="btn mini primary" data-corr="${p.ms}">Aplicar correção de ${p.ms > 0 ? '+' : ''}${p.ms} ms</button>` : ''}</div>`).join('');
  $('#dAudio').src = (await api('/api/musicas/' + slug)).urls.vocal;
  $('#dTec').textContent = JSON.stringify({ pipeline: r.pipeline, alinhamento: r.alinhamento, sessoes: r.sessoes, metricas: m }, null, 1);
  desenharDiag(); tabelaDiag();
}
function tabelaDiag() {
  const so = $('#dSoProb').checked, ls = DIAG.linhas.filter(l => !so || l.status !== 'ok');
  const ic = { ok: '🟢', suspeita: '🟠', ruim: '🔴' };
  $('#dLinhas').innerHTML = `<tr><th></th><th>Tempo</th><th>Linha</th><th>Voz %</th><th>Início vs voz</th><th>Confiança</th><th>Palavras sem voz</th></tr>` +
    (ls.map(l => `<tr class="cl" data-t="${l.s}"><td>${ic[l.status]}</td><td>${fmtT(l.s)}</td><td>${esc(l.texto)}</td><td class="v" style="background:${corV(l.voz_pct)}">${l.voz_pct}</td>
      <td>${l.inicio_ms == null ? '—' : (l.inicio_ms > 0 ? `+${l.inicio_ms} ms (atrasada)` : l.inicio_ms < 0 ? `${l.inicio_ms} ms (adiantada)` : '0')}</td>
      <td>${l.confianca ?? '—'}</td><td>${esc((l.palavras_sem_voz || []).join(', '))}</td></tr>`).join('') || '<tr><td colspan="7" class="hint">Nenhuma linha problemática. 🎉</td></tr>');
}
function desenharDiag() {
  const c = $('#dCanvas'), r = DIAG, tl = r.linha_do_tempo, dpr = devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
  c.width = W * dpr; c.height = H * dpr; const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  const dur = tl.voz.length / tl.fps, x = t => 4 + t / dur * (W - 8);
  const faixa = (str, y, h, cor) => { g.fillStyle = cor; for (let i = 0; i < str.length; i++) if (str[i] === '1') g.fillRect(x(i / tl.fps), y, Math.max(1, (W - 8) / str.length), h); };
  faixa(tl.voz, 18, 34, 'rgba(122,92,255,.75)'); faixa(tl.letra, 58, 34, 'rgba(255,225,77,.75)');
  g.fillStyle = 'rgba(255,79,100,.22)'; for (const z of r.voz_sem_letra) g.fillRect(x(z.s), 14, x(z.e) - x(z.s), 82);
  g.font = '11px Outfit, system-ui, sans-serif'; g.fillStyle = '#9a93b5'; g.fillText('voz', 6, 12); g.fillText('letra', 6, 112);
  const yL = ms => H - 20 - (Math.max(-1500, Math.min(1500, ms)) + 1500) / 3000 * (H - 130);
  g.strokeStyle = 'rgba(255,255,255,.12)'; g.beginPath(); g.moveTo(0, yL(0)); g.lineTo(W, yL(0)); g.stroke();
  g.fillText('+1,5 s', W - 40, yL(1500) + 10); g.fillText('−1,5 s', W - 40, yL(-1500) - 2);
  if (r.deriva.length) { g.strokeStyle = '#3dffa8'; g.lineWidth = 2; g.beginPath(); r.deriva.forEach((d, i) => i ? g.lineTo(x(d.t), yL(d.lag_ms)) : g.moveTo(x(d.t), yL(d.lag_ms))); g.stroke(); }
  g.fillStyle = '#ff4f64'; for (const mk of r.marcas) { g.beginPath(); g.moveTo(x(mk.tl ?? mk.t), 100); g.lineTo(x(mk.tl ?? mk.t) - 5, 110); g.lineTo(x(mk.tl ?? mk.t) + 5, 110); g.fill(); }
  for (const l of r.linhas) if (l.status !== 'ok') { g.fillStyle = l.status === 'ruim' ? '#ff4f64' : '#ffb347'; g.fillRect(x(l.s), 94, Math.max(2, x(l.e) - x(l.s)), 3); }
  for (let t = 0; t < dur; t += 30) { g.fillStyle = '#9a93b5'; g.fillText(fmtT(t).slice(0, 5), x(t), H - 4); }
}
$('#dCanvas').onclick = e => { if (!DIAG) return; const r = e.target.getBoundingClientRect(), dur = DIAG.linha_do_tempo.voz.length / DIAG.linha_do_tempo.fps; const a = $('#dAudio'); a.currentTime = Math.max(0, (e.clientX - r.left - 4) / (r.width - 8) * dur - 1); a.play(); };
$('#dLinhas').onclick = e => { const tr = e.target.closest('[data-t]'); if (!tr) return; const a = $('#dAudio'); a.currentTime = Math.max(0, +tr.dataset.t - 1); a.play(); };
$('#dSoProb').onchange = () => DIAG && tabelaDiag();
$('#dProbs').onclick = async e => {
  const ms = e.target.dataset.corr; if (ms == null || !DIAG) return;
  if (!confirm(`Mover toda a letra ${ms > 0 ? '+' : ''}${ms} ms? (pode desfazer aplicando o valor oposto)`)) return;
  try { await api(`/api/musicas/${DIAG.slug}/deslocar`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ms: +ms }) });
    toast('Correção aplicada.'); for (const P of [KP, TP, AP, FP]) if (P.song?.slug === DIAG.slug) P.load(DIAG.slug); abrirDiagnostico(DIAG.slug); }
  catch (err) { toast(err.message); }
};
$('#dRe').onclick = () => DIAG ? abrirDiagnostico(DIAG.slug) : diagGeral();
$('#dZip').onclick = () => { toast('Gerando pacote (relatórios, legenda, eventos e log — sem áudio)…', 5000); baixar(DIAG && !$('#dMus').classList.contains('hidden') ? `/api/diagnostico/${DIAG.slug}/pacote` : '/api/diagnostico/pacote'); };
$('#dFechar').onclick = () => $('#pDiag').classList.add('hidden');
async function diagGeral() {
  DIAG = null; const card = $('#pDiag'); card.classList.remove('hidden'); $('#dMus').classList.add('hidden'); $('#dTit').textContent = '🩺 Diagnóstico de sincronia — todas as músicas';
  card.scrollIntoView({ behavior: 'smooth' });
  const l = await api('/api/diagnostico');
  $('#dGeral').innerHTML = `<p class="hint">Clique numa música para analisar. "—" = ainda não analisada. O pacote geral reúne todas as músicas e o log da ferramenta.</p>
    <div class="tabwrap"><table class="cmp"><tr><th>Artista</th><th>Música</th><th>Nota</th><th>Fonte</th><th>Deslocamento</th><th>Linhas ruins</th><th>Marcações</th><th>Analisada em</th></tr>
    ${l.map(m => `<tr class="cl" data-dg="${m.slug}"><td>${esc(m.artista)}</td><td><b>${esc(m.titulo)}</b></td><td class="v" style="background:${corV(m.nota)}">${m.nota ?? '—'}</td>
      <td>${m.fonte === 'whisper' ? 'Whisper' : m.fonte ? 'letra oficial' : '—'}</td><td>${m.deslocamento_ms ?? '—'}${m.deslocamento_ms != null ? ' ms' : ''}</td><td>${m.ruins ?? '—'}</td><td>${m.marcas || 0}</td><td>${m.gerado ? dataBR(m.gerado) : '—'}</td></tr>`).join('')}</table></div>`;
}
$('#pDiagGeral').onclick = diagGeral;
$('#dGeral').onclick = e => { const tr = e.target.closest('[data-dg]'); if (tr) abrirDiagnostico(tr.dataset.dg); };


/* =================== STATUS E CONFIGURAÇÕES (GPU × CPU) =================== */
async function atualizarStatus() {
  try {
    const s = await api('/api/status'), h = s.hardware || {};
    const proc = s.modo === 'gpu' ? `⚡ ${h.gpu}${h.vram_total_gb ? ` · VRAM livre ${h.vram_livre_gb}/${h.vram_total_gb} GB` : ''}`
      : `🧠 modo CPU/RAM${h.cpu_nucleos ? ` · ${h.cpu_nucleos} núcleos` : ''}`;
    const ram = h.ram_total_gb ? ` · RAM livre ${h.ram_livre_gb}/${h.ram_total_gb} GB` : '';
    const llm = s.ollama ? (s.modelo_ok ? '🎓 ' + s.modelo_llm : '⚠ baixe ' + s.modelo_llm) : '⚠ Ollama offline (professor em modo básico)';
    $('#status').textContent = `${proc}${ram} · ${llm}`;
  } catch { $('#status').textContent = 'servidor indisponível'; }
}
async function abrirConfig() {
  const r = await api('/api/configuracao'), c = r.config, h = r.hardware;
  document.querySelectorAll('[name=cfgDev]').forEach(i => { i.checked = i.value === c.dispositivo; i.closest('.nivel').classList.toggle('on', i.checked); });
  $('#cfgLlm').value = c.ollama_modelo; $('#cfgWhisper').value = c.whisper_cpu; $('#cfgThreads').value = c.threads_cpu || ''; $('#cfgLiberar').checked = !!c.liberar_llm_antes_de_preparar;
  $('#cfgHw').innerHTML = [
    ['Processando em', r.ativo.usando_gpu ? 'GPU (VRAM)' : 'CPU (RAM)', h.gpu_oculta ? 'GPU desativada pelo modo CPU' : ''],
    ['Placa de vídeo', h.gpu || (h.gpu_oculta ? '(oculta)' : 'nenhuma NVIDIA'), h.vram_total_gb ? `${h.vram_livre_gb} de ${h.vram_total_gb} GB livres` : ''],
    ['Memória RAM', h.ram_total_gb ? `${h.ram_total_gb} GB` : '—', h.ram_livre_gb ? `${h.ram_livre_gb} GB livres · app usa ${h.ram_app_gb} GB` : ''],
    ['CPU', `${h.cpu_nucleos || '?'} núcleos`, ''],
  ].map(([a, b, c2]) => `<div><small>${a}</small><b>${esc(b)}</b><small>${esc(c2)}</small></div>`).join('');
  $('#cfgAviso').textContent = !h.gpu && !h.gpu_oculta ? 'Nenhuma GPU NVIDIA detectada: o modo Automático já está usando CPU e RAM.' : '';
  $('#cfgModal').classList.remove('hidden');
}
$('#cfgAbrir').onclick = () => abrirConfig().catch(e => toast(e.message));
document.querySelectorAll('[data-cfgclose]').forEach(b => b.onclick = () => $('#cfgModal').classList.add('hidden'));
document.querySelectorAll('[name=cfgDev]').forEach(i => i.onchange = () => document.querySelectorAll('[name=cfgDev]').forEach(j => j.closest('.nivel').classList.toggle('on', j.checked)));
$('#cfgSalvar').onclick = async () => {
  const body = { dispositivo: document.querySelector('[name=cfgDev]:checked')?.value || 'auto', ollama_modelo: $('#cfgLlm').value,
    whisper_cpu: $('#cfgWhisper').value, threads_cpu: +$('#cfgThreads').value || 0, liberar_llm_antes_de_preparar: $('#cfgLiberar').checked };
  try {
    const r = await api('/api/configuracao', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    $('#cfgModal').classList.add('hidden'); atualizarStatus();
    toast(r.reiniciar ? '✔ Salvo. Feche e abra o Palmiere_Karaoke de novo para aplicar a troca GPU/CPU.' : '✔ Configurações salvas.', 7000);
    if (!r.reiniciar) setTimeout(() => toast('Se o modelo do professor ainda não existia, ele está sendo baixado em segundo plano (veja a barra de status).', 6000), 3500);
  } catch (e) { toast(e.message); }
};
