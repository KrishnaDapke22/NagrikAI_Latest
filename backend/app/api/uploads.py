import os
import uuid
import re
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from backend.app.auth.dependencies import get_current_user
from backend.app.models.user import User
from backend.app.ai.yolo_service import yolo_detector
from backend.app.services.department_service import canonicalize_category

router = APIRouter(prefix="/uploads", tags=["Uploads"])

UPLOAD_DIR = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)

# Allowed formats: images, videos, audio, pdf documents
ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_VIDEO_EXTS = {".mp4", ".webm"}
ALLOWED_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg"}
ALLOWED_DOC_EXTS = {".pdf"}
ALLOWED_EXTENSIONS = ALLOWED_IMAGE_EXTS | ALLOWED_VIDEO_EXTS | ALLOWED_AUDIO_EXTS | ALLOWED_DOC_EXTS

MAX_UPLOAD_SIZE_MB = int(os.getenv("MAX_UPLOAD_SIZE_MB", "25"))
MAX_FILE_SIZE = MAX_UPLOAD_SIZE_MB * 1024 * 1024

def _resolve_safe_upload_path(image_or_audio_url: str) -> str:
    """Resolve an uploaded file URL safely within UPLOAD_DIR, blocking path traversal."""
    clean_path = (image_or_audio_url or "").strip().lstrip("/")
    if clean_path.startswith("uploads/"):
        clean_path = clean_path[len("uploads/"):]
    if not clean_path:
        raise HTTPException(status_code=400, detail="Invalid upload file reference.")
    abs_path = os.path.realpath(os.path.join(UPLOAD_DIR, clean_path))
    if not abs_path.startswith(UPLOAD_DIR + os.sep):
        raise HTTPException(status_code=400, detail="Invalid upload path.")
    return abs_path

MAGIC_SIGNATURES = {
    ".jpg": [b"\xFF\xD8\xFF"],
    ".jpeg": [b"\xFF\xD8\xFF"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".pdf": [b"%PDF"],
    ".ogg": [b"OggS"],
    ".webm": [b"\x1a\x45\xdf\xa3"],
}

class ImageRelevanceRequest(BaseModel):
    image_url: str
    category: Optional[str] = None
    description: Optional[str] = None

class ImageRelevanceResponse(BaseModel):
    apparent_subject: str
    is_relevant: bool
    relevance_score: float
    confidence: float
    detected_features: list[str]
    notes: str

class YOLODetectRequest(BaseModel):
    image_url: str
    category_hint: Optional[str] = None
    text_context: Optional[str] = None

class AudioTranscribeRequest(BaseModel):
    audio_url: str
    language_hint: Optional[str] = "auto"

@router.post("")
def upload_file(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user)
):
    safe_name = os.path.basename(file.filename or "upload.jpg")
    ext = os.path.splitext(safe_name)[1].lower()

    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"File extension '{ext}' not permitted. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    # Read initial chunk to verify magic bytes and check size
    first_chunk = file.file.read(1024)
    if not first_chunk:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    # Validate file magic bytes
    if ext in MAGIC_SIGNATURES:
        valid_magic = any(first_chunk.startswith(sig) for sig in MAGIC_SIGNATURES[ext])
        if not valid_magic:
            raise HTTPException(
                status_code=400,
                detail=f"File content signature does not match extension '{ext}'."
            )
    elif ext == ".webp":
        if not (first_chunk.startswith(b"RIFF") and b"WEBP" in first_chunk[:16]):
            raise HTTPException(status_code=400, detail="File content signature does not match WebP format.")
    elif ext in {".mp4", ".m4a"}:
        if b"ftyp" not in first_chunk[:16]:
            raise HTTPException(status_code=400, detail="File content signature does not match MP4/M4A video/audio format.")
    elif ext == ".wav":
        if not (first_chunk.startswith(b"RIFF") and b"WAVE" in first_chunk[:16]):
            raise HTTPException(status_code=400, detail="File content signature does not match WAV audio format.")

    unique_filename = f"{uuid.uuid4().hex}{ext}"
    dest_path = os.path.join(UPLOAD_DIR, unique_filename)

    total_bytes = len(first_chunk)
    with open(dest_path, "wb") as buffer:
        buffer.write(first_chunk)
        while True:
            chunk = file.file.read(64 * 1024)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > MAX_FILE_SIZE:
                buffer.close()
                if os.path.exists(dest_path):
                    os.remove(dest_path)
                raise HTTPException(
                    status_code=413,
                    detail=f"File exceeds maximum allowed size of {MAX_FILE_SIZE // (1024 * 1024)} MB."
                )
            buffer.write(chunk)

    media_type = "IMAGE"
    if ext in ALLOWED_VIDEO_EXTS:
        media_type = "VIDEO"
    elif ext in ALLOWED_AUDIO_EXTS:
        media_type = "AUDIO"
    elif ext in ALLOWED_DOC_EXTS:
        media_type = "DOCUMENT"

    return {
        "url": f"/uploads/{unique_filename}",
        "filename": unique_filename,
        "size_bytes": total_bytes,
        "media_type": media_type
    }

@router.post("/detect-yolo")
def detect_yolo_objects(
    req: YOLODetectRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Visual civic defect detection on an uploaded image:
    Potholes, garbage piles, overflowing bins, road damage, waterlogging, damaged infrastructure.
    """
    abs_path = _resolve_safe_upload_path(req.image_url)
    if not os.path.exists(abs_path):
        raise HTTPException(status_code=404, detail="Uploaded image file not found on disk.")

    res = yolo_detector.detect_objects(
        image_path=abs_path,
        category_hint=req.category_hint,
        text_context=req.text_context
    )
    return res

@router.post("/transcribe-audio")
def transcribe_audio(
    req: AudioTranscribeRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Audio Speech-to-Text transcription endpoint.
    Disabled until an external or local STT engine is configured.
    """
    abs_path = _resolve_safe_upload_path(req.audio_url)
    if not os.path.exists(abs_path):
        raise HTTPException(status_code=404, detail="Audio file not found on disk.")

    raise HTTPException(
        status_code=501,
        detail="Server-side audio transcription is not configured in this environment. Use browser speech dictation or enter description text manually."
    )

@router.post("/verify-relevance", response_model=ImageRelevanceResponse)
def verify_image_relevance(
    req: ImageRelevanceRequest,
    current_user: User = Depends(get_current_user)
):
    """
    Evaluates evidence photograph relevance to the declared municipal complaint category.
    """
    category = canonicalize_category(req.category)
    abs_path = _resolve_safe_upload_path(req.image_url)

    if not os.path.exists(abs_path):
        raise HTTPException(status_code=404, detail="Uploaded image file not found on disk.")

    yolo_res = yolo_detector.detect_objects(abs_path, category_hint=category, text_context=req.description)
    if yolo_res["detected"] and len(yolo_res["objects"]) > 0:
        primary = yolo_res["objects"][0]
        return {
            "apparent_subject": f"{primary['display_name']} defect",
            "is_relevant": True,
            "relevance_score": float(primary["confidence"]),
            "confidence": float(primary["confidence"]),
            "detected_features": [obj["display_name"] for obj in yolo_res["objects"]],
            "notes": f"Verified visual evidence matching {category} using civic vision detector."
        }

    return {
        "apparent_subject": "Unclassified visual upload",
        "is_relevant": False,
        "relevance_score": 0.0,
        "confidence": 0.0,
        "detected_features": [],
        "notes": "No recognizable civic defect features were detected in the uploaded image."
    }
