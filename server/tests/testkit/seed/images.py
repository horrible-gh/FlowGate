"""Test images, stored without compression so that every conversion has room to make them smaller."""
import io

from PIL import Image, ImageDraw


def _bytes(image, image_format="PNG", **options):
    out = io.BytesIO()
    image.save(out, image_format, **options)
    return out.getvalue()


def flat(color="white"):
    """A page of a few plain colors, like a screenshot."""
    image = Image.new("RGB", (240, 160), color)
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 90, 60), fill="orange")
    draw.rectangle((120, 80, 200, 140), fill="navy")
    return _bytes(image, compress_level=0)


def colorful():
    """Every fourth step of each color channel: 256 colors cannot stand for it."""
    steps = range(0, 256, 4)
    image = Image.new("RGB", (512, 512))
    image.putdata([(red, green, blue) for red in steps for green in steps for blue in steps])
    return _bytes(image, compress_level=0)


def transparent():
    image = Image.new("RGBA", (240, 160), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((20, 20, 90, 60), fill=(200, 30, 30, 128))
    return _bytes(image, compress_level=0)


def animated():
    frames = [Image.new("RGB", (240, 160), color) for color in ("red", "blue")]
    return _bytes(frames[0], "GIF", save_all=True, append_images=frames[1:])
