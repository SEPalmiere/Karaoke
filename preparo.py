"""Palmiere_Karaoke — preparação: conversão, separação (Demucs), legenda (Whisper) e melodia de referência."""
import gc
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import config  # noqa: F401  (fixa caches)
import numpy as np
import soundfile as sf
import torch  # importado antes do faster-whisper para expor as DLLs CUDA/cuDNN

_lib = Path(torch.__file__).parent / "lib"
if _lib.exists():
    os.environ["PATH"] = str(_lib) + os.pathsep + os.environ.get("PATH", "")
    if hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(str(_lib))
        except OSError:
            pass

import librosa  # noqa: E402

import analise  # noqa: E402
import biblioteca as bib  # noqa: E402


def _liberar_gpu():
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


def converter_wav(src, dst, sr=44100):
    import imageio_ffmpeg

    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-i", str(src), "-vn", "-ac", "2", "-ar", str(sr),
           "-sample_fmt", "s16", str(dst)]
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    r = subprocess.run(cmd, capture_output=True, creationflags=flags)
    if r.returncode != 0:
        raise RuntimeError("Falha ao decodificar o áudio: " + r.stderr.decode(errors="ignore")[-400:])


# ---------------------------------------------------------------- Demucs
def separar(wav_path, out_vocal, out_inst):
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    dev = "cuda" if config.usar_gpu() else "cpu"
    if dev == "cpu":
        config.configurar_threads()
    model = get_model(config.DEMUCS_MODEL)
    model.to(dev).eval()
    audio, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
    if sr != model.samplerate:
        audio = librosa.resample(audio.T, orig_sr=sr, target_sr=model.samplerate).T
        sr = model.samplerate
    wav = torch.from_numpy(np.ascontiguousarray(audio.T))
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    x = (wav - mean) / std
    try:
        with torch.no_grad():
            out = apply_model(model, x[None], device=dev, shifts=1, split=True, overlap=0.25, progress=False)[0]
    except RuntimeError as e:
        if dev == "cuda" and "out of memory" in str(e).lower():
            _liberar_gpu()
            model.cpu()
            with torch.no_grad():
                out = apply_model(model, x[None], device="cpu", shifts=1, split=True, overlap=0.25, progress=False)[0]
        else:
            raise
    out = (out * std + mean).cpu()
    nomes = list(model.sources)
    iv = nomes.index("vocals")
    vocal = out[iv]
    inst = sum(out[i] for i in range(len(nomes)) if i != iv)
    sf.write(str(out_vocal), np.clip(vocal.numpy().T, -1, 1), sr, subtype="PCM_16")
    sf.write(str(out_inst), np.clip(inst.numpy().T, -1, 1), sr, subtype="PCM_16")
    del model, out, vocal, inst
    _liberar_gpu()


# ---------------------------------------------------------------- Whisper
def _audio_whisper(path):
    """Vocal em 16 kHz mono, normalizado — entrada mais limpa para o Whisper."""
    y, _ = librosa.load(str(path), sr=16000, mono=True)
    pico = float(np.max(np.abs(y))) if len(y) else 0.0
    return (y / pico * 0.95).astype(np.float32) if pico > 1e-4 else y.astype(np.float32)


def _vad_disponivel() -> bool:
    """O filtro de voz (Silero VAD) do faster-whisper depende do onnxruntime."""
    try:
        import onnxruntime as ort
        return hasattr(ort, "InferenceSession")
    except Exception:
        return False


def _rodar_whisper(model, audio, lang):
    vad = _vad_disponivel()
    if not vad:
        print("[whisper] onnxruntime ausente: transcrevendo sem filtro de voz (rode corrigir_onnx_gpu.bat).")
    gen, info = model.transcribe(
        audio, language=lang, task="transcribe", word_timestamps=True,
        vad_filter=vad, vad_parameters={"threshold": 0.3, "min_silence_duration_ms": 1000, "speech_pad_ms": 400} if vad else None,
        beam_size=5, best_of=5, temperature=[0.0, 0.2, 0.4, 0.6],
        condition_on_previous_text=False, compression_ratio_threshold=2.4,
        log_prob_threshold=-1.0, no_speech_threshold=0.6, hallucination_silence_threshold=2.0,
    )
    segs = []
    for s in gen:
        if s.no_speech_prob > 0.85 and s.avg_logprob < -1.0:
            continue
        ws = [{"w": w.word.strip(), "s": round(w.start, 2), "e": round(w.end, 2)}
              for w in (s.words or []) if w.word.strip() and w.probability > 0.05]
        if ws:
            segs.append(ws)
    return segs, info.language


