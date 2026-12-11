"""Note sources router — one note, many attached sources.

Replaces routers/workspaces.py. A source attaches directly to a note (created
lazily on the first attach, so the first drop is one request rather than
create-then-attach), synthesis is per note, chat is grounded in that note's
sources. The canvas concepts — workspaces, pages, positions, per-resource
summaries — are gone.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx
from fastapi import (APIRouter, BackgroundTasks, File, Form, Header,
                     HTTPException, UploadFile)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from routers.ingest import get_user_id
from services.database import get_supabase
from services.url_extractor import _youtube_video_id as youtube_video_id
from services.workspace import storage
from services.workspace.chat import run_note_chat
from services.workspace.media import CaptureError, capture, formula_to_latex
from services.workspace.processor import process_resource
from services.workspace.synthesis import estimate_synthesis, run_synthesis
from services.workspace.skill_run import estimate as estimate_skill
from services.workspace.skill_run import run_skill, workspace_skills
from services.ai.usage import last_run_for_note

logger = logging.getLogger(__name__)

router = APIRouter(tags=["note-sources"])

_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".m4v"}
_DOC_EXTS = {".pdf", ".md", ".txt", ".docx", ".pptx", ".xlsx", ".srt", ".vtt"}
_NOTE_SOURCE_TYPE = {"pdf": "pdf", "document": "text", "youtube": "video",
                     "video": "video", "website": "url"}


# ── models ───────────────────────────────────────────────────────────────────

class CaptureRequest(BaseModel):
    type: str  # frame | clip | audio
    start: float
    end: float | None = None


class FormulaRequest(BaseModel):
    element_id: str


class SynthesizeRequest(BaseModel):
    mode: str = "replace"  # replace | append (a client-side apply strategy)


class AnchorRow(BaseModel):
    block_id: str
    resource_id: str
    anchor_type: str
    anchor_start: float
    anchor_end: float = 0


class ChatRequest(BaseModel):
    messages: list[dict]
    #: Run this job directly (the `/name` command) instead of answering.
    skill: str | None = None
    focus: str = ""


class PasteImageRequest(BaseModel):
    url: str


class ProviderCreate(BaseModel):
    provider: str
    api_key: str
    label: str = ""
    base_url: str | None = None
    chat_model: str | None = None


class ProviderPatch(BaseModel):
    enabled: bool | None = None
    api_key: str | None = None
    chat_model: str | None = None


# ── helpers ──────────────────────────────────────────────────────────────────

def _own_note(note_id: str, user_id: str) -> dict:
    rows = (get_supabase().table("notes").select("id,user_id,title,content")
            .eq("id", note_id).eq("user_id", user_id).execute().data)
    if not rows:
        raise HTTPException(status_code=404, detail={"error": "Note not found"})
    return rows[0]


def _own_source(source_id: str, user_id: str) -> dict:
    rows = (get_supabase().table("note_resources").select("*")
            .eq("id", source_id).eq("user_id", user_id).execute().data)
    if not rows:
        raise HTTPException(status_code=404, detail={"error": "Source not found"})
    return rows[0]


def _source_public(r: dict, chapter_thumbs: bool = False) -> dict:
    """A source for the client. `chapter_thumbs` signs the chapter pictures too — only for
    the one-source read, not the list the client polls every 2 s."""
    out = dict(r)
    meta = r.get("meta") or {}
    if meta.get("thumbnail_path"):
        try:
            out["thumbnail_url"] = storage.signed_url(meta["thumbnail_path"], 3600)
        except Exception:
            pass
    chapters = meta.get("chapters") if isinstance(meta.get("chapters"), list) else []
    thumbs = [c["thumb_path"] for c in chapters if isinstance(c, dict) and c.get("thumb_path")] if chapter_thumbs else []
    if thumbs:
        try:
            urls = storage.signed_urls(thumbs, 3600)
            out["meta"] = {**meta, "chapters": [
                {**c, "thumb_url": urls[c["thumb_path"]]} if isinstance(c, dict) and c.get("thumb_path") in urls else c
                for c in chapters]}
        except Exception:
            pass
    return out


def _discard_lazy_note(note_id: str, created: bool) -> None:
    """A note created for this attach is meaningless if the attach failed —
    drop it rather than leaving the user an empty, sourceless note they never
    asked for and cannot find."""
    if not created:
        return
    try:
        get_supabase().table("notes").delete().eq("id", note_id).execute()
    except Exception:
        logger.warning(f"could not discard lazily-created note {note_id}")


def _discard_orphan_upload(storage_path: str) -> None:
    """Best-effort: an uploaded blob with no row pointing at it is unreachable."""
    try:
        storage.remove([storage_path])
    except Exception:
        logger.warning(f"could not remove orphaned upload {storage_path}")


def _classify(filename: str | None, url: str | None) -> tuple[str, str, str]:
    """→ (kind, title, ext). Raises 400 on an unsupported or empty input."""
    if filename:
        ext = os.path.splitext(filename)[1].lower()
        if ext in _VIDEO_EXTS:
            kind = "video"
        elif ext in _DOC_EXTS:
            kind = "pdf" if ext == ".pdf" else "document"
        else:
            raise HTTPException(status_code=400, detail={
                "error": f"Unsupported file type '{ext}'. Accepted: "
                         f"{', '.join(sorted(_DOC_EXTS | _VIDEO_EXTS))}"})
        return kind, os.path.splitext(os.path.basename(filename))[0], ext
    if url:
        kind = "youtube" if youtube_video_id(url) else "website"
        return kind, ("YouTube video" if kind == "youtube" else url), ""
    raise HTTPException(status_code=400,
                        detail={"error": "Provide a file or a url."})


_UPLOAD_PATH = re.compile(r"^([^/]+)/([0-9a-f-]{36})/source(\.[a-z0-9]+)$")


def _check_upload_path(path: str, user_id: str, ext: str) -> str:
    """A path from /sources/upload-url → its source id. It must be this user's, in the exact
    shape that endpoint hands out, with the file's own extension, and already uploaded."""
    m = _UPLOAD_PATH.match(path)
    if not m or m.group(1) != user_id or m.group(3) != ext:
        raise HTTPException(status_code=400, detail={"error": "Invalid upload path."})
    try:
        uuid.UUID(m.group(2))
        found = storage.exists(path)
    except ValueError:
        found = False
    except Exception as e:
        raise HTTPException(status_code=502, detail={"error": f"Could not check the upload: {e}"})
    if not found:
        raise HTTPException(status_code=400,
                            detail={"error": "The file didn't finish uploading. Try again."})
    return m.group(2)


