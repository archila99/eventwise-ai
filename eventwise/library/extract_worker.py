"""Run document extraction in a separate process with a time limit.

PDF/DOCX parsing uses native code on untrusted files; a crash, hang or memory
blow-up in the child cannot take down the web server. The child writes
``<extracted_dir>/<doc_key>/document.json`` (plus figure images) and exits.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import shutil
from pathlib import Path


class ExtractionFailed(RuntimeError):
    pass


def _child(source: str, extracted_dir: str, staging_name: str) -> None:
    from ..extraction.extract import extract_document, save_document

    staging = Path(extracted_dir) / staging_name
    doc = extract_document(source, staging)
    save_document(doc, staging)


def extract_isolated(source: Path, extracted_dir: Path, doc_key: str, timeout_s: int,
                     isolate: bool = True) -> Path:
    """Extract ``source`` and return the path of ``document.json`` for ``doc_key``.

    Output is first written to a staging directory and moved into place only on
    success, so a failed or interrupted run never leaves partial content behind.
    """
    extracted_dir.mkdir(parents=True, exist_ok=True)
    staging_name = f".staging-{doc_key}"
    staging = extracted_dir / staging_name
    shutil.rmtree(staging, ignore_errors=True)
    try:
        if isolate:
            ctx = mp.get_context("spawn")
            proc = ctx.Process(target=_child, args=(str(source), str(extracted_dir), staging_name), daemon=True)
            proc.start()
            proc.join(timeout_s)
            if proc.is_alive():
                proc.kill()
                proc.join(5)
                raise ExtractionFailed(f"Extraction exceeded the time limit of {timeout_s} s.")
            if proc.exitcode != 0:
                raise ExtractionFailed(f"Extraction process failed (exit code {proc.exitcode}).")
        else:
            _child(str(source), str(extracted_dir), staging_name)
        produced = staging / doc_key / "document.json"
        if not produced.is_file():
            failed = staging / "failed" / "document.json"
            raise ExtractionFailed("The document could not be read." if failed.exists()
                                   else "Extraction produced no output.")
        data = json.loads(produced.read_text())
        if data.get("status") == "failed":
            reasons = "; ".join(i.get("message", "") for i in data.get("issues") or [] if i.get("severity") == "error")
            raise ExtractionFailed(reasons or "The document could not be read.")
        final = extracted_dir / doc_key
        backup = extracted_dir / f".old-{doc_key}"
        shutil.rmtree(backup, ignore_errors=True)
        if final.exists():
            final.rename(backup)
        (staging / doc_key).rename(final)
        shutil.rmtree(backup, ignore_errors=True)
        return final / "document.json"
    finally:
        shutil.rmtree(staging, ignore_errors=True)
