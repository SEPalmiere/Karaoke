"""Palmiere_Karaoke — "Aprendendo a cantar": análise musical, plano de aula por nível,
aquecimento guiado no tom da música, correção por passo e perfil vocal do aluno."""
import json
import random
import re
from collections import Counter

import numpy as np
from scipy.ndimage import median_filter

import config
import biblioteca as bib

FPS = 50
NOMES = {"pt": ["Dó", "Dó#", "Ré", "Ré#", "Mi", "Fá", "Fá#", "Sol", "Sol#", "Lá", "Lá#", "Si"],
         "en": ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]}
MODO = {"pt": {"maior": "maior", "menor": "menor"}, "en": {"maior": "major", "menor": "minor"}}
_MAIOR = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]   # Krumhansl-Kessler
_MENOR = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]

NIVEIS = {
    "iniciante": {
        "taxa": 0.8, "guia": 0.6, "meta": 50, "linhas": 2, "passos": 4, "palavras": 45, "reps": 3, "dur_nota": 0.6,
        "estilo": ("linguagem simples e acolhedora, sem jargão (quando usar um termo técnico, explique com uma analogia do dia a dia), "
                   "foco em respiração pela barriga, postura, cantar afinado no centro da nota e entrar no tempo certo; muito encorajamento"),
    },
    "praticante": {
        "taxa": 0.9, "guia": 0.3, "meta": 65, "linhas": 3, "passos": 5, "palavras": 60, "reps": 5, "dur_nota": 0.45,
        "estilo": ("termos técnicos básicos explicados de forma breve (apoio, legato, passagem de registro, ataque, dicção), "
                   "foco em afinação nos saltos, controle do ar em frases longas, precisão rítmica e dinâmica"),
    },
    "veterano": {
        "taxa": 1.0, "guia": 0.0, "meta": 80, "linhas": 4, "passos": 6, "palavras": 75, "reps": 7, "dur_nota": 0.35,
        "estilo": ("linguagem técnica avançada (registros de peito/cabeça/mix, formantes e vogais, onset glótico, vibrato, "
                   "fraseado, micro-afinação em cents, interpretação e estilo do cantor original); exigente e preciso"),
    },
}


def nota_nome(m, lang="pt"):
    m = int(round(float(m)))
    return f"{NOMES['pt' if lang == 'pt' else 'en'][m % 12]}{m // 12 - 1}"


def _norm_txt(t):
    return re.sub(r"[^\wà-ú ]", "", (t or "").lower()).strip()


# ---------------------------------------------------------------- perfil vocal do aluno
def _perfil_path():
    return config.BASE / "perfil_vocal.json"


