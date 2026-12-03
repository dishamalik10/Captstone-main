from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from database import connection, decode_json_fields, ensure_user, row, rows, utc_now
from services.media_access import signed_media_url


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return f"{base64.b64encode(salt).decode()}:{base64.b64encode(digest).decode()}"


def _verify_password(password: str, encoded: str) -> bool:
    try:
        salt_text, expected = encoded.split(":", 1)
        actual = _password_hash(password, base64.b64decode(salt_text)).split(":", 1)[1]
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _public_user(record: dict[str, Any]) -> dict[str, Any]:
    profile = json.loads(record.get("profile_json") or "{}")
    return {
        "id": record["user_id"],
        "fullName": record.get("display_name") or "",
        "email": record.get("email") or "",
        "avatarUrl": record.get("avatar_url"),
        "location": record.get("location") or "",
        "stylePreferences": profile.get("stylePreferences", []),
        "bodyShape": profile.get("bodyShape"),
        "skinTone": profile.get("skinTone"),
        "dressFor": profile.get("dressFor") or "all",
        "heightCm": profile.get("heightCm"),
        "topSize": profile.get("topSize"),
        "bottomSize": profile.get("bottomSize"),
        "itemsCount": int(record.get("items_count") or 0),
        "outfitsSaved": int(record.get("outfits_saved") or 0),
        "following": int(record.get("following") or 0),
        "followers": int(record.get("followers") or 0),
        "profileComplete": bool(profile.get("profileComplete", False)),
    }


USER_QUERY = """
SELECT u.*,
 (SELECT COUNT(*) FROM clothing_items c WHERE c.user_id=u.user_id AND c.available=1) items_count,
 (SELECT COUNT(*) FROM feedback f WHERE f.user_id=u.user_id AND f.action='save') outfits_saved,
 (SELECT COUNT(*) FROM follows f WHERE f.follower_id=u.user_id) following,
 (SELECT COUNT(*) FROM follows f WHERE f.followed_id=u.user_id) followers
FROM users u
"""


def signup(full_name: str, email: str, password: str, client: str = "app") -> tuple[dict, str]:
    email = email.strip().lower()
    if row("SELECT user_id FROM users WHERE lower(email)=?", (email,)):
        # Deliberately vague: a sign-up form must not confirm which emails have accounts.
        raise ValueError("We couldn't create an account with these details. If you already have one, sign in instead.")
    user_id = f"user_{uuid.uuid4().hex[:16]}"
    now = utc_now()
    with connection() as db:
        db.execute(
            """INSERT INTO users(user_id,display_name,email,password_hash,created_at)
               VALUES(?,?,?,?,?)""",
            (user_id, full_name.strip(), email, _password_hash(password), now),
        )
    return get_user(user_id), create_session(user_id, client)


def login(email: str, password: str, client: str = "app") -> tuple[dict, str]:
    record = row("SELECT * FROM users WHERE lower(email)=?", (email.strip().lower(),))
    if not record or not record.get("password_hash") or not _verify_password(password, record["password_hash"]):
        raise ValueError("Invalid email or password.")
    return get_user(record["user_id"]), create_session(record["user_id"], client)


# Web tokens live in localStorage, where any injected script could read them, so web
# sessions are short (4.7). The Android app keeps its token in the OS secure store.
SESSION_DAYS = {"app": 30, "web": 7}


def create_session(user_id: str, client: str = "app") -> str:
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS.get(client, 7))).isoformat()
    with connection() as db:
        db.execute(
            "INSERT INTO sessions(token_hash,user_id,expires_at,created_at) VALUES(?,?,?,?)",
            (digest, user_id, expires, utc_now()),
        )
    return token


def session_user(token: str) -> dict | None:
    digest = hashlib.sha256(token.encode()).hexdigest()
    record = row("SELECT user_id,expires_at FROM sessions WHERE token_hash=?", (digest,))
    if not record or datetime.fromisoformat(record["expires_at"]) <= datetime.now(timezone.utc):
        return None
    return get_user(record["user_id"])


def logout(token: str) -> None:
    with connection() as db:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))


