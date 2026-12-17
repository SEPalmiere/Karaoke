"""Palmiere_Karaoke — análise acústica da voz: pitch, alinhamento, pontuação e diagnóstico."""
import warnings

import librosa
import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d

SR = 16000
HOP = 320
FPS = SR / HOP  # 50 quadros por segundo (20 ms)


# ---------------------------------------------------------------- extração
def _f0(y):
    """Pitch com torchcrepe na GPU; fallback para pyin (CPU)."""
    try:
        import torch
        import torchcrepe

        import config

        dev = "cuda" if config.usar_gpu() else "cpu"
        audio = torch.from_numpy(y.astype(np.float32))[None]
        with torch.no_grad():
            f0, per = torchcrepe.predict(
                audio, SR, HOP, 65.0, 1000.0,
                model="full" if dev == "cuda" else "tiny",
                batch_size=512, device=dev, return_periodicity=True, pad=True,
            )
            per = torchcrepe.filter.median(per, 3)
        f0, per = f0[0].cpu().numpy(), per[0].cpu().numpy()
        if dev == "cuda":
            torch.cuda.empty_cache()
        return f0, per
    except Exception as e:  # noqa
        print("[analise] torchcrepe indisponível, usando pyin:", e)
        f0, _, prob = librosa.pyin(y, fmin=65, fmax=1000, sr=SR, frame_length=1024, hop_length=HOP)
        return np.nan_to_num(f0, nan=0.0), np.nan_to_num(prob)


def extrair(y: np.ndarray) -> dict:
    """Retorna {'midi': notas (nan = sem voz), 'db': energia} a 50 fps."""
    y = np.asarray(y, dtype=np.float32)
    if len(y) < SR:
        y = np.pad(y, (0, SR - len(y)))
    f0, per = _f0(y)
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=HOP)[0]
    n = min(len(f0), len(per), len(rms))
    f0, per, rms = f0[:n], per[:n], rms[:n]
    db = 20 * np.log10(rms + 1e-6)
    gate = max(np.percentile(db, 95) - 30.0, -60.0)
    voz = (per > 0.40) & (db > gate) & (f0 > 0)
    voz = median_filter(voz.astype(np.uint8), size=5).astype(bool) & (f0 > 0)
    midi = np.full(n, np.nan, np.float32)
    midi[voz] = 69 + 12 * np.log2(f0[voz] / 440.0)
    return {"midi": midi, "db": db.astype(np.float32)}


def analisar_arquivo(path) -> dict:
    y, _ = librosa.load(str(path), sr=SR, mono=True)
    return extrair(y)


# ---------------------------------------------------------------- utilidades
def _runs(mask, min_len=1):
    m = np.concatenate([[0], mask.astype(np.int8), [0]])
    d = np.diff(m)
    ini, fim = np.where(d == 1)[0], np.where(d == -1)[0]
    return [(int(s), int(e)) for s, e in zip(ini, fim) if e - s >= min_len]


def _shift(a, L, fill):
    """out[t] = a[t+L]"""
    out = np.full(a.shape, fill, dtype=a.dtype)
    n = len(a)
    if L >= 0:
        if L < n:
            out[: n - L] = a[L:]
    else:
        L = -L
        if L < n:
            out[L:] = a[: n - L]
    return out


def _timescale(usr, taxa, n):
    """Converte quadros reais da gravação para o tempo da música (velocidade de treino)."""
    m, db = usr["midi"], usr["db"]
    idx = np.round(np.arange(n) / taxa).astype(int)
    ok = idx < len(m)
    mm = np.full(n, np.nan, np.float32)
    dd = np.full(n, -120.0, np.float32)
    mm[ok], dd[ok] = m[idx[ok]], db[idx[ok]]
    return {"midi": mm, "db": dd}


def _lag(rv, uv):
    """Atraso do microfone/fone (em quadros), via correlação da atividade vocal."""
    a = rv.astype(np.float32) - rv.mean()
    b = uv.astype(np.float32) - uv.mean()
    best, bestc = 0, 0.0
    for L in range(-10, 41):
        c = float(np.dot(a, _shift(b, L, 0.0)))
        if c > bestc:
            best, bestc = L, c
    return best


