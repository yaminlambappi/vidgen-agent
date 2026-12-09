"""Local approval page. Radios record a choice. A pre-checked radio is only the highest rank."""
from __future__ import annotations

import html
from pathlib import Path


def _page(title: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin: 0; background: #12140f; color: #efe7d6; font: 16px/1.45 Georgia, "Iowan Old Style", serif; }}
  header, main {{ max-width: 1100px; margin: 0 auto; padding: 28px 22px; }}
  header {{ border-bottom: 1px solid #3a3428; }}
  h1 {{ font-weight: 500; font-size: 28px; margin: 0 0 8px; }}
  h2 {{ font-weight: 500; font-size: 20px; margin: 0 0 8px; }}
  p.note {{ color: #d7c7a4; }}
  .rank {{ letter-spacing: 0.08em; text-transform: uppercase; font: 12px/1.2 ui-sans-serif, system-ui, sans-serif; color: #b9a88a; }}
  article {{ display: grid; grid-template-columns: 220px 1fr; gap: 18px; padding: 22px 0; border-bottom: 1px solid #2c291f; }}
  figure {{ margin: 0; }}
  img, video {{ width: 220px; background: #000; display: block; }}
  figcaption {{ font: 12px/1.3 ui-sans-serif, system-ui, sans-serif; color: #b9a88a; margin-top: 6px; }}
  label.choice {{ display: flex; gap: 10px; align-items: flex-start; margin: 8px 0; }}
  .scores {{ font: 13px/1.4 ui-sans-serif, system-ui, sans-serif; color: #d7c7a4; }}
  .shot {{ margin-top: 28px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 14px; }}
  .card {{ background: #1b1d16; padding: 10px; }}
  code {{ font-family: ui-monospace, monospace; font-size: 13px; }}
</style>
</head>
<body>
<header>
  <h1>{html.escape(title)}</h1>
  <p class="note">Scores rank the options. They do not approve anything. A preselected radio is the highest automated rank, not your decision.</p>
</header>
<main>
{body}
</main>
</body>
</html>
"""


def _concept_article(concept: dict) -> str:
    scores = concept["scores"]
    swatch = concept.get("swatch")
    figure = ""
    if swatch:
        figure = (
            f"<figure><img src=\"{html.escape(swatch)}\" alt=\"\">"
            "<figcaption>Color swatch for this concept. Not a keyframe and not footage.</figcaption></figure>"
        )
    else:
        figure = "<figure><figcaption>No image at this gate.</figcaption></figure>"
    return f"""
<article>
  {figure}
  <div>
    <p class="rank">Rank {int(concept['rank'])} · concept {int(concept['index'])} · {html.escape(concept['device'])}</p>
    <h2>{html.escape(concept['title'])}</h2>
    <p><strong>Emotional idea.</strong> {html.escape(concept['emotional_idea'])}</p>
    <p><strong>Visual device.</strong> {html.escape(concept['visual_device'])}</p>
    <p><strong>Reveal.</strong> {html.escape(concept['reveal'])}</p>
    <p><strong>Final image.</strong> {html.escape(concept['final_image'])}</p>
    <p class="scores">Originality {scores['originality']} · emotional payoff {scores['emotional_payoff']} · producibility {scores['producibility']} · total {scores['total']}</p>
    <label class="choice"><input type="radio" name="concept" value="{int(concept['index'])}"> Choose concept {int(concept['index'])}</label>
  </div>
</article>
"""


def concept_board(concepts: list[dict], *, out_hint: str) -> str:
    ordered = sorted(concepts, key=lambda item: item["rank"])
    body = [
        "<p>Pick one concept, then rerun with that number. Example:</p>",
        f"<p><code>python -m vidgen.cli cinematic --out {html.escape(out_hint)} --concept {int(ordered[0]['index'])} --simulation</code></p>",
        "<p>The command continues only the concept you pass. The rank order above is not a selection.</p>",
    ]
    body.extend(_concept_article(concept) for concept in ordered)
    return _page("Cinematic concepts", "\n".join(body))


def _checked(is_top: bool) -> str:
    return " checked" if is_top else ""


def keyframe_board(shots: list[dict], *, out_hint: str) -> str:
    blocks = [
        "<p>Pick one still per shot. The preselected radio is the highest measured rank for that shot.</p>",
        f"<p><code>python -m vidgen.cli cinematic --out {html.escape(out_hint)} --keyframes 1=1,2=1 --simulation</code></p>",
        "<p>Replace the pairs with your choices. A pre-checked radio is not approval.</p>",
    ]
    for shot in shots:
        cards = []
        for candidate in shot["candidates"]:
            cards.append(
                "<div class=\"card\">"
                f"<img src=\"{html.escape(candidate['src'])}\" alt=\"\">"
                f"<label class=\"choice\"><input type=\"radio\" name=\"shot-{int(shot['index'])}\" "
                f"value=\"{int(candidate['index'])}\"{_checked(candidate['top'])}> "
                f"Candidate {int(candidate['index'])}</label>"
                f"<p class=\"scores\">Rank {int(candidate['rank'])}. Contrast {candidate['contrast']}. "
                f"This number only orders the stills.</p>"
                "</div>"
            )
        hero = " · hero" if shot.get("hero") else ""
        blocks.append(
            f"<section class=\"shot\"><h2>Shot {int(shot['index'])}{hero} · {html.escape(shot['role'])}</h2>"
            f"<div class=\"grid\">{''.join(cards)}</div></section>"
        )
    return _page("Keyframe picks", "\n".join(blocks))


def take_board(shots: list[dict], *, out_hint: str) -> str:
    blocks = [
        "<p>Pick one take per shot. The preselected radio is the highest motion rank. "
        "The film will use the marked window inside the take, not the whole clip.</p>",
        f"<p><code>python -m vidgen.cli cinematic --out {html.escape(out_hint)} --takes 1=1,2=1 --simulation</code></p>",
    ]
    for shot in shots:
        cards = []
        for take in shot["takes"]:
            cards.append(
                "<div class=\"card\">"
                f"<video src=\"{html.escape(take['src'])}\" controls muted preload=\"metadata\"></video>"
                f"<label class=\"choice\"><input type=\"radio\" name=\"shot-{int(shot['index'])}\" "
                f"value=\"{int(take['index'])}\"{_checked(take['top'])}> "
                f"Take {int(take['index'])}</label>"
                f"<p class=\"scores\">Rank {int(take['rank'])}. Motion score {take['motion_score']}. "
                f"Window {take['window_start']}s–{take['window_end']}s of a {take['source_duration']}s clip. "
                f"Mode {html.escape(str(take['mode']))}. Source {html.escape(str(take.get('source', '')))}. "
                f"Seed {int(take['seed'])}.</p>"
                "</div>"
            )
        hero = " · hero" if shot.get("hero") else ""
        blocks.append(
            f"<section class=\"shot\"><h2>Shot {int(shot['index'])}{hero}</h2>"
            f"<div class=\"grid\">{''.join(cards)}</div></section>"
        )
    return _page("Take picks", "\n".join(blocks))


def write_board(path: Path, html_text: str) -> None:
    path.write_text(html_text, encoding="utf-8")
