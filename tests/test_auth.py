from api.auth import authenticate_token

class Response:
    status_code = 200
    def json(self): return {"id": "u-1", "username": "worker-caller", "is_admin": False}

def test_auth_validates_session_token_with_vaults(monkeypatch):
    seen = {}
    def fake_post(url, headers, timeout):
        seen.update(url=url, headers=headers, timeout=timeout)
        return Response()
    monkeypatch.setattr("api.auth.httpx.post", fake_post)
    actor = authenticate_token("secret-token")
    assert actor.user_id == "u-1"
    assert seen["headers"] == {"token": "secret-token"}
