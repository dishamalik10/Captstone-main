"""Occasion, dress-for and weather rules for the stylist chat.

The chat used to match occasions by substring ("update" counted as a date), knew no Indian
occasions, and ignored who the user dresses as. This module holds the explicit rules:

- ``detect_occasion``: the occasion a message names, by whole word, most specific first.
- ``dress_for``: "women", "men" or "all", from the message ("for my husband") or the profile.
- ``ideal_look``: the classic outfit for an occasion and dress-for, with colours, shoes,
  what to avoid, and a weather note. The chat states it when the wardrobe has nothing
  suitable, instead of offering jeans and a t-shirt for Diwali.
- ``garment_dress_for`` / ``is_ethnic``: garment-type facts used to filter and score outfits.

All rules are authored heuristics, not trend data.
"""
from __future__ import annotations

import re
from typing import Any

DRESS_FOR_VALUES = ("women", "men", "all")

# Most specific first: "wedding reception" is a reception, "diwali party" is Diwali.
_OCCASION_PATTERNS: tuple[tuple[str, str], ...] = (
    ("haldi", r"haldi"),
    ("mehendi", r"mehe?ndi|mehandi|henna night"),
    ("sangeet", r"sangeet|sangit"),
    ("reception", r"(?:wedding )?reception"),
    ("engagement", r"engagement|roka|ring ceremony"),
    ("diwali", r"diwali|deepavali|dhanteras|bhai dooj"),
    ("navratri", r"navratri|navaratri|garba|dandiya|durga puja|dussehra"),
    ("eid", r"eid|ramzan|ramadan"),
    ("holi", r"holi"),
    ("puja", r"puja|pooja|havan|temple|gurudwara|griha pravesh"),
    ("karwa chauth", r"karwa ?chauth|karva ?chauth|teej"),
    ("rakhi", r"rakhi|raksha ?bandhan"),
    ("wedding", r"wedding|shaadi|shadi|marriage|vivah|nikah|baraat"),
    ("interview", r"interview"),
    ("meeting", r"meeting|presentation|conference|client"),
    ("date", r"date|date night|dinner date|anniversary|romantic dinner"),
    ("party", r"party|clubbing|club|night out|birthday|cocktail"),
    ("office", r"office|(?:for|to|at) work|workplace|work ?wear"),
    ("college", r"college|class|campus|university|school"),
    ("travel", r"travel|trip|flight|airport|vacation|holiday"),
    ("brunch", r"brunch|lunch|cafe|coffee"),
    ("gym", r"gym|workout|run|running|yoga"),
    ("formal", r"formal|black tie|gala"),
    ("festival", r"festival|concert|gig"),
    ("smart casual", r"smart casual"),
    ("casual", r"casual|everyday|weekend|chill"),
)
_OCCASION_RES = tuple((name, re.compile(rf"\b(?:{pattern})\b")) for name, pattern in _OCCASION_PATTERNS)

INDIAN_WEDDING = {"wedding", "reception", "engagement", "sangeet", "mehendi", "haldi"}
FESTIVE = {"diwali", "navratri", "eid", "puja", "karwa chauth", "rakhi"}
# Occasions where traditional Indian wear is the expected choice.
ETHNIC_OCCASIONS = INDIAN_WEDDING | FESTIVE

# Occasion -> scoring group in recommendation_service.occasion_score.
SCORING_OCCASION = {
    **{name: "wedding" for name in INDIAN_WEDDING},
    **{name: "festive" for name in FESTIVE},
    "holi": "casual",
    "brunch": "casual",
    "gym": "gym",
}


def detect_occasion(text: str) -> str | None:
    """The occasion a message names (whole words only), or None."""
    lowered = " ".join(re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split())
    # "smart casual" must win over plain "casual".
    if re.search(r"\bsmart casual\b", lowered):
        return "smart casual"
    for name, pattern in _OCCASION_RES:
        if pattern.search(lowered):
            return name
    return None


