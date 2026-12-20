"""Vision grounding: find a described target on a Set-of-Mark screenshot."""

from __future__ import annotations

import json
from typing import Any

from config import settings
from core import llm
from core.schemas import VisionLocateResult


def locate_on_screen(
    target_description: str,
    screenshot_b64: str,
    screen_width: int,
    screen_height: int,
    ui_elements: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ui_hint = json.dumps(
        [{"ref": e["index"], "role": e["role"], "label": e["label"], "x": e["x"], "y": e["y"]} for e in (ui_elements or [])[:60]],
        ensure_ascii=False,
    )
    prompt = (
        f"Screen logical size is {screen_width}x{screen_height}.\n"
        "Interactive elements are boxed in green with RED numbered tags [0], [1], ... and a coordinate grid is drawn.\n"
        f"Element list: {ui_hint}\n\n"
        f'Locate: "{target_description}"\n'
        "If it matches a numbered tag, return element_ref N (and its x, y). Otherwise element_ref null and logical x, y from the grid. "
        "If it is not visible, found=false. JSON only."
    )
    try:
        data = llm.json_call(
            settings.llm_model,
            "You ground UI targets on screenshots precisely.",
            [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{screenshot_b64}"}}],
            VisionLocateResult.model_json_schema(),
            "vision_locate",
            max_tokens=300,
        )
        return VisionLocateResult.model_validate(data).model_dump()
    except Exception as e:
        return {"found": False, "element_ref": None, "x": 0, "y": 0, "reason": f"שגיאה בפענוח מיקום: {e}"}
