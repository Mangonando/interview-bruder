"""Streamlit glue: the only module under src/ permitted to import streamlit.

Pages call these helpers. Business logic never lives here — it lives in pipelines/.
"""

from __future__ import annotations

import contextlib
import os

import streamlit as st
import streamlit.components.v1 as components

from interview_bruder.config import ConfigError, Settings, get_settings
from interview_bruder.security.budget import SessionBudget
from interview_bruder.ui.colors import BLACK, DEEP_GREEN, GREEN, PEACH

_PROMOTED_KEY = "_promoted_secret_names"

_SCALARS = (str, int, float, bool)


def promote_streamlit_secrets(*, override: bool = True) -> set[str]:
    """Copy top-level st.secrets entries into os.environ so pydantic-settings sees them.

    This is what makes st.secrets outrank .env. A missing or unparseable secrets file is
    not an error — local dev uses .env.
    """
    promoted: set[str] = set()
    try:
        items = list(st.secrets.items())
    except Exception:  # noqa: BLE001
        # No .streamlit/secrets.toml (the normal local case), or it failed to parse.
        # Streamlit raises different exception types across versions; treat all as "absent".
        return promoted

    for key, value in items:
        if not isinstance(value, _SCALARS):
            continue  # skip [sections]; nothing in Settings is nested
        name = key.upper()
        if override or name not in os.environ:
            os.environ[name] = str(value)
            promoted.add(name)

    st.session_state[_PROMOTED_KEY] = promoted
    return promoted


# _CHROME_CSS and _NAVBAR_JS are built at import time using the brand palette.
# To retheme, edit colors.py (and keep config.toml in sync).

_CHROME_CSS = f"""
<style>
/* ── Streamlit chrome removal ── */
[data-testid="stSidebar"]        {{ display: none !important; }}
[data-testid="collapsedControl"] {{ display: none !important; }}
[data-testid="stHeader"]         {{ display: none !important; }}
hr                               {{ display: none !important; }}

/* ── Primary button (st.button and st.form_submit_button) ── */
[data-testid="stButton"] button,
[data-testid="stFormSubmitButton"] button {{
    background-color: {GREEN} !important;
    border-color: {GREEN} !important;
    color: {BLACK} !important;
    font-weight: 700 !important;
    transition: box-shadow 0.2s ease !important;
}}
[data-testid="stButton"] button p,
[data-testid="stFormSubmitButton"] button p {{
    color: {BLACK} !important;
    font-weight: 700 !important;
}}
[data-testid="stButton"] button:hover,
[data-testid="stFormSubmitButton"] button:hover {{
    background-color: {GREEN} !important;
    border-color: {GREEN} !important;
    color: {BLACK} !important;
    transform: none !important;
    box-shadow: 0 0 0 2px {GREEN}, 0 0 18px 6px rgba(110,232,126,0.45) !important;
}}
[data-testid="stButton"] button:hover p,
[data-testid="stFormSubmitButton"] button:hover p {{
    color: {BLACK} !important;
}}

/* ── Alert boxes: all types → DEEP_GREEN bg + GREEN text ── */
[data-testid="stAlert"] [role="alert"] {{
    background-color: {DEEP_GREEN} !important;
    border-color: {GREEN} !important;
}}
[data-testid="stAlert"] p,
[data-testid="stAlert"] span,
[data-testid="stAlert"] li {{
    color: {GREEN} !important;
}}
[data-testid="stAlert"] svg {{
    fill: {GREEN} !important;
    color: {GREEN} !important;
}}

/* ── Links ── */
a {{ color: {GREEN} !important; text-decoration: none !important; }}
a:hover {{ color: {PEACH} !important; }}

/* ── Hide heading anchor links (href="#…" = same-page section links) ── */
a[href^="#"] {{ display: none !important; }}

/* ── Force GREEN on all interactive controls (overrides any red default) ── */
/* Slider thumb and filled track */
[data-testid="stSlider"] [role="slider"] {{
    background-color: {GREEN} !important;
    border-color: {GREEN} !important;
}}
[data-testid="stSlider"] [data-baseweb="slider"] div[style*="background"] {{
    background-color: {GREEN} !important;
}}
/* Checkbox — label row: DEEP_GREEN bg + PEACH text; tick box: GREEN */
html body div[data-testid="stCheckbox"] label,
html body div[data-testid="stCheckbox"] > label {{
    background: {DEEP_GREEN} !important;
    background-color: {DEEP_GREEN} !important;
    border-radius: 4px !important;
}}
html body div[data-testid="stCheckbox"] label p,
html body div[data-testid="stCheckbox"] label div p,
html body div[data-testid="stCheckbox"] label span {{
    color: {PEACH} !important;
}}
html body div[data-testid="stCheckbox"] [role="checkbox"],
html body div[data-testid="stCheckbox"] [aria-checked="true"] {{
    background-color: {GREEN} !important;
    border-color: {GREEN} !important;
}}
/* Slider value label and number text */
[data-testid="stSlider"] [class*="ValueContainer"] span,
[data-testid="stSlider"] p {{
    color: {GREEN} !important;
}}

/* ── Spinner: text color; SVG hidden as CSS fallback (JS rebuilds the container) ── */
[data-testid="stSpinner"] p,
[data-testid="stSpinner"] span {{
    color: {GREEN} !important;
}}
[data-testid="stSpinner"] svg {{
    display: none !important;
}}

/* ── Multiselect: hide the clear-all ⊗ button ── */
[data-baseweb="select"] [data-baseweb="clearIcon"],
[data-baseweb="select"] [role="button"][aria-label*="clear" i] {{ display: none !important; }}

/* ── Multiselect tags: black text + black × on GREEN background ── */
[data-baseweb="tag"] span {{ color: {BLACK} !important; }}
[data-baseweb="tag"] svg {{ fill: {BLACK} !important; color: {BLACK} !important; }}
[data-baseweb="tag"] button {{ color: {BLACK} !important; }}

/* ── Next-steps footer ── */
.ib-next {{
    display: flex; gap: 2.5rem; flex-wrap: wrap;
    padding: 1.5rem 0 0.5rem 0;
    border-top: 1px solid {DEEP_GREEN}; margin-top: 0.5rem;
}}
.ib-next a {{
    color: {GREEN} !important; text-decoration: none !important;
    font-weight: 600; font-size: 1rem; transition: text-shadow 0.2s ease; cursor: pointer;
}}
.ib-next a:hover {{ color: {GREEN} !important; text-shadow: 0 0 12px rgba(110,232,126,0.75); }}
</style>
"""

