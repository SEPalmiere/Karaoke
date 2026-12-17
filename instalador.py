"""Palmiere_Karaoke — instalador completo (executado pelo instalar_e_rodar.bat com o Python do .venv).

Uso:  python instalador.py [--modo auto|gpu|cpu] [--so-onnx] [--sem-modelos]

Etapas: detecta GPU NVIDIA → PyTorch certo (CUDA 12.1 ou CPU) → dependências com versões fixadas →
ONNX Runtime único e compatível → FFmpeg → Ollama + modelo do professor → modelos de áudio → verificação.
Tudo é registrado em logs/instalacao.log. Pode ser executado de novo a qualquer momento: só corrige o que falta."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
LOGS = BASE / "logs"
LOGS.mkdir(exist_ok=True)
LOG = LOGS / "instalacao.log"
PY = sys.executable
SITE = Path(sys.prefix) / ("Lib" if os.name == "nt" else f"lib/python{sys.version_info.major}.{sys.version_info.minor}") / "site-packages"
TORCH_VER, TORCHAUDIO_VER = "2.5.1", "2.5.1"
ORT_GPU = "onnxruntime-gpu==1.20.2"            # CUDA 12 + cuDNN 9 (o mesmo que vem no PyTorch cu121)
AUDIO_SEP = "audio-separator==0.48.0"
DRIVER_MIN = 527.41                            # driver NVIDIA mínimo para CUDA 12.x no Windows
OLLAMA_URL = "http://127.0.0.1:11434"


def log(msg, nivel="INFO"):
    linha = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {nivel:5} {msg}"
    print(msg if nivel == "INFO" else f"[{nivel}] {msg}", flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def etapa(n, total, titulo):
    print()
    log(f"[{n}/{total}] {titulo}")


def rodar(cmd, tentativas=3, checar=True, silencioso=False):
    """Executa um comando registrando a saída no log; tenta de novo em falhas de rede."""
    for t in range(1, tentativas + 1):
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"$ {' '.join(map(str, cmd))}\n")
            p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            f.write(p.stdout + "\n")
        if not silencioso:
            for l in p.stdout.splitlines():
                if re.match(r"^(Successfully|ERROR|WARNING: The|Installing collected)", l):
                    print("   " + l[:200])
        if p.returncode == 0:
            return p
        rede = re.search(r"(timed out|ConnectionError|Connection reset|Read timed out|HTTPSConnectionPool|503|502)", p.stdout)
        if t < tentativas and rede:
            log(f"falha de rede, tentando de novo ({t}/{tentativas})…", "AVISO")
            time.sleep(5 * t)
            continue
        if checar:
            raise RuntimeError(f"comando falhou ({p.returncode}): {' '.join(map(str, cmd))}\n{p.stdout[-1500:]}")
        return p


def pip(*args, **kw):
    return rodar([PY, "-m", "pip", *args, "--disable-pip-version-check"], **kw)


def pacote_versao(nome):
    try:
        from importlib import metadata
        return metadata.version(nome)
    except Exception:
        return None


# ---------------------------------------------------------------- detecção
def detectar_gpu() -> dict:
    exe = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    try:
        p = subprocess.run([exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=20)
        if p.returncode == 0 and p.stdout.strip():
            nome, mem, drv = [x.strip() for x in p.stdout.strip().splitlines()[0].split(",")]
            return {"tem": True, "nome": nome, "vram_mb": int(float(mem)), "driver": drv,
                    "driver_ok": float(re.match(r"[\d.]+", drv).group()) >= DRIVER_MIN}
    except Exception:
        pass
    return {"tem": False}


def ram_gb():
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                            ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            m = MS(); m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.ullTotalPhys / 2**30, 1)
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    except Exception:
        return None


# ---------------------------------------------------------------- etapas
def instalar_torch(modo):
    atual = pacote_versao("torch") or ""
    quer_cuda = modo == "gpu"
    ok = atual.startswith(TORCH_VER) and (("+cu121" in atual) if quer_cuda else ("+cu" not in atual))
    if ok:
        log(f"PyTorch {atual} já instalado.")
        return
    idx = "https://download.pytorch.org/whl/" + ("cu121" if quer_cuda else "cpu")
    if atual:
        log(f"Trocando PyTorch {atual} pela versão {'CUDA' if quer_cuda else 'CPU'}…")
        pip("uninstall", "-y", "torch", "torchaudio", checar=False, silencioso=True)
    log(f"Instalando PyTorch {TORCH_VER} ({'CUDA 12.1, ~2,5 GB' if quer_cuda else 'CPU, ~200 MB'}) — pode levar alguns minutos…")
    pip("install", f"torch=={TORCH_VER}", f"torchaudio=={TORCHAUDIO_VER}", "--index-url", idx)


def instalar_dependencias(modo):
    pip("install", "-r", str(BASE / "requirements.txt"), "-c", str(BASE / "constraints.txt"))
    try:
        import importlib
        importlib.invalidate_caches()
        if not pacote_versao("en-core-web-sm"):
            rodar([PY, "-m", "spacy", "download", "en_core_web_sm"], checar=False)
    except Exception as e:
        log(f"spaCy en_core_web_sm: {e}", "AVISO")
    # voz japonesa do Kokoro (opcional: alguns PCs não compilam o pyopenjtalk; sem ela o japonês funciona, só sem a voz)
    p = pip("install", "misaki[ja]", "-c", str(BASE / "constraints.txt"), checar=False)
    if p.returncode != 0:
        log("Voz japonesa do professor indisponível (misaki[ja] não instalou). Karaokê em japonês funciona normalmente.", "AVISO")
    extra = "gpu" if modo == "gpu" else "cpu"
    p = pip("install", f"{AUDIO_SEP.split('==')[0]}[{extra}]=={AUDIO_SEP.split('==')[1]}", "-c", str(BASE / "constraints.txt"), checar=False)
    if p.returncode != 0:
        log("audio-separator não instalou (a nota usará o vocal completo, sem separar a 2ª voz).", "AVISO")


def corrigir_onnx(modo):
    """Garante UM ONNX Runtime funcional. Os pacotes CPU e GPU usam a mesma pasta e se sobrescrevem."""
    log("Removendo versões conflitantes do ONNX Runtime…")
    pip("uninstall", "-y", "onnxruntime", "onnxruntime-gpu", "onnxruntime-directml", checar=False, silencioso=True)
    for d in list(SITE.glob("onnxruntime*")):
        shutil.rmtree(d, ignore_errors=True)
    alvo = ORT_GPU if modo == "gpu" else "onnxruntime"
    log(f"Instalando {alvo}…")
    pip("install", "--no-cache-dir", "--no-deps", "--force-reinstall", alvo)
    pip("install", "coloredlogs", "flatbuffers", "protobuf", "sympy", "packaging", "-c", str(BASE / "constraints.txt"), silencioso=True)


def preparar_ffmpeg():
    """Coloca um ffmpeg.exe em bin/ (vindo do imageio-ffmpeg) para os módulos que procuram ffmpeg no PATH."""
    try:
        r = rodar([PY, "-c", "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"], silencioso=True)
        origem = Path(r.stdout.strip().splitlines()[-1])
        destino = BASE / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        destino.parent.mkdir(exist_ok=True)
        if not destino.exists():
            shutil.copy2(origem, destino)
        log(f"FFmpeg pronto: {destino}")
    except Exception as e:
        log(f"FFmpeg: {e}", "AVISO")


def _ollama_exe():
    for c in (shutil.which("ollama"), os.path.expandvars(r"%LocalAppData%\Programs\Ollama\ollama.exe")):
        if c and Path(c).exists():
            return c
    return None


def _ollama_vivo():
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=3) as r:
            return [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
    except Exception:
        return None


def instalar_ollama(modelo):
    exe = _ollama_exe()
    if not exe and shutil.which("winget"):
        log("Instalando o Ollama (winget)…")
        rodar(["winget", "install", "-e", "--id", "Ollama.Ollama", "--accept-source-agreements", "--accept-package-agreements"], checar=False)
        exe = _ollama_exe()
    if not exe:
        log("Ollama não encontrado. Instale de https://ollama.com/download e rode o instalador de novo. "
            "Sem ele, o professor usa o modo básico (dicas automáticas).", "AVISO")
        return False
    if _ollama_vivo() is None:
        flags = 0x08000000 if os.name == "nt" else 0
        subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        for _ in range(20):
            time.sleep(1)
            if _ollama_vivo() is not None:
                break
    nomes = _ollama_vivo() or []
    if any(n == modelo or n.startswith(modelo) for n in nomes):
        log(f"Modelo {modelo} já disponível.")
        return True
    log(f"Baixando o modelo do professor {modelo} (vários GB, só na primeira vez)…")
    p = subprocess.run([exe, "pull", modelo])
    if p.returncode != 0:
        log(f"Não consegui baixar {modelo} agora. Rode depois: ollama pull {modelo}", "AVISO")
        return False
    return True


def gravar_config(modo, gpu, ram):
    arq = BASE / "configuracao.json"
    try:
        cfg = json.loads(arq.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
    cfg.setdefault("dispositivo", "auto")
    if modo == "cpu" and gpu.get("tem"):
        cfg["dispositivo"] = "cpu"                 # usuário pediu CPU mesmo tendo GPU
    if "ollama_modelo" not in cfg:
        cfg["ollama_modelo"] = "qwen2.5:7b" if modo == "gpu" else ("qwen2.5:3b" if (ram or 0) >= 8 else "qwen2.5:1.5b")
    cfg.setdefault("whisper_cpu", "small")
    cfg.setdefault("liberar_llm_antes_de_preparar", True)
    cfg.setdefault("threads_cpu", 0)
    arq.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    return cfg


# ---------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modo", default="auto", choices=["auto", "gpu", "cpu"])
    ap.add_argument("--so-onnx", action="store_true")
    ap.add_argument("--sem-modelos", action="store_true")
    a = ap.parse_args()

    log("=" * 60)
    log(f"Palmiere_Karaoke — instalação · Python {sys.version.split()[0]} · {sys.prefix}")
    gpu, ram = detectar_gpu(), ram_gb()
    if a.modo == "auto":
        modo = "gpu" if gpu.get("tem") and gpu.get("driver_ok") else "cpu"
    else:
        modo = a.modo
    if gpu.get("tem"):
        log(f"GPU: {gpu['nome']} · {gpu['vram_mb']} MB · driver {gpu['driver']}")
        if not gpu["driver_ok"]:
            log(f"Driver NVIDIA antigo (precisa ≥ {DRIVER_MIN}). Atualize em https://www.nvidia.com/drivers e rode de novo "
                "para usar a GPU. Instalando em modo CPU por enquanto.", "AVISO")
    else:
        log("Nenhuma GPU NVIDIA detectada → modo CPU/RAM.")
    log(f"RAM: {ram} GB · modo de instalação: {modo.upper()}")
    if modo == "cpu" and (ram or 0) < 8:
        log("Menos de 8 GB de RAM: a preparação de músicas pode ficar muito lenta.", "AVISO")

    if a.so_onnx:
        corrigir_onnx(modo)
        return rodar([PY, str(BASE / "verificar.py")], checar=False).returncode

    total = 7
    try:
        etapa(1, total, "Ferramentas do Python (pip, setuptools<81)")
        pip("install", "--upgrade", "pip", "wheel", "setuptools<81")
        etapa(2, total, f"PyTorch ({'GPU / CUDA 12.1' if modo == 'gpu' else 'CPU'})")
        instalar_torch(modo)
        etapa(3, total, "Dependências (Demucs, faster-whisper, Kokoro, torchcrepe, FastAPI…)")
        instalar_dependencias(modo)
        etapa(4, total, "ONNX Runtime (separador de voz e filtro de voz do Whisper)")
        corrigir_onnx(modo)
        preparar_ffmpeg()
    except Exception as e:
        log(str(e), "ERRO")
        log(f"A instalação parou. Detalhes completos em {LOG}", "ERRO")
        return 1

    cfg = gravar_config(modo, gpu, ram)
    etapa(5, total, f"Ollama e modelo do professor ({cfg['ollama_modelo']})")
    instalar_ollama(cfg["ollama_modelo"])

    if not a.sem_modelos:
        etapa(6, total, "Modelos de áudio (Demucs, Whisper, alinhador, Kokoro, separador de voz) — só na primeira vez")
        env = dict(os.environ, PK_DISPOSITIVO="cpu" if modo == "cpu" else os.environ.get("PK_DISPOSITIVO", cfg["dispositivo"]))
        p = subprocess.run([PY, str(BASE / "app.py"), "--baixar-modelos"], env=env)
        if p.returncode != 0:
            log("Alguns modelos não baixaram agora; serão baixados no primeiro uso.", "AVISO")

    etapa(7, total, "Verificação final")
    r = subprocess.run([PY, str(BASE / "verificar.py")])
    subprocess.run([PY, str(BASE / "ai_context" / "gerar_contexto.py")], capture_output=True)   # contexto para IA com as versões instaladas
    (BASE / ".venv" / "modo.txt").write_text(modo, encoding="utf-8") if (BASE / ".venv").exists() else None
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
