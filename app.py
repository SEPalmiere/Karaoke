"""Palmiere_Karaoke — servidor local (FastAPI) + interface web.
Uso:  python app.py                 inicia e abre o navegador
      python app.py --baixar-modelos baixa Demucs, Whisper e Kokoro antecipadamente
"""
import config  # deve ser o primeiro import

import argparse
import os
import queue
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from pathlib import Path

import numpy as np
import requests
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import biblioteca as bib
import diagnostico

app = FastAPI(title="Palmiere_Karaoke")
TAREFAS: dict = {}
FILA: "queue.Queue" = queue.Queue()
GPU = threading.Lock()


def _py(o):
    if isinstance(o, dict):
        return {k: _py(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_py(v) for v in o]
    if isinstance(o, np.generic):
        return o.item()
    return o


def _check(slug):
    if not bib.existe(slug):
        raise HTTPException(404, "Música não encontrada")


def _refinar(slug, leg):
    """Encaixa os tempos da legenda na atividade real do vocal (pitch + energia)."""
    import alinhamento

    p = bib.caminhos(slug)["pitch"]
    if p.exists():
        f = np.load(p)
        k = "_todas" if "midi_todas" in f.files else ""
        alinhamento.refinar(leg, f["midi" + k], f["db" + k])
    return leg


def _registrar(slug, res, modo, nivel=None):
    from datetime import datetime

    bib.registrar_nota(slug, {
        "data": datetime.now().isoformat(timespec="seconds"), "modo": modo, "nivel": nivel,
        "nota": res["nota"], "sub": res["sub"], "trecho": res.get("_trecho", ""),
        "completa": res.get("_trecho") == "música completa", "duracao_s": res["detalhes"]["duracao_s"],
        "transpor": res.get("transpor", 0), "parte": res.get("parte", "principal"),
    })


def _lang_prof(pref, meta):
    return "pt"  # o professor sempre conversa em português; a letra fica no idioma original


# ---------------------------------------------------------------- fila de preparação
def _worker():
    import preparo

    while True:
        tid, src, titulo, idioma, letra, artista, auto_letra = FILA.get()
        t = TAREFAS[tid]

        def cb(p, msg):
            t.update(progresso=int(p), etapa=msg)

        try:
            t.update(estado="processando", etapa="Iniciando…")
            if config.CFG.get("liberar_llm_antes_de_preparar", True):
                import professor
                professor.liberar_llm()                  # tira o modelo do Ollama da VRAM (ou da RAM, no modo CPU) antes do Demucs
            if not config.usar_gpu():
                try:
                    import psutil
                    livre = psutil.virtual_memory().available / 2**30
                    print(f"[preparo] modo CPU/RAM · RAM livre {livre:.1f} GB")
                    if livre < 3.0:
                        print("[preparo] AVISO: pouca RAM livre; feche navegador/jogos. A preparação pode ficar muito lenta.")
                        t.update(etapa=f"Pouca RAM livre ({livre:.1f} GB): feche outros programas para acelerar…")
                except Exception:
                    pass
            with GPU:
                slug = preparo.preparar(src, titulo, idioma, cb, letra, artista, auto_letra)
            t.update(estado="concluida", slug=slug, progresso=100, etapa="Pronta para cantar!")
        except Exception as e:
            traceback.print_exc()
            t.update(estado="erro", etapa=f"Erro: {e}")
        finally:
            Path(src).unlink(missing_ok=True)


# ---------------------------------------------------------------- rotas
@app.get("/")
def index():
    return FileResponse(config.STATIC / "index.html")


def _hardware() -> dict:
    hw = {"dispositivo_config": config.DISPOSITIVO, "usando_gpu": config.usar_gpu(), "gpu": None,
          "vram_total_gb": None, "vram_livre_gb": None, "ram_total_gb": None, "ram_livre_gb": None,
          "cpu_nucleos": os.cpu_count()}
    try:
        import psutil
        vm = psutil.virtual_memory()
        hw.update(ram_total_gb=round(vm.total / 2**30, 1), ram_livre_gb=round(vm.available / 2**30, 1),
                  ram_app_gb=round(psutil.Process().memory_info().rss / 2**30, 2))
    except Exception:
        pass
    try:
        import torch
        if torch.cuda.is_available():
            livre, total = torch.cuda.mem_get_info()
            hw.update(gpu=torch.cuda.get_device_name(0), vram_total_gb=round(total / 2**30, 1), vram_livre_gb=round(livre / 2**30, 1))
    except Exception:
        pass
    if hw["gpu"] is None and config.DISPOSITIVO == "cpu":
        hw["gpu_oculta"] = True                    # há GPU, mas o modo CPU foi escolhido
    return hw


@app.get("/api/status")
def status():
    import professor

    ok, modelo = professor.ollama_status()
    hw = _hardware()
    return {"gpu": hw["gpu"], "ollama": ok, "modelo_ok": modelo, "modelo_llm": config.OLLAMA_MODEL,
            "modo": "gpu" if hw["usando_gpu"] else "cpu", "hardware": hw}


@app.post("/api/audio/testar")
def audio_testar(audio: UploadFile = File(...)):
    """Teste de microfone: o servidor recebe a gravação (temporária) e a analisa com o mesmo
    pipeline da nota, para confirmar que a sua voz chega e é entendida de ponta a ponta."""
    import librosa

    import analise

    tmp = config.TMP / f"mic_{uuid.uuid4().hex}.wav"
    tmp.write_bytes(audio.file.read())
    try:
        y, sr = sf.read(str(tmp), dtype="float32", always_2d=True)
    except Exception as e:
        raise HTTPException(400, f"Não consegui ler a gravação de teste: {e}")
    finally:
        tmp.unlink(missing_ok=True)
    y = y.mean(axis=1)
    if sr != analise.SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=analise.SR)
    dur = len(y) / analise.SR
    if dur < 0.5:
        raise HTTPException(400, "Gravação de teste curta demais.")
    pico = float(np.max(np.abs(y)) + 1e-9)
    rms = float(np.sqrt(np.mean(y ** 2)) + 1e-9)
    out = {"duracao_s": round(dur, 2), "pico_db": round(20 * float(np.log10(pico)), 1),
           "rms_db": round(20 * float(np.log10(rms)), 1), "clip_pct": round(float(np.mean(np.abs(y) > 0.985)) * 100, 2),
           "voz_pct": 0.0, "nota_mediana": None, "faixa": None, "pitch_ok": False}
    if pico < 1e-4:
        out["silencio_total"] = True
        return out
    try:
        ext = analise.extrair(y)
        m = ext["midi"][np.isfinite(ext["midi"])]
        out["voz_pct"] = round(100.0 * len(m) / max(1, len(ext["midi"])), 1)
        if len(m) >= 5:
            out["pitch_ok"] = True
            out["nota_mediana"] = analise._nota(np.median(m))
            out["faixa"] = [analise._nota(np.percentile(m, 5)), analise._nota(np.percentile(m, 95))]
    except Exception as e:
        out["erro_analise"] = str(e)[:200]
    return _py(out)


