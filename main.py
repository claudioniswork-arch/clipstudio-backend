
import re
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from youtube_transcript_api import YouTubeTranscriptApi

app = FastAPI(
    title="CLIPSTUDIO API",
    description="Busca de legendas e identificação de possíveis melhores momentos.",
    version="1.2.0"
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
    transcript: str | None = None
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


KEYWORDS = [
    "incrível", "impressionante", "surpreendente",
    "não acredito", "meu deus", "engraçado",
    "absurdo", "finalmente", "segredo", "descobri",
    "melhor", "pior", "vitória", "erro", "surpresa",
    "nunca", "primeira vez", "consegui", "impossível",
    "caramba", "sério", "olha isso", "de repente",
    "amazing", "unbelievable", "crazy", "secret",
    "never", "finally", "incredible", "wow",
    "what", "really", "surprise"
]


def score_text(text):
    lower = text.lower()
    score = 0

    for keyword in KEYWORDS:
        if keyword in lower:
            score += 2

    score += text.count("!") * 1.5
    score += text.count("?")

    words = text.split()

    if len(words) > 20:
        score += 1

    if text.isupper() and len(text) > 10:
        score += 1

    return score


def find_moments(snippets, duration, quantity):
    if not snippets:
        return []

    total_time = max(
        item["start"] + item["duration"]
        for item in snippets
    )

    step = max(10, duration // 2)
    candidates = []

    start = 0

    while start < total_time:
        end = min(start + duration, total_time)

        text_parts = [
            item["text"]
            for item in snippets
            if item["start"] < end
            and item["start"] + item["duration"] > start
        ]

        combined_text = " ".join(text_parts).strip()

        if len(combined_text) >= 40:
            score = score_text(combined_text)

            candidates.append({
                "start": round(start, 2),
                "end": round(end, 2),
                "duration": round(end - start, 2),
                "title": combined_text[:90],
                "transcript": combined_text,
                "score": round(score, 2)
            })

        start += step

    candidates.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    selected = []

    for candidate in candidates:
        overlaps = any(
            candidate["start"] < item["end"]
            and candidate["end"] > item["start"]
            for item in selected
        )

        if not overlaps:
            selected.append(candidate)

        if len(selected) >= quantity:
            break

    selected.sort(key=lambda item: item["start"])

    return selected


def fetch_transcript(video_id):
    api = YouTubeTranscriptApi()

    transcript_list = api.list(video_id)

    available = list(transcript_list)

    if not available:
        raise ValueError("Nenhuma legenda disponível.")

    preferred = ["pt", "pt-BR", "en", "es"]

    chosen = next(
        (
            item for language in preferred
            for item in available
            if item.language_code.lower() == language.lower()
        ),
        available[0]
    )

    fetched = chosen.fetch()

    snippets = [
        {
            "text": item.text,
            "start": item.start,
            "duration": item.duration
        }
        for item in fetched
    ]

    return snippets, chosen.language, chosen.is_generated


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

    try:
        if data.transcript:
            snippets = [
                {
                    "text": line,
                    "start": index * 5,
                    "duration": 5
                }
                for index, line in enumerate(
                    data.transcript.splitlines()
                )
                if line.strip()
            ]

            language = "manual"
            generated = False

        else:
            snippets, language, generated = fetch_transcript(
                video_id
            )

    except Exception as error:
        return {
            "success": False,
            "status": "transcript_unavailable",
            "message": (
                "Não foi possível obter as legendas deste vídeo. "
                "Ele pode não ter legendas acessíveis ou o YouTube "
                "pode ter bloqueado a solicitação."
            ),
            "video_id": video_id,
            "error_type": type(error).__name__
        }

    clips = find_moments(
        snippets,
        data.duration,
        data.quantity
    )

    if not clips:
        return {
            "success": False,
            "status": "no_moments_found",
            "message": "Não encontramos trechos suficientes para sugerir cortes.",
            "video_id": video_id,
            "language": language
        }

    return {
        "success": True,
        "status": "analysis_completed",
        "message": "Possíveis melhores momentos identificados.",
        "video_id": video_id,
        "language": language,
        "automatic_captions": generated,
        "clips": clips,
        "note": (
            "Os momentos foram classificados por regras de texto. "
            "Os vídeos ainda não foram cortados ou renderizados."
        )
    }
import re
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from youtube_transcript_api import YouTubeTranscriptApi

app = FastAPI(
    title="CLIPSTUDIO API",
    description="Busca de legendas e identificação de possíveis melhores momentos.",
    version="1.2.0"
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
    transcript: str | None = None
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


KEYWORDS = [
    "incrível", "impressionante", "surpreendente",
    "não acredito", "meu deus", "engraçado",
    "absurdo", "finalmente", "segredo", "descobri",
    "melhor", "pior", "vitória", "erro", "surpresa",
    "nunca", "primeira vez", "consegui", "impossível",
    "caramba", "sério", "olha isso", "de repente",
    "amazing", "unbelievable", "crazy", "secret",
    "never", "finally", "incredible", "wow",
    "what", "really", "surprise"
]


def score_text(text):
    lower = text.lower()
    score = 0

    for keyword in KEYWORDS:
        if keyword in lower:
            score += 2

    score += text.count("!") * 1.5
    score += text.count("?")

    words = text.split()

    if len(words) > 20:
        score += 1

    if text.isupper() and len(text) > 10:
        score += 1

    return score


def find_moments(snippets, duration, quantity):
    if not snippets:
        return []

    total_time = max(
        item["start"] + item["duration"]
        for item in snippets
    )

    step = max(10, duration // 2)
    candidates = []

    start = 0

    while start < total_time:
        end = min(start + duration, total_time)

        text_parts = [
            item["text"]
            for item in snippets
            if item["start"] < end
            and item["start"] + item["duration"] > start
        ]

        combined_text = " ".join(text_parts).strip()

        if len(combined_text) >= 40:
            score = score_text(combined_text)

            candidates.append({
                "start": round(start, 2),
                "end": round(end, 2),
                "duration": round(end - start, 2),
                "title": combined_text[:90],
                "transcript": combined_text,
                "score": round(score, 2)
            })

        start += step

    candidates.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    selected = []

    for candidate in candidates:
        overlaps = any(
            candidate["start"] < item["end"]
            and candidate["end"] > item["start"]
            for item in selected
        )

        if not overlaps:
            selected.append(candidate)

        if len(selected) >= quantity:
            break

    selected.sort(key=lambda item: item["start"])

    return selected


def fetch_transcript(video_id):
    api = YouTubeTranscriptApi()

    transcript_list = api.list(video_id)

    available = list(transcript_list)

    if not available:
        raise ValueError("Nenhuma legenda disponível.")

    preferred = ["pt", "pt-BR", "en", "es"]

    chosen = next(
        (
            item for language in preferred
            for item in available
            if item.language_code.lower() == language.lower()
        ),
        available[0]
    )

    fetched = chosen.fetch()

    snippets = [
        {
            "text": item.text,
            "start": item.start,
            "duration": item.duration
        }
        for item in fetched
    ]

    return snippets, chosen.language, chosen.is_generated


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

    try:
        if data.transcript:
            snippets = [
                {
                    "text": line,
                    "start": index * 5,
                    "duration": 5
                }
                for index, line in enumerate(
                    data.transcript.splitlines()
                )
                if line.strip()
            ]

            language = "manual"
            generated = False

        else:
            snippets, language, generated = fetch_transcript(
                video_id
            )

    except Exception as error:
        return {
            "success": False,
            "status": "transcript_unavailable",
            "message": (
                "Não foi possível obter as legendas deste vídeo. "
                "Ele pode não ter legendas acessíveis ou o YouTube "
                "pode ter bloqueado a solicitação."
            ),
            "video_id": video_id,
            "error_type": type(error).__name__
        }

    clips = find_moments(
        snippets,
        data.duration,
        data.quantity
    )

    if not clips:
        return {
            "success": False,
            "status": "no_moments_found",
            "message": "Não encontramos trechos suficientes para sugerir cortes.",
            "video_id": video_id,
            "language": language
        }

    return {
        "success": True,
        "status": "analysis_completed",
        "message": "Possíveis melhores momentos identificados.",
        "video_id": video_id,
        "language": language,
        "automatic_captions": generated,
        "clips": clips,
        "note": (
            "Os momentos foram classificados por regras de texto. "
            "Os vídeos ainda não foram cortados ou renderizados."
        )
    }
