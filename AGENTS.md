# Palmiere_Karaoke — instruções para agentes de código (AGENTS.md)

Leia primeiro **`ai_context/CONTEXTO_COMPLETO.md`** (visão geral, arquitetura, dados, API, ambiente, decisões,
depuração e mapa de código gerado). Regenerar: `.venv\Scripts\python.exe ai_context\gerar_contexto.py`.

Regras essenciais:
- Responder em **português do Brasil**, conciso; entregar **código completo** (sem "…resto igual"); depurar **um arquivo por vez**.
- `import config` deve ser o **primeiro** import (define caches e o modo GPU/CPU antes do torch).
- **Não** atualizar versões fixadas (torch 2.5.1, transformers 4.49.0, setuptools<81, onnxruntime-gpu 1.20.2) sem ler
  `ai_context/05_AMBIENTE_E_INSTALACAO.md`; nunca instalar `onnxruntime` e `onnxruntime-gpu` juntos.
- Modelos pesados rodam um por vez sob o lock `GPU` em `app.py`; libere VRAM ao terminar (`empty_cache`).
- Todo recurso novo precisa funcionar também no **modo CPU** (`config.usar_gpu()`).
- Professor sempre em português; letras no idioma original. Não raspar AZLyrics/Letras.mus.br.
- Registrar eventos importantes com `diagnostico.evento(tipo, slug, **dados)`.
- Após mudanças: `python verificar.py` e, se possível, teste da interface sem erros no console.
