import os
from io import BytesIO

from PIL import Image, ImageOps


def rescale_image_jpeg(image_object, base_width=1020):
    img = ImageOps.exif_transpose(Image.open(image_object))
    icc_profile = img.info.get('icc_profile')  # remember color profile to not mess up colors
    width_percent = (base_width / float(img.size[0]))
    height = int((float(img.size[1]) * float(width_percent)))

    img = img.resize((base_width, height), Image.LANCZOS)
    img_bytes = BytesIO()
    img.save(img_bytes, 'JPEG', quality=90, optimize=True, icc_profile=icc_profile)

    return img_bytes


def rescale_image_png(image_object, base_width=1020):
    image_object = ImageOps.exif_transpose(Image.open(image_object))
    wpercent = (base_width / float(image_object.size[0]))
    hsize = int((float(image_object.size[1]) * float(wpercent)))
    img = image_object.resize((base_width, hsize), Image.LANCZOS)

    im_io = BytesIO()
    img.save(im_io, 'PNG', quality=90)
    return im_io


def rescale_image_webp(image_object, base_width=1020):
    image_object = ImageOps.exif_transpose(Image.open(image_object))
    wpercent = (base_width / float(image_object.size[0]))
    hsize = int((float(image_object.size[1]) * float(wpercent)))
    img = image_object.resize((base_width, hsize), Image.LANCZOS)

    im_io = BytesIO()
    img.save(im_io, 'WEBP', quality=90)
    return im_io


def rescale_image_gif(image_object, base_width=1020):
    image_object = Image.open(image_object)
    im_io = BytesIO()

    if getattr(image_object, "is_animated", False):
        image_object.save(im_io, 'GIF', save_all=True)
    else:
        wpercent = (base_width / float(image_object.size[0]))
        hsize = int((float(image_object.size[1]) * float(wpercent)))
        img = image_object.convert('RGBA').resize((base_width, hsize), Image.LANCZOS).convert('P', dither=Image.NONE)
        img.save(im_io, 'GIF')
    return im_io


def get_filetype(name):
    try:
        return os.path.splitext(name)[1]
    except Exception:
        return '.jpeg'


def is_file_type_allowed(filename, image_only=False):
    is_file_allowed = False
    allowed_file_types = ['.pdf', '.docx', '.xlsx', '.css', '.mp4', '.mov']
    allowed_image_types = ['.png', '.jpg', '.jpeg', '.gif', '.webp']
    check_list = allowed_image_types
    if not image_only:
        check_list += allowed_file_types

    for file_type in check_list:
        if filename.lower().endswith(file_type):
            is_file_allowed = True

    return is_file_allowed


def strip_image_meta(image_object, file_format):
    if file_format == 'GIF':
        im_io = BytesIO()
        if getattr(image_object, "is_animated", False):
            image_object.save(im_io, file_format, save_all=True)
        else:
            image_object.save(im_io, file_format)
        return im_io

    image_object = ImageOps.exif_transpose(image_object)
    data = list(image_object.getdata())
    image_without_exif = Image.new(image_object.mode, image_object.size)
    image_without_exif.putdata(data)

    im_io = BytesIO()
    image_without_exif.save(im_io, file_format)
    return im_io


ALLOWED_IMAGE_FORMATS = {'JPEG': '.jpeg', 'PNG': '.png', 'WEBP': '.webp', 'GIF': '.gif'}


def handle_image(request, image_object):
    MAX_IMAGE_PIXELS = 15_000_000

    try:
        image_object.seek(0)
        probe = Image.open(image_object)
        file_format = probe.format
        if probe.width * probe.height > MAX_IMAGE_PIXELS:
            return None, None
        probe.verify()
    except Exception:
        return None, None

    if file_format not in ALLOWED_IMAGE_FORMATS:
        return None, None

    extension = ALLOWED_IMAGE_FORMATS[file_format]
    image_object.seek(0)

    if (image_object.size / 1000) > 500:  # if larger than 500 kb compress
        if file_format == 'JPEG':
            return rescale_image_jpeg(image_object), extension
        elif file_format == 'PNG':
            return rescale_image_png(image_object), extension
        elif file_format == 'WEBP':
            return rescale_image_webp(image_object), extension
        elif file_format == 'GIF':
            return rescale_image_gif(image_object), extension

    return strip_image_meta(Image.open(image_object), file_format), extension
