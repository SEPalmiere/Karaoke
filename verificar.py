"""Palmiere_Karaoke — verificação da instalação. Uso: python verificar.py
Testa cada componente, mostra ✔ / ⚠ / ✖ e grava logs/verificacao.json. Sai com código 1 se algo essencial falhar."""
import importlib
import json
import sys
import time
import traceback
from pathlib import Path

import config  # primeiro: aplica modo CPU/GPU e caches

RES = []


def checar(nome, essencial=True):
    def deco(fn):
        t0 = time.perf_counter()
        try:
            det = fn() or ""
            st = "ok"
        except AvisoErr as e:
            det, st = str(e), "aviso"
        except Exception as e:
            det, st = f"{type(e).__name__}: {e}", "falha" if essencial else "aviso"
            if essencial:
                traceback.print_exc(limit=1)
        RES.append({"item": nome, "status": st, "detalhe": str(det)[:300], "essencial": essencial,
                    "s": round(time.perf_counter() - t0, 2)})
        print(f"  {'✔' if st == 'ok' else '⚠' if st == 'aviso' else '✖'} {nome:34} {det}")
        return fn
    return deco


class AvisoErr(Exception):
    pass


print("\nVerificando o Palmiere_Karaoke…")


@checar("Python 3.11")
def _():
    v = sys.version_info
    if (v.major, v.minor) != (3, 11):
        raise AvisoErr(f"{sys.version.split()[0]} (recomendado 3.11)")
    return sys.version.split()[0]


@checar("PyTorch")
def _():
    import torch
    return f"{torch.__version__} · {'CUDA ' + torch.version.cuda if torch.version.cuda else 'CPU'}"


@checar("Processamento (GPU/CPU)")
def _():
    import torch
    if config.DISPOSITIVO == "gpu" and not torch.cuda.is_available():
        raise RuntimeError("modo GPU escolhido, mas a CUDA não está disponível (driver NVIDIA? PyTorch CPU?)")
    if config.usar_gpu():
        livre, total = torch.cuda.mem_get_info()
        return f"GPU {torch.cuda.get_device_name(0)} · {total / 2**30:.1f} GB VRAM"
    return f"CPU/RAM (modo {config.DISPOSITIVO}) · {config.configurar_threads()} threads"


for mod, nome, ess in [("librosa", "librosa (áudio)", True), ("soundfile", "soundfile", True), ("demucs.pretrained", "Demucs (separação)", True),
                       ("faster_whisper", "faster-whisper", True), ("torchaudio", "torchaudio (alinhador)", True),
                       ("torchcrepe", "torchcrepe (melodia)", False), ("kokoro", "Kokoro (voz do professor)", False),
                       ("fastapi", "FastAPI", True), ("uvicorn", "Uvicorn", True), ("multipart", "python-multipart", True),
                       ("psutil", "psutil (memória)", False), ("num2words", "num2words", False)]:
    checar(nome, ess)(lambda mod=mod: getattr(importlib.import_module(mod.split(".")[0]), "__version__", "ok"))


@checar("ONNX Runtime")
def _():
    import onnxruntime as ort
    if not hasattr(ort, "InferenceSession"):
        raise RuntimeError("pacote corrompido — rode: instalar_e_rodar.bat reinstalar")
    return f"{ort.__version__} · {', '.join(p.replace('ExecutionProvider', '') for p in ort.get_available_providers())}"


@checar("ONNX Runtime na GPU", essencial=False)
def _():
    if not config.usar_gpu():
        return "não se aplica (modo CPU)"
    import voz_principal
    if not voz_principal.testar_gpu():
        raise AvisoErr("ONNX na CPU (funciona, mais lento). Rode corrigir_onnx_gpu.bat")
    return "CUDA ativa"


@checar("Separador de voz principal", essencial=False)
def _():
    import voz_principal
    if not voz_principal.disponivel():
        raise AvisoErr("indisponível: a nota usará o vocal completo")
    return "audio-separator ok"


@checar("FFmpeg")
def _():
    import imageio_ffmpeg
    exe = imageio_ffmpeg.get_ffmpeg_exe()
    if not Path(exe).exists():
        raise RuntimeError("ffmpeg não encontrado")
    return Path(exe).name


@checar("setuptools / pkg_resources")
def _():
    import pkg_resources  # noqa: F401  (librosa 0.10 precisa)
    from importlib import metadata
    return metadata.version("setuptools")


@checar("Idiomas", essencial=False)
def _():
    import idiomas
    sem_voz = [i["nome"] for i in idiomas.lista_publica() if not i["voz"]]
    ja = "japonês com romaji" if idiomas.ja_disponivel() else "japonês SEM romaji (pip install pykakasi)"
    msg = f"7 idiomas · {ja} · sem voz do professor: {', '.join(sem_voz) or 'nenhum'}"
    if not idiomas.ja_disponivel():
        raise AvisoErr(msg)
    return msg


@checar("Ollama (professor)", essencial=False)
def _():
    import urllib.request
    try:
        with urllib.request.urlopen(f"{config.OLLAMA_URL}/api/tags", timeout=3) as r:
            nomes = [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
        ok = True
    except Exception:
        ok, nomes = False, []
    base = config.OLLAMA_MODEL.split(":")[0]
    tem = any(n == config.OLLAMA_MODEL or n.startswith(base) for n in nomes)
    if not ok:
        raise AvisoErr("Ollama não está rodando (o .bat inicia sozinho); professor em modo básico")
    if not tem:
        raise AvisoErr(f"modelo {config.OLLAMA_MODEL} não baixado: ollama pull {config.OLLAMA_MODEL}")
    return config.OLLAMA_MODEL


@checar("Modelos baixados", essencial=False)
def _():
    falta = []
    if not list((config.MODELOS / "torch" / "hub" / "checkpoints").glob("*.th")):
        falta.append("Demucs")
    hf = config.MODELOS / "hf" / "hub"
    if not list(hf.glob("models--*whisper*")) and not list(hf.glob("models--mobiuslabsgmbh*")):
        falta.append("Whisper")
    if not list(hf.glob("models--hexgrad--Kokoro-82M")):
        falta.append("Kokoro")
    if not list((config.MODELOS / "torch" / "hub" / "checkpoints").glob("*mms*")) and not list((config.MODELOS / "torch").rglob("*model.pt")):
        falta.append("alinhador MMS")
    if falta:
        raise AvisoErr("ainda não baixados: " + ", ".join(falta) + " (baixam no primeiro uso)")
    return "todos em cache"


falhas = [r for r in RES if r["status"] == "falha"]
avisos = [r for r in RES if r["status"] == "aviso"]
(config.BASE / "logs").mkdir(exist_ok=True)
(config.BASE / "logs" / "verificacao.json").write_text(json.dumps({
    "data": time.strftime("%Y-%m-%d %H:%M:%S"), "modo": config.DISPOSITIVO, "usando_gpu": config.usar_gpu(),
    "resultado": "falha" if falhas else "ok", "itens": RES}, ensure_ascii=False, indent=1), encoding="utf-8")
print()
if falhas:
    print(f"✖ {len(falhas)} item(ns) essencial(is) com falha: " + ", ".join(r["item"] for r in falhas))
    print("  Detalhes em logs\\instalacao.log e logs\\verificacao.json. Rode: instalar_e_rodar.bat reinstalar")
    sys.exit(1)
print(f"✔ Tudo pronto{f' ({len(avisos)} aviso(s), não impedem o uso)' if avisos else ''}.")
