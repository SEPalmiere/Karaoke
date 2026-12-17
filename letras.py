"""Palmiere_Karaoke — busca de letra oficial na API pública do LRCLIB (https://lrclib.net)."""
import re

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API = "https://lrclib.net/api/search"
HEADERS = {"User-Agent": "Palmiere_Karaoke/1.0 (app local de karaoke; uso pessoal)"}
_SESSAO = None


def _sessao():
    """Sessão com novas tentativas automáticas (503/429/5xx são comuns em horários de pico)."""
    global _SESSAO
    if _SESSAO is None:
        s = requests.Session()
        r = Retry(total=4, backoff_factor=1.5, status_forcelist=[429, 500, 502, 503, 504],
                  allowed_methods=["GET"], respect_retry_after_header=True)
        s.mount("https://", HTTPAdapter(max_retries=r))
        s.headers.update(HEADERS)
        _SESSAO = s
    return _SESSAO


_RUIDO = re.compile(r"\b(official|oficial|music|lyrics?|letra|video|v[ií]deo|audio|hd|4k|remaster(ed)?|live|ao vivo|clipe)\b", re.I)


def limpar_consulta(t: str) -> str:
    t = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", t or "")      # (Official Video), [HD] …
    t = re.sub(r"[_]+", " ", t)
    t = _RUIDO.sub(" ", t)
    return re.sub(r"\s{2,}", " ", t).strip(" -–")


def _sem_tempo(lrc: str) -> str:
    return "\n".join(re.sub(r"^(\[\d+:\d+(?:\.\d+)?\])+\s*", "", l) for l in (lrc or "").splitlines())


def buscar(consulta: str, duracao: float | None = None) -> dict | None:
    """Retorna {'artista','faixa','duracao','letra'} ou None se não encontrar."""
    q = limpar_consulta(consulta)
    tentativas = []
    if " - " in q:
        artista, faixa = [p.strip() for p in q.split(" - ", 1)]
        tentativas.append({"track_name": faixa, "artist_name": artista})
        tentativas.append({"q": f"{artista} {faixa}"})
    tentativas.append({"q": q})
    for params in tentativas:
        r = _sessao().get(API, params=params, timeout=20)
        r.raise_for_status()
        itens = [i for i in r.json() if not i.get("instrumental") and (i.get("plainLyrics") or i.get("syncedLyrics"))]
        if not itens:
            continue
        if duracao:
            itens.sort(key=lambda i: abs((i.get("duration") or 0) - duracao))
        i = itens[0]
        letra = i.get("plainLyrics") or _sem_tempo(i.get("syncedLyrics"))
        dif = abs((i.get("duration") or 0) - duracao) if duracao else 0
        return {
            "artista": i.get("artistName"), "faixa": i.get("trackName"), "album": i.get("albumName"),
            "duracao": i.get("duration"), "letra": letra.strip(),
            "aviso": "A duração difere da sua gravação; pode ser outra versão." if dif > 15 else "",
        }
    return None
