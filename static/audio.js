/* Palmiere_Karaoke — aba Áudio: teste e configuração de microfone e saída.
   Usa o objeto Mic (app.js). A configuração fica em MICCFG (localStorage "pk_audio"). */
(() => {
  const A = window.AUDIO = { ativo: false };
  const el = id => document.getElementById(id);
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const NOTAS = ['Dó', 'Dó#', 'Ré', 'Ré#', 'Mi', 'Fá', 'Fá#', 'Sol', 'Sol#', 'Lá', 'Lá#', 'Si'];
  const nomeNota = m => NOTAS[((Math.round(m) % 12) + 12) % 12] + (Math.floor(Math.round(m) / 12) - 1);
  const BT = /bluetooth|hands-?free|airpods|buds/i, VIRT = /stereo mix|mixagem|virtual|cable|voicemeeter|loopback/i;
  const db = v => 20 * Math.log10(v + 1e-9);
  const pct = (arr, p) => { if (!arr.length) return -120; const s = [...arr].sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor(p * s.length))]; };
  const limiarDe = v => 0.03 * Math.pow(0.002 / 0.03, v / 100);          // 0 = pouco sensível … 100 = muito sensível
  const posDe = l => Math.max(0, Math.min(100, Math.round(Math.log(l / 0.03) / Math.log(0.002 / 0.03) * 100)));
  let ocupado = false, raf = 0, hist = [], pico = -90, picoT = 0;

  /* ---------------- dispositivos ---------------- */
  async function listar() {
    let ds = []; try { ds = await navigator.mediaDevices.enumerateDevices(); } catch { }
    const ins = ds.filter(d => d.kind === 'audioinput' && d.deviceId !== 'default' && d.deviceId !== 'communications');
    const outs = ds.filter(d => d.kind === 'audiooutput' && d.deviceId !== 'default' && d.deviceId !== 'communications');
    const padIn = ds.find(d => d.kind === 'audioinput' && d.deviceId === 'default'), padOut = ds.find(d => d.kind === 'audiooutput' && d.deviceId === 'default');
    const semNome = ins.length > 0 && ins.every(d => !d.label);
    const opt = (v, t, sel) => `<option value="${esc(v)}"${sel ? ' selected' : ''}>${esc(t)}</option>`;
    el('auEntrada').innerHTML = opt('', 'Padrão do sistema' + (padIn?.label ? ' — ' + padIn.label : ''), !MICCFG.entrada) +
      ins.map((d, i) => opt(d.deviceId, (d.label || 'Microfone ' + (i + 1)) + (BT.test(d.label) ? '  ⚠ Bluetooth' : VIRT.test(d.label) ? '  ⚠ virtual' : ''), d.deviceId === MICCFG.entrada)).join('');
    const sink = !!HTMLMediaElement.prototype.setSinkId;
    el('auSaida').innerHTML = opt('', 'Padrão do sistema' + (padOut?.label ? ' — ' + padOut.label : ''), !MICCFG.saida) +
      outs.map((d, i) => opt(d.deviceId, d.label || 'Saída ' + (i + 1), d.deviceId === MICCFG.saida)).join('');
    el('auSaida').disabled = !sink;
    el('auSaidaMsg').textContent = sink ? '' : 'Este navegador não deixa escolher a saída por aqui: use a saída padrão do Windows (ícone de som, ao lado do relógio).';
    if (semNome) el('auEntrada').title = 'Os nomes dos microfones aparecem depois que você clicar em "Ativar e ver o nível" e permitir o acesso.';
    A.entradas = ins; return { ins, outs, semNome };
  }
  function info() {
    const c = Mic.ctx, lat = c ? Math.round(((c.outputLatency || 0) + (c.baseLatency || 0)) * 1000) : null;
    const caixas = [['Microfone em uso', Mic.vivo() ? (Mic.rotulo || 'padrão') : 'desligado'], ['Taxa de amostragem', c ? c.sampleRate + ' Hz' : '—'],
      ['Captura', Mic.modo || '—'], ['Latência de saída (navegador)', lat != null ? lat + ' ms' : '—'],
      ['Endereço seguro', window.isSecureContext ? 'sim' : 'NÃO — use 127.0.0.1'], ['Navegador', (navigator.userAgent.match(/(Edg|Chrome|Firefox)\/[\d]+/) || ['—'])[0]]];
    el('auInfo').innerHTML = caixas.map(([a, b]) => `<div><small>${esc(a)}</small><b style="font-size:14px">${esc(b)}</b></div>`).join('');
  }
  A.aoPerder = () => { toast('🎙 O microfone foi desconectado ou bloqueado. Reative na aba Áudio.', 6000); estadoLigar(); };
  if (navigator.mediaDevices) navigator.mediaDevices.addEventListener?.('devicechange', () => { if (el('tab-audio').classList.contains('active')) listar(); });

  /* ---------------- medidor ao vivo ---------------- */
  function estadoLigar() { el('auLigar').textContent = A.ativo ? 'Desligar o medidor' : 'Ativar e ver o nível'; if (!A.ativo) { el('auVuBar').style.width = '0'; el('auEstado').textContent = Mic.vivo() ? 'medidor parado' : 'microfone desligado'; el('auEstado').className = 'est'; } }
  function marcadores() {
    const z = el('auVu').querySelectorAll('.z'), l = db(MICCFG.limiar);
    z[0].style.left = Math.max(0, Math.min(100, (l + 60) / 60 * 100)) + '%'; z[0].title = 'Abaixo desta linha a voz não é considerada (sensibilidade)';
    z[1].style.left = ((-9 + 60) / 60 * 100) + '%'; z[1].title = 'Pico ideal da sua voz: perto desta linha';
    el('auSensV').textContent = 'limiar ' + Math.round(l) + ' dB';
  }
  function loop() {
    if (!A.ativo) return; raf = requestAnimationFrame(loop);
    const m = Mic.medir(); if (!m) { A.ativo = false; estadoLigar(); return; }
    const agora = performance.now();
    if (m.dbPico >= pico) { pico = m.dbPico; picoT = agora; } else if (agora - picoT > 900) pico = Math.max(m.dbPico, pico - 0.6);
    el('auVuBar').style.width = Math.max(0, Math.min(100, (m.db + 60) / 60 * 100)) + '%';
    el('auVuPico').style.left = Math.max(0, Math.min(100, (pico + 60) / 60 * 100)) + '%';
    el('auDb').textContent = (m.db < -90 ? '−∞' : m.db.toFixed(0)) + ' dB (pico ' + (m.dbPico < -90 ? '−∞' : m.dbPico.toFixed(0)) + ')';
    hist.push([agora, m.dbPico]); while (hist.length && agora - hist[0][0] > 2500) hist.shift();
    const rec = Math.max(...hist.map(h => h[1])), e = el('auEstado'); let t, c;
    if (rec < -75) [t, c] = ['🔇 Silêncio total: o microfone abriu, mas não chega som', 'erro'];
    else if (rec < -45) [t, c] = ['🔉 Sinal fraco: fale perto ou aumente o ganho', 'aviso'];
    else if (rec > -1) [t, c] = ['📛 Estourando: reduza o ganho', 'erro'];
    else if (rec < -20) [t, c] = ['🔉 Baixo mas utilizável: aumente um pouco o ganho', 'aviso'];
    else [t, c] = ['✔ Nível bom', 'ok'];
    e.textContent = t; e.className = 'est ' + c;
    if (A.frame++ % 2 === 0) {
      const f = Mic.pitch();
      if (f) { const mi = 69 + 12 * Math.log2(f / 440), ct = (mi - Math.round(mi)) * 100; el('auNota').textContent = nomeNota(mi); el('auAg').style.left = (50 + Math.max(-50, Math.min(50, ct))) + '%';
        el('auAg').className = Math.abs(ct) < 15 ? 'ok' : ''; el('auCents').textContent = (ct >= 0 ? '+' : '') + ct.toFixed(0) + ' cents' + (Math.abs(ct) < 15 ? ' — afinado' : ct > 0 ? ' — alto, relaxe' : ' — baixo, suba um pouco'); }
      else if (rec > -45 && m.db < -50) { el('auNota').textContent = '—'; el('auCents').textContent = 'cante uma nota longa: “aaaah”'; }
    }
  }
  A.frame = 0;
  async function ligar() {
    if (A.ativo) { A.ativo = false; cancelAnimationFrame(raf); estadoLigar(); return; }
    try { await Mic.init(); } catch (e) { const t = el('auEstado'); t.textContent = '✖ ' + erroMic(e); t.className = 'est erro'; return; }
    if (Mic.aviso) toast(Mic.aviso, 5000);
    await listar(); info(); marcadores(); hist = []; pico = -90; A.ativo = true; estadoLigar(); loop();
  }
  async function trocarEntrada(id) {
    MICCFG.entrada = id; salvarMicCfg();
    if (Mic.vivo()) { try { await Mic.reabrir(); } catch (e) { toast('🎙 ' + erroMic(e), 8000); } }
    await listar(); info();
  }
  async function reabrirSePreciso() { if (Mic.vivo()) { try { await Mic.reabrir(); } catch (e) { toast('🎙 ' + erroMic(e), 8000); } info(); } }

  /* ---------------- amostragem ---------------- */
  async function amostrar(ms, cb) {
    const t0 = performance.now(); let n = 0;
    while (performance.now() - t0 < ms) { const m = Mic.medir(); if (m) cb(m, Mic.pitch()); n++; await sleep(25); }
    return n;
  }
  function fase(txt, p) { const f = el('auFase'); if (txt == null) { f.classList.add('hidden'); return; } f.classList.remove('hidden'); f.innerHTML = `<b>${txt}</b><div class="bar"><i style="width:${Math.round((p || 0) * 100)}%;transition:none"></i></div>`; }
  async function fasear(txt, ms, cb) { const t0 = performance.now(); const id = setInterval(() => fase(txt + ' ' + Math.max(0, Math.ceil((ms - (performance.now() - t0)) / 1000)) + ' s', (performance.now() - t0) / ms), 100); try { return await amostrar(ms, cb); } finally { clearInterval(id); } }

  /* ---------------- calibração automática ---------------- */
  async function medirVoz(ruidoMs, vozMs, gravar) {
    const rms = [], pk = [], vz = []; let pitches = 0, frames = 0; const notas = [];
    fase('🤫 Fique em silêncio…', 0); await fasear('🤫 Fique em silêncio…', ruidoMs, m => rms.push(m.rms));
    await sleep(200); if (gravar) Mic.start();
    await fasear('🎤 Cante “aaaah” (nota longa) agora…', vozMs, (m, f) => { frames++; pk.push(m.dbPico); vz.push(m.rms); if (f) { pitches++; notas.push(69 + 12 * Math.log2(f / 440)); } });
    const blob = gravar ? Mic.stop() : null; fase(null);
    const ruido = rms.length ? [...rms].sort((a, b) => a - b)[Math.floor(rms.length / 2)] : 0;
    return { ruido, ruidoDb: db(ruido), picoVoz: pct(pk, 0.9), picoMax: pk.length ? Math.max(...pk) : -120, rmsVoz: pct(vz.map(db), 0.9), pitchPct: frames ? pitches / frames * 100 : 0, notas, frames, blob };
  }
  function sugestao(r) {
    const delta = -9 - r.picoVoz, ganho = Math.max(-12, Math.min(30, Math.round(MICCFG.ganho_db + delta)));
    const real = ganho - MICCFG.ganho_db, ruidoNovo = r.ruido * Math.pow(10, real / 20), vozNova = Math.pow(10, (r.rmsVoz + real) / 20);
    const confuso = r.ruidoDb > r.rmsVoz - 10;      // sala barulhenta ou você já cantava no silêncio: não dá para separar voz de ruído
    const limiar = confuso ? MICCFG.limiar : Math.max(0.003, Math.min(0.03, ruidoNovo * 2.5, vozNova * 0.3));
    return { ganho, limiar, delta: real, confuso };
  }
  function aplicarAjuste(s) {
    Mic.setGanho(s.ganho); MICCFG.limiar = s.limiar; salvarMicCfg(); sincronizarControles();
  }
  async function calibrar() {
    if (ocupado) return; ocupado = true; el('auCalMsg').textContent = '';
    try {
      await Mic.init(); if (!A.ativo) await ligar();
      const r = await medirVoz(1500, 4000);
      if (r.picoMax < -60) { el('auCalMsg').innerHTML = '✖ Não ouvi nada. Veja a aba "Qual microfone me escuta?" abaixo ou confira se o microfone não está mudo.'; return; }
      const s = sugestao(r); aplicarAjuste(s);
      el('auCalMsg').innerHTML = `✔ Ruído da sala ${r.ruidoDb.toFixed(0)} dB · pico da sua voz ${r.picoVoz.toFixed(0)} dB. Ganho ajustado para <b>${s.ganho > 0 ? '+' : ''}${s.ganho} dB</b> e sensibilidade para <b>${Math.round(db(s.limiar))} dB</b>.` +
        (s.confuso ? ' <br>⚠ O ruído da sala ficou muito perto da sua voz (ou você cantou durante o silêncio): a sensibilidade foi mantida. Repita em silêncio.' : '') +
        (r.pitchPct < 30 ? ' <br>⚠ Poucos trechos com nota definida: cante uma vogal longa e firme.' : '');
    } catch (e) { el('auCalMsg').textContent = '✖ ' + erroMic(e); } finally { ocupado = false; fase(null); }
  }

  /* ---------------- qual microfone me escuta? ---------------- */
  async function varrer() {
    if (ocupado) return; ocupado = true; const box = el('auVarrerRes'); box.innerHTML = '';
    const abertos = []; let ctx = null;
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw Object.assign(new Error(), { name: 'NoAPI' });
      try { (await navigator.mediaDevices.getUserMedia({ audio: true })).getTracks().forEach(t => t.stop()); } catch (e) { throw e; }   // libera os nomes
      const { ins } = await listar(); if (!ins.length) throw Object.assign(new Error(), { name: 'NotFoundError' });
      ctx = new (window.AudioContext || window.webkitAudioContext)(); if (ctx.state === 'suspended') await ctx.resume();
      for (const d of ins) {
        const o = { d, pico: -120, erro: '' };
        try {
          o.stream = await navigator.mediaDevices.getUserMedia({ audio: { deviceId: { exact: d.deviceId }, echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
          const an = ctx.createAnalyser(); an.fftSize = 2048; ctx.createMediaStreamSource(o.stream).connect(an); o.an = an; o.buf = new Float32Array(2048);
        } catch (e) { o.erro = erroMic(e); }
        abertos.push(o);
      }
      const t0 = performance.now(), ms = 5000;
      const id = setInterval(() => fase('🗣 Fale ou cante em voz alta, perto do microfone…  ' + Math.max(0, Math.ceil((ms - (performance.now() - t0)) / 1000)) + ' s', (performance.now() - t0) / ms), 100);
      while (performance.now() - t0 < ms) { for (const o of abertos) if (o.an) { o.an.getFloatTimeDomainData(o.buf); let p = 0; for (const v of o.buf) { const a = Math.abs(v); if (a > p) p = a; } o.pico = Math.max(o.pico, db(p)); } await sleep(30); }
      clearInterval(id); fase(null);
      const melhor = abertos.filter(o => !o.erro).sort((a, b) => b.pico - a.pico)[0];
      const ouviu = melhor && melhor.pico > -55;
      box.innerHTML = '<h3>Resultado da varredura</h3><table class="cmp"><tr><th>Microfone</th><th>Nível</th><th></th></tr>' + abertos.map((o, i) => {
        const w = Math.max(0, Math.min(100, (o.pico + 70) / 70 * 100)), top = ouviu && o === melhor;
        return `<tr><td>${esc(o.d.label || 'Microfone ' + (i + 1))}${top ? ' ⭐' : ''}</td><td>${o.erro ? '<small>' + esc(o.erro) + '</small>' : `<div class="mini-vu"><i style="width:${w}%"></i></div> <small>${o.pico.toFixed(0)} dB</small>`}</td>
          <td>${o.erro ? '' : `<button class="btn mini" data-usar="${esc(o.d.deviceId)}">Usar este</button>`}</td></tr>`;
      }).join('') + '</table>' + (ouviu ? `<p class="hint">⭐ <b>${esc(melhor.d.label || 'Microfone')}</b> foi o que mais ouviu você. Clique em “Usar este” para escolhê-lo.</p>`
        : '<p class="hint">✖ Nenhum microfone ouviu você. Confira: (1) botão de mudo no fone/teclado; (2) Windows → Configurações → Sistema → Som → Entrada → volume e “Testar o microfone”; (3) Windows → Privacidade e segurança → Microfone → permitir o acesso para apps; (4) tente outro conector/USB.</p>');
      box.querySelectorAll('[data-usar]').forEach(b => b.onclick = async () => { await trocarEntrada(b.dataset.usar); toast('🎙 Microfone escolhido. Rode “Testar tudo” para confirmar.'); });
    } catch (e) { box.innerHTML = `<p class="hint">✖ ${esc(erroMic(e))}</p>`; }
    finally { abertos.forEach(o => o.stream?.getTracks().forEach(t => t.stop())); try { ctx?.close(); } catch { } fase(null); ocupado = false; }
  }

  /* ---------------- saída ---------------- */
  function wavEstereo(L, R, sr) {
    const n = L.length, buf = new ArrayBuffer(44 + n * 4), dv = new DataView(buf), w = (p, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(p + i, s.charCodeAt(i)); };
    w(0, 'RIFF'); dv.setUint32(4, 36 + n * 4, true); w(8, 'WAVE'); w(12, 'fmt '); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 2, true);
    dv.setUint32(24, sr, true); dv.setUint32(28, sr * 4, true); dv.setUint16(32, 4, true); dv.setUint16(34, 16, true); w(36, 'data'); dv.setUint32(40, n * 4, true);
    const cl = x => Math.max(-1, Math.min(1, x)) * 32767;
    for (let i = 0; i < n; i++) { dv.setInt16(44 + i * 4, cl(L[i]), true); dv.setInt16(46 + i * 4, cl(R[i]), true); }
    return new Blob([buf], { type: 'audio/wav' });
  }
  async function tomTeste() {
    const sr = 44100, n = Math.floor(sr * 1.4), L = new Float32Array(n), R = new Float32Array(n);
    const tom = (arr, ini, dur, f) => { for (let i = 0; i < dur * sr; i++) { const x = i / (dur * sr), env = Math.min(1, x * 12, (1 - x) * 12); arr[Math.floor(ini * sr) + i] = 0.3 * env * Math.sin(2 * Math.PI * f * i / sr); } };
    tom(L, 0.05, 0.5, 440); tom(R, 0.75, 0.5, 660);
    const a = new Audio(URL.createObjectURL(wavEstereo(L, R, sr)));
    try { await a.play(); el('auSaidaMsg').textContent = 'Você deve ouvir um tom grave no lado esquerdo e depois um agudo no direito. Se não ouviu, escolha outra saída ou confira o volume do Windows.'; }
    catch (e) { el('auSaidaMsg').textContent = '✖ Não consegui tocar o som: ' + (e.message || e.name); }
  }
  async function medirLatencia() {
    if (ocupado) return; ocupado = true; const msg = el('auSaidaMsg'); msg.textContent = 'Medindo… (use alto-falante com volume médio, em silêncio)';
    try {
      await Mic.init(); const ctx = Mic.ctx; if (MICCFG.saida && ctx.setSinkId) { try { await ctx.setSinkId(MICCFG.saida); } catch { } }
      const base = []; await amostrar(600, m => base.push(m.rms)); const lim = Math.max(Math.max(...base) * 6, 0.01);
      const b = ctx.createBuffer(1, Math.floor(ctx.sampleRate * 0.05), ctx.sampleRate), d = b.getChannelData(0);
      for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * 0.9 * (1 - i / d.length);
      const res = [];
      for (let k = 0; k < 4; k++) {
        const s = ctx.createBufferSource(); s.buffer = b; s.connect(ctx.destination); const t0 = performance.now(); s.start(ctx.currentTime + 0.25);
        while (performance.now() - t0 < 1600) { await sleep(3); const m = Mic.medir(); if (performance.now() - t0 > 140 && m.rms > lim) { res.push(performance.now() - t0 - 250); break; } }
        await sleep(450);
      }
      if (res.length < 2) { msg.innerHTML = '✖ Não escutei o estalo. Com fone de ouvido isso é normal. Teste com alto-falantes em volume médio ou aproxime o microfone.'; return; }
      res.sort((a, b) => a - b); const med = Math.max(0, Math.round(res[Math.floor(res.length / 2)]));
      msg.innerHTML = `Latência de ida e volta ≈ <b>${med} ms</b> (±30 ms). ` + (med < 120 ? '✔ Ótima.' : med < 250 ? 'Normal para o Windows. Se a letra parecer adiantada ou atrasada, use “Sincronia da letra” no Karaokê.' : '⚠ Alta — típica de fone Bluetooth. Prefira fone com fio; ou use “Sincronia da letra”.') +
        ' A nota já compensa a latência sozinha.';
    } catch (e) { msg.textContent = '✖ ' + erroMic(e); } finally { ocupado = false; }
  }

  /* ---------------- gravação de teste + servidor ---------------- */
  async function enviarAoServidor(blob) {
    const fd = new FormData(); fd.append('audio', blob, 'teste.wav');
    const r = await fetch('/api/audio/testar', { method: 'POST', body: fd });
    if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch { } throw new Error(m); }
    return r.json();
  }
  function mostrarGravacao(blob) { const a = el('auAudio'); a.src = URL.createObjectURL(blob); a.classList.remove('hidden'); return a; }
  async function gravarTeste() {
    if (ocupado) return; ocupado = true; const msg = el('auGravMsg'); msg.textContent = '';
    try {
      await Mic.init(); Mic.start(); await fasear('⏺ Gravando — cante ou fale…', 5000, () => { }); const blob = Mic.stop(); fase(null);
      const a = mostrarGravacao(blob); a.play().catch(() => { });
      msg.textContent = 'Enviando ao servidor para análise…';
      try { const r = await enviarAoServidor(blob); msg.innerHTML = descreverServidor(r); } catch (e) { msg.textContent = '⚠ O servidor não analisou a gravação: ' + e.message; }
    } catch (e) { msg.textContent = '✖ ' + erroMic(e); } finally { ocupado = false; fase(null); }
  }
  const descreverServidor = r => r.silencio_total ? '✖ A gravação chegou <b>totalmente muda</b> ao servidor.' :
    `O servidor ouviu: pico ${r.pico_db} dB · voz com nota definida em <b>${r.voz_pct}%</b> do tempo` + (r.pitch_ok ? ` · nota mediana <b>${r.nota_mediana}</b> (faixa ${r.faixa[0]}–${r.faixa[1]})` : ' · <b>nenhuma nota detectada</b>') + (r.clip_pct > 0.5 ? ` · ⚠ ${r.clip_pct}% das amostras estouraram` : '') + '.';

  /* ---------------- teste completo ---------------- */
  const ICONE = { ok: '✔', aviso: '⚠', erro: '✖', pend: '⏳' };
  function desenhar(itens) {
    el('auCheck').innerHTML = itens.map(i => `<div class="ck ${i.e}"><span class="ic">${ICONE[i.e]}</span><div><b>${esc(i.t)}</b><div>${i.d || ''}</div>${i.dica ? `<small>${i.dica}</small>` : ''}${i.acao ? `<div><button class="btn mini" data-ac="${i.acao.id}">${esc(i.acao.rot)}</button></div>` : ''}</div></div>`).join('');
  }
  async function testarTudo() {
    if (ocupado) return; ocupado = true; if (A.ativo) { A.ativo = false; cancelAnimationFrame(raf); estadoLigar(); }
    const it = []; const add = (t, e, d, dica, acao) => { const o = { t, e, d, dica, acao }; it.push(o); desenhar(it); return o; };
    const acoes = {};
    el('auTestar').disabled = true;
    try {
      /* 1 ambiente */
      const worklet = !!window.AudioWorkletNode;
      if (!window.isSecureContext) add('Endereço da ferramenta', 'erro', 'O navegador só libera o microfone em endereço seguro.', 'Abra <b>http://127.0.0.1:7865</b> ou <b>http://localhost:7865</b>.');
      else if (!navigator.mediaDevices?.getUserMedia) add('Navegador', 'erro', 'Este navegador não oferece acesso ao microfone.', 'Use o Chrome ou o Edge atualizados.');
      else add('Ambiente', 'ok', `Endereço seguro e acesso ao microfone disponíveis${worklet ? '' : ' (captura em modo antigo)'}.`);
      if (it[it.length - 1].e === 'erro') return;
      /* 2 permissão */
      let perm = 'desconhecida'; try { perm = (await navigator.permissions.query({ name: 'microphone' })).state; } catch { }
      if (perm === 'denied') { add('Permissão do microfone', 'erro', 'O navegador está <b>bloqueando</b> o microfone para esta página.', 'Clique no cadeado ao lado do endereço → Microfone → <b>Permitir</b> → recarregue a página. Depois confira Windows → Configurações → Privacidade e segurança → Microfone (permitir apps de desktop).'); return; }
      add('Permissão do microfone', perm === 'granted' ? 'ok' : 'aviso', perm === 'granted' ? 'Concedida.' : 'Ainda não concedida: o navegador vai perguntar agora.', perm === 'granted' ? '' : 'Clique em <b>Permitir</b> na janelinha que aparecer perto do endereço.');
      /* 3+4 abrir */
      let aberto = false;
      try { await Mic.reabrir(); aberto = true; } catch (e) { add('Abrir o microfone', 'erro', esc(erroMic(e))); return; }
      const { ins } = await listar(); info();
      const rot = Mic.rotulo || 'padrão do sistema';
      add('Dispositivos de entrada', ins.length ? 'ok' : 'aviso', `${ins.length} microfone(s) encontrado(s). Em uso: <b>${esc(rot)}</b>.`);
      if (Mic.aviso) add('Microfone salvo', 'aviso', esc(Mic.aviso));
      if (BT.test(rot)) add('Tipo de microfone', 'aviso', 'Microfone de fone <b>Bluetooth</b>: o Windows reduz a qualidade do som (modo “mãos livres”) e aumenta o atraso.', 'Prefira o microfone do notebook/USB + fone com fio, ou selecione outro em “Entrada”.');
      else if (VIRT.test(rot)) add('Tipo de microfone', 'aviso', 'Parece um dispositivo <b>virtual</b> (mixagem estéreo/cabo virtual): ele pode não captar a sua voz.', 'Escolha o microfone físico em “Entrada”.');
      add(`Abrindo ${esc(rot)}`, 'ok', `Aberto a ${Mic.sr} Hz, captura por ${Mic.modo}.`);
      if (!aberto) return;
      /* 5+6 sinal */
      const r = await medirVoz(2000, 4000, true); const blob = r.blob;
      const ruidoE = r.ruidoDb > -40 ? 'aviso' : 'ok';
      add('Ruído de fundo', ruidoE, `Silêncio medido em <b>${r.ruidoDb < -90 ? '−∞' : r.ruidoDb.toFixed(0)} dB</b>.`, ruidoE === 'aviso' ? 'Está barulhento: feche janelas, ventilador ou TV. Ruído alto confunde a nota.' : '');
      if (r.picoMax < -60) {
        add('Sinal da sua voz', 'erro', 'O microfone abriu, mas <b>nenhum som chegou</b> (silêncio total).', 'Confira: botão de mudo no fone/teclado · Windows → Sistema → Som → Entrada (volume e “Testar o microfone”) · escolha outro microfone em “Entrada” · use <b>🔎 Qual microfone me escuta?</b>');
        acoes.varrer = varrer; it[it.length - 1].acao = { id: 'varrer', rot: '🔎 Descobrir qual microfone me escuta' }; desenhar(it);
      } else {
        const s = sugestao(r), nivelE = r.picoVoz < -40 ? 'aviso' : r.picoMax > -0.5 ? 'aviso' : Math.abs(s.delta) > 8 ? 'aviso' : 'ok';
        const txt = `Pico da voz em <b>${r.picoVoz.toFixed(0)} dB</b> (ideal ≈ −9 dB)` + (r.picoMax > -0.5 ? ' · <b>estourou</b>' : '') + '.';
        const o = add('Volume da sua voz', nivelE, txt, nivelE === 'ok' ? '' : r.picoMax > -0.5 ? 'Reduza o ganho ou afaste o microfone da boca.' : 'Aproxime o microfone ou aumente o ganho.');
        if (nivelE !== 'ok') { acoes.ajuste = () => { aplicarAjuste(s); toast('Ganho ajustado para ' + (s.ganho > 0 ? '+' : '') + s.ganho + ' dB. Rode o teste de novo para confirmar.'); }; o.acao = { id: 'ajuste', rot: `Aplicar ganho sugerido (${s.ganho > 0 ? '+' : ''}${s.ganho} dB)` }; desenhar(it); }
        else if (Math.abs(s.limiar - MICCFG.limiar) / MICCFG.limiar > 0.5) { aplicarAjuste({ ganho: MICCFG.ganho_db, limiar: s.limiar }); }
        const pe = r.pitchPct >= 40 ? 'ok' : r.pitchPct >= 15 ? 'aviso' : 'erro';
        const med = r.notas.length ? nomeNota([...r.notas].sort((a, b) => a - b)[Math.floor(r.notas.length / 2)]) : null;
        add('Detecção da afinação', pe, `Nota detectada em <b>${r.pitchPct.toFixed(0)}%</b> do tempo` + (med ? ` · nota mediana <b>${med}</b>` : '') + '.',
          pe === 'ok' ? '' : 'Cante uma vogal longa e firme (“aaaah”), mais perto do microfone, e diminua o ruído. Se continuar baixo, aumente a “Sensibilidade”.');
        /* 7 servidor */
        try {
          const sv = await enviarAoServidor(blob); mostrarGravacao(blob);
          const se = sv.silencio_total ? 'erro' : sv.pitch_ok ? 'ok' : 'aviso';
          add('Servidor (mesma análise da nota)', se, descreverServidor(sv), se === 'ok' ? 'Ouça a gravação abaixo, em “Gravação de teste”.' : 'A gravação chegou, mas o servidor não achou notas: cante mais alto/perto.');
        } catch (e) { add('Servidor (mesma análise da nota)', 'aviso', 'Não consegui analisar a gravação no servidor: ' + esc(e.message), 'Veja se o terminal do Palmiere_Karaoke está aberto e sem erros.'); }
      }
      /* 8 saída */
      const lat = Mic.ctx ? Math.round(((Mic.ctx.outputLatency || 0) + (Mic.ctx.baseLatency || 0)) * 1000) : null;
      add('Saída de som', 'ok', `${HTMLMediaElement.prototype.setSinkId ? 'Escolha de saída disponível.' : 'Usando a saída padrão do Windows.'}` + (lat != null ? ` Latência reportada: ${lat} ms.` : ''), 'Use “🔔 Tom de teste” para conferir se o som sai pelo fone certo.');
    } catch (e) { add('Erro inesperado', 'erro', esc(e.message || e.name)); }
    finally {
      ocupado = false; fase(null); el('auTestar').disabled = false;
      const er = it.filter(i => i.e === 'erro').length, av = it.filter(i => i.e === 'aviso').length;
      const geral = er ? 'erro' : av ? 'aviso' : 'ok';
      const res = el('auResumo'); res.className = 'card au-resumo ' + geral;
      it.push({ t: geral === 'ok' ? 'Tudo pronto — pode cantar!' : geral === 'aviso' ? 'Pode cantar, mas veja os avisos acima' : 'Corrija os itens marcados com ✖ antes de cantar', e: geral === 'ok' ? 'ok' : geral === 'aviso' ? 'aviso' : 'erro', d: '' });
      desenhar(it);
      el('auCheck').querySelectorAll('[data-ac]').forEach(b => b.onclick = () => { const f = acoes[b.dataset.ac]; if (f) f(); });
      try { localStorage.setItem('pk_audio_teste', JSON.stringify({ t: Date.now(), r: geral, mic: Mic.rotulo })); } catch { }
      indicador();
    }
  }

  /* ---------------- controles ---------------- */
  function sincronizarControles() {
    el('auGanho').value = MICCFG.ganho_db; el('auGanhoV').textContent = (MICCFG.ganho_db > 0 ? '+' : '') + MICCFG.ganho_db + ' dB';
    el('auSens').value = posDe(MICCFG.limiar); el('auEco').checked = MICCFG.eco; el('auRuido').checked = MICCFG.ruido; el('auAgc').checked = MICCFG.agc; marcadores();
  }
  el('auEntrada').onchange = e => trocarEntrada(e.target.value);
  el('auSaida').onchange = async e => {
    MICCFG.saida = e.target.value; salvarMicCfg();
    if (Mic.ctx?.setSinkId) { try { await Mic.ctx.setSinkId(MICCFG.saida || ''); } catch { } }
    document.querySelectorAll('audio').forEach(a => { if (a.setSinkId) a.setSinkId(MICCFG.saida || '').catch(() => { }); });
    el('auSaidaMsg').textContent = 'Saída escolhida. Toque o tom de teste para conferir.';
  };
  el('auGanho').oninput = e => { Mic.setGanho(+e.target.value); el('auGanhoV').textContent = (e.target.value > 0 ? '+' : '') + e.target.value + ' dB'; };
  el('auSens').oninput = e => { MICCFG.limiar = limiarDe(+e.target.value); salvarMicCfg(); marcadores(); };
  [['auEco', 'eco'], ['auRuido', 'ruido'], ['auAgc', 'agc']].forEach(([id, k]) => el(id).onchange = e => { MICCFG[k] = e.target.checked; salvarMicCfg(); reabrirSePreciso(); });
  el('auLigar').onclick = ligar; el('auLista').onclick = async () => { await listar(); info(); toast('Lista de dispositivos atualizada.'); };
  el('auVarrer').onclick = varrer; el('auCalibrar').onclick = calibrar; el('auTom').onclick = tomTeste; el('auLat').onclick = medirLatencia;
  el('auGrav').onclick = gravarTeste; el('auTestar').onclick = testarTudo;

  /* ---------------- minha versão: voz gravada + instrumental ---------------- */
  const Mix = window.Mix = { dados: null, inst: null, instUrl: '', voz: null, url: '', blob: null, tim: 0, seq: 0 };
  Mix.novo = d => { Mix.dados = d; Mix.voz = null; el('kMixBtn').disabled = false; el('kMixBtn').textContent = '🎧 Ouvir minha versão'; };
  Mix.limpar = () => { Mix.dados = null; Mix.voz = null; el('kMixBtn').disabled = true; el('kMix').classList.add('hidden'); const a = el('kMixAudio'); a.pause(); a.removeAttribute('src'); };
  async function renderMix() {
    const d = Mix.dados; if (!d) return; const eu = ++Mix.seq, msg = el('kMixMsg'); msg.textContent = 'misturando…';
    if (d.taxa !== 1 || d.tr) msg.textContent = '⚠ Você cantou em outra velocidade/tom: o instrumental da mixagem sai no original.';
    if (Mix.instUrl !== d.instr || !Mix.inst) {
      const ab = await (await fetch(d.instr)).arrayBuffer(), tmp = new (window.AudioContext || window.webkitAudioContext)();
      try { Mix.inst = await tmp.decodeAudioData(ab); } finally { tmp.close(); } Mix.instUrl = d.instr;
    }
    if (!Mix.voz) {
      const n = d.chunks.reduce((a, c) => a + c.length, 0), buf = new AudioBuffer({ length: n, sampleRate: d.sr, numberOfChannels: 1 }), ch = buf.getChannelData(0); let o = 0;
      for (const c of d.chunks) { ch.set(c, o); o += c.length; } Mix.voz = buf;
    }
    const SR = 44100, oc = new OfflineAudioContext(2, Math.ceil(Mix.inst.duration * SR), SR);
    const comp = oc.createDynamicsCompressor(); comp.threshold.value = -6; comp.ratio.value = 6; comp.connect(oc.destination);
    const si = oc.createBufferSource(); si.buffer = Mix.inst; const gi = oc.createGain(); gi.gain.value = +el('kMixInst').value; si.connect(gi); gi.connect(comp); si.start(0);
    const sv = oc.createBufferSource(); sv.buffer = Mix.voz; const gv = oc.createGain(); gv.gain.value = +el('kMixVoz').value; sv.connect(gv); gv.connect(comp);
    if (el('kMixRev').checked) {                               // reverb leve: ruído com decaimento exponencial (1,3 s)
      const L = Math.floor(SR * 1.3), ir = oc.createBuffer(2, L, SR);
      for (let c = 0; c < 2; c++) { const x = ir.getChannelData(c); for (let i = 0; i < L; i++) x[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / L, 3); }
      const cv = oc.createConvolver(); cv.buffer = ir; const gr = oc.createGain(); gr.gain.value = 0.18; gv.connect(cv); cv.connect(gr); gr.connect(comp);
    }
    const pos = d.inicio - d.lat + (+el('kMixAj').value) / 1000;     // a voz chega atrasada pela latência de saída + entrada
    sv.start(Math.max(0, pos), Math.max(0, -pos));
    const out = await oc.startRendering(); if (eu !== Mix.seq) return;
    Mix.blob = wavEstereo(out.getChannelData(0), out.getChannelData(1), SR);
    const a = el('kMixAudio'), t = a.currentTime || Math.max(0, d.inicio - 1), tocava = !a.paused;
    if (Mix.url) URL.revokeObjectURL(Mix.url); Mix.url = URL.createObjectURL(Mix.blob); a.src = Mix.url;
    a.onloadedmetadata = () => { a.currentTime = Math.min(t, a.duration || t); if (tocava || !Mix.tocou) { a.play().catch(() => { }); Mix.tocou = true; } };
    msg.textContent = (d.taxa !== 1 || d.tr) ? msg.textContent : `pronto · latência compensada ${Math.round(d.lat * 1000)} ms`;
  }
  const refazer = () => { clearTimeout(Mix.tim); Mix.tim = setTimeout(() => renderMix().catch(e => { el('kMixMsg').textContent = '✖ ' + e.message; }), 450); };
  el('kMixBtn').onclick = () => { if (!Mix.dados) return; el('kMix').classList.remove('hidden'); Mix.tocou = false; el('kMixAudio').pause(); renderMix().catch(e => { el('kMixMsg').textContent = '✖ ' + (e.message || e); toast('Não consegui montar a mixagem: ' + (e.message || e), 6000); }); el('kMix').scrollIntoView({ behavior: 'smooth', block: 'nearest' }); };
  ['kMixVoz', 'kMixInst', 'kMixAj', 'kMixRev'].forEach(id => el(id).addEventListener('input', () => { el('kMixAjV').textContent = el('kMixAj').value + ' ms'; refazer(); }));
  el('kMixBaixar').onclick = () => { if (!Mix.blob) return; const a = document.createElement('a'); a.href = Mix.url; a.download = (Mix.dados.nome + ' (minha versão).wav').replace(/[\\/:*?"<>|]/g, ''); document.body.appendChild(a); a.click(); a.remove(); };

  /* ---------------- indicador no Karaokê ---------------- */
  function indicador() {
    const b = el('kMic'); if (!b) return; const bar = b.querySelector('b'), tx = b.querySelector('em');
    let ult = null; try { ult = JSON.parse(localStorage.getItem('pk_audio_teste') || 'null'); } catch { }
    if (Mic.vivo()) {
      const m = Mic.medir(), nv = m ? Math.max(0, Math.min(1, (m.db + 60) / 50)) : 0; bar.style.width = Math.round(nv * 100) + '%';
      b.className = 'micind on'; tx.textContent = nv > 0.12 ? 'ouvindo' : 'sem sinal';
    } else {
      bar.style.width = '0'; b.className = 'micind ' + (ult ? ult.r : '');
      tx.textContent = !ult ? 'não testado' : ult.r === 'ok' ? 'testado ✔' : ult.r === 'aviso' ? 'rever ⚠' : 'com erro ✖';
    }
  }
  el('kMic').onclick = () => el('tabAudioBtn').click();
  setInterval(indicador, 120);

  /* ---------------- entrar / sair da aba ---------------- */
  A.entrar = async () => {
    sincronizarControles(); await listar(); info();
    let perm = ''; try { perm = (await navigator.permissions.query({ name: 'microphone' })).state; } catch { }
    if (perm === 'granted' && !A.ativo && !ocupado) ligar();
  };
  A.sair = () => { if (A.ativo) { A.ativo = false; cancelAnimationFrame(raf); estadoLigar(); } };
  sincronizarControles(); estadoLigar(); indicador();
})();
