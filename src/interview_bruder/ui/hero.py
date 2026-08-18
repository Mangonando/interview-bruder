"""Animated circuit-board hero banner for st.markdown(unsafe_allow_html=True)."""

from __future__ import annotations

import random

_SEED = 42
_W = 1200
_H = 380
_LINE = "#6EE87E"
_GLOW = "#39FF14"
_BG = "#000000"
_PEACH = "#F5EAD8"


def hero_html() -> str:
    """Return hero HTML for use with st.markdown(unsafe_allow_html=True)."""
    rng = random.Random(_SEED)  # noqa: S311

    traces: list[list[tuple[float, float]]] = []
    dots: list[tuple[float, float, float]] = []

    n_traces = 8
    for i in range(n_traces):
        base_y = _H * (i + 1) / (n_traces + 1)
        x, y = 0.0, base_y
        pts: list[tuple[float, float]] = [(x, y)]

        while x < _W:
            x = min(x + rng.randint(70, 200), float(_W))
            pts.append((x, y))
            if x >= _W:
                break
            dy = rng.choice([-35, -25, 25, 35])
            dx = abs(dy) * rng.uniform(1.0, 1.8)
            dots.append((x, y, rng.uniform(0.0, 4.0)))
            x = min(x + dx, float(_W))
            y = max(18.0, min(_H - 18.0, y + dy))
            pts.append((x, y))

        traces.append(pts)

    # ── SVG content ───────────────────────────────────────────────────────────
    path_els = "".join(
        f'<path d="M {" L ".join(f"{px:.1f},{py:.1f}" for px, py in pts)}" '
        f'stroke="{_LINE}" stroke-width="1.5" fill="none" opacity="0.7"/>'
        for pts in traces
    )

    dot_els = "".join(
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="12" fill="{_GLOW}" opacity=".12"'
        f' filter="url(#ibhg)" style="animation:ibh{idx} 2s ease-in-out {delay:.2f}s infinite"/>'
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="3" fill="{_GLOW}" opacity=".12"'
        f' style="animation:ibh{idx} 2s ease-in-out {delay:.2f}s infinite"/>'
        for idx, (cx, cy, delay) in enumerate(dots)
    )

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%"'
        f' viewBox="0 0 {_W} {_H}" preserveAspectRatio="xMidYMid slice"'
        f' style="position:absolute;inset:0;">'
        f"<defs>"
        f'<filter id="ibhg" x="-200%" y="-200%" width="500%" height="500%">'
        f'<feGaussianBlur in="SourceGraphic" stdDeviation="8"/>'
        f"</filter>"
        f"</defs>"
        f'<rect width="{_W}" height="{_H}" fill="{_BG}"/>'
        f"{path_els}{dot_els}"
        f"</svg>"
    )

    # ── Keyframes (one per dot for independent delays) ────────────────────────
    kf = "".join(
        f"@keyframes ibh{idx}{{0%,100%{{opacity:.12}}50%{{opacity:1}}}}" for idx in range(len(dots))
    )

    return (
        f"<style>"
        f"{kf}"
        f"</style>"
        # Hero breaks out to full viewport width using the CSS breakout trick.
        # Does NOT touch .main overflow (the scroll container) — only the hero div itself.
        f'<div style="'
        f"position:relative;"
        f"width:100vw;"
        f"left:50%;"
        f"transform:translateX(-50%);"
        f"height:420px;"
        f"overflow:hidden;"
        f"margin-top:-5rem;"
        f"margin-bottom:1rem;"
        f'">'
        # Circuit SVG
        + svg
        # Dark fade overlay
        + '<div style="position:absolute;inset:0;background:rgba(0,0,0,0.55);'
        'pointer-events:none;"></div>'
        # Centered text
         + f'<div style="position:absolute;inset:0;display:flex;flex-direction:column;'
        f"align-items:center;justify-content:center;text-align:center;padding:1rem;pointer-events:none;"
        f'">'
        f'<h1 style="color:{_PEACH};font-size:clamp(2.8rem,6vw,5rem);margin:0;'
        f'font-weight:800;letter-spacing:-0.02em;line-height:1.1;">Interview Bruder</h1>'
        f'<p style="color:{_PEACH};font-size:clamp(1rem,2.5vw,1.4rem);margin:0.8rem 0 0 0;">'
        f"Your AI&#8209;powered interview preparation coach"
        f"</p>"
        f"</div>"
        f"</div>"
    )
