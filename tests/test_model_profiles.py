import asyncio

import httpx
import pytest

from codeagent.config import Settings
from codeagent.model_profiles import profile_for, probe_profile
from codeagent.llm import ChatClient


def test_role_profiles_override_endpoint_model_and_generation_settings(tmp_path):
    settings = Settings(
        workspace=tmp_path,
        base_url="http://127.0.0.1:8080/v1",
        model="shared-model",
        developer_base_url="http://127.0.0.1:8081/v1",
        developer_model="coder-model",
        developer_api_key="developer-secret",
        developer_temperature=0.0,
        developer_max_tokens=8192,
        endpoint_max_parallel_requests=2,
    )
    profile = profile_for(settings, "developer")
    assert profile.base_url == "http://127.0.0.1:8081/v1"
    assert profile.model == "coder-model"
    assert profile.api_key == "developer-secret"
    assert profile.temperature == 0.0
    assert profile.max_tokens == 8192
    assert profile.max_parallel_requests == 2
    assert "developer-secret" not in str(profile.public_dict())


def test_role_profiles_fall_back_to_global_settings(tmp_path):
    settings = Settings(workspace=tmp_path, base_url="http://localhost:9000/v1", model="global")
    profile = profile_for(settings, "reviewer")
    assert profile.base_url == "http://localhost:9000/v1"
    assert profile.model == "global"


def test_profile_rejects_invalid_endpoint(tmp_path):
    settings = Settings(workspace=tmp_path, architect_base_url="file:///tmp")
    with pytest.raises(ValueError):
        profile_for(settings, "architect")


def test_profile_probe_reports_model_visibility_without_secrets(tmp_path, monkeypatch):
    settings = Settings(workspace=tmp_path, model="visible-model", api_key="secret")
    profile = profile_for(settings, "architect")

    class FakeResponse:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"data": [{"id": "visible-model"}]}

    class FakeClient:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def get(self, url):
            assert url.endswith("/models")
            return FakeResponse()

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    result = asyncio.run(probe_profile(profile))
    assert result["ok"] is True
    assert result["model_visible"] is True
    assert "secret" not in str(result)


def test_chat_client_sends_llama_cpp_openai_compatible_payload(monkeypatch):
    captured = {}
    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": "ok"}}]}
    class FakeClient:
        def __init__(self, *args, **kwargs): pass
        async def post(self, url, json):
            captured["url"] = url
            captured["payload"] = json
            return FakeResponse()
        async def aclose(self): pass

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    async def run():
        client = ChatClient("http://localhost:8080/v1", "local", "coder",
            temperature=0.0, max_tokens=777, top_p=0.8)
        try:
            result = await client.complete([{"role": "user", "content": "hello"}], [])
            assert result["content"] == "ok"
        finally:
            await client.close()
    asyncio.run(run())
    assert captured["url"] == "http://localhost:8080/v1/chat/completions"
    assert captured["payload"]["temperature"] == 0.0
    assert captured["payload"]["max_tokens"] == 777
    assert captured["payload"]["top_p"] == 0.8
