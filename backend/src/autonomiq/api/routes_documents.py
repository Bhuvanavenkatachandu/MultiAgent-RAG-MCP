"""Knowledge-base document listing and upload endpoints."""

from __future__ import annotations

import shutil
from pathlib import Path

import docx
from fastapi import APIRouter, File, HTTPException, UploadFile

from autonomiq.rag.loader import DOCUMENTS_DIR
from autonomiq.runtime import rebuild_supervisor
from autonomiq.tracing import flush_langfuse, get_client, observe

router = APIRouter(prefix="/api", tags=["documents"])

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}


@router.get("/documents")
async def list_documents():
    """Lists every indexed knowledge-base file with size and modified time."""
    DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
    docs = []
    for f in DOCUMENTS_DIR.iterdir():
        if f.is_file() and not f.name.startswith("."):
            stat = f.stat()
            docs.append(
                {
                    "name": f.name,
                    "size_bytes": stat.st_size,
                    "modified": stat.st_mtime,
                    "extension": f.suffix.lower(),
                }
            )
    docs.sort(key=lambda x: x["name"])
    return {"documents": docs}


@router.post("/upload")
@observe(name="document-upload-and-index", as_type="span", capture_input=False, capture_output=False)
async def upload_document(file: UploadFile = File(...)):
    """Saves an uploaded document, extracts DOCX text, and rebuilds the index."""
    langfuse = get_client()
    filename = file.filename or "uploaded_document"
    ext = Path(filename).suffix.lower()

    langfuse.update_current_span(input={"filename": filename, "extension": ext})

    if ext not in ALLOWED_EXTENSIONS:
        err_msg = f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        langfuse.update_current_span(level="WARNING", status_message=err_msg, output={"error": err_msg})
        raise HTTPException(status_code=400, detail=err_msg)

    DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
    destination = DOCUMENTS_DIR / filename

    # Save the uploaded file to disk.
    with destination.open("wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    # If DOCX, extract text to a .txt companion so the loader can read it
    # without needing a DOCX parser at query time.
    if ext == ".docx":
        try:
            doc = docx.Document(destination)
            text = "\n".join([p.text for p in doc.paragraphs if p.text.strip()])
            destination.with_suffix(".txt").write_text(text, encoding="utf-8")
        except Exception as e:
            err_msg = f"Failed to process DOCX file: {e}"
            langfuse.update_current_span(level="ERROR", status_message=err_msg, output={"error": err_msg})
            raise HTTPException(status_code=500, detail=err_msg)

    # Rebuild the index and supervisor off the event loop.
    try:
        await rebuild_supervisor()
    except Exception as e:
        err_msg = f"File saved, but indexing failed: {e}"
        langfuse.update_current_span(level="ERROR", status_message=err_msg, output={"error": err_msg})
        raise HTTPException(status_code=500, detail=err_msg)

    response_payload = {
        "filename": filename,
        "status": "success",
        "message": f"'{filename}' uploaded and indexed successfully.",
    }
    langfuse.update_current_span(output=response_payload)
    flush_langfuse()
    return response_payload