def logout_everywhere(user_id: str) -> int:
    """End every session of this user (all devices, including this one)."""
    with connection() as db:
        return db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,)).rowcount


def get_user(user_id: str) -> dict:
    record = row(f"{USER_QUERY} WHERE u.user_id=?", (user_id,))
    if not record:
        raise KeyError(user_id)
    return _public_user(record)


def update_user(user_id: str, data: dict[str, Any]) -> dict:
    current = row("SELECT * FROM users WHERE user_id=?", (user_id,))
    if not current:
        raise KeyError(user_id)
    profile = json.loads(current.get("profile_json") or "{}")
    for key in ("stylePreferences", "bodyShape", "skinTone", "dressFor", "heightCm", "topSize", "bottomSize", "profileComplete"):
        if key in data:
            profile[key] = data[key]
    with connection() as db:
        db.execute(
            """UPDATE users SET display_name=?,avatar_url=?,location=?,profile_json=?
               WHERE user_id=?""",
            (
                data.get("fullName", current.get("display_name")),
                data.get("avatarUrl", current.get("avatar_url")),
                data.get("location", current.get("location") or ""),
                json.dumps(profile),
                user_id,
            ),
        )
    return get_user(user_id)


def _requests_outfit(content: str) -> bool:
    from services.occasion_style import detect_occasion

    text = content.lower()
    phrases = (
        "what should i wear", "what to wear", "wear", "outfit", "recommend",
        "suggest", "style me", "style my", "style this", "style the", "match this",
        "matches this", "pair my", "what goes with", "build an outfit", "look for",
        "dress me", "dress for", "event",
    )
    return any(phrase in text for phrase in phrases) or detect_occasion(content) is not None


def _chat_occasion(content: str, history: list[dict[str, str]]) -> str | None:
    """The occasion this message names, else the one the latest earlier user message named
    ("make it more colourful" after "what to wear for Diwali" is still Diwali)."""
    from services.occasion_style import detect_occasion

    occasion = detect_occasion(content)
    if occasion is None:
        for turn in reversed(history):
            if turn.get("role") == "user":
                occasion = detect_occasion(str(turn.get("content", "")))
                if occasion is not None:
                    break
    return occasion


def _chat_weather(user: dict[str, Any]) -> tuple[float | None, str]:
    """Live weather for the profile's city when a weather key is set; (None, "Unknown") otherwise."""
    import os

    city = (user.get("location") or "").strip()
    if not city or not os.getenv("OPENWEATHER_API_KEY"):
        return None, "Unknown"
    from services.weather_cache import cached_weather

    try:
        weather = cached_weather(city)
    except Exception:  # unknown city or API outage: style without live weather
        return None, "Unknown"
    return float(weather.temperature), str(weather.condition)


def _recent_chat(user_id: str, session_id: str, limit: int = 16) -> list[dict[str, str]]:
    records = rows(
        "SELECT role,content FROM chat_messages WHERE user_id=? AND session_id=? "
        "ORDER BY created_at DESC LIMIT ?",
        (user_id, session_id, limit),
    )
    return [
        {"role": record["role"], "content": record["content"]}
        for record in reversed(records)
    ]


def _choose_outfit(user_id: str, content: str, occasion: str, candidates: list[dict],
                   history: list[dict[str, str]], shown: list[set[str]],
                   temperature: float | None = None, condition: str = "Unknown") -> int:
    """Pick the chat outfit with the fine-tuned AURA stylist; fall back to the chat model."""
    from services import stylist_selector
    from services.preference_service import get_preferences

    choice = stylist_selector.choose(candidates, {
        "occasion": occasion,
        # Without a city or weather key the temperature is null, which the prompt treats as unknown.
        "weather": {"temperature_c": temperature, "condition": condition},
        "preferences": get_preferences(user_id),
        **stylist_selector.load_user_context(user_id),
    })
    if choice is not None:
        return choice["index"]
    from services.llm_stylist import pick_outfit

    return pick_outfit(message=content, occasion=occasion, candidates=candidates,
                       conversation_history=history, already_shown=shown)


