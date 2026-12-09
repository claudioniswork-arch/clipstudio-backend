
import re
from typing import Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

app = FastAPI(
    title="CLIPSTUDIO API",
    description="Análise de transcrições e identificação de melhores momentos.",
    version="1.1.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AnalyzeRequest(BaseModel):
    url: str
    transcript: Optional[str] = None
    duration: int = Field(default=30, ge=15, le=180)
    quantity: int = Field(default=3, ge=1, le=20)
    format: str = "9:16"
    subtitleStyle: str = "dynamic"
    template: str = "general"


def get_video_id(url):
    patterns = [
        r"(?:youtube\.com/watch\?v=)([a-zA-Z0-9_-]{11})",
        r"(?:youtu\.be/)([a-zA-Z0-9_-]{11})",
        r"(?:youtube\.com/shorts/)([a-zA-Z0-9_-]{11})",
        r"(?:youtube\.com/embed/)([a-zA-Z0-9_-]{11})",
    ]

    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)

    return None


def timestamp_to_seconds(value):
    parts = value.replace(",", ".").split(":")
    try:
        if len(parts) == 3:
            return (
                int(parts[0]) * 3600
                + int(parts[1]) * 60
                + float(parts[2])
            )
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
    except ValueError:
        return None

    return None


def analyze_transcript(transcript, duration, quantity):
    lines = transcript.splitlines()
    moments = []

    keywords = [
        "incrível", "impressionante", "surpreendente",
        "não acredito", " meu deus", " meu deus",
        "engraçado", "absurdo", "finalmente",
        "segredo", "descobri", "melhor", "pior",
        "vitória", "erro", "surpresa", "nunca",
        "primeira vez", "consegui", "impossível",
        "wow", "amazing", "unbelievable",
        "crazy", "secret", "never", "finally"
    ]

    for line in lines:
        line = line.strip()

        match = re.match(
            r"^\[?(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?)\]?\s*(.+)$",
            line
        )

        if not match:
            continue

        timestamp = timestamp_to_seconds(match.group(1))
        text = match.group(2).strip()

        if timestamp is None or len(text) < 12:
            continue

        lower_text = text.lower()
        score = 0

        for keyword in keywords:
            if keyword in lower_text:
                score += 2

        if "!" in text or "?" in text:
            score += 1

        if text.isupper():
            score += 1

        if score > 0:
            start = max(0, timestamp - duration * 0.25)
            end = start + duration

            moments.append({
                "start": round(start, 2),
                "end": round(end, 2),
                "title": text[:90],
                "transcript": text,
                "score": score
            })

    moments.sort(key=lambda item: item["score"], reverse=True)

    selected = []

    for moment in moments:
        overlaps = any(
            abs(moment["start"] - item["start"]) < duration
            for item in selected
        )

        if not overlaps:
            selected.append(moment)

        if len(selected) >= quantity:
            break

    return selected


@app.get("/")
def home():
    return {
        "status": "online",
        "name": "CLIPSTUDIO",
        "message": "Servidor funcionando!"
    }


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/analyze")
def analyze(data: AnalyzeRequest):
    video_id = get_video_id(data.url)

    if not video_id:
        return {
            "success": False,
            "status": "invalid_url",
            "message": "Envie um link válido do YouTube."
        }

    if not data.transcript:
        return {
            "success": False,
            "status": "transcript_required",
            "message": (
                "O link foi recebido. Para identificar os melhores "
                "momentos, precisamos obter uma transcrição com "
                "marcações de tempo por uma fonte autorizada."
            ),
            "video_id": video_id
        }

    clips = analyze_transcript(
        data.transcript,
        data.duration,
        data.quantity
    )

    if not clips:
        return {
            "success": False,
            "status": "no_moments_found",
            "message": (
                "Não foram encontrados momentos suficientes "
                "na transcrição enviada. Confira se ela contém "
                "marcações de tempo."
            ),
            "video_id": video_id
        }

    return {
        "success": True,
        "status": "analysis_completed",
        "message": "Momentos candidatos identificados na transcrição.",
        "video_id": video_id,
        "clips": clips
    }
