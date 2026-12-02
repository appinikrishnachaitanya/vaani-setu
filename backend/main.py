from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, Request, HTTPException
from fastapi.responses import JSONResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from backend.config import ROOT, settings
from backend.seed import seed
from backend.routes.api import router
from backend.routes.assurance import router as assurance_router
from backend.routes.enterprise import router as enterprise_router
from backend.routes.receiving_data import router as receiving_data_router
from backend.security import router as auth_router, operator_authenticated
from backend.exports import router as export_router
from backend.agent.live import live_bridge


@asynccontextmanager
async def lifespan(_app: FastAPI):
    seed(include_samples=settings.enable_sample_data)
    yield


app = FastAPI(
    title="VaaniSetu · Voice to Resolution", version="1.0.0", lifespan=lifespan
)
app.include_router(router)
app.include_router(assurance_router)
app.include_router(enterprise_router)
app.include_router(receiving_data_router)
app.include_router(auth_router)
app.include_router(export_router)


@app.middleware("http")
async def operator_gate(request: Request, call_next):
    path = request.url.path
    protected = path.startswith(
        ("/api/", "/assets-evidence/", "/docs", "/openapi.json")
    ) and not path.startswith(
        ("/api/vendor-claims/", "/api/auth/", "/api/enterprise/receipts/")
    )
    if protected and not operator_authenticated(
        request.cookies.get("operator_session", "")
    ):
        return JSONResponse(
            status_code=401, content={"detail": "Operator sign-in required"}
        )
    result = await call_next(request)
    if path.startswith("/api/vendor-claims/"):
        result.headers["Cache-Control"] = "no-store"
        result.headers["Referrer-Policy"] = "no-referrer"
    return result


@app.exception_handler(ValueError)
async def validation_error(_request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.websocket("/ws/live/{sid}")
async def websocket(ws: WebSocket, sid: str) -> None:
    await live_bridge(ws, sid)


@app.get("/assets-evidence/{kind}/{name}")
def evidence(kind: str, name: str):
    if kind == "demo" and not settings.enable_sample_data:
        raise HTTPException(404, "Sample evidence is disabled")
    if kind == "uploads":
        from backend.database import SessionLocal
        from backend.models import EvidenceBlob

        with SessionLocal() as db:
            blob = db.get(EvidenceBlob, name)
            if blob:
                return Response(content=blob.content, media_type=blob.mime_type)
    directory = ROOT / ("demo_assets" if kind == "demo" else "uploads")
    path = (directory / name).resolve()
    if path.parent != directory.resolve() or not path.is_file():
        raise HTTPException(404, "Evidence not found")
    return FileResponse(path)


dist = ROOT.parent / "frontend" / "dist"
if dist.exists():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="frontend-assets")


@app.get("/{path:path}")
def frontend(path: str) -> FileResponse:
    if path.split("/")[0] in {"api", "ws", "assets-evidence"}:
        raise HTTPException(404, "Route not found")
    file = (dist / path).resolve()
    if dist.resolve() not in file.parents or not file.is_file():
        file = dist / "index.html"
    if not file.exists():
        raise HTTPException(
            404, "Frontend not built; run the Vite dev server on port 5173"
        )
    return FileResponse(file)