_FOR_WOMEN = re.compile(
    r"\bfor (?:a |my )?(?:women|woman|female|girl|girls|ladies|lady|wife|girlfriend|gf|sister|mom|mother|her)\b"
    r"|\bi(?: am|'m) (?:a )?(?:woman|girl|female|lady)\b|\bwomens?wear\b|\bas a (?:woman|girl)\b"
    r"|\b(?:ladki|ladkiyon|ladkiyo|aurat|didi|behen|bahu)\b"
)
_FOR_MEN = re.compile(
    r"\bfor (?:a |my )?(?:men|man|male|guy|guys|boy|boys|gents|husband|boyfriend|bf|brother|dad|father|him)\b"
    r"|\bi(?: am|'m) (?:a )?(?:man|guy|boy|male)\b|\bmens?wear\b|\bas a (?:man|guy)\b"
    r"|\b(?:ladka|ladke|ladko|ladkon|mard|bhai|bhaiya|jiju|dulha)\b"
)


def dress_for(message: str, profile_value: str | None) -> str:
    """Who to dress: a hint in the message wins over the profile; "all" when unknown."""
    lowered = message.lower()
    women, men = bool(_FOR_WOMEN.search(lowered)), bool(_FOR_MEN.search(lowered))
    if women != men:
        return "women" if women else "men"
    return profile_value if profile_value in DRESS_FOR_VALUES else "all"


# Garment words that are traditionally worn by one side only (used to filter the user's own
# outfits, never to judge the user). Everything else counts as for anyone.
_WOMEN_ONLY = re.compile(
    r"\b(lehe?n?ga|lehnga|saree|sari|anarkali|sharara|gharara|kurti|choli|salwar|dupatta|"
    r"dress|gown|skirt|blouse|bodysuit|heels?|pumps|heeled|ballerinas|wedge|crop top|camisole|"
    r"jumpsuit|playsuit)\b"
)
_MEN_ONLY = re.compile(r"\b(sherwani|bandhgala|jodhpuri|dhoti|tuxedo|necktie|tie|pathani)\b")
_ETHNIC = re.compile(
    r"\b(kurta|kurti|sherwani|bandhgala|jodhpuri|nehru|pathani|lehe?n?ga|lehnga|saree|sari|anarkali|"
    r"sharara|gharara|choli|salwar|churidar|dhoti|pyjama|pajama|dupatta|mojari|mojri|jutti|juttis|"
    r"kolhapuri|ethnic|indo.?western|traditional|festive)\b"
)


# Occasions where a tailored layer (blazer or coat) is the expected finish.
TAILORED_OCCASIONS = {"interview", "meeting", "formal"}
_TAILORED_LAYER = re.compile(r"\b(blazers?|coats?|overcoats?|suits?|suit jacket|waistcoats?|bandhgala|jodhpuri)\b")


def is_tailored_layer(item: dict[str, Any]) -> bool:
    """A blazer, coat or suit jacket (not a casual jacket or hoodie)."""
    return item.get("category") == "Outerwear" and bool(
        _TAILORED_LAYER.search(str(item.get("subcategory") or "").lower()))


def has_shirt(items: list[dict[str, Any]]) -> bool:
    return any(item.get("category") == "Top" and re.search(r"\b(shirt|blouse)\b", str(item.get("subcategory") or "").lower())
               and not re.search(r"t-?shirt|sweatshirt", str(item.get("subcategory") or "").lower())
               for item in items)


def has_blazer(items: list[dict[str, Any]]) -> bool:
    return any(item.get("category") == "Outerwear" and re.search(r"\b(blazer|suit)", str(item.get("subcategory") or "").lower())
               for item in items)


def _item_text(item: dict[str, Any]) -> str:
    tags = item.get("style_tags") or []
    if isinstance(tags, str):
        tags = [tags]
    return f"{item.get('subcategory') or ''} {item.get('garment_group') or ''} {' '.join(map(str, tags))}".lower()


def garment_dress_for(item: dict[str, Any]) -> str:
    """"women", "men" or "all" for one garment, from its type name."""
    text = f"{item.get('subcategory') or ''} {item.get('garment_group') or ''}".lower()
    if _WOMEN_ONLY.search(text):
        return "women"
    if _MEN_ONLY.search(text):
        return "men"
    return "all"


def is_ethnic(item: dict[str, Any]) -> bool:
    return bool(_ETHNIC.search(_item_text(item)))


def suits_dress_for(items: list[dict[str, Any]], who: str) -> bool:
    """True when no garment in the outfit is traditionally for the other side."""
    if who == "all":
        return True
    other = "men" if who == "women" else "women"
    return all(garment_dress_for(item) != other for item in items)


