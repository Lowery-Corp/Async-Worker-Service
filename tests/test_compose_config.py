from pathlib import Path

def test_compose_defines_private_api_and_runtime_services():
    text = Path("docker-compose.yaml").read_text()
    assert "api:" in text
    assert "postgres:" in text
    assert "offload-task-broker:" in text
    assert "API_BIND_ADDRESS" in text
    assert "alembic upgrade head" in text
    assert text.count("migrate: { condition: service_completed_successfully }") == 3


def test_deployment_uses_image_for_migration():
    text = Path("docker-compose.deploy.yml").read_text()
    assert "migrate:" in text
    assert "volumes: !reset []" in text


def test_docker_build_context_excludes_credentials():
    patterns = Path(".dockerignore").read_text().splitlines()
    assert ".env" in patterns
    assert ".git" in patterns
