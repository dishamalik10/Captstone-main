from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from settings import settings


OUTERWEAR = {
    "Blazer", "Coat", "Jacket", "Outdoor Waistcoat", "Parka", "Vest jacket",
}
DRESSES = {"Dress", "Dungarees", "Garment Set", "Jumpsuit/Playsuit"}
BOTTOMS = {
    "Bikini bottom", "Leggings/Tights", "Outdoor trousers", "Shorts",
    "Skirt", "Swimwear bottom", "Trousers", "Underwear bottom",
}
FOOTWEAR_HINTS = {"Boots", "Flat shoe", "Heels", "Other shoe", "Sandals", "Slippers", "Sneakers"}
ACCESSORY_HINTS = {
    "Bag", "Backpack", "Belt", "Cap/peaked", "Earring", "Gloves",
    "Hair clip", "Hair string", "Hat/beanie", "Necklace", "Ring", "Scarf",
    "Sunglasses", "Tie", "Umbrella", "Wallet", "Watch",
}


FOOTWEAR_NAMES = FOOTWEAR_HINTS | {
    "Ballerinas", "Bootie", "Flat shoes", "Flip flop", "Heeled sandals",
    "Moccasins", "Pumps", "Wedge", "Shoes", "Loafers", "Trainers",
}
TOP_NAMES = {
    "Blouse", "Bodysuit", "Cardigan", "Hoodie", "Polo shirt", "Shirt",
    "Sweater", "T-shirt", "Top", "Vest top", "Tank top", "Sweatshirt", "Tunic",
}
# Everyday names people type when renaming a garment in the app.
EXTRA_NAMES = {
    "jeans": "Bottom", "pants": "Bottom", "trouser": "Bottom", "leggings": "Bottom",
    "jumpsuit": "Dress", "playsuit": "Dress", "gown": "Dress", "saree": "Dress",
    "kurta": "Top", "tee": "Top", "jumper": "Top", "crop top": "Top",
    "shrug": "Outerwear", "overcoat": "Outerwear", "trench": "Outerwear",
    # Indian wear (a lehenga or sherwani set is a complete outfit with its bottom).
    "sari": "Dress", "lehenga": "Dress", "lehnga": "Dress", "lehenga choli": "Dress",
    "anarkali": "Dress", "salwar suit": "Dress", "salwar kameez": "Dress",
    "kurti": "Top", "choli": "Top", "sherwani": "Top", "pathani": "Top",
    "nehru jacket": "Outerwear", "bandhgala": "Outerwear", "jodhpuri": "Outerwear",
    "churidar": "Bottom", "salwar": "Bottom", "dhoti": "Bottom", "pyjama": "Bottom",
    "pajama": "Bottom", "palazzo": "Bottom", "sharara": "Bottom", "gharara": "Bottom",
    "mojari": "Footwear", "mojaris": "Footwear", "jutti": "Footwear", "juttis": "Footwear",
    "kolhapuri": "Footwear", "kolhapuris": "Footwear", "dupatta": "Accessory",
}


# Indian wear the photo classifier has no label for (its labels come from a Western
# catalogue, so a kurta comes out as "Dress"). A shop title naming one of these wins.
# Most specific first; only the part of the title before " with " counts ("Kurta with
# Pyjamas" is a kurta).
_TITLE_TYPES: tuple[tuple[re.Pattern[str], str, str], ...] = tuple(
    (re.compile(rf"\b(?:{pattern})\b"), name, category) for pattern, name, category in (
        (r"lehe?n?gas?(?: cholis?)?|lehngas?|chaniya cholis?", "Lehenga", "Dress"),
        (r"sarees?|saris?", "Saree", "Dress"),
        (r"anarkalis?", "Anarkali", "Dress"),
        (r"salwar (?:suits?|kameez)", "Salwar suit", "Dress"),
        (r"sherwanis?", "Sherwani", "Top"),
        (r"nehru jackets?|modi jackets?", "Nehru jacket", "Outerwear"),
        (r"bandhgalas?|jodhpuris?", "Bandhgala", "Outerwear"),
        (r"pathani(?: suits?)?", "Pathani", "Top"),
        (r"kurtis?", "Kurti", "Top"),
        (r"kurtas?(?: sets?)?", "Kurta", "Top"),
        (r"shararas?", "Sharara", "Bottom"),
        (r"ghararas?", "Gharara", "Bottom"),
        (r"churidars?", "Churidar", "Bottom"),
        (r"dhotis?(?: pants)?", "Dhoti", "Bottom"),
        (r"salwars?", "Salwar", "Bottom"),
        (r"mojaris?|mojris?", "Mojari", "Footwear"),
        (r"juttis?|jootis?", "Jutti", "Footwear"),
        (r"kolhapuris?", "Kolhapuri", "Footwear"),
    )
)


def garment_type_from_title(title: str | None) -> tuple[str, str] | None:
    """(type name, category) when a shop title names Indian wear, else None."""
    if not title:
        return None
    main = re.split(r"\s+with\s+", title.lower())[0]
    for pattern, name, category in _TITLE_TYPES:
        if pattern.search(main):
            return name, category
    return None


