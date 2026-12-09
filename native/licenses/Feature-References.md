# Feature References

Locally Uncensored by PurpleDoubleD:
https://github.com/PurpleDoubleD/locally-uncensored

The user-supplied source archive identifies that project as AGPL-3.0-only.
Its documentation and interfaces were consulted as feature references for model
selection, agent workflows, local media generation, and voice input.

Offline AI uses project-specific Python, plain JavaScript, and Swift
implementations. It does not bundle the reference application's React/Tauri
source, branding, artwork, or saved workflows. This acknowledgement is not a
replacement for the AGPL obligations that would apply to any future inclusion
of that project's code.

The user also supplied `claude-code-main.zip`. Its LICENSE labels the contents
proprietary, unlicensed, and not for redistribution; authenticity was not
independently verified. Only its high-level architecture/tool documentation was
consulted. No implementation source, prompts, branding, or assets from that
archive are copied or bundled. Message branching, compact activity views, task
tracking, ranged reads, and targeted edits are original implementations in this
project's Python/plain-JavaScript stack, using local llama.cpp models only.
Per-chat projects, real check execution, file-reference snapshots, follow-up
queues, checkpoints, and chat search likewise use original implementations.

Local PDF support uses pypdfium2 5.15.2 and its PDFium binary distribution:
https://github.com/pypdfium2-team/pypdfium2
The package's full license/third-party notice tree is redistributed under
`licenses/PDFium/`. PDF text extraction and page rendering are local; scanned
pages are interpreted by the existing local vision model, without an OCR service.

Legacy XLS reading uses xlrd 2.0.2 (BSD license):
https://github.com/python-excel/xlrd
Its license is redistributed as `licenses/xlrd-LICENSE`. XLSX, DOCX,
PPTX, ODT, ODS and EPUB text extraction uses Python's standard library.

Optional components are installed separately, only on an explicit setup action:

- ComfyUI: https://github.com/Comfy-Org/ComfyUI (GPL-3.0)
- whisper.cpp: https://github.com/ggml-org/whisper.cpp (MIT)
- Whisper model weights: https://huggingface.co/ggerganov/whisper.cpp
- SDXL base: https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0
  (CreativeML Open RAIL++-M)
- Wan 2.1: https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged
  (Apache-2.0)

Consult each component's supplied license and model card before downloading,
using, or redistributing it. Native dictation uses macOS Speech and AVFoundation
frameworks supplied by Apple, with on-device recognition required.
