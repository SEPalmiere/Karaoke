"""Palmiere_Karaoke — idiomas suportados: detecção, separação de palavras (inclusive japonês), romanização e vozes.

Idiomas das músicas: português, inglês, espanhol, francês, italiano, alemão e japonês.
O professor fala sempre português; a letra é lida (Kokoro) no idioma da música quando há voz para ele.
Japonês: o alinhador de letras usa alfabeto latino, então cada palavra é convertida para romaji (pykakasi);
o romaji também aparece na tela, embaixo da letra."""
import re
import unicodedata

IDIOMAS = {
    "pt": {"nome": "Português", "bandeira": "🇧🇷", "kokoro": "p", "num2words": "pt_BR",
           "vozes": {"feminina": "pf_dora", "masculina": "pm_alex"}},
    "en": {"nome": "Inglês", "bandeira": "🇺🇸", "kokoro": "a", "num2words": "en",
           "vozes": {"feminina": "af_heart", "masculina": "am_michael"}},
    "es": {"nome": "Espanhol", "bandeira": "🇪🇸", "kokoro": "e", "num2words": "es",
           "vozes": {"feminina": "ef_dora", "masculina": "em_alex"}},
    "fr": {"nome": "Francês", "bandeira": "🇫🇷", "kokoro": "f", "num2words": "fr",
           "vozes": {"feminina": "ff_siwis", "masculina": "ff_siwis"}},          # Kokoro só tem voz feminina em francês
    "it": {"nome": "Italiano", "bandeira": "🇮🇹", "kokoro": "i", "num2words": "it",
           "vozes": {"feminina": "if_sara", "masculina": "im_nicola"}},
    "de": {"nome": "Alemão", "bandeira": "🇩🇪", "kokoro": None, "num2words": "de",  # Kokoro não tem alemão
           "vozes": {}},
    "ja": {"nome": "Japonês", "bandeira": "🇯🇵", "kokoro": "j", "num2words": "ja",
           "vozes": {"feminina": "jf_alpha", "masculina": "jm_kumo"}},
}

# palavras muito frequentes de cada idioma (com peso maior para as exclusivas)
_FREQ = {
    "pt": "que não nao você voce eu de um uma meu minha com pra para é os do da no na se mas amor quando tudo coração "
          "te sem mais vou estou tão também então ser ter quero",
    "en": "the you i and me my to it in love is of your on for that be so all baby with what she he we don't i'm can just "
          "oh know your never",
    "es": "el la los las que y en un una por con no para es lo se mi tu te me yo pero como más amor corazón está "
          "quiero contigo eres soy tú también siempre nada",
    "fr": "le la les de des et un une je tu il elle est pas que qui dans pour mon ma mes ne avec sur c'est j'ai moi toi "
          "suis tout plus mais nous vous ce cette",
    "it": "il lo la gli le di che e un una non per con sono mi ti io tu è più amore cuore come ma nel della sei "
          "questo quello ancora sempre anche",
    "de": "der die das und ich du nicht ist ein eine mit zu mich dich mein dein es wir sie auf für liebe herz ja nein "
          "bin bist wie was noch nur",
}
_EXCLUSIVAS = {
    "pt": {"não", "você", "coração", "também", "então", "estou", "minha", "pra"},
    "en": {"the", "you", "and", "i'm", "don't", "baby", "what", "never"},
    "es": {"el", "los", "y", "pero", "más", "está", "quiero", "contigo", "eres", "soy", "tú"},
    "fr": {"je", "les", "est", "pas", "qui", "dans", "c'est", "j'ai", "suis", "nous", "vous"},
    "it": {"il", "gli", "di", "che", "sono", "più", "cuore", "della", "sei", "questo", "ancora"},
    "de": {"der", "die", "das", "und", "ich", "nicht", "ist", "mich", "dich", "für", "bin", "bist"},
}
_LETRAS = {"pt": "ãõç", "es": "ñ¿¡", "fr": "œùûëïœÿ", "it": "ìò", "de": "äöüß"}
_JA = re.compile(r"[぀-ヿ一-鿿ｦ-ﾟ]")


def normalizar(cod) -> str:
    """Código de idioma vindo do Whisper/usuário → um dos nossos (ou o próprio código, se desconhecido)."""
    c = (cod or "").lower().split("-")[0].split("_")[0]
    return c if c else "en"