# The classic look per occasion: (women, men). Each entry: outfit, colours, shoes, avoid.
_LOOKS: dict[str, tuple[dict[str, str], dict[str, str]]] = {
    "diwali": (
        {"outfit": "a silk or georgette lehenga choli, a saree, or an anarkali or sharara suit with a dupatta",
         "colours": "rich festive tones: maroon, red, gold, royal blue, emerald, mustard or magenta",
         "shoes": "embellished juttis or block heels, with jhumkas and bangles",
         "avoid": "very casual pieces like denim or sneakers"},
        {"outfit": "a silk or cotton-silk kurta with churidar or straight pyjama, ideally with a Nehru jacket",
         "colours": "rich festive tones: maroon, mustard, deep blue, bottle green, ivory with gold, "
                    "or black with gold or mirror work",
         "shoes": "mojaris or kolhapuris",
         "avoid": "t-shirts, jeans and sneakers"},
    ),
    "navratri": (
        {"outfit": "a flared chaniya choli or a mirror-work lehenga you can dance in, with a dupatta",
         "colours": "bright colours, ideally the colour of the day, with mirror or thread work",
         "shoes": "flat juttis or kolhapuris (you will be dancing garba), oxidised jewellery",
         "avoid": "heavy heels and tight hems that make dancing hard"},
        {"outfit": "a short or kediyu-style kurta with dhoti pants or churidar",
         "colours": "bright colours with mirror or block-print work",
         "shoes": "mojaris or kolhapuris",
         "avoid": "jeans and stiff formal shoes"},
    ),
    "eid": (
        {"outfit": "an elegant anarkali, sharara or gharara suit, or a salwar kameez, with a dupatta",
         "colours": "white, pastels such as mint, powder blue or blush, or emerald green",
         "shoes": "juttis or embellished flats",
         "avoid": "very revealing cuts"},
        {"outfit": "a crisp pathani suit or a long kurta with pyjama, optionally a Nehru jacket",
         "colours": "white, ivory, pastels or deep green",
         "shoes": "mojaris or neat leather sandals",
         "avoid": "t-shirts and shorts"},
    ),
    "puja": (
        {"outfit": "a cotton or silk saree, or a simple salwar suit or kurti with a dupatta",
         "colours": "auspicious colours: yellow, red, orange, white or green",
         "shoes": "easy slip-on flats (you will often remove them)",
         "avoid": "black, short or revealing outfits"},
        {"outfit": "a cotton kurta with pyjama or dhoti",
         "colours": "white, cream, yellow or saffron",
         "shoes": "slip-on kolhapuris or sandals",
         "avoid": "black, shorts and t-shirts"},
    ),
    "karwa chauth": (
        {"outfit": "a red or bridal-toned saree or lehenga, or a festive anarkali",
         "colours": "red, maroon, pink, orange or gold",
         "shoes": "juttis or heels, with bangles and a bindi",
         "avoid": "black and white"},
        {"outfit": "a festive kurta with churidar or pyjama",
         "colours": "maroon, cream or a shade that complements your partner",
         "shoes": "mojaris",
         "avoid": "casual western wear"},
    ),
    "rakhi": (
        {"outfit": "a light kurti or salwar suit, or a simple cotton saree",
         "colours": "cheerful brights or pastels",
         "shoes": "juttis or flats",
         "avoid": "heavy bridal pieces"},
        {"outfit": "a cotton or linen kurta with pyjama or jeans",
         "colours": "pastels or cheerful brights",
         "shoes": "kolhapuris or loafers",
         "avoid": "a plain t-shirt"},
    ),
    "wedding": (
        {"outfit": "a heavy lehenga choli or a silk saree (Banarasi or Kanjeevaram), or a heavy anarkali",
         "colours": "jewel tones: emerald, royal blue, wine, mustard, or pastels for a day wedding",
         "shoes": "embellished heels or juttis, with statement earrings and a potli bag",
         "avoid": "bridal red (it is the bride's colour), all-white, all-black and casual western wear"},
        {"outfit": "a sherwani with churidar, a bandhgala suit, or a silk kurta with a Nehru jacket",
         "colours": "ivory, beige, gold, maroon, navy or bottle green",
         "shoes": "mojaris, or polished loafers with a bandhgala",
         "avoid": "all-white, all-black, jeans and sneakers"},
    ),
    "reception": (
        {"outfit": "a shimmer or embellished saree, an indo-western gown, or a light lehenga",
         "colours": "deep evening tones, metallics, or soft pastels",
         "shoes": "heels, with a clutch and statement earrings",
         "avoid": "outshining the couple in heavy bridal red"},
        {"outfit": "a well-cut suit or tuxedo, or a bandhgala",
         "colours": "navy, charcoal, black or deep wine",
         "shoes": "polished oxfords or loafers",
         "avoid": "casual shirts, jeans and sneakers"},
    ),
    "engagement": (
        {"outfit": "a lehenga, a saree or an indo-western gown",
         "colours": "pastels, rose gold, champagne or jewel tones",
         "shoes": "heels or embellished juttis",
         "avoid": "bridal red and casual wear"},
        {"outfit": "a bandhgala, a suit, or a silk kurta with a Nehru jacket",
         "colours": "ivory, navy, pastels or beige",
         "shoes": "mojaris or loafers",
         "avoid": "jeans and sneakers"},
    ),
    "sangeet": (
        {"outfit": "a light, flared lehenga, a sharara or an indo-western set you can dance in",
         "colours": "glamorous: metallics, fuchsia, sequins, or jewel tones",
         "shoes": "comfortable block heels or embellished juttis",
         "avoid": "heavy fabrics that make dancing hard"},
        {"outfit": "an indo-western kurta with a jacket, or a stylish bandhgala",
         "colours": "black, midnight blue, or a bold jewel tone",
         "shoes": "mojaris or loafers",
         "avoid": "a plain casual shirt"},
    ),
    "mehendi": (
        {"outfit": "a light lehenga, a sharara or a cotton anarkali with short or rolled sleeves",
         "colours": "green, lime, parrot green, yellow, or florals",
         "shoes": "flat juttis, with floral or light jewellery",
         "avoid": "long heavy sleeves (they get in the way of the henna)"},
        {"outfit": "a light cotton or linen kurta with pyjama or churidar",
         "colours": "green, yellow, mint or florals",
         "shoes": "kolhapuris or mojaris",
         "avoid": "heavy sherwanis"},
    ),
    "haldi": (
        {"outfit": "a simple yellow or white cotton kurti, sharara or saree you don't mind staining",
         "colours": "yellow, marigold, white or orange",
         "shoes": "flat sandals or juttis, with floral jewellery",
         "avoid": "expensive silk or anything you want to keep spotless"},
        {"outfit": "a yellow or white cotton kurta with pyjama",
         "colours": "yellow, white or orange",
         "shoes": "kolhapuris or flip-flops",
         "avoid": "silk or anything you want to keep spotless"},
    ),
    "holi": (
        {"outfit": "an old white kurti or t-shirt with comfortable leggings or pants",
         "colours": "white, so the colours show",
         "shoes": "old flip-flops or sandals",
         "avoid": "new, expensive or delicate clothes"},
        {"outfit": "an old white kurta or t-shirt with pyjama or old jeans",
         "colours": "white, so the colours show",
         "shoes": "old flip-flops or sandals",
         "avoid": "new, expensive or delicate clothes"},
    ),
    "date": (
        {"outfit": "a flattering dress, or a nice top with well-fitted jeans or a skirt",
         "colours": "one colour you feel confident in: black, red, wine or soft pastels",
         "shoes": "heels, strappy sandals or clean ankle boots",
         "avoid": "anything you will keep adjusting"},
        {"outfit": "a crisp shirt or fitted knit with dark jeans or chinos, optionally a blazer or jacket",
         "colours": "navy, black, white, olive or earthy tones",
         "shoes": "clean leather sneakers, loafers or chelsea boots",
         "avoid": "gym wear and worn-out shoes"},
    ),
    "interview": (
        {"outfit": "a tailored blazer with trousers or a pencil skirt and a simple blouse, or a formal kurta set",
         "colours": "navy, grey, black, white or muted pastels",
         "shoes": "closed pumps or neat flats",
         "avoid": "loud prints and party pieces"},
        {"outfit": "a formal shirt with tailored trousers and a blazer or suit",
         "colours": "navy, charcoal, white or light blue",
         "shoes": "polished oxfords or derbies, matching belt",
         "avoid": "jeans, t-shirts and sneakers"},
    ),
    "party": (
        {"outfit": "a party dress, or a statement top with sleek pants or a skirt",
         "colours": "black, metallics, sequins, or a bold colour",
         "shoes": "heels or stylish boots",
         "avoid": "very casual daywear"},
        {"outfit": "a smart shirt or a fitted t-shirt with a jacket, plus dark jeans or chinos",
         "colours": "black, navy, deep green or wine",
         "shoes": "loafers, chelsea boots or clean sneakers",
         "avoid": "gym wear"},
    ),
}
_LOOKS["meeting"] = _LOOKS["interview"]


