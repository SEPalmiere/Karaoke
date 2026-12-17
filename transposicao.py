"""Palmiere_Karaoke — transposição de tom (opcional) com cache em disco.

musicas/<artista>/<musica>/transposto/<musica>_<faixa>_<+N>.wav
Instrumental em estéreo/44,1 kHz; vozes-guia em mono/22,05 kHz (mais rápido, suficiente para guia)."""
import threading

import numpy as np
import soundfile as sf

import biblioteca as bib

LIMITE = 6
_locks: dict = {}
_glock = threading.Lock()


def _lock(chave):
    with _glock:
        return _locks.setdefault(chave, threading.Lock())


def _rotulo(st):
    return f"{st:+d}"


def _shift(src, dst, st, sr_alvo=None, mono=False):
    import librosa

    y, sr = sf.read(str(src), dtype="float32", always_2d=True)
    y = y.T
    if mono:
        y = y.mean(axis=0, keepdims=True)
    if sr_alvo and sr != sr_alvo:
        y = librosa.resample(y, orig_sr=sr, target_sr=sr_alvo)
        sr = sr_alvo
    out = np.stack([librosa.effects.pitch_shift(c, sr=sr, n_steps=float(st), res_type="soxr_hq") for c in y])
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part.wav")
    sf.write(str(tmp), np.clip(out.T, -1, 1), sr, subtype="PCM_16")
    tmp.replace(dst)


def faixas(slug, st: int) -> dict:
    """Garante as faixas transpostas e devolve suas URLs. st = 0 devolve as originais."""
    st = int(max(-LIMITE, min(LIMITE, int(st))))
    c = bib.caminhos(slug)
    u = bib.urls(slug)
    if st == 0:
        return {"semitons": 0, "instrumental": u["instrumental"], "guia": u["guia"], "principal": u.get("principal"),
                "segunda": u.get("segunda")}
    base = c["instrumental"].name.replace("_instrumental.wav", "")
    pasta = c["dir"] / "transposto"
    fontes = {"instrumental": (c["instrumental"], None, False), "guia": (bib.vocal_referencia(slug), 22050, True)}
    if c["segunda"].exists():
        fontes["segunda"] = (c["segunda"], 22050, True)
    out = {"semitons": st}
    for nome, (src, sr, mono) in fontes.items():
        dst = pasta / f"{base}_{nome}_{_rotulo(st)}.wav"
        with _lock(str(dst)):
            if not dst.exists():
                print(f"[transposição] {slug}: {nome} {_rotulo(st)} semitons…")
                _shift(src, dst, st, sr, mono)
        out[nome] = "/musicas/" + dst.relative_to(bib.config.MUSICAS).as_posix()
    out["principal"] = out["guia"] if c["principal"].exists() else None
    return out
