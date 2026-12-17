"""Palmiere_Karaoke — configurações globais.
Importe este módulo ANTES de torch/transformers: ele fixa os caches de modelos na pasta do projeto."""
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent
MUSICAS = BASE / "musicas"          # pasta principal das canções preparadas
TMP = BASE / "tmp"                  # gravações e áudios temporários
STATIC = BASE / "static"
MODELOS = BASE / "modelos"          # cache local de modelos (HF, torch hub)

for _p in (MUSICAS, TMP, MODELOS, STATIC / "vendor"):
    _p.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------- configurações do usuário
# configuracao.json (editável pela tela ⚙ Configurações). "dispositivo":
#   "auto" → usa a GPU NVIDIA se existir, senão CPU/RAM
#   "gpu"  → exige GPU
#   "cpu"  → tudo em CPU/RAM, mesmo havendo GPU (a GPU fica invisível para este processo)
import json as _json

ARQ_CONFIG = BASE / "configuracao.json"
PADRAO = {"dispositivo": "auto", "ollama_modelo": "qwen2.5:7b", "whisper_cpu": "small",
          "liberar_llm_antes_de_preparar": True, "threads_cpu": 0}


def carregar_config() -> dict:
    try:
        return {**PADRAO, **_json.loads(ARQ_CONFIG.read_text(encoding="utf-8"))}
    except Exception:
        return dict(PADRAO)


def salvar_config(novo: dict) -> dict:
    cfg = {**carregar_config(), **{k: v for k, v in novo.items() if k in PADRAO}}
    ARQ_CONFIG.write_text(_json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return cfg


CFG = carregar_config()
DISPOSITIVO = os.environ.get("PK_DISPOSITIVO", CFG["dispositivo"]).lower()
if DISPOSITIVO == "cpu":
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"        # precisa vir ANTES de importar torch/onnxruntime


def usar_gpu() -> bool:
    """True se este processo vai rodar os modelos na GPU (respeita o modo CPU forçado)."""
    if DISPOSITIVO == "cpu":
        return False
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


if (BASE / "bin").exists():                           # ffmpeg.exe copiado pelo instalador
    os.environ["PATH"] = str(BASE / "bin") + os.pathsep + os.environ.get("PATH", "")

os.environ.setdefault("HF_HOME", str(MODELOS / "hf"))
os.environ.setdefault("TORCH_HOME", str(MODELOS / "torch"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

HOST = os.environ.get("PK_HOST", "127.0.0.1")
PORT = int(os.environ.get("PK_PORT", "7865"))

# Separação vocal / instrumental
DEMUCS_MODEL = os.environ.get("PK_DEMUCS", "htdemucs")

# Separação voz principal × segunda voz (backing vocals) — modelo de karaokê UVR
LEAD_MODEL = os.environ.get("PK_LEAD_MODEL", "UVR_MDXNET_KARA_2.onnx")

# Transcrição (faster-whisper). turbo = rápido e preciso em 8 GB de VRAM
WHISPER_MODEL = os.environ.get("PK_WHISPER", "large-v3-turbo")
WHISPER_FALLBACK = os.environ.get("PK_WHISPER_CPU", CFG["whisper_cpu"])

# LLM local (Ollama) — até 7B
OLLAMA_URL = os.environ.get("PK_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("PK_OLLAMA_MODEL", CFG["ollama_modelo"])

# Vozes Kokoro por idioma e gênero
VOZES = {
    "pt": {"feminina": "pf_dora", "masculina": "pm_alex"},
    "en": {"feminina": "af_heart", "masculina": "am_michael"},
}

WAVESURFER_URL = "https://unpkg.com/wavesurfer.js@7/dist/wavesurfer.min.js"


def configurar_threads():
    """Em CPU, usa todos os núcleos menos um (mantém o Windows e o navegador responsivos)."""
    try:
        import torch
        n = int(CFG.get("threads_cpu") or 0) or max(1, (os.cpu_count() or 4) - 1)
        torch.set_num_threads(n)
        return n
    except Exception:
        return None