def carregar_perfil() -> dict:
    try:
        return json.loads(_perfil_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def atualizar_perfil(lo, hi, nota=None):
    p = carregar_perfil()
    h = p.get("historico", [])[-19:] + [[round(float(lo), 1), round(float(hi), 1), nota]]
    arr = np.array([x[:2] for x in h], float)
    p.update(historico=h, lo=float(np.median(arr[:, 0])), hi=float(np.median(arr[:, 1])), sessoes=p.get("sessoes", 0) + 1)
    _perfil_path().write_text(json.dumps(p), encoding="utf-8")
    return p


# ---------------------------------------------------------------- análise da música
def _tonalidade(midi):
    v = midi[np.isfinite(midi)]
    hist = np.bincount(np.round(v).astype(int) % 12, minlength=12).astype(float)
    best = (-2.0, 0, "maior")
    for t in range(12):
        for modo, perf in (("maior", _MAIOR), ("menor", _MENOR)):
            c = float(np.corrcoef(hist, np.roll(perf, t))[0, 1])
            if c > best[0]:
                best = (c, t, modo)
    return best[1], best[2], round(best[0], 2)


def _notas(midi):
    ok = np.isfinite(midi)
    mf = median_filter(np.where(ok, midi, 0.0), 9)
    q = np.where(ok & (mf > 0), np.round(mf), np.nan)
    out, i, n = [], 0, len(q)
    while i < n:
        if np.isnan(q[i]):
            i += 1
            continue
        j = i
        while j < n and q[j] == q[i]:
            j += 1
        if j - i >= 4:
            out.append((i, j, float(q[i])))
        i = j
    return out


def _bpm(path):
    import librosa

    try:
        y, sr = librosa.load(str(path), sr=22050, mono=True, offset=20, duration=60)
        if len(y) < sr * 10:
            y, sr = librosa.load(str(path), sr=22050, mono=True, duration=60)
        tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
        return int(round(float(np.atleast_1d(tempo)[0])))
    except Exception:
        return None


def analisar(slug, forcar=False) -> dict:
    c = bib.caminhos(slug)
    cache = c["pitch"].with_name(c["pitch"].name.replace("_pitch.npz", "_aula.json"))
    leg_mtime = c["legenda"].stat().st_mtime
    if cache.exists() and not forcar:
        an = json.loads(cache.read_text(encoding="utf-8"))
        if an.get("_leg_mtime") == leg_mtime:
            return an
    meta = bib.carregar_meta(slug)
    midi = np.load(c["pitch"])["midi"].astype(float)
    L = bib.carregar_legenda(slug)["linhas"]
    v = midi[np.isfinite(midi)]
    if len(v) < 50 or not L:
        raise ValueError("Música sem melodia ou letra suficiente para a aula.")
    tom, modo, conf = _tonalidade(midi)
    notas = _notas(midi)
    lo, hi = float(np.percentile(v, 5)), float(np.percentile(v, 95))
    saltos = [abs(b[2] - a[2]) for a, b in zip(notas, notas[1:]) if b[0] - a[1] < 15]

    linhas = []
    for i, l in enumerate(L):
        a, b = int(l["s"] * FPS), int(l["e"] * FPS) + 5
        ns = [x for x in notas if x[0] >= a - 3 and x[1] <= b]
        gap = L[i + 1]["s"] - l["e"] if i + 1 < len(L) else 9.0
        if ns:
            mm = [x[2] for x in ns]
            rng, alta = max(mm) - min(mm), max(mm)
            sal = max([abs(y[2] - x[2]) for x, y in zip(ns, ns[1:])] + [0])
            vel = len(ns) / max(0.5, l["e"] - l["s"])
            longa = max((x[1] - x[0]) / FPS for x in ns)
        else:
            rng = sal = vel = longa = 0.0
            alta = None
        dur = l["e"] - l["s"]
        dif = (min(rng, 15) / 15 * 2.5 + min(sal, 9) / 9 * 2.5 + min(vel, 5) / 5 * 2 + min(longa, 4) / 4 * 1.5
               + (1.0 if gap < 0.35 else 0) + (0.5 if dur > 6 else 0) + (max(0.0, (alta or 0) - hi + 1) * 0.3))
        linhas.append({
            "i": i, "texto": l["texto"], "s": l["s"], "e": l["e"], "extensao_semitons": int(round(rng)),
            "maior_salto": int(round(sal)), "notas_por_s": round(vel, 1), "nota_mais_longa_s": round(longa, 1),
            "nota_mais_alta": nota_nome(alta) if alta else "-", "nota_mais_alta_midi": alta,
            "respiracao_curta": bool(gap < 0.35), "frase_longa": bool(dur > 6), "dificuldade": round(min(10.0, dif), 1),
        })

    secoes, cur = [], [0]
    for i in range(1, len(L)):
        if L[i]["s"] - L[i - 1]["e"] > 2.5:
            secoes.append(cur)
            cur = [i]
        else:
            cur.append(i)
    secoes.append(cur)
    cont = Counter(_norm_txt(l["texto"]) for l in L)
    sec = [{"ini": s[0], "fim": s[-1],
            "repeticao": round(sum(cont[_norm_txt(L[i]["texto"])] > 1 for i in s) / len(s), 2),
            "dificuldade": round(float(np.mean([linhas[i]["dificuldade"] for i in s])), 1)} for s in secoes]
    refrao = max(range(len(sec)), key=lambda k: sec[k]["repeticao"]) if sec else None
    if refrao is not None and sec[refrao]["repeticao"] < 0.5:
        refrao = None

    difs = sorted([l["dificuldade"] for l in linhas], reverse=True)
    top = float(np.mean(difs[: max(1, len(difs) // 3)]))
    dif_global = round(min(10.0, 0.6 * top + 0.4 * min(10.0, (hi - lo) / 2.0)), 1)

    an = {
        "slug": slug, "titulo": meta.get("titulo"), "idioma": meta.get("idioma"), "duracao": meta.get("duracao"),
        "tom_pc": tom, "modo": modo, "tom_confianca": conf, "bpm": _bpm(c["instrumental"]),
        "tessitura_midi": [round(lo, 1), round(hi, 1)],
        "nota_mais_grave_midi": round(float(np.percentile(v, 1)), 1), "nota_mais_aguda_midi": round(float(np.percentile(v, 99)), 1),
        "maior_salto": int(max(saltos)) if saltos else 0,
        "saltos_grandes": int(sum(s >= 5 for s in saltos)),
        "notas_longas": int(sum((b - a) / FPS >= 1.0 for a, b, _ in notas)),
        "respiracoes_curtas": int(sum(l["respiracao_curta"] for l in linhas)),
        "dificuldade": dif_global, "linhas": linhas, "secoes": sec, "refrao": refrao, "_leg_mtime": leg_mtime,
    }
    cache.write_text(json.dumps(an, ensure_ascii=False), encoding="utf-8")
    return an


def adequacao(an, lang="pt") -> dict:
    """Compara a tessitura da música com a extensão medida do aluno."""
    p = carregar_perfil()
    lo, hi = an["tessitura_midi"]
    if not p.get("lo"):
        return {"tem_perfil": False}
    ulo, uhi = p["lo"], p["hi"]
    custo = lambda k: (max(0, ulo - (lo + k)) + max(0, (hi + k) - uhi)) + 0.3 * min(abs(k), abs(abs(k) - 12))
    melhor = min(range(-17, 18), key=lambda k: (custo(k), abs(k)))
    fora = max(0, ulo - (lo + melhor)) + max(0, (hi + melhor) - uhi)
    oit = int(round(melhor / 12))
    resto = melhor - 12 * oit
    pt = lang == "pt"
    partes = []
    if oit:
        partes.append((f"cante uma oitava {'acima' if oit > 0 else 'abaixo'} do original" if pt
                       else f"sing one octave {'above' if oit > 0 else 'below'} the original"))
    if resto:
        partes.append((f"o tom ideal para você seria {resto:+d} semitons" if pt else f"your ideal key would be {resto:+d} semitones"))
    if not partes:
        txt = "A música está na sua região confortável." if pt else "This song sits in your comfortable range."
    else:
        txt = ("; ".join(partes) + ".").capitalize()
    return {"tem_perfil": True, "voce": f"{nota_nome(ulo, lang)} a {nota_nome(uhi, lang)}", "transpor": melhor,
            "fora_semitons": round(fora, 1), "texto": txt}


def resumo_publico(an, lang="pt") -> dict:
    lo, hi = an["tessitura_midi"]
    return {
        "titulo": an["titulo"], "idioma": an["idioma"], "bpm": an["bpm"],
        "tom": f"{NOMES['pt' if lang == 'pt' else 'en'][an['tom_pc']]} {MODO['pt' if lang == 'pt' else 'en'][an['modo']]}",
        "tessitura": f"{nota_nome(lo, lang)} a {nota_nome(hi, lang)}",
        "extremos": f"{nota_nome(an['nota_mais_grave_midi'], lang)} / {nota_nome(an['nota_mais_aguda_midi'], lang)}",
        "dificuldade": an["dificuldade"], "maior_salto": an["maior_salto"], "saltos_grandes": an["saltos_grandes"],
        "notas_longas": an["notas_longas"], "respiracoes_curtas": an["respiracoes_curtas"],
        "tem_refrao": an["refrao"] is not None, "adequacao": adequacao(an, lang),
    }


def sugerir(nivel, excluir=None) -> str | None:
    alvo = {"iniciante": 3.5, "praticante": 5.5, "veterano": 7.5}[nivel]
    cands = []
    for s in bib.listar():
        if s["slug"] == excluir:
            continue
        try:
            cands.append((abs(analisar(s["slug"])["dificuldade"] - alvo), s["slug"]))
        except Exception:
            pass
    if not cands:
        return None
    cands.sort()
    return random.choice(cands[: max(1, min(3, len(cands)))])[1]


# ---------------------------------------------------------------- passos da aula
def montar_passos(an, nivel) -> list:
    cfg, L = NIVEIS[nivel], an["linhas"]
    # cada passo começa SEMPRE no início de uma frase: nunca corta uma frase ao meio
    def inicio_frase(i):
        if i == 0:
            return True
        gap = L[i]["s"] - L[i - 1]["e"]
        return gap >= 0.6 or L[i - 1]["texto"].rstrip()[-1:] in ".!?;:"
    blocos = []
    for k, s in enumerate(an["secoes"]):
        frases, cur = [], []
        for i in range(s["ini"], s["fim"] + 1):
            if cur and inicio_frase(i):
                frases.append(cur)
                cur = []
            cur.append(i)
        frases.append(cur)
        bloco = []
        for f in frases:
            if bloco and len(bloco) + len(f) > cfg["linhas"]:
                blocos.append((bloco[0], bloco[-1], k))
                bloco = []
            bloco += f
        if bloco:
            blocos.append((bloco[0], bloco[-1], k))
    vistos, unicos = set(), []
    for a, b, k in blocos:
        chave = tuple(_norm_txt(L[i]["texto"]) for i in range(a, b + 1))
        if chave not in vistos:
            vistos.add(chave)
            unicos.append((a, b, k))
    dif = lambda x: float(np.mean([L[i]["dificuldade"] for i in range(x[0], x[1] + 1)]))
    ref = an["refrao"]
    if nivel == "iniciante":
        unicos.sort(key=dif)                                 # do mais fácil ao mais difícil
        escolhidos = sorted(unicos[: cfg["passos"]], key=dif)
    else:
        primeiro_ref = [u for u in unicos if u[2] == ref][:1]
        resto = [u for u in unicos if u not in primeiro_ref]
        escolhidos = primeiro_ref + resto[: cfg["passos"] - len(primeiro_ref)]
        if nivel == "veterano":
            mais_dificil = max(unicos, key=dif)
            if mais_dificil not in escolhidos:
                escolhidos[-1] = mais_dificil
    cont = Counter(_norm_txt(l["texto"]) for l in L)
    passos = []
    for n, (a, b, k) in enumerate(escolhidos, 1):
        ls = L[a: b + 1]
        repetidas = sum(cont[_norm_txt(l["texto"])] > 1 for l in ls) / len(ls)
        titulo = "Refrão" if (k == ref or repetidas >= 0.5) else f"Trecho {k + 1} (linhas {a + 1}–{b + 1})"
        alta = max([l["nota_mais_alta_midi"] for l in ls if l["nota_mais_alta_midi"]] or [0])
        passos.append({
            "n": n, "titulo": titulo, "ini": a, "fim": b,
            "linhas": [l["texto"] for l in ls], "dificuldade": round(dif((a, b)), 1),
            "maior_salto": max(l["maior_salto"] for l in ls), "nota_mais_alta": nota_nome(alta) if alta else "-",
            "nota_mais_longa_s": max(l["nota_mais_longa_s"] for l in ls),
            "respiracao_curta": any(l["respiracao_curta"] for l in ls), "frase_longa": any(l["frase_longa"] for l in ls),
        })
    if nivel == "veterano":
        passos.append({"n": len(passos) + 1, "titulo": "Música completa", "ini": 0, "fim": len(L) - 1,
                       "linhas": [L[0]["texto"], "…"], "dificuldade": an["dificuldade"], "maior_salto": an["maior_salto"],
                       "nota_mais_alta": nota_nome(an["nota_mais_aguda_midi"]), "nota_mais_longa_s": 0,
                       "respiracao_curta": an["respiracoes_curtas"] > 0, "frase_longa": False})
    return passos


def _fallback_passo(p, nivel, lang):
    pt = lang == "pt"
    dicas = []
    if p["maior_salto"] >= 5:
        dicas.append(f"Há um salto de {p['maior_salto']} semitons: imagine a nota de chegada antes de sair da anterior e não empurre o ar." if pt
                     else f"There is a {p['maior_salto']}-semitone leap: hear the target note before leaving the previous one; don't push air.")
    if p["respiracao_curta"]:
        dicas.append("A respiração entre as linhas é curta: inspire rápido pela boca, sem levantar os ombros." if pt
                     else "Breaths between lines are short: take a quick low breath through the mouth, shoulders relaxed.")
    if p["nota_mais_longa_s"] >= 1.2:
        dicas.append(f"Sustente a nota longa ({p['nota_mais_longa_s']} s) com ar constante, sem deixar a afinação cair no final." if pt
                     else f"Sustain the long note ({p['nota_mais_longa_s']} s) with steady air, keeping pitch up at the end.")
    if not dicas:
        dicas.append("Cante primeiro só com 'ná' na melodia, depois com a letra, articulando bem as consoantes." if pt
                     else "Sing the melody on 'nah' first, then with lyrics, articulating the consonants.")
    return {
        "como_cantar": " ".join(dicas),
        "tecnica": (f"Nota mais aguda do trecho: {p['nota_mais_alta']}. Mantenha a laringe relaxada e o apoio abdominal ativo." if pt
                    else f"Highest note here: {p['nota_mais_alta']}. Keep the larynx relaxed and the abdominal support engaged."),
        "exercicio": ("Repita o trecho 3 vezes com o guia vocal, depois 2 vezes sem ele." if pt
                      else "Repeat the passage 3 times with the guide vocal, then twice without it."),
    }


def plano(slug, nivel, lang="pt") -> dict:
    import professor

    nivel = nivel if nivel in NIVEIS else "iniciante"
    cfg = NIVEIS[nivel]
    an = analisar(slug)
    pub = resumo_publico(an, lang)
    passos = montar_passos(an, nivel)
    lang = "pt"
    idioma = "português do Brasil (SEMPRE, mesmo que a música seja em inglês)"
    sistema = (
        f"Você é um professor de canto profissional com 30 anos de experiência, dando uma aula particular para um aluno de nível {nivel.upper()}. "
        f"Estilo da aula: {cfg['estilo']}. Ensine a cantar ESTA música corretamente: tom (afinação e tonalidade), tempo (andamento, ritmo e entradas), "
        "passo a passo das frases, respiração, apoio, dicção e interpretação. Baseie-se SOMENTE nos dados técnicos fornecidos; não invente números. "
        f"Escreva em {idioma}. Ao citar a letra, copie o trecho exatamente como está no original, entre aspas, sem traduzir. Cada campo de texto com no máximo {cfg['palavras']} palavras. Sem emojis e sem markdown. "
        'Responda SOMENTE com JSON válido: {"visao_geral": str, "aquecimento": [str, str, str], '
        '"passos": [{"n": int, "como_cantar": str, "tecnica": str, "exercicio": str}], "dica_final": str}. '
        "Crie exatamente um item em 'passos' para cada passo recebido, com o mesmo 'n'."
    )
    dados = {
        "musica": pub, "perfil_aluno": pub["adequacao"],
        "passos": [{k: p[k] for k in ("n", "titulo", "linhas", "dificuldade", "maior_salto", "nota_mais_alta",
                                       "nota_mais_longa_s", "respiracao_curta", "frase_longa")} for p in passos],
    }
    bruto = professor.chat(sistema, json.dumps(dados, ensure_ascii=False), max_tokens=1800, json_mode=True)
    conteudo = {}
    if bruto:
        try:
            conteudo = json.loads(bruto)
        except Exception:
            m = re.search(r"\{.*\}", bruto, re.S)
            try:
                conteudo = json.loads(m.group()) if m else {}
            except Exception:
                conteudo = {}
    por_n = {int(x.get("n", -1)): x for x in conteudo.get("passos", []) if isinstance(x, dict) and str(x.get("n", "")).isdigit()}
    for p in passos:
        fb = _fallback_passo(p, nivel, lang)
        llm = por_n.get(p["n"], {})
        for k in ("como_cantar", "tecnica", "exercicio"):
            p[k] = str(llm.get(k) or fb[k]).strip()
    pt = lang == "pt"
    visao = conteudo.get("visao_geral") or (
        f"{pub['titulo']} está em {pub['tom']}, cerca de {pub['bpm'] or '?'} BPM, com tessitura de {pub['tessitura']} e dificuldade {pub['dificuldade']}/10. "
        "Vamos aprender por partes: primeiro o aquecimento, depois cada trecho com o modelo, a prática e a correção." if pt else
        f"{pub['titulo']} is in {pub['tom']}, about {pub['bpm'] or '?'} BPM, range {pub['tessitura']}, difficulty {pub['dificuldade']}/10. "
        "We'll learn it in parts: warm-up first, then each passage with a model, practice and feedback.")
    aquec = [str(x) for x in (conteudo.get("aquecimento") or [])][:4] or (
        ["Respiração: inspire em 4 tempos pela barriga, solte em 8 tempos com 'sss'.",
         "Vibração de lábios (brrr) na escala de cinco notas, no tom da música.",
         "Sirene em 'u', do grave ao agudo e de volta, sem forçar."] if pt else
        ["Breathing: inhale low for 4 counts, exhale on 'sss' for 8.", "Lip trills on a five-note scale in the song's key.",
         "Siren on 'oo', low to high and back, without pushing."])
    return {"nivel": nivel, "config": {k: cfg[k] for k in ("taxa", "guia", "meta")}, "analise": pub,
            "visao_geral": str(visao), "aquecimento": aquec, "passos": passos,
            "dica_final": str(conteudo.get("dica_final") or ("Grave-se cantando a música inteira no Karaokê e compare a nota com a de hoje." if pt
                                                              else "Record the whole song in Karaoke mode and compare with today's score.")),
            "llm": bool(conteudo)}


def feedback_passo(res, passo, nivel, lang="pt") -> str:
    import analise
    import professor

    cfg = NIVEIS.get(nivel, NIVEIS["iniciante"])
    idioma = "português do Brasil (sempre); cite a letra no idioma original, entre aspas, sem traduzir"
    sistema = (f"Você é um professor de canto corrigindo um aluno de nível {nivel.upper()} logo após ele cantar um trecho. "
               f"Estilo: {cfg['estilo']}. Escreva em {idioma}, no máximo 80 palavras, sem emojis e sem markdown: "
               "1 frase sobre o que foi bem, 1-2 correções concretas com o que fazer na próxima tentativa. Não invente números.")
    dados = {"trecho": passo.get("linhas"), "nota": res["nota"], "meta_do_nivel": cfg["meta"], "subnotas": res["sub"],
             "detalhes": res["detalhes"], "profundo": {k: v for k, v in res.get("profundo", {}).items() if k not in ("piores_linhas",)},
             "legenda": "tendencia_cents + = acima da nota; desvio_ritmo_s + = atrasado; ataque negativo = entra por baixo"}
    txt = professor.chat(sistema, json.dumps(dados, ensure_ascii=False), max_tokens=260)
    return txt or " ".join(analise.dicas(res)[:3])


# ---------------------------------------------------------------- aquecimento guiado
def _tom(m, dur, sr):
    t = np.arange(int(dur * sr)) / sr
    f = 440.0 * 2 ** ((m - 69) / 12)
    env = np.minimum(1.0, t / 0.015) * np.exp(-t * 1.6) * np.minimum(1.0, (dur - t) / 0.05)
    return (env * (0.6 * np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t) + 0.1 * np.sin(6 * np.pi * f * t))).astype(np.float32)


def _sirene(m0, m1, dur, sr):
    n = int(dur * sr)
    meia = np.concatenate([np.linspace(m0, m1, n // 2), np.linspace(m1, m0, n - n // 2)])
    f = 440.0 * 2 ** ((meia - 69) / 12)
    ph = 2 * np.pi * np.cumsum(f) / sr
    env = np.minimum(1.0, np.arange(n) / (0.05 * sr)) * np.minimum(1.0, (n - np.arange(n)) / (0.1 * sr))
    return (0.5 * env * (np.sin(ph) + 0.3 * np.sin(2 * ph))).astype(np.float32)


def aquecimento(slug, nivel, lang="pt", genero="feminina") -> dict:
    import professor

    sr = professor.SR_TTS
    cfg = NIVEIS.get(nivel, NIVEIS["iniciante"])
    an = analisar(slug)
    perfil = carregar_perfil()
    base_lo = perfil.get("lo") or an["tessitura_midi"][0]
    tonica = base_lo - 1 + ((an["tom_pc"] - (base_lo - 1)) % 12)        # tônica perto do grave confortável
    menor = an["modo"] == "menor"
    escala = [0, 2, 3 if menor else 4, 5, 7, 5, 3 if menor else 4, 2, 0]
    arpejo = [0, 3 if menor else 4, 7, 12, 7, 3 if menor else 4, 0]
    d = cfg["dur_nota"]
    sil = lambda s: np.zeros(int(s * sr), np.float32)
    nome_tom = f"{NOMES['pt' if lang == 'pt' else 'en'][an['tom_pc']]} {MODO['pt' if lang == 'pt' else 'en'][an['modo']]}"
    pt = lang == "pt"
    T = {
        "intro": (f"Vamos aquecer a voz no tom da música, {nome_tom}. Eu toco o exercício, e você repete no silêncio logo depois." if pt
                  else f"Let's warm up in the song's key, {nome_tom}. I play the exercise, and you repeat it in the silence right after."),
        "trill": ("Primeiro exercício: vibração de lábios, como um motorzinho, na escala de cinco notas." if pt
                  else "First exercise: lip trills, like a little motor, on a five-note scale."),
        "arpejo": ("Agora o arpejo na vogal ó, abrindo bem a boca e mantendo o apoio." if pt
                   else "Now the arpeggio on 'oh', mouth open and support engaged."),
        "sirene": ("Por fim, a sirene na vogal u: deslize do grave ao agudo e volte, sem forçar." if pt
                   else "Finally, the siren on 'oo': glide low to high and back, without pushing."),
        "fim": ("Ótimo! Voz aquecida. Vamos para a música." if pt else "Great! Voice warmed up. Let's go to the song."),
    }
    seq = [professor.falar(T["intro"], lang, genero), sil(0.5), professor.falar(T["trill"], lang, genero), sil(0.5)]
    for r in range(cfg["reps"]):
        frase = np.concatenate([_tom(tonica + r + iv, d, sr) for iv in escala])
        seq += [frase, sil(len(frase) / sr + 0.6)]
    if nivel != "iniciante":
        seq += [professor.falar(T["arpejo"], lang, genero), sil(0.5)]
        for r in range(cfg["reps"] // 2 + 1):
            frase = np.concatenate([_tom(tonica + r + iv, d, sr) for iv in arpejo])
            seq += [frase, sil(len(frase) / sr + 0.6)]
    alcance = {"iniciante": 7, "praticante": 10, "veterano": 12}.get(nivel, 7)
    seq += [professor.falar(T["sirene"], lang, genero), sil(0.4)]
    for _ in range(2):
        s = _sirene(tonica, tonica + alcance, 3.0, sr)
        seq += [s, sil(3.6)]
    seq += [professor.falar(T["fim"], lang, genero)]
    y = np.concatenate([x.astype(np.float32) for x in seq])
    y = y / (np.max(np.abs(y)) + 1e-9) * 0.9
    exercicios = [f"{'Vibração de lábios' if pt else 'Lip trills'}: {cfg['reps']}x",
                  *([f"{'Arpejo em ó' if pt else 'Arpeggio on oh'}: {cfg['reps'] // 2 + 1}x"] if nivel != "iniciante" else []),
                  f"{'Sirene em u' if pt else 'Siren on oo'}: 2x"]
    return {"url": professor.salvar_tmp(y, sr, "aquec"), "tom": nome_tom, "exercicios": exercicios}


def sugestao_tom(slug) -> dict:
    """Transposição sugerida (−6…+6 semitons) para a música caber na extensão medida do aluno.
    A oitava não importa: a nota é calculada com tolerância de oitava, então cantar 8ª abaixo é válido."""
    p = carregar_perfil()
    an = analisar(slug)
    lo, hi = an["tessitura_midi"]
    if not p.get("lo"):
        return {"semitons": 0, "tem_perfil": False,
                "texto": "Ainda não conheço sua extensão: cante algumas vezes (Karaokê ou Treino) para eu medir."}
    ulo, uhi = p["lo"], p["hi"]

    def custo(k):
        return min(max(0, ulo - (lo + k + o)) + max(0, (hi + k + o) - uhi) for o in (-24, -12, 0, 12)) + 0.15 * abs(k)

    k = min(range(-6, 7), key=lambda x: (custo(x), abs(x)))
    fora = round(custo(k) - 0.15 * abs(k), 1)
    if k == 0:
        txt = "A música já está num tom confortável para você."
    else:
        txt = f"Sugiro {k:+d} semitom{'s' if abs(k) > 1 else ''} ({'mais agudo' if k > 0 else 'mais grave'}) para caber na sua voz ({nota_nome(ulo)}–{nota_nome(uhi)})."
    if fora > 1:
        txt += f" Mesmo assim, cerca de {fora:g} semitons ficam fora da sua extensão atual."
    return {"semitons": k, "tem_perfil": True, "texto": txt}