def _onsets(mask, min_run, min_gap):
    out, prev = [], -999
    for s, e in _runs(mask, 1):
        if e - s >= min_run and s - prev >= min_gap:
            out.append(s)
        prev = e
    return np.array(out, dtype=int)


def _nota(m):
    return librosa.midi_to_note(int(round(float(m))), unicode=False)


def _lista(a, nd=2):
    return [None if not np.isfinite(v) else round(float(v), nd) for v in a]


def _vibrato(m, runs):
    taxas, exts = [], []
    for s, e in runs:
        seg = m[s:e].astype(float) * 100.0
        res = seg - uniform_filter1d(seg, 25, mode="nearest")
        res -= res.mean()
        spec = np.abs(np.fft.rfft(res * np.hanning(len(res))))
        fr = np.fft.rfftfreq(len(res), 1 / FPS)
        banda = (fr >= 3.5) & (fr <= 8.5)
        if not banda.any():
            continue
        k = int(np.argmax(spec * banda))
        razao = spec[k] / (spec[1:].mean() + 1e-9)
        ext = 2 * np.sqrt(2) * res.std()
        if razao > 2.5 and ext > 20:
            taxas.append(fr[k])
            exts.append(ext)
    return {
        "notas_longas": len(runs),
        "com_vibrato": len(taxas),
        "taxa_hz": round(float(np.mean(taxas)), 1) if taxas else None,
        "extensao_cents": int(np.mean(exts)) if exts else None,
    }