def ideal_look(occasion: str | None, who: str) -> dict[str, str] | None:
    """The classic look for an occasion: one entry for "women"/"men", both joined for "all"."""
    looks = _LOOKS.get(occasion or "")
    if looks is None:
        return None
    women, men = looks
    if who == "women":
        return dict(women)
    if who == "men":
        return dict(men)
    # Unknown: both outfits, without the long colour and avoid lists.
    return {"outfit": f"for men, {men['outfit']}; for women, {women['outfit']}",
            "colours": "", "shoes": "", "avoid": "", "both": "1"}


def weather_note(temperature: float | None, condition: str | None) -> str:
    """One practical line about fabrics and layers, or "" when the weather is unknown."""
    parts = []
    if temperature is not None:
        if temperature >= 30:
            parts.append(f"It is hot ({temperature:.0f}°C): pick breathable cotton, linen or chanderi "
                         "and skip heavy velvet or layers")
        elif temperature >= 22:
            parts.append(f"It is warm ({temperature:.0f}°C): light fabrics work, a layer is optional")
        elif temperature >= 15:
            parts.append(f"It is mild ({temperature:.0f}°C): carry a light jacket, shawl or stole")
        else:
            parts.append(f"It is cold ({temperature:.0f}°C): add a warm layer such as a jacket, "
                         "a shawl or a velvet or wool piece")
    if condition and any(word in condition.lower() for word in ("rain", "drizzle", "storm", "thunder")):
        parts.append("it may rain, so avoid suede and long trailing hems")
    return "; ".join(parts) + "." if parts else ""


