"""Palmiere_Karaoke — professor de canto: LLM (Ollama), voz (Kokoro) e demonstração em áudio."""
import json
import re
import threading
import uuid

import config
import librosa
import numpy as np
import requests
import soundfile as sf
from scipy.ndimage import median_filter, uniform_filter1d

import analise
import biblioteca as bib

SR_TTS = 24000
_pipes = {}
_modelo = None
_lock = threading.Lock()


# ---------------------------------------------------------------- Kokoro
def _pipe(lang):
    """Um pipeline por idioma, todos compartilhando o MESMO modelo (82M) na memória."""
    global _modelo
    import idiomas

    code = idiomas.IDIOMAS[lang]["kokoro"]
    if code not in _pipes:
        from kokoro import KModel, KPipeline

        dev = "cuda" if config.usar_gpu() else "cpu"
        if _modelo is None:
            _modelo = KModel(repo_id="hexgrad/Kokoro-82M").to(dev).eval()
        _pipes[code] = KPipeline(lang_code=code, repo_id="hexgrad/Kokoro-82M", model=_modelo, device=dev)
    return _pipes[code]


def _limpar(t):
    t = re.sub(r"<think>.*?</think>", "", t, flags=re.S)
    t = re.sub(r"[*#`_>|]", "", t)
    t = re.sub(r"^\s*[-•]\s*", "", t, flags=re.M)
    t = re.sub(r"[^\u0000-\uFFFF]", "", t)  # emojis
    return t.strip()