class ConfigIn(BaseModel):
    dispositivo: str | None = None
    ollama_modelo: str | None = None
    whisper_cpu: str | None = None
    liberar_llm_antes_de_preparar: bool | None = None
    threads_cpu: int | None = None


def _baixar_llm(nome):
    """Baixa no Ollama o modelo escolhido, se ainda não existir (em segundo plano)."""
    import professor

    ok, tem = professor.ollama_status()
    if ok and not tem:
        print(f"[ollama] baixando {nome}…")
        try:
            requests.post(f"{config.OLLAMA_URL}/api/pull", json={"name": nome, "stream": False}, timeout=3600)
            print(f"[ollama] {nome} pronto.")
        except Exception as e:
            print(f"[ollama] falha ao baixar {nome}:", e)


@app.get("/api/idiomas")
def listar_idiomas():
    import idiomas

    return idiomas.lista_publica()


@app.get("/api/configuracao")
def ler_config():
    return {"config": config.carregar_config(), "ativo": {"dispositivo": config.DISPOSITIVO, "usando_gpu": config.usar_gpu(),
            "ollama_modelo": config.OLLAMA_MODEL, "whisper_cpu": config.WHISPER_FALLBACK}, "hardware": _hardware()}


@app.put("/api/configuracao")
def gravar_config(body: ConfigIn):
    novo = {k: v for k, v in body.model_dump().items() if v is not None}
    if "dispositivo" in novo and novo["dispositivo"] not in ("auto", "gpu", "cpu"):
        raise HTTPException(400, "dispositivo deve ser auto, gpu ou cpu")
    cfg = config.salvar_config(novo)
    reiniciar = cfg["dispositivo"] != config.DISPOSITIVO or cfg["whisper_cpu"] != config.WHISPER_FALLBACK
    config.CFG.update(cfg)
    if cfg["ollama_modelo"] != config.OLLAMA_MODEL:
        config.OLLAMA_MODEL = cfg["ollama_modelo"]        # o modelo do professor vale na hora
        threading.Thread(target=_baixar_llm, args=(cfg["ollama_modelo"],), daemon=True).start()
    diagnostico.evento("configuracao", "", **cfg)
    return {"config": cfg, "reiniciar": reiniciar}


@app.post("/api/preparar")
def preparar(audio: UploadFile = File(...), titulo: str = Form(""), idioma: str = Form("auto"), letra: str = Form(""),
             artista: str = Form(""), auto_letra: bool = Form(True)):
    ext = Path(audio.filename or "a.mp3").suffix.lower() or ".mp3"
    src = config.TMP / f"up_{uuid.uuid4().hex}{ext}"
    with open(src, "wb") as f:
        while chunk := audio.file.read(1 << 20):
            f.write(chunk)
    tid = uuid.uuid4().hex[:12]
    nome = " - ".join(x for x in (artista.strip(), titulo.strip()) if x) or (audio.filename or "música")
    TAREFAS[tid] = {"id": tid, "nome": nome, "estado": "na_fila", "progresso": 0, "etapa": "Na fila…", "slug": None,
                    "criado": time.time()}
    FILA.put((tid, str(src), titulo or Path(audio.filename or "musica").stem, idioma, letra, artista, auto_letra))
    return {"tarefa": tid}