# Use __PLACEHOLDER__ substitution to avoid f-string conflicts with JS curly braces.
_NAVBAR_JS = (
    r"""
<script>
(function () {
    /* ibNav re-defined on every page load so it works after Streamlit navigation */
    parent.window.ibNav = function (path) {
        var m = parent.document.getElementById('ib-menu');
        if (m) m.classList.remove('open');
        var sidebar = parent.document.querySelector('[data-testid="stSidebar"]');
        if (sidebar) {
            var links = sidebar.querySelectorAll('a[href]');
            for (var i = 0; i < links.length; i++) {
                try {
                    var p = new URL(links[i].href, parent.location.href).pathname;
                    p = p.replace(/\/$/, '') || '/';
                    var target = path.replace(/\/$/, '') || '/';
                    if (p === target) { links[i].click(); return; }
                } catch (e) {}
            }
        }
        /* Fallback: history pushState */
        parent.window.history.pushState({}, '', path);
        parent.window.dispatchEvent(new PopStateEvent('popstate', { state: {} }));
    };

    /* Click delegation — re-registered each load; parent ref stays in live iframe scope */
    if (parent.window._ibClickHandler) {
        parent.document.removeEventListener('click', parent.window._ibClickHandler, true);
    }
    parent.window._ibClickHandler = function (e) {
        var m = parent.document.getElementById('ib-menu');
        if (e.target.id === 'ib-burger') {
            e.stopPropagation();
            if (m) m.classList.toggle('open');
            return;
        }
        if (e.target.id === 'ib-logo') {
            e.preventDefault();
            e.stopPropagation();
            parent.window.ibNav('/');
            return;
        }
        var link = e.target.closest && e.target.closest('#ib-menu a[href]');
        if (link) {
            e.preventDefault();
            e.stopPropagation();
            parent.window.ibNav(link.getAttribute('href'));
            return;
        }
        var navLink = e.target.closest && e.target.closest('[data-nav]');
        if (navLink) {
            e.preventDefault();
            e.stopPropagation();
            parent.window.ibNav(navLink.getAttribute('data-nav'));
            return;
        }
        if (m && !m.contains(e.target) && e.target.id !== 'ib-burger') {
            m.classList.remove('open');
        }
    };
    parent.document.addEventListener('click', parent.window._ibClickHandler, true);

    /* ── Green spinner + stop button + copy buttons — re-init every page load ── */
    function paintSpinners(root) {
        var spinners = root.querySelectorAll
            ? Array.from(root.querySelectorAll('[data-testid="stSpinner"]')) : [];
        if (root.getAttribute && root.getAttribute('data-testid') === 'stSpinner')
            spinners.unshift(root);
        spinners.forEach(function (spinner) {
            if (spinner.getAttribute('data-ib-spin')) return;
            spinner.setAttribute('data-ib-spin', '1');
            function buildRing() {
                var container = spinner.querySelector('div');
                if (!container || container.querySelector('.ib-ring')) return;
                var textEl = container.querySelector('p');
                var textClone = textEl ? textEl.cloneNode(true) : null;
                while (container.firstChild) container.removeChild(container.firstChild);
                var ring = parent.document.createElement('div');
                ring.className = 'ib-ring';
                ring.style.cssText = [
                    'display:inline-block;flex-shrink:0;',
                    'width:18px;height:18px;',
                    'border:2.5px solid rgba(110,232,126,0.2);',
                    'border-top-color:__GREEN__;',
                    'border-radius:50%;',
                    'animation:ib-spin 0.75s linear infinite;'
                ].join('');
                container.appendChild(ring);
                if (textClone) {
                    textClone.style.setProperty('margin', '0', 'important');
                    textClone.style.setProperty('padding', '0', 'important');
                    textClone.style.setProperty('line-height', '1', 'important');
                    container.appendChild(textClone);
                }
                container.style.setProperty('display', 'flex', 'important');
                container.style.setProperty('align-items', 'center', 'important');
                container.style.setProperty('gap', '10px', 'important');
                container.style.setProperty('margin', '0', 'important');
                container.style.setProperty('padding', '0', 'important');
            }
            buildRing();
            setTimeout(buildRing, 80);
            if (!parent.document.getElementById('ib-stop-btn')) {
                var stopBtn = parent.document.createElement('button');
                stopBtn.id = 'ib-stop-btn';
                stopBtn.innerHTML = '&#9209;';
                stopBtn.title = 'Stop';
                stopBtn.style.cssText = [
                    'background-color:__GREEN__;border:none;border-radius:6px;',
                    'color:#000000;font-weight:700;font-size:1.5rem;line-height:1;',
                    'padding:0.3rem 0.85rem;cursor:pointer;',
                    'transition:box-shadow 0.2s ease;vertical-align:middle;'
                ].join('');
                stopBtn.onmouseenter = function () {
                    stopBtn.style.boxShadow =
                        '0 0 0 2px __GREEN__,0 0 18px 6px rgba(110,232,126,0.45)';
                };
                stopBtn.onmouseleave = function () { stopBtn.style.boxShadow = ''; };
                /* Hide ALL button containers; remember inner <button> elements */
                var allContainers = Array.from(parent.document.querySelectorAll(
                    '[data-testid="stFormSubmitButton"],[data-testid="stButton"]'
                ));
                var hiddenBtns = [];
                allContainers.forEach(function (c) {
                    var btn = c.querySelector('button');
                    if (btn) {
                        btn.style.setProperty('display', 'none', 'important');
                        hiddenBtns.push(btn);
                    }
                });
                var firstContainer = allContainers[0];
                if (firstContainer) {
                    firstContainer.style.display = 'flex';
                    firstContainer.style.alignItems = 'center';
                    firstContainer.appendChild(stopBtn);
                }
                /* If a "Stop …" button exists (e.g. Mock Interview), click it to clear state.
                   Otherwise navigate to the same page — keeps session alive for other pages. */
                stopBtn.onclick = function () {
                    var stopLike = null;
                    for (var i = 0; i < hiddenBtns.length; i++) {
                        if (/^stop/i.test((hiddenBtns[i].textContent || '').trim())) {
                            stopLike = hiddenBtns[i];
                            break;
                        }
                    }
                    if (stopLike) {
                        stopLike.style.removeProperty('display');
                        stopLike.click();
                    } else {
                        parent.window.ibNav(parent.location.pathname);
                    }
                };
                var spinObs = new MutationObserver(function (muts, self) {
                    if (!parent.document.body.contains(spinner)) {
                        var b = parent.document.getElementById('ib-stop-btn');
                        if (b && b.parentNode) b.parentNode.removeChild(b);
                        hiddenBtns.forEach(function (btn) {
                            btn.style.removeProperty('display');
                        });
                        self.disconnect();
                    }
                });
                spinObs.observe(parent.document.body, { childList: true, subtree: true });
            }
        });
    }
    function addCopyBtn(alert) {
        if (alert.getAttribute('data-ib-copy')) return;
        alert.setAttribute('data-ib-copy', '1');
        alert.style.position = 'relative';
        var text = (alert.innerText || alert.textContent || '').trim();
        var btn = parent.document.createElement('button');
        btn.textContent = 'Copy';
        btn.style.cssText = [
            'position:absolute;top:8px;right:8px;',
            'background:__DEEP_GREEN__;color:__GREEN__;',
            'border:1px solid __GREEN__;border-radius:4px;',
            'padding:2px 10px;font-size:.72rem;cursor:pointer;',
            'transition:background 0.15s;'
        ].join('');
        btn.onmouseenter = function () { btn.style.background = '#122e1e'; };
        btn.onmouseleave = function () { btn.style.background = '__DEEP_GREEN__'; };
        btn.onclick = function () {
            navigator.clipboard.writeText(text);
            btn.textContent = 'Copied';
            setTimeout(function () { btn.textContent = 'Copy'; }, 1500);
        };
        alert.appendChild(btn);
    }
    function scanAlerts(root) {
        root.querySelectorAll(
            '[data-testid="stAlert"]:not([data-ib-copy])'
        ).forEach(addCopyBtn);
    }
    if (parent.window._ibObserver) { parent.window._ibObserver.disconnect(); }
    parent.window._ibObserver = new MutationObserver(function (muts) {
        muts.forEach(function (m) {
            m.addedNodes.forEach(function (n) {
                if (n.nodeType !== 1) return;
                paintSpinners(n);
                scanAlerts(n);
                if (n.closest && n.closest('[data-testid="stSpinner"]')) {
                    if (n.tagName && n.tagName.toLowerCase() === 'svg') {
                        if (n.parentNode) n.parentNode.removeChild(n);
                    } else {
                        n.querySelectorAll('svg').forEach(function (s) {
                            if (s.parentNode) s.parentNode.removeChild(s);
                        });
                    }
                }
            });
        });
    });
    parent.window._ibObserver.observe(
        parent.document.body, { childList: true, subtree: true }
    );
    paintSpinners(parent.document);
    scanAlerts(parent.document);

    if (parent.document.getElementById('ib-navbar')) return;

    var s = parent.document.createElement('style');
    s.textContent = [
        /* ── Block container: override emotion's 6rem top padding ── */
        '[data-testid="stMain"] > div{padding-top:2rem!important;}',
        /* ── Primary button override (injected at head level to beat emotion cache) ── */
        '[data-testid="stButton"] button,[data-testid="stFormSubmitButton"] button{',
        'background-color:__GREEN__!important;border-color:__GREEN__!important;',
        'color:#000000!important;font-weight:700!important;',
        'transition:box-shadow 0.2s ease!important;}',
        '[data-testid="stButton"] button p,[data-testid="stFormSubmitButton"] button p{',
        'color:#000000!important;font-weight:700!important;}',
        '[data-testid="stButton"] button:hover,[data-testid="stFormSubmitButton"] button:hover{',
        'background-color:__GREEN__!important;border-color:__GREEN__!important;color:#000000!important;',
        'transform:none!important;',
        'box-shadow:0 0 0 2px __GREEN__,0 0 18px 6px rgba(110,232,126,0.45)!important;}',
        /* ── Navbar ── */
        '#ib-navbar{position:fixed;top:0;left:0;right:0;z-index:9999;height:3.5rem;',
        'background:__BLACK__;',
        'display:flex;align-items:center;justify-content:space-between;padding:0 1.5rem;}',
        '#ib-logo{font-size:1.8rem;text-decoration:none;color:__GREEN__;line-height:1;cursor:pointer;}',
        '#ib-burger{background:none;border:none;color:__PEACH__;font-size:1.5rem;',
        'cursor:pointer;padding:.3rem .6rem;border-radius:6px;}',
        '#ib-burger:hover{background:__DEEP_GREEN__;}',
        '#ib-menu{display:none;position:fixed;top:3.5rem;right:0;width:230px;z-index:9998;',
        'background:__BLACK__;border:1px solid __DEEP_GREEN__;',
        'border-radius:0 0 0 8px;padding:.4rem 0;}',
        '#ib-menu.open{display:block;}',
        '#ib-menu a{display:block;padding:.55rem 1.4rem;color:__PEACH__;',
        'text-decoration:none;font-size:.95rem;white-space:nowrap;}',
        '#ib-menu a:hover{background:__DEEP_GREEN__;color:__GREEN__;}',
        '.ib-sep{border-top:1px solid __DEEP_GREEN__;margin:.35rem 0;}',
        /* ── Keyframes for JS-injected .ib-ring spinner ── */
        '@keyframes ib-spin{to{transform:rotate(360deg);}}'
    ].join('');
    parent.document.head.appendChild(s);

    var nav = parent.document.createElement('div');
    nav.id = 'ib-navbar';
    nav.innerHTML =
        '<a id="ib-logo" href="/" title="Home" target="_self">&#128125;</a>' +
        '<button id="ib-burger">&#9776;</button>';
    parent.document.body.insertBefore(nav, parent.document.body.firstChild);

    var menu = parent.document.createElement('div');
    menu.id = 'ib-menu';
    menu.innerHTML =
        '<a href="/" target="_self">&#128125; Home</a>' +
        '<div class="ib-sep"></div>' +
        '<a href="/Job_Description_Analyzer" target="_self">' +
        '&#128269; Job Description Analyzer</a>' +
        '<a href="/CV_Tailor" target="_self">&#128196; CV Tailor</a>' +
        '<a href="/Cover_Letter" target="_self">&#128221; Cover Letter</a>' +
        '<a href="/Mock_Interview" target="_self">&#127908; Mock Interview</a>' +
        '<a href="/Interview_Study_Guide" target="_self">&#128218; Study Guide</a>' +
        '<div class="ib-sep"></div>' +
        '<a href="/Settings" target="_self">&#127899; Settings</a>' +
        '<a href="/Dev_Lab" target="_self">&#129514; Dev Lab</a>';
    parent.document.body.appendChild(menu);

})();
</script>
""".replace("__GREEN__", GREEN)
    .replace("__BLACK__", BLACK)
    .replace("__DEEP_GREEN__", DEEP_GREEN)
    .replace("__PEACH__", PEACH)
)


