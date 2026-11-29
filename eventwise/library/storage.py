"""Validated, content-addressed storage for original documents.

Uploads are streamed to a temporary file while their SHA-256 is computed, then
moved to ``documents/<aa>/<sha256>.<ext>``. Client-supplied names are only used
as display names, never as paths, so path traversal is impossible.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

SUPPORTED = {".pdf": "pdf", ".docx": "docx"}
PDF_MAGIC = b"%PDF-"
ZIP_MAGIC = b"PK\x03\x04"
CHUNK = 1024 * 1024
_UNSAFE = re.compile(r"[\x00-\x1f\x7f]")


class UploadRejected(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class StoredUpload:
    display_name: str
    file_type: str
    sha256: str
    size: int
    temp_path: Path


def display_name(raw: str) -> str:
    """Last path component of a client file name, with control characters removed."""
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = _UNSAFE.sub("", name).strip()
    if not name or name in (".", ".."):
        raise UploadRejected("The file has no usable name.")
    return name[:255]


def file_type_for(name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED:
        hint = " Convert .doc files to .docx first." if suffix == ".doc" else ""
        raise UploadRejected(f"Only PDF and DOCX files can be added (got '{name}').{hint}", 415)
    return SUPPORTED[suffix]


def check_signature(header: bytes, file_type: str, name: str) -> None:
    if file_type == "pdf" and not header.startswith(PDF_MAGIC):
        raise UploadRejected(f"'{name}' is not a valid PDF file.", 415)
    if file_type == "docx" and not header.startswith(ZIP_MAGIC):
        raise UploadRejected(f"'{name}' is not a valid DOCX file.", 415)


class DocumentStore:
    def __init__(self, root: Path, tmp_dir: Path, max_file_bytes: int):
        self.root = root
        self.tmp_dir = tmp_dir
        self.max_file_bytes = max_file_bytes

    def receive(self, raw_name: str, handle: BinaryIO) -> StoredUpload:
        """Validate and spool one upload to a temporary file (caller must commit or discard it)."""
        name = display_name(raw_name)
        file_type = file_type_for(name)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.tmp_dir, prefix="upload-", suffix=f".{file_type}")
        digest = hashlib.sha256()
        size = 0
        header = b""
        try:
            with os.fdopen(fd, "wb") as out:
                while True:
                    chunk = handle.read(CHUNK)
                    if not chunk:
                        break
                    if not header:
                        header = chunk[:8]
                    size += len(chunk)
                    if size > self.max_file_bytes:
                        raise UploadRejected(
                            f"'{name}' is larger than {self.max_file_bytes // (1024 * 1024)} MB.", 413)
                    digest.update(chunk)
                    out.write(chunk)
            if size == 0:
                raise UploadRejected(f"'{name}' is empty.")
            check_signature(header, file_type, name)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return StoredUpload(name, file_type, digest.hexdigest(), size, Path(tmp))

    def relative_path(self, sha256: str, file_type: str) -> str:
        return f"documents/{sha256[:2]}/{sha256}.{file_type}"

    def commit(self, upload: StoredUpload, data_dir: Path) -> str:
        rel = self.relative_path(upload.sha256, upload.file_type)
        target = data_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(upload.temp_path, target)
        os.chmod(target, 0o600)
        return rel

    @staticmethod
    def discard(upload: StoredUpload) -> None:
        upload.temp_path.unlink(missing_ok=True)

    def resolve(self, data_dir: Path, stored_path: str) -> Path:
        """Absolute path of a stored original, guaranteed to stay inside the documents directory."""
        target = (data_dir / stored_path).resolve()
        root = self.root.resolve()
        if root not in target.parents:
            raise UploadRejected("Invalid stored path.", 500)
        return target
