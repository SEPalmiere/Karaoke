"""Palmiere_Karaoke — organização das canções em disco.

slug = <artista>__<musica>; arquivos ficam em:
musicas/<artista>/<musica>/   (os nomes de arquivo abaixo usam <musica> no lugar de <slug>)
    <slug>_info.json                       metadados + forma de onda
    original/<slug>_original.<ext>
    instrumental/<slug>_instrumental.wav
    vocal/<slug>_vocal.wav
    legenda/<slug>.lrc  e  <slug>_legenda.json
    analise/<slug>_pitch.npz               melodia de referência
"""
import json
import re
import shutil
import unicodedata
from pathlib import Path

import config


def slugify(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-zA-Z0-9]+", "_", t).strip("_").lower()
    return t[:60] or "musica"


SEP = "__"                 # slug = <artista>__<musica>  →  musicas/<artista>/<musica>/
SEM_ARTISTA = "Sem artista"


def separar_titulo(texto: str, artista: str = "") -> tuple:
    """'Billy Idol - Rebel Yell' → ('Billy Idol', 'Rebel Yell'). Artista informado tem prioridade."""
    texto = re.sub(r"\s+", " ", (texto or "").replace("_", " ")).strip()
    artista = (artista or "").strip()
    if not artista:
        for sep in (" - ", " – ", " — ", " -- "):
            if sep in texto:
                artista, texto = [x.strip() for x in texto.split(sep, 1)]
                break
    return (artista or SEM_ARTISTA), (texto or "Música")


def chave_ordem(t: str) -> str:
    """Ordem alfabética 'humana': sem acento, sem maiúsculas, ignora artigo inicial (The/A/O/Os/As)."""
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().casefold().strip()
    return re.sub(r"^(the|a|an|o|os|as)\s+", "", t)


def _partes(slug: str):
    if SEP in slug:
        art, mus = slug.split(SEP, 1)
        return config.MUSICAS / art / mus, mus
    return config.MUSICAS / slug, slug          # formato antigo (antes da organização por artista)


def novo_slug(titulo: str, artista: str = SEM_ARTISTA) -> str:
    art = slugify(artista)[:40] or "sem_artista"
    base = slugify(titulo)[:50]
    s, i = f"{art}{SEP}{base}", 2
    while _partes(s)[0].exists():
        s = f"{art}{SEP}{base}_{i}"
        i += 1
    return s


def caminhos(slug: str) -> dict:
    d, base = _partes(slug)
    slug = base                                  # nomes dos arquivos usam só o nome da música
    return {
        "dir": d,
        "meta": d / f"{slug}_info.json",
        "original": d / "original",
        "instrumental": d / "instrumental" / f"{slug}_instrumental.wav",
        "vocal": d / "vocal" / f"{slug}_vocal.wav",
        "principal": d / "vocal" / f"{slug}_voz_principal.wav",
        "segunda": d / "vocal" / f"{slug}_segunda_voz.wav",
        "lrc": d / "legenda" / f"{slug}.lrc",
        "legenda": d / "legenda" / f"{slug}_legenda.json",
        "letra": d / "legenda" / f"{slug}_letra_oficial.txt",
        "base": d / "legenda" / f"{slug}_base_transcricao.json",
        "pitch": d / "analise" / f"{slug}_pitch.npz",
        "pitch_segunda": d / "analise" / f"{slug}_pitch_segunda.npz",
        "historico": d / "historico" / f"{slug}_notas.json",
    }


def existe(slug: str) -> bool:
    return (bool(re.fullmatch(r"[a-z0-9_]+", slug or "")) and slug.count(SEP) <= 1
            and caminhos(slug)["meta"].exists())


def urls(slug: str) -> dict:
    c = caminhos(slug)
    rel = lambda p: "/musicas/" + p.relative_to(config.MUSICAS).as_posix()
    guia = c["principal"] if c["principal"].exists() else c["vocal"]
    return {"instrumental": rel(c["instrumental"]), "vocal": rel(c["vocal"]), "guia": rel(guia), "lrc": rel(c["lrc"]),
            "principal": rel(c["principal"]) if c["principal"].exists() else None,
            "segunda": rel(c["segunda"]) if c["segunda"].exists() else None}


