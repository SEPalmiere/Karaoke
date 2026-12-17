"""Palmiere_Karaoke — alinhamento forçado letra ↔ vocal (CTC com MMS_FA do torchaudio).

Recebe a letra oficial colada pelo usuário e descobre o tempo exato de cada palavra no vocal
separado. O texto exibido é sempre o da letra oficial; o áudio só define os tempos.
"""
import gc
import re
import unicodedata

import numpy as np

SR = 16000
STRIDE = 320            # passo do wav2vec2 = 20 ms
RATIO = STRIDE / SR

_LINK = re.compile(r"\[([^\[\]]*)\]\((?:https?://)?[^)]*\)")


# ---------------------------------------------------------------- limpeza
def limpar_letra(txt: str) -> str:
    """Remove links markdown, cabeçalhos [Chorus], blocos 'You might also like' e lixo de sites de letras."""
    txt = (txt or "").replace("\r", "")
    for _ in range(3):
        txt = _LINK.sub(r"\1", txt)
    out, pular, primeira = [], False, True
    for raw in txt.split("\n"):
        l = re.sub(r"\d*Embed$", "", raw.strip()).strip()
        if re.match(r"^you might also like", l, re.I):
            pular = True
            continue
        if not l or (l.startswith("[") and l.endswith("]")) or (l.startswith("(") and l.endswith(")") and len(l) < 25 and ":" in l):
            pular = False
            out.append("")
            continue
        if pular:
            continue
        if primeira and (re.search(r"\d+\s*Contributors", l, re.I) or l.lower().endswith("lyrics")):
            primeira = False
            continue
        primeira = False
        out.append(l)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def detectar_idioma(letra: str) -> str:
    import idiomas
    return idiomas.detectar(letra)


def _norm(w, lang, vocab):
    """Palavra → só as letras que o MMS_FA conhece (a–z e '). Números viram extenso no idioma da música."""
    import idiomas

    def num(m):
        try:
            from num2words import num2words
            return num2words(int(m.group()), lang=idiomas.IDIOMAS.get(lang, {}).get("num2words", "en"))
        except Exception:
            return ""

    s = idiomas.latinizar(re.sub(r"\d+", num, idiomas.latinizar(w)))
    return "".join(c for c in s if c in vocab)