@app.get("/api/tarefas")
def tarefas():
    lim = time.time() - 3 * 3600
    for k in [k for k, v in TAREFAS.items() if v.get("criado", 0) < lim and v["estado"] in ("concluida", "erro")]:
        TAREFAS.pop(k, None)
    return sorted(TAREFAS.values(), key=lambda t: t.get("criado", 0))


@app.get("/api/tarefas/{tid}")
def tarefa(tid: str):
    if tid not in TAREFAS:
        raise HTTPException(404, "Tarefa inexistente")
    return TAREFAS[tid]


@app.get("/api/musicas")
def musicas():
    return bib.listar()


@app.get("/api/artistas")
def artistas():
    return sorted({m["artista"] for m in bib.listar(todas=True)}, key=bib.chave_ordem)


class InfoIn(BaseModel):
    artista: str
    titulo: str


@app.put("/api/musicas/{slug}/info")
def renomear(slug: str, body: InfoIn):
    _check(slug)
    if not body.titulo.strip():
        raise HTTPException(400, "Informe o nome da música.")
    import backup

    with GPU:                                   # não move arquivos durante uma preparação
        novo = bib.mover(slug, body.artista, body.titulo)
    if novo != slug:
        backup.renomear_slug_playlists(slug, novo)
    return {"ok": True, "slug": novo}


# ---------------------------------------------------------------- backup
@app.get("/api/backup")
def exportar_backup(slug: str = "", artista: str = "", tudo: bool = False):
    import backup

    todas = bib.listar()
    if slug:
        _check(slug)
        sel = [slug]
        nome = slug.replace(bib.SEP, " - ")
    elif artista:
        sel = [m["slug"] for m in todas if m["artista"] == artista]
        nome = artista
    elif tudo:
        sel, nome = [m["slug"] for m in todas], "biblioteca_completa"
    else:
        raise HTTPException(400, "Informe slug, artista ou tudo=1.")
    if not sel:
        raise HTTPException(404, "Nada para exportar.")
    zp = backup.exportar(sel, nome)
    arq = f"Palmiere_Karaoke_{bib.slugify(nome)}_{time.strftime('%Y%m%d')}.zip"
    threading.Timer(3600, lambda: zp.unlink(missing_ok=True)).start()
    return FileResponse(zp, media_type="application/zip", filename=arq)


@app.post("/api/backup/importar")
def importar_backup(arquivo: UploadFile = File(...), substituir: bool = Form(False)):
    import zipfile

    import backup

    tmp = config.TMP / f"imp_{uuid.uuid4().hex}.zip"
    with open(tmp, "wb") as f:
        while chunk := arquivo.file.read(1 << 20):
            f.write(chunk)
    try:
        with GPU:
            return backup.importar(tmp, substituir)
    except (ValueError, zipfile.BadZipFile) as e:
        raise HTTPException(400, str(e) or "Arquivo .zip inválido.")
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- playlists
class PlaylistIn(BaseModel):
    nome: str
    musicas: list[str]


@app.get("/api/playlists")
def listar_playlists():
    import backup

    return backup.playlists()


@app.put("/api/playlists")
def salvar_playlist(body: PlaylistIn):
    import backup

    try:
        return backup.salvar_playlist(body.nome, body.musicas)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/playlists/{nome}")
def excluir_playlist(nome: str):
    import backup

    return backup.excluir_playlist(nome)


@app.get("/api/musicas/{slug}")
def musica(slug: str):
    _check(slug)
    meta, leg = bib.carregar_meta(slug), bib.carregar_legenda(slug)
    import alinhamento

    if leg.get("refinada") != alinhamento.VERSAO_REFINO:
        letra = bib.carregar_letra(slug)
        r = leg.get("refinada")
        antiga = isinstance(r, bool) or not isinstance(r, int) or r < 3      # v3 → v4 só re-encaixa (rápido, sem GPU)
        if antiga and leg.get("fonte") == "letra_alinhada" and letra:
            try:
                f = np.load(bib.caminhos(slug)["pitch"])
                k = "_todas" if "midi_todas" in f.files else ""
                with GPU:
                    leg = alinhamento.alinhar(bib.caminhos(slug)["vocal"], letra, meta.get("idioma", "en"),
                                              alinhamento.mascara_voz(f["midi" + k], f["db" + k]))
            except Exception as e:
                print("[migração] realinhamento falhou:", e)
        leg = _refinar(slug, leg)
        bib.salvar_legenda(slug, leg, meta.get("titulo", ""))
        if meta.get("n_linhas") != len(leg["linhas"]):
            meta["n_linhas"] = len(leg["linhas"])
            bib.salvar_meta(slug, meta)
        (bib.caminhos(slug)["pitch"].with_name(bib.caminhos(slug)["pitch"].name.replace("_pitch.npz", "_aula.json"))).unlink(missing_ok=True)
    import vozes

    if vozes.precisa(leg) or (not leg.get("vozes", {}).get("segunda_separada") and bib.caminhos(slug)["segunda"].exists()):
        try:
            leg = vozes.classificar(slug, bib.carregar_legenda(slug))   # 1ª × 2ª voz por palavra
        except Exception as e:
            diagnostico.log.warning("classificação de vozes falhou em %s: %s", slug, e)
    leg.pop("letra", None)
    return {**meta, "legenda": leg, "urls": bib.urls(slug), "lrc": bib.para_lrc(leg), "letra": bib.carregar_letra(slug)}


