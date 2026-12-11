import asyncio
import atexit
import json
import os
import tempfile
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException


_initial_db_path = Path(tempfile.gettempdir()) / f"pluto-json-import-{uuid.uuid4().hex}.json"
os.environ["PLUTO_JSON_DB_PATH"] = str(_initial_db_path)
try:
    from backend import server_json as server
except ImportError:
    import server_json as server
finally:
    os.environ.pop("PLUTO_JSON_DB_PATH", None)


def _remove_initial_db():
    if _initial_db_path.exists():
        _initial_db_path.unlink()


atexit.register(_remove_initial_db)


@pytest.fixture
def database(tmp_path, monkeypatch):
    database_path = tmp_path / "dummy.json"
    monkeypatch.setattr(server, "DUMMY_DB_PATH", database_path)
    database_path.write_text(
        json.dumps({
            "posts": [],
            "music_posts": [],
            "post_reactions": [],
            "music_reactions": [],
            "reports": [],
            "bot_posted": [],
        }),
        encoding="utf-8",
    )
    return database_path


def _run(coroutine):
    return asyncio.run(coroutine)


def _post(post_id, expires_at, **overrides):
    return {
        "id": post_id,
        "content": f"Post {post_id}",
        "topic": "music",
        "device_id": "owner",
        "created_at": "2026-01-01T00:00:00+00:00",
        "expires_at": expires_at,
        "hugs": 0,
        "fugs": 0,
        "report_count": 0,
        "hidden": False,
        **overrides,
    }


def _write_collection(database_path, name, items):
    data = json.loads(database_path.read_text(encoding="utf-8"))
    data[name] = items
    database_path.write_text(json.dumps(data), encoding="utf-8")


def test_json_api_registers_previously_missing_routes():
    paths = server.app.openapi()["paths"]

    assert "post" in paths["/api/posts/{post_id}/translate"]
    assert "post" in paths["/api/reports"]
    assert "get" in paths["/api/mod/reported"]
    assert "post" in paths["/api/mod/{target_type}/{target_id}/safe"]


def test_expired_posts_are_removed_from_list_and_permalink(database):
    _write_collection(database, "posts", [
        _post("expired", "2000-01-01T00:00:00+00:00"),
        _post("active", "2099-01-01T00:00:00+00:00"),
    ])

    assert [post["id"] for post in _run(
        server.list_posts(topic=None, limit=50, skip=0)
    )] == ["active"]
    with pytest.raises(HTTPException) as error:
        _run(server.get_post("expired"))
    assert error.value.status_code == 404


def test_music_lists_filter_expired_and_sort_with_pagination(database):
    _write_collection(database, "music_posts", [
        _post("expired", "2000-01-01T00:00:00+00:00", link_url="https://youtu.be/expired"),
        _post(
            "low",
            "2099-01-01T00:00:00+00:00",
            link_url="https://youtu.be/low",
            hugs=1,
            created_at="2024-01-01T00:00:00+00:00",
        ),
        _post(
            "high-new",
            "2099-01-01T00:00:00+00:00",
            link_url="https://youtu.be/high",
            hugs=5,
        ),
        _post(
            "high-old",
            "2099-01-01T00:00:00+00:00",
            link_url="https://youtu.be/older",
            hugs=5,
            created_at="2025-01-01T00:00:00+00:00",
        ),
    ])

    listing = _run(server.list_music(limit=1, skip=1))
    featured = _run(server.featured_music(limit=2))

    assert [track["id"] for track in listing] == ["high-old"]
    assert [track["id"] for track in featured] == ["high-new", "high-old"]


def test_music_upload_validates_provider_and_caption(database):
    uploaded = _run(server.upload_music(server.MusicCreate(
        link_url="https://youtu.be/dQw4w9WgXcQ",
        caption="A quiet melody",
        device_id="owner",
    )))

    assert uploaded.provider == "youtube"
    assert uploaded.caption == "A quiet melody"
    assert [track["id"] for track in _run(server.list_music())] == [uploaded.id]

    with pytest.raises(HTTPException) as error:
        _run(server.upload_music(server.MusicCreate(
            link_url="https://not-youtube.com/video",
            provider="youtube",
            device_id="owner",
        )))
    assert error.value.status_code == 400


def test_reports_and_moderation_deduplicate_hide_restore_and_delete(database):
    created = _run(server.create_post(server.PostCreate(
        content="A reportable post",
        topic="memes",
        device_id="owner",
    )))
    post_id = created.id
    payload = server.ReportCreate(
        target_type="post",
        target_id=post_id,
        device_id="reporter-1",
    )

    assert _run(server.create_report(payload)) == {"ok": True}
    assert _run(server.create_report(payload)) == {"ok": True, "already": True}
    for index in (2, 3):
        _run(server.create_report(server.ReportCreate(
            target_type="post",
            target_id=post_id,
            device_id=f"reporter-{index}",
        )))

    assert not any(
        post["id"] == post_id
        for post in _run(server.list_posts(topic=None, limit=50, skip=0))
    )
    with pytest.raises(HTTPException) as error:
        server.check_mod(None)
    assert error.value.status_code == 401
    reported = _run(server.mod_reported(server.MOD_KEY))
    assert any(post["id"] == post_id for post in reported["posts"])

    assert _run(server.mod_safe("post", post_id, server.MOD_KEY)) == {"ok": True}
    assert any(
        post["id"] == post_id
        for post in _run(server.list_posts(topic=None, limit=50, skip=0))
    )

    deleted = _run(server.mod_delete("post", post_id, server.MOD_KEY))
    assert deleted == {"ok": True, "deleted": 1}


def test_translation_route_returns_cached_or_english_text(database):
    _write_collection(database, "posts", [
        _post(
            "cached",
            "2099-01-01T00:00:00+00:00",
            content="Hallo",
            lang="de",
            translation_en="Hello",
        ),
        _post(
            "english",
            "2099-01-01T00:00:00+00:00",
            content="Already English",
            lang="en",
        ),
    ])

    cached = _run(server.translate_post("cached"))
    english = _run(server.translate_post("english"))

    assert cached == {"translation": "Hello", "lang": "de", "cached": True}
    assert english["translation"] == "Already English"


def test_post_links_are_rejected_by_json_backend(database):
    with pytest.raises(HTTPException) as error:
        _run(server.create_post(server.PostCreate(
            content="Visit https://example.com",
            topic="rant",
            device_id="owner",
        )))
    assert error.value.status_code == 400
    assert "links aren't allowed" in error.value.detail
