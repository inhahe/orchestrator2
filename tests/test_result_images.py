"""The images in a tool's result are shown when its block is opened.

``content_text`` reads a result's text blocks only, so a screenshot
(Playwright's ``browser_take_screenshot``) or a picture file read showed
nothing at all.  Now the hub tells a tab what each image is -- its type, its
size, its dimensions, ``result_images.describe`` -- and keeps its bytes: a
live one in the session's text store (a blob, kind ``image``), one in the
history where it already is, in the transcript, by the offset of the
result's record.  A tab fetches one when it opens the block, as its own
bytes (``GET /api/image``), never base64 in JSON; only a PNG, JPEG, GIF or
WebP, known by its bytes, is given.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import result_images                                   # noqa: E402
import server                                          # noqa: E402
import session                                         # noqa: E402
import text_store                                      # noqa: E402
from claude_agent_sdk import AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage  # noqa: E402
from state import State                                # noqa: E402
from test_background_agent_stream import _bridge, _send, _cli, _init, _result  # noqa: E402
from tool_manager import format_tool_result_msg        # noqa: E402

IMAGES = text_store.RESULT_IMAGES


def _png(width: int, height: int, seed: int = 0) -> bytes:
    """A real PNG of *width* x *height*, its pixels made from *seed*."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    rows = b"".join(b"\x00" + bytes((seed + x + y) % 256 for x in range(width * 3))
                    for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def _jpeg(width: int, height: int) -> bytes:
    """A JPEG's header as far as its frame: SOI, an APP1 (EXIF) segment that
    puts the frame some way in, and SOF0."""
    app1 = b"\xff\xe1" + struct.pack(">H", 2 + 3000) + b"E" * 3000
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app1 + sof0 + b"\xff\xd9"


def _block(data: bytes, media: str = "image/png") -> dict:
    return {"type": "image",
            "source": {"type": "base64", "media_type": media,
                       "data": base64.b64encode(data).decode("ascii")}}


SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


# --- what an image is ---------------------------------------------------------------

def test_what_each_format_is_and_how_big():
    assert result_images.describe(_png(7, 3)) == {
        "type": "image/png", "bytes": len(_png(7, 3)), "width": 7, "height": 3}
    assert result_images.describe(_jpeg(1280, 720))["width"] == 1280
    assert result_images.describe(_jpeg(1280, 720))["height"] == 720
    gif = b"GIF89a" + struct.pack("<HH", 40, 30) + b"\x00" * 20
    assert result_images.describe(gif)[("width")] == 40
    lossy = b"RIFF\x00\x00\x00\x00WEBPVP8 \x00\x00\x00\x00\x00\x00\x00\x9d\x01\x2a" \
        + struct.pack("<HH", 640, 480) + b"\x00" * 8
    assert result_images.dimensions(lossy) == (640, 480)
    bits = (100 - 1) | ((50 - 1) << 14)
    lossless = b"RIFF\x00\x00\x00\x00WEBPVP8L\x00\x00\x00\x00\x2f" + bits.to_bytes(4, "little")
    assert result_images.dimensions(lossless) == (100, 50)
    extended = (b"RIFF\x00\x00\x00\x00WEBPVP8X" + b"\x00" * 8
                + (1919).to_bytes(3, "little") + (1079).to_bytes(3, "little"))
    assert result_images.dimensions(extended) == (1920, 1080)


def _gif(frames: int, loop: bool, frame_bytes: int = 3) -> bytes:
    """A GIF of *frames* frames of 8x8, with a looping extension if *loop*,
    each frame's image data *frame_bytes* long (sub-blocks of 255 at most)."""
    out = b"GIF89a" + struct.pack("<HH", 8, 8) + b"\x00\x00\x00"
    if loop:
        out += b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    for _ in range(frames):
        out += b"\x21\xf9\x04\x00\x0a\x00\x00\x00"           # its delay
        out += b"\x2c" + struct.pack("<HHHH", 0, 0, 8, 8) + b"\x00\x02"
        left = frame_bytes
        while left:
            n = min(left, 255)
            out += bytes([n]) + b"\x4c" * n
            left -= n
        out += b"\x00"
    return out + b"\x3b"


def _webp_extended(flags: int) -> bytes:
    """A WebP's extended header (VP8X), its flags *flags*, of 32x24."""
    return (b"RIFF\x00\x00\x00\x00WEBPVP8X" + struct.pack("<I", 10) + bytes([flags])
            + b"\x00\x00\x00" + (31).to_bytes(3, "little") + (23).to_bytes(3, "little"))


