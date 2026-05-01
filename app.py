from __future__ import annotations

import re
import json
import os
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from flask import Flask, jsonify, render_template, request, send_file
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parent
UPLOAD_DIR = ROOT / "storage" / "uploads"
OUTPUT_DIR = ROOT / "storage" / "outputs"
STATIC_DIR = ROOT / "static"
MAX_UPLOAD_MB = 80
ELEVENLABS_API_BASE = "https://api.elevenlabs.io/v1"
ELEVENLABS_DEFAULT_MODEL = "eleven_multilingual_v2"
ELEVENLABS_MAX_CHARS = 9000

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__, static_folder=str(STATIC_DIR), template_folder=str(ROOT / "templates"))
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024

JobState = Literal["queued", "reading", "synthesizing", "done", "failed"]


def load_env_file() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


load_env_file()


@dataclass
class Job:
    id: str
    filename: str
    state: JobState = "queued"
    progress: int = 0
    message: str = "Queued"
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    output_path: str | None = None
    duration_hint: str | None = None
    error: str | None = None


jobs: dict[str, Job] = {}
jobs_lock = threading.Lock()


def set_job(job_id: str, **changes: object) -> None:
    with jobs_lock:
        job = jobs[job_id]
        for key, value in changes.items():
            setattr(job, key, value)


def public_job(job: Job) -> dict[str, object]:
    file_ext = Path(job.output_path).suffix if job.output_path else None
    return {
        "id": job.id,
        "filename": job.filename,
        "state": job.state,
        "progress": job.progress,
        "message": job.message,
        "createdAt": job.created_at,
        "downloadUrl": f"/api/jobs/{job.id}/download" if job.output_path else None,
        "fileExt": file_ext,
        "durationHint": job.duration_hint,
        "error": job.error,
    }


def slugify_filename(name: str) -> str:
    stem = Path(name).stem or "audiobook"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._")
    return stem[:80] or "audiobook"


def extract_pdf_text(pdf_path: Path, job_id: str) -> str:
    reader = PdfReader(str(pdf_path))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception as exc:
            raise ValueError("This PDF is encrypted and could not be opened.") from exc

    page_count = len(reader.pages)
    pieces: list[str] = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        normalized = re.sub(r"[ \t]+", " ", text)
        normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
        if normalized:
            pieces.append(normalized)
        set_job(
            job_id,
            progress=min(45, int(index / max(page_count, 1) * 45)),
            message=f"Reading page {index} of {page_count}",
        )

    full_text = "\n\n".join(pieces).strip()
    if len(full_text) < 40:
        raise ValueError("No readable text was found. Scanned PDFs need OCR before narration.")
    return full_text


def estimate_duration(text: str, rate: int) -> str:
    words = len(re.findall(r"\b\w+\b", text))
    words_per_minute = max(rate, 120)
    minutes = max(1, round(words / words_per_minute))
    hours, mins = divmod(minutes, 60)
    if hours:
        return f"{hours}h {mins}m"
    return f"{mins}m"


def elevenlabs_api_key() -> str | None:
    return os.environ.get("ELEVENLABS_API_KEY")


