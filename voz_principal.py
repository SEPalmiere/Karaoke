"""Palmiere_Karaoke — separa a VOZ PRINCIPAL da SEGUNDA VOZ (backing vocals / coro).

Usa um modelo de karaokê do UVR (padrão: UVR_MDXNET_KARA_2.onnx) via pacote audio-separator.
Aplicado sobre o vocal já isolado pelo Demucs: a saída "Vocals" é o cantor principal e a
saída "Instrumental" é o que sobra (segunda voz, coro, harmonias)."""
import gc
import os
import shutil
from pathlib import Path

import config


def _preparar_cuda():
    """O onnxruntime-gpu (CUDA 12) usa as DLLs cuBLAS/cuDNN que já vêm dentro do PyTorch (torch/lib)."""
    try:
        import torch

        lib = Path(torch.__file__).parent / "lib"
        if lib.exists():
            os.environ["PATH"] = str(lib) + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(str(lib))
                except OSError:
                    pass
        ort = _ort_ok()
        if ort is None:
            return []
        if hasattr(ort, "preload_dlls"):
            try:
                ort.preload_dlls(directory=str(lib))
            except Exception:
                pass
        return ort.get_available_providers()
    except Exception as e:
        print("[voz principal] não consegui preparar a CUDA:", e)
        return []


def _ort_ok():
    """Retorna o módulo onnxruntime, ou None se estiver ausente/corrompido (pasta vazia após desinstalação)."""
    try:
        import onnxruntime as ort
    except Exception:
        return None
    if not hasattr(ort, "InferenceSession"):
        print("[voz principal] ONNX Runtime CORROMPIDO (pasta sem conteúdo). Rode corrigir_onnx_gpu.bat.")
        return None
    return ort


def testar_gpu() -> bool:
    """Teste real: cria uma sessão ONNX mínima na CUDA (get_available_providers não garante que as DLLs carregam)."""
    _preparar_cuda()
    ort = _ort_ok()
    if ort is None:
        return False
    import tempfile

    import torch

    prov_disp = ort.get_available_providers()
    caminho = Path(tempfile.gettempdir()) / "pk_teste_ort.onnx"
    try:
        torch.onnx.export(torch.nn.Linear(4, 2), torch.zeros(1, 4), str(caminho), input_names=["x"], output_names=["y"])
        sess = ort.InferenceSession(str(caminho), providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        usados = sess.get_providers()
    except Exception as e:
        print("[voz principal] teste de sessão indisponível:", e)
        usados = prov_disp
    ok = bool(usados) and usados[0] == "CUDAExecutionProvider"
    print("[voz principal] ONNX Runtime", getattr(ort, "__version__", "?"), "→",
          "GPU ATIVA" if ok else "SEM GPU (usando CPU)", usados)
    return ok


def disponivel() -> bool:
    try:
        import audio_separator.separator  # noqa: F401
        return _ort_ok() is not None
    except Exception:
        return False


def separar(vocal_path, out_principal, out_segunda) -> bool:
    _preparar_cuda()
    if _ort_ok() is None:
        return False
    try:
        from audio_separator.separator import Separator
    except Exception as e:
        print("[voz principal] audio-separator não instalado:", e)
        return False
    tmp = Path(out_principal).parent / "_sep_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        sep = Separator(output_dir=str(tmp), model_file_dir=str(config.MODELOS / "uvr"), output_format="WAV")
        sep.load_model(model_filename=config.LEAD_MODEL)
        saidas = sep.separate(str(vocal_path))
        caminhos = [Path(p) if Path(p).is_absolute() else tmp / Path(p).name for p in saidas]
        lead = next(p for p in caminhos if "(vocals)" in p.name.lower())
        back = next(p for p in caminhos if "(instrumental)" in p.name.lower())
        shutil.move(str(lead), str(out_principal))
        shutil.move(str(back), str(out_segunda))
        return True
    except Exception as e:
        print("[voz principal] falhou:", e)
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