def page_setup(title: str, icon: str = "🎯") -> None:
    """First Streamlit call in every page script."""
    with contextlib.suppress(Exception):
        # Raises if already called in this script run; harmless.
        st.set_page_config(
            page_title=f"{title} · Interview Bruder",
            page_icon=icon,
            layout="wide",
        )
    promote_streamlit_secrets()
    st.markdown(_CHROME_CSS, unsafe_allow_html=True)
    components.html(_NAVBAR_JS, height=0)
    if title != "Home":
        components.html(
            f"<style>"
            f"a{{display:inline-flex;align-items:center;text-decoration:none;"
            f"cursor:pointer;transition:filter 0.2s;}}"
            f"a:hover svg{{filter:"
            f"drop-shadow(0 0 6px {GREEN}) drop-shadow(0 0 14px {GREEN});}}"
            f"</style>"
            f'<a href="#" onclick="parent.history.back();return false;">'
            f'<svg width="48" height="48" viewBox="0 0 24 24" fill="none"'
            f' stroke="{GREEN}" stroke-width="3"'
            f' stroke-linecap="round" stroke-linejoin="round">'
            f'<polyline points="15 18 9 12 15 6"/>'
            f"</svg>"
            f"</a>",
            height=60,
        )


def require_settings() -> Settings:
    """Return validated settings, or render the fix and halt the page."""
    try:
        return get_settings()
    except ConfigError as exc:
        st.error("Configuration problem")
        st.code(str(exc), language="text")
        st.stop()
        raise  # unreachable: st.stop() raises, but keeps the return type honest


def config_status() -> None:
    """Sidebar badge shown on every page — only visible when config is broken."""
    try:
        get_settings()
    except ConfigError:
        st.sidebar.error("No API key configured, go to Settings")


_BUDGET_KEY = "_session_budget"


def get_session_budget(settings: Settings | None = None) -> SessionBudget:
    """Create or retrieve the per-tab SessionBudget from session state."""
    if _BUDGET_KEY not in st.session_state:
        s = settings or get_settings()
        st.session_state[_BUDGET_KEY] = SessionBudget.from_settings(s)
    return st.session_state[_BUDGET_KEY]


def next_steps(links: list[tuple[str, str]]) -> None:
    """Render the branded next-steps footer. links = [(path, label), ...]."""
    if not links:
        return
    items = "".join(
        f'  <a data-nav="{path}" style="cursor:pointer;">{label}</a>\n' for path, label in links
    )
    st.markdown(
        f'<p style="margin:0 0 0.4rem 0;font-size:0.8rem;color:{GREEN};'
        f'opacity:0.6;letter-spacing:0.05em;text-transform:uppercase;">Next steps</p>\n'
        f'<div class="ib-next">\n{items}</div>',
        unsafe_allow_html=True,
    )