def category_for_name(name: str | None) -> str | None:
    """Category implied by a garment type name, or None when the name is not a known type.

    Used when a user renames an item: "Skirt" must make it a Bottom even if the
    CNN first filed the photo under Footwear.
    """
    if not name:
        return None
    key = name.strip().lower()
    for names, category in (
        (OUTERWEAR, "Outerwear"), (DRESSES, "Dress"), (BOTTOMS, "Bottom"),
        (FOOTWEAR_NAMES, "Footwear"), (ACCESSORY_HINTS, "Accessory"), (TOP_NAMES, "Top"),
    ):
        if key in {n.lower() for n in names}:
            return category
    if key in EXTRA_NAMES:
        return EXTRA_NAMES[key]
    if "dress" in key:
        return "Dress"
    if key.rstrip("s") in {"skirt", "short", "trouser", "jean", "pant", "legging"}:
        return "Bottom"
    if key.rstrip("s") in {"blazer", "coat", "jacket"}:
        return "Outerwear"
    return None


def map_category(product_type: str, garment_group: str) -> str:
    if product_type in OUTERWEAR:
        return "Outerwear"
    if product_type in DRESSES or "dress" in product_type.lower():
        return "Dress"
    if product_type in BOTTOMS:
        return "Bottom"
    if product_type in FOOTWEAR_HINTS or garment_group == "Shoes":
        return "Footwear"
    if product_type in ACCESSORY_HINTS or garment_group in {"Accessories", "Bags", "Items and Equipments"}:
        return "Accessory"
    if garment_group in {"Garment Lower body", "Skirts"}:
        return "Bottom"
    return "Top"


class VisionService:
    def __init__(self) -> None:
        self._model: Any = None
        self._lock = threading.Lock()
        self.metadata = json.loads(settings.metadata_path.read_text(encoding="utf-8"))
        self.image_size = int(self.metadata["image_size"])

    def _load_model(self) -> Any:
        """Load the CNN with an extra output: the 512-d garment embedding."""
        if self._model is None:
            with self._lock:
                if self._model is None:
                    import tensorflow as tf
                    from ml.outfit_compat import EMBEDDING_LAYER

                    base = tf.keras.models.load_model(
                        settings.model_path,
                        compile=False,
                    )
                    self._output_names = ["embedding", "color_group", "garment_group", "product_type"]
                    self._model = tf.keras.Model(
                        base.input,
                        [base.get_layer(EMBEDDING_LAYER).output, *base.outputs],
                    )
        return self._model

    def load(self) -> None:
        """Load the CNN now (startup) instead of on the first upload."""
        self._load_model()

    def _open(self, image_path: Path) -> Image.Image:
        image = Image.open(image_path)
        # Phone photos are often stored sideways with an EXIF rotation tag.
        image = ImageOps.exif_transpose(image)
        return image.convert("RGB")

    def _batch(self, image: Image.Image) -> np.ndarray:
        image = image.resize((self.image_size, self.image_size), Image.Resampling.LANCZOS)
        return np.expand_dims(np.asarray(image, dtype=np.float32), axis=0)

    def _run(self, image: Image.Image) -> dict[str, np.ndarray]:
        raw = self._load_model().predict(self._batch(image), verbose=0)
        return {name: np.asarray(values)[0] for name, values in zip(self._output_names, raw, strict=True)}

    def embed(self, image_path: Path) -> list[float]:
        """512-d visual embedding used by the outfit-compatibility model."""
        return self._run(self._open(image_path))["embedding"].astype(float).tolist()

    def _decode(self, probabilities: np.ndarray, target: str) -> dict[str, Any]:
        labels = self.metadata["targets"][target]
        indexes = np.argsort(probabilities)[-3:][::-1]
        choices = [
            {"label": labels[int(index)], "confidence": float(probabilities[index])}
            for index in indexes
        ]
        return {
            "label": choices[0]["label"],
            "confidence": choices[0]["confidence"],
            "top_3": choices,
        }

    def type_confidence(self, image: Image.Image) -> float:
        """The CNN's top product-type confidence for an image in memory (used to find which
        way up a flat-lay photo is)."""
        return float(self._run(image.convert("RGB"))["product_type"].max())

    def predict(self, image_path: Path) -> dict[str, Any]:
        image = self._open(image_path)
        # A center crop supplies a rough pixel sample alongside the model's
        # garment color class; it is not a segmentation mask or exact garment color.
        width, height = image.size
        crop = image.crop((width // 4, height // 4, width * 3 // 4, height * 3 // 4))
        sample = np.asarray(crop.resize((32, 32), Image.Resampling.BILINEAR), dtype=np.uint8)
        median_rgb = np.median(sample.reshape(-1, 3), axis=0).round().astype(int).tolist()
        color_sample = {
            "rgb": median_rgb,
            "hex": "#" + "".join(f"{channel:02X}" for channel in median_rgb),
            "method": "median_center_crop_approximation",
            "note": "Approximate image color; background and lighting are not segmented or corrected.",
        }
        outputs = self._run(image)
        predictions: dict[str, Any] = {
            name: self._decode(outputs[name], name)
            for name in ("color_group", "garment_group", "product_type")
        }
        predictions["embedding"] = outputs["embedding"].astype(float).tolist()
        predictions["category"] = map_category(
            predictions["product_type"]["label"],
            predictions["garment_group"]["label"],
        )
        predictions["color_sample"] = color_sample
        return predictions


vision_service = VisionService()