# ---------------------------------------------------------------- pontuação
def pontuar(ref, usr, inicio_frame, taxa=1.0, linhas=None, profundo=False) -> dict:
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    taxa = float(taxa) if taxa and float(taxa) > 0 else 1.0
    ini = max(0, int(inicio_frame))
    fim = min(len(ref["midi"]), ini + int(len(usr["midi"]) * taxa))
    n = fim - ini
    if n < int(FPS * 2):
        raise ValueError("Trecho gravado curto demais para avaliar.")
    r_m = ref["midi"][ini:fim].astype(np.float32)
    r_db = ref["db"][ini:fim].astype(np.float32)
    rv = np.isfinite(r_m)
    n_ref = int(rv.sum())
    if n_ref < 10:
        raise ValueError("Não há voz no vocal original neste trecho.")

    u = _timescale(usr, taxa, n)
    lag = _lag(rv, np.isfinite(u["midi"]))
    u_m = _shift(u["midi"], lag, np.nan)
    u_db = _shift(u["db"], lag, -120.0)
    uv = np.isfinite(u_m)

    # afinação com tolerância de ±80 ms e de oitava (homem cantando música de mulher e vice-versa)
    K = 4
    stack = np.stack([_shift(u_m, k, np.nan) for k in range(-K, K + 1)])
    d = (stack - r_m[None, :]) * 100.0
    d = np.mod(d + 600.0, 1200.0) - 600.0
    ad = np.where(np.isfinite(d), np.abs(d), np.inf)
    err = d[ad.argmin(axis=0), np.arange(n)]
    has = rv & np.isfinite(err)

    cobertura = has.sum() / n_ref
    e_abs = np.abs(err[has])
    afin = float(np.clip(1 - (e_abs - 35) / 215, 0, 1).mean()) if len(e_abs) else 0.0
    afinadas = float((e_abs <= 50).mean()) if len(e_abs) else 0.0
    tend = float(np.median(err[has])) if has.sum() > 10 else 0.0

    # ritmo: entradas das frases/sílabas
    ro, uo = _onsets(rv, 8, 5), _onsets(uv, 5, 4)
    dts, sc = [], []
    for o in ro:
        if len(uo) == 0:
            sc.append(0.0)
            continue
        dt = int(uo[np.argmin(np.abs(uo - o))] - o)
        if abs(dt) <= 25:
            dts.append(dt)
            sc.append(max(0.0, 1 - abs(dt) / 15))
        else:
            sc.append(0.0)
    ritmo = float(np.mean(sc)) if sc else cobertura
    desvio = float(np.mean(dts)) / FPS if dts else 0.0

    # estabilidade nas notas sustentadas (comparada à do cantor original)
    su, sr_ = [], []
    for s, e in _runs(uv & rv, 15):
        um, rm = u_m[s:e].astype(float), r_m[s:e].astype(float)
        su.append(np.std(um - uniform_filter1d(um, 11, mode="nearest")) * 100)
        sr_.append(np.std(rm - uniform_filter1d(rm, 11, mode="nearest")) * 100)
    if su:
        dif = float(np.median(np.array(su) - np.array(sr_)))
        estab = float(np.clip(1 - max(0.0, dif - 8) / 50, 0, 1))
    else:
        dif, estab = 0.0, 0.5 * cobertura

    # dinâmica: acompanha as subidas e descidas de intensidade?
    mask = rv | uv
    a = uniform_filter1d(np.clip(r_db, -80, 0), 25)
    b = uniform_filter1d(np.clip(u_db, -80, 0), 25)
    if mask.sum() > 50 and np.std(b[mask]) > 1e-3:
        corr = float(np.corrcoef(a[mask], b[mask])[0, 1])
        dinam = float(np.clip((corr + 0.1) / 0.8, 0, 1)) if np.isfinite(corr) else 0.5
    else:
        dinam = 0.0

    cf = min(1.0, cobertura / 0.6)
    total = 100 * (0.45 * afin * cf + 0.20 * ritmo + 0.20 * cobertura + 0.10 * estab * cf + 0.05 * dinam * cf)

    # por linha da letra
    res_l = []
    for i, l in enumerate(linhas or []):
        s = int(round(l["s"] * FPS)) - ini
        e = int(round(l["e"] * FPS)) - ini
        if e <= 0 or s >= n:
            continue
        s, e = max(s, 0), min(e, n)
        m = rv[s:e]
        if m.sum() < 5:
            continue
        h = has[s:e]
        cov = h.sum() / m.sum()
        ee = np.abs(err[s:e][h])
        ps = float(np.clip(1 - (ee - 35) / 215, 0, 1).mean()) if len(ee) else 0.0
        tl = float(np.median(err[s:e][h])) if h.sum() > 5 else 0.0
        res_l.append({
            "i": i, "texto": l["texto"], "s": l["s"], "e": l["e"],
            "nota": int(round(100 * (0.7 * ps * min(1, cov / 0.6) + 0.3 * cov))),
            "afinacao": int(round(ps * 100)), "cobertura": int(round(cov * 100)), "tendencia": int(round(tl)),
        })

    step = max(1, n // 2000)
    disp = np.where(has, r_m + err / 100.0, np.nan)
    res = {
        "nota": int(round(np.clip(total, 0, 100))),
        "sub": {
            "afinacao": int(round(afin * 100)), "ritmo": int(round(ritmo * 100)),
            "presenca": int(round(cobertura * 100)), "estabilidade": int(round(estab * 100)),
            "dinamica": int(round(dinam * 100)),
        },
        "detalhes": {
            "tendencia_cents": int(round(tend)), "notas_afinadas_pct": int(round(afinadas * 100)),
            "desvio_ritmo_s": round(desvio, 3), "latencia_s": round(lag / FPS, 3),
            "duracao_s": round(n / FPS, 1), "instabilidade_extra_cents": int(round(dif)),
        },
        "linhas": res_l,
        "curva": {
            "t": [round((k + ini) / FPS, 2) for k in range(0, n, step)],
            "ref": _lista(r_m[::step]), "usr": _lista(disp[::step]),
        },
    }

    if profundo:
        ataques, finais = [], []
        for s, e in _runs(rv, 12):
            if has[s:e].mean() < 0.6:
                continue
            seg, L = err[s:e], e - s
            mid = np.nanmedian(seg[L // 3: max(L // 3 + 1, 2 * L // 3)])
            a0, z0 = np.nanmedian(seg[:5]), np.nanmedian(seg[-8:])
            if np.isfinite(mid):
                if np.isfinite(a0):
                    ataques.append(a0 - mid)
                if np.isfinite(z0):
                    finais.append(z0 - mid)
        both = rv & uv
        oit = int(np.round(np.nanmedian(u_m[both] - r_m[both]) / 12)) if both.sum() > 20 else 0
        rr, uu = r_m[rv], u_m[uv]
        res["profundo"] = {
            "extensao_original": f"{_nota(np.percentile(rr, 5))} a {_nota(np.percentile(rr, 95))}",
            "extensao_voce": f"{_nota(np.percentile(uu, 5))} a {_nota(np.percentile(uu, 95))}" if len(uu) > 20 else "-",
            "extensao_voce_midi": [round(float(np.percentile(uu, 5)), 1), round(float(np.percentile(uu, 95)), 1)] if len(uu) > 20 else None,
            "oitava_relativa": oit,
            "vibrato_voce": _vibrato(u_m, _runs(uv, 30)),
            "vibrato_original": _vibrato(r_m, _runs(rv, 30)),
            "ataque_medio_cents": int(np.median(ataques)) if ataques else 0,
            "final_de_frase_cents": int(np.median(finais)) if finais else 0,
            "variacao_volume_db": round(float(np.std(u_db[uv])), 1) if uv.sum() > 20 else 0.0,
            "piores_linhas": [l["i"] for l in sorted(res_l, key=lambda x: x["nota"])[:3]],
        }
    return res


# ---------------------------------------------------------------- dicas
def dicas(res: dict) -> list:
    s, d = res["sub"], res["detalhes"]
    t = []
    if s["presenca"] < 70:
        t.append(f"Você ficou em silêncio em cerca de {100 - s['presenca']}% das partes cantadas. Cante todas as frases, mesmo baixinho: presença vale pontos.")
    if s["afinacao"] < 80:
        if d["tendencia_cents"] > 15:
            t.append(f"Sua afinação tende a ficar ACIMA da nota (~{d['tendencia_cents']} cents). Relaxe a garganta e não empurre as notas agudas.")
        elif d["tendencia_cents"] < -15:
            t.append(f"Sua afinação tende a ficar ABAIXO da nota (~{abs(d['tendencia_cents'])} cents). Apoie mais o ar com o abdômen e pense a nota 'por cima'.")
        else:
            t.append(f"Apenas {d['notas_afinadas_pct']}% das notas ficaram dentro de meio-semitom. Suba o 'Guia vocal' e cante junto até memorizar a melodia.")
    if s["ritmo"] < 70:
        if d["desvio_ritmo_s"] > 0.06:
            t.append("Você está entrando ATRASADO nas frases. Respire antes da frase começar e acompanhe a letra que acende.")
        elif d["desvio_ritmo_s"] < -0.06:
            t.append("Você está ADIANTANDO as entradas. Espere a palavra acender antes de atacar a frase.")
        else:
            t.append("As entradas das frases estão irregulares. Marque o pulso com o pé e conte os tempos antes de cada frase.")
    if s["estabilidade"] < 70:
        t.append("As notas longas estão oscilando. Sustente com fluxo de ar constante (exercício: 'sss' contínuo por 15 s).")
    if s["dinamica"] < 50 and s["presenca"] >= 50:
        t.append("Varie mais a intensidade: acompanhe onde o cantor original cresce e onde ele recua.")
    piores = [l for l in sorted(res["linhas"], key=lambda x: x["nota"]) if l["nota"] < 60][:2]
    for l in piores:
        t.append(f"Treine o trecho “{l['texto']}” (nota {l['nota']}) na aba Treino de Canto.")
    p = res.get("profundo")
    if p:
        if p["ataque_medio_cents"] < -30:
            t.append("Você entra nas notas por baixo e escorrega até elas. Mire a nota exata já no início da sílaba.")
        if p["final_de_frase_cents"] < -30:
            t.append("O final das frases está caindo de afinação: falta ar no fim. Planeje a respiração antes de frases longas.")
    if res["nota"] >= 90:
        t.insert(0, "Excelente! Interpretação muito próxima do original.")
    if not t:
        t.append("Muito bom! Para subir a nota, capriche na precisão das notas longas e nas entradas das frases.")
    return t
