"""Palmiere_Karaoke — correção de legenda usando uma legenda existente como BASE DE TEMPO.

Ideia: a transcrição automática (Whisper) costuma errar o TEXTO, mas acerta QUANDO cada coisa é cantada.
A letra correta (digitada/colada pelo usuário) é casada palavra a palavra com a legenda-base; as palavras que
casam herdam o tempo da base (âncoras) e as demais são distribuídas, entre duas âncoras, só nos instantes em
que há voz. O alinhamento forçado (CTC) continua sendo usado; a base serve para conferir e consertar os
trechos em que ele escorregou."""
import difflib
import json
import re

import numpy as np

import biblioteca as bib
import idiomas

FPS = 50
_TS = re.compile(r"^\[(\d+):(\d+(?:\.\d+)?)\](.*)$")
_TAG = re.compile(r"^\[[a-z]{2,3}:.*\]$", re.I)


def _n(t) -> str:
    return re.sub(r"[^a-z0-9]", "", idiomas.latinizar(t or ""))


# ---------------------------------------------------------------- casar palavras novas × base
def casar(A: list, B: list) -> list:
    """Para cada palavra de A, o índice da palavra correspondente em B (ou None). Mantém a ordem."""
    A = [a or f"\0a{i}" for i, a in enumerate(A)]
    B = [b or f"\0b{i}" for i, b in enumerate(B)]
    m = [None] * len(A)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, A, B, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                m[i1 + k] = j1 + k
        elif tag == "replace" and (i2 - i1) * (j2 - j1) <= 20000:      # palavras parecidas (erro de transcrição)
            na, nb = i2 - i1, j2 - j1
            sim = np.zeros((na, nb))
            for x in range(na):
                a = A[i1 + x]
                for y in range(nb):
                    b = B[j1 + y]
                    if a[0] == b[0] or a[-1] == b[-1] or a in b or b in a:
                        r = difflib.SequenceMatcher(None, a, b).ratio()
                        if r >= 0.6:
                            sim[x, y] = r
            S = np.zeros((na + 1, nb + 1))
            for x in range(na):
                for y in range(nb):
                    S[x + 1, y + 1] = max(S[x, y + 1], S[x + 1, y], S[x, y] + sim[x, y] if sim[x, y] else 0)
            x, y = na, nb
            while x > 0 and y > 0:
                if sim[x - 1, y - 1] and S[x, y] == S[x - 1, y - 1] + sim[x - 1, y - 1]:
                    m[i1 + x - 1] = j1 + y - 1
                    x, y = x - 1, y - 1
                elif S[x, y] == S[x - 1, y]:
                    x -= 1
                else:
                    y -= 1
    return m


def _preencher(res, i, j, a, b, pesos, ativo):
    """Distribui as palavras i..j-1 (sem âncora) na janela [a, b], só onde há voz; sem voz → divisão uniforme."""
    k = j - i
    b = max(b, a + 0.06 * k)
    fa, fb = max(0, int(a * FPS) + 1), min(len(ativo), int(b * FPS))
    idx = np.where(ativo[fa:fb])[0] + fa if fb > fa else np.array([], int)
    w = np.array(pesos[i:j], float)
    cortes = np.concatenate([[0], np.cumsum(w) / w.sum()])
    if len(idx) >= 4 * k:
        for q in range(k):
            c0, c1 = int(cortes[q] * len(idx)), max(int(cortes[q] * len(idx)) + 1, int(cortes[q + 1] * len(idx)))
            res[i + q] = [float(idx[c0]) / FPS, float(idx[min(c1, len(idx)) - 1] + 1) / FPS]
    else:
        for q in range(k):
            s = float(a + 0.02 + cortes[q] * (b - a - 0.04))
            res[i + q] = [s, float(min(a + 0.02 + cortes[q + 1] * (b - a - 0.04), s + 0.8))]


def tempos_por_base(normas: list, base: list, t0: float, t1: float, ativo) -> tuple:
    """normas: palavras novas normalizadas. base: [{'s','e','n'}] em ordem de tempo. → ([[s,e]…], [ancorada?…])"""
    n = len(normas)
    res, anc = [None] * n, [False] * n
    ult = -1e9
    for i, j in enumerate(casar(normas, [b["n"] for b in base])):
        if j is not None and base[j]["s"] >= ult - 0.01:               # âncoras sempre em ordem crescente de tempo
            res[i], anc[i] = [float(base[j]["s"]), float(base[j]["e"])], True
            ult = base[j]["s"]
    pesos = [len(x) + 1 for x in normas]
    i = 0
    while i < n:
        if res[i] is not None:
            i += 1
            continue
        j = i
        while j < n and res[j] is None:
            j += 1
        k = j - i
        a = res[i - 1][1] if i > 0 else None
        b = res[j][0] if j < n else None
        if a is None and b is None:
            a, b = t0, t1
        elif a is None:
            a = max(t0, b - (1.5 + 0.7 * k))
        elif b is None:
            b = min(max(t1, a + 0.1 * k), a + (1.5 + 0.7 * k))
        _preencher(res, i, j, a, b, pesos, ativo)
        i = j
    for i in range(1, n):                                               # nunca volta no tempo
        if res[i][0] < res[i - 1][0]:
            res[i][0] = res[i - 1][0] + 0.02
        res[i][1] = max(res[i][1], res[i][0] + 0.08)
    return res, anc


