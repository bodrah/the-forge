"""The details go into the WebP without packing the picture again (2026-12-30:
the second packing took 40 s for each picture while ComfyUI drew the next one)."""
from __future__ import annotations

import io
import random

import pytest
from PIL import Image

from prompt_factory.export import webp


def _picture(size, mode):
    random.seed(4)
    im = Image.frombytes("RGBA", size, bytes(random.randrange(256) if i % 4 != 3 or mode == "RGBA" else 255 for i in range(size[0] * size[1] * 4)))
    return im.convert(mode)


def _pixels(data):
    with Image.open(io.BytesIO(data)) as im:
        return im.mode, im.size, im.convert("RGBA").tobytes()


@pytest.mark.parametrize("lossless", (True, False))
@pytest.mark.parametrize("mode", ("RGB", "RGBA"))
@pytest.mark.parametrize("size", ((1, 1), (17, 33), (64, 48)))
def test_the_picture_is_copied_and_the_details_are_in(tmp_path, monkeypatch, size, mode, lossless):
    cfg = {"output": {"webp": {"lossless": lossless, "quality": 90, "method": 0}}}
    p = webp.webp_from_cfg(_picture(size, mode), tmp_path / "a.webp", cfg)
    first = p.read_bytes()
    packed = []
    real = Image.Image.save
    monkeypatch.setattr(Image.Image, "save", lambda *a, **k: packed.append(1) or real(*a, **k))
    for words in ("the first", "a second one"):               # the second time it is changed, not added
        assert webp.embed_webp_meta(p, {"prompt": words, "seed": 5}, cfg)
        with Image.open(p) as im:
            assert words in im.getexif()[0x010E]
        assert _pixels(p.read_bytes()) == _pixels(first)
        assert p.read_bytes().count(b"EXIF") == 1
    assert not packed


def test_it_is_the_file_that_packing_twice_gave(tmp_path):
    cfg = {"output": {"webp": {"lossless": True, "quality": 100, "method": 4}}}
    p = webp.webp_from_cfg(_picture((64, 48), "RGB"), tmp_path / "a.webp", cfg)
    assert webp.embed_webp_meta(p, {"prompt": "x"}, cfg)
    with Image.open(p) as im:
        im.save(tmp_path / "b.webp", format="WEBP", lossless=True, quality=100, method=4, exif=im.info["exif"])
    assert (tmp_path / "b.webp").read_bytes() == p.read_bytes()


def test_an_unknown_kind_goes_the_old_way(tmp_path, monkeypatch):
    p = webp.webp_from_cfg(_picture((9, 9), "RGB"), tmp_path / "a.webp", {})

    def no(*_a):
        raise ValueError("another kind of WebP")

    monkeypatch.setattr(webp, "_with_exif", no)
    assert webp.embed_webp_meta(p, {"prompt": "old way"}, {})
    with Image.open(p) as im:
        assert "old way" in im.getexif()[0x010E]


def test_a_broken_file_is_left_as_it_is(tmp_path):
    p = webp.webp_from_cfg(_picture((64, 48), "RGB"), tmp_path / "a.webp", {})
    p.write_bytes(p.read_bytes()[:400])
    assert not webp.embed_webp_meta(p, {"prompt": "x"}, {}) and p.stat().st_size == 400
