import os
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from routers import video, health
from middleware.rate_limit import limiter

load_dotenv()

# ── App ──────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Fyloxen Download API",
    description="Industry-standard video downloader backend",
    version="1.0.0",
    docs_url="/docs",        # Swagger UI at /docs
    redoc_url="/redoc",
)

# ── Rate limiter (slowapi) ────────────────────────────────────────────────────
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ── CORS — only allow your Vercel domain + localhost in dev ───────────────────
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-API-Secret"],
)

# ── API Secret middleware — reject requests without the shared secret ─────────
API_SECRET = os.getenv("API_SECRET", "")

@app.middleware("http")
async def verify_api_secret(request, call_next):
    # Allow health check without secret
    if request.url.path == "/health":
        return await call_next(request)
    # In production, require the secret header
    if API_SECRET and request.headers.get("X-API-Secret") != API_SECRET:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    return await call_next(request)

# ── Routers ───────────────────────────────────────────────────────────────────
app.include_router(health.router)
app.include_router(video.router, prefix="/api")
