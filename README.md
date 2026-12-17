# 🎤 Palmiere_Karaoke

Ferramenta de **karaokê e ensino de canto com IA**, em português do Brasil, que roda **100% no seu computador** (nada de áudio ou letra sai da máquina, exceto a busca opcional de letras no LRCLIB).

Você joga uma música, a ferramenta separa a voz do instrumental, cria a legenda sincronizada palavra por palavra, e depois você canta, recebe uma nota de 0 a 100, dicas do que melhorar e aulas de um professor de canto virtual.

---

## Requisitos

| | Mínimo (CPU/RAM) | Recomendado (GPU) |
|---|---|---|
| Sistema | Windows 10/11 64 bits | Windows 10/11 64 bits |
| RAM | 8 GB (16 GB confortável) | 16 GB ou mais |
| Placa de vídeo | não é necessária | NVIDIA com 6+ GB de VRAM e driver ≥ 527.41 |
| Disco | ~15 GB livres (modelos) | ~20 GB livres |
| Internet | só na instalação e para buscar letras | idem |

Testado para: i7 de 11ª geração, 64 GB de RAM, RTX 3070 (8 GB). O modo CPU/RAM foi auditado no código, mas ainda não foi medido em um PC sem placa de vídeo.

---

## Instalação e uso

1. Extraia a pasta em um local sem espaços ou acentos, por exemplo `C:\Palmiere_Karaoke`.
2. Dê dois cliques em **`instalar_e_rodar.bat`**.
   - Na primeira vez ele instala tudo sozinho (15 a 40 min): Python 3.11, runtime do Visual C++, PyTorch, dependências, FFmpeg, Ollama, modelo do professor e modelos de áudio.
   - Nas próximas vezes só abre a ferramenta.
3. O navegador abre em **http://127.0.0.1:7865**. Use o Chrome ou o Edge.

Variações do `.bat`:

| Comando | O que faz |
|---|---|
| `instalar_e_rodar.bat` | instala (1ª vez) e abre; detecta a GPU sozinho |
| `instalar_e_rodar.bat cpu` | instala e roda só com CPU e RAM, mesmo havendo GPU |
| `instalar_e_rodar.bat gpu` | força a GPU NVIDIA |
| `instalar_e_rodar.bat reinstalar` | refaz ou corrige a instalação |
| `corrigir_onnx_gpu.bat` | conserta o ONNX Runtime (erros de CUDA/DLL no separador de voz) |

Se algo falhar, veja `logs\instalacao.log` e rode `.venv\Scripts\python.exe verificar.py` para um diagnóstico item por item.

---

## As abas