def _title(occasion: str) -> str:
    return occasion.title() if occasion in ETHNIC_OCCASIONS | {"holi"} else occasion


def describe_look(occasion: str, look: dict[str, str], weather: str = "") -> str:
    """The ideal look in two short sentences (plus the weather line, if any)."""
    if look.get("both"):
        text = (f"For {_title(occasion)}, {look['outfit']}. "
                "Set Menswear or Womenswear in your profile and I'll tailor it.")
    else:
        text = (f"For {_title(occasion)}, go for {look['outfit']} in {look['colours']}, "
                f"with {look['shoes']}. Skip {look['avoid']}.")
    return f"{text} {weather}".strip()


def short_look(occasion: str, look: dict[str, str]) -> str:
    """One sentence: the traditional option, for when the owned outfit isn't one."""
    if look.get("both"):
        return f"For a more traditional {_title(occasion)} look: {look['outfit']}."
    return f"For a more traditional {_title(occasion)} look: {look['outfit']}, with {look['shoes']}."


_CASUAL_SHOES = re.compile(r"\b(sneakers?|trainers?|flip ?flops?|slides?|running)\b")


def footwear_tip(items: list[dict[str, Any]], look: dict[str, str]) -> str:
    """A one-line shoe swap when a traditional outfit comes with casual shoes."""
    if look.get("both") or not look.get("shoes"):
        return ""
    for item in items:
        if item.get("category") == "Footwear" and _CASUAL_SHOES.search(str(item.get("subcategory") or "").lower()):
            shoes = look["shoes"].split(",")[0].strip()  # "mojaris, or loafers with ..." -> "mojaris"
            return f"Swap the {str(item.get('subcategory')).lower()} for {shoes} if you have them."
    return ""


# Sentences where a small model offers a second outfit; these are often wrong (two jackets,
# a dress for a man), and the chat shows one outfit, so they are dropped.
_ALTERNATIVE = re.compile(
    r"^(?:another option|alternatively|or you could|you could also|for example, a look like|"
    r"this look pairs|it'?s styled for|its pieces have|it also (?:pairs|holds|works|suits))\b", re.I)


def first_sentences(text: str, limit: int) -> str:
    """The first ``limit`` distinct sentences, without offered alternatives or recaps."""
    seen: set[str] = set()
    kept: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        key = re.sub(r"[^a-z ]", "", sentence.lower()).strip()
        if not key or key in seen or _ALTERNATIVE.match(sentence.strip()):
            continue
        seen.add(key)
        kept.append(sentence)
        if len(kept) == limit:
            break
    return " ".join(kept)