def _base_flat(linhas) -> list:
    out = []
    for l in linhas or []:
        for w in l.get("palavras") or [{"w": l.get("texto", ""), "s": l["s"], "e": l["e"]}]:
            out.append({"s": float(w["s"]), "e": float(w["e"]), "n": _n(w.get("r") or w["w"])})
    out.sort(key=lambda w: w["s"])
    return out


def legenda_por_base(letra: str, base_linhas: list, lang: str, ativo, dur: float) -> dict:
    """Monta a legenda da letra correta usando só os tempos da legenda-base."""
    import alinhamento

    texto = alinhamento.limpar_letra(letra)
    linhas_txt = [l.strip() for l in texto.split("\n") if l.strip()]
    pal = [(li, ex, _n(al), rom) for li, l in enumerate(linhas_txt) for ex, al, rom in idiomas.palavras(l, lang)]
    if not pal:
        raise ValueError("A letra está vazia depois da limpeza.")
    res, anc = tempos_por_base([p[2] for p in pal], _base_flat(base_linhas), 0.0, dur, ativo)
    linhas = []
    for li, txt in enumerate(linhas_txt):
        ws = [{"w": pal[i][1], "s": round(res[i][0], 2), "e": round(res[i][1], 2), "anc": anc[i],
               **({"r": pal[i][3]} if pal[i][3] else {})} for i in range(len(pal)) if pal[i][0] == li]
        if ws:
            linhas.append({"s": ws[0]["s"], "e": max(w["e"] for w in ws), "texto": txt, "palavras": ws})
    pct = round(100 * sum(anc) / len(anc))
    return {"idioma": lang, "linhas": linhas, "fonte": "letra_alinhada", "letra": texto,
            "diag": {"metodo": "base de tempo (transcrição)", "ancoras_pct": pct, "palavras": len(pal)}}


def _limpar_anc(leg):
    for l in leg["linhas"]:
        for w in l.get("palavras") or []:
            w.pop("anc", None)
    return leg


def combinar(ctc: dict, base: dict) -> dict:
    """Confere o alinhamento forçado (ctc) contra a legenda montada pela base e conserta onde eles divergem > 1 s."""
    if ctc is None:
        return _limpar_anc(base)
    A = [w for l in ctc["linhas"] for w in l["palavras"]]
    B = [w for l in base["linhas"] for w in l["palavras"]]
    anc = [bool(w.get("anc")) for w in B]
    n_anc = sum(anc)
    if len(A) != len(B):
        return ctc
    if n_anc < 0.25 * len(B):                                           # base parecida demais com nada: não confiável
        ctc.setdefault("diag", {}).update(base_ancoras_pct=round(100 * n_anc / len(B)), base_usada=False)
        return ctc
    dis = [anc[i] and abs(A[i]["s"] - B[i]["s"]) > 1.0 for i in range(len(A))]
    frac = sum(dis) / n_anc
    diag = dict(ctc.get("diag", {}), base_ancoras_pct=round(100 * n_anc / len(B)), divergencia_pct=round(100 * frac), base_usada=True)
    if frac > 0.5:                                                      # CTC escorregou na maior parte da música
        base["diag"] = dict(diag, metodo="base de tempo (CTC descartado)")
        return _limpar_anc(base)
    esq, E = None, [None] * len(A)
    for i in range(len(A)):
        if anc[i]:
            esq = dis[i]
        E[i] = esq
    dir_, D = None, [None] * len(A)
    for i in range(len(A) - 1, -1, -1):
        if anc[i]:
            dir_ = dis[i]
        D[i] = dir_
    trocadas = 0
    for i in range(len(A)):
        usar = dis[i] if anc[i] else ((E[i] is True and D[i] is not False) or (D[i] is True and E[i] is None))
        if not usar and i and A[i]["s"] < A[i - 1]["s"] - 0.02:
            usar = True
        if usar:
            A[i]["s"], A[i]["e"] = B[i]["s"], B[i]["e"]
            A[i].pop("c", None)
            trocadas += 1
    for l in ctc["linhas"]:
        l["s"], l["e"] = l["palavras"][0]["s"], max(w["e"] for w in l["palavras"])
    ctc["diag"] = dict(diag, palavras_corrigidas_pela_base=trocadas,
                       metodo="híbrido (CTC + base de tempo)" if trocadas else "CTC conferido pela base de tempo")
    return ctc


def ctc_ruim(leg) -> bool:
    d = (leg or {}).get("diag", {})
    if leg is None:
        return True
    sm, baixo, tot = d.get("score_medio"), d.get("palavras_score_baixo", 0), max(1, d.get("palavras", 1))
    return (sm is not None and sm < 0.2) or baixo / tot > 0.3


