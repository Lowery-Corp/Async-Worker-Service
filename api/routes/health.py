from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from db.session import get_session
router = APIRouter()
@router.get("/health/live")
def live(): return {"status": "ok"}
@router.get("/health/ready")
def ready():
    try:
        with get_session() as session: session.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return {"status": "ok"}