def _apng(width: int, height: int) -> bytes:
    """A PNG with an animation control chunk (acTL) before its image data."""
    png = _png(width, height)
    actl = struct.pack(">I", 8) + b"acTL" + struct.pack(">II", 2, 0) + b"\x00\x00\x00\x00"
    at = 8 + 25                                   # past the signature and IHDR
    return png[:at] + actl + png[at:]


def test_an_image_that_moves_says_so():
    """A page draws a decoded bitmap, one frame: it says an image that moves
    is shown still."""
    assert result_images.describe(_gif(3, loop=True))["animated"] is True
    assert result_images.describe(_gif(2, loop=False))["animated"] is True
    assert result_images.describe(_webp_extended(0x02))["animated"] is True
    assert result_images.describe(_webp_extended(0x02))["width"] == 32
    assert result_images.describe(_apng(7, 3))["animated"] is True
    for still in (_gif(1, loop=True), _gif(1, loop=False), _webp_extended(0x10),
                  _png(7, 3), _jpeg(64, 48)):
        assert "animated" not in result_images.describe(still), still[:12]


def test_a_gif_known_only_by_its_start_goes_by_its_loop():
    """Of a GIF whose start ends inside its first frame, its frames are not
    known: a looping extension says it moves."""
    looping = _gif(2, loop=True, frame_bytes=5000)[:2000]
    once = _gif(2, loop=False, frame_bytes=5000)[:2000]
    assert result_images.animated(looping) is True
    assert result_images.animated(once) is False


def test_a_gifs_second_frame_is_looked_for_past_its_start():
    """Described from its base64, a GIF is read further than other images
    are: its second frame comes after its first one's data."""
    gif = _gif(2, loop=False, frame_bytes=20_000)
    assert len(base64.b64encode(gif)) > 4 * 1024
    about = result_images.describe_source(_block(gif, "image/gif")["source"])
    assert about["animated"] is True and about["width"] == 8


def test_what_is_no_image_given_out_is_nothing():
    """An SVG can carry script: served from the hub's address, it would be a
    page the hub vouches for, whatever its block called it."""
    assert result_images.describe(SVG) is None
    assert result_images.describe(b"") is None
    assert result_images.describe(None) is None
    assert result_images.decoded({"type": "url", "url": "http://x"}) is None


def test_an_images_place_counts_every_image_block():
    content = [{"type": "text", "text": "shot"}, {"type": "image", "source": "odd"},
               _block(_png(2, 2))]

    sources = result_images.sources(content)

    assert len(sources) == 2 and sources[0] == {}
    assert result_images.decoded(sources[1]) == _png(2, 2)
    assert result_images.sources("text only") == []


@pytest.mark.parametrize("data,reads", [
    (_png(300, 200, seed=5), 1),
    # A JPEG's frame comes after its EXIF: more is read, once.
    (_jpeg(640, 480), 2),
])
def test_one_in_a_transcript_is_described_from_its_start_alone(monkeypatch, data, reads):
    """Its size comes from its base64's length; its kind and dimensions from
    the start of it: the history does not decode every screenshot it sends,
    and reads a little first."""
    source = _block(data)["source"]
    decoded = []
    real = base64.b64decode
    monkeypatch.setattr(result_images.base64, "b64decode",
                        lambda s, *a, **k: decoded.append(len(s)) or real(s, *a, **k))
    monkeypatch.setattr(result_images, "_SNIFF_FIRST", 64)
    monkeypatch.setattr(result_images, "_SNIFF_B64", 8192)

    about = result_images.describe_source(source)

    assert about == result_images.describe(data)
    assert len(decoded) == reads and decoded[0] == 64, decoded


# --- live -------------------------------------------------------------------------

def test_a_results_images_are_kept_and_described(tmp_path):
    st = State()
    shot = _png(16, 9)
    images = result_images.sources([_block(SVG, "image/png"), _block(shot)])

    msg = format_tool_result_msg(st, "tu1", 1, "mcp__playwright__browser_take_screenshot",
                                 "Took the screenshot", False, images)

    assert msg["images"] == [{"n": 1, "type": "image/png", "bytes": len(shot),
                              "width": 16, "height": 9}]
    assert msg["content"] == "Took the screenshot"
    assert "data" not in json.dumps(msg) and base64.b64encode(shot).decode() not in json.dumps(msg)
    text_store.flush()
    assert st.text_store.bytes_now(IMAGES, "tu1.1") == shot
    assert st.text_store.bytes_now(IMAGES, "tu1.0") is None, "the SVG was kept"


