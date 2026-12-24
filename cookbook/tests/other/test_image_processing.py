import tracemalloc
from io import BytesIO

from PIL import Image

from cookbook.helper.image_processing import rescale_image_jpeg, strip_image_meta


def oriented_jpeg():
    image = Image.new('RGB', (20, 10))
    exif = image.getexif()
    exif[0x0112] = 6

    image_bytes = BytesIO()
    image.save(image_bytes, 'JPEG', exif=exif)
    image_bytes.seek(0)
    return image_bytes


def test_rescale_image_jpeg_applies_exif_orientation():
    result = rescale_image_jpeg(oriented_jpeg(), base_width=10)

    with Image.open(result) as image:
        assert image.size == (10, 20)
        assert image.getexif().get(0x0112) is None


def test_strip_image_meta_applies_exif_orientation():
    result = strip_image_meta(Image.open(oriented_jpeg()), 'JPEG')

    with Image.open(result) as image:
        assert image.size == (10, 20)
        assert image.getexif().get(0x0112) is None


def test_strip_image_meta_large_image_stays_memory_bounded():
    # Regression test for #4959: the old implementation built one Python
    # tuple per pixel via list(getdata()), peaking at ~430 MB of Python
    # allocations for a 3000x2000 image (and OOM-killing small servers).
    image = Image.new('RGB', (3000, 2000), (120, 60, 30))
    exif = image.getexif()
    exif[0x0112] = 6
    exif[0x010F] = 'TestCamera'

    image_bytes = BytesIO()
    image.save(image_bytes, 'JPEG', exif=exif)
    image_bytes.seek(0)

    tracemalloc.start()
    result = strip_image_meta(image_bytes, 'JPEG')
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert peak < 50_000_000

    with Image.open(result) as stripped:
        assert stripped.size == (2000, 3000)
        assert len(stripped.getexif()) == 0