def _ref_parte(slug, parte="principal"):
    """Features (midi, db) da voz que o usuário vai cantar: principal (padrão) ou segunda voz (dueto)."""
    c = bib.caminhos(slug)
    if parte == "segunda" and c["segunda"].exists():
        if not c["pitch_segunda"].exists():
            import preparo  # noqa: F401  (DLLs CUDA)
            import analise

            with GPU:
                if not c["pitch_segunda"].exists():
                    np.savez_compressed(c["pitch_segunda"], **analise.analisar_arquivo(c["segunda"]))
        f = np.load(c["pitch_segunda"])
        return f["midi"], f["db"]
    f = np.load(c["pitch"])
    return f["midi"], f["db"]


@app.get("/api/musicas/{slug}/pitch")
def pitch(slug: str, parte: str = "principal"):
    _check(slug)
    import alinhamento

    f = np.load(bib.caminhos(slug)["pitch"])
    k = "_todas" if "midi_todas" in f.files else ""
    voz = alinhamento.mascara_voz(f["midi" + k], f["db" + k])          # destaque da letra: todas as vozes
    m, db = _ref_parte(slug, parte)
    n = min(len(m), len(voz))
    m, db, voz = m[:n], db[:n], voz[:n]
    lead = alinhamento.mascara_voz(m, db)                               # linha de pitch: só a voz cantada
    ok = m[np.isfinite(m) & lead]
    lo, hi = (float(np.percentile(ok, 3)) - 3, float(np.percentile(ok, 97)) + 3) if len(ok) else (48.0, 72.0)
    # envelope da voz original (0–9 por quadro) e trechos cantados (início/fim) para a faixa de ritmo
    from scipy.ndimage import binary_closing, uniform_filter1d

    dball = f["db" + k][:n].astype(float)
    gate = max(float(np.percentile(dball, 95)) - 30.0, -60.0)
    topo = max(float(np.percentile(dball[voz], 99)) if voz.any() else gate + 30, gate + 6)
    env = uniform_filter1d(np.clip((dball - gate) / (topo - gate), 0, 1) * voz, 5)
    fech = binary_closing(voz, structure=np.ones(17, bool))
    d_ = np.diff(np.concatenate([[0], fech.astype(np.int8), [0]]))
    trechos = [[round(a / 50, 2), round(b / 50, 2)] for a, b in zip(np.where(d_ == 1)[0], np.where(d_ == -1)[0]) if b - a >= 15]
    return {"fps": 50, "lo": lo, "hi": hi, "voz": "".join("1" if v else "0" for v in voz), "parte": parte,
            "env": "".join(str(min(9, int(v * 10))) for v in env), "trechos": trechos,
            "so_principal": bool(f["so_principal"]) if "so_principal" in f.files else False,
            "midi": [None if not (np.isfinite(v) and lead[i]) else round(float(v), 1) for i, v in enumerate(m)]}


@app.get("/api/musicas/{slug}/transpor")
def transpor(slug: str, st: int = 0):
    import transposicao

    _check(slug)
    try:
        return transposicao.faixas(slug, st)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Falha ao transpor: {e}")


@app.get("/api/musicas/{slug}/sugestao_tom")
def sugestao_tom(slug: str):
    import aula

    _check(slug)
    try:
        return aula.sugestao_tom(slug)
    except Exception as e:
        raise HTTPException(400, str(e))


class LegendaIn(BaseModel):
    lrc: str


def _mascara_todas(slug):
    import alinhamento

    f = np.load(bib.caminhos(slug)["pitch"])
    k = "_todas" if "midi_todas" in f.files else ""
    return alinhamento.mascara_voz(f["midi" + k], f["db" + k])


def _alinhar_e_salvar(slug, letra, idioma="auto", forcar_base=True) -> dict:
    """Letra (sem tempos) → legenda sincronizada. Usa o alinhamento forçado e confere/conserta com a base de tempo
    (transcrição automática ou a legenda anterior, mesmo com o texto errado)."""
    import preparo
    import alinhamento
    import correcao
    import idiomas

    meta = bib.carregar_meta(slug)
    lang = idioma if idioma in idiomas.IDIOMAS else alinhamento.detectar_idioma(letra)
    c = bib.caminhos(slug)
    ativo = _mascara_todas(slug)
    base = correcao.base_da_musica(slug)
    tinha_base = base is not None
    try:
        with GPU:
            leg, base = correcao.alinhar_inteligente(
                c["vocal"], letra, lang, ativo, meta.get("duracao") or len(ativo) / 50, base_linhas=base,
                transcrever=lambda: preparo.transcrever(c["vocal"], lang), forcar_base=forcar_base)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if base and not tinha_base:
        correcao.salvar_base(slug, base)
    _refinar(slug, leg)
    leg.pop("vozes", None)
    bib.salvar_legenda(slug, leg, meta.get("titulo", ""))
    meta.update(n_linhas=len(leg["linhas"]), idioma=lang)
    bib.salvar_meta(slug, meta)
    diagnostico.evento("realinhamento", slug, **leg.get("diag", {}))
    try:
        diagnostico.analisar_sincronia(slug)
    except Exception as e:
        diagnostico.log.warning("diagnóstico pós-realinhamento falhou: %s", e)
    d = leg.get("diag", {})
    return {"ok": True, "linhas": len(leg["linhas"]), "lrc": bib.para_lrc(leg), "metodo": d.get("metodo"),
            "ancoras_pct": d.get("base_ancoras_pct", d.get("ancoras_pct")), "corrigidas": d.get("palavras_corrigidas_pela_base", 0),
            "baixa_confianca": sum(1 for l in leg["linhas"] if l.get("confianca", 1) < 0.15)}


