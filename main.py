
import os
import re
import uuid
from urllib.parse import urlparse

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field


# ==========================================
# BACKBLAZE B2 CONFIGURATION
# ==========================================

B2_KEY_ID = os.getenv("B2_KEY_ID", "").strip()
B2_APPLICATION_KEY = os.getenv("B2_APPLICATION_KEY", "").strip()
B2_BUCKET_NAME = os.getenv("B2_BUCKET_NAME", "").strip()
B2_ENDPOINT_RAW = os.getenv("B2_ENDPOINT", "").strip()

if not all([
    B2_KEY_ID,
    B2_APPLICATION_KEY,
    B2_BUCKET_NAME,
    B2_ENDPOINT_RAW
]):
    raise RuntimeError(
        "Variáveis do Backblaze B2 não configuradas no Render."
    )

# Accept endpoint with or without https://
if "://" not in B2_ENDPOINT_RAW:
    B2_ENDPOINT_RAW = "https://" + B2_ENDPOINT_RAW

parsed_endpoint = urlparse(B2_ENDPOINT_RAW)
endpoint_host = (parsed_endpoint.hostname or "").lower().strip()

# Extract region without relying on the previous regex
if endpoint_host.startswith("s3.") and endpoint_host.endswith(
    ".backblazeb2.com"
):
    B2_REGION = endpoint_host[3:].replace(
        ".backblazeb2.com", ""
    )

elif endpoint_host.startswith("s3-") and endpoint_host.endswith(
    ".backblazeb2.com"
):
    B2_REGION = endpoint_host[3:].replace(
        ".backblazeb2.com", ""
    )

else:
    raise RuntimeError(
        "Endpoint B2 não reconhecido. Host recebido: "
        + repr(endpoint_host)
    )

if not B2_REGION:
    raise RuntimeError("Não foi possível identificar a região do B2.")

B2_ENDPOINT = f"https://{endpoint_host}"

s3 = boto3.client(
    "s3",
    endpoint_url=B2_ENDPOINT,
    region_name=B2_REGION,
    aws_access_key_id=B2_KEY_ID,
    aws_secret_access_key=B2_APPLICATION_KEY,
    config=Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        connect_timeout=20,
        read_timeout=60,
        retries={"max_attempts": 3}
    )
)


# ==========================================
# FASTAPI
# ==========================================

app = FastAPI(
    title="CLIPSTUDIO API",
    version="2.1.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["ETag"]
)


# ==========================================
# UPLOAD MODELS
# ==========================================

class CreateUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = "video/mp4"
    file_size: int = Field(gt=0)


class PartUrlRequest(BaseModel):
    key: str
    upload_id: str
    part_number: int = Field(ge=1, le=10000)


class CompletedPart(BaseModel):
    PartNumber: int
    ETag: str


class CompleteUploadRequest(BaseModel):
    key: str
    upload_id: str
    parts: list[CompletedPart]


class CancelUploadRequest(BaseModel):
    key: str
    upload_id: str


PART_SIZE = 100 * 1024 * 1024
MAX_FILE_SIZE = 100 * 1024 * 1024 * 1024


def validate_key(key: str):
    if not key.startswith("videos/") or ".." in key:
        raise HTTPException(
            status_code=400,
            detail="Chave de arquivo inválida."
        )


# ==========================================
# CREATE MULTIPART UPLOAD
# ==========================================

@app.post("/uploads/create")
def create_upload(data: CreateUploadRequest):

    if data.file_size > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="Arquivo maior que o limite de 100 GB."
        )

    safe_name = re.sub(
        r"[^a-zA-Z0-9._-]",
        "_",
        data.filename
    )

    key = f"videos/{uuid.uuid4().hex}_{safe_name}"

    try:
        result = s3.create_multipart_upload(
            Bucket=B2_BUCKET_NAME,
            Key=key,
            ContentType=data.content_type
        )

        total_parts = (
            data.file_size + PART_SIZE - 1
        ) // PART_SIZE

        return {
            "success": True,
            "key": key,
            "upload_id": result["UploadId"],
            "part_size": PART_SIZE,
            "total_parts": total_parts,
            "message": "Upload iniciado."
        }

    except ClientError as error:
        code = error.response.get(
            "Error", {}
        ).get("Code", "B2 error")

        raise HTTPException(
            status_code=502,
            detail=f"Não foi possível iniciar o upload: {code}"
        )


# ==========================================
# GENERATE PART URL
# ==========================================

@app.post("/uploads/part-url")
def create_part_url(data: PartUrlRequest):

    validate_key(data.key)

    try:
        url = s3.generate_presigned_url(
            "upload_part",
            Params={
                "Bucket": B2_BUCKET_NAME,
                "Key": data.key,
                "UploadId": data.upload_id,
                "PartNumber": data.part_number
            },
            ExpiresIn=3600,
            HttpMethod="PUT"
        )

        return {
            "success": True,
            "url": url,
            "part_number": data.part_number
        }

    except ClientError:
        raise HTTPException(
            status_code=502,
            detail="Não foi possível gerar o link da parte."
        )


# ==========================================
# COMPLETE UPLOAD
# ==========================================

