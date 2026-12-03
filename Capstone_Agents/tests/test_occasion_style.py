"""Occasion-aware chat: Indian occasions, dress-for and the dress-code fallback."""
import json
import uuid

import pytest

from database import connection, ensure_user, init_database, rows, utc_now
from services import app_service, llm_stylist, occasion_style
from services.recommendation_service import occasion_score


@pytest.mark.parametrize("message, expected", [
    ("What should I wear for Diwali?", "diwali"),
    ("diwali party outfit", "diwali"),
    ("my cousin's shaadi next week", "wedding"),
    ("outfit for the wedding reception", "reception"),
    ("mehndi function tomorrow", "mehendi"),
    ("going for garba tonight", "navratri"),
    ("I have a date tonight", "date"),
    ("Can you update my outfit?", None),          # "update" is not a date
    ("does this work with my jeans", None),       # "work" alone is not the office
    ("what to wear to work", "office"),
    ("holiday plans", "travel"),                  # "holiday" is not Holi
    ("smart casual lunch", "smart casual"),
])
def test_detect_occasion_matches_whole_words_most_specific_first(message, expected):
    assert occasion_style.detect_occasion(message) == expected


def test_dress_for_message_hint_wins_over_profile():
    assert occasion_style.dress_for("Diwali outfit for my husband", "women") == "men"
    assert occasion_style.dress_for("what should I wear, I'm a girl", None) == "women"
    assert occasion_style.dress_for("Diwali outfit", "men") == "men"
    assert occasion_style.dress_for("Diwali outfit", None) == "all"
    assert occasion_style.dress_for("Diwali outfit", "nonsense") == "all"


def test_ideal_look_is_a_kurta_for_men_and_lehenga_for_women_at_diwali():
    assert "kurta" in occasion_style.ideal_look("diwali", "men")["outfit"]
    assert "lehenga" not in occasion_style.ideal_look("diwali", "men")["outfit"]
    assert "lehenga" in occasion_style.ideal_look("diwali", "women")["outfit"]
    both = occasion_style.ideal_look("wedding", "all")["outfit"]
    assert "sherwani" in both and "lehenga" in both
    assert occasion_style.ideal_look("unknown-thing", "men") is None


def test_weather_note():
    assert "linen" in occasion_style.weather_note(34, "Clear")
    assert "warm layer" in occasion_style.weather_note(8, "Clouds")
    assert "rain" in occasion_style.weather_note(24, "Rain")
    assert occasion_style.weather_note(None, "Unknown") == ""


def test_suits_dress_for_filters_the_other_sides_garments():
    lehenga = {"subcategory": "Lehenga", "category": "Dress"}
    kurta = {"subcategory": "Kurta", "category": "Top"}
    sherwani = {"subcategory": "Sherwani", "category": "Top"}
    assert not occasion_style.suits_dress_for([lehenga], "men")
    assert occasion_style.suits_dress_for([kurta], "men")
    assert occasion_style.suits_dress_for([kurta], "women")
    assert not occasion_style.suits_dress_for([sherwani], "women")
    assert occasion_style.suits_dress_for([lehenga, sherwani], "all")


def test_indian_wear_outscores_casual_western_wear_for_diwali():
    kurta_set = [{"subcategory": "Kurta", "category": "Top"}, {"subcategory": "Churidar", "category": "Bottom"},
                 {"subcategory": "Mojari", "category": "Footwear"}]
    tee_jeans = [{"subcategory": "T-shirt", "category": "Top"}, {"subcategory": "Jeans", "category": "Bottom"},
                 {"subcategory": "Sneakers", "category": "Footwear"}]
    assert occasion_score(kurta_set, "festive") > 85
    assert occasion_score(tee_jeans, "festive") < app_service.ETHNIC_OCCASION_FLOOR
    assert occasion_score(kurta_set, "wedding") > occasion_score(tee_jeans, "wedding")


def test_casual_scoring_is_unchanged_for_western_wear():
    tee_jeans = [{"subcategory": "T-shirt", "category": "Top"}, {"subcategory": "Jeans", "category": "Bottom"}]
    assert occasion_score(tee_jeans, "casual") == 100.0


