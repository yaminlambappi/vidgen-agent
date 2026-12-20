"""
Cinematography and advertising knowledge base for the VidGen intelligence layer.

This module provides curated, original summaries of filmmaking principles
organized by industry category and shot objective. Knowledge is retrieved
selectively based on the project category — it is never indiscriminately
inserted into every prompt.

All content is original summary material, not copied from copyrighted sources.
"""
from __future__ import annotations

import re

# ── Category taxonomy ──────────────────────────────────────────────────────────

CATEGORIES = frozenset({
    "technology",
    "food_and_beverage",
    "luxury",
    "fashion",
    "real_estate",
    "corporate",
    "fitness_and_health",
    "restaurant",
    "retail",
    "automotive",
    "generic",
})

# ── Knowledge entries ──────────────────────────────────────────────────────────
# Each entry: category, topic, content (original summary)

_KNOWLEDGE: list[dict] = [
    # ── Technology advertising ─────────────────────────────────────────────────
    {
        "category": "technology",
        "topic": "interface and screen visualization",
        "content": (
            "Show interfaces through the user's experience, not the product itself. "
            "A hand reaching for a keyboard, a face reading with recognition — the human reaction "
            "proves the technology works. Direct screen recordings feel mechanical; "
            "the solution is a person whose posture and expression tells the story."
        ),
    },
    {
        "category": "technology",
        "topic": "abstraction and metaphor",
        "content": (
            "Abstract concepts (speed, intelligence, connection) require concrete visual anchors. "
            "Light traveling between points, hands passing objects, the moment a tangle resolves — "
            "these translate invisible processes into observable motion. Avoid generic data visualizations "
            "and floating numbers, which communicate nothing specific."
        ),
    },
    {
        "category": "technology",
        "topic": "trust and precision",
        "content": (
            "Precision tools demand precise cinematography: controlled focus pulls that land exactly, "
            "camera movements that stop when the subject is revealed, lighting that shows material "
            "quality without overexposing. Trust is built through restraint — one clean, deliberate "
            "shot communicates confidence better than rapid-fire cuts."
        ),
    },
    # ── Food and beverage ──────────────────────────────────────────────────────
    {
        "category": "food_and_beverage",
        "topic": "appetite appeal fundamentals",
        "content": (
            "Food films succeed through three elements: natural steam or movement (evidence of freshness), "
            "realistic imperfection (a sesame seed off-center, a slight pour splash), and motivated light "
            "that shows texture without flattening. Overhead shots establish context; "
            "close angles at 15–30 degrees to the food surface maximize the appetite appeal of texture."
        ),
    },
    {
        "category": "food_and_beverage",
        "topic": "liquid and pour",
        "content": (
            "Pours and splashes require high frame rate capture (120fps minimum) and backlit or "
            "side-lit composition to make liquid luminous. The entry point of a liquid into a container "
            "is the moment — that frame must be pristine. Build up to the pour with anticipation shots "
            "(the glass, the hand, the vessel), then deliver a clean pour held for recognition."
        ),
    },
    {
        "category": "food_and_beverage",
        "topic": "environment and atmosphere",
        "content": (
            "The setting communicates the brand's values before the food is visible. "
            "A marble counter implies premium; a weathered wooden surface implies artisanal. "
            "Steam rising from a surface, a window with morning light, the texture of a linen napkin — "
            "these atmospheric shots give the food context and the viewer a place to be."
        ),
    },
    # ── Luxury products ────────────────────────────────────────────────────────
    {
        "category": "luxury",
        "topic": "restraint and negative space",
        "content": (
            "Luxury communicates through what is absent as much as what is present. "
            "A single object, centered, in deep shadow with one motivated light source. "
            "The camera moves slowly and stops early. The viewer's eye is not guided — it discovers. "
            "Cuts are rare; when they occur, the rhythm is so deliberate that each cut is an event."
        ),
    },
    {
        "category": "luxury",
        "topic": "material and texture",
        "content": (
            "The physical quality of luxury goods is communicated through texture. "
            "A macro lens moving across leather grain, the shimmer of brushed metal, the way light "
            "bends through glass — these shots require precise lighting angle (often 15–20 degrees) "
            "and a camera move slow enough that the texture reads clearly before the frame changes."
        ),
    },
    {
        "category": "luxury",
        "topic": "time and longevity",
        "content": (
            "Luxury brands often trade in heritage and permanence. The cinematographic language "
            "for longevity is stillness with evidence of time: morning light that has traveled a long way, "
            "a surface worn smooth by use, a hand that belongs to someone who knows this object well. "
            "Avoid anything that looks instant or disposable."
        ),
    },
    # ── Restaurant ─────────────────────────────────────────────────────────────
    {
        "category": "restaurant",
        "topic": "atmosphere and arrival",
        "content": (
            "The first frame of a restaurant film must communicate the feeling of arriving: "
            "the warmth of light seen through glass from outside, the first sound of ambient noise, "
            "the threshold crossed. This is the emotional contract with the viewer. "
            "Shoot the door, the entry, the transition from outside to inside."
        ),
    },
    {
        "category": "restaurant",
        "topic": "people and service",
        "content": (
            "People bring restaurants to life. Anonymous hands placing a plate, the motion of "
            "a pour, a table in conversation (shot from behind so faces are not identifiable) — "
            "these shots communicate hospitality without requiring recognizable individuals. "
            "The quality of service is visible in the quality of motion: deliberate, unhurried, precise."
        ),
    },
    # ── Real estate ────────────────────────────────────────────────────────────
    {
        "category": "real_estate",
        "topic": "light and space",
        "content": (
            "Real estate cinematography is fundamentally about light transforming space. "
            "Shoot at golden hour when practical for exteriors; for interiors, control "
            "window exposure carefully so both the room and the view outside are legible. "
            "Wide establishing shots give scale; medium shots at doorways give the feeling of passage."
        ),
    },
    {
        "category": "real_estate",
        "topic": "aspiration and life",
        "content": (
            "An empty property tells buyers nothing about how they will live. "
            "Morning light on a kitchen counter, steam from a coffee cup, books on a shelf — "
            "these anonymous life details help viewers imagine occupancy. "
            "The goal is not documentation but projection: this is your life, here."
        ),
    },
    # ── Corporate ──────────────────────────────────────────────────────────────
    {
        "category": "corporate",
        "topic": "people without faces",
        "content": (
            "Corporate films work best when they show people at work without requiring recognizable faces. "
            "A focused hand on a keyboard, a room in quiet concentration, two people collaborating "
            "seen from above or behind — these shots communicate culture without exposing individuals. "
            "The audience reads competence through posture, environment, and deliberate motion."
        ),
    },
    {
        "category": "corporate",
        "topic": "scale and precision",
        "content": (
            "Corporate scale is communicated through contrast: an individual in a large space, "
            "a close detail that reveals the organization's work ethic, a wide frame that shows "
            "how many people are involved. Scale contrast in a single shot (a small object "
            "against a large empty background) is more efficient than multiple establishing shots."
        ),
    },
    # ── Generic (all categories) ───────────────────────────────────────────────
    {
        "category": "generic",
        "topic": "composition fundamentals",
        "content": (
            "Every frame is a decision about what to include and exclude. "
            "The rule of thirds is a starting point, not a rule: place subjects at intersections "
            "when you want stability; move them to edges when you want tension. "
            "Negative space is active — it creates expectation and gives the eye room to rest. "
            "Lead space (empty space in the direction of movement) implies continuation."
        ),
    },
    {
        "category": "generic",
        "topic": "motivated camera movement",
        "content": (
            "Every camera move must have a reason. A push-in accompanies discovery or revelation. "
            "A pull-back follows a moment of recognition. A pan follows a moving subject. "
            "A tilt reveals scale. A camera that moves without motivation distracts from the story. "
            "The most powerful camera move is often a hold — a camera that simply watches."
        ),
    },
    {
        "category": "generic",
        "topic": "pacing and rhythm",
        "content": (
            "Commercial pacing follows emotional rhythm, not clock time. "
            "A slow shot that builds anticipation makes the following fast cut feel earned. "
            "Three cuts in one second works only if the previous ten seconds were slow. "
            "Beat synchronization (cuts on musical impacts) increases energy but should be used "
            "sparingly — a cut on the beat is satisfying; every cut on the beat is exhausting."
        ),
    },
    {
        "category": "generic",
        "topic": "lighting for emotion",
        "content": (
            "Light direction and intensity communicate emotion more reliably than content. "
            "High-key (bright, even light) communicates openness, accessibility, and energy. "
            "Low-key (high contrast, deep shadow) communicates depth, luxury, and tension. "
            "Motivated light (light that appears to come from a visible source) is always more "
            "believable than ambient studio lighting. The shadow side of a face or object "
            "carries as much meaning as the lit side."
        ),
    },
    {
        "category": "generic",
        "topic": "color and emotion",
        "content": (
            "Color grading is an emotional instrument. Warm shadows (+orange) imply memory, "
            "nostalgia, and comfort. Cool shadows (+blue) imply distance, technology, and precision. "
            "Desaturated palettes with one saturated accent direct the eye and communicate premium quality. "
            "Consistent color across all shots of a production communicates coherence and intention."
        ),
    },
    {
        "category": "generic",
        "topic": "transitions and editorial",
        "content": (
            "The cut is the basic unit of editing. A direct cut between two shots creates contrast "
            "or continuation — the story determines which. A match cut (similar shapes or motions "
            "across two unrelated shots) creates metaphor and continuity. J-cuts (audio leads video) "
            "and L-cuts (audio lags video) create temporal texture and reduce the mechanical feel "
            "of cuts on sound. Dissolves signal time passing; use them deliberately."
        ),
    },
    # ── Advertising psychology ─────────────────────────────────────────────────
    {
        "category": "generic",
        "topic": "emotional architecture of advertising",
        "content": (
            "Effective advertising creates an emotional problem before offering a product solution. "
            "The recognition phase (the audience sees their situation accurately reflected) "
            "must precede the resolution phase (the product improves that situation). "
            "Resolution without recognition is a claim. Recognition before resolution is a story."
        ),
    },
    {
        "category": "generic",
        "topic": "call to action design",
        "content": (
            "A call to action is most effective when it arrives after the viewer has already "
            "emotionally invested in the story. The CTA should feel like a natural continuation — "
            "not an interruption. Keep it specific and low-friction. 'Visit us today' is weaker "
            "than a URL, phone number, or one clear action that fits on screen in under five words."
        ),
    },
    # ── Typography ─────────────────────────────────────────────────────────────
    {
        "category": "generic",
        "topic": "on-screen typography",
        "content": (
            "Commercial typography should be readable in three seconds at the target display size. "
            "Use at most two type sizes: a headline and a supporting detail. "
            "Safe margins are 10% from all edges on mobile (9:16) and 7% on widescreen (16:9). "
            "White text with a subtle drop shadow reads on most backgrounds; "
            "colored text requires contrast testing. Never use more than two typefaces in one spot."
        ),
    },
]