# ---------------------------------------------------------------- alinhamento
def alinhar(vocal_path, letra: str, lang: str = "en", voz=None) -> dict:
    """voz: máscara (50 fps) dos quadros com canto real. Fora dela as palavras ficam proibidas,
    o que impede o alinhador de 'gastar' a letra na introdução ou em solos com vazamento."""
    import librosa
    import torch
    import torchaudio

    import time as _time
    t0 = _time.perf_counter()
    texto = limpar_letra(letra)
    linhas_txt = [l.strip() for l in texto.split("\n") if l.strip()]
    if not linhas_txt:
        raise ValueError("A letra está vazia depois da limpeza.")

    bundle = torchaudio.pipelines.MMS_FA
    import config

    dev = "cuda" if config.usar_gpu() else "cpu"
    model = bundle.get_model(with_star=False).to(dev).eval()
    dic = bundle.get_dict(star=None)
    vocab = {k for k in dic if len(k) == 1 and k != "-"}

    y, _ = librosa.load(str(vocal_path), sr=SR, mono=True)
    wav = torch.from_numpy(y)[None]
    N, CH, CTX = wav.shape[1], 20 * SR, 2 * SR
    partes = []
    try:
        with torch.inference_mode():
            for st in range(0, N, CH):          # emissões em blocos de 20 s com 2 s de contexto
                a, b = max(0, st - CTX), min(N, st + CH + CTX)
                em, _ = model(wav[:, a:b].to(dev))
                em = em[0].float().cpu()
                i0 = (st - a) // STRIDE
                partes.append(em[i0: i0 + min(CH, N - st) // STRIDE])
        emission = torch.cat(partes)
    finally:
        del model
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    import idiomas

    # (linha, palavra exibida, texto normalizado para o alinhador, romaji p/ japonês)
    palavras = [(li, ex, _norm(al, lang, vocab), rom) for li, l in enumerate(linhas_txt) for ex, al, rom in idiomas.palavras(l, lang)]
    n_tok = sum(len(p[2]) for p in palavras)

    # ---- trava o alinhamento nos trechos com voz real
    if voz is None:
        import analise
        f = analise.analisar_arquivo(vocal_path)
        voz = mascara_voz(f["midi"], f["db"])
    from scipy.ndimage import binary_dilation
    T = emission.shape[0]
    m = np.zeros(T, bool)
    v = np.asarray(voz, bool)[:T]
    m[:len(v)] = v
    m = binary_dilation(m, structure=np.ones(17, bool))        # ±160 ms para consoantes e respirações
    mascara_aplicada = bool(m.sum() > 1.5 * n_tok)
    voz_pct = round(float(np.asarray(voz, bool).mean()) * 100, 1)
    if mascara_aplicada:
        em = emission.clone()
        fora = torch.from_numpy(~m)
        em[fora] = -1e4
        em[fora, 0] = 0.0                                     # índice 0 = blank do CTC
        emission = em
    else:
        print("[alinhamento] pouca voz detectada; alinhando sem máscara.")
    alvo = [p for p in palavras if p[2]]
    if not alvo:
        raise ValueError("Nenhuma palavra alinhável na letra.")
    tokens = [[dic[c] for c in p[2]] for p in alvo]
    if sum(map(len, tokens)) >= emission.shape[0]:
        raise ValueError("A letra é longa demais para a duração do áudio.")
    spans = bundle.get_aligner()(emission, tokens)

    res, k = [], 0
    for p in palavras:
        if p[2]:
            sp = spans[k]
            k += 1
            res.append([sp[0].start * RATIO, sp[-1].end * RATIO, float(np.mean([t.score for t in sp]))])
        else:
            res.append(None)
    for i, r in enumerate(res):  # palavras sem letras (ex.: "—") herdam o tempo vizinho
        if r is None:
            ant = next((res[j] for j in range(i - 1, -1, -1) if res[j]), None)
            prox = next((res[j] for j in range(i + 1, len(res)) if res[j]), None)
            t = ant[1] if ant else (prox[0] if prox else 0.0)
            res[i] = [t, t, 0.0]
    # CTC marca só o início das sílabas: estende o fim da palavra até a próxima (notas sustentadas)
    for i in range(len(res)):
        prox = res[i + 1][0] if i + 1 < len(res) else res[i][1] + 1.0
        gap = prox - res[i][1]
        res[i][1] = prox - 0.02 if gap < 1.0 else min(prox - 0.02, res[i][1] + 0.6)

    linhas = []
    for li, txt in enumerate(linhas_txt):
        idx = [i for i, p in enumerate(palavras) if p[0] == li]
        if not idx:
            continue
        ws = [{"w": palavras[i][1], "s": round(res[i][0], 2), "e": round(max(res[i][1], res[i][0] + 0.05), 2),
               "c": round(res[i][2], 2), **({"r": palavras[i][3]} if palavras[i][3] else {})} for i in idx]
        conf = float(np.mean([res[i][2] for i in idx]))
        linhas.append({"s": ws[0]["s"], "e": ws[-1]["e"], "texto": txt, "palavras": ws, "confianca": round(conf, 2)})
    scores = np.array([r[2] for r in res], float)
    diag = {"metodo": "MMS_FA (CTC)", "dispositivo": dev, "mascara_aplicada": mascara_aplicada, "voz_pct": voz_pct,
            "palavras": len(palavras), "palavras_sem_letras_validas": sum(1 for p in palavras if not p[2]),
            "tokens": n_tok, "quadros_audio": int(T), "tokens_por_quadro": round(n_tok / max(1, T), 3),
            "score_medio": round(float(scores.mean()), 3) if len(scores) else None,
            "palavras_score_baixo": int((scores < 0.1).sum()), "tempo_s": round(_time.perf_counter() - t0, 1)}
    print("[alinhamento]", diag)
    return {"idioma": lang, "linhas": linhas, "fonte": "letra_alinhada", "letra": texto, "diag": diag}


# ---------------------------------------------------------------- refinamento pelo vocal real
def refinar(leg: dict, midi, db, fps: int = 50) -> dict:
    """Ajusta cada palavra para começar e terminar onde o cantor realmente está cantando.

    Usa a melodia (quadros com pitch) e a energia do vocal separado: o início da palavra é
    empurrado para o primeiro quadro com voz e o fim é recolhido até o último quadro com voz.
    """
    from scipy.ndimage import binary_closing

    midi, db = np.asarray(midi, float), np.asarray(db, float)
    n = len(midi)
    if n == 0:
        return leg
    ativo = mascara_voz(midi, db)
    folga = 0.04  # consoante inicial antes da vogal
    for l in leg.get("linhas", []):
        ws = l.get("palavras") or []
        for i, w in enumerate(ws):
            s0, e0 = float(w["s"]), float(w["e"])
            a = max(0, int(s0 * fps))
            lim = min(n, max(int(e0 * fps) + 1, a + int(0.8 * fps)))
            if i + 1 < len(ws):
                lim = min(lim, int(float(ws[i + 1]["e"]) * fps) + 1)
            seg = ativo[a:lim]
            if seg.any():
                k = int(np.argmax(seg))
                if k > 0:
                    s0 = max(s0, (a + k) / fps - folga)
            if i + 1 < len(ws):                      # nunca invade a próxima palavra
                s0 = min(s0, float(ws[i + 1]["s"]) - 0.05) if float(ws[i + 1]["s"]) > w["s"] else s0
            # fim = fim do trecho cantado contínuo que começa na palavra (pausas > 140 ms encerram)
            a2, b2 = int(s0 * fps), min(n, int(max(e0, s0 + 0.1) * fps) + 1)
            seg2 = ativo[a2:b2]
            if seg2.any():
                j = int(np.argmax(seg2))
                ult, buraco = j, 0
                for k in range(j + 1, len(seg2)):
                    if seg2[k]:
                        ult, buraco = k, 0
                    else:
                        buraco += 1
                        if buraco > 7:
                            break
                e0 = min(e0, (a2 + ult + 1) / fps + folga)
            w["s"] = round(s0, 2)
            w["e"] = round(max(e0, s0 + 0.12), 2)
            if i > 0 and ws[i - 1]["e"] > w["s"]:
                ws[i - 1]["e"] = round(max(ws[i - 1]["s"] + 0.05, w["s"] - 0.02), 2)
        if ws:
            l["s"], l["e"] = ws[0]["s"], max(x["e"] for x in ws)
    _encaixar_na_voz(leg, ativo, fps, folga)
    leg["refinada"] = VERSAO_REFINO
    return leg


def _encaixar_na_voz(leg, ativo, fps, folga):
    """Garante que nenhuma palavra/linha apareça onde ninguém canta:
    1) palavra sem voz no seu intervalo → vai para o trecho cantado livre mais próximo (ou cola na vizinha);
    2) primeira palavra da linha começa no início real do trecho cantado;
    3) linha com pausa ≥ 2,5 s entre duas palavras (ex.: solo de guitarra no meio) é dividida em duas."""
    import idiomas

    n = len(ativo)
    d = np.diff(np.concatenate([[0], ativo.astype(np.int8), [0]]))
    runs = list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))
    linhas = [l for l in leg.get("linhas", []) if l.get("palavras")]
    flat = [w for l in linhas for w in l["palavras"]]
    movidas = 0
    for i, w in enumerate(flat):                                   # 1) palavras em silêncio
        a, b = max(0, int(w["s"] * fps)), min(n, int(w["e"] * fps) + 1)
        if ativo[a:b].any():
            w.pop("sv", None)
            continue
        lo = flat[i - 1]["e"] if i else 0.0
        hi = flat[i + 1]["s"] if i + 1 < len(flat) else n / fps
        centro = (w["s"] + w["e"]) / 2
        cands = [(ra, rb) for ra, rb in runs if rb / fps > lo + 0.1 and ra / fps < hi - 0.1] if hi > lo else []
        dist = lambda r: 0 if r[0] / fps <= centro <= r[1] / fps else min(abs(r[0] / fps - centro), abs(r[1] / fps - centro))
        cands = [r for r in cands if dist(r) <= 4.0]
        if cands:
            ra, rb = min(cands, key=dist)
            w["s"] = round(max(lo + 0.02, ra / fps - folga), 2)
            w["e"] = round(max(w["s"] + 0.12, min(hi - 0.02, rb / fps + folga)), 2)
            w.pop("sv", None)
        else:                                                      # nenhum canto livre por perto: cola na palavra vizinha mais próxima
            dur = min(0.3, max(0.12, w["e"] - w["s"]))
            antes, depois = (centro - lo if i else 1e9), (hi - centro if i + 1 < len(flat) else 1e9)
            if antes <= depois:
                w["s"], w["e"] = round(lo + 0.02, 2), round(lo + 0.02 + dur, 2)
            else:
                w["s"], w["e"] = round(max(0.0, hi - 0.02 - dur), 2), round(hi - 0.02, 2)
            w["sv"] = True
        movidas += 1
    novas = []
    for l in linhas:
        ws = sorted(l["palavras"], key=lambda w: w["s"])
        grupos, cur = [], [ws[0]]
        for w in ws[1:]:                                           # 3) divide a linha nas pausas longas
            if w["s"] - cur[-1]["e"] >= 2.5:
                grupos.append(cur)
                cur = []
            cur.append(w)
        grupos.append(cur)
        for g in grupos:
            nl = dict(l) if len(grupos) == 1 else {k: v for k, v in l.items() if k not in ("texto", "palavras")}
            nl["palavras"] = g
            if len(grupos) > 1:
                nl["texto"] = idiomas.juntar([w["w"] for w in g], leg.get("idioma") or "en")
            nl["s"], nl["e"] = g[0]["s"], max(w["e"] for w in g)
            novas.append(nl)
    novas.sort(key=lambda l: l["s"])
    for i, l in enumerate(novas):                                  # 2) entrada da linha = início real do canto
        w = l["palavras"][0]
        a = int(w["s"] * fps)
        if 0 <= a < n and ativo[a]:
            ra = a
            while ra > 0 and ativo[ra - 1]:
                ra -= 1
            ant = novas[i - 1]["e"] if i else 0.0
            ini = ra / fps - folga
            if ini > ant + 0.05 and 0 < w["s"] - ini <= 0.6:
                w["s"] = round(ini, 2)
                l["s"] = w["s"]
    sem = [l for l in leg.get("linhas", []) if not l.get("palavras")]
    leg["linhas"] = sorted(novas + sem, key=lambda l: l["s"])
    leg.setdefault("diag", {}).update(palavras_reposicionadas=movidas, linhas_divididas=len(novas) - len(linhas))


VERSAO_REFINO = 4


def mascara_voz(midi, db, min_run=6):
    """Quadros onde o cantor está de fato cantando: com melodia, energia alta e duração mínima.

    Descarta 'pontinhos' isolados de vazamento de guitarra/teclado no vocal separado."""
    from scipy.ndimage import binary_closing

    midi, db = np.asarray(midi, float), np.asarray(db, float)
    gate = max(np.percentile(db, 95) - 25.0, -55.0)
    m = np.isfinite(midi) & (db > gate)
    m = binary_closing(m, structure=np.ones(5, bool))        # fecha buracos de até 60 ms
    d = np.diff(np.concatenate([[0], m.astype(np.int8), [0]]))
    for a, b in zip(np.where(d == 1)[0], np.where(d == -1)[0]):
        if b - a < min_run:                                   # trechos < 120 ms = ruído
            m[a:b] = False
    return m
