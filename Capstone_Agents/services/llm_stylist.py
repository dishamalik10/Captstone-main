from __future__ import annotations

import json
import logging
import re
from typing import Any

from services.chat_grounding import invented_garments
from services.local_llm import LocalModelError
from services.fashion_knowledge import retrieve_guidance

LOGGER = logging.getLogger(__name__)


def generate_response(prompt: str, **kwargs: Any) -> str:
    """Chat generation on the configured chat model (base model unless AURA_CHAT_USE_STYLIST=1)."""
    from services.stylist_selector import chat_llm

    return chat_llm().generate_response(prompt, **kwargs)


SYSTEM_PROMPT = """You are AURA, {name}'s personal stylist. You have a strong, practical fashion sense: \
colour theory (neutrals, contrast, warm vs cool tones, tonal dressing), proportion and silhouette, \
dress codes for different occasions, layering, and how shoes and accessories finish a look.

How to talk:
- Chat naturally like a friendly, confident stylist. Answer exactly what {name} asked, and \
explain the reasoning behind your advice in plain words.
- Reply in English, even if {name} writes in Hinglish.
- Keep replies short: usually 2 to 5 sentences. No headings or markdown.

What you know about {name}'s wardrobe (these are the ONLY clothes they own):
{wardrobe}
{outfit}
Rules:
- Build outfits only from the owned clothes above. Never say {name} owns something that is not listed.
- You may suggest optional finishing touches they did not upload (shoes, a belt, jewellery, a bag), \
but phrase them as ideas, for example "if you have white sneakers, they would keep it casual".
- A dress is a complete outfit on its own. Never pair a dress with a t-shirt, top, sweater, trousers, jeans \
or a skirt; only add outerwear (like a jacket), shoes or accessories to it.
- You have no live trend data. If asked what is trending, say so briefly, then share timeless colour \
and styling advice that fits their wardrobe.
- If the wardrobe is missing something needed for the occasion, say what is missing.
{style}{guidance}"""

_DRESS_FOR_TEXT = {
    "women": "{name} wears womenswear: suggest only women's clothes (for Indian occasions: lehenga, saree, "
             "anarkali, sharara or salwar suit, never a sherwani).",
    "men": "{name} wears menswear: suggest only men's clothes (for Indian occasions: kurta, sherwani, "
           "bandhgala or Nehru jacket, never a lehenga, saree or dress).",
}


def _style_text(name: str, occasion: str | None, context: dict[str, Any] | None) -> str:
    """Dress-for, weather and occasion rules for the system prompt ("" when there are none)."""
    if not context:
        return ""
    lines = []
    dress_for = _DRESS_FOR_TEXT.get(str(context.get("dress_for")))
    if dress_for:
        lines.append(dress_for.format(name=name))
    if context.get("weather"):
        lines.append(f"Today's weather: {context['weather']} Mention it when it changes the advice.")
    lines.append("Keep it to 2 or 3 sentences: name the outfit once, give one reason, no recap.")
    look = context.get("look")
    if look and occasion and not look.get("both"):
        lines.append(
            f"Dress code for {occasion}: the classic look is {look['outfit']}; colours: {look['colours']}; "
            f"shoes and finishing touches: {look['shoes']}; avoid {look['avoid']}. "
            "Follow this dress code quietly; do not quote it."
        )
    elif look and occasion:
        lines.append(f"Dress code for {occasion}: {look['outfit']}.")
    if look and occasion:
        if context.get("ethnic"):
            lines.append(f"{occasion.title()} is an Indian occasion: traditional Indian wear is expected.")
    return "\n" + "\n".join(f"- {line}" for line in lines) + "\n" if lines else ""


def _piece(item: dict[str, Any]) -> str:
    return f"{item.get('color_name') or ''} {item.get('subcategory') or 'piece'}".strip().lower()


def _describe(item: dict[str, Any]) -> str:
    """One wardrobe line for the system prompt, with the category and any recorded details."""
    details = [str(item.get(key)).lower() for key in ("fit", "pattern", "fabric")
               if item.get(key) and str(item.get(key)).lower() not in {"unknown", "none"}]
    category = (item.get("category") or "").lower()
    if category == "dress":
        category = "dress, worn on its own (only a jacket, shoes or accessories go with it)"
    line = f"{_piece(item)} — {category}" if category else _piece(item)
    return f"{line}; {', '.join(details)}" if details else line


_SEPARATES = r"(t-?shirt|top|shirt|sweater|blouse|trousers|jeans|pants|skirt|shorts)"