# ── Retrieval ──────────────────────────────────────────────────────────────────


def detect_category(brief_text: str) -> str:
    """
    Detect the most relevant knowledge category from a brief description.
    Returns one of the CATEGORIES keys.
    """
    text = brief_text.lower()
    scores: dict[str, int] = {cat: 0 for cat in sorted(CATEGORIES)}

    markers: dict[str, list[str]] = {
        "technology": ["software", "saas", "platform", "app", "data", "api", "ai", "cloud", "tech", "digital", "automation", "lab"],
        "food_and_beverage": ["coffee", "espresso", "food", "drink", "restaurant", "cafe", "bakery", "brew", "culinary", "kitchen", "beverage", "meal", "pastry", "latte"],
        "luxury": ["luxury", "premium", "prestige", "exclusive", "bespoke", "couture", "haute", "artisan watch", "artisan jewelry"],
        "fashion": ["fashion", "clothing", "apparel", "wear", "style", "collection", "garment", "textile"],
        "real_estate": ["real estate", "property", "apartment", "home", "house", "building", "condo", "development"],
        "corporate": ["corporate", "enterprise", "b2b", "consulting", "professional services", "firm", "agency"],
        "fitness_and_health": ["fitness", "gym", "health", "wellness", "sport", "training", "workout", "yoga", "nutrition"],
        "restaurant": ["restaurant", "dining", "bistro", "eatery", "menu", "chef", "cuisine"],
        "retail": ["retail", "store", "shop", "product", "merchandise", "ecommerce", "consumer"],
        "automotive": ["automotive", "car", "vehicle", "drive", "fleet", "auto", "electric vehicle"],
    }

    for cat, words in markers.items():
        for word in words:
            if re.search(r"\b" + re.escape(word) + r"\b", text):
                scores[cat] += 1

    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] > 0 else "generic"


