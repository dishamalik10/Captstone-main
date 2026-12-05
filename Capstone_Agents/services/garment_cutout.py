"""Isolate one garment from a photo of someone wearing it (ENGINEERING_PLAN 4.2b).

SegFormer-B2 Clothes labels each pixel (upper clothes, skirt, pants, dress, shoes, bag,
...). The user's chosen category decides which labels are kept, so a model photo of a
sweater with jeans gives just the sweater for "Top" and just the jeans for "Bottom".
The cut-out is the kept pixels, cropped and centred on white.

Photos without a person (flat lays, hangers) are cut out with ISNet instead, which keeps
"the main object" whatever its type: SegFormer was trained on worn clothes and labels a
flat-lay tee as a dress with holes in it. ISNet runs in a short-lived child process (it
keeps ~2 GB after use). Its cut-out is dropped when it is unsure or disagrees with
SegFormer about how much of the photo is garment: that is how close-ups fail, where the
garment fills the frame and there is no background to remove. A sideways flat lay is
turned upright when the CNN is clearly more confident that way (``upright``).

The person check uses SegFormer's hair/face/arm/leg labels (or the MediaPipe segmenter
when SegFormer isn't installed).

(The earlier MediaPipe cut-out kept every "clothes" pixel, i.e. the whole outfit. It is
removed, not kept as a second path.)
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass
from typing import Callable

import numpy as np
from PIL import Image, ImageFilter

from services import body_analysis
from services.body_analysis import BODY_SKIN, FACE_SKIN, HAIR
from services.garment_segmenter import LABEL, PERSON_LABELS, run_in_child, segmenter

LOGGER = logging.getLogger(__name__)

# This much skin/hair in the frame means a person is present. Measured: a full-length
# photo (face, hands in pockets) 0.86%, flat lays and close-ups of clothes <= 0.02%.
MIN_PERSON_FRACTION = 0.003
MIN_GARMENT_FRACTION = 0.02  # candidates smaller than this are dropped
PADDING = 0.08
WHITE = (255, 255, 255)
CATEGORIES = ("Top", "Bottom", "Dress", "Outerwear", "Footwear", "Accessory")
# A flat-lay cut-out is dropped when ISNet is unsure (alpha between 0.1 and 0.9) on more
# than this share of the photo, or when its garment area and SegFormer's differ by more
# than this share. Measured on 7 real photos: good cut-outs <= 0.10 unsure and <= 0.07
# apart; ruined close-ups 0.44-0.47 unsure or 0.4-0.85 apart.
FLAT_LAY_MAX_UNSURE = 0.2
FLAT_LAY_MAX_DISAGREEMENT = 0.15
# A small island on a plain surround is a print on a close-up, not a garment (a navy tee
# filling the frame gave a cut-out of its print only: 18% of the photo, surround colour
# spread 22). Good cut-outs measured >= 37%; surround spread 19-162. Rejecting a small
# garment on a plain floor only keeps its original photo, as before.
FLAT_LAY_MIN_ISLAND = 0.25
FLAT_LAY_PLAIN_SURROUND = 30.0
ISNET_TIMEOUT_SECONDS = 60
# The CNN's best rotation must beat the photo as it is by this much confidence.
UPRIGHT_MARGIN = 0.2
ROTATIONS = {90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_270}


@dataclass
class Candidate:
    category: str
    label: str           # what the cut-out shows, for the app ("Upper-clothes", "Set", ...)
    fraction: float      # share of the photo it covers
    image: Image.Image


def _options(category: str) -> list[tuple[str, tuple[str, ...]]]:
    """(label, SegFormer labels kept) for each cut-out a category can produce, best first."""
    if category in ("Top", "Outerwear"):
        # Known limitation: a jacket worn over a tee comes out as both.
        return [("Upper-clothes", ("Upper-clothes",))]
    if category == "Bottom":
        return [("Pants", ("Pants",)), ("Skirt", ("Skirt",))]
    if category == "Dress":
        return [("Dress", ("Dress",)), ("Set", ("Upper-clothes", "Skirt")), ("Set", ("Upper-clothes", "Pants"))]
    if category == "Footwear":
        return [("Shoes", ("Left-shoe", "Right-shoe"))]
    if category == "Accessory":
        return [(name, (name,)) for name in ("Bag", "Hat", "Scarf", "Belt", "Sunglasses")]
    return []


def _render(image: Image.Image, keep: np.ndarray) -> Image.Image | None:
    mask = Image.fromarray((keep * 255).astype(np.uint8)).filter(ImageFilter.MedianFilter(5))
    if mask.size != image.size:
        mask = mask.resize(image.size, Image.BILINEAR)
    # Crop to the garment's main body: an opening (erode, then dilate) removes small
    # stray blobs (e.g. a speck near the feet) that would otherwise stretch the crop.
    size = max(5, min(mask.size) // 40) | 1
    bbox = mask.filter(ImageFilter.MinFilter(size)).filter(ImageFilter.MaxFilter(size)).getbbox() or mask.getbbox()
    if bbox is None:
        return None
    canvas = Image.new("RGB", image.size, WHITE)
    canvas.paste(image, mask=mask.filter(ImageFilter.GaussianBlur(1)))  # soft edge
    garment = canvas.crop(bbox)
    pad = int(max(garment.size) * PADDING)
    framed = Image.new("RGB", (garment.width + 2 * pad, garment.height + 2 * pad), WHITE)
    framed.paste(garment, (pad, pad))
    return framed


def candidates(image: Image.Image, labels: np.ndarray, category: str) -> list[Candidate]:
    """Cut-outs for ``category`` from a SegFormer label map, largest first (the first one
    follows the plan's table: e.g. Bottom = Pants or Skirt, whichever is larger;
    Dress = the dress, else an Upper-clothes + Skirt/Pants "set")."""
    image = image.convert("RGB")
    found: list[Candidate] = []
    for label, names in _options(category):
        parts = [labels == LABEL[name] for name in names]
        keep = np.logical_or.reduce(parts)
        fraction = float(keep.mean())
        # A set needs both of its pieces, and is only offered when no dress was found.
        if (label == "Set" and (found or any(part.mean() < MIN_GARMENT_FRACTION for part in parts))) \
                or fraction < MIN_GARMENT_FRACTION:
            continue
        rendered = _render(image, keep)
        if rendered is not None:
            found.append(Candidate(category, label, fraction, rendered))
    if category in ("Bottom", "Accessory"):
        found.sort(key=lambda candidate: candidate.fraction, reverse=True)
    return found


def person_present(image: Image.Image, labels: np.ndarray | None = None) -> bool | None:
    """True/False, or None when no model is installed to tell."""
    if labels is not None:
        return float(np.isin(labels, [LABEL[name] for name in PERSON_LABELS]).mean()) >= MIN_PERSON_FRACTION
    if body_analysis.models_ready():
        try:
            _, mp_segmenter = body_analysis._models.load()
            with body_analysis._models._lock:
                result = mp_segmenter.segment(body_analysis._mp_image(image.convert("RGB")))
            mask = np.asarray(result.category_mask.numpy_view(), dtype=np.uint8)
            return float(np.isin(mask, (HAIR, BODY_SKIN, FACE_SKIN)).mean()) >= MIN_PERSON_FRACTION
        except Exception:  # an optional check must never block an import
            LOGGER.exception("Person check failed")
            return None
    if segmenter.available():
        return person_present(image, segmenter.segment(image))
    return None


def segment(image: Image.Image) -> np.ndarray | None:
    """SegFormer label map, or None if the model isn't installed or fails."""
    if not segmenter.available():
        return None
    try:
        return segmenter.segment(image)
    except Exception:
        LOGGER.exception("Garment segmentation failed; keeping the original photo")
        return None


