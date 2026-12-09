
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="CLIPSTUDIO API",
    description="Servidor de análise e geração automática de cortes.",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def home():
    return {
        "status": "online",
        "name": "CLIPSTUDIO",
        "message": "Servidor funcionando!"
    }


@app.get("/health")
def health():
    return {
        "status": "ok"
    }


@app.post("/analyze")
def analyze(data: dict):
    video_url = data.get("url")

    if not video_url:
        return {
            "success": False,
            "message": "Nenhum link de vídeo foi enviado."
        }

    return {
        "success": False,
        "status": "not_configured",
        "message": (
            "Servidor conectado. "
            "O processamento real de vídeos ainda precisa ser configurado."
        ),
        "video_url": video_url
    }
