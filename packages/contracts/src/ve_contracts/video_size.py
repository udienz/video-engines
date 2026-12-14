"""Landscape delivery sizes supported by the render and media workers."""


def landscape(width: object, height: object) -> bool:
    """Even dimensions for 4:2:0 encoding, up to QHD."""
    return (
        isinstance(width, int)
        and isinstance(height, int)
        and 0 < width <= 2560
        and height % 2 == 0
        and width * 9 == height * 16
    )