def retrieve(category: str, topics: list[str] | None = None, max_entries: int = 4) -> list[dict]:
    """
    Retrieve relevant knowledge entries for a category and optional topic list.

    Always includes generic entries. Topic filtering uses substring matching.
    Returns at most max_entries entries to avoid context stuffing.
    """
    category = category if category in CATEGORIES else "generic"
    results = []

    # Category-specific entries first
    for entry in _KNOWLEDGE:
        if entry["category"] == category:
            if topics is None or any(t.lower() in entry["topic"].lower() for t in topics):
                results.append(entry)

    # Fill with generic entries
    for entry in _KNOWLEDGE:
        if entry["category"] == "generic" and len(results) < max_entries:
            if entry not in results:
                results.append(entry)

    return results[:max_entries]


def knowledge_block(category: str, topics: list[str] | None = None, max_entries: int = 3) -> str:
    """
    Return a formatted string of relevant knowledge for prompt injection.

    Only call this when knowledge is relevant to the specific shot or operation.
    Do not inject into every prompt.
    """
    entries = retrieve(category, topics, max_entries)
    if not entries:
        return ""
    lines = ["Cinematography knowledge relevant to this project:"]
    for entry in entries:
        lines.append(f"- {entry['topic'].replace('_', ' ').title()}: {entry['content']}")
    return "\n".join(lines)
