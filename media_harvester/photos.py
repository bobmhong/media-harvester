"""Read Photos.app's library via the optional OSXPhotos adapter."""

from pathlib import Path


def open_library(root):
    try:
        import osxphotos
    except ImportError as exc:
        raise ValueError("Photos support requires pip install '.[photos]' on your Mac") from exc
    try:
        return osxphotos.PhotosDB(str(root)).photos()
    except Exception as exc:
        raise ValueError(f"Cannot read Photos library {root}: {exc}") from exc


def describe(photo, root):
    """Only read originals managed inside this library. Never ask Photos to export."""
    files = []
    if photo.isreference:
        status = "referenced"
    else:
        status = "cloud-only" if photo.incloud else "unavailable"
        for role, path in (
            ("original", photo.path),
            ("live", photo.path_live_photo),
            ("raw", photo.path_raw),
        ):
            if not path:
                continue
            path = Path(path)
            if not path.resolve().is_relative_to(root):
                raise ValueError(f"Original outside the library: {path}")
            if role == "original":
                status = "local"
            files.append((role, path))
    metadata = {
        "captured": photo.date.isoformat() if photo.date else None,
        "albums": photo.albums,
        "keywords": photo.keywords,
        "title": photo.title,
        "favorite": photo.favorite,
        "incloud": photo.incloud,
        "size": photo.original_filesize,
        "width": photo.width,
        "height": photo.height,
    }
    return status, metadata, files
