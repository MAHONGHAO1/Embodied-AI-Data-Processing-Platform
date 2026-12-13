"""Tests for v2.0.0 Flagship: Pluggable VLM Assistant (montage, mocked OpenAI-compat, offline fallback, search & SSRF)."""

from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from robodata.studio import settings as studio_settings, vlm_engine
from robodata.web import create_app


def _make_dummy_jpeg(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, format="JPEG")
    return buf.getvalue()


def test_vlm_settings_ssrf_masking_and_montage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """VLM settings allow https cloud + explicit localhost http, reject SSRF/private IPs, and mask API keys."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("VLM_API_KEY", raising=False)

    # Local Ollama loopback http is allowed
    cfg = studio_settings.update_settings({
        "vlm_enabled": True,
        "vlm_base_url": "http://127.0.0.1:11434/v1/",
        "vlm_model": "qwen2.5vl",
        "vlm_api_key": "sk-super-secret-vlm-key-9999",
    })
    assert cfg["vlm_base_url"] == "http://127.0.0.1:11434/v1"
    pub = studio_settings.public_settings(cfg)
    assert "vlm_api_key" not in pub
    assert pub["vlm_api_key_set"] is True
    assert pub["vlm_api_key_masked"] == "sk-s••••9999"
    assert "super-secret" not in pub["vlm_api_key_masked"]

    # Private LAN Ollama / vLLM workstation over http:// is allowed for VLM, but blocked for HF mirror
    lan_cfg = studio_settings.update_settings({"vlm_base_url": "http://192.168.1.50:11434/v1/"})
    assert lan_cfg["vlm_base_url"] == "http://192.168.1.50:11434/v1"
    with pytest.raises(ValueError):
        studio_settings.update_settings({"hf_endpoint": "https://10.0.0.5"})

    # Reject cleartext public http, cloud metadata IPs (AWS/Alibaba), hex/decimal/shorthand/IPv6-mapped IPs, userinfo, shell chars
    for bad in (
        "http://api.openai.com/v1",
        "http://169.254.169.254/latest/meta-data",
        "https://169.254.169.254/latest/meta-data",
        "https://100.100.100.200/latest/meta-data",
        "https://0xa9fea9fe/v1",
        "https://2852039166/v1",
        "https://127.1/v1",
        "https://[::ffff:169.254.169.254]/v1",
        "https://user:pass@api.openai.com/v1",
        "https://api.openai.com/v1?x=1",
        "https://api.openai.com/v1;whoami",
    ):
        with pytest.raises(ValueError):
            studio_settings.update_settings({"vlm_base_url": bad})

    # Reject control characters in API keys (header injection)
    with pytest.raises(ValueError):
        studio_settings.update_settings({"vlm_api_key": "sk-abc\r\nX-Evil: 1"})

    # Reject corrupt-only JPEGs cleanly with ValueError instead of crashing
    with pytest.raises(ValueError):
        vlm_engine.build_episode_montage_jpeg([b"not-a-jpeg"], [0])

    # Robust JSON extraction strips <think> blocks and handles uppercase ```JSON fences
    parsed = vlm_engine._extract_json_object('<think>consider {fake}</think>\n```JSON\n{"verdict": "success"}\n```')
    assert parsed["verdict"] == "success"

    # Clear VLM key works cleanly
    cleared = studio_settings.update_settings({"clear_vlm_api_key": True})
    assert studio_settings.public_settings(cleared)["vlm_api_key_set"] is False

    # 2x2 montage composes 4 keyframes into 640x480 JPEG
    montage = vlm_engine.build_episode_montage_jpeg(
        [_make_dummy_jpeg((255, 0, 0)), _make_dummy_jpeg((0, 255, 0)), _make_dummy_jpeg((0, 0, 255)), _make_dummy_jpeg((255, 255, 0))],
        [0, 30, 60, 90],
    )
    with Image.open(io.BytesIO(montage)) as im:
        assert im.size == (640, 480)
        assert im.mode == "RGB"


def test_v200_vlm_endpoints_offline_fallback_and_mocked_online(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """End-to-end API test: offline heuristic triage/auto-segment, natural-language search, and mocked online VLM."""
    monkeypatch.setenv("ROBODATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ROBODATA_DISABLE_HW_ENCODER", "1")
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")

    app = create_app()
    client = TestClient(app)
    r_open = client.post("/api/studio/open", json={"kind": "demo"})
    assert r_open.status_code == 200
    snap = r_open.json()
    sid = snap["session_id"]
    first_ep = snap["episodes"][0]["episode_index"]

    # 1. Offline heuristic fallback (VLM disabled by default)
    r_tri_off = client.post(f"/api/studio/sessions/{sid}/vlm/triage", json={"episode_index": first_ep})
    assert r_tri_off.status_code == 200
    tri_off = r_tri_off.json()
    assert tri_off["mode"] == "offline_heuristic"
    assert tri_off["verdict"] in {"success", "failure", "uncertain"}

    r_seg_off = client.post(f"/api/studio/sessions/{sid}/vlm/auto-segment", json={"episode_index": first_ep})
    assert r_seg_off.status_code == 200
    seg_off = r_seg_off.json()
    assert seg_off["mode"] == "offline_heuristic"
    assert len(seg_off["segments"]) >= 2

    # 2. Natural-language bilingual semantic search
    r_search = client.post(f"/api/studio/sessions/{sid}/vlm/search", json={"query": "lego"})
    assert r_search.status_code == 200
    assert r_search.json()["total_matches"] >= 1
    assert r_search.json()["results"][0]["episode_index"] >= 0

    r_search_zh = client.post(f"/api/studio/sessions/{sid}/vlm/search", json={"query": "高分优质"})
    assert r_search_zh.status_code == 200

    # 3. Online OpenAI-compatible VLM (mocked requests.post)
    studio_settings.update_settings({
        "vlm_enabled": True,
        "vlm_base_url": "http://127.0.0.1:11434/v1",
        "vlm_model": "qwen2.5vl",
        "vlm_api_key": "sk-mock-secret-value-1234",
    })

    def _fake_post(url: str, *, headers=None, json=None, timeout=None, allow_redirects=True, stream=False):
        assert url == "http://127.0.0.1:11434/v1/chat/completions"
        assert allow_redirects is False
        msg_content = json["messages"][-1]["content"]
        if isinstance(msg_content, str) and "Reply with OK" in msg_content:
            reply_text = "OK"
        elif isinstance(msg_content, list) and "total frame range" in msg_content[0]["text"]:
            reply_text = '```JSON\n{"segments": [{"start": 0, "end": 40, "task": "reach brick"}, {"start": 41, "end": 120, "task": "drop into box"}]}\n```'
        else:
            reply_text = '{"verdict": "success", "confidence": 0.94, "reason_zh": "机械臂成功将积木放入透明盒", "reason_en": "Robot placed brick into box"}'
        raw_body = __import__("json").dumps({"choices": [{"message": {"content": reply_text}}]}).encode("utf-8")

        class _FakeResp:
            status_code = 200
            headers = {"Content-Length": str(len(raw_body))}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def raise_for_status(self): return None
            def iter_content(self, chunk_size=16384): yield raw_body
        return _FakeResp()

    monkeypatch.setattr(vlm_engine.requests, "post", _fake_post)

    r_test = client.post("/api/studio/vlm/test")
    assert r_test.status_code == 200
    assert r_test.json()["ok"] is True
    assert r_test.json()["model"] == "qwen2.5vl"

    r_tri_on = client.post(f"/api/studio/sessions/{sid}/vlm/triage", json={"episode_index": first_ep})
    assert r_tri_on.status_code == 200
    assert r_tri_on.json()["mode"] == "vlm"
    assert r_tri_on.json()["verdict"] == "success"
    assert r_tri_on.json()["confidence"] == 0.94

    r_seg_on = client.post(f"/api/studio/sessions/{sid}/vlm/auto-segment", json={"episode_index": first_ep})
    assert r_seg_on.status_code == 200
    assert r_seg_on.json()["mode"] == "vlm"
    assert len(r_seg_on.json()["segments"]) == 2
    assert r_seg_on.json()["segments"][0]["task"] == "reach brick"

    # Security: remote host blocks /vlm/test, online /vlm/triage, /vlm/auto-segment, and sensitive PATCH /settings
    monkeypatch.setenv("ROBODATA_WEB_HOST", "0.0.0.0")
    monkeypatch.delenv("ROBODATA_ALLOW_REMOTE_BROWSE", raising=False)
    assert client.post("/api/studio/vlm/test").status_code == 403
    assert client.post(f"/api/studio/sessions/{sid}/vlm/triage", json={"episode_index": first_ep}).status_code == 403
    assert client.post(f"/api/studio/sessions/{sid}/vlm/auto-segment", json={"episode_index": first_ep}).status_code == 403
    assert client.patch("/api/studio/settings", json={"vlm_enabled": False}).status_code == 403
    assert json.loads((tmp_path / "home" / "studio_settings.json").read_text(encoding="utf-8"))["vlm_model"] == "qwen2.5vl"

    # English "high score" quick-search chip works
    monkeypatch.setenv("ROBODATA_WEB_HOST", "127.0.0.1")
    r_hs = client.post(f"/api/studio/sessions/{sid}/vlm/search", json={"query": "high score"})
    assert r_hs.status_code == 200
