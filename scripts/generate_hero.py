#!/usr/bin/env python
"""Generate the hero image for the home page using google/gemini-2.5-flash-image.

Run once, commit the result:
    uv run python scripts/generate_hero.py

Output: assets/hero.png
"""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

REPO_ROOT = Path(__file__).parent.parent
OUTPUT = REPO_ROOT / "assets" / "hero.png"
MODEL = "google/gemini-2.5-flash-image"

PROMPT = (
    "A seamless wide-format pattern on a pure black background. "
    "Interconnected hexagonal circuit-board lines forming a flowing geometric network, "
    "similar to a PCB trace layout. Lines are thin, sharp, green (#6EE87E). "
    "At random junctions along the lines, small bright circular light nodes glow "
    "with an intense vivid green (#00FF66) centre and a soft wide green halo/bloom around them. "
    "The overall feel is futuristic, technical, dark. No text. No gradients in the background. "
    "Wide 3:1 aspect ratio, landscape orientation."
)


def main() -> int:
    load_dotenv(REPO_ROOT / ".env")

    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        print("ERROR: OPENROUTER_API_KEY not set in .env", file=sys.stderr)
        return 2

    base_url = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    client = OpenAI(api_key=api_key, base_url=base_url)

    print(f"Calling {MODEL}...")
    response = client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "user", "content": PROMPT}],
        extra_body={"modalities": ["image", "text"]},
    )

    raw = response.model_dump()
    message = raw["choices"][0]["message"]
    content = message.get("content", "")
    images = message.get("images") or []

    b64_data: str | None = None

    # OpenRouter returns image data in message.images list
    if images:
        first = images[0]
        if isinstance(first, str):
            b64_data = first.split(",", 1)[-1] if "," in first else first
        elif isinstance(first, dict):
            # {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}
            if first.get("type") == "image_url" and isinstance(first.get("image_url"), dict):
                url = first["image_url"].get("url", "")
            else:
                url = first.get("url") or first.get("data", "")
            b64_data = url.split(",", 1)[-1] if "," in url else url

    # Fallback: content might be a data URI
    if not b64_data and isinstance(content, str) and content.startswith("data:image"):
        b64_data = content.split(",", 1)[1]

    if not b64_data:
        print("ERROR: Could not extract image data.", file=sys.stderr)
        print("images field:", json.dumps(images, indent=2, default=str))
        print("content:", repr(content[:200]))
        return 3

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_bytes(base64.b64decode(b64_data))
    print(f"Saved: {OUTPUT} ({OUTPUT.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