def vocal_referencia(slug: str):
    """Voz usada para nota, aula e demonstração: a principal, quando já isolada."""
    c = caminhos(slug)
    return c["principal"] if c["principal"].exists() else c["vocal"]


def carregar_meta(slug: str) -> dict:
    return json.loads(caminhos(slug)["meta"].read_text(encoding="utf-8"))


def salvar_meta(slug: str, meta: dict):
    p = caminhos(slug)["meta"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def _pastas_musica():
    """Pastas de música: musicas/<artista>/<musica>/ e as antigas musicas/<musica>/."""
    for d in sorted(config.MUSICAS.iterdir()):
        if not d.is_dir():
            continue
        if (d / f"{d.name}_info.json").exists():
            yield d.name
            continue
        for m in sorted(d.iterdir()):
            if m.is_dir() and (m / f"{m.name}_info.json").exists():
                yield f"{d.name}{SEP}{m.name}"


def listar(todas=False) -> list:
    out = []
    for slug in _pastas_musica():
        try:
            m = carregar_meta(slug)
        except Exception:
            continue
        if not todas and m.get("status") != "pronta":
            continue
        art, tit = m.get("artista"), m.get("titulo")
        if not art:
            art, tit = separar_titulo(tit or slug)
        out.append({**{k: m.get(k) for k in ("idioma", "duracao", "recorde", "criado", "n_linhas", "letra_verificada", "status")},
                    "slug": slug, "artista": art, "titulo": tit})
    out.sort(key=lambda x: (x["artista"] == SEM_ARTISTA, chave_ordem(x["artista"]), chave_ordem(x["titulo"])))
    return out


def mover(slug: str, artista: str, titulo: str) -> str:
    """Renomeia/move a música para musicas/<artista>/<musica>/, renomeando todos os arquivos.
    Retorna o novo slug."""
    artista, titulo = (artista or "").strip() or SEM_ARTISTA, (titulo or "").strip() or "Música"
    c_old = caminhos(slug)
    old_dir, old_base = c_old["dir"], _partes(slug)[1]
    alvo = f"{slugify(artista)[:40] or 'sem_artista'}{SEP}{slugify(titulo)[:50]}"
    novo = alvo if alvo == slug else novo_slug(titulo, artista)
    new_dir, new_base = _partes(novo)
    if novo != slug:
        new_dir.mkdir(parents=True, exist_ok=False)
        for f in sorted(old_dir.rglob("*")):
            if f.is_file():
                rel = f.relative_to(old_dir)
                nome = new_base + f.name[len(old_base):] if f.name.startswith(old_base) else f.name
                dst = new_dir / rel.parent / nome
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(dst))
        shutil.rmtree(old_dir, ignore_errors=True)
        pai = old_dir.parent
        if pai != config.MUSICAS and not any(pai.iterdir()):
            pai.rmdir()                                        # remove pasta de artista vazia
    meta = carregar_meta(novo)
    meta.update(slug=novo, artista=artista, titulo=titulo)
    salvar_meta(novo, meta)
    leg = caminhos(novo)["legenda"]
    if leg.exists():
        c = caminhos(novo)
        c["lrc"].write_text(para_lrc(carregar_legenda(novo), titulo), encoding="utf-8")
    return novo


def migrar_antigas():
    """Move músicas do formato antigo (musicas/<musica>/) para musicas/<artista>/<musica>/
    e remove preparações interrompidas (status 'processando' deixado por um travamento)."""
    movidas = 0
    for slug in list(_pastas_musica()):
        try:
            m = carregar_meta(slug)
        except Exception:
            continue
        if m.get("status") != "pronta":
            excluir(slug)
            continue
        if SEP not in slug:
            art, tit = separar_titulo(m.get("titulo") or slug, m.get("artista", ""))
            try:
                mover(slug, art, tit)
                movidas += 1
            except Exception as e:
                print(f"[biblioteca] não consegui migrar {slug}:", e)
    if movidas:
        print(f"[biblioteca] {movidas} música(s) organizada(s) por artista.")