def _shown_outfits(user_id: str, session_id: str) -> list[set[str]]:
    """Item-id sets of outfits already shown in this chat session."""
    shown = []
    for record in rows(
        "SELECT metadata_json FROM chat_messages WHERE user_id=? AND session_id=? AND role='assistant' "
        "ORDER BY created_at DESC LIMIT 20",
        (user_id, session_id),
    ):
        outfit = json.loads(record.get("metadata_json") or "{}").get("outfit") or {}
        if outfit.get("itemIds"):
            shown.append(set(map(str, outfit["itemIds"])))
    return shown


def _offline_chat_reply(
    content: str,
    user: dict[str, Any],
    items: list[dict[str, Any]],
) -> str:
    text = content.lower().strip(" ?.!")
    name = (user.get("fullName") or "").split(" ")[0]
    greeting = f"Hi {name}!" if name else "Hi!"
    if text in {"hi", "hello", "hey", "hii", "helo"}:
        return f"{greeting} How can I help with your outfit or wardrobe today?"
    if "thank" in text:
        return "You’re welcome! Ask me anytime you want another outfit or styling explanation."
    if "confus" in text or "explain" in text:
        return "Of course. Tell me which outfit or part feels confusing, and I’ll explain the colour, occasion, and compatibility reasoning."
    if "trend" in text and ("color" in text or "colour" in text):
        colors = list(dict.fromkeys(item["color_name"] for item in items))[:5]
        owned = ", ".join(colors) if colors else "no uploaded colours yet"
        return (
            f"Your wardrobe currently includes {owned}. I can build combinations from these; "
            "I only have cached fashion context, so I cannot confirm what is trending now."
        )
    return (
        "I can help with outfits, colour matching, dress codes, fit, and your uploaded "
        "wardrobe. Tell me what you are dressing for or what you want to wear."
    )


# An outfit scoring below this for a wedding or festival is not dressy or traditional enough
# to recommend; the chat then describes the classic look instead (occasion_score is 0-100).
ETHNIC_OCCASION_FLOOR = 60.0