@app.put("/api/musicas/{slug}/legenda")
def salvar_legenda(slug: str, body: LegendaIn):
    import correcao

    _check(slug)
    if not body.lrc.strip():
        raise HTTPException(400, "A legenda está vazia.")
    if not correcao.tem_tempos(body.lrc):          # letra colada sem [mm:ss]: a ferramenta calcula todos os tempos
        return {**_alinhar_e_salvar(slug, body.lrc), "modo": "alinhada"}
    meta, leg = bib.carregar_meta(slug), bib.carregar_legenda(slug)
    lang = leg.get("idioma") or meta.get("idioma") or "en"
    linhas = correcao.editar_lrc(body.lrc, leg["linhas"], meta.get("duracao", 0) or 9999, lang, _mascara_todas(slug))
    if not linhas:
        raise HTTPException(400, "Nenhuma linha válida.")
    leg["linhas"] = linhas
    _refinar(slug, leg)
    leg.pop("vozes", None)                       # reclassifica 1ª/2ª voz na próxima abertura
    diagnostico.evento("legenda_editada", slug, linhas=len(leg["linhas"]))
    bib.salvar_legenda(slug, leg, meta.get("titulo", ""))
    meta["n_linhas"] = len(leg["linhas"])
    bib.salvar_meta(slug, meta)
    return {"ok": True, "linhas": len(leg["linhas"]), "lrc": bib.para_lrc(leg), "modo": "editada"}


class AlinharIn(BaseModel):
    letra: str
    idioma: str = "auto"
    usar_base: bool = True


@app.post("/api/musicas/{slug}/alinhar")
def alinhar(slug: str, body: AlinharIn):
    _check(slug)
    if not body.letra.strip():
        raise HTTPException(400, "Cole a letra oficial.")
    return _alinhar_e_salvar(slug, body.letra, body.idioma, forcar_base=body.usar_base)


class BuscaIn(BaseModel):
    consulta: str = ""


@app.post("/api/musicas/{slug}/buscar_letra")
def buscar_letra(slug: str, body: BuscaIn):
    import letras

    _check(slug)
    meta = bib.carregar_meta(slug)
    consulta = body.consulta.strip() or meta.get("titulo", "")
    try:
        achou = letras.buscar(consulta, meta.get("duracao"))
    except Exception as e:
        print("[letras] LRCLIB indisponível:", e)
        return {"encontrada": False, "consulta": letras.limpar_consulta(consulta), "offline": True}
    if not achou:
        return {"encontrada": False, "consulta": letras.limpar_consulta(consulta)}
    return {"encontrada": True, **achou}


class VerificarIn(BaseModel):
    ok: bool


@app.post("/api/musicas/{slug}/verificar")
def verificar(slug: str, body: VerificarIn):
    _check(slug)
    meta = bib.carregar_meta(slug)
    meta["letra_verificada"] = body.ok
    bib.salvar_meta(slug, meta)
    return {"ok": True}


@app.post("/api/musicas/{slug}/voz_principal")
def isolar_voz_principal(slug: str):
    import preparo
    import voz_principal

    _check(slug)
    if not voz_principal.disponivel():
        raise HTTPException(400, "Instale o separador: .venv\\Scripts\\python.exe -m pip install \"audio-separator[%s]\" -c constraints.txt" % ("gpu" if config.usar_gpu() else "cpu"))
    meta = bib.carregar_meta(slug)
    meta.pop("voz_principal_tentada", None)
    bib.salvar_meta(slug, meta)
    with GPU:
        ok = preparo.garantir_voz_principal(slug)
    if not ok:
        raise HTTPException(500, "Não foi possível isolar a voz principal (veja o terminal).")
    return {"ok": True, "urls": bib.urls(slug)}


@app.delete("/api/musicas/{slug}")
def excluir(slug: str):
    _check(slug)
    bib.excluir(slug)
    return {"ok": True}