@app.post("/uploads/complete")
def complete_upload(data: CompleteUploadRequest):

    validate_key(data.key)

    if not data.parts:
        raise HTTPException(
            status_code=400,
            detail="Nenhuma parte foi enviada."
        )

    parts = [
        {
            "PartNumber": part.PartNumber,
            "ETag": part.ETag
        }
        for part in data.parts
    ]

    parts.sort(key=lambda item: item["PartNumber"])

    expected = list(range(1, len(parts) + 1))

    received = [
        part["PartNumber"] for part in parts
    ]

    if received != expected:
        raise HTTPException(
            status_code=400,
            detail="A lista de partes está incompleta ou fora de ordem."
        )

    try:
        result = s3.complete_multipart_upload(
            Bucket=B2_BUCKET_NAME,
            Key=data.key,
            UploadId=data.upload_id,
            MultipartUpload={"Parts": parts}
        )

        return {
            "success": True,
            "key": data.key,
            "etag": result.get("ETag"),
            "message": "Vídeo armazenado com sucesso."
        }

    except ClientError as error:
        code = error.response.get(
            "Error", {}
        ).get("Code", "B2 error")

        raise HTTPException(
            status_code=502,
            detail=f"Não foi possível finalizar o upload: {code}"
        )


# ==========================================
# CANCEL UPLOAD
# ==========================================

@app.post("/uploads/cancel")
def cancel_upload(data: CancelUploadRequest):

    validate_key(data.key)

    try:
        s3.abort_multipart_upload(
            Bucket=B2_BUCKET_NAME,
            Key=data.key,
            UploadId=data.upload_id
        )

        return {
            "success": True,
            "message": "Upload cancelado."
        }

    except ClientError:
        raise HTTPException(
            status_code=502,
            detail="Não foi possível cancelar o upload."
        )


# ==========================================
# CHECK UPLOAD STATUS
# ==========================================

@app.get("/uploads/status")
def upload_status(key: str):

    validate_key(key)

    try:
        result = s3.head_object(
            Bucket=B2_BUCKET_NAME,
            Key=key
        )

        return {
            "success": True,
            "key": key,
            "size": result.get("ContentLength", 0),
            "content_type": result.get("ContentType")
        }

    except ClientError:
        raise HTTPException(
            status_code=404,
            detail="Vídeo não encontrado."
        )


# ==========================================
# CLIP ANALYSIS
# ==========================================

KEYWORDS = [
    "kkkk", "haha", "risada", "engraçado",
    "incrível", "absurdo", "nossa", "caramba",
    "meu deus", "não acredito", "impossível",
    "surpresa", "melhor", "pior", "atenção",
    "cuidado", "olha isso", "wow", "omg",
    "amazing", "funny", "unbelievable"
]


class AnalyzeRequest(BaseModel):
    url: str = ""
    transcript: str | None = None
    duration: int = Field(default=30, ge=15, le=180)
    quantity: int = Field(default=3, ge=1, le=20)
    format: str = "9:16"
    subtitleStyle: str = "dynamic"
    template: str = "default"


def score_text(text: str):
    lower = text.lower()

    return sum(
        1 for word in KEYWORDS if word in lower
    )


def find_moments(snippets, duration, quantity):

    if not snippets:
        return []

    candidates = []
    step = max(5, duration // 2)

    total_time = (
        snippets[-1]["start"] +
        snippets[-1]["duration"]
    )

    start = 0

    while start < total_time:

        end = start + duration

        selected = [
            item for item in snippets
            if item["start"] < end
            and item["start"] + item["duration"] >= start
        ]

        text = " ".join(
            item["text"] for item in selected
        ).strip()

        if text:

            score = score_text(text)

            candidates.append({
                "start": round(start, 2),
                "end": round(min(end, total_time), 2),
                "duration": round(
                    min(duration, total_time - start), 2
                ),
                "title": (
                    "Melhor momento"
                    if score else "Trecho selecionado"
                ),
                "transcript": text,
                "score": score
            })

        start += step

    candidates.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    chosen = []

    for candidate in candidates:

        overlaps = any(
            candidate["start"] < item["end"]
            and candidate["end"] > item["start"]
            for item in chosen
        )

        if not overlaps:
            chosen.append(candidate)

        if len(chosen) >= quantity:
            break

    return chosen


@app.post("/analyze")
def analyze(data: AnalyzeRequest):

    if not data.transcript:
        return {
            "success": False,
            "status": "transcript_unavailable",
            "message": (
                "A análise por transcrição ainda não está "
                "disponível nesta versão. Envie um arquivo "
                "para o novo fluxo de processamento."
            )
        }

    lines = [
        line.strip()
        for line in data.transcript.splitlines()
        if line.strip()
    ]

    snippets = [
        {
            "text": line,
            "start": index * 5,
            "duration": 5
        }
        for index, line in enumerate(lines)
    ]

    clips = find_moments(
        snippets,
        data.duration,
        data.quantity
    )

    return {
        "success": True,
        "status": (
            "analysis_completed"
            if clips else "no_moments_found"
        ),
        "clips": clips,
        "note": "Os vídeos ainda não são renderizados nesta etapa."
    }


# ==========================================
# HOME
# ==========================================

@app.get("/")
def home():

    return {
        "status": "online",
        "name": "CLIPSTUDIO",
        "version": "2.1.0",
        "storage": "Backblaze B2",
        "region": B2_REGION,
        "message": "Servidor funcionando!"
    }


@app.get("/health")
def health():

    return {
        "status": "healthy",
        "storage_configured": True,
        "region": B2_REGION
    }
