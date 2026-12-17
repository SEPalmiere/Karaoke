"""Palmiere_Karaoke — logs e diagnóstico de sincronia letra × voz.

logs/palmiere_karaoke.log   tudo que aparece no terminal (rotativo, 5 × 5 MB)
logs/eventos.jsonl          eventos estruturados (preparação, alinhamento, avaliações, marcações)
musicas/<a>/<m>/diagnostico/<m>_sincronia.json   relatório da música
musicas/<a>/<m>/diagnostico/<m>_marcas.json      marcações feitas ao vivo ("letra fora de sincronia")
"""
import io
import json
import logging
import sys
import threading
import time
import zipfile
from collections import deque
from datetime import datetime
from importlib import metadata
from logging.handlers import RotatingFileHandler
from pathlib import Path

import numpy as np

import biblioteca as bib
import config

LOGS = config.BASE / "logs"
ARQ_LOG = LOGS / "palmiere_karaoke.log"
ARQ_EVT = LOGS / "eventos.jsonl"
FPS = 50
_lock = threading.Lock()
log = logging.getLogger("pk")


# ================================================================ log em arquivo
class _Tee(io.TextIOBase):
    """Espelha stdout/stderr no arquivo de log, sem atrapalhar o terminal. Ignora barras de progresso."""

    def __init__(self, orig, nivel):
        self.orig, self.nivel, self.buf = orig, nivel, ""

    def write(self, s):
        try:
            self.orig.write(s)
        except Exception:
            pass
        self.buf += s
        while "\n" in self.buf:
            linha, self.buf = self.buf.split("\n", 1)
            linha = linha.split("\r")[-1].rstrip()
            if linha and "%|" not in linha and not linha.endswith("B/s]"):
                logging.getLogger("terminal").log(self.nivel, linha)
        return len(s)

    def flush(self):
        try:
            self.orig.flush()
        except Exception:
            pass

    def isatty(self):
        return False

    @property
    def encoding(self):
        return getattr(self.orig, "encoding", "utf-8")