def chat(user_id: str, content: str, session_id: str = "legacy") -> dict:
    from services import occasion_style

    ensure_user(user_id)
    user = get_user(user_id)
    items = [
        decode_json_fields(item)
        for item in rows(
            "SELECT item_id,subcategory,garment_group,color_name,category,style_tags,fabric,pattern,fit "
            "FROM clothing_items WHERE user_id=? AND available=1 LIMIT 40",
            (user_id,),
        )
    ]
    history = _recent_chat(user_id, session_id)
    wants_outfit = _requests_outfit(content)
    outfit = None
    best = None
    occasion = None
    look_text = ""
    style_context: dict[str, Any] = {}
    if wants_outfit:
        occasion = _chat_occasion(content, history) or "casual"
        who = occasion_style.dress_for(content, user.get("dressFor"))
        temperature, condition = _chat_weather(user)
        weather_text = occasion_style.weather_note(temperature, condition)
        look = occasion_style.ideal_look(occasion, who)
        style_context = {"dress_for": who, "weather": weather_text, "look": look,
                         "ethnic": occasion in occasion_style.ETHNIC_OCCASIONS}
        if look is not None:
            look_text = occasion_style.describe_look(occasion, look, weather_text)
    if items and wants_outfit:
        text = content.lower()
        from services.recommendation_service import occasion_score, recommend

        scoring_occasion = occasion_style.SCORING_OCCASION.get(occasion, occasion)
        # For a wedding or festival, build the outfit around the Indian wear the user owns
        # (the general ranker otherwise prefers a shirt and trousers to a kurta).
        # For a meeting or interview, build it around a blazer or coat the user owns.
        tailored = occasion in occasion_style.TAILORED_OCCASIONS
        if style_context["ethnic"]:
            focus = {item["item_id"] for item in items
                     if occasion_style.is_ethnic(item) and occasion_style.suits_dress_for([item], who)}
        elif tailored:
            focus = {item["item_id"] for item in items if occasion_style.is_tailored_layer(item)}
        else:
            focus = set()
        suggestions, _agent_trace = recommend(
            user_id, scoring_occasion, 25.0 if temperature is None else temperature,
            # A wider pool around Indian wear: the general ranker likes layered outfits for a
            # wedding, and coat-free ones must be among the options.
            condition, 24 if focus else 12, surface="chat", focus_item_ids=focus or None,
        )
        # Never offer a man a lehenga or a woman a sherwani (unless they dress as both).
        fitting = [s for s in suggestions if occasion_style.suits_dress_for(s["items"], who)]
        if style_context["ethnic"]:
            # For a wedding or festival only offer outfits that are dressy or traditional enough.
            fitting = [s for s in fitting if occasion_score(s["items"], scoring_occasion) >= ETHNIC_OCCASION_FLOOR]
            def has_ethnic(outfit: dict) -> bool:
                return any(occasion_style.is_ethnic(item) for item in outfit["items"])

            def western_layer(outfit: dict) -> bool:
                # A coat or jacket over a kurta reads wrong (a Nehru jacket is fine) unless it is cold.
                return (temperature is None or temperature >= 15) and any(
                    item.get("category") == "Outerwear" and not occasion_style.is_ethnic(item)
                    for item in outfit["items"])

            # Keep only Indian-wear outfits when there are any (the chooser must not trade the
            # kurta for a shirt), drop western layers while others remain, best occasion fit first.
            fitting = [s for s in fitting if has_ethnic(s)] or fitting
            fitting = [s for s in fitting if not western_layer(s)] or fitting
            fitting.sort(key=lambda s: -occasion_score(s["items"], scoring_occasion))
        elif tailored and focus:
            # Only offer outfits finished with the blazer or coat while there are any.
            fitting = [s for s in fitting
                       if any(occasion_style.is_tailored_layer(item) for item in s["items"])] or fitting
            # Offer only the best-dressed: a shirt or blouse under the layer beats a sweater or
            # tee, and a blazer beats a coat.
            def polish(outfit: dict) -> tuple[bool, bool]:
                return (occasion_style.has_shirt(outfit["items"]), occasion_style.has_blazer(outfit["items"]))

            if fitting:
                top = max(polish(s) for s in fitting)
                fitting = [s for s in fitting if polish(s) == top]
                fitting.sort(key=lambda s: -occasion_score(s["items"], scoring_occasion))
        if fitting:
            requested_colors = {
                item["color_name"].lower()
                for item in items
                if item["color_name"].lower() in text
            }
            candidates = [
                suggestion for suggestion in fitting
                if requested_colors
                and any(item["color_name"].lower() in requested_colors for item in suggestion["items"])
            ] or fitting
            # Don't repeat an outfit already shown in this chat while fresh options remain.
            shown = _shown_outfits(user_id, session_id)
            candidates = [
                candidate for candidate in candidates
                if set(map(str, candidate["item_ids"])) not in shown
            ] or candidates
            candidates = candidates[:5]
            best = candidates[_choose_outfit(user_id, content, occasion, candidates, history, shown,
                                             temperature, condition)]
            from services.recommendation_service import discard_unshown

            # Chat shows one outfit: keep only that row, so slate metrics and the audit
            # trail reflect what the user saw (M6).
            discard_unshown(user_id, best["recommendation_id"], suggestions)
            selected = ", ".join(
                f"{item['color_name']} {item['subcategory']}" for item in best["items"]
            )
            reply = f"For {occasion}, wear your {selected}."
            if style_context["ethnic"] and look_text and not any(
                    occasion_style.is_ethnic(item) for item in best["items"]):
                reply += f" {occasion_style.short_look(occasion, look)}"
            elif weather_text:
                reply += f" {weather_text}"
            outfit = {
                "id": best["recommendation_id"],
                "name": f"{occasion.title()} Outfit",
                "occasion": occasion,
                "compatibilityScore": best["compatibility_score"],
                "imageUrl": best["items"][0]["image_url"],
                "itemImages": [
                    {"url": item["image_url"], "label": f"{item['color_name']} {item['subcategory']}"}
                    for item in best["items"]
                ],
                "itemIds": best["item_ids"],
                "explanation": best["explanation"],
                "componentScores": best["component_scores"],
            }
        else:
            if suggestions:
                # Unshown rows must not count as shown (M6).
                from services.recommendation_service import discard_unshown

                discard_unshown(user_id, "", suggestions)
            if look_text:
                reply = (f"Nothing in your wardrobe suits {occasion} yet. {look_text} "
                         "Upload pieces like these and I can style them for you.")
            elif suggestions:
                reply = "None of your uploaded outfits suit this request yet. Tell me more about the occasion."
            else:
                reply = "I found your uploaded clothes, but need a dress or at least one top and one bottom to build a complete outfit."
    elif not items and wants_outfit:
        reply = (f"{look_text} Upload clothes like these and I can build outfits from what you own."
                 if look_text else
                 "Upload a dress, or a top and bottom, so I can recommend outfits from clothes you actually own.")
    else:
        reply = _offline_chat_reply(content, user, items)
    from services.llm_stylist import stylist_reply

    reply = stylist_reply(
        message=content,
        user=user,
        wardrobe=items,
        recommendation=best,
        conversation_history=history,
        wants_outfit=wants_outfit,
        fallback=reply,
        occasion=occasion,
        style_context=style_context,
    )
    if best is not None:
        # Keep the chat short: the model's first 3 sentences, without a second outfit.
        reply = occasion_style.first_sentences(reply, 3) or reply
    if best is not None and style_context.get("ethnic") and style_context.get("look"):
        # Then at most one line of dress-code advice.
        if not any(occasion_style.is_ethnic(item) for item in best["items"]):
            # The owned outfit is the dressiest available, not the traditional choice: say so.
            reply = f"{reply} {occasion_style.short_look(occasion, style_context['look'])}"
        else:
            tip = occasion_style.footwear_tip(best["items"], style_context["look"])
            if tip:
                reply = f"{reply} {tip}"
    if best is not None and occasion in occasion_style.TAILORED_OCCASIONS and style_context.get("look"):
        if not any(occasion_style.is_tailored_layer(item) for item in best["items"]):
            reply = f"{reply} A blazer or tailored coat would make this sharper, if you can borrow one."
        else:
            tip = occasion_style.footwear_tip(best["items"], style_context["look"])
            if tip:
                reply = f"{reply} {tip}"
    if best is not None:
        from services.recommendation_service import record_explanations

        record_explanations(user_id, [{**best, "explanation": reply, "explanation_source": "chat_reply"}])
    now = utc_now()
    user_message = f"msg_{uuid.uuid4().hex[:16]}"
    assistant_message = f"msg_{uuid.uuid4().hex[:16]}"
    with connection() as db:
        db.execute(
            "INSERT INTO chat_messages(message_id,user_id,session_id,role,content,metadata_json,created_at) VALUES(?,?,?,?,?,?,?)",
            (user_message, user_id, session_id, "user", content, "{}", now),
        )
        db.execute(
            "INSERT INTO chat_messages(message_id,user_id,session_id,role,content,metadata_json,created_at) VALUES(?,?,?,?,?,?,?)",
            (assistant_message, user_id, session_id, "assistant", reply, json.dumps({"outfit": outfit} if outfit else {}), utc_now()),
        )
    response = {"id": assistant_message, "role": "assistant", "content": reply, "timestamp": utc_now()}
    if outfit:
        response["outfit"] = outfit
    return response


