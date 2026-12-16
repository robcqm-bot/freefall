"""Coordinate target freshness: newer frames, context patches, tolerance,
drag endpoints, display/size changes and the local execution route.

Synthetic JPEGs only; no network, model, OS input or real screen."""

import asyncio
from io import BytesIO
from types import SimpleNamespace

from PIL import Image, ImageDraw

from freefall.commands import parse_line
from freefall.config import Config
from freefall.server.dispatch import WireSink, _patch_changed, stale
from freefall.server.session import Session
from freefall.types import Frame


def jpeg(img, quality=85):
    buf = BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def make_frame(img, seq, *, display=0, scale=2, quality=85, t=0.0):
    return Frame(
        jpeg(img, quality),
        img.width,
        img.height,
        t,
        seq=seq,
        meta={"display": display, "scale": scale},
    )


def button_image(size=(640, 480)):
    image = Image.new("RGB", size, "white")
    ImageDraw.Draw(image).rectangle((200, 180, 280, 230), fill="black")
    return image


def test_newer_frame_is_compared_even_inside_the_old_grace_window():
    old = make_frame(button_image(), 1)
    new = make_frame(Image.new("RGB", (640, 480), "white"), 2)
    assert stale(parse_line("click 240 205"), old, new, 0.5) is True


def test_older_or_same_sequence_adds_no_denial():
    cmd = parse_line("click 240 205")
    old = make_frame(button_image(), 2)
    older = make_frame(Image.new("RGB", (640, 480), "white"), 1)
    assert stale(cmd, old, older, 9.0) is False
    same_sequence = make_frame(Image.new("RGB", (640, 480), "white"), 2)
    assert stale(cmd, old, same_sequence, 9.0) is False


def test_identical_jpeg_is_not_stale():
    cmd = parse_line("click 240 205")
    image = button_image()
    old = make_frame(image, 1)
    new = make_frame(image, 2)
    assert old.jpeg == new.jpeg
    assert stale(cmd, old, new, 0.5) is False


def test_a_caret_tiny_noise_is_tolerated():
    image = Image.new("RGB", (640, 480), "white")
    old = make_frame(image, 1)
    changed = image.copy()
    ImageDraw.Draw(changed).rectangle((100, 92, 101, 108), fill="black")
    new = make_frame(changed, 2)
    assert old.jpeg != new.jpeg
    assert stale(parse_line("click 100 100"), old, new, 0.5) is False


def test_jpeg_quality_noise_is_tolerated():
    image = Image.new("RGB", (640, 480), "white")
    old = make_frame(image, 1, quality=85)
    new = make_frame(image, 2, quality=90)
    assert old.jpeg != new.jpeg
    assert stale(parse_line("click 100 100"), old, new, 0.5) is False


def test_a_moved_button_is_stale():
    old = make_frame(button_image(), 1)
    new_image = Image.new("RGB", (640, 480), "white")
    new = make_frame(new_image, 2)
    assert stale(parse_line("click 240 205"), old, new, 0.5) is True


def test_the_context_patch_catches_a_change_near_the_target():
    # Old code compared 17x17 around the target; the new patch is 240x108.
    image = Image.new("RGB", (640, 480), "white")
    old = make_frame(image, 1)
    changed = image.copy()
    ImageDraw.Draw(changed).rectangle((200, 95, 205, 110), fill="black")
    new = make_frame(changed, 2)
    assert stale(parse_line("click 100 100"), old, new, 0.5) is True


def test_a_change_outside_the_context_patch_is_not_stale():
    image = Image.new("RGB", (640, 480), "white")
    old = make_frame(image, 1)
    changed = image.copy()
    ImageDraw.Draw(changed).rectangle((600, 400, 620, 420), fill="black")
    new = make_frame(changed, 2)
    assert stale(parse_line("click 100 100"), old, new, 0.5) is False


def test_target_at_the_frame_edge_is_clamped():
    image = Image.new("RGB", (640, 480), "white")
    old = make_frame(image, 1)
    changed = image.copy()
    ImageDraw.Draw(changed).rectangle((0, 0, 120, 80), fill="black")
    new = make_frame(changed, 2)
    assert stale(parse_line("click 0 0"), old, new, 0.5) is True


def test_a_large_change_exceeds_the_tolerance_even_below_the_button():
    image = Image.new("RGB", (640, 480), "white")
    old = make_frame(image, 1)
    changed = image.copy()
    ImageDraw.Draw(changed).rectangle((60, 60, 160, 140), fill="black")
    new = make_frame(changed, 2)
    assert stale(parse_line("click 100 100"), old, new, 0.5) is True


def test_drag_checks_its_second_endpoint():
    image = Image.new("RGB", (1000, 600), "white")
    old = make_frame(image, 1)
    changed = image.copy()
    ImageDraw.Draw(changed).rectangle((890, 490, 910, 510), fill="black")
    new = make_frame(changed, 2)
    assert stale(parse_line("drag 100 100 900 500"), old, new, 0.5) is True


def test_display_size_and_scale_changes_are_stale():
    cmd = parse_line("click 100 100")
    image = Image.new("RGB", (640, 480), "white")
    old = make_frame(image, 1, display=0, scale=2)
    assert stale(cmd, old, make_frame(image, 2, display=1, scale=2), 0.5) is True
    assert stale(cmd, old, make_frame(image, 2, display=0, scale=1), 0.5) is True
    smaller = Image.new("RGB", (640, 300), "white")
    assert stale(cmd, old, make_frame(smaller, 2, display=0, scale=2), 0.5) is True


def test_decode_failure_is_never_treated_as_equal():
    old = make_frame(button_image(), 1)
    broken = Frame(b"not a jpeg", 640, 480, 0.0, seq=2, meta={"display": 0, "scale": 2})
    assert stale(parse_line("click 240 205"), old, broken, 0.5) is True


def test_missing_frames_and_non_coordinate_commands_are_not_denied():
    cmd = parse_line("click 240 205")
    old = make_frame(button_image(), 1)
    assert stale(cmd, old, None, 0.5) is False
    assert stale(cmd, None, old, 0.5) is False
    assert stale(parse_line('type "hello"'), old, make_frame(button_image(), 2), 0.5) is False


def test_element_references_are_left_to_the_client():
    elements = SimpleNamespace(
        table="t1",
        get=lambda n: {"n": n, "role": "AXButton", "title": "Go", "x": 10, "y": 10, "w": 20, "h": 20},
    )
    cmd = parse_line("press #1", elements=elements)
    assert cmd.verb == "el_press"
    old = make_frame(button_image(), 1)
    new = make_frame(Image.new("RGB", (640, 480), "white"), 2)
    assert stale(cmd, old, new, 0.5) is False


def test_patch_tolerance_is_pixel_counted():
    base = Image.new("RGB", (240, 108), "white")
    tiny = base.copy()
    tiny.putpixel((10, 10), (255, 0, 0))
    big = base.copy()
    ImageDraw.Draw(big).rectangle((10, 10, 120, 80), fill="black")
    assert _patch_changed(base, tiny) is False
    assert _patch_changed(base, big) is True


def test_local_execution_uses_the_same_target_guard():
    session = Session(Config())
    try:
        old = make_frame(button_image(), 1)
        session.ring.push(old, seq=1)
        session.ring.push(make_frame(Image.new("RGB", (640, 480), "white"), 2), seq=2)
        result = asyncio.run(WireSink(session).execute(parse_line("click 240 205"), old))
        assert result.error == "stale_target"
    finally:
        session.tasks.close()