def _pairs_dress_with_separates(reply: str, wardrobe: list[dict[str, Any]]) -> bool:
    """True when the reply puts an owned dress together with a top or bottom in the same sentence."""
    dresses = [_piece(item) for item in wardrobe if (item.get("category") or "").lower() == "dress"]
    for sentence in re.split(r"(?<=[.!?])\s+", reply.lower()):
        if any(dress in sentence or "dress" in sentence for dress in dresses) and re.search(
                rf"\b(with|and|over|under|pair|add|layer)\b.*\b{_SEPARATES}\b|\b{_SEPARATES}\b.*\b(with|and|over|under)\b.*dress",
                sentence):
            return True
    return False


def stylist_reply(*, message: str, user: dict[str, Any], wardrobe: list[dict[str, Any]],
                  recommendation: dict[str, Any] | None,
                  conversation_history: list[dict[str, str]], wants_outfit: bool,
                  fallback: str | None = None, occasion: str | None = None,
                  trace: dict[str, Any] | None = None,
                  style_context: dict[str, Any] | None = None) -> str:
    """Chat with the local model as a stylist that knows the user's wardrobe.

    Model failures (missing weights, busy) are raised so the API reports them. A reply that
    names a garment the user doesn't own is regenerated once; if the second reply does too,
    the deterministic ``fallback`` is returned instead (4.5). ``trace``, when given, is
    filled in with what happened (for logs and scripts/evaluate_chat_grounding.py).
    """
    trace = trace if trace is not None else {}
    if (wants_outfit and recommendation is None and style_context and style_context.get("look")
            and fallback and fallback.strip()):
        # Nothing owned suits the occasion: the dress-code reply is exact, and a small model
        # tends to fill the gap with unsuitable owned pieces (jeans for Diwali).
        trace.update(attempts=0, first_invented=[], final_invented=[], source="dress_code")
        return fallback[:1200]
    owned_ids = {str(item.get("item_id")) for item in wardrobe if item.get("item_id")}
    if recommendation is not None:
        selected_ids = {str(item_id) for item_id in recommendation.get("item_ids", [])}
        if not selected_ids or not selected_ids.issubset(owned_ids):
            raise LocalModelError("Recommendation failed the owned-wardrobe validation.")

    name = (user.get("fullName") or "").split(" ")[0].title() or "the user"
    wardrobe_text = "\n".join(f"- {_describe(item)}" for item in wardrobe[:40]) or "- (nothing uploaded yet)"
    outfit_text = ""
    if recommendation is not None and recommendation.get("items"):
        pieces = " + ".join(_piece(item) for item in recommendation["items"])
        is_dress = any((item.get("category") or "").lower() == "dress" for item in recommendation["items"])
        outfit_text = (
            f"\nYou have chosen this outfit for {occasion or 'this request'}, and its photo is shown under "
            f"your reply: {pieces}.\n"
            "Recommend it in your own voice (say \"I'd go with...\" or \"wear your...\"; never say the app "
            "picked it), name each piece, and explain why it works for the occasion: colours, contrast and "
            "how dressy it feels, in 2 or 3 sentences. Do not suggest a second outfit.\n"
            + ("This outfit is a dress: do not suggest adding any top, t-shirt, sweater or bottom to it; "
               "only a jacket, shoes or accessories.\n" if is_dress else "")
        )
    guidance = retrieve_guidance(f"{message} {occasion or ''}", limit=3)
    guidance_text = ""
    if guidance:
        notes = " ".join(entry["guidance"] for entry in guidance if entry.get("guidance"))
        guidance_text = f"\nBackground styling notes you may draw on: {notes}"

    history = [
        {"role": "assistant" if turn.get("role") == "assistant" else "user",
         # Earlier looping replies are stored as-is; feeding them back makes the model loop again.
         "content": _drop_repeats(str(turn.get("content", "")))[:600]}
        for turn in conversation_history[-8:]
        if str(turn.get("content", "")).strip()
    ]
    system_prompt = SYSTEM_PROMPT.format(
        name=name, wardrobe=wardrobe_text, outfit=outfit_text, guidance=guidance_text,
        style=_style_text(name, occasion, style_context),
    )
    if recommendation is not None and recommendation.get("items"):
        chosen = " + ".join(_piece(item) for item in recommendation["items"])
        user_turn = (f"{message}\n\n(The outfit shown under your reply is: {chosen}. Recommend exactly "
                     "this outfit as your main suggestion.)")
    else:
        user_turn = message
    response = generate_response(
        user_turn, system_prompt=system_prompt, history=history, max_tokens=260, temperature=0.7,
    )
    if _pairs_dress_with_separates(response, wardrobe):
        # Small models sometimes ignore the dress rule; ask once more with the mistake pointed out.
        response = generate_response(
            f"{user_turn}\n\n(Note: a dress is worn on its own. Do not pair the dress with a t-shirt, top, "
            "sweater, trousers, jeans or skirt; only suggest a jacket, shoes or accessories with it.)",
            system_prompt=system_prompt, history=history, max_tokens=260, temperature=0.5,
        )
    response = _plain(response)
    trace.update(attempts=1, first_invented=invented_garments(response, wardrobe), source="model")
    invented = trace["first_invented"]
    if response and invented:
        owned = "; ".join(_piece(item) for item in wardrobe[:40]) or "nothing yet"
        response = _plain(generate_response(
            f"{user_turn}\n\n(Note: {', '.join(invented)} {'is' if len(invented) == 1 else 'are'} not in "
            f"{name}'s wardrobe. Only mention clothes they own: {owned}. Anything else must be phrased as "
            "\"if you have ...\".)",
            system_prompt=system_prompt, history=history, max_tokens=260, temperature=0.5,
        ))
        invented = invented_garments(response, wardrobe)
        trace["attempts"] = 2
    trace["final_invented"] = invented if response else []
    if response and not invented:
        return response[:1200]
    if fallback and fallback.strip():
        if invented:
            LOGGER.info("Chat reply named unowned garments %s twice; using the deterministic reply", invented)
        trace["source"] = "fallback"
        return fallback[:700]
    if invented:
        raise LocalModelError("Local model response named clothes that are not in the wardrobe.")
    raise LocalModelError("Local model returned an empty response.")


