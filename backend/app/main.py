import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .ui_error import UiError
from .routes import (
    app_config,
    bookmarks,
    books,
    character_cast,
    generate,
    labels,
    library_folders,
    segments,
    tts_rules,
    voices,
    packages,
    listening_state,
)
from .services.tts_runtime_service import (
    PARALLEL_WORKER_MANAGER,
    reconcile_interrupted_tts_jobs,
)
from .utils.files import ArtifactReadError
from .services.tts_finalize_service import recover_all_tts_publish_transactions


class QuietViewerAccessFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            path = str(record.args[2])
        except (TypeError, IndexError):
            return True

        if path == "/health":
            return False
        if path.startswith("/books/") and "/viewer/file/" in path:
            return False
        return True


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Restore canonical WAV/timeline pairs before any request can observe them.
    recover_all_tts_publish_transactions()
    # Crash recovery of abandoned TTS jobs runs off the startup path so the API is ready at once.
    # Generated-project cleanup belongs to the publish transaction, and sample retention to new runs.
    threading.Thread(target=reconcile_interrupted_tts_jobs, name="startup-runtime-cleanup", daemon=True).start()
    yield
    PARALLEL_WORKER_MANAGER.shutdown()


app = FastAPI(title="Readio Studio Backend", lifespan=lifespan)

logging.getLogger("uvicorn.access").addFilter(QuietViewerAccessFilter())

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
        "http://localhost:5173",
        "http://localhost:5174",
        "http://127.0.0.1:4173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(UiError)
async def ui_error_handler(_request: Request, exc: UiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, "ui": exc.ui})


@app.exception_handler(ArtifactReadError)
async def artifact_read_error_handler(_request: Request, exc: ArtifactReadError) -> JSONResponse:
    return JSONResponse(
        status_code=409,
        content={
            "detail": {
                "code": "project_artifact_unreadable",
                "ui": {"code": "library.restore", "params": [str(exc)]},
                "message": str(exc),
                "action": "손상된 파일을 복원하거나 명시적으로 재생성한 뒤 다시 시도하세요.",
            }
        },
    )

app.include_router(books.router)
app.include_router(library_folders.router)
app.include_router(packages.router)
app.include_router(listening_state.router)
app.include_router(app_config.router)
app.include_router(bookmarks.router)
app.include_router(character_cast.router)
app.include_router(voices.router)
app.include_router(segments.router)
app.include_router(labels.router)
app.include_router(generate.router)
app.include_router(tts_rules.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