def _avaliar_core(slug, dados: bytes, inicio: float, taxa: float, profundo: bool, transpor: int = 0,
                  parte: str = "principal", aprender_perfil: bool = True):
    """Decodifica a gravação (temporária), extrai a voz e compara com o vocal original."""
    import librosa

    import analise

    _check(slug)
    tmp = config.TMP / f"rec_{uuid.uuid4().hex}.wav"
    tmp.write_bytes(dados)
    try:
        y, sr = sf.read(str(tmp), dtype="float32", always_2d=True)
    finally:
        tmp.unlink(missing_ok=True)  # gravação é temporária
    y = y.mean(axis=1)
    if sr != analise.SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=analise.SR)
    if len(y) < analise.SR * 2:
        raise HTTPException(400, "Gravação curta demais para avaliar.")
    c = bib.caminhos(slug)
    meta, leg = bib.carregar_meta(slug), bib.carregar_legenda(slug)
    m_ref, db_ref = _ref_parte(slug, parte)           # referência = voz cantada (principal, sem a segunda voz)
    ref = {"midi": m_ref + float(transpor), "db": db_ref}   # tom transposto desloca a referência
    usr = analise.extrair(y)
    try:
        res = analise.pontuar(ref, usr, int(round(inicio * analise.FPS)), taxa, leg["linhas"], profundo=profundo)
    except ValueError as e:
        raise HTTPException(400, str(e))
    res["dicas"] = analise.dicas(res)
    ls = res.get("linhas") or []
    completa = res["detalhes"]["duracao_s"] >= 0.6 * (meta.get("duracao") or 1e9)
    res["_trecho"] = "música completa" if completa else (f"linhas {ls[0]['i'] + 1}–{ls[-1]['i'] + 1}" if ls else "trecho")
    ext = res.get("profundo", {}).get("extensao_voce_midi")
    res["transpor"], res["parte"] = int(transpor), parte
    d = res["detalhes"]
    diagnostico.evento("avaliacao", slug, nota=res["nota"], latencia_s=d.get("latencia_s"), desvio_ritmo_s=d.get("desvio_ritmo_s"),
                       duracao_s=d.get("duracao_s"), inicio=round(float(inicio), 2), taxa=taxa, transpor=int(transpor), parte=parte,
                       presenca=res["sub"]["presenca"], ritmo=res["sub"]["ritmo"])
    if aprender_perfil and ext and res["sub"]["presenca"] >= 40:
        import aula
        aula.atualizar_perfil(ext[0], ext[1], res["nota"])   # aprende a extensão real do aluno
    return res, meta


@app.post("/api/avaliar")
def avaliar(slug: str = Form(...), modo: str = Form("karaoke"), inicio: float = Form(0.0),
            taxa: float = Form(1.0), idioma_prof: str = Form("auto"), transpor: int = Form(0),
            parte: str = Form("principal"), audio: UploadFile = File(...)):
    import professor

    festa = modo == "festa"
    res, meta = _avaliar_core(slug, audio.file.read(), inicio, taxa, profundo=(modo == "treino"),
                              transpor=transpor, parte=parte, aprender_perfil=not festa)
    if festa:
        return _py(res)               # outros cantores: não entra no seu histórico nem no recorde
    _registrar(slug, res, modo)
    if modo == "treino":
        lang = _lang_prof(idioma_prof, meta)
        res["idioma_prof"] = lang
        res["professor"] = professor.conselho(res, meta, lang)
    elif res["nota"] > (meta.get("recorde") or 0) and res["detalhes"]["duracao_s"] > 0.6 * (meta.get("duracao") or 0):
        meta["recorde"] = res["nota"]
        bib.salvar_meta(slug, meta)
        res["recorde"] = True
    return _py(res)


# ---------------------------------------------------------------- Aprendendo a cantar
@app.get("/api/aula/sugerir")
def aula_sugerir(nivel: str = "iniciante", excluir: str = ""):
    import aula

    slug = aula.sugerir(nivel if nivel in aula.NIVEIS else "iniciante", excluir or None)
    if not slug:
        raise HTTPException(404, "Prepare ao menos uma música na aba Preparação.")
    return {"slug": slug}


class PlanoIn(BaseModel):
    slug: str
    nivel: str = "iniciante"
    idioma_prof: str = "auto"


@app.post("/api/aula/plano")
def aula_plano(body: PlanoIn):
    import aula

    _check(body.slug)
    import preparo

    with GPU:
        preparo.garantir_voz_principal(body.slug)   # aula sempre sobre a voz principal
    lang = _lang_prof(body.idioma_prof, bib.carregar_meta(body.slug))
    try:
        p = aula.plano(body.slug, body.nivel, lang)
    except ValueError as e:
        raise HTTPException(400, str(e))
    p["idioma_prof"] = lang
    return _py(p)


class AquecIn(BaseModel):
    slug: str
    nivel: str = "iniciante"
    idioma_prof: str = "auto"
    genero: str = "feminina"


@app.post("/api/aula/aquecimento")
def aula_aquecimento(body: AquecIn):
    import aula

    _check(body.slug)
    lang = _lang_prof(body.idioma_prof, bib.carregar_meta(body.slug))
    return aula.aquecimento(body.slug, body.nivel, lang, body.genero)


@app.post("/api/aula/praticar")
def aula_praticar(slug: str = Form(...), nivel: str = Form("iniciante"), inicio: float = Form(0.0),
                  taxa: float = Form(1.0), idioma_prof: str = Form("auto"), passo: str = Form("{}"),
                  transpor: int = Form(0), audio: UploadFile = File(...)):
    import json as _json

    import aula

    res, meta = _avaliar_core(slug, audio.file.read(), inicio, taxa, profundo=True, transpor=transpor)
    _registrar(slug, res, "aula", nivel)
    lang = _lang_prof(idioma_prof, meta)
    try:
        p = _json.loads(passo)
    except Exception:
        p = {}
    meta_nivel = aula.NIVEIS.get(nivel, aula.NIVEIS["iniciante"])["meta"]
    res["aprovado"] = res["nota"] >= meta_nivel
    res["meta"] = meta_nivel
    res["professor"] = aula.feedback_passo(res, p, nivel, lang)
    res["idioma_prof"] = lang
    return _py(res)


