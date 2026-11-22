"""Display-space background presets and the shared center-crop geometry."""

BACKGROUND_LABELS = {
    "studio": "影棚渐变",
    "gradient": "深空渐变",
    "dark": "纯深色",
    "grid": "网格",
    "white": "浅色",
    "green": "绿幕",
    "color": "自定义颜色",
    "image": "本地图片",
}
PROCEDURAL = ("studio", "gradient", "dark")
DEFAULT_COLOR = (48, 52, 59)
PRESET_COLORS = {"green": (0, 255, 0), "white": (246, 246, 246), "grid": (30, 30, 34)}


def crop_fractions(image_width, image_height, view_width, view_height):
    """Fraction of each image axis visible when filling the viewport without distortion."""
    ratio = (view_width * image_height) / (view_height * image_width)
    return min(1.0, ratio), min(1.0, 1.0 / ratio)