def configurar():
    LOGS.mkdir(parents=True, exist_ok=True)
    raiz = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in raiz.handlers):
        return
    h = RotatingFileHandler(ARQ_LOG, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    raiz.addHandler(h)
    raiz.setLevel(logging.INFO)
    sys.stdout = _Tee(sys.stdout, logging.INFO)
    sys.stderr = _Tee(sys.stderr, logging.WARNING)
    log.info("==== Palmiere_Karaoke iniciado ==== %s", json.dumps(ambiente(), ensure_ascii=False))


def evento(tipo: str, slug: str = "", **dados):
    """Registra um evento estruturado (uma linha JSON) para análise posterior."""
    reg = {"t": datetime.now().isoformat(timespec="milliseconds"), "tipo": tipo, "slug": slug, **dados}
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        with _lock, open(ARQ_EVT, "a", encoding="utf-8") as f:
            f.write(json.dumps(_py(reg), ensure_ascii=False) + "\n")
        if ARQ_EVT.stat().st_size > 20 * 1024 * 1024:            # rotação simples
            ARQ_EVT.replace(ARQ_EVT.with_suffix(".1.jsonl"))
    except Exception as e:
        log.warning("falha ao gravar evento: %s", e)
    log.info("[%s] %s %s", tipo, slug, json.dumps(_py(dados), ensure_ascii=False)[:600])


def eventos(slug: str = "", tipos=None, limite=2000) -> list:
    out = deque(maxlen=limite)
    for arq in (ARQ_EVT.with_suffix(".1.jsonl"), ARQ_EVT):
        if not arq.exists():
            continue
        with open(arq, encoding="utf-8") as f:
            for l in f:
                try:
                    e = json.loads(l)
                except Exception:
                    continue
                if (not slug or e.get("slug") == slug) and (not tipos or e.get("tipo") in tipos):
                    out.append(e)
    return list(out)


class Cronometro:
    """Mede o tempo de cada etapa da preparação."""

    def __init__(self):
        self.t0 = self.tl = time.perf_counter()
        self.etapas = {}

    def marca(self, nome):
        agora = time.perf_counter()
        self.etapas[nome] = round(agora - self.tl, 2)
        self.tl = agora

    @property
    def total(self):
        return round(time.perf_counter() - self.t0, 2)


def ambiente() -> dict:
    v = {}
    for p in ("torch", "torchaudio", "faster-whisper", "ctranslate2", "demucs", "onnxruntime-gpu", "onnxruntime",
              "audio-separator", "librosa", "kokoro", "transformers", "setuptools", "numpy"):
        try:
            v[p] = metadata.version(p)
        except Exception:
            pass
    return {"python": sys.version.split()[0], "plataforma": sys.platform, "pacotes": v,
            "whisper": config.WHISPER_MODEL, "demucs": config.DEMUCS_MODEL, "llm": config.OLLAMA_MODEL}


def _py(o):
    if isinstance(o, dict):
        return {k: _py(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_py(v) for v in o]
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, Path):
        return str(o)
    return o


# ================================================================ marcações ao vivo
def _arq(slug, nome):
    c = bib.caminhos(slug)
    base = c["pitch"].name.replace("_pitch.npz", "")
    return c["dir"] / "diagnostico" / f"{base}_{nome}"


def salvar_marcas(slug, sessao: dict) -> int:
    p = _arq(slug, "marcas.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        todas = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        todas = []
    sessao["data"] = datetime.now().isoformat(timespec="seconds")
    todas.append(sessao)
    p.write_text(json.dumps(todas[-50:], ensure_ascii=False, indent=1), encoding="utf-8")
    return sum(len(s.get("marcas", [])) for s in todas[-50:])


def carregar_marcas(slug) -> list:
    try:
        return json.loads(_arq(slug, "marcas.json").read_text(encoding="utf-8"))
    except Exception:
        return []


# ================================================================ análise de sincronia
def _fmt(t):
    t = max(0.0, float(t))
    return f"{int(t // 60):02d}:{t % 60:04.1f}"


def _runs(mask):
    m = np.concatenate([[0], mask.astype(np.int8), [0]])
    d = np.diff(m)
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def _melhor_lag(W, V, maxlag):
    """Deslocamento (quadros) que mais encaixa a atividade da letra W na voz V. + = letra adiantada → atrasar."""
    if W.sum() < 10 or V.sum() < 10:
        return 0, 0.0, 0.0
    a = W.astype(np.float32) - W.mean()
    b = V.astype(np.float32) - V.mean()
    melhor, mc = 0, -1e9
    for L in range(-maxlag, maxlag + 1):
        if L >= 0:
            c = float(np.dot(a[: len(a) - L], b[L:]))
        else:
            c = float(np.dot(a[-L:], b[: len(b) + L]))
        if c > mc:
            melhor, mc = L, c
    c0 = float(np.dot(a, b))
    norma = float(np.linalg.norm(a) * np.linalg.norm(b)) + 1e-9
    return melhor, mc / norma, c0 / norma


def analisar_sincronia(slug) -> dict:
    import alinhamento

    c = bib.caminhos(slug)
    meta, leg = bib.carregar_meta(slug), bib.carregar_legenda(slug)
    f = np.load(c["pitch"])
    k = "_todas" if "midi_todas" in f.files else ""
    V = alinhamento.mascara_voz(f["midi" + k], f["db" + k])
    n = len(V)
    L = leg.get("linhas", [])
    W = np.zeros(n, bool)
    for l in L:
        for w in (l.get("palavras") or [{"s": l["s"], "e": l["e"]}]):
            a, b = int(w["s"] * FPS), int(w["e"] * FPS) + 1
            W[max(0, a):min(n, b)] = True

    # ---- deslocamento global e qualidade geral
    lag, corr_lag, corr0 = _melhor_lag(W, V, 2 * FPS)
    pal_com_voz = float((W & V).sum() / max(1, W.sum()))
    voz_com_letra = float((W & V).sum() / max(1, V.sum()))

    # ---- deriva: deslocamento local em janelas de 30 s
    deriva = []
    jan, passo = 30 * FPS, 15 * FPS
    for a in range(0, max(1, n - jan // 2), passo):
        b = min(n, a + jan)
        if W[a:b].sum() < 2 * FPS or V[a:b].sum() < 2 * FPS:
            continue
        lg, cl, _ = _melhor_lag(W[a:b], V[a:b], int(1.5 * FPS))
        deriva.append({"t": round((a + b) / 2 / FPS, 1), "lag_ms": int(lg * 1000 / FPS), "corr": round(cl, 2)})
    inclinacao = 0.0
    if len(deriva) >= 3:
        x = np.array([d["t"] for d in deriva]) / 60.0
        y = np.array([d["lag_ms"] for d in deriva], float)
        inclinacao = float(np.polyfit(x, y, 1)[0])            # ms por minuto

    # ---- linhas
    onsets = np.array([s for s, e in _runs(V) if e - s >= 5], int)
    linhas = []
    for i, l in enumerate(L):
        a, b = int(l["s"] * FPS), min(n, int(l["e"] * FPS) + 1)
        seg = V[a:b] if b > a else np.zeros(1, bool)
        ws = l.get("palavras") or []
        sem_voz = [w["w"] for w in ws if not V[int(w["s"] * FPS):min(n, int(w["e"] * FPS) + 1)].any()]
        off = None
        if len(onsets):
            j = onsets[np.argmin(np.abs(onsets - a))]
            if abs(j - a) <= 2 * FPS:
                off = int((a - j) * 1000 / FPS)                 # + = letra começa depois da voz (atrasada)
        voz_pct = float(seg.mean())
        status = "ok"
        if voz_pct < 0.35 or (off is not None and abs(off) > 600) or len(sem_voz) > max(1, len(ws) // 2):
            status = "ruim"
        elif voz_pct < 0.6 or (off is not None and abs(off) > 250) or l.get("confianca", 1) < 0.15:
            status = "suspeita"
        linhas.append({"i": i, "texto": l["texto"], "s": l["s"], "e": l["e"], "voz_pct": round(voz_pct * 100),
                       "inicio_ms": off, "confianca": l.get("confianca"), "palavras_sem_voz": sem_voz[:8], "status": status})

    # ---- trechos cantados sem letra (linha faltando, refrão não repetido, coro)
    sem_letra = []
    Wd = np.convolve(W.astype(int), np.ones(31, int), "same") > 0       # ±300 ms de tolerância
    from scipy.ndimage import binary_closing

    orfa = V & ~Wd
    juntos = binary_closing(orfa, structure=np.ones(int(0.8 * FPS), bool))   # junta pausas < 0,8 s entre palavras
    for a, b in _runs(juntos):
        if b - a >= 2 * FPS and orfa[a:b].mean() >= 0.4:
            sem_letra.append({"s": round(a / FPS, 1), "e": round(b / FPS, 1)})

    # ---- marcações feitas ao vivo e avaliações
    sessoes = carregar_marcas(slug)
    marcas = [m for s in sessoes for m in s.get("marcas", [])]
    for m in marcas:
        li = next((x for x in linhas if x["s"] - 1 <= m.get("tl", m.get("t", 0)) <= x["e"] + 1), None)
        m["linha"] = li["texto"] if li else None
    aval = eventos(slug, {"avaliacao"}, 200)
    lat = [e["latencia_s"] for e in aval if e.get("latencia_s") is not None]
    desv = [e["desvio_ritmo_s"] for e in aval if e.get("desvio_ritmo_s") is not None]

    # ---- diagnóstico em linguagem natural
    ruins = [x for x in linhas if x["status"] == "ruim"]
    susp = [x for x in linhas if x["status"] == "suspeita"]
    nota = 100 * (0.45 * pal_com_voz + 0.25 * voz_com_letra + 0.30 * (1 - (len(ruins) + 0.4 * len(susp)) / max(1, len(linhas))))
    nota -= min(25, abs(lag) * 1000 / FPS / 40) + min(20, abs(inclinacao) / 25) + min(25, 6 * len(sem_letra))
    nota = int(max(0, min(100, round(nota))))
    probs = []
    lag_ms = int(lag * 1000 / FPS)
    if abs(lag_ms) >= 120 and corr_lag - corr0 > 0.02:
        probs.append({"gravidade": "alta" if abs(lag_ms) > 300 else "media", "tipo": "deslocamento",
                      "texto": f"A letra inteira está {abs(lag_ms)} ms {'adiantada' if lag_ms > 0 else 'atrasada'} em relação à voz.",
                      "acao": f"Use 'Aplicar correção de {lag_ms:+d} ms' abaixo.", "ms": lag_ms})
    if abs(inclinacao) >= 80 and len(deriva) >= 3:
        pior = max(deriva, key=lambda d: abs(d["lag_ms"]))
        probs.append({"gravidade": "alta", "tipo": "deriva",
                      "texto": f"A sincronia vai se perdendo ao longo da música (~{abs(int(inclinacao))} ms por minuto); pior ponto perto de {_fmt(pior['t'])}.",
                      "acao": "Geralmente é linha faltando ou sobrando na letra. Confira a letra oficial nesse trecho e realinhe."})
    if sem_letra:
        ini = ", ".join(_fmt(x["s"]) for x in sem_letra[:5])
        probs.append({"gravidade": "alta" if len(sem_letra) > 2 else "media", "tipo": "voz_sem_letra",
                      "texto": f"{len(sem_letra)} trecho(s) cantado(s) sem letra correspondente (em {ini}).",
                      "acao": "Provável refrão repetido que não está na letra colada, ou coro/backing vocal. Cole a letra com TODAS as repetições."})
    if len(ruins) + len(susp) > 0.25 * max(1, len(linhas)):
        probs.append({"gravidade": "media", "tipo": "linhas", "texto": f"{len(ruins)} linha(s) fora de sincronia e {len(susp)} suspeita(s).",
                      "acao": "Veja a tabela abaixo; clique numa linha para ouvi-la e ajuste com ⏱ no editor."})
    fonte = leg.get("fonte", "?")
    if fonte == "whisper":
        probs.append({"gravidade": "media", "tipo": "fonte", "texto": "A legenda veio da transcrição automática (Whisper), sem letra oficial.",
                      "acao": "Busque ou cole a letra oficial e use 'Alinhar letra ao vocal' — o alinhamento forçado é bem mais preciso."})
    if not ("midi_todas" in f.files):
        probs.append({"gravidade": "baixa", "tipo": "referencia", "texto": "Referência melódica antiga (sem máscara de todas as vozes).",
                      "acao": "Abra uma aula com esta música ou use 'Isolar voz principal' para refazer a referência."})
    if len(lat) >= 2 and abs(float(np.median(lat))) > 0.25:
        probs.append({"gravidade": "media", "tipo": "latencia", "texto": f"Nas suas avaliações você entra em média {float(np.median(lat)) * 1000:.0f} ms atrasado.",
                      "acao": "Se a letra parece atrasada para você, ajuste 'Sincronia da letra' ou verifique o fone (Bluetooth adiciona ~200 ms)."})
    if marcas:
        probs.append({"gravidade": "media", "tipo": "marcas", "texto": f"Você marcou {len(marcas)} momento(s) fora de sincronia ao cantar.",
                      "acao": "Os pontos marcados aparecem no gráfico e na lista abaixo."})
    if not probs:
        probs.append({"gravidade": "ok", "tipo": "ok", "texto": "Nenhum problema relevante de sincronia detectado.", "acao": ""})

    rel = {
        "slug": slug, "titulo": meta.get("titulo"), "artista": meta.get("artista"), "gerado": datetime.now().isoformat(timespec="seconds"),
        "nota_sincronia": nota, "fonte_legenda": fonte, "idioma": leg.get("idioma"), "refinada": leg.get("refinada"),
        "letra_verificada": meta.get("letra_verificada", False), "duracao": meta.get("duracao"),
        "metricas": {"palavras_com_voz_pct": round(pal_com_voz * 100, 1), "voz_coberta_pela_letra_pct": round(voz_com_letra * 100, 1),
                     "deslocamento_global_ms": lag_ms, "correlacao_no_deslocamento": round(corr_lag, 3), "correlacao_sem_deslocar": round(corr0, 3),
                     "deriva_ms_por_min": round(inclinacao, 1), "linhas": len(linhas), "linhas_ruins": len(ruins), "linhas_suspeitas": len(susp),
                     "trechos_voz_sem_letra": len(sem_letra), "avaliacoes": len(aval),
                     "latencia_mediana_cantor_s": round(float(np.median(lat)), 3) if lat else None,
                     "desvio_ritmo_mediano_s": round(float(np.median(desv)), 3) if desv else None},
        "problemas": probs, "deriva": deriva, "linhas": linhas, "voz_sem_letra": sem_letra,
        "marcas": marcas[-100:], "sessoes": [{k: v for k, v in s.items() if k != "marcas"} for s in sessoes[-10:]],
        "pipeline": meta.get("pipeline", {}), "alinhamento": leg.get("diag", {}),
        "linha_do_tempo": {"fps": 10, "voz": "".join("1" if V[i:i + 5].any() else "0" for i in range(0, n, 5)),
                           "letra": "".join("1" if W[i:i + 5].any() else "0" for i in range(0, n, 5))},
    }
    p = _arq(slug, "sincronia.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(_py(rel), ensure_ascii=False, indent=1), encoding="utf-8")
    evento("diagnostico", slug, nota=nota, **{k: v for k, v in rel["metricas"].items() if k in (
        "deslocamento_global_ms", "deriva_ms_por_min", "linhas_ruins", "linhas_suspeitas", "trechos_voz_sem_letra")})
    return _py(rel)


def deslocar(slug, ms: int) -> int:
    """Corrige um deslocamento constante: move todas as linhas e palavras ms milissegundos."""
    leg = bib.carregar_legenda(slug)
    d = ms / 1000.0
    for l in leg["linhas"]:
        l["s"] = round(max(0.0, l["s"] + d), 2)
        l["e"] = round(max(l["s"] + 0.05, l["e"] + d), 2)
        for w in l.get("palavras") or []:
            w["s"] = round(max(0.0, w["s"] + d), 2)
            w["e"] = round(max(w["s"] + 0.05, w["e"] + d), 2)
    leg.setdefault("ajustes", []).append({"data": datetime.now().isoformat(timespec="seconds"), "deslocamento_ms": ms})
    bib.salvar_legenda(slug, leg, bib.carregar_meta(slug).get("titulo", ""))
    evento("correcao_deslocamento", slug, ms=ms)
    return len(leg["linhas"])


def _cauda(arq: Path, linhas=4000) -> str:
    if not arq.exists():
        return ""
    with open(arq, encoding="utf-8", errors="replace") as f:
        return "".join(deque(f, maxlen=linhas))


def pacote(slug: str = "") -> Path:
    """Zip para análise: relatórios, legenda, letra, marcações, eventos e o final do log (sem áudio)."""
    destino = config.TMP / f"diagnostico_{slug or 'geral'}_{int(time.time())}.zip"
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ambiente.json", json.dumps(ambiente(), ensure_ascii=False, indent=1))
        z.writestr("log_final.txt", _cauda(ARQ_LOG))
        slugs = [slug] if slug else [m["slug"] for m in bib.listar()]
        for s in slugs:
            try:
                rel = analisar_sincronia(s)
            except Exception as e:
                rel = {"erro": str(e)}
            pasta = s.replace(bib.SEP, "/")
            z.writestr(f"{pasta}/sincronia.json", json.dumps(rel, ensure_ascii=False, indent=1))
            c = bib.caminhos(s)
            meta = bib.carregar_meta(s)
            meta.pop("peaks", None)
            z.writestr(f"{pasta}/meta.json", json.dumps(meta, ensure_ascii=False, indent=1))
            for chave in ("legenda", "lrc", "letra"):
                if c[chave].exists():
                    z.write(c[chave], f"{pasta}/{c[chave].name}")
            if _arq(s, "marcas.json").exists():
                z.write(_arq(s, "marcas.json"), f"{pasta}/marcas.json")
            ev = eventos(s)
            z.writestr(f"{pasta}/eventos.jsonl", "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in ev))
    return destino


def geral() -> list:
    out = []
    for m in bib.listar():
        p = _arq(m["slug"], "sincronia.json")
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            r = None
        out.append({"slug": m["slug"], "artista": m["artista"], "titulo": m["titulo"],
                    "nota": r.get("nota_sincronia") if r else None, "fonte": r.get("fonte_legenda") if r else None,
                    "deslocamento_ms": r["metricas"]["deslocamento_global_ms"] if r else None,
                    "ruins": r["metricas"]["linhas_ruins"] if r else None, "gerado": r.get("gerado") if r else None,
                    "marcas": len(r.get("marcas", [])) if r else 0})
    return out