def api_json(url: str, *, method: str = "GET", body: dict[str, object] | None = None) -> dict[str, object]:
    api_key = elevenlabs_api_key()
    if not api_key:
        raise ValueError("ELEVENLABS_API_KEY is not set.")

    data = json.dumps(body).encode("utf-8") if body is not None else None
    request_obj = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Content-Type": "application/json",
            "xi-api-key": api_key,
        },
    )
    try:
        with urllib.request.urlopen(request_obj, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ValueError(f"ElevenLabs API error {exc.code}: {detail}") from exc


def elevenlabs_audio(voice_id: str, text: str, model_id: str, previous_text: str, next_text: str) -> bytes:
    api_key = elevenlabs_api_key()
    if not api_key:
        raise ValueError("ELEVENLABS_API_KEY is not set.")

    query = urllib.parse.urlencode({"output_format": "mp3_44100_128"})
    url = f"{ELEVENLABS_API_BASE}/text-to-speech/{urllib.parse.quote(voice_id)}?{query}"
    payload = {
        "text": text,
        "model_id": model_id,
        "voice_settings": {
            "stability": 0.55,
            "similarity_boost": 0.75,
            "style": 0.15,
            "use_speaker_boost": True,
        },
    }
    if previous_text:
        payload["previous_text"] = previous_text
    if next_text:
        payload["next_text"] = next_text

    request_obj = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "xi-api-key": api_key,
        },
    )
    try:
        with urllib.request.urlopen(request_obj, timeout=180) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise ValueError(f"ElevenLabs API error {exc.code}: {detail}") from exc


def chunk_text(text: str, max_chars: int = ELEVENLABS_MAX_CHARS) -> list[str]:
    paragraphs = [part.strip() for part in re.split(r"\n{2,}", text) if part.strip()]
    chunks: list[str] = []
    current = ""

    def push(piece: str) -> None:
        nonlocal current
        if not piece:
            return
        if len(current) + len(piece) + 2 <= max_chars:
            current = f"{current}\n\n{piece}".strip()
            return
        if current:
            chunks.append(current)
            current = ""
        if len(piece) <= max_chars:
            current = piece
            return
        sentences = re.split(r"(?<=[.!?])\s+", piece)
        for sentence in sentences:
            if len(sentence) <= max_chars:
                push(sentence)
            else:
                for start in range(0, len(sentence), max_chars):
                    push(sentence[start : start + max_chars])

    for paragraph in paragraphs:
        push(paragraph)
    if current:
        chunks.append(current)
    return chunks


def synthesize_with_say(text_path: Path, audio_path: Path, voice: str, rate: int) -> None:
    cmd = ["say", "-v", voice, "-r", str(rate), "-f", str(text_path), "-o", str(audio_path)]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def synthesize_with_elevenlabs(text: str, output_path: Path, voice_id: str, model_id: str, job_id: str) -> None:
    chunks = chunk_text(text)
    if not chunks:
        raise ValueError("No text chunks were created.")

    with output_path.open("wb") as audio_file:
        for index, chunk in enumerate(chunks, start=1):
            previous_text = chunks[index - 2][-500:] if index > 1 else ""
            next_text = chunks[index][:500] if index < len(chunks) else ""
            set_job(
                job_id,
                progress=55 + int((index - 1) / len(chunks) * 43),
                message=f"Creating narration chunk {index} of {len(chunks)}",
            )
            audio_file.write(elevenlabs_audio(voice_id, chunk, model_id, previous_text, next_text))