def _mk(ws, lang="en"):
    import idiomas

    if lang == "ja":
        for w in ws:
            r = idiomas.romaji(w["w"])
            if r:
                w["r"] = r
    return {"s": ws[0]["s"], "e": ws[-1]["e"], "texto": idiomas.juntar([x["w"] for x in ws], lang), "palavras": ws}


def _linhas(segs, lang="en"):
    k = 2 if lang == "ja" else 1          # em japonês o Whisper devolve pedaços menores (1–2 caracteres)
    linhas = []
    for words in segs:
        cur = []
        for w in words:
            if cur:
                gap = w["s"] - cur[-1]["e"]
                pont = cur[-1]["w"][-1:] in ".!?;"
                pont = pont or cur[-1]["w"][-1:] in "。！？、"
                if gap > 1.5 or len(cur) >= 12 * k or (len(cur) >= 5 * k and (pont or gap > 0.8)):
                    linhas.append(cur)
                    cur = []
            cur.append(w)
        if cur:
            linhas.append(cur)
    # junta fragmentos de 1-2 palavras (notas longas quebravam a frase)
    out = []
    for ws in linhas:
        if out and (len(ws) <= 2 * k or len(out[-1]) <= 2 * k) and ws[0]["s"] - out[-1][-1]["e"] < 2.5 and len(out[-1]) + len(ws) <= 14 * k:
            out[-1] = out[-1] + ws
        else:
            out.append(ws)
    return [_mk(ws, lang) for ws in out]


def transcrever(vocal_path, idioma="auto") -> dict:
    from faster_whisper import WhisperModel

    lang = None if idioma in (None, "", "auto") else idioma
    audio = _audio_whisper(vocal_path)
    model = None
    try:
        try:
            if not config.usar_gpu():
                raise RuntimeError("modo CPU")
            model = WhisperModel(config.WHISPER_MODEL, device="cuda", compute_type="float16")
            segs, det = _rodar_whisper(model, audio, lang)
        except Exception as e:
            print("[whisper] falha na GPU, tentando na CPU:", e)
            model = None
            _liberar_gpu()
            model = WhisperModel(config.WHISPER_FALLBACK, device="cpu", compute_type="int8",
                                 cpu_threads=max(1, (os.cpu_count() or 4) - 1))
            segs, det = _rodar_whisper(model, audio, lang)
    finally:
        del model
        _liberar_gpu()
    import idiomas

    det = idiomas.normalizar(lang or det or "en")
    return {"idioma": det, "linhas": _linhas(segs, det), "fonte": "whisper"}


def criar_legenda(vocal_path, idioma="auto", letra="", cb=lambda p, m: None, voz=None) -> dict:
    """Com letra oficial: alinhamento forçado (texto exato). Sem letra: transcrição Whisper."""
    import alinhamento

    if letra and letra.strip():
        import idiomas
        lang = idioma if idioma in idiomas.IDIOMAS else alinhamento.detectar_idioma(letra)
        import correcao

        cb(55, "Sincronizando a letra com o vocal (alinhamento forçado)…")
        try:
            dur = sf.info(str(vocal_path)).duration
            ativo = voz if voz is not None else np.ones(int(dur * 50), bool)
            leg, base = correcao.alinhar_inteligente(
                vocal_path, letra, lang, ativo, dur, transcrever=lambda: transcrever(vocal_path, lang),
                cb=lambda m: cb(62, m))
            if base:
                leg["_base"] = base                      # guardada pelo pipeline como base de tempo da música
            return leg
        except Exception as e:
            print("[alinhamento] falhou, usando só a transcrição:", e)
            cb(64, f"Alinhamento falhou ({e}); transcrevendo com Whisper…")
            leg = transcrever(vocal_path, idioma)
            leg["diag"] = {"metodo": "whisper (fallback)", "erro_alinhamento": str(e)}
            return leg
    else:
        cb(55, "Transcrevendo e sincronizando a letra (Whisper)…")
    leg = transcrever(vocal_path, idioma)
    leg.setdefault("diag", {"metodo": "whisper", "vad": _vad_disponivel()})
    return leg


