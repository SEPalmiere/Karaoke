"""Palmiere_Karaoke — backup (exportar/importar .zip) e playlists."""
import json
import shutil
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

import biblioteca as bib
import config

_SEM_COMPRESSAO = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".opus", ".aac", ".npz", ".wma"}
_IGNORAR = {"transposto", "_sep_tmp"}            # caches que podem ser recriados


# ---------------------------------------------------------------- exportar
def exportar(slugs: list, nome: str) -> Path:
    """Gera musicas/... dentro do zip mantendo <artista>/<musica>/. Retorna o caminho do .zip temporário."""
    destino = config.TMP / f"backup_{uuid.uuid4().hex[:8]}.zip"
    with zipfile.ZipFile(destino, "w", allowZip64=True) as z:
        z.writestr("palmiere_karaoke_backup.json", json.dumps({
            "app": "Palmiere_Karaoke", "versao": 1, "criado": datetime.now().isoformat(timespec="seconds"),
            "musicas": slugs, "nome": nome}, ensure_ascii=False))
        for slug in slugs:
            d = bib.caminhos(slug)["dir"]
            for f in sorted(d.rglob("*")):
                rel = f.relative_to(config.MUSICAS)
                if not f.is_file() or _IGNORAR & set(rel.parts):
                    continue
                modo = zipfile.ZIP_STORED if f.suffix.lower() in _SEM_COMPRESSAO else zipfile.ZIP_DEFLATED
                z.write(f, "musicas/" + rel.as_posix(), compress_type=modo)
    return destino


# ---------------------------------------------------------------- importar
def _seguro(nome: str):
    p = PurePosixPath(nome.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts or not p.parts or p.parts[0] != "musicas":
        return None
    return p


def importar(zip_path: Path, substituir: bool = False) -> dict:
    """Extrai somente pastas de música válidas (musicas/<artista>/<musica>/<musica>_info.json).
    Protegido contra caminhos maliciosos (zip-slip). Músicas já existentes são puladas, salvo substituir=True."""
    importadas, puladas = [], []
    with zipfile.ZipFile(zip_path) as z:
        nomes = [n for n in z.namelist() if not n.endswith("/")]
        raizes = {}
        for n in nomes:
            p = _seguro(n)
            if p and len(p.parts) == 4 and p.name == f"{p.parts[2]}_info.json":
                raizes[(p.parts[1], p.parts[2])] = []
        if not raizes:
            raise ValueError("Este arquivo não é um backup do Palmiere_Karaoke.")
        for n in nomes:
            p = _seguro(n)
            if p and len(p.parts) >= 4 and (p.parts[1], p.parts[2]) in raizes:
                raizes[(p.parts[1], p.parts[2])].append((n, p))
        for (art, mus), arquivos in sorted(raizes.items()):
            slug = f"{bib.slugify(art)}{bib.SEP}{bib.slugify(mus)}"
            if slug != f"{art}{bib.SEP}{mus}":
                puladas.append(f"{art}/{mus} (nome inválido)")
                continue
            d = bib.caminhos(slug)["dir"]
            if d.exists():
                if not substituir:
                    puladas.append(f"{art}/{mus}")
                    continue
                shutil.rmtree(d)
            for n, p in arquivos:
                dst = config.MUSICAS.joinpath(*p.parts[1:])
                dst.parent.mkdir(parents=True, exist_ok=True)
                with z.open(n) as src, open(dst, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
            try:
                meta = bib.carregar_meta(slug)
                meta["slug"] = slug
                bib.salvar_meta(slug, meta)
                importadas.append(slug)
            except Exception:
                shutil.rmtree(d, ignore_errors=True)
                puladas.append(f"{art}/{mus} (metadados corrompidos)")
    return {"importadas": importadas, "puladas": puladas}


# ---------------------------------------------------------------- playlists
def _pl_path() -> Path:
    return config.BASE / "playlists.json"


def playlists() -> list:
    try:
        dados = json.loads(_pl_path().read_text(encoding="utf-8"))
    except Exception:
        return []
    existentes = {m["slug"] for m in bib.listar()}
    for p in dados:
        p["musicas"] = [s for s in p.get("musicas", []) if s in existentes]   # remove músicas excluídas
    return sorted(dados, key=lambda p: bib.chave_ordem(p["nome"]))


def salvar_playlist(nome: str, musicas: list) -> list:
    nome = (nome or "").strip()[:80]
    if not nome:
        raise ValueError("Dê um nome à playlist.")
    dados = [p for p in playlists() if p["nome"].casefold() != nome.casefold()]
    dados.append({"nome": nome, "musicas": [s for s in musicas if bib.existe(s)],
                  "atualizada": datetime.now().isoformat(timespec="seconds")})
    _pl_path().write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    return playlists()


def excluir_playlist(nome: str) -> list:
    dados = [p for p in playlists() if p["nome"] != nome]
    _pl_path().write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    return playlists()


def renomear_slug_playlists(antigo: str, novo: str):
    """Mantém as playlists válidas quando uma música muda de artista/nome."""
    try:
        dados = json.loads(_pl_path().read_text(encoding="utf-8"))
    except Exception:
        return
    for p in dados:
        p["musicas"] = [novo if s == antigo else s for s in p.get("musicas", [])]
    _pl_path().write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
