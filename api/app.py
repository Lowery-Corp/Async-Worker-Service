from fastapi import FastAPI
from api.routes.tasks import router as task_router
from api.routes.health import router as health_router
from tasks.registered.document_processing import definition as document_definition
from tasks.registered.message_sending import definition as message_definition
from tasks.registry import register_task

def create_app() -> FastAPI:
    app = FastAPI(title="Async Worker Service", version="1.0.0")
    try: register_task(document_definition)
    except ValueError: pass
    try: register_task(message_definition)
    except ValueError: pass
    app.include_router(health_router)
    app.include_router(task_router)
    return app

app = create_app()