def _isnet_child(png: bytes, send) -> None:
    try:
        send.send((True, body_analysis.garment_cutter.alpha(Image.open(io.BytesIO(png)))))
    except Exception as exc:  # reported to the parent, which logs it
        send.send((False, f"{type(exc).__name__}: {exc}"))
    finally:
        send.close()


def isnet_alpha(image: Image.Image) -> np.ndarray:
    """ISNet's foreground map (1024x1024, 0..1), computed in a short-lived child process."""
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG")
    return run_in_child(_isnet_child, (buffer.getvalue(),), "Background removal", ISNET_TIMEOUT_SECONDS)


def flat_lay_cutout(image: Image.Image, labels: np.ndarray) -> Image.Image | None:
    """The garment of a photo with no person in it, cropped and centred on white, or None
    when ISNet isn't installed, fails, or its result doesn't look like one garment."""
    if not body_analysis.garment_cutter.available():
        return None
    image = image.convert("RGB")
    try:
        alpha = isnet_alpha(image)
    except Exception:
        LOGGER.exception("Background removal failed; keeping the original photo")
        return None
    garment = float((alpha > 0.5).mean())
    unsure = float(((alpha > 0.1) & (alpha < 0.9)).mean())
    segformer = float((labels != LABEL["Background"]).mean())
    if garment < MIN_GARMENT_FRACTION or unsure > FLAT_LAY_MAX_UNSURE \
            or abs(garment - segformer) > FLAT_LAY_MAX_DISAGREEMENT:
        return None
    if garment < FLAT_LAY_MIN_ISLAND and _surround_spread(image, alpha > 0.5) < FLAT_LAY_PLAIN_SURROUND:
        return None
    return _render(image, alpha > 0.5)