def detectar(texto: str) -> str:
    t = texto or ""
    if len(_JA.findall(t)) >= max(3, 0.15 * len(re.sub(r"\s", "", t))):
        return "ja"
    ws = re.findall(r"[\wçãõáéíóúâêôàèìòùñäöüßœ']+", t.lower())
    if not ws:
        return "en"
    pont = {}
    for lang, lista in _FREQ.items():
        conj = set(lista.split())
        pont[lang] = sum(1 + 2 * (w in _EXCLUSIVAS[lang]) for w in ws if w in conj)
        pont[lang] += 3 * sum(t.lower().count(ch) for ch in _LETRAS.get(lang, ""))
    melhor = max(pont, key=pont.get)
    return melhor if pont[melhor] > 0 else "en"


# ---------------------------------------------------------------- japonês
_KKS = None


def _kakasi():
    global _KKS
    if _KKS is None:
        try:
            import pykakasi
            _KKS = pykakasi.kakasi()
        except Exception as e:
            print("[idiomas] pykakasi indisponível (japonês sem romaji):", e)
            _KKS = False
    return _KKS or None


def ja_disponivel() -> bool:
    return _kakasi() is not None


def romaji(texto: str) -> str:
    k = _kakasi()
    if not k:
        return ""
    return " ".join(s["hepburn"] for s in k.convert(texto or "") if s.get("hepburn", "").strip())


def _so_pontuacao(s):
    return all(unicodedata.category(c)[0] in "PZS" for c in s)


def palavras(linha: str, lang: str) -> list:
    """Divide uma linha em palavras → [(exibir, texto_para_alinhar, romaji_ou_None)]."""
    if _JA.search(linha or ""):                     # só linhas com japonês passam pelo pykakasi
        k = _kakasi()
        if k:
            out, abre = [], ""
            # divide a linha em blocos japoneses e não japoneses (ex.: "I love you 夜に駆ける")
            for bloco in re.findall(r"[\u3040-\u30ff\u4e00-\u9fff\uff66-\uff9f\u3000-\u303f\uff01-\uff0f\uff1a-\uff20ー]+|[^\u3040-\u30ff\u4e00-\u9fff\uff66-\uff9f\u3000-\u303f\uff01-\uff0f\uff1a-\uff20ー]+", linha):
                if not _JA.search(bloco):
                    for tok in bloco.split():
                        if _so_pontuacao(tok) and out:
                            e, a, r = out[-1]
                            out[-1] = (e + tok, a, r)
                        else:
                            out.append((abre + tok, tok, None))
                            abre = ""
                    continue
                for seg in k.convert(bloco):
                    orig, rom = seg.get("orig", "").strip(), seg.get("hepburn", "")
                    if not orig:
                        continue
                    if _so_pontuacao(orig):
                        if any(unicodedata.category(c) == "Ps" for c in orig):   # （「『 abrem a palavra seguinte
                            abre += orig
                        elif out:                                               # 、。）」 fecham a anterior
                            e, a, r = out[-1]
                            out[-1] = (e + orig, a, r)
                        continue
                    out.append((abre + orig, rom, rom))
                    abre = ""
            if out:
                return out
        # sem pykakasi: cada caractere vira uma "palavra" (o alinhador não vai conseguir → Whisper)
        return [(w, w, None) for w in (linha or "").split()]
    return [(w, w, None) for w in (linha or "").split()]


def juntar(palavras_exibir: list, lang: str) -> str:
    """Japonês não usa espaço entre palavras."""
    return ("" if lang == "ja" else " ").join(palavras_exibir)


# ---------------------------------------------------------------- normalização para o alinhador (MMS_FA)
_TROCAS = str.maketrans({"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th"})


def latinizar(texto: str) -> str:
    t = (texto or "").lower().translate(_TROCAS)
    return "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))


# ---------------------------------------------------------------- voz (Kokoro)
def tem_voz(lang: str) -> bool:
    i = IDIOMAS.get(lang)
    if not i or not i["kokoro"]:
        return False
    if lang == "ja":
        try:
            import misaki.ja  # noqa: F401  (pip install "misaki[ja]")
        except Exception:
            return False
    return True


def lista_publica() -> list:
    return [{"cod": c, "nome": i["nome"], "bandeira": i["bandeira"], "voz": tem_voz(c), "romaji": c == "ja"}
            for c, i in IDIOMAS.items()]
