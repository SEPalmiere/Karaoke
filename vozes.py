"""Palmiere_Karaoke — classifica cada palavra da legenda como 1ª voz (p), 2ª voz (s) ou as duas juntas (ps).

Pistas usadas, nesta ordem de força:
1. Texto entre parênteses na letra oficial: convenção de backing vocal ("(more, more, more)").
2. Energia da voz principal × segunda voz (já separadas pelo modelo de karaokê) no intervalo da palavra.
Sem a segunda voz separada, tudo fica como 1ª voz."""
import re

import numpy as np
import soundfile as sf

import biblioteca as bib

FPS = 50
VERSAO = 1


def _energia_db(path, n_quadros):
    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    y = y.mean(axis=1)
    hop = sr / FPS
    n = min(n_quadros, int(len(y) // hop))
    idx = (np.arange(n) * hop).astype(int)
    tam = int(hop)
    quad = np.stack([y[i:i + tam] for i in idx]) if n else np.zeros((0, tam))
    rms = np.sqrt((quad ** 2).mean(axis=1) + 1e-12)
    db = np.full(n_quadros, -120.0, np.float32)
    db[:n] = 20 * np.log10(rms + 1e-6)
    return db


def _ativo(db):
    gate = max(np.percentile(db, 95) - 25.0, -55.0)
    return db > gate


def _parenteses(linhas):
    """Marca palavras que estão dentro de (…) na letra, mesmo atravessando várias palavras."""
    marcas = []
    dentro = False
    for l in linhas:
        m = []
        for w in l.get("palavras") or []:
            t = w["w"]
            abre = t.count("(") + t.count("[") + t.count("（")          # inclui parênteses japoneses
            fecha = t.count(")") + t.count("]") + t.count("）")
            inicio = dentro or abre > 0
            m.append(bool(inicio))
            dentro = (dentro or abre > 0) and not (fecha > 0 and fecha >= abre)
        marcas.append(m)
        dentro = False                              # parênteses não atravessam linhas
    return marcas


def classificar(slug, leg=None, salvar=True) -> dict:
    c = bib.caminhos(slug)
    leg = leg if leg is not None else bib.carregar_legenda(slug)
    L = leg.get("linhas", [])
    tem_segunda = c["segunda"].exists() and c["principal"].exists()
    par = _parenteses(L)
    if tem_segunda:
        f = np.load(c["pitch"])
        n = len(f["db"])
        dbp = _energia_db(c["principal"], n)
        dbs = _energia_db(c["segunda"], n)
        ap, as_ = _ativo(dbp), _ativo(dbs)
    cont = {"p": 0, "s": 0, "ps": 0}
    for li, l in enumerate(L):
        ws = l.get("palavras") or []
        for wi, w in enumerate(ws):
            v = "p"
            if tem_segunda:
                a, b = int(w["s"] * FPS), max(int(w["s"] * FPS) + 1, int(w["e"] * FPS))
                fp, fs = float(ap[a:b].mean()) if b > a else 0.0, float(as_[a:b].mean()) if b > a else 0.0
                ep, es = float(np.median(dbp[a:b])) if b > a else -120.0, float(np.median(dbs[a:b])) if b > a else -120.0
                if fs >= 0.35 and fp >= 0.35 and abs(ep - es) <= 8:
                    v = "ps"
                elif fs >= 0.35 and (fp < 0.25 or es > ep + 6):
                    v = "s"
            if par[li][wi]:
                v = "s" if v == "p" else v          # parênteses = backing vocal (a não ser que soem juntas)
            w["v"] = v
            cont[v] += 1
        if ws:                                      # suaviza: palavra isolada diferente do resto da linha
            vs = [w["v"] for w in ws]
            for i in range(1, len(vs) - 1):
                if vs[i] != vs[i - 1] and vs[i - 1] == vs[i + 1] and not par[li][i]:
                    ws[i]["v"] = vs[i - 1]
            vs = [w["v"] for w in ws]
            l["v"] = max(set(vs), key=vs.count)
    total = max(1, sum(cont.values()))
    leg["vozes"] = {"versao": VERSAO, "segunda_separada": tem_segunda,
                    "pct": {k: round(100 * v / total) for k, v in cont.items()},
                    "tem_segunda": tem_segunda and (cont["s"] + cont["ps"]) > 0 or any(any(m) for m in par)}
    if salvar:
        bib.salvar_legenda(slug, leg, bib.carregar_meta(slug).get("titulo", ""))
    return leg


def precisa(leg) -> bool:
    return (leg.get("vozes") or {}).get("versao") != VERSAO


_LIMPA = re.compile(r"[\(\)\[\]（）]")


def texto_limpo(t: str) -> str:
    """Remove os parênteses na exibição (a cor já indica a 2ª voz)."""
    return _LIMPA.sub("", t).strip()