def falar(texto, lang="pt", genero="feminina", speed=1.0) -> np.ndarray:
    """Fala o texto na voz do idioma. Idioma sem voz no Kokoro (alemão; japonês sem misaki[ja]) → None."""
    import idiomas

    if not idiomas.tem_voz(lang):
        return None
    vozes = idiomas.IDIOMAS[lang]["vozes"]
    voz = vozes.get(genero) or vozes["feminina"]
    partes = []
    with _lock:
        try:
            pipe = _pipe(lang)
            for r in pipe(_limpar(texto), voice=voz, speed=speed, split_pattern=r"\n+"):
                a = getattr(r, "audio", None)
                if a is None:
                    a = list(r)[-1]
                if a is None:
                    continue
                partes.append(a.detach().cpu().numpy() if hasattr(a, "detach") else np.asarray(a, np.float32))
        except Exception as e:
            if lang == "pt":
                raise
            print(f"[kokoro] voz em {lang} indisponível:", e)      # ex.: japonês sem dicionário
            return None
    return np.concatenate(partes).astype(np.float32) if partes else np.zeros(SR_TTS // 10, np.float32)


_ASPAS = re.compile(r'[“"«]([^”"»]{2,})[”"»]')


def falar_misto(texto, genero="feminina", lang_musica="en") -> np.ndarray:
    """Professor fala em português; trechos da letra entre aspas são lidos na voz do idioma da música."""
    import alinhamento

    texto = _limpar(texto)
    partes, pos = [], 0
    for m in _ASPAS.finditer(texto):
        if m.start() > pos:
            partes.append(("pt", texto[pos:m.start()]))
        trecho = m.group(1)
        lang = lang_musica if (lang_musica != "pt" and alinhamento.detectar_idioma(trecho) != "pt") else "pt"
        partes.append((lang, trecho))
        pos = m.end()
    partes.append(("pt", texto[pos:]))
    sil = np.zeros(int(0.12 * SR_TTS), np.float32)
    audios = []
    for lang, t in partes:
        if re.search(r"\w", t):
            y = falar(t, lang, genero, speed=0.95 if lang != "pt" else 1.0)
            if y is None:                       # idioma sem voz: pausa curta no lugar do trecho (ele está na tela)
                y = np.zeros(int(0.6 * SR_TTS), np.float32)
            audios += [y, sil]
    return np.concatenate(audios) if audios else np.zeros(SR_TTS // 10, np.float32)


def salvar_tmp(y, sr=SR_TTS, prefixo="voz") -> str:
    nome = f"{prefixo}_{uuid.uuid4().hex[:10]}.wav"
    sf.write(str(config.TMP / nome), np.clip(y, -1, 1), sr, subtype="PCM_16")
    return f"/tmpaudio/{nome}"


# ---------------------------------------------------------------- Ollama
def ollama_status():
    try:
        r = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=2)
        nomes = [m.get("name", "") for m in r.json().get("models", [])]
        base = config.OLLAMA_MODEL.split(":")[0]
        return True, any(n == config.OLLAMA_MODEL or n.startswith(base) for n in nomes)
    except Exception:
        return False, False


def _opcoes_dispositivo() -> dict:
    """Modo CPU: o Ollama roda o modelo na RAM (num_gpu = 0 camadas na GPU)."""
    return {"num_gpu": 0} if config.DISPOSITIVO == "cpu" else {}


def liberar_llm():
    """Descarrega o modelo do Ollama da VRAM (usado antes de preparar uma música)."""
    try:
        requests.post(f"{config.OLLAMA_URL}/api/generate", json={"model": config.OLLAMA_MODEL, "keep_alive": 0}, timeout=10)
        return True
    except Exception:
        return False


def chat(sistema, usuario, max_tokens=600, json_mode=False, temperatura=0.6):
    """Chamada genérica ao LLM local. Retorna texto ou None se o Ollama estiver indisponível."""
    corpo = {
        "model": config.OLLAMA_MODEL, "stream": False, "keep_alive": "5m",
        "messages": [{"role": "system", "content": sistema}, {"role": "user", "content": usuario}],
        "options": {"temperature": temperatura, "num_predict": max_tokens, "num_ctx": 8192, **_opcoes_dispositivo()},
    }
    if json_mode:
        corpo["format"] = "json"
    try:
        r = requests.post(f"{config.OLLAMA_URL}/api/chat", json=corpo, timeout=300)
        r.raise_for_status()
        txt = r.json()["message"]["content"]
        return txt if json_mode else _limpar(txt)
    except Exception as e:
        print("[professor] LLM indisponível:", e)
        return None


_SYS = {
    "pt": ("Você é um professor de canto com 30 anos de experiência em técnica vocal, afinação, respiração, apoio, "
           "dicção e interpretação. Recebe métricas objetivas da análise acústica do aluno comparada ao vocal original. "
           "Responda SEMPRE em português do Brasil, tom caloroso e direto, mesmo que a música seja em outro idioma. "
           "Ao citar a letra, copie o trecho exatamente como está no original (em inglês, se for o caso), entre aspas, sem traduzir. Estrutura: 1) Diagnóstico (2-3 frases citando números). "
           "2) Pontos fortes. 3) Três prioridades, cada uma com um exercício prático específico (lip trill, sirene, escalas de "
           "5 notas, staccato em 'ná', sustentação com metrônomo etc.) com duração ou repetições. 4) Trecho para focar, citando "
           "a letra entre aspas. Não invente métricas. Máximo 230 palavras. Sem emojis, sem markdown."),
    "en": ("You are a singing teacher with 30 years of experience in vocal technique, pitch, breathing, support, diction and "
           "interpretation. You receive objective acoustic metrics comparing the student to the original vocal. Answer in "
           "English, warm and direct. Structure: 1) Diagnosis (2-3 sentences citing numbers). 2) Strengths. 3) Three "
           "priorities, each with a concrete exercise (lip trills, sirens, 5-note scales, staccato on 'nah', sustained notes "
           "with metronome) with duration or reps. 4) Passage to focus on, quoting the lyric. Do not invent metrics. "
           "Max 230 words. No emojis, no markdown."),
}

_LEGENDA = ("Legenda: notas 0-100; tendencia_cents positivo = canta acima da nota; desvio_ritmo_s positivo = atrasado; "
            "ataque_medio_cents negativo = entra por baixo da nota; final_de_frase_cents negativo = afinação cai no fim da frase; "
            "oitava_relativa = quantas oitavas o aluno canta acima(+)/abaixo(-) do original (normal e não é erro).")


def conselho(res, meta, lang="pt") -> str:
    lang = "pt"  # o professor sempre fala português
    resumo = {
        "musica": meta.get("titulo"), "idioma_musica": meta.get("idioma"),
        "nota_geral": res["nota"], "subnotas": res["sub"], "detalhes": res["detalhes"],
        "analise_profunda": {k: v for k, v in res.get("profundo", {}).items() if k != "piores_linhas"},
        "piores_trechos": [{"letra": l["texto"], "nota": l["nota"], "tendencia_cents": l["tendencia"], "presenca_pct": l["cobertura"]}
                           for l in sorted(res["linhas"], key=lambda x: x["nota"])[:3]],
    }
    msg = _LEGENDA + "\n\nMétricas:\n" + json.dumps(resumo, ensure_ascii=False)
    try:
        r = requests.post(f"{config.OLLAMA_URL}/api/chat", timeout=180, json={
            "model": config.OLLAMA_MODEL, "stream": False, "keep_alive": "3m",
            "messages": [{"role": "system", "content": _SYS[lang]}, {"role": "user", "content": msg}],
            "options": {"temperature": 0.6, "num_predict": 600, "num_ctx": 4096, **_opcoes_dispositivo()},
        })
        r.raise_for_status()
        txt = _limpar(r.json()["message"]["content"])
        if txt:
            return txt
    except Exception as e:
        print("[professor] Ollama indisponível:", e)
    cab = "Diagnóstico automático (LLM offline):\n" if lang == "pt" else "Automatic diagnosis (LLM offline):\n"
    return cab + "\n".join(analise.dicas(res))


# ---------------------------------------------------------------- demonstração
_TXT = {
    "pt": {
        "intro": "Vamos trabalhar este trecho. Primeiro, ouça a pronúncia correta da letra.",
        "lento": "Agora a voz original em câmera lenta. Repare na afinação e onde ele respira.",
        "guia": "Esta é a melodia guia, nota por nota. Cante junto mentalmente.",
        "junto": "Agora é sua vez: cante com a melodia guia e o instrumental.",
        "final": "Por fim, o trecho original no tempo certo.",
    },
    "en": {
        "intro": "Let's work on this line: {texto}. First, the pronunciation.",
        "lento": "Now the original voice in slow motion. Notice the pitch and where the singer breathes.",
        "guia": "This is the guide melody, note by note. Sing along in your head.",
        "junto": "Your turn: sing with the guide melody and the backing track.",
        "final": "Finally, the original line at normal speed.",
    },
}


def _norm(y, pico=0.9):
    m = float(np.max(np.abs(y))) if len(y) else 0.0
    return (y / m * pico).astype(np.float32) if m > 1e-6 else y.astype(np.float32)


def _guia(midi, ini, dur, sr):
    a = int(ini * analise.FPS)
    m = midi[a: a + int(dur * analise.FPS) + 2].astype(float)
    v = np.isfinite(m)
    if v.sum() < 3:
        return np.zeros(int(dur * sr), np.float32)
    for s, e in analise._runs(~v, 1):  # fecha buracos curtos
        if 0 < s and e < len(v) and e - s <= 4:
            v[s:e] = True
    idx = np.where(np.isfinite(m), np.arange(len(m)), 0)
    idx = np.maximum.accumulate(idx)
    first = int(np.argmax(np.isfinite(m)))
    idx[:first] = first
    mf = median_filter(m[idx], size=5)
    hz = 440.0 * 2 ** ((mf - 69) / 12)
    tf = np.arange(len(m)) / analise.FPS
    ts = np.arange(int(dur * sr)) / sr
    f = np.interp(ts, tf, hz)
    amp = uniform_filter1d(np.interp(ts, tf, v.astype(float)), int(0.03 * sr))
    ph = 2 * np.pi * np.cumsum(f) / sr
    return (amp * (0.6 * np.sin(ph) + 0.25 * np.sin(2 * ph) + 0.12 * np.sin(3 * ph))).astype(np.float32)


def demonstracao(slug, linha, prof_lang="pt", genero="feminina") -> dict:
    prof_lang = "pt"  # narração sempre em português; a letra é lida no idioma da música
    c = bib.caminhos(slug)
    meta, leg = bib.carregar_meta(slug), bib.carregar_legenda(slug)
    L = leg["linhas"]
    linha = int(np.clip(linha, 0, len(L) - 1))
    l = L[linha]
    ini, dur = max(0.0, l["s"] - 0.2), (l["e"] + 0.4) - max(0.0, l["s"] - 0.2)
    voc, _ = librosa.load(str(bib.vocal_referencia(slug)), sr=SR_TTS, mono=True, offset=ini, duration=dur)
    ins, _ = librosa.load(str(c["instrumental"]), sr=SR_TTS, mono=True, offset=ini, duration=dur)
    midi = np.load(c["pitch"])["midi"]
    guia = _guia(midi, ini, dur, SR_TTS)
    n = min(len(voc), len(ins), len(guia))
    voc, ins, guia = voc[:n], ins[:n], guia[:n]
    lento = librosa.effects.time_stretch(voc, rate=0.75)
    import idiomas

    lang_musica = meta.get("idioma") or "en"
    T = _TXT["pt"]
    sil = np.zeros(int(0.45 * SR_TTS), np.float32)
    pron = falar(l["texto"], lang_musica, genero, speed=0.85) if lang_musica in idiomas.IDIOMAS else None
    if pron is None:                             # sem voz sintética nesse idioma: a pronúncia vem da voz original
        nome = idiomas.IDIOMAS.get(lang_musica, {}).get("nome", "deste idioma").lower()
        abertura = [falar(f"Vamos trabalhar este trecho em {nome}. Preste atenção na pronúncia do cantor original.", "pt", genero), sil]
    else:
        abertura = [falar(T["intro"], "pt", genero), sil, pron, sil]
    seq = [
        *abertura,
        falar(T["lento"], "pt", genero), sil, _norm(lento), sil,
        falar(T["guia"], "pt", genero), sil, _norm(guia, 0.6), sil,
        falar(T["junto"], "pt", genero), sil, _norm(0.5 * _norm(ins) + 0.6 * _norm(guia)), sil,
        falar(T["final"], "pt", genero), sil, _norm(0.55 * _norm(ins) + 0.8 * _norm(voc)),
    ]
    y = np.concatenate([_norm(s) if s is not sil else s for s in seq])
    return {"url": salvar_tmp(y, SR_TTS, "demo"), "linha": linha, "texto": l["texto"]}