def _user(wardrobe, dress_for=None):
    init_database()
    user_id = f"occ_{uuid.uuid4().hex[:8]}"
    ensure_user(user_id)
    if dress_for:
        app_service.update_user(user_id, {"dressFor": dress_for})
    with connection() as db:
        for index, (category, sub, colour) in enumerate(wardrobe):
            db.execute(
                """INSERT INTO clothing_items(item_id,user_id,category,subcategory,garment_group,color_name,
                   image_path,confidence,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (f"{user_id}_{index}", user_id, category, sub, "g", colour, f"{user_id}_{index}.jpg",
                 json.dumps({"product_type": {"label": sub, "confidence": 0.9, "top_3": []}}), utc_now()),
            )
    return user_id


def _no_model(*args, **kwargs):
    raise AssertionError("the model must not be called")


def test_dress_for_is_stored_on_the_profile():
    user_id = _user([], dress_for="men")
    assert app_service.get_user(user_id)["dressFor"] == "men"
    assert app_service.get_user(_user([]))["dressFor"] == "all"


def test_diwali_with_only_casual_clothes_gives_the_kurta_look_not_jeans(monkeypatch):
    user_id = _user([("Top", "T-shirt", "Navy"), ("Bottom", "Jeans", "Blue"), ("Footwear", "Sneakers", "White")],
                    dress_for="men")
    monkeypatch.setattr(llm_stylist, "generate_response", _no_model)
    response = app_service.chat(user_id, "What should I wear for Diwali?", "occ")
    assert "outfit" not in response
    assert "kurta" in response["content"]
    assert "lehenga" not in response["content"]
    assert rows("SELECT * FROM recommendations WHERE user_id=?", (user_id,)) == []


def test_diwali_for_women_suggests_lehenga(monkeypatch):
    user_id = _user([], dress_for="women")
    monkeypatch.setattr(llm_stylist, "generate_response", _no_model)
    response = app_service.chat(user_id, "diwali look please", "occ")
    assert "lehenga" in response["content"] and "sherwani" not in response["content"]


def test_diwali_picks_the_owned_kurta_over_a_tee(monkeypatch):
    user_id = _user([("Top", "Kurta", "Maroon"), ("Top", "T-shirt", "Navy"), ("Bottom", "Churidar", "Ivory"),
                     ("Bottom", "Jeans", "Blue")], dress_for="men")
    captured = {}

    def fake_generate(prompt, **kwargs):
        captured["system"] = kwargs["system_prompt"]
        return "Wear your maroon kurta with the ivory churidar."

    monkeypatch.setattr(app_service, "_choose_outfit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(llm_stylist, "generate_response", fake_generate)
    response = app_service.chat(user_id, "What should I wear for Diwali?", "occ")
    pieces = {label["label"].lower() for label in response["outfit"]["itemImages"]}
    assert "maroon kurta" in pieces
    assert "navy t-shirt" not in pieces
    assert "menswear" in captured["system"] and "Dress code for diwali" in captured["system"]


def test_men_never_get_a_lehenga_outfit(monkeypatch):
    user_id = _user([("Dress", "Lehenga", "Red"), ("Top", "Kurta", "Cream"), ("Bottom", "Pyjama", "White")],
                    dress_for="men")
    monkeypatch.setattr(app_service, "_choose_outfit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(llm_stylist, "generate_response", lambda *a, **k: "Wear your cream kurta with white pyjama.")
    response = app_service.chat(user_id, "wedding outfit", "occ")
    labels = " ".join(label["label"].lower() for label in response["outfit"]["itemImages"])
    assert "lehenga" not in labels and "kurta" in labels


def test_follow_up_keeps_the_earlier_occasion(monkeypatch):
    user_id = _user([], dress_for="men")
    monkeypatch.setattr(llm_stylist, "generate_response", _no_model)
    app_service.chat(user_id, "What should I wear for Diwali?", "occ")
    response = app_service.chat(user_id, "suggest something more colourful", "occ")
    assert "diwali" in response["content"].lower()


# -- Shop titles name Indian wear the photo classifier has no label for ----------------------

from services import wardrobe_service  # noqa: E402
from services.vision_service import garment_type_from_title  # noqa: E402


@pytest.mark.parametrize("title, expected", [
    ("Men Black Embellished Straight Kurta", ("Kurta", "Top")),
    ("Black & Gold Sequinned Kurta with Pyjamas", ("Kurta", "Top")),
    ("Women Lehenga Choli with Dupatta", ("Lehenga", "Dress")),
    ("Woven Design Banarasi Saree", ("Saree", "Dress")),
    ("Men Mojaris", ("Mojari", "Footwear")),
    ("Men Slim Fit Shirt", None),
    (None, None),
])
def test_garment_type_from_title(title, expected):
    assert garment_type_from_title(title) == expected


def _prediction(label="Dress", group="Dresses Ladies", category="Dress"):
    return {"category": category, "product_type": {"label": label, "confidence": 0.6, "top_3": []},
            "garment_group": {"label": group, "confidence": 0.6, "top_3": []},
            "color_group": {"label": "Black", "confidence": 0.9, "top_3": []}}


def test_imported_kurta_is_named_from_the_shop_title(tmp_path):
    init_database()
    user_id = f"occ_{uuid.uuid4().hex[:8]}"
    item = wardrobe_service.create_item(user_id, tmp_path / "k.jpg", _prediction(),
                                        source_title="Men Black Embellished Straight Kurta", category="Top")
    assert (item["subcategory"], item["garment_group"], item["category"]) == ("Kurta", "Indian wear", "Top")


def test_title_does_not_override_a_different_user_category(tmp_path):
    init_database()
    user_id = f"occ_{uuid.uuid4().hex[:8]}"
    item = wardrobe_service.create_item(user_id, tmp_path / "k.jpg", _prediction(),
                                        source_title="Men Kurta", category="Bottom")
    assert item["subcategory"] == "Dress" and item["category"] == "Bottom"


def test_retag_fixes_old_imports_but_not_user_renames(tmp_path):
    init_database()
    user_id = f"occ_{uuid.uuid4().hex[:8]}"
    old = wardrobe_service.create_item(user_id, tmp_path / "a.jpg", _prediction(), source_title="Plain item")
    renamed = wardrobe_service.create_item(user_id, tmp_path / "b.jpg", _prediction(), source_title="Plain item")
    with connection() as db:  # as stored before titles were read
        db.execute("UPDATE clothing_items SET source_title=? WHERE item_id IN (?,?)",
                   ("Men Black Kurta", old["item_id"], renamed["item_id"]))
        db.execute("UPDATE clothing_items SET subcategory='My party top' WHERE item_id=?", (renamed["item_id"],))
    changed = wardrobe_service.retag_indian_wear_from_titles(user_id)
    assert changed == [{"item_id": old["item_id"], "old": "Dress", "new": "Kurta"}]
    assert wardrobe_service.retag_indian_wear_from_titles(user_id) == []  # idempotent
    names = {r["item_id"]: r["subcategory"] for r in rows("SELECT * FROM clothing_items WHERE user_id=?", (user_id,))}
    assert names == {old["item_id"]: "Kurta", renamed["item_id"]: "My party top"}


# -- Diwali with a mostly western wardrobe and one kurta (the screenshot case) ---------------

MENSWEAR_WITH_KURTA = [
    ("Top", "Shirt", "Greenish Khaki"), ("Top", "Shirt", "Pink"), ("Top", "Shirt", "Dark Red"),
    ("Top", "Sweater", "Black"), ("Top", "Hoodie", "Yellow"), ("Top", "Kurta", "Black"),
    ("Bottom", "Trousers", "Black"), ("Bottom", "Trousers", "Beige"), ("Bottom", "Trousers", "Blue"),
    ("Dress", "Dress", "Black"), ("Footwear", "Sneakers", "Light Turquoise"),
    ("Outerwear", "Jacket", "Black"),
]


def test_hinglish_hints_pick_who_to_dress():
    assert occasion_style.dress_for("diwali ke liye ladke ka outfit", None) == "men"
    assert occasion_style.dress_for("ladki ke liye shaadi outfit", None) == "women"


def test_diwali_builds_the_outfit_around_the_owned_kurta(monkeypatch):
    user_id = _user(MENSWEAR_WITH_KURTA)  # dress-for not set, as in the screenshot
    monkeypatch.setattr(app_service, "_choose_outfit", lambda *args, **kwargs: 0)
    long_reply = ("I'd go with the black kurta and beige trousers. It reads right for Diwali. "
                  "The palette holds together. It also pairs the black kurta with beige trousers. "
                  "Another option is the black kurta + beige trousers.")
    monkeypatch.setattr(llm_stylist, "generate_response", lambda *a, **k: long_reply)
    response = app_service.chat(user_id, "outfit for diwali", "occ")
    labels = [label["label"].lower() for label in response["outfit"]["itemImages"]]
    assert "black kurta" in labels and "black dress" not in labels
    # Short: three sentences of the model's reply at most, then no repeated recap.
    assert "Another option" not in response["content"]
    assert response["content"].count("kurta") <= 3


def test_kurta_with_sneakers_gets_a_footwear_tip(monkeypatch):
    user_id = _user(MENSWEAR_WITH_KURTA, dress_for="men")
    monkeypatch.setattr(app_service, "_choose_outfit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(llm_stylist, "generate_response",
                        lambda *a, **k: "Wear your black kurta with the beige trousers.")
    response = app_service.chat(user_id, "diwali ke liye kya pehnu", "occ")
    labels = " ".join(label["label"].lower() for label in response["outfit"]["itemImages"])
    assert "kurta" in labels
    if "sneakers" in labels:
        assert "mojaris" in response["content"]


def test_unknown_dress_for_reply_is_short_and_asks_for_the_profile_setting(monkeypatch):
    user_id = _user([])
    monkeypatch.setattr(llm_stylist, "generate_response", _no_model)
    response = app_service.chat(user_id, "outfit for diwali", "occ")
    assert "kurta" in response["content"] and "lehenga" in response["content"]
    assert "Menswear or Womenswear" in response["content"]
    assert len(response["content"]) < 400


def test_focus_items_limit_recommend_to_outfits_with_them():
    from services.recommendation_service import recommend

    user_id = _user(MENSWEAR_WITH_KURTA)
    kurta_id = next(r["item_id"] for r in rows("SELECT * FROM clothing_items WHERE user_id=?", (user_id,))
                    if r["subcategory"] == "Kurta")
    results, _ = recommend(user_id, "festive", 25.0, "Unknown", 12, focus_item_ids={kurta_id})
    assert results and all(kurta_id in r["item_ids"] for r in results)
    results, _ = recommend(user_id, "festive", 25.0, "Unknown", 5, focus_item_ids={"missing"})
    assert results  # no complete outfit with the focus item: rank everything as before


def test_a_western_coat_over_a_kurta_scores_below_the_kurta_alone():
    kurta = [{"subcategory": "Kurta", "category": "Top"}, {"subcategory": "Trousers", "category": "Bottom"}]
    coat = {"subcategory": "Coat", "category": "Outerwear"}
    nehru = {"subcategory": "Nehru jacket", "category": "Outerwear"}
    for group in ("wedding", "festive"):
        assert occasion_score(kurta + [coat], group) < occasion_score(kurta, group)
        assert occasion_score(kurta + [nehru], group) >= occasion_score(kurta, group)
    shirt = [{"subcategory": "Shirt", "category": "Top"}, {"subcategory": "Trousers", "category": "Bottom"}]
    blazer = {"subcategory": "Blazer", "category": "Outerwear"}
    assert occasion_score(shirt + [blazer], "wedding") >= occasion_score(shirt, "wedding")  # unchanged


def test_first_sentences_drops_alternatives_and_recaps():
    text = ("I'd go with the black kurta. It reads right for Diwali. Another option is the black dress. "
            "It also holds together; the black kurta. It suits the weather. Extra sentence.")
    assert occasion_style.first_sentences(text, 3) == (
        "I'd go with the black kurta. It reads right for Diwali. It suits the weather.")


# -- Meetings and interviews: finish with a blazer or coat -----------------------------------

def test_tailored_layer():
    assert occasion_style.is_tailored_layer({"category": "Outerwear", "subcategory": "Blazer"})
    assert occasion_style.is_tailored_layer({"category": "Outerwear", "subcategory": "Coat"})
    assert not occasion_style.is_tailored_layer({"category": "Outerwear", "subcategory": "Jacket"})
    assert not occasion_style.is_tailored_layer({"category": "Outerwear", "subcategory": "Raincoat"})


@pytest.mark.parametrize("message", ["interview kal hai kya pehnu", "outfit for office meeting"])
def test_interview_and_meeting_outfits_include_the_owned_blazer(monkeypatch, message):
    user_id = _user(MENSWEAR_WITH_KURTA + [("Outerwear", "Blazer", "Black"), ("Top", "Shirt", "White")],
                    dress_for="men")
    monkeypatch.setattr(app_service, "_choose_outfit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(llm_stylist, "generate_response",
                        lambda *a, **k: "Wear your white shirt with the black trousers and black blazer.")
    response = app_service.chat(user_id, message, "occ")
    labels = " ".join(label["label"].lower() for label in response["outfit"]["itemImages"])
    assert "blazer" in labels
    if "sneakers" in labels:
        assert "oxfords" in response["content"]


def test_interview_without_a_blazer_suggests_one(monkeypatch):
    user_id = _user([("Top", "Shirt", "White"), ("Bottom", "Trousers", "Black")], dress_for="men")
    monkeypatch.setattr(app_service, "_choose_outfit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(llm_stylist, "generate_response",
                        lambda *a, **k: "Wear your white shirt with the black trousers.")
    response = app_service.chat(user_id, "interview outfit", "occ")
    assert "blazer" in response["content"].lower()
