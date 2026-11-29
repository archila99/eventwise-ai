"""EventWise: a local-first library of technical documents with cited answers.

Extraction, indexing and retrieval live in their own packages; persistence in
``db`` and ``library``; OpenAI generation in ``llm``; answering in ``rag`` and
``chat``; the web application in ``api``.
"""

import os as _os

# Third-party libraries must not contact external services. onnxruntime (pulled
# in by PyMuPDF's layout analysis) ships Microsoft telemetry that is on unless
# this variable is set before it loads; set here so every entry point and the
# spawned extraction processes inherit it.
for _key, _value in {
    "ORT_DISABLE_TELEMETRY": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "DO_NOT_TRACK": "1",
    "ANONYMIZED_TELEMETRY": "False",
    "TOKENIZERS_PARALLELISM": "false",
}.items():
    _os.environ.setdefault(_key, _value)