def _surround_spread(image: Image.Image, keep: np.ndarray) -> float:
    """How varied the colour just outside the kept region is: the median distance (summed
    over RGB, 0-255 each) from the median colour of a band ~2% of the photo wide."""
    size = keep.shape[1], keep.shape[0]
    mask = Image.fromarray((keep * 255).astype(np.uint8))
    band = (np.asarray(mask.filter(ImageFilter.MaxFilter(41))) > 0) & ~keep
    if not band.any():
        return float("inf")
    pixels = np.asarray(image.convert("RGB").resize(size), dtype=np.float32)[band]
    return float(np.median(np.abs(pixels - np.median(pixels, axis=0)).sum(axis=1)))


def rotate(image: Image.Image, degrees: int) -> Image.Image:
    """``image`` turned ``degrees`` (0/90/180/270) anticlockwise, losslessly."""
    return image.transpose(ROTATIONS[degrees]) if degrees in ROTATIONS else image


def upright(image: Image.Image, confidence: Callable[[Image.Image], float]) -> int:
    """How far (0, 90 or 270 degrees anticlockwise) to turn a flat-lay photo so the CNN
    sees it upright. ``confidence`` is the CNN's top product-type confidence. A turn is
    taken only when it beats the photo as it is by UPRIGHT_MARGIN, so upright photos stay
    as they are. Measured: a sideways tee went from "Jumpsuit" 0.26 to "T-shirt" 0.97."""
    scores = {degrees: confidence(rotate(image, degrees)) for degrees in (0, 90, 270)}
    best = max(scores, key=scores.get)
    return best if scores[best] - scores[0] >= UPRIGHT_MARGIN else 0


def flat_lay(image: Image.Image, labels: np.ndarray,
             confidence: Callable[[Image.Image], float] | None = None) -> tuple[int, Image.Image, Image.Image | None]:
    """For a photo with no person in it: (degrees turned, the photo, its cut-out or None),
    both turned upright when ``confidence`` is given."""
    image = image.convert("RGB")
    cut = flat_lay_cutout(image, labels)
    degrees = upright(cut if cut is not None else image, confidence) if confidence else 0
    return degrees, rotate(image, degrees), (rotate(cut, degrees) if cut is not None else None)


def cutout_garment(image: Image.Image, category: str | None = None,
                   confidence: Callable[[Image.Image], float] | None = None) -> Image.Image | None:
    """The best cut-out of ``category`` when a person is wearing it; for a photo with no
    person, the flat-lay cut-out (turned upright when ``confidence`` is given). None means
    use the photo as it is. Without a category the largest top, bottom or dress is used."""
    image = image.convert("RGB")
    labels = segment(image)
    if labels is None:
        return None
    if not person_present(image, labels):
        return flat_lay(image, labels, confidence)[2]
    if category:
        found = candidates(image, labels, category)
    else:
        found = sorted((c for cat in ("Top", "Bottom", "Dress") for c in candidates(image, labels, cat)),
                       key=lambda candidate: candidate.fraction, reverse=True)
    return found[0].image if found else None


# -- target category from the shop page (LQ1) -------------------------------------------
_CATEGORY_WORDS = [
    ("Dress", r"dress(es)?|gown|jumpsuit|playsuit|romper|saree|sari|lehenga|anarkali|co-?ord"),
    ("Outerwear", r"jacket|(?:over|rain|top)?coat|blazer|parka|puffer|gilet|windbreaker|trench|overshirt|shacket"),
    ("Footwear", r"shoes?|sneakers?|trainers?|boots?|sandals?|heels|loafers?|flip-?flops|mules|slippers|juttis?"),
    ("Accessory", r"bag|handbag|tote|backpack|clutch|wallet|hat|cap|beanie|scarf|stole|dupatta|belt|sunglasses|watch|jewell?ery|necklace|earrings?"),
    ("Bottom", r"jeans|trousers?|pants|chinos|joggers|leggings|shorts|skirts?|culottes|palazzos?|salwar|cargos?"),
    ("Top", r"t-?shirts?|tees?|shirts?|tops?|blouses?|sweaters?|jumpers?|hoodies?|sweatshirts?|cardigans?|kurtas?|kurtis?|tanks?|camis?|polos?|pullovers?|tunics?"),
]


def infer_category(*texts: str | None) -> str | None:
    """A category from the product title, JSON-LD category and breadcrumbs, or None.
    The last matching word before any "with ..." wins within a text ("dress shirt" is a
    shirt, "shirt dress" a dress), and earlier texts (the title) win over later ones."""
    for text in texts:
        if not text:
            continue
        lowered = text.lower()
        main = re.split(r"\s+with\s+", lowered)[0]  # "kurta with palazzo" is a kurta
        for part in (main, lowered):
            best: tuple[int, str] | None = None
            for category, pattern in _CATEGORY_WORDS:
                for match in re.finditer(rf"\b(?:{pattern})\b", part):
                    if best is None or match.start() > best[0]:
                        best = (match.start(), category)
            if best:
                return best[1]
    return None
