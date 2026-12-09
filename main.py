
import os
import uuid
import shutil
import subprocess
import time
import math
import array
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, UploadFile, File, Form, BackgroundTasks, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

APP_VERSION = "3.0.0"

BASE_DIR = Path("/tmp/clipstudio")
BASE_DIR.mkdir(parents=True, exist_ok=True)

MAX_FILE_SIZE = 180 * 1024 * 1024
ALLOWED_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}

jobs = {}
jobs_lock = Lock()

app = FastAPI(
    title="CLIPSTUDIO API",
    description="Processamento automático de vídeos.",
    version=APP_VERSION
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def update_job(job_id, **values):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(values)


def get_duration(video_path):
    result = subprocess.run(
        [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(video_path)
        ],
        capture_output=True,
        text=True,
        timeout=60
    )

    if result.returncode != 0:
        raise RuntimeError("Não foi possível identificar a duração do vídeo.")

    return float(result.stdout.strip())


def analyze_audio(video_path, job_dir, duration, quantity):
    audio_path = job_dir / "audio.raw"

    update_job(
        job_id=job_dir.name,
        progress=12,
        message="Analisando o áudio do vídeo..."
    )

    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i", str(video_path),
            "-vn",
            "-ac", "1",
            "-ar", "4000",
            "-f", "s16le",
            "-acodec", "pcm_s16le",
            str(audio_path)
        ],
        capture_output=True,
        text=True,
        timeout=1800
    )

    if result.returncode != 0 or not audio_path.exists():
        raise RuntimeError(
            "Não foi possível extrair o áudio. Verifique se o vídeo possui áudio."
        )

    raw = audio_path.read_bytes()
    audio_path.unlink(missing_ok=True)

    samples = array.array("h")
    samples.frombytes(raw)

    if not samples:
        raise RuntimeError("O vídeo não possui áudio analisável.")

    sample_rate = 4000
    window = sample_rate
    scores = []

    for start in range(0, len(samples), window):
        chunk = samples[start:start + window]

        if not chunk:
            continue

        energy = sum(value * value for value in chunk) / len(chunk)
        scores.append(math.sqrt(energy))

    if not scores:
        raise RuntimeError("Não foi possível analisar o áudio.")

    # Média móvel de cinco segundos para evitar picos isolados.
    smoothed = []

    for index in range(len(scores)):
        left = max(0, index - 2)
        right = min(len(scores), index + 3)
        smoothed.append(sum(scores[left:right]) / (right - left))

    clip_duration = min(max(10, duration), max(10, get_duration(video_path)))

    candidates = sorted(
        range(len(smoothed)),
        key=lambda index: smoothed[index],
        reverse=True
    )

    selected = []
    minimum_gap = max(clip_duration * 0.8, 15)

    for index in candidates:
        center = index + 0.5

        if center >= get_duration(video_path):
            continue

        if all(abs(center - item) >= minimum_gap for item in selected):
            selected.append(center)

        if len(selected) >= quantity:
            break

    if not selected:
        selected = [
            min(get_duration(video_path) / 2, 10)
        ]

    # Preenche posições restantes com momentos distribuídos pelo vídeo.
    total_duration = get_duration(video_path)

    while len(selected) < quantity:
        candidate = (
            total_duration * (len(selected) + 1) / (quantity + 1)
        )

        if all(abs(candidate - item) >= minimum_gap for item in selected):
            selected.append(candidate)
        else:
            break

    return sorted(selected), total_duration


def make_filter(video_format):
    if video_format == "9:16":
        return (
            "scale=720:1280:force_original_aspect_ratio=increase,"
            "crop=720:1280"
        )

    if video_format == "1:1":
        return (
            "scale=720:720:force_original_aspect_ratio=increase,"
            "crop=720:720"
        )

    return (
        "scale=1280:720:force_original_aspect_ratio=decrease,"
        "pad=1280:720:(ow-iw)/2:(oh-ih)/2"
    )