def excluir(slug: str):
    d = caminhos(slug)["dir"]
    shutil.rmtree(d, ignore_errors=True)
    pai = d.parent
    if pai != config.MUSICAS and pai.exists() and not any(pai.iterdir()):
        pai.rmdir()


# ---------------- legenda ----------------
def _ts(t: float) -> str:
    t = max(0.0, float(t))
    m = int(t // 60)
    return f"{m:02d}:{t - 60 * m:05.2f}"


def para_lrc(dados: dict, titulo: str = "") -> str:
    linhas = [f"[ti:{titulo}]", f"[la:{dados.get('idioma', '')}]"] if titulo else []
    linhas += [f"[{_ts(l['s'])}]{l['texto']}" for l in dados.get("linhas", [])]
    return "\n".join(linhas) + "\n"


def carregar_legenda(slug: str) -> dict:
    return json.loads(caminhos(slug)["legenda"].read_text(encoding="utf-8"))


def salvar_legenda(slug: str, dados: dict, titulo: str = ""):
    c = caminhos(slug)
    c["legenda"].parent.mkdir(parents=True, exist_ok=True)
    c["legenda"].write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    c["lrc"].write_text(para_lrc(dados, titulo), encoding="utf-8")
    if dados.get("letra"):
        c["letra"].write_text(dados["letra"], encoding="utf-8")


def carregar_letra(slug: str) -> str:
    p = caminhos(slug)["letra"]
    return p.read_text(encoding="utf-8") if p.exists() else ""


_RX = re.compile(r"^\[(\d+):(\d+(?:\.\d+)?)\](.*)$")


def de_lrc(texto: str, antigos: list, duracao: float, lang: str = "en") -> list:
    """Converte o LRC editado de volta em linhas, preservando tempos de palavras quando a linha não mudou."""
    novas = []
    for raw in texto.splitlines():
        m = _RX.match(raw.strip())
        if not m:
            continue
        s = int(m.group(1)) * 60 + float(m.group(2))
        txt = m.group(3).strip()
        if txt:
            novas.append([s, txt])
    novas.sort(key=lambda x: x[0])
    velho = {(round(l["s"], 2), l["texto"]): l for l in antigos}
    out = []
    for i, (s, txt) in enumerate(novas):
        prox = novas[i + 1][0] if i + 1 < len(novas) else duracao
        ant = velho.get((round(s, 2), txt))
        if ant:
            out.append(ant)
            continue
        import idiomas

        palavras = idiomas.palavras(txt, lang)          # japonês: separa palavras e gera romaji
        e = min(prox - 0.05, s + 0.45 * len(palavras) + 0.8)
        e = max(e, s + 0.3)
        passo = (e - s) / max(1, len(palavras))
        ws = [{"w": w, "s": round(s + k * passo, 2), "e": round(s + (k + 1) * passo, 2), **({"r": r} if r else {})}
              for k, (w, _, r) in enumerate(palavras)]
        out.append({"s": round(s, 2), "e": round(e, 2), "texto": txt, "palavras": ws})
    return out


# ---------------- histórico de notas (progresso do aluno)
def carregar_historico(slug: str) -> list:
    p = caminhos(slug)["historico"]
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []


def registrar_nota(slug: str, item: dict):
    p = caminhos(slug)["historico"]
    p.parent.mkdir(parents=True, exist_ok=True)
    h = carregar_historico(slug) + [item]
    p.write_text(json.dumps(h[-500:], ensure_ascii=False), encoding="utf-8")


def zerar_historico(slug: str):
    caminhos(slug)["historico"].unlink(missing_ok=True)
