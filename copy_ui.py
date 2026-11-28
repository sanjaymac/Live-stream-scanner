"""Clipboard and link-opening widgets for Streamlit.

Streamlit has no clipboard API, so these helpers render a few lines of
JavaScript in a small inline iframe (``st.iframe`` with an HTML string, i.e.
``srcdoc``, which stays same-origin with the app).  ``document.execCommand('copy')``
works there from a click without any permission prompt (``navigator.clipboard``
is only the fallback).  Opening many links at once trips pop-up blockers, so
more than a handful of links is shown in a generated "link sheet" tab instead
of firing one ``window.open`` per row.
"""

import json

import streamlit as st

STYLE = """
html, body { margin:0; padding:0; background:transparent; }
button {
  width:100%; height:38px; box-sizing:border-box; cursor:pointer;
  border-radius:8px; border:1px solid;
  font-family:"Source Sans Pro","Segoe UI",sans-serif; font-size:14px;
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
  background:transparent; transition:color .15s, border-color .15s, background .15s;
}
html[data-theme="dark"] button {
  color:#e6edf3; border-color:rgba(250,250,250,.22);
}
html[data-theme="dark"] button:hover:enabled {
  color:#fff; border-color:#8b949e; background:rgba(250,250,250,.06);
}
html[data-theme="light"] button {
  color:#31333f; border-color:rgba(49,51,63,.28); background:#fff;
}
html[data-theme="light"] button:hover:enabled {
  color:#ff4b4b; border-color:#ff4b4b;
}
button:disabled { opacity:.5; cursor:not-allowed; }
"""

# Streamlit renders components in a same-origin iframe, so we can read the host
# page's background colour and match its theme (the iframe has no theme info).
THEME_JS = """
<script>
(function () {
  let dark = window.matchMedia
    && window.matchMedia('(prefers-color-scheme: dark)').matches;
  try {
    const doc = window.parent.document;
    const nodes = [doc.querySelector('[data-testid="stApp"]'),
                   doc.documentElement, doc.body].filter(Boolean);
    for (const node of nodes) {
      const bg = window.parent.getComputedStyle(node).backgroundColor;
      const m = bg && bg.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)(?:,\\s*([\\d.]+))?\\)/);
      if (!m) continue;
      if (m[4] !== undefined && Number(m[4]) === 0) continue;   // transparent
      const lum = 0.2126 * +m[1] + 0.7152 * +m[2] + 0.0722 * +m[3];
      dark = lum < 128;
      break;
    }
  } catch (e) { /* keep the media-query guess */ }
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
})();
</script>
"""

COPY_HTML = """<!doctype html><meta charset="utf-8">
<style>__STYLE__</style>
__THEME__
<button id="btn" title="__TITLE__">__LABEL__</button>
<script>
const links = __LINKS__;
const btn = document.getElementById('btn');
const original = btn.textContent;

function flash(text) {
  btn.textContent = text;
  setTimeout(() => { btn.textContent = original; }, 1600);
}

function legacyCopy(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;';
  document.body.appendChild(ta);
  ta.focus();
  ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
  ta.remove();
  return ok;
}

btn.addEventListener('click', async () => {
  const text = links.map(l => l.u).join('\\n');
  if (!text) { flash('Nothing to copy'); return; }
  let ok = legacyCopy(text);
  if (!ok && navigator.clipboard) {
    try { await navigator.clipboard.writeText(text); ok = true; }
    catch (err) { ok = false; }
  }
  flash(ok ? '✓ Copied' : '✗ Copy blocked');
});
</script>"""

OPEN_HTML = """<!doctype html><meta charset="utf-8">
<style>__STYLE__</style>
__THEME__
<button id="btn" title="__TITLE__">__LABEL__</button>
<script>
const links = __LINKS__;
const DIRECT_MAX = __MAX__;
const btn = document.getElementById('btn');
const original = btn.textContent;

function esc(text) {
  return String(text || '').replace(/[&<>"]/g, c => (
    {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
}

/* One tab that lists every link; used when pop-up blocking would eat them. */
function openSheet() {
  const rows = links.map(l => (
    '<li><a href="' + esc(l.u) + '" target="_blank" rel="noopener">' +
    esc(l.t || l.u) + '</a><span class="p">' + esc(l.p) + '</span></li>'
  )).join('');
  const doc = '<!doctype html><meta charset="utf-8"><title>Links</title>' +
    '<style>body{font-family:system-ui,Segoe UI,sans-serif;background:#111418;' +
    'color:#e6edf3;padding:28px;line-height:1.5}h2{margin:0 0 6px}' +
    'p.hint{color:#8b949e;margin:0 0 18px;font-size:13px}' +
    'button{padding:9px 16px;border-radius:8px;border:1px solid #444c56;' +
    'background:#22272e;color:#e6edf3;cursor:pointer;font-size:14px}' +
    'ol{margin:22px 0 0;padding-left:22px}li{margin:9px 0}' +
    'a{color:#6cb6ff;text-decoration:none}a:hover{text-decoration:underline}' +
    '.p{color:#8b949e;font-size:12px;margin-left:10px}</style>' +
    '<h2>' + links.length + ' links</h2>' +
    '<p class="hint">Open them one by one, or use the button (allow pop-ups ' +
    'for this page if the browser asks).</p>' +
    '<button id="all">Open all in new tabs</button><ol>' + rows + '</ol>' +
    '<script>document.getElementById("all").addEventListener("click", () => {' +
    'document.querySelectorAll("li a").forEach(a => window.open(a.href, "_blank"));' +
    '});</' + 'script>';
  const url = URL.createObjectURL(new Blob([doc], {type: 'text/html'}));
  const tab = window.open(url, '_blank');
  if (!tab) {
    const a = document.createElement('a');
    a.href = url;
    a.download = 'links.html';
    document.body.appendChild(a);
    a.click();
    a.remove();
  }
}

btn.addEventListener('click', () => {
  if (!links.length) { btn.textContent = 'Nothing to open'; setTimeout(() => {
    btn.textContent = original; }, 1600); return; }
  if (links.length > DIRECT_MAX) { openSheet(); return; }
  let blocked = 0;
  for (const l of links) {
    const tab = window.open(l.u, '_blank');
    if (!tab) blocked += 1;
  }
  if (blocked) openSheet();
});
</script>"""