def test_a_result_without_images_says_nothing_of_them():
    st = State()

    msg = format_tool_result_msg(st, "tu1", 1, "Bash", "ok", False)

    assert "images" not in msg and st.text_store is None


def test_the_cli_s_screenshot_is_kept_for_its_block():
    br, st, sent = _bridge()
    shot = _png(32, 18)
    turn = [AssistantMessage(content=[ToolUseBlock("tu-shot", "mcp__pw__shot", {})], model="m"),
            UserMessage(content=[ToolResultBlock("tu-shot", [
                {"type": "text", "text": "Took it"}, _block(shot)], None)])]

    asyncio.run(_send(br, _cli("running"), _init(), *turn, _result(), _cli("idle")))

    msg = next(m for m in sent if m.get("type") == "tool_result")
    assert [i["n"] for i in msg["images"]] == [0] and msg["content"] == "Took it"
    text_store.flush()
    assert st.text_store.bytes_now(IMAGES, "tu-shot.0") == shot


def test_so_is_one_in_a_turn_the_session_was_prompted_for():
    br, st, sent = _bridge()
    shot = _png(8, 8)

    class Client:
        async def query(self, prompt):
            for m in (AssistantMessage(content=[ToolUseBlock("tu-shot", "Read", {})], model="m"),
                      UserMessage(content=[ToolResultBlock("tu-shot", [_block(shot)], None)]),
                      _result()):
                br.turn_msg_queue.put_nowait(m)

        async def interrupt(self):  # pragma: no cover
            pass
    br.client = Client()

    asyncio.run(br.run_turn("go"))

    msg = next(m for m in sent if m.get("type") == "tool_result")
    assert msg["images"][0]["width"] == 8
    text_store.flush()
    assert st.text_store.bytes_now(IMAGES, "tu-shot.0") == shot


# --- the store --------------------------------------------------------------------

def test_blobs_are_kept_within_a_bound_of_their_own(tmp_path, monkeypatch):
    """Review: counted with the texts, 340 screenshots pushed every kept
    result and input out of the store."""
    store = text_store.TextStore(tmp_path / "s")
    monkeypatch.setattr(text_store, "DOCUMENTS_KEPT_BYTES", 2500)
    monkeypatch.setattr(text_store, "BLOBS_KEPT_BYTES", 1500)

    store.put_now(text_store.TOOL_RESULTS, "b", "b" * 1000)
    for key in ("a.0", "c.0", "d.0"):
        store.put_bytes_now(IMAGES, key, key[0].encode() * 1000)

    assert store.read_now(text_store.TOOL_RESULTS, "b", -1, None), "an image pushed a text out"
    assert store.bytes_now(IMAGES, "a.0") is None, "the oldest was kept past the bound"
    assert store.bytes_now(IMAGES, "c.0") is None
    assert store.bytes_now(IMAGES, "d.0") == b"d" * 1000
    assert store.blobs.bytes == 1000 and store.path(IMAGES, "d.0").suffix == ".bin"
    store.drop_now(IMAGES, "d.0")
    assert not store.path(IMAGES, "d.0").exists() and store.blobs.bytes == 0


def test_a_blob_is_decoded_on_the_stores_thread(tmp_path):
    store = text_store.TextStore(tmp_path / "s")

    store.put_bytes_now(IMAGES, "a.0", lambda: b"decoded")
    store.put_bytes_now(IMAGES, "b.0", lambda: None)

    assert store.bytes_now(IMAGES, "a.0") == b"decoded"
    assert store.bytes_now(IMAGES, "b.0") is None and store.blobs.bytes == len(b"decoded")


def test_a_store_whose_state_is_gone_keeps_no_blob(tmp_path):
    store = text_store.TextStore(tmp_path / "s")
    store.closed = True

    store.put_bytes_now(IMAGES, "late.0", b"x")

    assert not (tmp_path / "s").exists()


# --- the history -------------------------------------------------------------------