# ---------------------------------------------------------------- orquestração
def alinhar_inteligente(vocal_path, letra, lang, ativo, dur, base_linhas=None, transcrever=None, forcar_base=False, cb=None) -> tuple:
    """CTC + (quando existe ou é necessário) base de tempo. Retorna (legenda, base_linhas_usada_ou_None).
    transcrever: função sem argumentos que devolve uma transcrição Whisper (usada só se preciso)."""
    import alinhamento

    ctc, erro = None, ""
    try:
        ctc = alinhamento.alinhar(vocal_path, letra, lang, ativo)
    except Exception as e:
        print("[alinhamento] CTC falhou:", e)
        erro = str(e)
    if base_linhas is None and transcrever and (forcar_base or ctc_ruim(ctc)):
        if cb:
            cb("Conferindo os tempos com a transcrição automática…")
        try:
            base_linhas = transcrever()["linhas"]
        except Exception as e:
            print("[correção] transcrição de base falhou:", e)
    if base_linhas:
        leg = combinar(ctc, legenda_por_base(letra, base_linhas, lang, ativo, dur))
    elif ctc is not None:
        leg = ctc
    else:
        raise ValueError(f"Não foi possível alinhar a letra ({erro}).")
    return leg, base_linhas


def base_da_musica(slug):
    """Base de tempo salva (transcrição). Se a legenda atual é uma transcrição, ela vira a base."""
    c = bib.caminhos(slug)
    if c["base"].exists():
        try:
            return json.loads(c["base"].read_text(encoding="utf-8"))
        except Exception:
            pass
    try:
        leg = bib.carregar_legenda(slug)
    except Exception:
        return None
    if leg.get("fonte") == "whisper" and leg.get("linhas"):
        salvar_base(slug, leg["linhas"])
        return leg["linhas"]
    return None


def salvar_base(slug, linhas):
    c = bib.caminhos(slug)
    c["base"].parent.mkdir(parents=True, exist_ok=True)
    limpo = [{"s": l["s"], "e": l["e"], "texto": l.get("texto", ""),
              "palavras": [{k: w[k] for k in ("w", "s", "e", "r") if k in w} for w in l.get("palavras") or []]} for l in linhas]
    c["base"].write_text(json.dumps(limpo, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- edição manual no editor (.lrc)
def tem_tempos(texto: str) -> bool:
    return any(_TS.match(l.strip()) for l in (texto or "").splitlines())


def editar_lrc(texto: str, antigas: list, dur: float, lang: str, ativo) -> list:
    """Editor: linhas inalteradas ficam como estão; linhas com texto corrigido (ou novas, com ou sem [mm:ss])
    recebem os tempos das palavras antigas daquele trecho, usadas como base."""
    entradas = []
    for raw in (texto or "").splitlines():
        r = raw.strip()
        if not r or _TAG.match(r):
            continue
        m = _TS.match(r)
        if m:
            if m.group(3).strip():
                entradas.append([int(m.group(1)) * 60 + float(m.group(2)), m.group(3).strip()])
        else:
            entradas.append([None, r])
    velhas = {(round(l["s"], 2), l["texto"]): l for l in antigas}
    base = _base_flat(antigas)
    tempos = [e[0] for e in entradas]
    out, i = [], 0
    while i < len(entradas):
        s, txt = entradas[i]
        if s is not None and (round(s, 2), txt) in velhas:
            out.append(velhas[(round(s, 2), txt)])
            i += 1
            continue
        j = i + 1                                           # grupo = esta linha + as seguintes sem tempo
        while j < len(entradas) and entradas[j][0] is None:
            j += 1
        prox = next((t for t in tempos[j:] if t is not None), dur)
        ini = s if s is not None else (out[-1]["e"] if out else 0.0)
        prox = max(prox, ini + 0.3)
        pal = [(q, ex, _n(al), rom) for q in range(i, j) for ex, al, rom in idiomas.palavras(entradas[q][1], lang)]
        if pal:
            jan = [b for b in base if ini - 0.3 <= b["s"] < prox - 0.02]
            res, _ = tempos_por_base([p[2] for p in pal], jan, ini, prox - 0.05, ativo)
            if s is not None:
                res[0][0] = s                               # o tempo digitado pelo usuário manda
                res[0][1] = max(res[0][1], s + 0.08)
            for q in range(i, j):
                ws = [{"w": pal[k][1], "s": round(min(res[k][0], prox - 0.05), 2), "e": round(min(max(res[k][1], res[k][0] + 0.08), prox), 2),
                       **({"r": pal[k][3]} if pal[k][3] else {})} for k in range(len(pal)) if pal[k][0] == q]
                if ws:
                    out.append({"s": ws[0]["s"], "e": max(w["e"] for w in ws), "texto": entradas[q][1], "palavras": ws})
        i = j
    out.sort(key=lambda l: l["s"])
    return out