### 🎛️ Preparação
- Arraste um ou vários áudios (mp3, wav, flac, m4a, ogg…) ou uma pasta inteira. Cada música é preparada em fila.
- A ferramenta separa **voz e instrumental** (Demucs), separa a **1ª e a 2ª voz** (UVR) e gera a **legenda sincronizada palavra por palavra**.
- **Letra oficial:** busca automática no LRCLIB, ou cole a sua. A letra colada é alinhada ao áudio por alinhamento forçado.
- Idiomas: português, inglês, espanhol, francês, italiano, alemão e japonês (com romaji).
- Cada música fica em `musicas\<artista>\<música>\` (vocal, instrumental, legenda e dados juntos).
- Ao terminar, a aba se limpa sozinha para a próxima música.
- **Revisão da letra:** botão "letra correta?", envio de .txt/.lrc, edição manual. Se a letra estiver sem tempos, ela é sincronizada sozinha, usando a legenda anterior (mesmo errada) como base de tempo.
- **Backup completo** (.zip) e importação.
- **🩺 Diagnóstico de sincronia:** relatório de deslocamento, deriva e trechos de voz sem letra.

### 🎤 Karaokê
- Lista por artista, em ordem alfabética, com busca e índice A–Z.
- Forma de onda, letra com destaque palavra por palavra e gráfico de pitch com a melodia original, a sua voz e o ritmo dos trechos.
- Cores diferentes para 1ª voz (amarelo), 2ª voz (azul) e as duas juntas (rosa).
- Contagem **3-2-1** antes de cada trecho após uma pausa longa.
- **Nota ao vivo** e afinador que indica quando subir ou descer o tom.
- **Nota final de 0 a 100** (afinação, ritmo, presença, estabilidade e dinâmica) com dicas do que melhorar. A nota usa só a voz principal.
- **Transposição de tom** opcional (desligada por padrão) e **sugestão de tom** para a sua voz.
- **Parte:** solo, dueto (principal ou segunda voz) e **Coro original** (tecla `C`).
- **Sincronia da letra** e marcações ao vivo (`M` e `.`) para corrigir letra adiantada ou atrasada.
- **🎧 Ouvir minha versão:** mistura a sua voz gravada ao instrumental, com volume, ajuste de tempo, reverb leve e download em .wav.
- Tela cheia e **2ª tela/TV** (`static/palco.html`).

### 🎉 Festa
Playlists, fila de cantores e placar. As notas da Festa não entram no seu histórico pessoal.

### 🎓 Treino de Canto
Análise profunda da sua performance e conselhos do professor de canto (LLM local), com demonstração em áudio.

### 📚 Aprendendo a cantar
Aulas por nível: **iniciante, praticante e veterano**. O professor escolhe (ou você escolhe) uma música, analisa tonalidade, BPM, tessitura e refrão, monta um plano de lição e mostra o trecho a praticar com contagem de 3 s. Inclui aquecimento vocal sintetizado. O professor sempre fala em português; trechos de letra ficam no idioma original.

### 📈 Meu progresso
Evolução geral, habilidades por subnota e guia comparativo de notas por música.

### 🎚️ Áudio
Teste e configuração do som antes de cantar:
- escolha do **microfone** e da **saída**, medidor de nível, afinador, ganho e sensibilidade;
- **🔎 Qual microfone me escuta?** (testa todos ao mesmo tempo) e calibração automática;
- tom de teste estéreo, medição de latência e gravação de teste analisada pelo servidor;
- **▶ Testar tudo:** checklist com a correção sugerida para cada problema.

### ⚙ Configurações
Modo **auto / GPU / CPU**, modelo do professor (qwen2.5 7b, 3b ou 1.5b), modelo do Whisper em CPU, núcleos da CPU e liberação do modelo do professor antes de preparar.

---

## Como funciona (resumo técnico)

| Etapa | Tecnologia |
|---|---|
| Servidor | Python 3.11, FastAPI + Uvicorn (porta 7865) |
| Interface | HTML/CSS/JS puro, wavesurfer.js, Web Audio / AudioWorklet |
| Separação voz × instrumental | Demucs `htdemucs` |
| 1ª × 2ª voz | UVR MDXNET KARA_2 (audio-separator, ONNX) |
| Transcrição | faster-whisper (`large-v3-turbo` na GPU, `small` int8 na CPU) |
| Alinhamento letra × voz | torchaudio MMS_FA (CTC), refinado com a voz real e conferido pela base de tempo |
| Pitch | torchcrepe (modelo `full` na GPU, `tiny` na CPU), com pyin de reserva |
| Professor (texto) | Ollama: qwen2.5 7b (GPU), 3b ou 1.5b (CPU) |
| Professor (voz) | Kokoro-82M |
| Letras | LRCLIB |

Versões fixadas: Python 3.11, torch 2.5.1, transformers 4.49.0, `setuptools<81`, `onnxruntime-gpu==1.20.2`, `audio-separator==0.48.0`, demucs 4.0.1. Nunca instale `onnxruntime` e `onnxruntime-gpu` juntos.

### Pastas

```
Palmiere_Karaoke/
├── instalar_e_rodar.bat   instalador e launcher
├── app.py                 servidor e rotas da API
├── preparo.py             pipeline de preparação
├── alinhamento.py, correcao.py, vozes.py, idiomas.py   legenda e vozes
├── analise.py, aula.py, professor.py                   nota, aulas e professor
├── static/                interface (index.html, app.js, audio.js, style.css, palco.html)
├── musicas/               suas músicas preparadas
├── modelos/               modelos baixados (cache)
├── logs/                  instalação, execução e diagnóstico
└── ai_context/            pacote de contexto para assistentes de IA
```

---

## Privacidade e limites

- Tudo roda localmente. Suas gravações são temporárias e ficam só no navegador ou em `tmp\`.
- A letra é buscada no LRCLIB. **AZLyrics e Letras.mus.br não são acessados automaticamente** (termos de uso): a ferramenta oferece botões que os abrem no navegador, para você colar a letra.
- Sem GPU, a preparação de uma música leva alguns minutos, não segundos.
- A base de tempo para corrigir letras precisa ser parecida com a letra (pelo menos 25% das palavras casando).
- Use **fones de ouvido**: com alto-falantes o microfone capta o instrumental e a nota perde precisão.

---

## Solução de problemas

| Sintoma | O que fazer |
|---|---|
| Microfone não detectado | aba **🎚️ Áudio** → *Qual microfone me escuta?* e *Testar tudo* |
| Navegador bloqueou o microfone | cadeado ao lado do endereço → Microfone → Permitir |
| Separador de voz lento ou erro de CUDA | `corrigir_onnx_gpu.bat` ou `instalar_e_rodar.bat cpu` |
| Letra adiantada ou atrasada | ajuste **Sincronia da letra** ou use as marcações `M` e `.`; veja o 🩺 da música |
| Letra errada | botão "letra correta?"; cole a letra ou envie .lrc; ela será sincronizada |
| Professor sem resposta de IA | confira se o Ollama está instalado e rodando (`ollama list`) |
| Qualquer outro erro | envie `logs\instalacao.log`, o traceback ou o pacote 🩺 de diagnóstico |

Para assistentes de IA: a pasta `ai_context/` traz arquitetura, API, decisões e o código completo (`CONTEXTO_COMPLETO.md`), além de `CLAUDE.md` e `AGENTS.md`.