def _refresh_outfit_images(user_id: str, outfit: dict) -> dict:
    """Re-sign piece photos for a stored outfit: saved signed links expire after 15 minutes."""
    item_ids = [str(item_id) for item_id in outfit.get("itemIds") or []]
    if not item_ids:
        return outfit
    placeholders = ",".join("?" for _ in item_ids)
    found = {
        record["item_id"]: record
        for record in rows(
            f"SELECT item_id,color_name,subcategory,image_path FROM clothing_items "
            f"WHERE user_id=? AND item_id IN ({placeholders})",
            (user_id, *item_ids),
        )
    }
    pieces = [
        {"url": signed_media_url(user_id, found[item_id]["image_path"]),
         "label": f"{found[item_id]['color_name']} {found[item_id]['subcategory']}"}
        for item_id in item_ids if item_id in found
    ]
    if not pieces:
        return outfit
    return {**outfit, "imageUrl": pieces[0]["url"], "itemImages": pieces}


def chat_history(user_id: str, session_id: str = "legacy") -> list[dict]:
    history = []
    for record in rows(
        "SELECT * FROM chat_messages WHERE user_id=? AND session_id=? ORDER BY created_at",
        (user_id, session_id),
    ):
        message = {
            "id": record["message_id"], "role": record["role"],
            "content": record["content"], "timestamp": record["created_at"],
        }
        metadata = json.loads(record.get("metadata_json") or "{}")
        if metadata.get("outfit"):
            metadata["outfit"] = _refresh_outfit_images(user_id, metadata["outfit"])
        message.update(metadata)
        history.append(message)
    return history