TRIAGE_HTML = """<!doctype html><meta charset="utf-8">
<style>__STYLE__
.row { display:flex; gap:6px; }
.row button { flex:1 1 0; height:34px; font-size:12.5px; padding:0 4px; }
html[data-theme="dark"] button.p { color:#fda4af; border-color:rgba(225,29,72,.55); }
html[data-theme="dark"] button.p:hover:enabled {
  color:#fff; border-color:#e11d48; background:rgba(225,29,72,.18);
}
html[data-theme="dark"] button.n { color:#86efac; border-color:rgba(34,197,94,.5); }
html[data-theme="dark"] button.n:hover:enabled {
  color:#fff; border-color:#22c55e; background:rgba(34,197,94,.18);
}
html[data-theme="light"] button.p {
  color:#b91c1c; border-color:rgba(185,28,28,.45); background:#fff;
}
html[data-theme="light"] button.p:hover:enabled {
  color:#fff; border-color:#b91c1c; background:#b91c1c;
}
html[data-theme="light"] button.n {
  color:#15803d; border-color:rgba(21,128,61,.45); background:#fff;
}
html[data-theme="light"] button.n:hover:enabled {
  color:#fff; border-color:#15803d; background:#15803d;
}
</style>
__THEME__
<div class="row">
  <button id="p" class="p" title="Mark piracy — copies this URL, hides the row">🚨 Piracy</button>
  <button id="n" class="n" title="Mark non-piracy — kept for review">✅ Non-piracy</button>
</div>
<script>
const base = __BASE__;
const url = __URL__;

function sanitize(k) { return String(k).trim().replace(/[^a-zA-Z0-9_-]/g, '-'); }

/* The real Streamlit buttons above this iframe are hidden; a tap here is the
   only user gesture available to the clipboard, so copy first, then forward
   the tap to Streamlit through its own button. */
function press(which) {
  try {
    const doc = window.parent.document;
    const cls = 'st-key-' + sanitize(base + '_' + which);
    for (const el of doc.querySelectorAll('div[class*="st-key-"]')) {
      if (el.classList.contains(cls)) {
        const btn = el.querySelector('button');
        if (btn) { btn.click(); return true; }
      }
    }
  } catch (err) {}
  return false;
}

function legacyCopy(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;';
  document.body.appendChild(ta);
  ta.focus();
  ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
  ta.remove();
  return ok;
}

document.getElementById('p').addEventListener('click', () => {
  const ok = legacyCopy(url);
  if (!ok && navigator.clipboard) {
    navigator.clipboard.writeText(url).catch(() => {});
  }
  press('p');
});
document.getElementById('n').addEventListener('click', () => press('n'));
</script>"""


def _payload(links) -> str:
    items = []
    for link in links or []:
        if isinstance(link, dict):
            url = str(link.get("url") or "")
            items.append({"u": url,
                          "t": str(link.get("title") or ""),
                          "p": str(link.get("platform") or "")})
        else:
            items.append({"u": str(link), "t": "", "p": ""})
    return json.dumps([i for i in items if i["u"]], ensure_ascii=False)


def copy_button(links, label: str = "📋 Copy", height: int = 40,
                title: str = "Copy to clipboard") -> None:
    """Render a button that copies every ``links`` URL, one per line."""
    html = (COPY_HTML.replace("__STYLE__", STYLE)
            .replace("__THEME__", THEME_JS)
            .replace("__TITLE__", title)
            .replace("__LABEL__", label)
            .replace("__LINKS__", _payload(links)))
    st.iframe(html, height=height)


def open_button(links, label: str = "↗ Open all", height: int = 40,
                title: str = "Open links in new tabs", direct_max: int = 6) -> None:
    """Render a button that opens links in tabs (link sheet beyond ``direct_max``)."""
    html = (OPEN_HTML.replace("__STYLE__", STYLE)
            .replace("__THEME__", THEME_JS)
            .replace("__TITLE__", title)
            .replace("__LABEL__", label)
            .replace("__MAX__", str(direct_max))
            .replace("__LINKS__", _payload(links)))
    st.iframe(html, height=height)


def triage_buttons(key: str, url: str, height: int = 36) -> None:
    """Piracy / non-piracy buttons for one monitored stream.

    Piracy copies ``url`` (the click doubles as the clipboard gesture) and
    both actions forward to hidden Streamlit buttons named
    ``mon_hidden_{key}_p`` / ``mon_hidden_{key}_n``, so the page reruns with
    the new status."""
    html = (TRIAGE_HTML.replace("__STYLE__", STYLE)
            .replace("__THEME__", THEME_JS)
            .replace("__BASE__", json.dumps(f"mon_hidden_{key}"))
            .replace("__URL__", json.dumps(url or "")))
    st.iframe(html, height=height)
