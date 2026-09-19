"""Internal axis-aligned image frames. Boxes are xyxy; public model boxes are xywh.

Transforms map CHILD -> PARENT: x_parent = x * scale_x + offset_x.
No rotation, guessed DPI, identity inference, or implicit clamping is performed.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional
import copy
import json
import math


@dataclass(frozen=True)
class Frame:
    frame_id: str
    width: float
    height: float
    space: str = 'CALLER_PIXELS'
    parent: Optional['Frame'] = None
    scale_x: float = 1.0
    scale_y: float = 1.0
    offset_x: float = 0.0
    offset_y: float = 0.0
    source: str = ''

    def __post_init__(self):
        nums = (self.width, self.height, self.scale_x, self.scale_y, self.offset_x, self.offset_y)
        if not all(math.isfinite(v) for v in nums) or min(nums[:4]) <= 0:
            raise ValueError('Invalid frame dimensions/transform')

    def ancestor(self, space):
        f = self
        while f is not None:
            if f.space == space:
                return f
            f = f.parent
        return None

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, raw):
        d = dict(raw)
        if d.get('parent'):
            d['parent'] = cls.from_dict(d['parent'])
        return cls(**d)


@dataclass(frozen=True)
class Box:
    xyxy: tuple[float, float, float, float]
    frame: Frame
    source_id: str = ''

    def __post_init__(self):
        x0, y0, x1, y1 = self.xyxy
        if not all(math.isfinite(v) for v in self.xyxy) or x1 <= x0 or y1 <= y0:
            raise ValueError('Invalid/nonpositive box')

    @classmethod
    def from_xywh(cls, values, frame, source_id=''):
        x, y, w, h = map(float, values)
        return cls((x, y, x + w, y + h), frame, source_id)

    def xywh(self):
        x0, y0, x1, y1 = self.xyxy
        return [x0, y0, x1 - x0, y1 - y0]

    def to_parent(self):
        f = self.frame
        if f.parent is None:
            raise ValueError('Frame has no parent')
        x0, y0, x1, y1 = self.xyxy
        return Box((x0*f.scale_x+f.offset_x, y0*f.scale_y+f.offset_y,
                    x1*f.scale_x+f.offset_x, y1*f.scale_y+f.offset_y), f.parent, self.source_id)

    def convert(self, target):
        # Compose through a common ancestor; a shared name alone is not enough.
        ancestors = {}
        b = self
        while True:
            ancestors[b.frame.frame_id] = b
            if b.frame.parent is None:
                break
            b = b.to_parent()
        descent = []
        f = target
        while f.frame_id not in ancestors or ancestors[f.frame_id].frame != f:
            if f.parent is None:
                raise ValueError('Unrelated coordinate frames')
            descent.append(f)
            f = f.parent
        b = ancestors[f.frame_id]
        for child in reversed(descent):
            x0, y0, x1, y1 = b.xyxy
            b = Box(((x0-child.offset_x)/child.scale_x, (y0-child.offset_y)/child.scale_y,
                     (x1-child.offset_x)/child.scale_x, (y1-child.offset_y)/child.scale_y),
                    child, self.source_id)
        return b

    def to_page(self):
        page = self.frame.ancestor('PAGE_RASTER_PIXELS')
        if page is None:
            raise ValueError('No known page raster frame')
        return self.convert(page)

    def clipped(self):
        x0, y0, x1, y1 = self.xyxy
        return Box((max(0, x0), max(0, y0), min(self.frame.width, x1),
                    min(self.frame.height, y1)), self.frame, self.source_id)

    def require_in_bounds(self):
        x0, y0, x1, y1 = self.xyxy
        if x0 < 0 or y0 < 0 or x1 > self.frame.width or y1 > self.frame.height:
            raise ValueError('Box exceeds its declared image frame')
        return self


def page_frame(page, width, height, pdf_width=0, pdf_height=0, source='', aligned=True):
    pdf = Frame(f'page_{page}:pdf', pdf_width, pdf_height, 'PAGE_PDF_POINTS', source=source) \
        if aligned and pdf_width > 0 and pdf_height > 0 else None
    return Frame(f'page_{page}:raster', width, height, 'PAGE_RASTER_PIXELS', pdf,
                 pdf_width/width if pdf else 1, pdf_height/height if pdf else 1, source=source)


def image_frame(image):
    f = image.info.get('_coordinate_frame')
    if isinstance(f, Frame):
        if (f.width, f.height) != image.size:
            raise ValueError('Image size disagrees with attached frame')
        return f
    return Frame('caller', *image.size)


def bind_image(image, frame):
    if image.size != (frame.width, frame.height):
        raise ValueError('Image/frame size mismatch')
    image.info['_coordinate_frame'] = frame
    return image


def crop_image(image, xyxy, frame_id, space):
    parent = image_frame(image)
    # Pillow's integer crop rectangle is the authority for image origin/extent.
    box = Box(tuple(map(float, xyxy)), parent).clipped()
    rect = tuple(int(v) for v in box.xyxy)
    crop = image.crop(rect)
    frame = Frame(frame_id, *crop.size, space, parent, offset_x=rect[0], offset_y=rect[1],
                  source=frame_id)
    return bind_image(crop, frame)


def resize_image(image, size, frame_id, space='API_ENCODED_PIXELS'):
    from PIL import Image
    parent = image_frame(image)
    resized = image.resize(size, Image.Resampling.LANCZOS)
    return bind_image(resized, Frame(frame_id, *size, space, parent,
                                     parent.width/size[0], parent.height/size[1], source=frame_id))


def save_frame(path, frame):
    Path(str(path) + '.frame.json').write_text(json.dumps(frame.to_dict(), indent=2))


def load_frame(path):
    p = Path(str(path) + '.frame.json')
    return Frame.from_dict(json.loads(p.read_text())) if p.exists() else None


def words_in_frame(words, target):
    """PDF/OCR word xyxy -> target pixels, clipping only at that image boundary.

    Unlocatable words are excluded from geometric consumers; original words are
    retained by the caller. Source text/confidence and source-frame boxes survive.
    """
    out = []
    page = target.ancestor('PAGE_RASTER_PIXELS')
    pdf = target.ancestor('PAGE_PDF_POINTS')
    for word in words or []:
        source = str(word.get('source') or '')
        declared = word.get('bbox_frame')
        if declared:
            candidates = [target, page, pdf]
            frame = next((f for f in candidates if f and f.frame_id == declared), None)
        elif word.get('bbox_space') == 'pixel' or source in {'ocr', 'surya'}:
            frame = page
        elif source in {'pdf', 'pdfplumber'}:
            frame = pdf
        else:
            frame = None
        if frame is None:
            continue
        try:
            original = Box(tuple(map(float, word['bbox'])), frame, str(word.get('text', '')))
            b = original.convert(target).clipped()
        except (ValueError, TypeError, KeyError):
            continue
        w = dict(word)
        w['bbox'] = list(b.xyxy)
        w['bbox_space'] = 'pixel'
        w['bbox_frame'] = target.frame_id
        w.setdefault('bbox_source', {'frame': frame.to_dict(), 'xyxy': list(original.xyxy)})
        out.append(w)
    return out


# Explicit external contracts. Never infer xywh versus xyxy from list length.
_XYWH_FIELDS = {'bbox', 'row_bbox', 'bbox_xywh'}


def transform_payload(payload, source, target, *, strict=False, diagnostics=None):
    """Copy and transform known model/evidence box fields, preserving semantics.

    Model boundary: reject ALL overflow rather than guessing an allowed margin.
    Crop-context projection: clip at the target boundary. Invalid boxes become
    null with internal unresolved provenance; no replacement box is synthesized.
    """
    out = copy.deepcopy(payload)
    events = diagnostics if diagnostics is not None else []
    def walk(obj, pointer=''):
        if isinstance(obj, list):
            for i, value in enumerate(obj):
                walk(value, f'{pointer}/{i}')
        elif isinstance(obj, dict):
            for key, value in list(obj.items()):
                if key.startswith('_coordinate'):
                    continue
                if key in _XYWH_FIELDS and value is not None:
                    event = {'pointer': f'{pointer}/{key}', 'input': value,
                             'convention': 'xywh', 'source_frame': source.to_dict(),
                             'target_frame': target.frame_id}
                    try:
                        values = [value[k] for k in ('x', 'y', 'w', 'h')] if isinstance(value, dict) else value
                        b = Box.from_xywh(values, source, pointer)
                        if strict:
                            b.require_in_bounds()
                        converted = b.convert(target)
                        if not strict:
                            converted = converted.clipped()
                        vals = converted.xywh()
                        obj[key] = dict(zip(('x','y','w','h'), vals)) if isinstance(value, dict) else vals
                        event['output'] = vals
                        try:
                            event['page_xyxy'] = list(converted.to_page().xyxy)
                        except ValueError:
                            event['page_unresolved'] = True
                    except (ValueError, TypeError, KeyError, OverflowError) as exc:
                        obj[key] = None
                        event['unresolved'] = str(exc)
                    obj.setdefault('_coordinate_provenance', []).append(event)
                    events.append(event)
                else:
                    walk(value, f'{pointer}/{key}')
    walk(out)
    return out


def structure_context_in_frame(structures, source, target):
    out = []
    for struct in structures:
        bbox = getattr(struct, 'bbox_xywh', None)
        if bbox is None:
            out.append(struct)  # retain nonspatial context; do not invent a box
            continue
        try:
            local = Box.from_xywh(bbox, source).convert(target).clipped()
        except ValueError:
            continue  # physically outside this crop
        out.append(struct.model_copy(update={'bbox_xywh': tuple(local.xywh())}))
    return out
