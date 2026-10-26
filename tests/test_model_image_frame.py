"""Model image frame (measured 2026-10-26 with a known red rectangle, claude-opus-5-5):
images within ~2560 px / ~3.7 MP come back in sent-image pixels (scale 1.000);
larger images are downscaled by the API and boxes come back in that smaller
frame (7900x5266 sent -> boxes in ~2370x1574). The encoder now keeps images
inside the budget, so encoded frame == model frame and _call's transform is exact.

SB3126 Detail 1 (page 2, rendered 10800x7200): the page map put Detail 1 at
[225, 1050, 885, 320] in the ~2370 px frame the model saw. Read as 7900 px
coordinates (old code), the crop landed near the top-left corner and showed
Section B-B; read in the model's frame it covers Detail 1.
"""

import pytest
from PIL import Image

from src.coordinate_frames import Frame, image_frame, transform_payload
from src.llm_claude import MODEL_IMAGE_MAX_EDGE, MODEL_IMAGE_MAX_PIXELS, _shrink_if_needed, model_view_size

PAGE = (10800, 7200)
DETAIL1_IN_MODEL_FRAME = [225, 1050, 885, 320]            # live page_map, model saw ~2370x1574
API_FRAME_FOR_7900 = (2370, 1574)                          # measured
# Detail 1 on the 10800x7200 raster (read off the rendered page): x 1026-5076, y 4158-6264
DETAIL1_RASTER = (1026, 4158, 5076, 6264)


def _to_raster(box, encoded_w, encoded_h):
    page = Frame("page", PAGE[0], PAGE[1], "PAGE_RASTER_PIXELS")
    enc = Frame("enc", encoded_w, encoded_h, "API_ENCODED_PIXELS", page,
                PAGE[0] / encoded_w, PAGE[1] / encoded_h)
    out = transform_payload({"bbox": box}, enc, page, strict=True)
    x, y, w, h = out["bbox"]
    return x, y, x + w, y + h


def _overlap(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy / float((b[2] - b[0]) * (b[3] - b[1]))


@pytest.mark.parametrize("w,h", [(10800, 7200), (7200, 10800), (7900, 5266), (4000, 1000), (2550, 3300),
                                 (1568, 1045), (900, 700)])
def test_encoded_size_stays_inside_the_model_budget_and_keeps_aspect(w, h):
    ew, eh = model_view_size(w, h)
    assert ew <= MODEL_IMAGE_MAX_EDGE and eh <= MODEL_IMAGE_MAX_EDGE and ew * eh <= MODEL_IMAGE_MAX_PIXELS
    assert abs(ew / eh - w / h) < 0.01
    if max(w, h) <= MODEL_IMAGE_MAX_EDGE and w * h <= MODEL_IMAGE_MAX_PIXELS:
        assert (ew, eh) == (w, h)                         # small images untouched


def test_shrink_matches_model_view_size():
    img = Image.new("RGB", PAGE, "white")
    assert _shrink_if_needed(img).size == model_view_size(*PAGE)


def test_sb3126_detail1_old_frame_reading_misses_the_detail():
    old = _to_raster(DETAIL1_IN_MODEL_FRAME, 7900, 5266)      # boxes read as 7900 px coords
    assert old[2] < 1700 and old[3] < 2000                    # top-left corner
    assert _overlap(old, DETAIL1_RASTER) == 0


def test_sb3126_detail1_in_the_model_frame_covers_the_detail():
    # Same box, now in the frame the model actually answered in.
    fixed = _to_raster(DETAIL1_IN_MODEL_FRAME, *API_FRAME_FOR_7900)
    assert _overlap(fixed, DETAIL1_RASTER) > 0.6
    # With the new encoder the sent image IS that frame (no API rescale).
    ew, eh = model_view_size(*PAGE)
    box = [round(v * ew / API_FRAME_FOR_7900[0]) for v in DETAIL1_IN_MODEL_FRAME]
    assert _overlap(_to_raster(box, ew, eh), DETAIL1_RASTER) > 0.6


def test_boxes_outside_the_encoded_frame_are_rejected():
    ew, eh = model_view_size(*PAGE)
    page = Frame("page", PAGE[0], PAGE[1], "PAGE_RASTER_PIXELS")
    enc = Frame("enc", ew, eh, "API_ENCODED_PIXELS", page, PAGE[0] / ew, PAGE[1] / eh)
    events = []
    out = transform_payload({"bbox": [ew - 10, 10, 200, 50]}, enc, page, strict=True, diagnostics=events)
    assert out["bbox"] is None                                      # overflow is never silently clipped
    assert events and events[0]["unresolved"] == "Box exceeds its declared image frame"
