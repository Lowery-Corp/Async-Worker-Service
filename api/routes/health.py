from fastapi import APIRouter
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
        return {"status": "not_ready"}
    return {"status": "ok"}
