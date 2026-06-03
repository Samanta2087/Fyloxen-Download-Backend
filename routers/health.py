from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter()

@router.get("/health")
async def health_check():
    from services.cache import redis_client
    redis_ok = False
    try:
        if redis_client:
            redis_client.ping()
            redis_ok = True
    except Exception:
        pass

    return JSONResponse({
        "status": "ok",
        "version": "1.0.0",
        "redis": "connected" if redis_ok else "unavailable",
    })