def _transcript(tmp_path: Path, shots: dict[str, list[bytes]]) -> Path:
    path = tmp_path / "s.jsonl"
    recs = [{"type": "user", "message": {"role": "user", "content": "go"}}]
    for tu, images in shots.items():
        recs.append({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": tu, "name": "Read", "input": {"file_path": "x.png"}}]}})
        recs.append({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "other", "content": [_block(_png(1, 1))]},
            {"type": "tool_result", "tool_use_id": tu,
             "content": [{"type": "text", "text": "an image"}] + [_block(i) for i in images]}]}})
    path.write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    return path


def _result_of(messages: list[dict], tool_use_id: str) -> dict:
    return next(m for m in messages
                if m["type"] == "tool_result" and m["tool_use_id"] == tool_use_id)


def test_the_history_says_what_a_results_images_are_and_where(tmp_path):
    shots = [_png(10, 5, 1), _png(4, 4, 2)]
    path = _transcript(tmp_path, {"shot": shots})

    _n, messages, _o, _t = session.render_session_history(path)

    res = _result_of(messages, "shot")
    assert res["content"] == "an image" and "at" in res, "no way back to its images"
    assert res["images"] == [{"n": n, **result_images.describe(d)} for n, d in enumerate(shots)]
    assert session.tool_result_image(path, res["at"], "shot", 1) == shots[1]
    assert session.tool_result_image(path, res["at"], "shot", 2) is None
    assert session.tool_result_image(path, res["at"], "shot", -1) is None
    assert session.tool_result_image(path, res["at"] + 1, "shot", 0) is None


def test_where_it_is_stays_with_the_hub(tmp_path, monkeypatch):
    path = _transcript(tmp_path, {"shot": [_png(3, 3)]})
    sent = []

    async def send_to(_ws, msg):
        sent.append(msg)
    monkeypatch.setattr(server, "send_to", send_to)
    st = State()

    asyncio.run(server._send_session_history(object(), st, path))

    drawn = [m for msg in sent if msg["type"] in ("history", "history_prepend")
             for m in msg["messages"]]
    assert not [m for m in drawn if "at" in m]
    assert "shot" in st.history_results


# --- the route ----------------------------------------------------------------------

def _hub(monkeypatch) -> State:
    server.build_app()                                 # populates Response
    st = State()
    monkeypatch.setattr(server, "_resolve_queue_rt", lambda body: (None, st, None))
    return st


def _get(**query):
    return asyncio.run(server.api_image(**query))


def test_a_tab_fetches_a_live_image_as_its_own_bytes(monkeypatch):
    st = _hub(monkeypatch)
    shot = _png(20, 10)
    format_tool_result_msg(st, "tu1", 1, "Read", "x", False,
                           result_images.sources([_block(shot)]))
    text_store.flush()

    got = _get(rid="s1", key="tu1", n=0)

    assert got.status_code == 200 and got.body == shot
    assert got.headers["content-type"] == "image/png"
    assert got.headers["cache-control"] == "no-store"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in got.headers["content-security-policy"]


def test_and_one_from_the_history_from_the_transcript(monkeypatch, tmp_path):
    st = _hub(monkeypatch)
    jpeg = _jpeg(64, 48)
    path = _transcript(tmp_path, {"shot": [_png(5, 5), jpeg]})
    _n, messages, _o, _t = session.render_session_history(path)
    st.history_results["shot"] = (str(path), _result_of(messages, "shot")["at"])

    got = _get(rid="s1", key="shot", n=1)

    assert got.status_code == 200 and got.body == jpeg
    assert got.headers["content-type"] == "image/jpeg"


@pytest.mark.parametrize("query", [dict(key="never", n=0), dict(key="tu1", n=5),
                                   dict(key="tu1", n=-1), dict(key="", n=0)])
def test_one_kept_nowhere_is_not_found(monkeypatch, query):
    st = _hub(monkeypatch)
    format_tool_result_msg(st, "tu1", 1, "Read", "x", False,
                           result_images.sources([_block(_png(2, 2))]))
    text_store.flush()

    assert _get(rid="s1", **query).status_code == 404


def test_what_is_no_image_is_not_given_whatever_its_block_says(monkeypatch, tmp_path):
    st = _hub(monkeypatch)
    path = tmp_path / "s.jsonl"
    path.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "evil",
         "content": [_block(SVG, "image/png")]}]}}) + "\n", encoding="utf-8")
    st.history_results["evil"] = (str(path), 0)

    got = _get(rid="s1", key="evil", n=0)

    assert got.status_code == 404 and SVG not in got.body
