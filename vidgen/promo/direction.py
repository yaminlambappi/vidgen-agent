"""Compile a chosen concept and requested camera style into the existing storyboard."""
from .storyboard import Storyboard

MOVES = {
    "locked": ("static", "Lock the axis and horizon. Let the subject cross center and settle."),
    "macro": ("push_in", "Move slowly along the lens axis. Hand focus from the foreground to the detail and stop."),
    "track": ("pan_right", "Track left to right with foreground parallax. Land on the subject in the right third."),
    "reveal": ("pull_back", "Pull back from a foreground occlusion. Stop when the full subject clears it."),
}


def direct(plan, brief, concept_id, *, local):
    preference = brief.camera_style.casefold()
    aliases = {"locked": ("locked", "still", "static", "tripod"), "track": ("track", "parallax"),
               "macro": ("macro", "focus", "close"), "reveal": ("reveal", "pull back")}
    requested = next((key for key, words in aliases.items() if any(word in preference for word in words)), None)
    shots = []
    for i, shot in enumerate(plan.shots):
        if shot.source == "end_card":
            shots.append(shot)
            continue
        move = requested or tuple(MOVES)[(i + concept_id - 1) % len(MOVES)]
        motion, intent = MOVES[move]
        changes = {"motion": motion}
        action = shot.visual
        if local and shot.source == "client_video" and brief.clip_actions:
            action = brief.clip_actions[shot.asset_index - 1]
            changes.update(edit_technique="trim", crop_variant=0)
            if not brief.uses_voiceover:
                # Make space for the action. Reserve copy for the question and its answer.
                line = shot.headline if i == 0 else ""
                if i == len(plan.shots) - 2 and brief.headlines:
                    line = brief.headlines[-1]
                changes.update(headline=line, text_layer="headline" if line else "none")
        elif local:
            if brief.uses_voiceover and shot.source == "ken_burns_accent" and shot.voiceover:
                changes.update(source="image_to_video", edit_technique="trim")
            changes["crop_variant"] = (i + concept_id - 1) % 5
        changes["visual"] = f"{action} {intent}" if len(action) + len(intent) < 450 else action
        shots.append(shot.model_copy(update=changes))
    return Storyboard.model_validate({"shots": [s.model_dump() for s in shots]}).for_brief(brief)
