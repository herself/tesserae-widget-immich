"""picture_immich albums_tags mode: several albums and tags, matched Any or Every."""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LIB = {"id": "home", "name": "Immich", "url": "http://immich", "api_key_secret": "k"}


def _load_server():
    pytest.importorskip("flask")
    pytest.importorskip("PIL")
    try:
        import app.plugin_http  # noqa: F401
    except Exception:
        pytest.skip("host app.plugin_http not importable; skipping server probe")
    sys.path.insert(0, str(ROOT))
    try:
        import server  # type: ignore[import-not-found]
    finally:
        if str(ROOT) in sys.path:
            sys.path.remove(str(ROOT))
    return server


@pytest.fixture
def server(monkeypatch, tmp_path):
    mod = _load_server()
    monkeypatch.setattr(mod, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(mod, "_by_id", lambda d, i: LIB if i == "home" else None)
    monkeypatch.setattr(mod, "_unwrap_token", lambda stored: "key")
    monkeypatch.setattr(mod, "_source_counts", {})
    return mod


def _opts(**extra):
    return {"library_id": "home", "mode": "albums_tags", **extra}


def test_old_one_source_cells_keep_their_one_source(server) -> None:
    # A tag left over from switching modes doesn't join an old album cell.
    assert server._selection(
        {"mode": "random_album", "album_id": "a", "tag_id": "t"}
    ) == (
        ["a"],
        [],
        "any",
    )
    assert server._selection(
        {"mode": "random_tag", "album_id": "a", "tag_id": "t"}
    ) == (
        [],
        ["t"],
        "any",
    )
    assert server._selection(
        {
            "mode": "albums_tags",
            "album_id": ["a", "a", " "],
            "tag_id": ["t"],
            "match": "all",
        }
    ) == (["a"], ["t"], "all")


def test_nothing_chosen_asks_for_an_album_or_tag(server) -> None:
    out = server.fetch(_opts(album_id=[], tag_id=[]), {}, ctx={})
    assert out == {"error": "Pick an album or a tag in the cell editor."}


def test_any_picks_a_source_weighted_by_its_photo_count(server, monkeypatch) -> None:
    counts = {("album", "a"): 0, ("tag", "t1"): 7, ("tag", "t2"): 3}
    monkeypatch.setattr(
        server, "_source_count", lambda lib, kind, sid: counts[(kind, sid)]
    )
    weights_seen = []

    def fake_choices(population, weights):
        weights_seen.append(list(weights))
        return [0]

    monkeypatch.setattr(server.random, "choices", fake_choices)
    picked = []
    monkeypatch.setattr(server, "_pick_asset_album", lambda lib, a, *_: picked.append(a))
    monkeypatch.setattr(
        server, "_pick_asset_tag", lambda lib, t, *_: picked.append(t) or {"asset_id": t}
    )
    out = server.fetch(_opts(album_id=["a"], tag_id=["t1", "t2"]), {}, ctx={})
    assert out["asset_id"] == "t1"
    # The empty album is never tried; the tags are weighted 7:3.
    assert weights_seen == [[7, 3]]
    assert picked == ["t1"]


def test_any_tries_another_source_when_one_comes_back_empty(
    server, monkeypatch
) -> None:
    monkeypatch.setattr(server, "_source_count", lambda lib, kind, sid: 5)
    monkeypatch.setattr(server.random, "choices", lambda population, weights: [0])
    monkeypatch.setattr(server, "_pick_asset_album", lambda lib, a, *_: None)
    monkeypatch.setattr(
        server, "_pick_asset_tag", lambda lib, t, *_: {"asset_id": f"from-{t}"}
    )
    out = server.fetch(_opts(album_id=["a"], tag_id=["t"]), {}, ctx={})
    assert out["asset_id"] == "from-t"


def _album(server, monkeypatch, buckets):
    def get(url, **kwargs):
        if "/timeline/buckets?" in url:
            return [{"timeBucket": b, "count": len(ids)} for b, ids in buckets.items()]
        if "/timeline/bucket?" in url:
            ids = buckets[url.split("timeBucket=")[1]]
            return {"id": ids, "isImage": [i != "video" for i in ids],
                    "isTrashed": [i == "trash" for i in ids]}
        assert "/assets/" in url
        return {"id": url.rsplit("/", 1)[1], "originalMimeType": "image/jpeg"}

    monkeypatch.setattr(server, "fetch_json", get)


@pytest.mark.parametrize("mode", ["albums_tags", "random_album"])
def test_album_cycles_across_all_buckets_without_repeating(server, monkeypatch, mode):
    _album(server, monkeypatch, {"one": ["a", "video", "b"], "two": ["b", "trash", "c"]})
    options = _opts(mode=mode, album_id="al", match="all")
    # Prefer the last photo of the preceding round whenever it is offered.
    picks = iter([min, min, min, max, max, max, min, min, min])
    monkeypatch.setattr(server.random, "choice", lambda candidates: next(picks)(candidates))
    draws = [server.fetch(options, {}, ctx={})["asset_id"] for _ in range(9)]
    for start in range(0, 9, 3):
        assert set(draws[start:start + 3]) == {"a", "b", "c"}
    assert draws[2] != draws[3] and draws[5] != draws[6]


def test_album_progress_survives_refresh_and_ignores_previews_and_pins(server, monkeypatch):
    buckets = {"one": ["a", "b"]}
    _album(server, monkeypatch, buckets)
    monkeypatch.setattr(server.random, "choice", min)
    options = _opts(album_id=["al"])

    def draw(place="one", **ctx):
        return server.fetch(options, {}, ctx={"placement_id": place, **ctx})["asset_id"]

    assert draw(preview=True) == "a"
    assert draw() == "a"
    assert draw("two") == "a"
    assert draw(settled=False) == "b"
    assert server.fetch({**options, "pinned_asset": "b"}, {}, ctx={"placement_id": "one"})["asset_id"] == "b"
    monkeypatch.setattr(server, "LINEUP_TTL_S", -1)
    buckets["one"] = ["c", "a", "b"]
    assert draw() == "b"
    assert draw() == "c"
    buckets["one"] = ["a"]
    assert draw() == draw() == "a"


def test_incomplete_album_is_not_a_rotation(server, monkeypatch):
    _album(server, monkeypatch, {"one": ["a"], "two": ["b"]})
    get = server.fetch_json

    def interrupted(url, **kwargs):
        if "timeBucket=two" in url:
            raise OSError("timeout")
        return get(url, **kwargs)

    opts = _opts(album_id=["al"])
    monkeypatch.setattr(server, "fetch_json", interrupted)
    assert "Still loading" in server.fetch(opts, {}, ctx={})["error"]
    monkeypatch.setattr(server, "fetch_json", get)
    monkeypatch.setattr(server, "LINEUP_PARTIAL_TTL_S", -1)
    assert {server.fetch(opts, {}, ctx={})["asset_id"] for _ in range(2)} == {"a", "b"}


def test_failed_detail_does_not_consume_the_last_photo(server, monkeypatch):
    _album(server, monkeypatch, {"one": ["a", "b"]})
    opts = _opts(album_id=["al"])
    first = server.fetch(opts, {}, ctx={})["asset_id"]
    with monkeypatch.context() as patch:
        patch.setattr(server, "_detail_asset", lambda *args: None)
        assert "error" in server.fetch(opts, {}, ctx={})
    assert server.fetch(opts, {}, ctx={})["asset_id"] != first


def test_legacy_album_rotates_instead_of_repeating_a_random_sample(server, monkeypatch):
    assets = [{"id": "a"}, {"id": "b"}, {"id": "clip", "type": "VIDEO"}]

    def get(url, **kwargs):
        if "/timeline/" in url:
            raise OSError("no timeline")
        if "/albums/" in url:
            return {"assets": assets}
        return {"id": url.rsplit("/", 1)[1]}

    monkeypatch.setattr(server, "fetch_json", get)
    opts = _opts(mode="random_album", album_id="al")
    assert {server.fetch(opts, {}, ctx={})["asset_id"] for _ in range(2)} == {"a", "b"}
    assets.append({"id": "c"})
    monkeypatch.setattr(server, "LINEUP_TTL_S", -1)
    assert server.fetch(opts, {}, ctx={})["asset_id"] == "c"


def test_album_at_1000_includes_the_last_photo(server, monkeypatch):
    photos = [f"p{i}" for i in range(1000)]
    _album(server, monkeypatch, {"one": photos[:999], "two": photos[999:]})
    opts = _opts(album_id="al")
    draws = [server.fetch(opts, {}, ctx={})["asset_id"] for _ in photos]
    assert set(draws) == set(photos)
    assert server.fetch(opts, {}, ctx={})["asset_id"] != draws[-1]


def test_every_asks_immich_for_all_albums_and_tags_at_once(server, monkeypatch) -> None:
    seen = {}

    def fake_post(url, headers, body, timeout):
        seen["url"], seen["body"] = url, body
        return [{"id": "x1", "originalMimeType": "image/jpeg"}]

    monkeypatch.setattr(server, "_post_json", fake_post)
    out = server.fetch(
        _opts(album_id=["a"], tag_id=["t1", "t2"], match="all"), {}, ctx={}
    )
    assert out["asset_id"] == "x1"
    assert seen["url"] == "http://immich/api/search/random"
    assert seen["body"]["albumIds"] == ["a"]
    assert seen["body"]["tagIds"] == ["t1", "t2"]


def test_every_with_no_overlap_says_so(server, monkeypatch) -> None:
    monkeypatch.setattr(server, "_post_json", lambda *a: [])
    out = server.fetch(_opts(album_id=["a"], tag_id=["t"], match="all"), {}, ctx={})
    assert "every chosen album" in out["error"]
    assert "Set Match to Any" in out["error"]
    assert "owned by the API key's user" in out["error"]


def test_every_tells_a_failed_search_from_an_empty_one(server, monkeypatch) -> None:
    def down(*a, **k):
        raise OSError("connection refused")

    monkeypatch.setattr(server, "_post_json", down)
    monkeypatch.setattr(server, "fetch_json", down)
    out = server.fetch(_opts(album_id=["a"], tag_id=["t"], match="all"), {}, ctx={})
    assert "did not answer" in out["error"]
    assert "Check the library connection" in out["error"]
    assert "Set Match" not in out["error"]
    # An answer that is not a list of assets is a failure too, not an empty overlap.
    monkeypatch.setattr(server, "_post_json", lambda *a: {"message": "Bad Request"})
    out = server.fetch(_opts(album_id=["a", "b"], match="all"), {}, ctx={})
    assert "did not answer" in out["error"]


def test_narrowed_searches_ask_for_images_only(server, monkeypatch) -> None:
    bodies = []

    def fake_post(url, headers, body, timeout):
        bodies.append(body)
        return [{"id": "x1", "originalMimeType": "image/jpeg"}]

    monkeypatch.setattr(server, "_post_json", fake_post)
    server.fetch(_opts(album_id=["a"], tag_id=["t"], match="all"), {}, ctx={})
    server._fetch_random_assets("http://immich", "key", tag_id="t")
    server._fetch_random_assets("http://immich", "key")
    assert [b.get("type") for b in bodies] == ["IMAGE", "IMAGE", None]


def _forbidden():
    return urllib.error.HTTPError(
        "http://immich", 403, "Forbidden", {}, io.BytesIO(b"{}")
    )


def test_tag_count_falls_back_to_one_page_and_is_cached(server, monkeypatch) -> None:
    calls = []

    def fake_post(url, headers, body, timeout):
        calls.append(url)
        if url.endswith("/statistics"):
            raise _forbidden()
        sizes.append(body.get("size"))
        return {"assets": {"items": [{"id": "1"}, {"id": "2"}], "total": 2}}

    sizes = []
    monkeypatch.setattr(server, "_post_json", fake_post)
    assert server._source_count(LIB, "tag", "t") == 2
    assert server._source_count(LIB, "tag", "t") == 2
    assert calls == [
        "http://immich/api/search/statistics",
        "http://immich/api/search/metadata",
    ]
    # One page, far short of a thousand full records.
    assert sizes == [server.TAG_COUNT_PAGE] and server.TAG_COUNT_PAGE <= 250


def test_album_counts_come_from_one_album_list_call(server, monkeypatch) -> None:
    urls = []

    def fake_get(url, **k):
        urls.append(url)
        return [
            {"id": "a", "assetCount": 40},
            {"id": "b", "assetCount": 0},
            {"id": "c", "assetCount": 7},
        ]

    monkeypatch.setattr(server, "fetch_json", fake_get)
    assert [server._source_count(LIB, "album", x) for x in "abc"] == [40, 0, 7]
    assert [server._source_count(LIB, "album", x) for x in "abc"] == [40, 0, 7]
    assert urls == ["http://immich/api/albums"]


def test_an_album_the_list_lacks_is_asked_for_on_its_own(server, monkeypatch) -> None:
    urls = []

    def fake_get(url, **k):
        urls.append(url)
        if url.endswith("/api/albums"):
            return [{"id": "a", "assetCount": 40}]
        return {"id": "shared", "assetCount": 12}

    monkeypatch.setattr(server, "fetch_json", fake_get)
    assert server._source_count(LIB, "album", "shared") == 12
    assert server._source_count(LIB, "album", "shared") == 12
    assert urls == [
        "http://immich/api/albums",
        "http://immich/api/albums/shared?withoutAssets=true",
    ]


def test_count_failure_still_gives_the_source_a_turn(server, monkeypatch) -> None:
    calls = []

    def down(*a, **k):
        calls.append(a)
        raise OSError("down")

    monkeypatch.setattr(server, "fetch_json", down)
    monkeypatch.setattr(server, "_post_json", down)
    assert server._source_count(LIB, "album", "a") == 1
    assert server._source_count(LIB, "tag", "t") == 1
    asked = len(calls)
    # The failure is kept for a few minutes: nothing more is asked.
    assert server._source_count(LIB, "album", "a") == 1
    assert server._source_count(LIB, "album", "other") == 1
    assert server._source_count(LIB, "tag", "t") == 1
    assert len(calls) == asked + 1  # only the album not yet asked about
    # Once the wait is over Immich is asked again.
    now = server.time.time()
    monkeypatch.setattr(server.time, "time", lambda: now + server.COUNT_FAILURE_TTL_S + 1)
    assert server._source_count(LIB, "tag", "t") == 1
    assert len(calls) > asked + 1


@pytest.mark.parametrize(
    ("libraries", "label"),
    [
        ([LIB], "People/Julie"),
        ([LIB, {**LIB, "id": "nas", "name": "NAS"}], "People/Julie, Immich"),
    ],
)
def test_labels_name_the_library_only_when_there_are_several(
    server, monkeypatch, libraries, label
) -> None:
    monkeypatch.setattr(server, "_load_libraries", lambda d: libraries)
    monkeypatch.setattr(
        server,
        "_list_tags",
        lambda lib: (
            ([{"id": "t1", "name": "People/Julie"}], None) if lib is LIB else ([], None)
        ),
    )
    monkeypatch.setattr(
        server,
        "_list_albums",
        lambda lib: (
            [{"id": "b", "name": "beach"}, {"id": "a", "name": "Atlanta"}]
            if lib is LIB
            else []
        ),
    )
    assert server.choices("tags")[0]["label"] == label
    albums = server.choices("albums")
    assert [a["value"] for a in albums] == ["a", "b"]  # sorted by name, ignoring case
    assert albums[0]["label"] == label.replace("People/Julie", "Atlanta")


def _items(*ids):
    return {
        "assets": {
            "items": [{"id": i, "originalFileName": f"{i}.jpg"} for i in ids],
            "total": len(ids),
            "nextPage": None,
        }
    }


def test_lineup_lists_every_source_once(server, monkeypatch, tmp_path) -> None:
    bodies = []

    def fake_post(url, headers, body, timeout):
        bodies.append(body)
        return _items("x", "y") if body["tagIds"] == ["t1"] else _items("y", "z")

    monkeypatch.setattr(server, "_post_json", fake_post)
    ctx = {"data_dir": str(tmp_path)}
    opts = _opts(tag_id=["t1", "t2"])
    assert [i["key"] for i in server.lineup_items(opts, ctx=ctx)] == ["x", "y", "z"]
    assert server.lineup_item_count(opts, ctx=ctx) == 3
    # Each tag has its own cache entry, so the second listing asks Immich nothing.
    assert len(bodies) == 2


def test_lineup_every_lists_one_combined_search(server, monkeypatch, tmp_path) -> None:
    bodies = []

    def fake_post(url, headers, body, timeout):
        bodies.append(body)
        return _items("x")

    monkeypatch.setattr(server, "_post_json", fake_post)
    opts = _opts(album_id=["a"], tag_id=["t2", "t1"], match="all")
    items = server.lineup_items(opts, ctx={"data_dir": str(tmp_path)})
    assert [i["key"] for i in items] == ["x"]
    assert bodies[0]["albumIds"] == ["a"]
    assert bodies[0]["tagIds"] == ["t1", "t2"]
    cached = [json.loads(p.read_text()) for p in tmp_path.glob("lineup_*.json")]
    assert [c["source"] for c in cached] == ["search"]