# ---------------------------------------------------------------- progresso
CATS = ("afinacao", "ritmo", "presenca", "estabilidade", "dinamica")


def _resumo_hist(h):
    notas = [x["nota"] for x in h]
    ini, fim = notas[:3], notas[-3:]
    return {
        "tentativas": len(h), "primeira": notas[0], "ultima": notas[-1], "melhor": max(notas),
        "media": round(float(np.mean(notas)), 1),
        "evolucao": round(float(np.mean(fim) - np.mean(ini)), 1) if len(notas) >= 2 else 0.0,
        "melhor_completa": max([x["nota"] for x in h if x.get("completa")] or [None], key=lambda v: v or -1),
        "sub": {c: round(float(np.mean([x["sub"][c] for x in h])), 1) for c in CATS},
        "sub_recente": {c: round(float(np.mean([x["sub"][c] for x in h[-3:]])), 1) for c in CATS},
        "ultima_data": h[-1]["data"], "serie": notas[-30:],
        "modos": {m: sum(1 for x in h if x["modo"] == m) for m in ("karaoke", "treino", "aula")},
    }


@app.get("/api/progresso")
def progresso():
    import aula

    musicas, todas = [], []
    for s in bib.listar():
        h = bib.carregar_historico(s["slug"])
        if not h:
            musicas.append({"slug": s["slug"], "titulo": s["titulo"], "artista": s["artista"], "idioma": s["idioma"], "tentativas": 0})
            continue
        todas += h
        musicas.append({"slug": s["slug"], "titulo": s["titulo"], "artista": s["artista"], "idioma": s["idioma"], **_resumo_hist(h)})
    glob = {"tentativas": len(todas)}
    if todas:
        todas.sort(key=lambda x: x["data"])
        medias = {c: round(float(np.mean([x["sub"][c] for x in todas])), 1) for c in CATS}
        glob.update(media=round(float(np.mean([x["nota"] for x in todas])), 1), sub=medias,
                    forte=max(medias, key=medias.get), fraco=min(medias, key=medias.get),
                    serie=[{"data": x["data"], "nota": x["nota"]} for x in todas[-60:]],
                    semana=sum(1 for x in todas if x["data"] >= time.strftime("%Y-%m-%d", time.localtime(time.time() - 7 * 86400))))
    p = aula.carregar_perfil()
    if p.get("lo"):
        glob["extensao"] = f"{aula.nota_nome(p['lo'])} a {aula.nota_nome(p['hi'])}"
    # mesma ordem da biblioteca: artista e música em ordem alfabética
    return _py({"global": glob, "musicas": musicas})


@app.get("/api/progresso/{slug}")
def progresso_musica(slug: str):
    _check(slug)
    return bib.carregar_historico(slug)


@app.delete("/api/progresso/{slug}")
def progresso_zerar(slug: str):
    _check(slug)
    bib.zerar_historico(slug)
    return {"ok": True}


@app.get("/api/aula/perfil")
def aula_perfil():
    import aula

    p = aula.carregar_perfil()
    if not p.get("lo"):
        return {"tem_perfil": False}
    return {"tem_perfil": True, "extensao": f"{aula.nota_nome(p['lo'])} a {aula.nota_nome(p['hi'])}", "sessoes": p.get("sessoes", 0)}


class FalaIn(BaseModel):
    texto: str
    idioma: str = "pt"
    genero: str = "feminina"
    idioma_musica: str = "en"


@app.post("/api/falar")
def falar(body: FalaIn):
    import professor

    y = professor.falar_misto(body.texto[:3000], body.genero, body.idioma_musica)
    return {"url": professor.salvar_tmp(y)}


class DemoIn(BaseModel):
    slug: str
    linha: int = 0
    idioma_prof: str = "auto"
    genero: str = "feminina"


@app.post("/api/demo")
def demo(body: DemoIn):
    import professor

    _check(body.slug)
    lang = _lang_prof(body.idioma_prof, bib.carregar_meta(body.slug))
    return professor.demonstracao(body.slug, body.linha, lang, body.genero)


# ---------------------------------------------------------------- diagnóstico de sincronia e logs
@app.get("/api/diagnostico")
def diag_geral():
    return diagnostico.geral()


@app.get("/api/diagnostico/pacote")
def diag_pacote_geral():
    zp = diagnostico.pacote("")
    threading.Timer(3600, lambda: zp.unlink(missing_ok=True)).start()
    return FileResponse(zp, media_type="application/zip", filename=f"Palmiere_Karaoke_diagnostico_{time.strftime('%Y%m%d_%H%M')}.zip")


@app.get("/api/diagnostico/{slug}")
def diag_musica(slug: str):
    _check(slug)
    try:
        return diagnostico.analisar_sincronia(slug)
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Falha no diagnóstico: {e}")