_PASTE_IMAGE_MAX_BYTES = 15 * 1024 * 1024
_PASTE_IMAGE_CONTENT_TYPES = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
    "image/webp": ".webp", "image/svg+xml": ".svg", "image/avif": ".avif",
}
# ~10 years — Supabase signed URLs take an arbitrary expiry and there's no
# "resolve at read time" mechanism for a plain image block's url prop (unlike
# note_resources rows, whose signed thumbnail/file URLs are regenerated on
# every read via _source_public/source_file_url above) — long-lived is the
# pragmatic stand-in for permanent here.
_PASTE_IMAGE_SIGNED_URL_TTL = 10 * 365 * 24 * 3600


def _assert_public_https_url(url: str) -> None:
    """Guards the one HTTP fetch below against SSRF: this endpoint fetches a
    URL the client supplies, so scheme + resolved-IP checks are mandatory, not
    optional. Known limitation: this is a check-then-fetch, not a fetch bound
    to the exact IP it validated, so a DNS answer that changes between the two
    (DNS rebinding) isn't caught — acceptable here given the endpoint is
    auth-gated, restricted to image content-types, and size-capped, but a
    stronger fix would resolve once and connect to that literal IP."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise HTTPException(status_code=400,
                            detail={"error": "Only https URLs are allowed"})
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror:
        raise HTTPException(status_code=400,
                            detail={"error": "Could not resolve image host"})
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified):
            raise HTTPException(status_code=400,
                                detail={"error": "Image host is not allowed"})


async def _fetch_external_image(url: str) -> tuple[bytes, str]:
    """Fetches `url` server-side (so the browser never needs CORS access to a
    Notion-signed S3 link) and returns (bytes, content_type). Manually follows
    redirects (rather than httpx's follow_redirects=True) so every hop gets
    the same SSRF check as the original URL."""
    _assert_public_https_url(url)
    hops = 0
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=10.0) as client:
            resp = await client.get(url)
            while resp.status_code in (301, 302, 303, 307, 308) and hops < 3:
                location = resp.headers.get("location")
                if not location:
                    break
                next_url = str(httpx.URL(str(resp.url)).join(location))
                _assert_public_https_url(next_url)
                resp = await client.get(next_url)
                hops += 1
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail={"error": f"Could not fetch image: {e}"})

    if resp.status_code != 200:
        raise HTTPException(status_code=502, detail={
            "error": f"Image fetch failed with status {resp.status_code}"})

    content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in _PASTE_IMAGE_CONTENT_TYPES:
        raise HTTPException(status_code=415,
                            detail={"error": f"Unsupported content type '{content_type}'"})
    if len(resp.content) > _PASTE_IMAGE_MAX_BYTES:
        raise HTTPException(status_code=413,
                            detail={"error": "Image exceeds the 15MB limit"})
    return resp.content, content_type


# ── attach / list / detach ───────────────────────────────────────────────────

class UploadUrlRequest(BaseModel):
    filename: str


@router.post("/sources/upload-url")
def source_upload_url(body: UploadUrlRequest, authorization: str = Header()):
    """Step 1 of a file drop: a one-time link the browser uploads the file to, straight to
    Storage. Step 2 is POST /sources with the returned `upload_path`. Nothing is created
    until then; Storage's own size limit is the only cap."""
    user_id = get_user_id(authorization)
    _, _, ext = _classify(body.filename, None)
    path = f"{user_id}/{uuid.uuid4()}/source{ext}"
    try:
        signed = storage.signed_upload(path)
    except Exception as e:
        raise HTTPException(status_code=502, detail={"error": f"Could not start the upload: {e}"})
    return {"upload_path": path, "token": signed["token"], "signed_url": signed["signed_url"]}


@router.post("/sources")
async def attach_source(
    background: BackgroundTasks,
    authorization: str = Header(),
    file: UploadFile | None = File(default=None),
    url: str | None = Form(default=None),
    note_id: str | None = Form(default=None),
    defer: bool = Form(default=False),
    upload_path: str | None = Form(default=None),
    filename: str | None = Form(default=None),
    mime_type: str | None = Form(default=None),
):
    """Attach a source. With no note_id, the note is created first — the first
    drop is one request, not create-then-attach. A file comes either in the
    request (`file`) or already in Storage (`upload_path` + `filename`, from
    /sources/upload-url) — the second way has no size cap from Vercel."""
    user_id = get_user_id(authorization)
    db = get_supabase()
    url = url.strip() if url else None
    if file is not None and file.filename:
        filename, mime_type = file.filename, file.content_type
    elif not upload_path:
        filename = None
    kind, title, ext = _classify(filename, url)
    uploaded_sid = _check_upload_path(upload_path, user_id, ext) if upload_path and filename else None

    created_note = False
    if note_id:
        _own_note(note_id, user_id)
    else:
        note_id = db.table("notes").insert({
            "user_id": user_id, "title": title, "content": [], "content_text": "",
            "source_type": _NOTE_SOURCE_TYPE.get(kind, "text"),
            "source_url": url,
            "source_filename": filename,
        }).execute().data[0]["id"]
        created_note = True

    attached = (db.table("note_resources").select("id")
                .eq("note_id", note_id).execute().data or [])
    order_index = len(attached)

    if filename:
        if uploaded_sid:
            sid = uploaded_sid
            spath = upload_path
        else:
            sid = str(uuid.uuid4())
            spath = f"{user_id}/{sid}/source{ext}"
            data = await file.read()
            try:
                storage.upload(spath, data, mime_type or "application/octet-stream")
            except Exception as e:
                _discard_lazy_note(note_id, created_note)
                raise HTTPException(status_code=502, detail={"error": f"Upload failed: {e}"})
        try:
            row = db.table("note_resources").insert({
                "id": sid, "note_id": note_id, "user_id": user_id, "kind": kind,
                "title": title, "storage_path": spath, "mime_type": mime_type,
                "order_index": order_index,
            }).execute().data[0]
        except Exception as e:
            _discard_orphan_upload(spath)
            _discard_lazy_note(note_id, created_note)
            raise HTTPException(status_code=502,
                                detail={"error": f"Could not attach the source: {e}"})
    else:
        try:
            row = db.table("note_resources").insert({
                "note_id": note_id, "user_id": user_id, "kind": kind, "title": title,
                "source_url": url, "order_index": order_index,
            }).execute().data[0]
        except Exception as e:
            _discard_lazy_note(note_id, created_note)
            raise HTTPException(status_code=502,
                                detail={"error": f"Could not attach the source: {e}"})

    # A multi-source drop attaches every source before any processing starts, so
    # the settle guard cannot fire on the first one while the rest are still
    # uploading. The client kicks the batch off with /process-sources.
    if not defer:
        background.add_task(process_resource, row["id"])
    return {"note_id": note_id, "source": _source_public(row), "deferred": defer}


@router.post("/notes/{note_id}/paste-image")
async def paste_image(note_id: str, body: PasteImageRequest,
                      authorization: str = Header()):
    """Re-host an externally hosted image pasted into a note (e.g. a
    signed, time-limited Notion S3 URL copied via paste-from-Notion) so the
    note doesn't end up pointing at a link that 404s once that signature
    expires. Returns a long-lived signed URL to use as the image block's own
    url prop; on any failure the frontend falls back to the original URL
    rather than dropping the image block."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)

    data, content_type = await _fetch_external_image(body.url.strip())
    ext = _PASTE_IMAGE_CONTENT_TYPES[content_type]
    path = f"{user_id}/{note_id}/pasted/{uuid.uuid4()}{ext}"
    try:
        storage.upload(path, data, content_type)
    except Exception as e:
        raise HTTPException(status_code=502, detail={"error": f"Upload failed: {e}"})
    try:
        return {"url": storage.signed_url(path, _PASTE_IMAGE_SIGNED_URL_TTL)}
    except Exception as e:
        raise HTTPException(status_code=502, detail={"error": f"Could not sign URL: {e}"})


@router.get("/notes/{note_id}/sources")
def list_sources(note_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    rows = (get_supabase().table("note_resources").select("*")
            .eq("note_id", note_id).order("order_index").execute().data or [])
    # A PDF processed before its pictures were read gets them read now, in the
    # background, so chat sees its equations and figures too.
    from services.workspace import pictures
    if pictures.pending(rows):
        pictures.kick(note_id, user_id)
    return [_source_public(r) for r in rows]


@router.post("/sources/{source_id}/read-pictures")
def read_source_pictures(source_id: str, force: bool = False, authorization: str = Header()):
    """Read this PDF's pictures into its text now (force: again, ignoring what
    was saved). → what was read."""
    user_id = get_user_id(authorization)
    r = _own_source(source_id, user_id)
    from services.workspace import pictures
    try:
        return pictures.backfill(r, user_id, force=force)
    except Exception as e:                          # noqa: BLE001
        raise HTTPException(status_code=502, detail={"error": f"Reading the pictures failed: {e}"})


@router.get("/library/sources")
def library_sources(authorization: str = Header(), q: str = "", limit: int = 30):
    """Sources across all the user's notes, newest first, each with the note it
    belongs to — a workspace session can open one beside its own (read-only:
    it stays attached to its note)."""
    user_id = get_user_id(authorization)
    db = get_supabase()
    query = (db.table("note_resources").select("id,note_id,kind,title,status,order_index,created_at")
             .eq("user_id", user_id).eq("status", "ready"))
    if q.strip():
        query = query.ilike("title", f"%{q.strip()}%")
    rows = query.order("created_at", desc=True).limit(max(1, min(limit, 60))).execute().data or []
    note_ids = list({r["note_id"] for r in rows})
    notes = {}
    if note_ids:
        found = (db.table("notes").select("id,title,deleted_at").in_("id", note_ids)
                 .execute().data or [])
        notes = {n["id"]: n for n in found if not n.get("deleted_at")}
    return [{**{k: r[k] for k in ("id", "note_id", "kind", "title", "status", "order_index")},
             "note_title": notes[r["note_id"]].get("title") or "Untitled"}
            for r in rows if r["note_id"] in notes]


@router.post("/notes/{note_id}/process-sources")
def process_queued_sources(note_id: str, background: BackgroundTasks,
                                 authorization: str = Header()):
    """Start processing every source on this note that is still queued — the
    second half of a deferred multi-source drop."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    rows = (get_supabase().table("note_resources").select("id")
            .eq("note_id", note_id).eq("status", "queued").execute().data or [])
    for r in rows:
        background.add_task(process_resource, r["id"])
    return {"ok": True, "queued": len(rows)}


