from pathlib import Path

def test_compose_defines_private_api_and_runtime_services():
    text = Path("docker-compose.yaml").read_text()
    assert "api:" in text
    assert "postgres:" in text
    assert "offload-task-broker:" in text
    assert "API_BIND_ADDRESS" in text
    assert "alembic upgrade head" in text