@app.get("/api/diagnostico/{slug}/pacote")
def diag_pacote(slug: str):
    _check(slug)
    zp = diagnostico.pacote(slug)
    threading.Timer(3600, lambda: zp.unlink(missing_ok=True)).start()
    return FileResponse(zp, media_type="application/zip", filename=f"diagnostico_{slug}_{time.strftime('%Y%m%d_%H%M')}.zip")


class SessaoIn(BaseModel):
    sessao: dict


@app.post("/api/diagnostico/{slug}/sessao")
def diag_sessao(slug: str, body: SessaoIn):
    _check(slug)
    sess = body.sessao
    total = diagnostico.salvar_marcas(slug, sess) if sess.get("marcas") else None
    diagnostico.evento("sessao_player", slug, **{k: v for k, v in sess.items() if k != "marcas"},
                       marcas=[{"t": m.get("t"), "tipo": m.get("tipo")} for m in sess.get("marcas", [])][:30])
    return {"ok": True, "marcas_total": total}


class DeslocarIn(BaseModel):
    ms: int


@app.post("/api/musicas/{slug}/deslocar")
def deslocar_legenda(slug: str, body: DeslocarIn):
    _check(slug)
    if abs(body.ms) > 5000:
        raise HTTPException(400, "Deslocamento grande demais (máx. 5 s).")
    n = diagnostico.deslocar(slug, body.ms)
    return {"ok": True, "linhas": n, "lrc": bib.para_lrc(bib.carregar_legenda(slug)), "diagnostico": diagnostico.analisar_sincronia(slug)}


app.mount("/static", StaticFiles(directory=str(config.STATIC)), name="static")
app.mount("/musicas", StaticFiles(directory=str(config.MUSICAS)), name="musicas")
app.mount("/tmpaudio", StaticFiles(directory=str(config.TMP)), name="tmpaudio")


# ---------------------------------------------------------------- inicialização
def _vendor():
    dst = config.STATIC / "vendor" / "wavesurfer.min.js"
    if dst.exists() and dst.stat().st_size > 1000:
        return
    try:
        r = requests.get(config.WAVESURFER_URL, timeout=30)
        r.raise_for_status()
        dst.write_bytes(r.content)
        print("wavesurfer.js salvo localmente.")
    except Exception as e:
        print("Aviso: não foi possível baixar wavesurfer.js agora (usará CDN):", e)


def _limpar_tmp():
    lim = time.time() - 6 * 3600
    for p in config.TMP.glob("*"):
        try:
            if p.is_file() and p.stat().st_mtime < lim:
                p.unlink()
        except OSError:
            pass


def baixar_modelos():
    import preparo  # noqa: F401  (configura DLLs)
    import professor
    from demucs.pretrained import get_model
    from faster_whisper import download_model

    print("1/4 Demucs…")
    get_model(config.DEMUCS_MODEL)
    print("2/4 Whisper…")
    if config.usar_gpu():
        download_model(config.WHISPER_MODEL)
    download_model(config.WHISPER_FALLBACK)            # usado no modo CPU (e se a GPU falhar)
    print("3/4 Alinhador de letras (MMS_FA, ~1.2 GB)…")
    import torchaudio
    torchaudio.pipelines.MMS_FA.get_model(with_star=False)
    print("4/4 Kokoro (pt e en)…  + modelo de voz principal")
    try:
        import voz_principal
        voz_principal.testar_gpu()
        from audio_separator.separator import Separator
        Separator(model_file_dir=str(config.MODELOS / "uvr")).load_model(model_filename=config.LEAD_MODEL)
    except Exception as e:
        print("  (separador de voz principal indisponível:", e, ")")
    import idiomas

    frases = {"pt": "Olá, vamos cantar.", "en": "Hello, let's sing.", "es": "Hola, vamos a cantar.",
              "fr": "Bonjour, chantons.", "it": "Ciao, cantiamo.", "ja": "こんにちは、歌いましょう。"}
    for cod, frase in frases.items():                     # baixa as vozes de cada idioma
        try:
            ok = professor.falar(frase, cod) is not None
            print(f"   voz {idiomas.IDIOMAS[cod]['nome']}: {'ok' if ok else 'indisponível'}")
        except Exception as e:
            print(f"   voz {idiomas.IDIOMAS[cod]['nome']}: falhou ({e})")
    print("   japonês (romaji):", "ok" if idiomas.ja_disponivel() else "pykakasi ausente")
    print("Modelos prontos.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--baixar-modelos", action="store_true")
    a = ap.parse_args()
    diagnostico.configurar()
    _vendor()
    if a.baixar_modelos:
        baixar_modelos()
        sys.exit(0)
    _limpar_tmp()
    bib.migrar_antigas()
    threading.Thread(target=lambda: __import__("subprocess").run(          # mantém o pacote de contexto para IA atualizado
        [sys.executable, str(config.BASE / "ai_context" / "gerar_contexto.py")], capture_output=True), daemon=True).start()
    threading.Thread(target=_worker, daemon=True).start()
    url = f"http://{config.HOST}:{config.PORT}"
    print(f"\n  Palmiere_Karaoke rodando em {url}\n  (feche esta janela para encerrar)\n")
    threading.Timer(2.0, lambda: webbrowser.open(url)).start()
    import uvicorn

    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")
