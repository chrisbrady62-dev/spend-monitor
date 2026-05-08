"""Generate the spend-monitor logo (1024x1024 PNG) using Pillow.

Design: rounded-square deep-teal tile with a stylized sparkline chart and a
gold "peak" accent — financial monitoring without the cliche dollar sign.
"""
from pathlib import Path

from PIL import Image, ImageDraw

W = 1024
OUT = Path(__file__).resolve().parents[1] / "logo.png"

# Palette
BG = (12, 74, 110, 255)            # deep teal / cyan-900
LINE = (167, 243, 208, 255)        # soft mint
PEAK_RING = (250, 204, 21, 255)    # gold
PEAK_CORE = (254, 240, 138, 255)   # light gold
AXIS = (255, 255, 255, 50)         # subtle white

img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
draw = ImageDraw.Draw(img)

# Rounded-square tile (iOS-icon look)
draw.rounded_rectangle((0, 0, W, W), radius=200, fill=BG)

# Sparkline: up, dip, recover, peak, slight settle
points = [
    (180, 660),
    (340, 560),
    (480, 620),
    (620, 460),
    (760, 380),  # peak
    (840, 460),
]
draw.line(points, fill=LINE, width=30)
for x, y in points:
    draw.ellipse((x - 22, y - 22, x + 22, y + 22), fill=LINE)

# Highlight the peak with a gold "glow" + inner dot
peak = min(points, key=lambda p: p[1])
draw.ellipse((peak[0] - 50, peak[1] - 50, peak[0] + 50, peak[1] + 50), fill=PEAK_RING)
draw.ellipse((peak[0] - 22, peak[1] - 22, peak[0] + 22, peak[1] + 22), fill=PEAK_CORE)

# Subtle baseline to anchor the chart
draw.line([(140, 820), (W - 140, 820)], fill=AXIS, width=3)

img.save(OUT, "PNG", optimize=True)
print(f"wrote {OUT}  ({OUT.stat().st_size // 1024} KB)")