def _plain(response: str) -> str:
    """The app renders plain text, so strip markdown emphasis and heading marks.

    Also drops repeated sentences: a looping model otherwise fills the reply with the same
    sentence until the token limit.
    """
    response = re.sub(r"(?m)^\s*#+\s*", "", response)
    return _drop_repeats(re.sub(r"\*\*|__|`", "", response).strip())


def _drop_repeats(text: str) -> str:
    """Keep the first copy of each sentence; drop a trailing fragment cut off by max_tokens.

    A reply without any repeated sentence and ending in punctuation is returned unchanged.
    """
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    seen: set[str] = set()
    kept: list[str] = []
    for sentence in sentences:
        key = re.sub(r"[^a-z0-9 ]", "", sentence.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        kept.append(sentence)
    if len(kept) < len(sentences) and len(kept) > 1 and not re.search(r"[.!?][\"')]*$", kept[-1]):
        kept.pop()  # the loop was cut off mid-sentence by the token limit
    return " ".join(kept)


PICK_SCHEMA = {
    "type": "object",
    "properties": {"choice": {"type": "integer"}},
    "required": ["choice"],
}

PICK_SYSTEM_PROMPT = """You are an expert personal stylist choosing ONE outfit from a numbered list of \
outfits the user already owns. Think like a stylist: match how dressy the outfit is to the occasion \
(for example a dress or a darker, sharper look for a date or party; a neat, simple, layered look for a \
meeting or office; comfortable, easy pieces for travel), use colour and contrast well, and follow any \
wish the user expressed (bolder, simpler, a colour, warmer). Prefer an outfit that has not already been \
suggested in this chat, unless the user asks for the same one. Answer only with JSON: {"choice": <number>}."""


def pick_outfit(*, message: str, occasion: str, candidates: list[dict[str, Any]],
                conversation_history: list[dict[str, str]],
                already_shown: list[set[str]]) -> int:
    """Let the chat model pick the best candidate for the user's request; 0 if it cannot."""
    if len(candidates) < 2:
        return 0
    lines = []
    for number, candidate in enumerate(candidates, start=1):
        pieces = " + ".join(_piece(item) for item in candidate.get("items", []))
        shown = set(map(str, candidate.get("item_ids", []))) in already_shown
        lines.append(f"{number}. {pieces}" + (" (already suggested in this chat)" if shown else ""))
    recent = "\n".join(
        f"{turn.get('role')}: {str(turn.get('content', ''))[:200]}" for turn in conversation_history[-4:]
    )
    prompt = (
        (f"Recent chat:\n{recent}\n\n" if recent else "")
        + f'User\'s request: "{message}"\nOccasion: {occasion}\n\nOutfits they own:\n' + "\n".join(lines)
        + "\n\nWhich number is the best outfit for this request?"
    )
    try:
        raw = generate_response(
            prompt, system_prompt=PICK_SYSTEM_PROMPT, max_tokens=20, temperature=0.2,
            response_format={"type": "json_object", "schema": PICK_SCHEMA},
        )
        choice = int(json.loads(raw)["choice"])
    except (LocalModelError, ValueError, TypeError, KeyError):
        return 0
    return choice - 1 if 1 <= choice <= len(candidates) else 0