def create_audiobook(job_id: str, pdf_path: Path, provider: str, voice: str, rate: int, model_id: str) -> None:
    text_path: Path | None = None
    try:
        set_job(job_id, state="reading", progress=5, message="Reading PDF")
        text = extract_pdf_text(pdf_path, job_id)

        base_name = slugify_filename(pdf_path.name)
        text_path = OUTPUT_DIR / f"{job_id}.txt"
        text_path.write_text(text, encoding="utf-8")

        duration_hint = estimate_duration(text, rate)
        set_job(
            job_id,
            state="synthesizing",
            progress=55,
            message="Creating narration",
            duration_hint=duration_hint,
        )
        if provider == "elevenlabs":
            if not elevenlabs_api_key():
                raise ValueError("ELEVENLABS_API_KEY is not set.")
            audio_path = OUTPUT_DIR / f"{base_name}-{job_id[:8]}.mp3"
            synthesize_with_elevenlabs(text, audio_path, voice, model_id, job_id)
        else:
            audio_path = OUTPUT_DIR / f"{base_name}-{job_id[:8]}.m4a"
            synthesize_with_say(text_path, audio_path, voice, rate)

        set_job(
            job_id,
            state="done",
            progress=100,
            message="Audiobook ready",
            output_path=str(audio_path),
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        set_job(job_id, state="failed", progress=100, message="Failed", error=detail)
    except Exception as exc:
        set_job(job_id, state="failed", progress=100, message="Failed", error=str(exc))
    finally:
        if text_path and text_path.exists():
            text_path.unlink(missing_ok=True)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/voices")
def voices():
    local_voices = []
    try:
        result = subprocess.run(["say", "-v", "?"], check=True, capture_output=True, text=True)
    except Exception:
        local_voices = ["Alex", "Samantha", "Daniel"]
    else:
        parsed = []
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            name = line[: line.find("  ")].strip() if "  " in line else line.split()[0]
            if name:
                parsed.append(name)
        preferred = [voice for voice in ["Alex", "Samantha", "Daniel", "Karen"] if voice in parsed]
        remaining = [voice for voice in parsed if voice not in preferred]
        local_voices = preferred + remaining

    elevenlabs_voices = []
    elevenlabs_error = None
    if elevenlabs_api_key():
        try:
            data = api_json(f"{ELEVENLABS_API_BASE}/voices")
            for voice in data.get("voices", []):
                if isinstance(voice, dict) and voice.get("voice_id") and voice.get("name"):
                    elevenlabs_voices.append({"id": voice["voice_id"], "name": voice["name"]})
        except Exception as exc:
            elevenlabs_error = str(exc)

    return jsonify(
        {
            "defaultProvider": "elevenlabs" if elevenlabs_voices else "local",
            "elevenlabsConfigured": bool(elevenlabs_api_key()),
            "elevenlabsError": elevenlabs_error,
            "providers": {
                "elevenlabs": elevenlabs_voices,
                "local": [{"id": voice, "name": voice} for voice in local_voices],
            },
        }
    )


@app.post("/api/jobs")
def create_job():
    uploaded = request.files.get("pdf")
    if not uploaded or uploaded.filename == "":
        return jsonify({"error": "Choose a PDF file."}), 400
    if not uploaded.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Only PDF files are supported."}), 400

    provider = request.form.get("provider", "elevenlabs" if elevenlabs_api_key() else "local").strip()
    if provider not in {"elevenlabs", "local"}:
        provider = "local"

    voice = request.form.get("voice", "Alex").strip() or "Alex"
    model_id = request.form.get("model", ELEVENLABS_DEFAULT_MODEL).strip() or ELEVENLABS_DEFAULT_MODEL
    try:
        rate = int(request.form.get("rate", "175"))
    except ValueError:
        rate = 175
    rate = min(300, max(120, rate))

    job_id = uuid.uuid4().hex
    safe_name = f"{slugify_filename(uploaded.filename)}-{job_id[:8]}.pdf"
    pdf_path = UPLOAD_DIR / safe_name
    uploaded.save(pdf_path)

    job = Job(id=job_id, filename=uploaded.filename)
    with jobs_lock:
        jobs[job_id] = job

    thread = threading.Thread(
        target=create_audiobook,
        args=(job_id, pdf_path, provider, voice, rate, model_id),
        daemon=True,
    )
    thread.start()
    return jsonify(public_job(job)), 202


@app.get("/api/jobs/<job_id>")
def get_job(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify({"error": "Job not found."}), 404
        return jsonify(public_job(job))


@app.get("/api/jobs/<job_id>/download")
def download_job(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job.output_path:
            return jsonify({"error": "Audio file is not ready."}), 404
        output_path = Path(job.output_path)
    if not output_path.exists():
        return jsonify({"error": "Audio file no longer exists."}), 404
    return send_file(output_path, as_attachment=True, download_name=output_path.name)


@app.errorhandler(413)
def too_large(_error):
    return jsonify({"error": f"PDF is too large. Maximum size is {MAX_UPLOAD_MB} MB."}), 413


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001, debug=True)