def social_feed(viewer_id: str) -> list[dict]:
    records = rows(
        """SELECT p.*,u.display_name,u.avatar_url,
          (SELECT COUNT(*) FROM post_likes l WHERE l.post_id=p.post_id) likes,
          EXISTS(SELECT 1 FROM post_likes l WHERE l.post_id=p.post_id AND l.user_id=?) liked
          FROM social_posts p JOIN users u ON u.user_id=p.user_id
          ORDER BY p.created_at DESC""",
        (viewer_id,),
    )
    from services.moderation_service import hidden_from

    hidden = hidden_from(viewer_id)  # posts by users the viewer blocked (4.4)
    records = [item for item in records if item["user_id"] not in hidden]
    return [{
        "id": item["post_id"],
        "user": {"id": item["user_id"], "fullName": item["display_name"] or "", "avatarUrl": item["avatar_url"]},
        "outfitImageUrl": item["outfit_image_url"], "caption": item["caption"],
        "likes": item["likes"], "comments": 0, "liked": bool(item["liked"]),
        "shopProductIds": json.loads(item["product_ids"]), "createdAt": item["created_at"],
    } for item in records]


def create_post(user_id: str, data: dict) -> dict:
    post_id = f"post_{uuid.uuid4().hex[:16]}"
    with connection() as db:
        db.execute(
            "INSERT INTO social_posts(post_id,user_id,outfit_image_url,caption,product_ids,created_at) VALUES(?,?,?,?,?,?)",
            (post_id, user_id, data["outfit_image_url"], data["caption"],
             json.dumps(data.get("product_ids", [])), utc_now()),
        )
    return next(post for post in social_feed(user_id) if post["id"] == post_id)


def toggle_like(user_id: str, post_id: str) -> bool:
    with connection() as db:
        if not db.execute("SELECT 1 FROM social_posts WHERE post_id=?", (post_id,)).fetchone():
            raise LookupError("Post not found.")
        exists = db.execute("SELECT 1 FROM post_likes WHERE post_id=? AND user_id=?", (post_id, user_id)).fetchone()
        if exists:
            db.execute("DELETE FROM post_likes WHERE post_id=? AND user_id=?", (post_id, user_id))
            return False
        db.execute("INSERT INTO post_likes(post_id,user_id) VALUES(?,?)", (post_id, user_id))
        return True


def toggle_follow(follower_id: str, followed_id: str) -> bool:
    if follower_id == followed_id:
        raise ValueError("You cannot follow yourself.")
    with connection() as db:
        if not db.execute("SELECT 1 FROM users WHERE user_id=?", (followed_id,)).fetchone():
            raise LookupError("User not found.")
        exists = db.execute("SELECT 1 FROM follows WHERE follower_id=? AND followed_id=?", (follower_id, followed_id)).fetchone()
        if exists:
            db.execute("DELETE FROM follows WHERE follower_id=? AND followed_id=?", (follower_id, followed_id))
            return False
        db.execute("INSERT INTO follows(follower_id,followed_id) VALUES(?,?)", (follower_id, followed_id))
        return True
