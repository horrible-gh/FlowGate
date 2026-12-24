"""The stored form of a test evidence image: the four formats of the system setting ``test_image_format`` and the
images that stay as sent."""
import io

import pytest
from PIL import Image, ImageChops

from flowgate.account.settings.repository import system_settings
from flowgate.workspace.document.attachments import evidence_image
from testkit.seed import images

pytestmark = pytest.mark.usefixtures("store")


def stored(image_format, name, data):
    system_settings.set_value("test_image_format", image_format, "string")
    return evidence_image.convert(name, data)


def opened(data):
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def same_pixels(one, other):
    first, second = opened(one).convert("RGBA"), opened(other).convert("RGBA")
    return first.size == second.size and first.tobytes() == second.tobytes()


def color_change(one, other):
    changed = ImageChops.difference(opened(one).convert("RGB"), opened(other).convert("RGB"))
    return max(high for _, high in changed.getextrema())


def test_without_a_saved_setting_a_page_becomes_a_smaller_256_color_png():
    sent = images.flat()

    name, data = evidence_image.convert("page.png", sent)

    assert name == "page.png" and len(data) < len(sent)
    assert opened(data).format == "PNG" and opened(data).mode == "P"
    assert color_change(sent, data) <= evidence_image.MAX_COLOR_CHANGE


@pytest.mark.parametrize("make", [images.colorful, images.transparent])
def test_the_default_format_keeps_an_image_256_colors_would_spoil_as_lossless_webp(make):
    sent = make()

    name, data = stored("png256_webp", "page.png", sent)

    assert name == "page.webp" and len(data) < len(sent)
    assert opened(data).format == "WEBP" and same_pixels(sent, data)


@pytest.mark.parametrize("make", [images.flat, images.colorful, images.transparent])
def test_the_webp_format_is_always_lossless_webp(make):
    sent = make()

    name, data = stored("webp", "page.PNG", sent)

    assert name == "page.webp" and opened(data).format == "WEBP" and same_pixels(sent, data)


def test_the_256_color_format_never_turns_into_webp():
    many, clear = images.colorful(), images.transparent()

    name, data = stored("png256", "page.png", many)

    assert name == "page.png" and opened(data).mode == "P"
    assert color_change(many, data) > evidence_image.MAX_COLOR_CHANGE
    assert stored("png256", "page.png", clear) == ("page.png", clear)


def test_the_original_format_changes_nothing():
    sent = images.flat()

    assert stored("original", "page.png", sent) == ("page.png", sent)


def test_a_bitmap_gets_the_extension_of_its_stored_format():
    out = io.BytesIO()
    opened(images.flat()).save(out, "BMP")

    name, data = stored("png256", "page.one.bmp", out.getvalue())

    assert name == "page.one.png" and opened(data).format == "PNG"


@pytest.mark.parametrize("image_format", ["png256_webp", "webp", "png256"])
@pytest.mark.parametrize("name, data", [
    ("broken.png", b"\x89PNG\r\n\x1a\nnot an image"),
    ("moving.gif", images.animated()),
    ("page.txt", b"two rows\n"),
], ids=["broken", "animated", "text"])
def test_a_file_that_cannot_be_converted_is_kept_as_sent(image_format, name, data):
    assert stored(image_format, name, data) == (name, data)


@pytest.mark.parametrize("image_format", ["png256_webp", "webp", "png256"])
def test_a_result_that_is_not_smaller_is_not_used(image_format):
    out = io.BytesIO()
    Image.new("RGB", (1, 1), "red").save(out, "WEBP", lossless=True)

    assert stored(image_format, "dot.webp", out.getvalue()) == ("dot.webp", out.getvalue())