def process_video(job_id, video_path, clip_duration, quantity, video_format):
    job_dir = BASE_DIR / job_id

    try:
        update_job(
            job_id,
            status="processing",
            progress=5,
            message="Preparando o vídeo..."
        )

        total_duration = get_duration(video_path)

        if total_duration < 5:
            raise RuntimeError("O vídeo é muito curto.")

        positions, total_duration = analyze_audio(
            video_path,
            job_dir,
            clip_duration,
            quantity
        )

        update_job(
            job_id,
            progress=35,
            message="Selecionando os melhores momentos..."
        )

        clips = []
        video_filter = make_filter(video_format)

        for index, center in enumerate(positions):
            actual_duration = min(clip_duration, total_duration)

            start = max(
                0,
                min(
                    center - actual_duration / 2,
                    total_duration - actual_duration
                )
            )

            filename = f"clip_{index + 1:02d}.mp4"
            output_path = job_dir / filename

            update_job(
                job_id,
                progress=35 + int((index / max(1, len(positions))) * 55),
                message=f"Gerando corte {index + 1} de {len(positions)}..."
            )

            result = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-ss", str(start),
                    "-i", str(video_path),
                    "-t", str(actual_duration),
                    "-vf", video_filter,
                    "-c:v", "libx264",
                    "-preset", "veryfast",
                    "-crf", "25",
                    "-c:a", "aac",
                    "-b:a", "128k",
                    "-movflags", "+faststart",
                    str(output_path)
                ],
                capture_output=True,
                text=True,
                timeout=1800
            )

            if result.returncode != 0 or not output_path.exists():
                raise RuntimeError(
                    f"Erro ao gerar o corte {index + 1}."
                )

            clips.append({
                "title": f"Melhor momento {index + 1}",
                "duration": f"{actual_duration:.0f} segundos",
                "start": round(start, 2),
                "end": round(start + actual_duration, 2),
                "downloadUrl": f"/jobs/{job_id}/clips/{filename}",
                "previewUrl": f"/jobs/{job_id}/clips/{filename}"
            })

        video_path.unlink(missing_ok=True)

        update_job(
            job_id,
            status="completed",
            progress=100,
            message="Todos os cortes foram gerados!",
            clips=clips
        )

    except Exception as error:
        video_path.unlink(missing_ok=True)

        update_job(
            job_id,
            status="error",
            progress=0,
            message="Não foi possível processar o vídeo.",
            error=str(error)
        )


@app.get("/")
def home():
    return {
        "status": "online",
        "name": "CLIPSTUDIO",
        "version": APP_VERSION,
        "message": "Servidor funcionando sem armazenamento externo."
    }


@app.get("/health")
def health():
    return {
        "status": "online",
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "ffprobe": shutil.which("ffprobe") is not None
    }


@app.post("/analyze-upload")
async def analyze_upload(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    duration: int = Form(60),
    quantity: int = Form(5),
    format: str = Form("9:16"),
    template: str = Form("general")
):
    filename = Path(file.filename or "video.mp4")
    extension = filename.suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Formato não permitido. Envie MP4, MOV, MKV, WEBM ou AVI."
        )

    if duration not in [30, 45, 60, 90]:
        raise HTTPException(status_code=400, detail="Duração inválida.")

    if quantity not in [3, 5, 10]:
        raise HTTPException(status_code=400, detail="Quantidade inválida.")

    if format not in ["9:16", "1:1", "16:9"]:
        raise HTTPException(status_code=400, detail="Formato de corte inválido.")

    job_id = uuid.uuid4().hex
    job_dir = BASE_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    video_path = job_dir / f"source{extension}"
    file_size = 0

    try:
        with video_path.open("wb") as destination:
            while True:
                chunk = await file.read(1024 * 1024)

                if not chunk:
                    break

                file_size += len(chunk)

                if file_size > MAX_FILE_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail="Vídeo muito grande. Limite inicial: 180 MB."
                    )

                destination.write(chunk)

    except Exception:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise

    finally:
        await file.close()

    if file_size == 0:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="Arquivo vazio.")

    with jobs_lock:
        jobs[job_id] = {
            "status": "queued",
            "progress": 0,
            "message": "Vídeo recebido. Preparando análise...",
            "clips": [],
            "error": None,
            "created_at": time.time()
        }

    background_tasks.add_task(
        process_video,
        job_id,
        video_path,
        duration,
        quantity,
        format
    )

    return {
        "success": True,
        "job_id": job_id,
        "status": "queued",
        "message": "Vídeo recebido com sucesso."
    }


@app.get("/jobs/{job_id}")
def job_status(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)

        if not job:
            raise HTTPException(status_code=404, detail="Processamento não encontrado.")

        return {
            "job_id": job_id,
            "status": job["status"],
            "progress": job["progress"],
            "message": job["message"],
            "clips": job["clips"],
            "error": job["error"]
        }


@app.get("/jobs/{job_id}/clips/{filename}")
def download_clip(job_id: str, filename: str):
    if Path(filename).name != filename or not filename.endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Arquivo inválido.")

    with jobs_lock:
        job = jobs.get(job_id)

        if not job or job["status"] != "completed":
            raise HTTPException(status_code=404, detail="Corte não encontrado.")

        allowed = any(
            clip["downloadUrl"].endswith("/" + filename)
            for clip in job["clips"]
        )

    if not allowed:
        raise HTTPException(status_code=404, detail="Corte não encontrado.")

    path = BASE_DIR / job_id / filename

    if not path.exists():
        raise HTTPException(status_code=404, detail="Arquivo temporário expirou.")

    return FileResponse(
        path,
        media_type="video/mp4",
        filename=filename
    )
