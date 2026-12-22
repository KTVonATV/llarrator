"""Make every icon size from web/icon.svg. Needs: resvg-py, pillow."""
import io, re
import resvg_py
from PIL import Image
svg = open("web/icon.svg").read()
def png(s, n): return Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=s, width=n, height=n)))).convert("RGBA")
rounded = svg.replace('height="512" fill="#16191E"/>', 'height="512" rx="112" fill="#16191E"/>', 1)
small = svg.replace('<g id="llama">', '<g transform="translate(51 51) scale(.8)">')
for n in (192, 512): png(rounded, n).save(f"web/icon-{n}.png")
png(rounded, 64).save("web/icon-64.png")
png(svg, 180).convert("RGB").save("web/apple-touch-icon.png")
png(small, 512).convert("RGB").save("web/icon-maskable-512.png")