# ---------------------------------------------------------------- forma de onda
def picos(path, n=3000):
    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    dur = len(y) / sr
    y = np.abs(y).max(axis=1)
    L = max(1, len(y) // n)
    y = y[: L * (len(y) // L)].reshape(-1, L).max(axis=1)
    y = y / (y.max() + 1e-9)
    return [round(float(v), 3) for v in y], round(dur, 2)


# ---------------------------------------------------------------- letra automática (LRCLIB)
def _letra_automatica(artista, titulo, wav, cb) -> str:
    import letras

    consulta = titulo if artista == bib.SEM_ARTISTA else f"{artista} - {titulo}"
    cb(52, f"Procurando a letra oficial de “{consulta}”…")
    try:
        dur = sf.info(str(wav)).duration
        r = letras.buscar(consulta, dur)
    except Exception as e:
        print("[letra automática] indisponível:", e)
        return ""
    import diagnostico
    diagnostico.evento("busca_letra", "", consulta=consulta, encontrada=bool(r and r.get("letra")),
                       faixa=(r or {}).get("faixa"), artista=(r or {}).get("artista"), aviso=(r or {}).get("aviso"))
    if r and r.get("letra") and not r.get("aviso"):
        print(f"[letra automática] encontrada: {r['artista']} - {r['faixa']}")
        return r["letra"]
    return ""


# ---------------------------------------------------------------- referência melódica
def salvar_referencia(slug) -> dict:
    """midi/db = voz principal (usada na nota e na aula); midi_todas/db_todas = todas as vozes
    (usadas para sincronizar a letra, já que o coro também canta partes da letra)."""
    c = bib.caminhos(slug)
    todas = analise.analisar_arquivo(c["vocal"])
    princ = analise.analisar_arquivo(c["principal"]) if c["principal"].exists() else todas
    n = min(len(todas["midi"]), len(princ["midi"]))
    feats = {"midi": princ["midi"][:n], "db": princ["db"][:n], "midi_todas": todas["midi"][:n], "db_todas": todas["db"][:n],
             "so_principal": np.array(c["principal"].exists())}
    np.savez_compressed(c["pitch"], **feats)
    cache = c["pitch"].with_name(c["pitch"].name.replace("_pitch.npz", "_aula.json"))
    cache.unlink(missing_ok=True)
    return feats


def garantir_voz_principal(slug) -> bool:
    """Para músicas preparadas antes desta versão: isola a voz principal e refaz a referência."""
    c = bib.caminhos(slug)
    meta = bib.carregar_meta(slug)
    if c["principal"].exists() or meta.get("voz_principal_tentada"):
        if c["principal"].exists():
            f = np.load(c["pitch"])
            if "so_principal" not in f.files or not bool(f["so_principal"]):
                salvar_referencia(slug)
        return c["principal"].exists()
    import voz_principal

    ok = voz_principal.separar(c["vocal"], c["principal"], c["segunda"])
    meta["voz_principal_tentada"] = True
    bib.salvar_meta(slug, meta)
    if ok:
        salvar_referencia(slug)
    return ok


# ---------------------------------------------------------------- pipeline
def preparar(src, titulo, idioma, cb, letra="", artista="", auto_letra=True) -> str:
    titulo = (titulo or Path(src).stem).strip()
    artista, titulo = bib.separar_titulo(titulo, artista)
    slug = bib.novo_slug(titulo, artista)
    c = bib.caminhos(slug)
    for k in ("instrumental", "vocal", "lrc", "pitch"):
        c[k].parent.mkdir(parents=True, exist_ok=True)
    c["original"].mkdir(parents=True, exist_ok=True)
    meta = {"slug": slug, "titulo": titulo, "artista": artista, "status": "processando", "criado": datetime.now().isoformat(timespec="seconds")}
    bib.salvar_meta(slug, meta)
    wav = config.TMP / f"{slug}_44k.wav"
    import diagnostico

    cr = diagnostico.Cronometro()
    pipe = {"letra_informada": bool((letra or "").strip()), "auto_letra": bool(auto_letra)}
    _cb = cb

    def cb(p, msg):                       # registra cada etapa no log
        diagnostico.log.info("[preparo] %s %d%% %s", slug, p, msg)
        _cb(p, msg)

    try:
        cb(3, "Copiando original")
        orig = c["original"] / f"{slug}_original{Path(src).suffix.lower() or '.audio'}"
        shutil.copy2(src, orig)
        cb(6, "Convertendo áudio")
        converter_wav(orig, wav)
        pipe["duracao_s"] = round(sf.info(str(wav)).duration, 1)
        cr.marca("conversao")
        cb(10, "Separando voz e instrumental (Demucs na GPU)…")
        separar(wav, c["vocal"], c["instrumental"])
        cr.marca("demucs")
        cb(40, "Separando a voz principal da segunda voz (coro)…")
        import voz_principal
        pipe["voz_principal"] = voz_principal.separar(c["vocal"], c["principal"], c["segunda"])
        cr.marca("voz_principal")
        cb(50, "Extraindo a melodia de referência (voz principal)…")
        feats = salvar_referencia(slug)
        import alinhamento
        voz = alinhamento.mascara_voz(feats["midi_todas"], feats["db_todas"])
        pipe["voz_detectada_pct"] = round(float(voz.mean()) * 100, 1)
        cr.marca("referencia")
        if not (letra or "").strip() and auto_letra:
            letra = _letra_automatica(artista, titulo, wav, cb)
            pipe["letra_lrclib"] = bool(letra)
            cr.marca("busca_letra")
        leg = criar_legenda(c["vocal"], idioma, letra, cb, voz)
        import correcao
        base = leg.pop("_base", None) or (leg["linhas"] if leg.get("fonte") == "whisper" else None)
        if base:
            correcao.salvar_base(slug, base)             # tempos da transcrição: base para futuras correções da letra
        cr.marca("legenda")
        pipe["fonte_legenda"] = leg.get("fonte")
        pipe["alinhamento"] = leg.get("diag", {})
        if not leg["linhas"]:
            raise RuntimeError("Nenhuma letra detectada no vocal.")
        leg = alinhamento.refinar(leg, feats["midi_todas"], feats["db_todas"])
        try:
            import vozes
            leg = vozes.classificar(slug, leg, salvar=False)      # 1ª × 2ª voz por palavra
            pipe["vozes"] = leg.get("vozes")
        except Exception as e:
            print("[vozes] classificação falhou:", e)
        bib.salvar_legenda(slug, leg, titulo)
        cb(94, "Gerando forma de onda")
        pk, dur = picos(c["instrumental"])
        cr.marca("forma_de_onda")
        pipe.update(etapas_s=cr.etapas, total_s=cr.total)
        meta.update(status="pronta", idioma=leg["idioma"], duracao=dur, peaks=pk, n_linhas=len(leg["linhas"]), recorde=0, pipeline=pipe)
        bib.salvar_meta(slug, meta)
        diagnostico.evento("preparacao", slug, **pipe)
        try:
            r = diagnostico.analisar_sincronia(slug)
            cb(99, f"Sincronia estimada: {r['nota_sincronia']}/100")
        except Exception as e:
            diagnostico.log.warning("diagnóstico falhou para %s: %s", slug, e)
        cb(100, "Pronta!")
        return slug
    except Exception as e:
        diagnostico.evento("preparacao_erro", slug, erro=str(e), etapas_s=cr.etapas, **pipe)
        bib.excluir(slug)
        raise
    finally:
        wav.unlink(missing_ok=True)
        _liberar_gpu()
