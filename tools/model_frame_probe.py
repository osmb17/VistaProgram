"""Measure the pixel frame the model answers in, for several image sizes.
Draws a red rectangle at a known place; asks for its box; prints the implied
scale (model / sent) per axis. No credentials are printed."""
import base64, io, json, re, sys
from PIL import Image, ImageDraw
import anthropic

SIZES = [tuple(map(int, a.split("x"))) for a in sys.argv[2:]] or [(7900, 5266), (5266, 7900), (4000, 1000), (2576, 1717), (1568, 1045), (1000, 700)]
c = anthropic.Anthropic()
rows = []
for W, H in SIZES:
    img = Image.new("RGB", (W, H), "white")
    box = (int(W * 0.60), int(H * 0.70), int(W * 0.70), int(H * 0.80))
    ImageDraw.Draw(img).rectangle(box, fill="red")
    buf = io.BytesIO(); img.save(buf, format="PNG")
    r = c.messages.create(model="claude-opus-5-5", max_tokens=200, messages=[{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(buf.getvalue()).decode()}},
        {"type": "text", "text": "Return the red rectangle's bounding box in this image's pixel coordinates and the image width/height as you see them. JSON only: {\"x0\":..,\"y0\":..,\"x1\":..,\"y1\":..,\"w\":..,\"h\":..}"}]}])
    m = json.loads(re.search(r"\{.*\}", r.content[0].text, re.S).group(0))
    row = {"sent": [W, H], "true_box": box, "model": m,
           "scale_x": round(((m["x0"] + m["x1"]) / 2) / ((box[0] + box[2]) / 2), 4),
           "scale_y": round(((m["y0"] + m["y1"]) / 2) / ((box[1] + box[3]) / 2), 4),
           "reported_over_sent_w": round(m["w"] / W, 4), "reported_over_sent_h": round(m["h"] / H, 4),
           "input_tokens": r.usage.input_tokens}
    rows.append(row); print(json.dumps(row), flush=True)
json.dump(rows, open(sys.argv[1] if len(sys.argv) > 1 else "/tmp/frame_probe.json", "w"), indent=1)