@router.delete("/sources/{source_id}")
def detach_source(source_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    r = _own_source(source_id, user_id)
    # best-effort storage cleanup; the note always survives
    try:
        prefix = f"{user_id}/{source_id}"
        objs = get_supabase().storage.from_(storage.BUCKET).list(prefix) or []
        storage.remove([f"{prefix}/{o['name']}" for o in objs])
    except Exception:
        pass
    get_supabase().table("note_resources").delete().eq("id", source_id).execute()
    return {"ok": True, "note_id": r.get("note_id")}


# ── single source ────────────────────────────────────────────────────────────

@router.get("/sources/{source_id}")
def get_source(source_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    r = _own_source(source_id, user_id)
    elements = (get_supabase().table("resource_elements").select("*")
                .eq("resource_id", source_id)
                .order("page").order("order_index").execute().data or [])
    # One request for every picture: signing them one by one took ~35 s on a slide deck.
    paths = [el["image_path"] for el in elements if el.get("image_path")]
    try:
        urls = storage.signed_urls(paths, 3600)
    except Exception:
        urls = {}
    for el in elements:
        if el.get("image_path") in urls:
            el["image_url"] = urls[el["image_path"]]
    out = _source_public(r, chapter_thumbs=True)
    out["elements"] = elements
    return out


@router.get("/sources/{source_id}/file")
def source_file_url(source_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    r = _own_source(source_id, user_id)
    if not r.get("storage_path"):
        raise HTTPException(status_code=404,
                            detail={"error": "Source has no stored file"})
    try:
        return {"url": storage.signed_url(r["storage_path"], 3600)}
    except Exception as e:
        raise HTTPException(status_code=502, detail={"error": f"Could not sign URL: {e}"})


@router.post("/sources/{source_id}/reprocess")
def reprocess_source(source_id: str, background: BackgroundTasks,
                           authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_source(source_id, user_id)
    get_supabase().table("note_resources").update(
        {"status": "queued", "error": None}).eq("id", source_id).execute()
    background.add_task(process_resource, source_id)
    return {"ok": True}


@router.post("/sources/{source_id}/capture")
def capture_media(source_id: str, body: CaptureRequest,
                        authorization: str = Header()):
    user_id = get_user_id(authorization)
    r = _own_source(source_id, user_id)
    if r["kind"] not in ("video", "youtube"):
        raise HTTPException(status_code=400,
                            detail={"error": "Capture only works on video sources"})
    try:
        return capture(r, body.type, body.start, body.end)
    except CaptureError as e:
        raise HTTPException(status_code=422, detail={"error": str(e)})


@router.post("/sources/{source_id}/formula-latex")
def formula_latex(source_id: str, body: FormulaRequest,
                        authorization: str = Header()):
    user_id = get_user_id(authorization)
    source = _own_source(source_id, user_id)
    rows = (get_supabase().table("resource_elements").select("*")
            .eq("id", body.element_id).eq("user_id", user_id)
            .eq("resource_id", source_id).execute().data)
    if not rows:
        raise HTTPException(status_code=404, detail={"error": "Element not found"})
    el = rows[0]
    if el.get("latex"):
        # Read once, kept (migration 034): no second OCR call for the same formula.
        return {"latex": el["latex"]}
    if not el.get("image_path"):
        raise HTTPException(status_code=422, detail={"error": "Element has no image crop"})
    from services.agent.source_tools import SourceToolError, element_latex
    try:
        return {"latex": element_latex(el, user_id, str(source.get("note_id") or ""))}
    except SourceToolError as e:
        raise HTTPException(status_code=422, detail={"error": str(e)})
    except CaptureError as e:
        raise HTTPException(status_code=422, detail={"error": str(e)})
    except Exception as e:
        raise HTTPException(status_code=502, detail={"error": f"Formula OCR failed: {e}"})


_MODEL_MAX_BYTES = 50 * 1024 * 1024
_MODEL_TYPES = {".glb": "model/gltf-binary", ".stl": "model/stl"}


class ModelUploadUrlRequest(BaseModel):
    filename: str


def _model_ext(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in _MODEL_TYPES:
        raise HTTPException(status_code=400, detail={"error": "Drop a .glb or .stl file."})
    return ext


@router.post("/notes/{note_id}/model-upload-url")
def model_upload_url(note_id: str, body: ModelUploadUrlRequest, authorization: str = Header()):
    """Step 1 of a model drop: a one-time link the browser uploads the file to, straight to
    Storage (no Vercel 4.5 MB cap). Step 2 is POST model-asset with the `upload_path`."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    path = f"{user_id}/notes/{note_id}/models/{uuid.uuid4().hex}{_model_ext(body.filename)}"
    try:
        signed = storage.signed_upload(path)
    except Exception as e:
        raise HTTPException(status_code=502, detail={"error": f"Could not start the upload: {e}"})
    return {"upload_path": path, "token": signed["token"]}


@router.post("/notes/{note_id}/model-asset")
async def upload_model_asset(note_id: str, file: UploadFile | None = File(default=None),
                             upload_path: str | None = Form(default=None),
                             authorization: str = Header()):
    """A 3D model dropped into a note (ArtCraft study 7b) → a long-lived link the note's live
    block can load. Only single-file formats: a .gltf usually needs side files. The file comes
    in the request (`file`, ≤ 4.5 MB through Vercel) or is already in Storage (`upload_path`
    from model-upload-url)."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    if upload_path:
        m = re.fullmatch(rf"{re.escape(user_id)}/notes/{re.escape(note_id)}/models/[0-9a-f]{{32}}(\.glb|\.stl)",
                         upload_path)
        if not m:
            raise HTTPException(status_code=400, detail={"error": "Invalid upload path."})
        ext, path = m.group(1), upload_path
        try:
            found = storage.exists(path)
            magic = storage.head(path, 4) if found and ext == ".glb" else b"glTF"
        except Exception as e:
            raise HTTPException(status_code=502, detail={"error": f"Could not check the upload: {e}"})
        if not found:
            raise HTTPException(status_code=400,
                                detail={"error": "The file didn't finish uploading. Try again."})
        if magic != b"glTF":
            storage.remove([path])
            raise HTTPException(status_code=400, detail={"error": "This isn't a valid .glb file."})
    else:
        if file is None:
            raise HTTPException(status_code=400, detail={"error": "Drop a .glb or .stl file."})
        ext = _model_ext(file.filename or "")
        data = await file.read(_MODEL_MAX_BYTES + 1)
        if not data or len(data) > _MODEL_MAX_BYTES:
            raise HTTPException(status_code=413, detail={"error": "The model is empty or larger than 50 MB."})
        if ext == ".glb" and not data.startswith(b"glTF"):
            raise HTTPException(status_code=400, detail={"error": "This isn't a valid .glb file."})
        path = f"{user_id}/notes/{note_id}/models/{uuid.uuid4().hex}{ext}"
        storage.upload(path, data, _MODEL_TYPES[ext])
    # Long-lived on purpose (ledger B2): the link sits inside the note.
    return {"url": storage.signed_url(path, 10 * 365 * 24 * 3600), "path": path}


@router.post("/notes/{note_id}/diagram-from-image")
async def diagram_from_image_route(note_id: str, file: UploadFile = File(...),
                                   authorization: str = Header()):
    """A diagram photo → Mermaid source for a live block in this note. The photo is the note's
    content, so the note's privacy level decides which model may see it."""
    from services import privacy
    from services.live_block import MAX_IMAGE_BYTES, diagram_from_image
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    data = await file.read(MAX_IMAGE_BYTES + 1)
    try:
        with privacy.handling([note_id], user_id):
            code = diagram_from_image(data, (file.content_type or "").lower(), user_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail={"error": str(e)})
    return {"code": code}


# ── synthesis ────────────────────────────────────────────────────────────────

@router.post("/notes/{note_id}/synthesize")
def synthesize(note_id: str, body: SynthesizeRequest,
                     background: BackgroundTasks, authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    if body.mode not in ("replace", "append"):
        raise HTTPException(status_code=400,
                            detail={"error": "mode must be 'replace' or 'append'"})
    get_supabase().table("note_synthesis").upsert({
        "note_id": note_id, "user_id": user_id, "status": "queued", "error": None,
        "applied_at": None,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="note_id").execute()
    background.add_task(run_synthesis, note_id, body.mode)
    return {"ok": True, "status": "queued"}


@router.get("/notes/{note_id}/skills")
def list_note_skills(note_id: str, authorization: str = Header()):
    """Every skill this workspace can offer for this note, priced.

    Each entry says what it would cost and, when it cannot run yet, why —
    "comparing needs at least two sources" is a better thing to show than a
    disabled button with no explanation.
    """
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    return {"skills": [estimate_skill(note_id, user_id, s)
                       for s in workspace_skills()]}


@router.post("/notes/{note_id}/skills/{skill_name}/run")
def run_note_skill(note_id: str, skill_name: str,
                         background: BackgroundTasks,
                         authorization: str = Header()):
    """Run one skill over this note's sources. The result lands in the same
    synthesis row the editor already applies drafts from."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    get_supabase().table("note_synthesis").upsert({
        "note_id": note_id, "user_id": user_id, "status": "queued", "error": None,
        "applied_at": None,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="note_id").execute()
    background.add_task(run_skill, note_id, user_id, skill_name)
    return {"ok": True, "status": "queued", "skill": skill_name}


@router.get("/notes/{note_id}/synthesis/estimate")
def get_synthesis_estimate(note_id: str, authorization: str = Header()):
    """Priced preview of the Generate action — computed from stored chunks, so
    asking what it would cost costs nothing. Also carries the current
    `on_drop` policy, so the client needs one round trip, not two."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    return estimate_synthesis(note_id, user_id)


@router.get("/notes/{note_id}/synthesis")
def get_synthesis(note_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    rows = (get_supabase().table("note_synthesis").select("*")
            .eq("note_id", note_id).eq("user_id", user_id).execute().data)
    if not rows:
        return {"status": "none", "source_ids": []}
    r = rows[0]
    return {"status": r.get("status"), "html": r.get("html"),
            "source_ids": r.get("source_ids") or [],
            "title_suggestion": r.get("title_suggestion"),
            "error": r.get("error"), "applied_at": r.get("applied_at"),
            "updated_at": r.get("updated_at"),
            # What the last model call on this note actually cost, straight
            # from the run log — the estimate shown before the click, answered.
            "last_run": last_run_for_note(note_id)}


class AiOutputRequest(BaseModel):
    skill: str
    html: str


_ai_outputs_warned = False


@router.post("/notes/{note_id}/ai-outputs")
def record_ai_output(note_id: str, body: AiOutputRequest, authorization: str = Header()):
    """Keep what the AI put into this note (E12) — so "Learn from my edits"
    can later compare it with the note as the user left it. Best effort: a
    failure here must never stand between the user and their note."""
    global _ai_outputs_warned
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    try:
        get_supabase().table("ai_outputs").insert({
            "user_id": user_id, "note_id": note_id,
            "skill": body.skill[:64], "html": body.html}).execute()
    except Exception as e:                          # noqa: BLE001
        if not _ai_outputs_warned:
            logger.warning("ai_outputs not recorded — apply supabase/migrations/"
                           "022_ai_outputs.sql (%s)", str(e)[:160])
            _ai_outputs_warned = True
        return {"recorded": False}
    return {"recorded": True}


@router.post("/notes/{note_id}/synthesis/applied")
def mark_synthesis_applied(note_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    now = datetime.now(timezone.utc).isoformat()
    get_supabase().table("note_synthesis").update(
        {"applied_at": now, "updated_at": now}).eq("note_id", note_id).eq(
        "user_id", user_id).execute()
    return {"ok": True, "applied_at": now}


# ── note anchors (note block ↔ source position sync) ─────────────────────────

@router.put("/notes/{note_id}/anchors")
def put_anchors(note_id: str, body: list[AnchorRow],
                      authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    db = get_supabase()
    # Only anchors pointing at THIS note's own sources may be stored: a stale id
    # would otherwise fail the insert after the delete has already committed and
    # take every anchor with it, and an unvalidated id is a cross-user reference
    # (this client uses the service role and bypasses RLS).
    own = {str(r["id"]) for r in (db.table("note_resources").select("id")
                                 .eq("note_id", note_id).eq("user_id", user_id)
                                 .execute().data or [])}
    rows = [a for a in body if str(a.resource_id) in own]
    dropped = len(body) - len(rows)
    if dropped:
        logger.warning(f"note {note_id}: dropped {dropped} anchor(s) whose source "
                       f"is not attached to this note")
    db.table("note_anchors").delete().eq("note_id", note_id).execute()
    if rows:
        db.table("note_anchors").insert([
            {"note_id": note_id, "user_id": user_id,
             "resource_id": a.resource_id, "block_id": a.block_id,
             "anchor_type": a.anchor_type,
             "anchor_start": a.anchor_start, "anchor_end": a.anchor_end}
            for a in rows
        ]).execute()
    return {"ok": True, "count": len(rows), "dropped": dropped}


@router.get("/notes/{note_id}/anchors")
def get_anchors(note_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    return (get_supabase().table("note_anchors").select("*")
            .eq("note_id", note_id).eq("user_id", user_id).execute().data or [])


# ── grounded chat ────────────────────────────────────────────────────────────

@router.post("/notes/{note_id}/chat")
async def note_chat(note_id: str, body: ChatRequest, authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)

    async def stream():
        async for ev in run_note_chat(note_id, user_id, body.messages,
                                      skill=body.skill, focus=body.focus):
            yield "data: " + json.dumps(ev) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@router.get("/notes/{note_id}/chat/skills")
def note_chat_skills(note_id: str, authorization: str = Header()):
    """The jobs the chat offers as /commands on this note, each priced."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace.skill_run import chat_skills
    return {"skills": chat_skills(note_id, user_id)}


# ── units: a worksheet solved part by part (docs/INTERACTIVE_NOTES_DESIGN.md) ──

class UnitBind(BaseModel):
    key: str
    block_id: str


class UnitRedo(BaseModel):
    current_html: str = ""
    note: str = ""
    #: the parts before it in its exercise, as the note has them (their results carry forward);
    #: for a guide chapter, the chapters before it as the student approved them
    before_html: str = ""
    #: a guide: the same chapters as the AI wrote them (what the student changed is the difference)
    ai_html: str = ""


class UnitFinish(BaseModel):
    #: each exercise as the note has it now: key → its heading block's HTML
    exercises: dict[str, str] = {}


class UnitCheck(BaseModel):
    #: each answer under the part, as the note has it now: key → its heading block's HTML
    answers: dict[str, str] = {}


class UnitPatch(BaseModel):
    state: str | None = None      # "checked" / "written" (unchecked)
    pending: bool | None = None   # False once Keep / Back to old is chosen


@router.get("/notes/{note_id}/units")
def get_units(note_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    return {"units": units.public(units.load_rows(note_id, user_id))}


@router.put("/notes/{note_id}/units/bind")
def bind_units(note_id: str, body: list[UnitBind], authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    return {"ok": True, "count": units.bind_blocks(note_id, user_id,
                                                   [b.model_dump() for b in body])}


class UnitSolve(BaseModel):
    #: what each part must show, as the note's "Needs:" lines say now
    needs: dict[str, list[str]] = {}


@router.post("/notes/{note_id}/units/solve")
async def solve_units(note_id: str, body: UnitSolve | None = None,
                      authorization: str = Header()):
    """Solve all, streamed: one `unit` event per exercise as it lands, then
    `finish` (Overview + revision sheet), then `done`."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    needs = {k: [str(x)[:80] for x in v][:8] for k, v in ((body.needs if body else {}) or {}).items()}

    async def stream():
        async for ev in units.solve_events(note_id, user_id, needs):
            yield "data: " + json.dumps(ev) + "\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@router.post("/notes/{note_id}/units/{key}/redo")
def redo_unit(note_id: str, key: str, body: UnitRedo, authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    try:
        return units.redo(note_id, user_id, key, body.current_html[:60_000], body.note[:1000],
                          body.before_html[:150_000], body.ai_html[:150_000])
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)})
    except RuntimeError as e:
        # Every model failed: the chat and the note say which and why, not "500".
        raise HTTPException(status_code=502, detail={"error": str(e)[:400]})


@router.post("/notes/{note_id}/units/finish")
def finish_units(note_id: str, body: UnitFinish, authorization: str = Header()):
    """Write the Overview and the revision sheet from the solved exercises in the note."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    exercises = {k[:40]: v[:120_000] for k, v in list(body.exercises.items())[:40]}
    try:
        units.not_for_a_guide(note_id, user_id)
        return units.finish_from_note(note_id, user_id, exercises)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)})


class UnitRebind(BaseModel):
    html: str


@router.post("/notes/{note_id}/units/{key}/rebind")
def rebind_unit(note_id: str, key: str, body: UnitRebind, authorization: str = Header()):
    """A guide chapter put back (Back to old): its sections again, from the HTML
    back in the note → every heading's key, in order, for the note to pin."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import guide_units
    return {"keys": guide_units.rebind(note_id, user_id, key, body.html[:200_000])}


@router.get("/notes/{note_id}/units/{key}/skeleton")
def part_skeleton(note_id: str, key: str, authorization: str = Header()):
    """A part's skeleton and its place, to put back a part whose heading left the note."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import guide_units, units
    try:
        if guide_units.is_guide(units.load_rows(note_id, user_id)):
            return guide_units.part_skeleton(note_id, user_id, key)
        return units.part_skeleton(note_id, user_id, key)
    except ValueError as e:
        raise HTTPException(status_code=404, detail={"error": str(e)})


class ChatAck(BaseModel):
    ticket: str
    ok: bool
    error: str = ""
    landed: list[str] = []
    outline: list[dict] | None = None
    html: str = ""
    data: dict = {}


@router.post("/notes/{note_id}/chat/ack")
def chat_ack(note_id: str, body: ChatAck, authorization: str = Header()):
    """The browser says what it did with a change the chat made to the open note."""
    user_id = get_user_id(authorization)
    from services.agent import client_calls
    heard = client_calls.answer(body.ticket, user_id, {
        "ok": body.ok, "error": body.error[:500], "landed": body.landed[:400],
        "outline": body.outline[:3000] if body.outline is not None else None,
        "html": body.html[:60_000], "data": body.data})
    return {"heard": heard}


class UnitQuestion(BaseModel):
    passage: str
    page: int | None = None


@router.post("/notes/{note_id}/units/question")
def add_question(note_id: str, body: UnitQuestion, authorization: str = Header()):
    """Add as a question: a passage of the sheet the plan missed becomes a new part."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    try:
        units.not_for_a_guide(note_id, user_id)
        return units.add_question(note_id, user_id, body.passage[:3000], body.page)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)})


class UnitRule(BaseModel):
    name: str
    #: key → that exercise's HTML, as the note holds it now
    exercises: dict[str, str] = {}
    level: str = ""
    old_box: str = ""


@router.post("/notes/{note_id}/units/rule")
def refresh_rule(note_id: str, body: UnitRule, authorization: str = Header()):
    """One rule box of the revision sheet, written again from the solutions using it."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    exercises = {k[:40]: v[:120_000] for k, v in list(body.exercises.items())[:40]}
    try:
        units.not_for_a_guide(note_id, user_id)
        return units.refresh_rule(note_id, user_id, body.name[:200], exercises,
                                  body.level[:20], body.old_box[:8000])
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)})


@router.post("/notes/{note_id}/units/{key}/check")
def check_unit(note_id: str, key: str, body: UnitCheck, authorization: str = Header()):
    """Check with AI: a blind solve of the part compared with the note's answers
    (`_root`: every answer of the worksheet, in one call)."""
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    answers = {k[:40]: v[:30_000] for k, v in list(body.answers.items())[:60]}
    try:
        units.not_for_a_guide(note_id, user_id)
        return units.ai_check(note_id, user_id, "" if key == "_root" else key, answers)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": str(e)})


@router.patch("/notes/{note_id}/units/{key}")
def patch_unit(note_id: str, key: str, body: UnitPatch, authorization: str = Header()):
    user_id = get_user_id(authorization)
    _own_note(note_id, user_id)
    from services.workspace import units
    fields: dict = {}
    if body.state is not None:
        if body.state not in ("checked", "written"):
            raise HTTPException(status_code=400, detail={"error": "state must be checked or written"})
        fields["state"] = body.state
        if body.state == "checked":
            fields["problems"] = []      # you looked: what the checks found is settled
    if body.pending is not None:
        fields["pending"] = body.pending
    if fields:
        units.update_unit(note_id, user_id, "" if key == "_root" else key, fields)
    return {"ok": True}


# ── recent sessions (the empty shell's recents strip) ────────────────────────

@router.get("/sessions/recent")
def recent_sessions(authorization: str = Header(), limit: int = 12):
    user_id = get_user_id(authorization)
    db = get_supabase()
    srcs = (db.table("note_resources").select("note_id,kind,title,order_index")
            .eq("user_id", user_id).order("created_at", desc=True)
            .limit(200).execute().data or [])
    by_note: dict[str, dict] = {}
    for s in srcs:
        entry = by_note.setdefault(s["note_id"], {
            "note_id": s["note_id"], "source_count": 0, "kinds": []})
        entry["source_count"] += 1
        if s["kind"] not in entry["kinds"]:
            entry["kinds"].append(s["kind"])
    if not by_note:
        return []
    notes = (db.table("notes").select("id,title,updated_at,deleted_at")
             .in_("id", list(by_note)).execute().data or [])
    out = []
    for n in notes:
        if n.get("deleted_at"):
            continue
        out.append({**by_note[n["id"]], "title": n.get("title") or "Untitled",
                    "updated_at": n.get("updated_at")})
    out.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    return out[:limit]


@router.get("/sessions/projects")
async def project_workspaces(authorization: str = Header()):
    """The workspaces that are projects, for the recents strip (with their phase)."""
    user_id = get_user_id(authorization)
    from services.pm.tools import project_workspaces as _list
    return await _list(user_id)


@router.get("/notes/{note_id}/project")
async def note_project(note_id: str, authorization: str = Header()):
    """The project this workspace is, if any: phase, steps, next step, pages."""
    user_id = get_user_id(authorization)
    if not re.fullmatch(r"[0-9a-f-]{36}", note_id):
        raise HTTPException(status_code=404, detail={"error": "Note not found"})
    from services.pm.tools import workspace_state
    return await workspace_state(user_id, note_id)


# ── AI providers ─────────────────────────────────────────────────────────────

@router.get("/ai-providers")
def list_ai_providers(authorization: str = Header()):
    user_id = get_user_id(authorization)
    rows = (get_supabase().table("ai_providers").select("*")
            .eq("user_id", user_id).order("created_at").execute().data or [])
    for r in rows:
        key = r.pop("api_key", "") or ""
        r["api_key_hint"] = ("…" + key[-4:]) if len(key) >= 8 else "set"
    return rows


@router.post("/ai-providers")
def create_ai_provider(body: ProviderCreate, authorization: str = Header()):
    user_id = get_user_id(authorization)
    if body.provider not in ("gemini", "anthropic", "openai", "openai_compatible"):
        raise HTTPException(status_code=400, detail={"error": "Unknown provider"})
    if body.provider == "openai_compatible" and not body.base_url:
        raise HTTPException(status_code=400,
                            detail={"error": "openai_compatible needs base_url"})
    if body.base_url:
        # The server will POST chats to this address: the egress guard (SSRF).
        from services import egress
        try:
            egress.check_url(body.base_url)
        except egress.EgressBlocked as e:
            raise HTTPException(status_code=400, detail={"error": str(e)}) from None
    row = get_supabase().table("ai_providers").insert({
        "user_id": user_id, "provider": body.provider,
        "label": body.label or body.provider, "api_key": body.api_key,
        "base_url": body.base_url, "chat_model": body.chat_model,
    }).execute().data[0]
    row.pop("api_key", None)
    return row


@router.patch("/ai-providers/{provider_id}")
def patch_ai_provider(provider_id: str, body: ProviderPatch,
                            authorization: str = Header()):
    user_id = get_user_id(authorization)
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    if not patch:
        return {"ok": True}
    rows = (get_supabase().table("ai_providers").update(patch)
            .eq("id", provider_id).eq("user_id", user_id).execute().data)
    if not rows:
        raise HTTPException(status_code=404, detail={"error": "Provider not found"})
    out = rows[0]
    out.pop("api_key", None)
    return out


@router.delete("/ai-providers/{provider_id}")
def delete_ai_provider(provider_id: str, authorization: str = Header()):
    user_id = get_user_id(authorization)
    get_supabase().table("ai_providers").delete().eq("id", provider_id).eq(
        "user_id", user_id).execute()
    return {"ok": True}
