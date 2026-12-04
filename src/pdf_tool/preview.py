"""Design Hub — local previewer for every renderable document in the repo.

Jobright-style library + PowerPoint-style picker: filterable sidebar of live
thumbnails (resumes, cover letters, collages, examples), large preview pane,
palette swapper, one-click export.

Chrome tokens live in ``static/hub.css`` (vendored from www-theme-kit dashboard
tokens + syna glass). Document brand palettes still come from ``themes/`` +
``brands/`` (legacy ``storage/brand-design/``).

The server uses stdlib http.server; PDF viewing uses packaged pypdfium2, while
exports continue to reuse html_to_pdf / pdf_to_png.
Binds to 127.0.0.1 only. No MCP / always-on server required.

Usage:
    python -m pdf_tool.preview                     # scan the repo, serve on :8787
    python -m pdf_tool.preview path/to/dir         # scan any directory instead
    python -m pdf_tool.preview --port 9000 --no-open
"""

from __future__ import annotations

import json
import re
import sys
import threading
import webbrowser
from contextlib import contextmanager
from io import BytesIO
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .browser import DOCUMENT_TYPES, document_csp
from .html_to_pdf import export_html_to_pdf
from .paths import (
    brand_dirs,
    iter_profile_paths,
    iter_user_paths,
    repo_root,
    resolve_rel,
    workspace_rel_info,
)
from .pdf_to_png import render_to_png
from .recipe_gallery import build_recipe_gallery
from .seed_from_resume import MAX_IMPORT_BYTES, draft_from_uploads
from .starter_workspace import (
    STARTER_CONTENT_WIDTH_PX, STARTER_LAYOUTS, save_brand_palette, save_starter, starter_brand_available,
)
from .vault_overview import build_vault_overview
from .voice_card import build_voice_card

_REPO_ROOT = repo_root()
_STATIC_DIR = Path(__file__).resolve().parent / "static"
_PDF_PREVIEW_LOCK = threading.Lock()
_FEATURED_STARTER_PALETTES = (
    "default-resume", "void-circuit", "neon-decay", "ghost-protocol", "plasma-drift", "martian",
)
EXCLUDE_PARTS = {
    "_exports",
    "output",
    "_archive",
    "node_modules",
    ".git",
    ".local-artifacts",
    "__pycache__",
    ".venv",
    "venv",
    "build",
    "dist",
    ".eggs",
    "egg-info",
}

EXPORT_ARTIFACT_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
_EXPORT_EXCLUDE_PARTS = EXCLUDE_PARTS - {"_exports"}

KINDS = (
    "resume",
    "cover-letter",
    "letter",
    "work-samples",
    "collage",
    "gallery",
    "example",
    "other",
)

PUBLIC_EXAMPLE_PROFILE = "examples"

# theme-JSON block -> pdf-designer CSS custom properties
_TOKEN_MAP = [
    ("--bg", "backgrounds", "body"),
    ("--surface", "backgrounds", "surface"),
    ("--elevated", "backgrounds", "elevated"),
    ("--elevated-2", "backgrounds", "elevated_2"),
    ("--text", "text", "primary"),
    ("--dim", "text", "secondary"),
    ("--dim2", "text", "muted"),
    ("--border", "borders", "subtle"),
    ("--border2", "borders", "strong"),
    ("--primary", "accents", "primary"),
    ("--secondary", "accents", "secondary"),
    ("--accent", "accents", "accent"),
    ("--support", "accents", "support"),
]


def _read_profile_id(path: Path) -> str | None:
    """Return the workspace-facing ID for a user/profile card when available."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    user = data.get("user")
    if isinstance(user, str) and user:
        return Path(user).stem.lower()

    ident = data.get("id")
    if not isinstance(ident, str) or not ident:
        ident = path.stem
    ident = ident.lower()
    for suffix in ("-resume", "-cover-letter", "-work-samples"):
        if ident.endswith(suffix):
            return ident[: -len(suffix)] or None
    return ident.split("-", 1)[0] or None


def _order_profile_ids(ids) -> list[str]:
    """``examples`` first so clones see Jane Example before personal ids."""
    unique = {ident for ident in ids if ident}
    rest = sorted(ident for ident in unique if ident != PUBLIC_EXAMPLE_PROFILE)
    if PUBLIC_EXAMPLE_PROFILE in unique:
        return [PUBLIC_EXAMPLE_PROFILE, *rest]
    return rest


def workspace_profile_ids(root: Path) -> list[str]:
    """Discover the profile filter choices from both workspace path layouts."""
    ids = {
        ident
        for path in (*iter_user_paths(root=root), *iter_profile_paths(root=root))
        if (ident := _read_profile_id(path))
    }
    return _order_profile_ids(ids)


def profile_options(profile_ids: list[str]) -> str:
    """HTML options for both profile selectors; values are always local IDs."""
    return "".join(
        f'<option value="{escape(profile_id, quote=True)}">{escape(profile_id)}</option>'
        for profile_id in profile_ids
    )


def available_profile_ids(root: Path, docs: list[dict]) -> list[str]:
    """Profiles with a workspace card or a document in the current library."""
    ids = {profile for profile in workspace_profile_ids(root)} | {
        profile for document in docs if (profile := document.get("profile"))
    }
    if any(
        document.get("profile") == PUBLIC_EXAMPLE_PROFILE
        or str(document.get("path") or "").replace("\\", "/").startswith("examples/")
        or document.get("bucket") == "examples"
        for document in docs
    ):
        ids.add(PUBLIC_EXAMPLE_PROFILE)
    return _order_profile_ids(ids)


def is_public_example_rel(rel: str) -> bool:
    """True for tracked public templates, including when Hub scans ``examples/`` as root."""
    path_l = rel.replace("\\", "/").lower().lstrip("/")
    if path_l.startswith("examples/") or "/examples/" in path_l:
        return True
    parts = path_l.split("/")
    if parts and parts[0] == "resume-studio":
        return True
    if len(parts) >= 2 and parts[0] == "profiles" and parts[1].startswith("default-"):
        return True
    return False


def _hyphen_token_in_rel(path_l: str, name_l: str, token: str) -> bool:
    """True when ``token`` is a path segment or hyphen-bounded name bit.

    ``storage/jenni/…`` and ``meet-jenni-bot`` match ``jenni``; ``jennifer`` does not.
    """
    token = (token or "").lower()
    if not token:
        return False
    if name_l == token or name_l.startswith(token + "-"):
        return True
    padded = f"/{path_l.strip('/')}/"
    if f"/{token}/" in padded:
        return True
    return any(token in part.split("-") for part in path_l.split("/") if part)


def classify_document(rel: str, stem: str, profile_ids: tuple[str, ...] = ()) -> dict:
    """Tag each HTML for filters — kind / bucket / person / group folder."""
    path = rel.replace("\\", "/")
    path_l = path.lower()
    name_l = stem.lower()
    parts = path_l.split("/")

    if name_l == "index" and ("_candidates" in parts or "collage" in path_l):
        kind = "gallery"
    elif "_candidates" in parts or "/collages/" in path_l or "collage" in name_l:
        kind = "collage"
    elif "personal-letter" in name_l or name_l.endswith("-letter") and "cover" not in name_l:
        kind = "letter"
    elif "cover" in name_l:
        kind = "cover-letter"
    elif "resume" in name_l:
        kind = "resume"
    elif path_l.startswith("examples/"):
        kind = "example"
    else:
        kind = "other"

    info = workspace_rel_info(path)
    if info.bucket:
        bucket = info.bucket
    elif path_l.startswith("examples/"):
        bucket = "examples"
    elif "collage" in path_l or "_candidates" in parts:
        bucket = "collages"
    else:
        bucket = "other"

    # Profile filter (Hub "Profiles" select) — person applicants + studio/martian entity decks.
    # Prefer path ownership, then filename prefix. `person` kept as alias of `profile` for
    # older deep-links / badges.
    profile = info.profile
    if profile is None:
        for candidate in profile_ids:
            if _hyphen_token_in_rel(path_l, name_l, candidate):
                profile = candidate
                break
        if profile is None:
            for candidate in ("jenni", "shade", "studio", "martian"):
                if _hyphen_token_in_rel(path_l, name_l, candidate):
                    profile = candidate
                    break

    if "work-example" in name_l or "work-sample" in name_l or "work_examples" in name_l:
        kind = "work-samples"

    if is_public_example_rel(path):
        bucket = "examples"
        profile = PUBLIC_EXAMPLE_PROFILE

    group = str(Path(path).parent).replace("\\", "/")
    if group == ".":
        group = "(root)"
    root = path.split("/", 1)[0] if "/" in path else "(root)"

    # Short template label for the stage bar
    label = stem.replace("-", " ")

    return {
        "path": path,
        "name": stem,
        "label": label,
        "group": group,
        "root": root,
        "kind": kind,
        "bucket": bucket,
        "profile": profile,
        "person": profile,  # alias — Hub filter + badges
        "template": True,  # each HTML file is its own selectable template
        "artifact": False,
        "format": "html",
        "exportable": True,
    }


def _is_excluded_rel(rel_parts: tuple[str, ...]) -> bool:
    if EXCLUDE_PARTS.intersection(rel_parts):
        return True
    # Generated desktop/package mirrors duplicate the canonical examples and
    # make the folder picker look like several unrelated workspaces. Keep the
    # authoring sources; omit their staged runtime copies from Hub discovery.
    generated_prefixes = (
        ("desktop", "runtime"),
        ("desktop", "workspace-seed"),
        ("src", "pdf_tool", "share"),
    )
    if any(rel_parts[: len(prefix)] == prefix for prefix in generated_prefixes):
        return True
    # setuptools egg-info dirs are named <pkg>.egg-info
    if any(part.endswith(".egg-info") for part in rel_parts):
        return True
    return False


def scan_documents(root: Path, *, servable_only: bool = False) -> list[dict]:
    """Catalog real files, with optional filtering through the Hub asset boundary."""
    docs = []
    profile_ids = tuple(sorted(workspace_profile_ids(root), key=len, reverse=True))
    for p in sorted(root.rglob("*.html")):
        rel = p.relative_to(root)
        if _is_excluded_rel(rel.parts):
            continue
        # Skip the hub's own static HTML if ever added under src/
        if "pdf_tool" in rel.parts and "static" in rel.parts:
            continue
        # Source templates are authoring sidecars, not previewable documents.
        if p.name.endswith(".template.html") or not p.is_file():
            continue
        path = rel.as_posix()
        if not servable_only or resolve_document_asset(root, path) is not None:
            docs.append(classify_document(path, p.stem, profile_ids))

    # Finished exports are browseable in the local Hub as read-only cards. They live
    # WITH their document family (resumes/<user>/…, collages/<project>/…), with
    # _exports/ as the fallback for examples/unfiled output. All of these roots are
    # gitignored in a real workspace, so discovery never adds personal data to a
    # package or the repository.
    for p in iter_export_artifacts(root):
        rel = p.relative_to(root)
        path = rel.as_posix()
        if servable_only and resolve_document_asset(root, path) is None:
            continue
        doc = classify_document(path, p.stem, profile_ids)
        doc.update(
            {
                "template": False,
                "artifact": True,
                "format": p.suffix.lower().lstrip("."),
                "exportable": False,
            }
        )
        docs.append(doc)
    return docs


def _is_artifact_file(p: Path, root: Path) -> bool:
    if not p.is_file() or p.suffix.lower() not in EXPORT_ARTIFACT_SUFFIXES:
        return False
    rel = p.relative_to(root)
    if _EXPORT_EXCLUDE_PARTS.intersection(rel.parts):
        return False
    return not any(part.endswith(".egg-info") for part in rel.parts)


def iter_export_artifacts(root: Path):
    """Yield finished export files: PDFs/PNGs beside their family, plus _exports/.

    * ``resumes/<user>/…`` — any PDF, and images outside ``resources/`` (those are
      source assets such as logos and game shots, not exports);
    * ``collages/<project>/<file>`` — only files at the project root (``images/``
      inputs and ``_candidates/`` renders are working material);
    * ``_exports/…`` — everything (examples and unfiled fallback).
    """
    seen: set[Path] = set()
    resumes = root / "resumes"
    if resumes.is_dir():
        for p in sorted(resumes.rglob("*")):
            if not _is_artifact_file(p, root):
                continue
            parts = p.relative_to(resumes).parts
            if p.suffix.lower() != ".pdf" and "resources" in parts:
                continue
            seen.add(p)
            yield p
    collages = root / "collages"
    if collages.is_dir():
        for project in sorted(d for d in collages.iterdir() if d.is_dir() and not d.name.startswith(("_", "."))):
            for p in sorted(project.iterdir()):
                if p not in seen and _is_artifact_file(p, root):
                    seen.add(p)
                    yield p
    exports = root / "_exports"
    if exports.is_dir():
        for p in sorted(exports.rglob("*")):
            if p not in seen and _is_artifact_file(p, root):
                yield p


def resolve_preview_file(root: Path, rel: str) -> Path | None:
    """Map a Hub URL onto an existing file, accepting root-noun / storage aliases.

    Direct hits win. Otherwise ``resolve_rel`` follows the dual-run map so a stale
    ``/storage/<user>/defaults/….html`` still finds ``resumes/<user>/…``.
    """
    root_resolved = root.resolve()
    rel = rel.replace("\\", "/").lstrip("/")
    if not rel or ":" in rel or ".." in Path(rel).parts:
        return None
    direct = (root / rel).resolve()
    try:
        direct.relative_to(root_resolved)
    except ValueError:
        return None
    if direct.is_file():
        return direct
    aliased = resolve_rel(rel, root=root).resolve()
    try:
        aliased.relative_to(root_resolved)
    except ValueError:
        return None
    return aliased if aliased.is_file() else None


def resolve_document_asset(root: Path, rel: str) -> Path | None:
    """Expose document formats only. Private data and tool directories stay behind the API."""
    target = resolve_preview_file(root, rel)
    if target is None or target.suffix.lower() not in DOCUMENT_TYPES:
        return None
    parts = tuple(part.casefold() for part in target.relative_to(root.resolve()).parts)
    if (
        any(part.startswith(".") for part in parts)
        or _EXPORT_EXCLUDE_PARTS.intersection(parts)
        or parts[0] in {"private", "users", "vaults", "profiles", "brands", "plans"}
        or parts[:2] in {
            ("storage", "docs"), ("storage", "dev"), ("storage", "users"), ("storage", "vaults"),
            ("storage", "profiles"), ("storage", "brand-design"), ("src", "pdf_tool"),
            ("desktop", "runtime"), ("desktop", "workspace-seed"),
        }
    ):
        return None
    return target


@contextmanager
def _open_preview_pdf(path: Path):
    """Serialize PDFium calls made by the Hub's threaded request handlers."""
    import pypdfium2 as pdfium

    with _PDF_PREVIEW_LOCK, pdfium.PdfDocument(str(path)) as pdf:
        yield pdf


def pdf_preview_info(path: Path) -> dict:
    """Return page geometry for the Hub's themed PDF preview surface."""
    with _open_preview_pdf(path) as pdf:
        pages = []
        for index in range(len(pdf)):
            page = pdf[index]
            try:
                width, height = page.get_size()
            finally:
                page.close()
            pages.append({"index": index, "widthPt": width, "heightPt": height})
        return {"name": path.name, "pageCount": len(pages), "pages": pages}


def render_pdf_preview_page(path: Path, page_index: int, scale: float = 2.0) -> bytes:
    """Rasterize one real PDF page in memory for the dark Hub viewer."""
    with _open_preview_pdf(path) as pdf:
        if page_index < 0 or page_index >= len(pdf):
            raise IndexError("PDF page out of range")
        page = pdf[page_index]
        try:
            bitmap = page.render(scale=max(0.75, min(scale, 3.0)))
            try:
                image = bitmap.to_pil()
                out = BytesIO()
                image.save(out, format="PNG", optimize=True)
                return out.getvalue()
            finally:
                bitmap.close()
        finally:
            page.close()


# File suffixes the auto-refresh watcher tracks. HTML sources change the doc
# list; generated-file changes wake the "refresh when I export" feature.
_WATCH_SUFFIXES = {".html", ".json", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}
# output/ is automation scratch and excluded; _exports/ artifacts are read-only cards.
# Both trees must still wake the auto-refresh watcher.
_WATCH_EXCLUDE = EXCLUDE_PARTS - {"_exports", "output"}


def tree_signature(root: Path) -> str:
    """Cheap change token over the doc tree + generated-file artifacts.

    Returns a string that changes whenever a watched file is added, removed, or
    modified — the client polls /api/version and refreshes when it changes.
    Deliberately coarse (count + newest mtime + total size) so it is fast on a
    large tree and never touches file contents.
    """
    count = 0
    newest = 0.0
    total = 0
    for p in root.rglob("*"):
        if p.suffix.lower() not in _WATCH_SUFFIXES:
            continue
        try:
            rel_parts = p.relative_to(root).parts
        except ValueError:
            continue
        # Watch output/ scratch and _exports/ even though only _exports artifacts
        # are surfaced in the document library.
        if _WATCH_EXCLUDE.intersection(rel_parts):
            continue
        if any(part.endswith(".egg-info") for part in rel_parts):
            continue
        if part_is_buildish(rel_parts):
            continue
        if "pdf_tool" in rel_parts and "static" in rel_parts:
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        count += 1
        total += st.st_size
        if st.st_mtime > newest:
            newest = st.st_mtime
    return f"{count}:{newest:.3f}:{total}"


def part_is_buildish(rel_parts: tuple[str, ...]) -> bool:
    """Skip build/dist artifacts in the watcher (same as library scan)."""
    blocked = {"build", "dist", ".eggs"}
    return bool(blocked.intersection(rel_parts))


def _vars_from_nested_mode(block: dict) -> dict:
    vars_ = {}
    for var, section, key in _TOKEN_MAP:
        value = block.get(section, {}).get(key) if isinstance(block.get(section), dict) else None
        if value:
            vars_[var] = value
    return vars_


def _vars_from_token_map(block: dict) -> dict:
    vars_ = {}
    for key, value in block.items():
        if not (isinstance(key, str) and key.startswith("--") and isinstance(value, str)):
            continue
        if "gradient" in value.lower():
            continue
        vars_[key] = value
    return vars_


def load_palettes(root: Path | None = None) -> list[dict]:
    """Public themes plus private brands for the workspace being previewed."""
    workspace_root = Path(root) if root is not None else _REPO_ROOT
    palettes = []
    seen: set[tuple[str, str]] = set()
    for theme_dir in (
        _REPO_ROOT / "themes",
        _REPO_ROOT / "themes" / "presets",
        *brand_dirs(root=workspace_root),
    ):
        if not theme_dir.is_dir():
            continue
        for f in sorted(theme_dir.glob("*.json")):
            if f.name.endswith(".example.json"):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            tokens_root = data.get("tokens") if isinstance(data.get("tokens"), dict) else None
            for mode in ("dark", "light"):
                vars_ = {}
                if tokens_root and isinstance(tokens_root.get(mode), dict):
                    vars_ = _vars_from_token_map(tokens_root[mode])
                else:
                    block = data.get(mode)
                    if isinstance(block, dict):
                        vars_ = _vars_from_nested_mode(block)
                if vars_:
                    key = (f.stem, mode)
                    if key in seen:
                        continue
                    seen.add(key)
                    label = data.get("_meta", {}).get("name") if isinstance(data.get("_meta"), dict) else None
                    name = f"{label} · {mode}" if label else f"{f.stem} · {mode}"
                    palettes.append({"name": name, "vars": vars_, "id": f.stem, "mode": mode})
    return palettes


APP_HTML = """<!doctype html>
<html lang="en" data-theme="dark" data-bs-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>pdf-designer — Design Hub</title>
<link rel="stylesheet" href="/_hub/hub-aesyna.css">
<script src="/_hub/hub-appearance.js"></script>
<link rel="stylesheet" href="/_hub/hub-controls.css">
<link rel="stylesheet" href="/_hub/hub.css">
<link rel="preload" as="image" href="/_hub/hub-app-icon.png">
<link rel="icon" type="image/png" href="/_hub/hub-app-icon.png">
<script>
try {
  var q = new URLSearchParams(location.search);
  var skip = sessionStorage.getItem("pdf-designer.hub.splash") === "1";
  var force = q.has("splash");
  var off = q.has("no-splash") || q.has("doc") || q.has("palette") || q.get("search") === "1";
  if (!force && (skip || off)) {
    document.documentElement.classList.add("hub-splash-skip");
    if (q.has("no-splash")) sessionStorage.setItem("pdf-designer.hub.splash", "1");
  }
} catch (e) {}
</script>
</head>
<body class="hub-shell">
<div id="hubSplash" class="hub-splash" role="dialog" aria-modal="true" aria-label="PDF Designer">
  <div class="hub-splash-aurora" aria-hidden="true"></div>
  <div class="hub-splash-liquid" aria-hidden="true"></div>
  <div class="hub-splash-orb hub-splash-orb-a" aria-hidden="true"></div>
  <div class="hub-splash-orb hub-splash-orb-b" aria-hidden="true"></div>
  <div class="hub-splash-orb hub-splash-orb-c" aria-hidden="true"></div>
  <svg class="hub-splash-waves" viewBox="0 0 1440 600" preserveAspectRatio="none" aria-hidden="true" focusable="false">
    <defs><linearGradient id="hubWave" x1="0" x2="1"><stop offset="0" stop-color="#22d3ee"/><stop offset=".5" stop-color="#4f7bff"/><stop offset="1" stop-color="#c45bfa"/></linearGradient></defs>
    <g fill="none" stroke="url(#hubWave)">
      <path d="M-80 330C180 200 330 470 650 380S1100 190 1520 300" stroke-width="2"/>
      <path d="M-80 372C220 250 380 500 700 405S1150 235 1520 345" stroke-width="1" opacity=".7"/>
      <path d="M-80 300C160 190 360 430 640 355S1080 150 1520 255" stroke-width="1" opacity=".5"/>
      <path d="M-80 350C200 225 350 485 675 392S1125 212 1520 322" stroke-width="26" opacity=".12"/>
    </g>
  </svg>
  <div class="hub-splash-docs" aria-hidden="true">
    <div class="hub-doc hub-doc-resume"><b>R&eacute;sum&eacute;</b><i class="hub-doc-face"></i><small>Experience</small><i></i><i></i><i></i><small>Skills</small><i></i><i></i></div>
    <div class="hub-doc hub-doc-photo"><i class="hub-doc-art"></i><i class="hub-doc-art"></i><i class="hub-doc-art"></i><i class="hub-doc-art"></i></div>
    <div class="hub-doc hub-doc-page"><b>Portfolio</b><i class="hub-doc-art"></i><i></i><i></i><i></i><i></i></div>
    <div class="hub-doc hub-doc-badge"><b>PDF</b><i></i><i></i></div>
  </div>
  <div class="hub-splash-grain" aria-hidden="true"></div>
  <div class="hub-splash-vignette" aria-hidden="true"></div>
  <div class="hub-splash-stage">
    <div class="hub-splash-emblem"><img class="hub-splash-mark" src="/_hub/hub-app-icon.png" width="256" height="256" alt=""></div>
    <p class="hub-splash-eyebrow">Local document design studio</p>
    <h1 class="hub-splash-name">PDF Designer</h1>
    <p class="hub-splash-sub">Design in HTML. Print what you see.</p>
    <div class="hub-splash-bar" aria-hidden="true"></div>
    <div class="hub-splash-actions">
      <button type="button" class="hub-btn is-liquid hub-splash-open" data-pointer-light id="hubSplashOpen">Open Design Hub</button>
      <a class="hub-btn is-glass hub-splash-wizard" data-pointer-light id="hubSplashWizard" href="/wizard">Start wizard</a>
    </div>
    <p class="hub-splash-hint"><svg width="15" height="16" viewBox="0 0 16 18" aria-hidden="true" focusable="false"><path d="M4.5 8V5a3.5 3.5 0 0 1 7 0v3" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="2" y="7" width="12" height="10" rx="2.5" fill="currentColor"/><path d="M8 11v2" stroke="#10182b" stroke-width="1.5" stroke-linecap="round"/></svg> Your workspace stays local</p>
  </div>
</div>
<header class="hub-bar" aria-label="Design Hub toolbar">
  <div class="hub-bar-leading">
    <a class="hub-brand" id="hubHomeLink" href="/" title="PDF Designer — home and templates" aria-label="PDF Designer — home and templates"><img src="/_hub/hub-app-icon.png" width="28" height="28" alt="" fetchpriority="high"></a>
    <button type="button" class="hub-search-trigger" id="searchTrigger" title="Search library (Ctrl/Cmd+K)" aria-label="Search library"><span class="hub-fa-icon fa-magnifying-glass" aria-hidden="true"></span><span class="hub-action-label">Search</span></button>
    <div class="hub-profile">
      <select id="personFilter" title="Profiles" aria-label="Profiles">
        <option value="">all profiles</option>
        __PROFILE_OPTIONS__
      </select>
    </div>
  </div>
  <div class="hub-bar-scroll" id="hubBarScroll">
    <nav class="hub-group hub-nav hub-modes" aria-label="Workspace modes">
      <a class="hub-link on" href="/" title="Library — Documents and templates" aria-label="Library" aria-current="page"><span class="hub-fa-icon fa-file-lines" aria-hidden="true"></span><span class="hub-mode-name">Library</span></a>
      <a class="hub-link" href="/recipes" title="Recipes — Layout and palette templates" aria-label="Recipes"><span class="hub-fa-icon fa-table-columns" aria-hidden="true"></span><span class="hub-mode-name">Recipes</span></a>
      <a class="hub-link" href="/vault" title="Vault — Skills and source-backed claims" aria-label="Vault"><span class="hub-fa-icon fa-shield-halved" aria-hidden="true"></span><span class="hub-mode-name">Vault</span></a>
      <a class="hub-link" href="/wizard" title="Wizard — Create a resume workspace" aria-label="Wizard"><span class="hub-fa-icon fa-wand-magic-sparkles" aria-hidden="true"></span><span class="hub-mode-name">Wizard</span></a>
    </nav>
  </div>
  <div class="hub-bar-pin" aria-label="Pinned actions">
    <input id="search" type="hidden">
    <details class="hub-more hub-library-filters">
      <summary class="hub-pill">Filters <span class="hub-fa-icon fa-chevron-down hub-chevron" aria-hidden="true"></span></summary>
      <div class="hub-more-panel">
        <div class="hub-menu-label" id="hubKindLabel">Document type</div>
        <div class="chips" id="kindChips" role="group" aria-labelledby="hubKindLabel"></div>
        <div class="hub-menu-label" id="hubFolderLabel">Folder</div>
        <select id="folderFilter" class="hub-folder-native" aria-hidden="true" tabindex="-1"><option value="">all folders</option></select>
        <div class="hub-folder-picker" id="folderPicker">
          <button type="button" class="hub-folder-trigger" id="folderFilterBtn" aria-labelledby="hubFolderLabel folderFilterLabel" aria-expanded="false" title="Folders and favorites">
            <span class="hub-folder-label" id="folderFilterLabel">all folders</span>
            <span class="hub-fa-icon fa-chevron-down" aria-hidden="true"></span>
          </button>
          <div class="hub-folder-menu" id="folderFilterMenu" role="group" aria-label="Folders" hidden></div>
        </div>
      </div>
    </details>
    <button id="refreshBtn" type="button" class="hub-icon-btn" title="Re-scan the repo for new/changed documents" aria-label="Refresh">
      <svg class="hub-icon" viewBox="0 0 512 512" aria-hidden="true" focusable="false"><path fill="currentColor" d="M105.1 202.6c7.7-21.8 20.2-42.3 37.8-59.8c62.5-62.5 163.8-62.5 226.3 0L386.3 160 352 160c-17.7 0-32 14.3-32 32s14.3 32 32 32l111.5 0c0 0 0 0 0 0l.4 0c17.7 0 32-14.3 32-32l0-112c0-17.7-14.3-32-32-32s-32 14.3-32 32l0 35.2L414.4 97.6c-87.5-87.5-229.3-87.5-316.8 0C73.2 122 55.6 150.7 44.8 181.4c-5.9 16.7 2.9 34.9 19.5 40.8s34.9-2.9 40.8-19.5zM39 289.3c-5 1.5-9.8 4.2-13.7 8.2c-4 4-6.7 8.8-8.1 14c-.3 1.2-.6 2.5-.8 3.8c-.3 1.7-.4 3.4-.4 5.1L16 432c0 17.7 14.3 32 32 32s32-14.3 32-32l0-35.1 17.6 17.5c0 0 0 0 0 0c87.5 87.4 229.3 87.4 316.7 0c24.4-24.4 42.1-53.1 52.9-83.8c5.9-16.7-2.9-34.9-19.5-40.8s-34.9 2.9-40.8 19.5c-7.7 21.8-20.2 42.3-37.8 59.8c-62.5 62.5-163.8 62.5-226.3 0l-.1-.1L125.6 352l34.4 0c17.7 0 32-14.3 32-32s-14.3-32-32-32L48.4 288c-1.6 0-3.2 .1-4.8 .3s-3.1 .5-4.6 1z"/></svg>
    </button>
    <div class="hub-export-split">
      <button class="primary hub-icon-btn hub-export-action" id="exportBtn" type="button" title="Export selected document" aria-label="Export">
        <svg class="hub-icon" viewBox="0 0 512 512" aria-hidden="true" focusable="false"><path fill="currentColor" d="M288 32c0-17.7-14.3-32-32-32s-32 14.3-32 32l0 242.7-73.4-73.4c-12.5-12.5-32.8-12.5-45.3 0s-12.5 32.8 0 45.3l128 128c12.5 12.5 32.8 12.5 45.3 0l128-128c12.5-12.5 12.5-32.8 0-45.3s-32.8-12.5-45.3 0L288 274.7 288 32zM64 352c-35.3 0-64 28.7-64 64l0 32c0 35.3 28.7 64 64 64l384 0c35.3 0 64-28.7 64-64l0-32c0-35.3-28.7-64-64-64l-101.5 0-45.3 45.3c-25 25-65.5 25-90.5 0L165.5 352 64 352zm368 56a24 24 0 1 1 0 48 24 24 0 1 1 0-48z"/></svg>
        <span class="hub-action-label">Export</span>
      </button>
      <details class="hub-more" id="hubMore">
        <summary title="Export options" aria-label="Export options"><span class="hub-fa-icon fa-chevron-down hub-chevron" aria-hidden="true"></span></summary>
        <div class="hub-more-panel">
          <div class="hub-export-field">
            <label for="fmt">Format</label>
            <select id="fmt" title="Export format" aria-label="Export format">
              <option value="pdf-light">PDF light</option>
              <option value="pdf-dark">PDF dark</option>
              <option value="pdf-grayscale">PDF grayscale (print)</option>
              <option value="png-light">PNG light</option>
              <option value="png-dark">PNG dark</option>
            </select>
          </div>
          <div class="hub-export-field">
            <label for="palette">Preview palette</label>
            <select id="palette" title="Preview palette" aria-label="Preview palette"><option value="">doc default</option></select>
          </div>
          <div class="hub-export-field">
            <label for="outdir">Export folder</label>
            <input id="outdir" type="text" placeholder="beside source: resumes/&lt;profile&gt;/… (default)">
          </div>
        </div>
      </details>
    </div>
    <button type="button" class="hub-drawer-toggle" id="drawerToggle" title="Menu" aria-label="Open menu" aria-expanded="false" aria-controls="hubDrawer">
      <svg class="hub-icon hub-menu-icon" viewBox="0 0 512 512" aria-hidden="true" focusable="false"><path fill="currentColor" d="M0 96C0 78.3 14.3 64 32 64l384 0c17.7 0 32 14.3 32 32s-14.3 32-32 32L32 128C14.3 128 0 113.7 0 96zM64 256c0-17.7 14.3-32 32-32l384 0c17.7 0 32 14.3 32 32s-14.3 32-32 32L96 288c-17.7 0-32-14.3-32-32zM448 416c0 17.7-14.3 32-32 32L32 448c-17.7 0-32-14.3-32-32s14.3-32 32-32l384 0c17.7 0 32 14.3 32 32z"/></svg>
    </button>
    <span id="status" role="status"></span>
  </div>
</header>

<div class="hub-drawer-backdrop" id="hubDrawerBackdrop" hidden></div>
<aside class="hub-drawer" id="hubDrawer" aria-hidden="true" aria-label="Design Hub menu">
  <div class="hub-drawer-resize" id="drawerResize" role="separator" aria-label="Resize menu" aria-orientation="vertical" tabindex="0"></div>
  <div class="hub-drawer-head">
    <span class="hub-brand">Design Hub</span>
    <div class="hub-drawer-head-actions">
      <button type="button" id="drawerRefresh" class="hub-icon-btn" title="Refresh" aria-label="Refresh"><span class="hub-fa-icon fa-arrows-rotate" aria-hidden="true"></span></button>
      <button type="button" class="hub-drawer-close" id="drawerClose" aria-label="Close menu"><span class="hub-fa-icon fa-xmark" aria-hidden="true"></span></button>
    </div>
  </div>
  <div class="hub-drawer-body">
    <div class="hub-drawer-section">
      <span class="hub-drawer-label">Navigate</span>
      <nav class="hub-nav" id="drawerNav" aria-label="Hub sections (menu)">
        <a class="hub-link on" href="/">Library</a>
        <a class="hub-link" href="/recipes">Recipes</a>
        <a class="hub-link" href="/vault">Vault</a>
        <a class="hub-link" href="/wizard" title="Start wizard — local résumé workspace">Wizard</a>
      </nav>
    </div>
    <div class="hub-drawer-section">
      <span class="hub-drawer-label">Kind</span>
      <div class="chips" id="drawerKindChips" role="group" aria-label="Document type"></div>
    </div>
    <div class="hub-drawer-section">
      <div class="hub-drawer-field">
        <label for="drawerPersonFilter">Profiles</label>
        <select id="drawerPersonFilter" aria-label="Profiles">
          <option value="">all profiles</option>
          __PROFILE_OPTIONS__
        </select>
      </div>
      <div class="hub-drawer-field">
        <span class="hub-drawer-label" id="drawerFolderLabel">Folder</span>
        <select id="drawerFolderFilter" class="hub-folder-native" aria-hidden="true" tabindex="-1"><option value="">all folders</option></select>
        <div class="hub-folder-picker" id="drawerFolderPicker">
          <button type="button" class="hub-folder-trigger" id="drawerFolderFilterBtn" aria-expanded="false" title="Folders and favorites">
            <span class="hub-folder-label" id="drawerFolderFilterLabel">all folders</span>
            <span class="hub-fa-icon fa-chevron-down" aria-hidden="true"></span>
          </button>
          <div class="hub-folder-menu" id="drawerFolderFilterMenu" role="group" aria-label="Folders" hidden></div>
        </div>
      </div>
      <div class="hub-drawer-field">
        <label for="drawerPalette">Palette</label>
        <select id="drawerPalette" aria-label="Palette"><option value="">doc default</option></select>
      </div>
      <div class="hub-drawer-field">
        <label for="drawerFmt">Export format</label>
        <select id="drawerFmt" aria-label="Export format">
          <option value="pdf-light">PDF light</option>
          <option value="pdf-dark">PDF dark</option>
          <option value="pdf-grayscale">PDF grayscale (print)</option>
          <option value="png-light">PNG light</option>
          <option value="png-dark">PNG dark</option>
        </select>
      </div>
      <div class="hub-drawer-field">
        <label for="outdirDrawer">Export folder</label>
        <input id="outdirDrawer" type="text" placeholder="beside source: resumes/&lt;profile&gt;/… (default)">
      </div>
    </div>
  </div>
</aside>

<dialog class="hub-search-ovl" id="hubSearchOvl" aria-label="Search the library">
  <div class="hub-search-ovl-inner">
    <div class="hub-search-ovl-row">
      <span class="hub-fa-icon fa-magnifying-glass" aria-hidden="true"></span>
      <input class="hub-search-ovl-input" id="searchOvlInput" type="search" placeholder="Search name or path…" autocomplete="off" aria-label="Search documents">
      <button class="hub-search-close" id="searchOvlClose" type="button" title="Close search" aria-label="Close search"><span class="hub-fa-icon fa-xmark" aria-hidden="true"></span></button>
    </div>
    <div class="hub-search-ovl-results" id="searchOvlResults" hidden></div>
  </div>
</dialog>

<main class="hub-main">
  <aside class="library" id="hubLibrary">
    <div class="library-head">
      <span class="library-title">Library <strong id="visibleCount">0</strong></span>
      <span class="library-compare" aria-label="Comparison focus controls">
        <button type="button" id="compareFocusBtn" title="Uncheck cards, then focus the comparison">Focus</button>
        <button type="button" id="compareResetBtn" title="Include every filtered item in focus" aria-label="Focus all filtered items">All</button>
        <button type="button" id="compareNoneBtn" title="Exclude every filtered item from focus" aria-label="Focus none of the filtered items">None</button>
      </span>
    </div>
    <div class="library-scroll" id="sidebar"></div>
    <div class="library-resize" id="libraryResize" role="separator" aria-label="Resize library" aria-orientation="vertical" tabindex="0"></div>
  </aside>
  <div class="stage">
    <div class="stagebar">
      <div id="stagebar" class="stagebar-details"><span>Select a template in the library →</span></div>
      <span class="stage-filename" id="stageFilename"></span>
      <button type="button" id="previewToggle" class="hub-preview-toggle" aria-controls="hubLibrary" aria-expanded="true" aria-label="Expand preview" title="Expand preview" hidden>
        <svg class="hub-expand-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 4H4v5m11-5h5v5m0 6v5h-5M4 15v5h5"/></svg>
        <svg class="hub-restore-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9h5V4m11 5h-5V4m5 11h-5v5M4 15h5v5"/></svg>
      </button>
    </div>
    <div class="hub-home" id="hubHomePanel">
      <p class="hub-home-kicker">pdf-designer</p>
      <h2>Design Hub</h2>
      <p class="hub-home-lead">Start with your own résumé or browse the example documents.</p>
      <p><a class="hub-link" href="/wizard">Add your résumé</a></p>
      <div class="hub-home-grid" id="hubHomeGrid"></div>
      <details class="hub-home-support" id="hubSupport">
        <summary>Help &amp; support</summary>
        <p class="hub-support-copy">Find setup help, product information, and the app privacy notice.</p>
        <div class="hub-support-actions">
          <a class="hub-support-btn" href="/guide">User guide</a>
          <a class="hub-support-btn" href="https://jenninexus.com/pdf-designer" target="_blank" rel="noopener noreferrer">Product information</a>
          <a class="hub-support-btn" href="https://jenninexus.com/pdf-designer-privacy" target="_blank" rel="noopener noreferrer">Contact support &amp; privacy</a>
          <a class="hub-support-btn" href="https://github.com/jenninexus/pdf-designer" target="_blank" rel="noopener noreferrer">Setup help on GitHub</a>
        </div>
      </details>
    </div>
    <iframe id="main" title="Document preview" sandbox="allow-same-origin" src="about:blank" hidden></iframe>
  </div>
</main>

<script>
let DOCS = __DOCS__;
let PALETTES = __PALETTES__;
let PROFILE_IDS = __PROFILE_IDS__;

function escapeMarkup(value) {
  const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  return String(value).replace(/[&<>"']/g, char => entities[char]);
}

function documentUrl(path) {
  return "/" + path.split("/").map(encodeURIComponent).join("/");
}
const KIND_ORDER = ["all","resume","cover-letter","letter","work-samples","collage","gallery","example","other"];
const KIND_LABEL = {
  all: "All",
  resume: "Resumes",
  "cover-letter": "Cover Letters",
  letter: "Letters",
  "work-samples": "Work Samples",
  collage: "Collages",
  gallery: "Galleries",
  example: "Examples",
  other: "Other",
};

let selected = null;
let kindFilter = "all";

/* ---- Hub prefs (localStorage — survives Refresh + full page reload) ---- */
const HUB_PIN_KEY = "pdf-designer.hub.pinnedFolders";
const HUB_FOLDER_KEY = "pdf-designer.hub.folderFilter";
const HUB_PROFILE_KEY = "pdf-designer.hub.profileFilter";

function loadPinnedFolders() {
  try {
    const raw = JSON.parse(localStorage.getItem(HUB_PIN_KEY) || "[]");
    return Array.isArray(raw) ? raw.map(String).filter(Boolean) : [];
  } catch (_) { return []; }
}
function savePinnedFolders(pins) {
  try { localStorage.setItem(HUB_PIN_KEY, JSON.stringify([...new Set(pins)])); } catch (_) {}
}
function isPinned(folder) {
  return !!folder && loadPinnedFolders().includes(folder);
}
function togglePinFolder(folder) {
  if (!folder) return;
  const pins = loadPinnedFolders();
  const i = pins.indexOf(folder);
  if (i >= 0) pins.splice(i, 1);
  else pins.push(folder);
  savePinnedFolders(pins);
  buildFolderSelect();
}

function clearFolderMenuPos(menu) {
  if (!menu) return;
  menu.style.top = "";
  menu.style.left = "";
  menu.style.minWidth = "";
  menu.style.maxHeight = "";
}

function positionFolderMenu(picker, btn, menu) {
  if (!picker || !btn || !menu) return;
  if (!picker.classList.contains("open") || picker.closest(".hub-drawer")) {
    clearFolderMenuPos(menu);
    return;
  }
  const r = btn.getBoundingClientRect();
  const gap = 4;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const minW = Math.max(240, Math.round(r.width));
  const maxW = Math.min(420, Math.max(160, vw - 16));
  const width = Math.min(minW, maxW);
  let left = Math.round(r.left);
  if (left + width > vw - 8) left = Math.max(8, vw - 8 - width);
  if (left < 8) left = 8;
  let top = Math.round(r.bottom + gap);
  const maxH = Math.min(420, Math.floor(vh * 0.6));
  if (top + Math.min(maxH, 160) > vh - 8) {
    /* flip above trigger when not enough room below */
    top = Math.max(8, Math.round(r.top - gap - maxH));
  }
  menu.style.left = left + "px";
  menu.style.top = top + "px";
  menu.style.minWidth = width + "px";
  menu.style.maxWidth = maxW + "px";
  menu.style.maxHeight = maxH + "px";
}

function closeFolderPickers(exceptId) {
  document.querySelectorAll(".hub-folder-picker.open").forEach(p => {
    if (exceptId && p.id === exceptId) return;
    p.classList.remove("open");
    const btn = p.querySelector(".hub-folder-trigger");
    const menu = p.querySelector(".hub-folder-menu");
    if (btn) btn.setAttribute("aria-expanded", "false");
    if (menu) {
      menu.hidden = true;
      clearFolderMenuPos(menu);
    }
  });
}

function setFolderFilterValue(v, { silent = false } = {}) {
  const sel = document.getElementById("folderFilter");
  const drawerSel = document.getElementById("drawerFolderFilter");
  const next = v || "";
  if (sel) sel.value = next;
  if (drawerSel) drawerSel.value = next;
  const label = folderDisplayName(next);
  const lab = document.getElementById("folderFilterLabel");
  const dlab = document.getElementById("drawerFolderFilterLabel");
  if (lab) { lab.textContent = label; lab.title = label; }
  if (dlab) { dlab.textContent = label; dlab.title = label; }
  if (!silent && sel) sel.dispatchEvent(new Event("change"));
}

function folderDisplayName(folder) {
  if (!folder) return "all folders";
  if (folder === "@exports") return "Exports (all finished files)";
  if (folder === "_exports") return "_exports (fallback)";
  return folder;
}

function folderMenuRow(folder, { selected, pinned, isAll }) {
  const row = document.createElement("div");
  row.className = "hub-folder-item";
  row.classList.toggle("selected", selected);
  row.dataset.value = folder;
  const label = document.createElement("button");
  label.type = "button";
  label.setAttribute("aria-pressed", String(selected));
  label.className = "hub-folder-item-label";
  label.textContent = isAll ? "all folders" : folderDisplayName(folder);
  label.title = isAll ? "all folders" : folder;
  row.appendChild(label);
  if (!isAll) {
    const pin = document.createElement("button");
    pin.type = "button";
    pin.className = "hub-folder-pin";
    pin.title = pinned ? "Unpin folder" : "Pin folder (stays after Refresh)";
    pin.setAttribute("aria-label", pinned ? "Unpin " + folder : "Pin " + folder);
    pin.setAttribute("aria-pressed", pinned ? "true" : "false");
    const star = document.createElement("span");
    star.className = "hub-select-star";
    star.setAttribute("aria-hidden", "true");
    pin.append(star);
    pin.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const menu = row.parentElement;
      togglePinFolder(folder);
      menu.querySelector(`[data-value="${CSS.escape(folder)}"] .hub-folder-pin`)?.focus();
    });
    row.appendChild(pin);
  }
  label.addEventListener("click", () => {
    const trigger = row.closest(".hub-folder-picker").querySelector(".hub-folder-trigger");
    setFolderFilterValue(folder);
    closeFolderPickers();
    const drawer = document.getElementById("hubDrawer");
    if (drawer && drawer.classList.contains("open")) closeDrawer();
    else trigger.focus({ preventScroll: true });
  });
  return row;
}

function populateFolderMenu(menuEl, cur, all, pins) {
  if (!menuEl) return;
  menuEl.innerHTML = "";
  menuEl.appendChild(folderMenuRow("", { selected: !cur, pinned: false, isAll: true }));

  const pinnedAlive = pins.filter(p => all.includes(p));
  if (pinnedAlive.length) {
    const head = document.createElement("div");
    head.className = "hub-folder-section";
    head.textContent = "Pinned";
    menuEl.appendChild(head);
    for (const g of pinnedAlive.sort()) {
      menuEl.appendChild(folderMenuRow(g, { selected: cur === g, pinned: true, isAll: false }));
    }
  }

  const rest = all.filter(g => !pinnedAlive.includes(g));
  if (rest.length) {
    const head = document.createElement("div");
    head.className = "hub-folder-section";
    head.textContent = pinnedAlive.length ? "All folders" : "Folders";
    menuEl.appendChild(head);
    for (const g of rest) {
      menuEl.appendChild(folderMenuRow(g, { selected: cur === g, pinned: false, isAll: false }));
    }
  }
}

function populateFolderSelect(sel, cur, all, pins, pinSet) {
  if (!sel) return;
  sel.innerHTML = "";
  const allOpt = document.createElement("option");
  allOpt.value = "";
  allOpt.textContent = "all folders";
  sel.appendChild(allOpt);
  const pinnedAlive = pins.filter(p => all.includes(p));
  for (const g of [...pinnedAlive.sort(), ...all.filter(x => !pinSet.has(x))]) {
    const o = document.createElement("option");
    o.value = g;
    o.textContent = g;
    sel.appendChild(o);
  }
  if ([...sel.options].some(o => o.value === cur)) sel.value = cur;
  else sel.value = "";
}

function buildFolderSelect() {
  const sel = document.getElementById("folderFilter");
  const drawerSel = document.getElementById("drawerFolderFilter");
  const cur = sel ? sel.value : "";
  const all = uniqueFolders();
  const pins = loadPinnedFolders().filter(p => all.includes(p));
  const pinSet = new Set(pins);
  populateFolderSelect(sel, cur, all, pins, pinSet);
  populateFolderSelect(drawerSel, cur, all, pins, pinSet);
  const resolved = (sel && sel.value) || "";
  setFolderFilterValue(resolved, { silent: true });
  populateFolderMenu(document.getElementById("folderFilterMenu"), resolved, all, pins);
  populateFolderMenu(document.getElementById("drawerFolderFilterMenu"), resolved, all, pins);
}

function wireFolderPicker(pickerId, btnId, menuId) {
  const picker = document.getElementById(pickerId);
  const btn = document.getElementById(btnId);
  const menu = document.getElementById(menuId);
  if (!picker || !btn || !menu) return;
  btn.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    const willOpen = !picker.classList.contains("open");
    closeFolderPickers(willOpen ? pickerId : null);
    picker.classList.toggle("open", willOpen);
    btn.setAttribute("aria-expanded", willOpen ? "true" : "false");
    menu.hidden = !willOpen;
    if (willOpen) positionFolderMenu(picker, btn, menu);
    else clearFolderMenuPos(menu);
  });
}
wireFolderPicker("folderPicker", "folderFilterBtn", "folderFilterMenu");
wireFolderPicker("drawerFolderPicker", "drawerFolderFilterBtn", "drawerFolderFilterMenu");
document.addEventListener("click", (e) => {
  if (e.target.closest(".hub-folder-picker")) return;
  if (e.target.closest(".hub-folder-menu")) return;
  closeFolderPickers();
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  const picker = document.querySelector(".hub-folder-picker.open");
  if (!picker) return;
  closeFolderPickers();
  picker.querySelector(".hub-folder-trigger").focus({ preventScroll: true });
  e.preventDefault();
});
function repositionOpenFolderMenus() {
  document.querySelectorAll(".hub-folder-picker.open").forEach(p => {
    positionFolderMenu(p, p.querySelector(".hub-folder-trigger"), p.querySelector(".hub-folder-menu"));
  });
}
window.addEventListener("resize", repositionOpenFolderMenus);

function closeBarMenus() {
  const open = document.querySelectorAll(".hub-bar .hub-more[open]");
  if (!open.length) return;
  window.hubCloseContainedSelects?.();
  open.forEach(menu => { menu.open = false; });
}
document.addEventListener("pointerdown", (e) => {
  if (e.target.closest(".hub-bar .hub-more, .hub-select-menu, .hub-folder-menu")) return;
  closeBarMenus();
});
// A click inside the preview frame never reaches this document; focus moving there does.
window.addEventListener("blur", () => setTimeout(() => {
  if (document.activeElement?.tagName === "IFRAME") closeBarMenus();
}, 0));

/* Horizontal wheel-scroll on the header strip (and its scrollbar). */
(function hubBarWheelScroll() {
  const sc = document.getElementById("hubBarScroll");
  if (!sc) return;
  const onWheel = (e) => {
    if (Math.abs(e.deltaY) < Math.abs(e.deltaX)) return;
    if (sc.scrollWidth <= sc.clientWidth) return;
    e.preventDefault();
    sc.scrollLeft += e.deltaY;
  };
  sc.addEventListener("wheel", onWheel, { passive: false });
})();

const paletteSel = document.getElementById("palette");
const drawerPaletteSel = document.getElementById("drawerPalette");
function paletteKey(palette) {
  return JSON.stringify([palette.id, palette.mode]);
}

function buildPaletteSelects() {
  const previousKey = paletteSel.selectedOptions[0]?.dataset.favoriteKey;
  const entries = PALETTES.map((palette, index) => {
    const option = new Option(palette.name, index);
    option.dataset.favoriteKey = paletteKey(palette);
    return option;
  });
  const selectedIndex = entries.findIndex(option => option.dataset.favoriteKey === previousKey);
  for (const select of [paletteSel, drawerPaletteSel]) {
    if (!select) continue;
    select.replaceChildren(new Option("doc default", ""), ...entries.map(option => option.cloneNode(true)));
    select.selectedIndex = selectedIndex + 1;
  }
  window.hubSyncSelects?.();
}
buildPaletteSelects();
const appliedPaletteVars = new WeakMap();

function ensureHubScrollbars(doc) {
  if (!doc || !doc.head || doc.getElementById("hub-scroll-theme")) return;
  const style = doc.createElement("style");
  style.id = "hub-scroll-theme";
  style.textContent =
    "@media screen{:root[data-hub-canvas] body{background:color-mix(in srgb,var(--bg) 16%,#191a26)!important;}}" +
    "html{scrollbar-width:thin;scrollbar-color:rgba(143,152,196,.55) rgba(13,15,20,.35);}" +
    "*::-webkit-scrollbar{width:10px;height:10px;}" +
    "*::-webkit-scrollbar-track{background:rgba(13,15,20,.35);}" +
    "*::-webkit-scrollbar-thumb{background:rgba(143,152,196,.45);border-radius:999px;}" +
    "*::-webkit-scrollbar-thumb:hover{background:rgba(143,152,196,.7);}";
  doc.head.appendChild(style);
}

function applyPalette(iframe) {
  const palette = PALETTES[paletteSel.value];
  const doc = iframe.contentDocument;
  if (!doc) return;
  ensureHubScrollbars(doc);
  const st = doc.documentElement.style;
  for (const [key, value, priority] of appliedPaletteVars.get(doc) || []) {
    if (value) st.setProperty(key, value, priority);
    else st.removeProperty(key);
  }
  const originals = [];
  for (const [key, value] of Object.entries(palette?.vars || {})) {
    originals.push([key, st.getPropertyValue(key), st.getPropertyPriority(key)]);
    st.setProperty(key, value);
  }
  appliedPaletteVars.set(doc, originals);
  markHubCanvas(doc);
}

// Screen preview only (exports render from the source file). A dark document with a
// painted sheet gets a charcoal canvas around it, lightly tinted by its palette.
function markHubCanvas(doc) {
  const root = doc.documentElement;
  const sheet = doc.querySelector(".page");
  const hex = doc.defaultView.getComputedStyle(root).getPropertyValue("--bg").trim().match(/^#([0-9a-f]{6})$/i);
  const dark = hex && [0, 2, 4].reduce((sum, i, n) => sum + parseInt(hex[1].slice(i, i + 2), 16) * [0.2126, 0.7152, 0.0722][n], 0) < 70;
  const painted = sheet && doc.defaultView.getComputedStyle(sheet).backgroundColor !== "rgba(0, 0, 0, 0)";
  root.toggleAttribute("data-hub-canvas", Boolean(dark && painted));
}

function activeProfile() {
  const sel = document.getElementById("personFilter");
  return (sel && sel.value) || "";
}
function isExampleDoc(d) {
  const path = String(d.path || "").replace(/\\\\/g, "/");
  return (d.profile || d.person) === "examples" || d.bucket === "examples" || path.startsWith("examples/");
}
function docsForProfile(profile) {
  if (!profile) return DOCS;
  if (profile === "examples") return DOCS.filter(isExampleDoc);
  return DOCS.filter(d => (d.profile || d.person || null) === profile);
}
function counts() {
  const pool = docsForProfile(activeProfile());
  const c = { all: pool.length };
  for (const d of pool) c[d.kind] = (c[d.kind] || 0) + 1;
  return c;
}
function reconcileKindForProfile() {
  const c = counts();
  if (kindFilter !== "all" && !c[kindFilter]) kindFilter = "all";
}

function buildStats() { /* counts live on kind chips — no separate stats row */ }

function fillKindChipHost(wrap) {
  if (!wrap) return;
  const c = counts();
  wrap.innerHTML = "";
  for (const k of KIND_ORDER) {
    if (k !== "all" && !c[k]) continue;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip" + (kindFilter === k ? " on" : "");
    b.dataset.kind = k;
    b.setAttribute("aria-pressed", kindFilter === k ? "true" : "false");
    b.innerHTML = `${KIND_LABEL[k]}<span class="n">${c[k] || 0}</span>`;
    b.addEventListener("click", () => {
      kindFilter = k;
      setFolderFilterValue("", { silent: true });
      buildKindChips();
      renderLibrary();
      const first = filteredDocs()[0];
      if (first) select(first);
      const filters = wrap.closest("details");
      if (filters) {
        filters.open = false;
        filters.querySelector("summary").focus({ preventScroll: true });
      }
      closeDrawer();
    });
    wrap.appendChild(b);
  }
}
function buildKindChips() {
  fillKindChipHost(document.getElementById("kindChips"));
  fillKindChipHost(document.getElementById("drawerKindChips"));
}

function buildProfileSelects() {
  const primary = document.getElementById("personFilter");
  const current = primary ? primary.value : "";
  for (const select of [primary, document.getElementById("drawerPersonFilter")]) {
    if (!select) continue;
    select.innerHTML = '<option value="">all profiles</option>';
    for (const profile of PROFILE_IDS) {
      const option = document.createElement("option");
      option.value = profile;
      option.textContent = profile;
      select.appendChild(option);
    }
    select.value = PROFILE_IDS.includes(current) ? current : "";
  }
  window.hubSyncSelects?.();
}

function uniqueFolders(pool = docsForProfile(activeProfile())) {
  const folders = new Set(pool.flatMap(d => [d.root, d.group]).filter(Boolean));
  if (pool.some(d => String(d.path || "").replace(/\\\\/g, "/").startsWith("_exports/"))) {
    folders.add("_exports");
  }
  if (pool.some(d => d.artifact)) folders.add("@exports");
  return [...folders].sort();
}

function filteredDocs() {
  const q = document.getElementById("search").value.trim().toLowerCase();
  const folder = document.getElementById("folderFilter").value;
  const profile = document.getElementById("personFilter").value;
  const docs = DOCS.filter(d => {
    if (kindFilter !== "all" && d.kind !== kindFilter) return false;
    if (folder === "@exports") {
      if (!d.artifact) return false;
    } else if (folder) {
      const path = String(d.path || "").replace(/\\\\/g, "/");
      const folderPrefix = folder.endsWith("/") ? folder.slice(0, -1) : folder;
      if (d.group !== folder && !path.startsWith(folderPrefix + "/")) return false;
    }
    const dProfile = d.profile || d.person || null;
    if (profile === "examples") {
      if (!isExampleDoc(d)) return false;
    } else if (profile && dProfile !== profile) {
      return false;
    }
    if (q) {
      const hay = `${d.path} ${d.name} ${d.label} ${d.group} ${d.kind} ${dProfile || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
  // Public examples first in every kind so a fresh clone always has a card to click.
  docs.sort((a, b) => {
    const ae = a.path.startsWith("examples/") ? 0 : 1;
    const be = b.path.startsWith("examples/") ? 0 : 1;
    if (ae !== be) return ae - be;
    return String(a.path).localeCompare(String(b.path));
  });
  return docs;
}

const HUB_COMPARE_EXCLUDED_KEY = "pdf-designer.hub.compareExcluded";
const HUB_COMPARE_FOCUS_KEY = "pdf-designer.hub.compareFocus";
const HUB_DOCUMENT_PINS_KEY = "pdf-designer.hub.pinnedDocuments";

function loadPathSet(storage, key) {
  try {
    const raw = JSON.parse(window[storage].getItem(key) || "[]");
    return new Set(Array.isArray(raw) ? raw.filter(value => typeof value === "string") : []);
  } catch (_) { return new Set(); }
}

function savePathSet(storage, key, paths) {
  try { window[storage].setItem(key, JSON.stringify([...paths])); } catch (_) {}
}

let compareFocus = false;
try { compareFocus = sessionStorage.getItem(HUB_COMPARE_FOCUS_KEY) === "true"; } catch (_) {}
const compareExcluded = loadPathSet("sessionStorage", HUB_COMPARE_EXCLUDED_KEY);
const pinnedDocuments = loadPathSet("localStorage", HUB_DOCUMENT_PINS_KEY);

function reconcileLibraryPreferences() {
  const paths = new Set(DOCS.map(d => d.path));
  for (const [entries, storage, key] of [
    [compareExcluded, "sessionStorage", HUB_COMPARE_EXCLUDED_KEY],
    [pinnedDocuments, "localStorage", HUB_DOCUMENT_PINS_KEY],
  ]) {
    const size = entries.size;
    for (const path of entries) {
      if (!paths.has(path)) entries.delete(path);
    }
    if (entries.size !== size) savePathSet(storage, key, entries);
  }
}
function renderCompareControls(baseDocs) {
  const included = baseDocs.filter(d => !compareExcluded.has(d.path)).length;
  const excluded = baseDocs.length - included;
  const count = document.getElementById("visibleCount");
  const focus = document.getElementById("compareFocusBtn");
  const reset = document.getElementById("compareResetBtn");
  if (count) count.textContent = compareFocus ? `${included}/${baseDocs.length}` : String(baseDocs.length);
  if (focus) {
    focus.disabled = !baseDocs.length || (!excluded && !compareFocus);
    focus.classList.toggle("on", compareFocus);
    focus.textContent = compareFocus ? `Edit all ${baseDocs.length}` : `Focus ${included}`;
    focus.title = compareFocus
      ? "Show every filtered item so you can change the comparison set"
      : "Hide unchecked items and focus this comparison set";
  }
  if (reset) reset.disabled = !excluded;
  document.getElementById("compareNoneBtn").disabled = !included;
  focus.setAttribute("aria-pressed", String(compareFocus));
}

const sidebar = document.getElementById("sidebar");

function renderLibrary() {
  const baseDocs = filteredDocs();
  const docs = compareFocus ? baseDocs.filter(d => !compareExcluded.has(d.path)) : baseDocs;
  renderCompareControls(baseDocs);
  const scrollTop = sidebar.scrollTop;
  const collapsed = new Set([...sidebar.querySelectorAll("details[data-library-group]:not([open])")]
    .map(group => group.dataset.libraryGroup));
  sidebar.replaceChildren();
  if (!docs.length) {
    const profile = activeProfile();
    const owned = docsForProfile(profile).length;
    let msg = "No templates match these filters.";
    if (compareFocus && baseDocs.length) {
      msg = "No items are in focus. Choose All or Edit all.";
    } else if (profile && owned === 0) {
      msg = "No documents tagged “" + profile + "” yet. Pick all profiles, or add HTML under resumes/" + profile + "/.";
    } else if (profile) {
      msg = "No “" + profile + "” documents match this folder or kind. Try All or another folder.";
    }
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = msg;
    sidebar.append(empty);
    return;
  }
  const groups = new Map();
  const pinned = [];
  for (const d of docs) {
    if (pinnedDocuments.has(d.path)) pinned.push(d);
    else {
      if (!groups.has(d.group)) groups.set(d.group, []);
      groups.get(d.group).push(d);
    }
  }
  const sections = [...groups];
  if (pinned.length) sections.unshift([null, pinned]);
  for (const [group, list] of sections) {
    const det = document.createElement("details");
    det.className = "group";
    det.dataset.libraryGroup = group === null ? "pinned" : "folder:" + group;
    det.open = !collapsed.has(det.dataset.libraryGroup);
    const heading = group === null ? "Pinned" : group;
    const sum = document.createElement("summary");
    sum.innerHTML = `<span class="path" title="${escapeMarkup(heading)}">${escapeMarkup(heading)}</span><span class="count">${list.length}</span>`;
    det.appendChild(sum);
    for (const d of list) {
      const el = document.createElement("div");
      el.className = "thumb" + (selected && selected.path === d.path ? " sel" : "");
      el.dataset.path = d.path;
      const compareChecked = !compareExcluded.has(d.path);
      const badges = [`<span class="badge kind-${d.kind}">${d.kind}</span>`];
      const prof = d.profile || d.person;
      if (prof) badges.push(`<span class="badge person-${escapeMarkup(prof)}">${escapeMarkup(prof)}</span>`);
      if (d.bucket === "examples") badges.push('<span class="badge">template</span>');
      if (d.artifact) badges.push(`<span class="badge">${d.format || "export"}</span>`);
      const preview = d.artifact
        ? `<div class="frame artifact-frame"><span class="artifact-format">${String(d.format || "file").toUpperCase()}</span><span class="artifact-note">Open export</span></div>`
        : `<div class="frame"><iframe sandbox="allow-same-origin" loading="lazy" src="${documentUrl(d.path)}" scrolling="no" tabindex="-1" title=""></iframe></div>`;
      const pinned = pinnedDocuments.has(d.path);
      el.innerHTML =
        preview +
        `<div class="meta"><div class="thumb-title-row"><div class="name" title="${escapeMarkup(d.path)}">${escapeMarkup(d.name)}</div>` +
        `<button class="library-pin" type="button" aria-label="Pin ${escapeMarkup(d.name)}" aria-pressed="${pinned}" title="${pinned ? "Unpin from Library" : "Pin to top of Library"}"><span class="hub-select-star" aria-hidden="true"></span></button>` +
        `<label class="compare-check" title="Include in focused comparison"><input type="checkbox" ${compareChecked ? "checked" : ""} aria-label="Include ${escapeMarkup(d.name)} in comparison"><span aria-hidden="true"></span></label></div>` +
        `<div class="badges">${badges.join("")}</div></div>`;
      el.classList.toggle("compare-excluded", !compareChecked);
      el.querySelector(".library-pin").addEventListener("click", event => {
        event.stopPropagation();
        if (pinnedDocuments.has(d.path)) pinnedDocuments.delete(d.path);
        else pinnedDocuments.add(d.path);
        savePathSet("localStorage", HUB_DOCUMENT_PINS_KEY, pinnedDocuments);
        renderLibrary();
        const pin = sidebar.querySelector(`[data-path="${CSS.escape(d.path)}"] .library-pin`);
        const section = pin?.closest("details");
        if (section) section.open = true;
        pin?.focus();
      });
      el.querySelector(".compare-check")?.addEventListener("click", event => event.stopPropagation());
      const compareBox = el.querySelector(".compare-check input");
      compareBox.addEventListener("change", () => {
        if (compareBox.checked) compareExcluded.delete(d.path);
        else compareExcluded.add(d.path);
        savePathSet("sessionStorage", HUB_COMPARE_EXCLUDED_KEY, compareExcluded);
        if (compareFocus) {
          renderLibrary();
          document.getElementById("compareFocusBtn").focus({ preventScroll: true });
        } else {
          el.classList.toggle("compare-excluded", !compareBox.checked);
          renderCompareControls(baseDocs);
        }
      });
      wireScaledPreview(el.querySelector("iframe"));
      el.addEventListener("click", () => select(d, el));
      det.appendChild(el);
    }
    sidebar.appendChild(det);
  }
  sidebar.scrollTop = scrollTop;
}

document.getElementById("compareFocusBtn").addEventListener("click", () => {
  compareFocus = !compareFocus;
  try { sessionStorage.setItem(HUB_COMPARE_FOCUS_KEY, String(compareFocus)); } catch (_) {}
  renderLibrary();
});

function setFilteredFocus(include) {
  for (const d of filteredDocs()) {
    if (include) compareExcluded.delete(d.path);
    else compareExcluded.add(d.path);
  }
  savePathSet("sessionStorage", HUB_COMPARE_EXCLUDED_KEY, compareExcluded);
  renderLibrary();
}
document.getElementById("compareResetBtn").addEventListener("click", () => setFilteredFocus(true));
document.getElementById("compareNoneBtn").addEventListener("click", () => setFilteredFocus(false));

const main = document.getElementById("main");
const previewToggle = document.getElementById("previewToggle");
function fitDocumentPreview() {
  const doc = main.contentDocument;
  if (!doc || !doc.querySelector(".page") || !main.clientWidth) return;
  let fit = doc.getElementById("hub-preview-fit");
  if (!fit) {
    fit = doc.createElement("style");
    fit.id = "hub-preview-fit";
    doc.head.appendChild(fit);
  }
  fit.textContent = "";
  const width = doc.documentElement.scrollWidth;
  if (width > doc.documentElement.clientWidth) {
    fit.textContent = `@media screen { html { zoom: ${doc.documentElement.clientWidth / width}; } }`;
  }
}
main.addEventListener("load", () => {
  applyPalette(main);
  fitDocumentPreview();
});
new ResizeObserver(fitDocumentPreview).observe(main);
paletteSel.addEventListener("change", () => {
  applyPalette(main);
  document.querySelectorAll(".thumb iframe, .hub-home-preview iframe").forEach(f => applyPalette(f));
});

const HOME_KINDS = ["resume","cover-letter","letter","work-samples","collage","gallery"];

function setPreviewExpanded(expanded) {
  document.body.classList.toggle("preview-expanded", expanded);
  document.getElementById("hubLibrary").hidden = expanded;
  const label = expanded ? "Restore Library" : "Expand preview";
  previewToggle.setAttribute("aria-expanded", String(!expanded));
  previewToggle.setAttribute("aria-label", label);
  previewToggle.title = label;
}
previewToggle.addEventListener("click", () => {
  setPreviewExpanded(previewToggle.getAttribute("aria-expanded") === "true");
});

function hideHome() {
  const home = document.getElementById("hubHomePanel");
  const frame = document.getElementById("main");
  if (home) home.hidden = true;
  if (frame) frame.hidden = false;
  previewToggle.hidden = false;
}
function showHome() {
  const home = document.getElementById("hubHomePanel");
  const frame = document.getElementById("main");
  if (home) home.hidden = false;
  if (frame) { frame.hidden = true; frame.removeAttribute("src"); frame.src = "about:blank"; }
  setPreviewExpanded(false);
  previewToggle.hidden = true;
  document.querySelectorAll(".thumb").forEach(t => t.classList.remove("sel"));
  const bar = document.getElementById("stagebar");
  if (bar) bar.innerHTML = "<span>Public examples — pick a kind, or a card in the library</span>";
  const exportBtn = document.getElementById("exportBtn");
  if (exportBtn) exportBtn.disabled = true;
  buildHomeGrid();
}
function clearDocumentLocation() {
  try {
    const u = new URL(location.href);
    if (!u.searchParams.has("doc")) return;
    u.searchParams.delete("doc");
    history.replaceState(null, "", u.pathname + u.search + u.hash);
  } catch (_) {}
}

function goHome(opts) {
  const resetProfile = opts && opts.resetProfile;
  selected = null;
  kindFilter = "all";
  setFolderFilterValue("", { silent: true });
  const sel = document.getElementById("personFilter");
  if (resetProfile && sel && PROFILE_IDS.includes("examples")) {
    sel.value = "examples";
    const drawer = document.getElementById("drawerPersonFilter");
    if (drawer) drawer.value = "examples";
    try { localStorage.setItem(HUB_PROFILE_KEY, "examples"); } catch (_) {}
    window.hubSyncSelects?.();
  }
  reconcileKindForProfile();
  buildKindChips();
  buildFolderSelect();
  renderLibrary();
  showHome();
  clearDocumentLocation();
}
// Lay a document out at no less than Letter width, then scale it to its box. Fluid
// documents would otherwise lay out at the box width and look hugely zoomed.
const PAGE_W = 816;
const previewFits = new WeakMap();
const previewObserver = new ResizeObserver(entries => entries.forEach(e => previewFits.get(e.target)?.()));
function wireScaledPreview(frame) {
  if (!frame) return;
  const box = frame.parentElement;
  const fit = () => {
    if (!box.clientWidth || !box.clientHeight) return;
    frame.style.width = PAGE_W + "px";
    const width = Math.max(frame.contentDocument?.body?.scrollWidth || PAGE_W, PAGE_W);
    const scale = box.clientWidth / width;
    frame.style.width = width + "px";
    frame.style.height = (box.clientHeight / scale) + "px";
    frame.style.transform = `scale(${scale})`;
  };
  previewFits.set(box, fit);
  frame.addEventListener("load", () => { applyPalette(frame); fit(); });
  previewObserver.observe(box);
}

function buildHomeGrid() {
  const grid = document.getElementById("hubHomeGrid");
  if (!grid) return;
  grid.innerHTML = "";
  const pool = docsForProfile("examples").length ? docsForProfile("examples") : DOCS;
  for (const k of HOME_KINDS) {
    const d = pool.find(x => x.kind === k) || DOCS.find(x => x.kind === k);
    if (!d) continue;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "hub-home-card";
    const preview = d.artifact ? ""
      : `<span class="hub-home-preview" aria-hidden="true"><iframe sandbox="allow-same-origin" loading="lazy" src="${documentUrl(d.path)}" scrolling="no" tabindex="-1" title=""></iframe></span>`;
    b.innerHTML = preview + `<span class="hub-home-meta"><span class="hub-home-kind">${KIND_LABEL[k] || k}</span>`
      + `<span class="hub-home-name">${escapeMarkup(d.name)}</span>`
      + `<span class="hub-home-path" title="${escapeMarkup(d.path)}">${escapeMarkup(d.path)}</span></span>`;
    wireScaledPreview(b.querySelector("iframe"));
    b.addEventListener("click", () => {
      kindFilter = k;
      setFolderFilterValue("", { silent: true });
      buildKindChips();
      renderLibrary();
      select(d);
    });
    grid.appendChild(b);
  }
}

function stageFilterButton(label, type, value, className, pressed) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "badge stage-filter" + (className ? " " + className : "");
  button.textContent = label;
  button.dataset.filterType = type;
  button.dataset.filterValue = value;
  button.setAttribute("aria-label", "Filter library by " + type + ": " + label);
  button.setAttribute("aria-pressed", pressed ? "true" : "false");
  button.addEventListener("click", () => applyStageFilter(type, value));
  return button;
}

function renderStagebar(d) {
  const bar = document.getElementById("stagebar");
  if (!bar || !d) return;
  bar.replaceChildren();
  const kindLabel = KIND_LABEL[d.kind] || d.kind;
  bar.appendChild(stageFilterButton(
    kindLabel,
    "kind",
    d.kind,
    "kind-" + d.kind,
    kindFilter === d.kind,
  ));
  const profile = d.profile || d.person;
  if (profile) {
    bar.appendChild(stageFilterButton(
      profile,
      "profile",
      profile,
      "person-" + profile,
      activeProfile() === profile,
    ));
  }
  const root = d.root || String(d.path || "").split("/")[0] || "(root)";
  const folderLabel = folderDisplayName(root);
  const rootLabel = [kindLabel, profile].some(label => label?.toLowerCase() === folderLabel.toLowerCase())
    ? "Folder: " + folderLabel
    : folderLabel;
  bar.appendChild(stageFilterButton(
    rootLabel,
    "root",
    root,
    "",
    document.getElementById("folderFilter")?.value === root,
  ));
  const path = document.createElement("span");
  path.className = "path";
  path.textContent = d.path;
  bar.appendChild(path);
  const filename = document.getElementById("stageFilename");
  filename.textContent = d.path.split("/").at(-1);
  filename.title = d.path;
}

function applyStageFilter(type, value) {
  if (type === "kind") {
    kindFilter = value;
    setFolderFilterValue("", { silent: true });
    buildKindChips();
    renderLibrary();
  } else if (type === "profile") {
    const profile = document.getElementById("personFilter");
    if (!profile || !PROFILE_IDS.includes(value)) return;
    profile.value = value;
    applyProfileChange();
  } else if (type === "root") {
    buildFolderSelect();
    setFolderFilterValue(value);
  }
  renderStagebar(selected);
}

function select(d, el, { pushUrl = true, refresh = false } = {}) {
  selected = d;
  hideHome();
  document.querySelectorAll(".thumb").forEach(t => t.classList.remove("sel"));
  if (el) el.classList.add("sel");
  else {
    const match = document.querySelector(`.thumb[data-path="${CSS.escape(d.path)}"]`);
    if (match) match.classList.add("sel");
  }
  renderStagebar(d);
  const pdf = d.artifact && d.format === "pdf";
  if (pdf) main.removeAttribute("sandbox");
  else main.setAttribute("sandbox", "allow-same-origin");
  const url = new URL(pdf ? "/pdf-viewer?doc=" + encodeURIComponent(d.path) : documentUrl(d.path), location.href);
  if (refresh) url.searchParams.set("t", String(Date.now()));
  main.src = url.href;
  const exportBtn = document.getElementById("exportBtn");
  if (exportBtn) {
    exportBtn.disabled = d.exportable === false;
    exportBtn.title = d.exportable === false
      ? "Exported artifacts are preview-only — select an HTML source to export"
      : "Export selected document";
  }
  if (pushUrl) {
    try {
      const u = new URL(location.href);
      u.searchParams.set("doc", d.path);
      history.replaceState(null, "", u.pathname + u.search);
    } catch (_) {}
  }
}

/** Deep-link: /?doc=storage/jenni/defaults/….html — used by /vault pack links. */
function openFromQuery() {
  const raw = new URLSearchParams(location.search).get("doc");
  if (!raw) return false;
  const want = String(raw).replace(/^\\/+/,"").split("\\\\").join("/");
  const d = DOCS.find(x => x.path === want || x.path.endsWith("/" + want));
  if (!d) {
    document.getElementById("status").textContent = "doc not in library: " + want;
    return false;
  }
  // Clear filters that would hide the target, then select.
  kindFilter = "all";
  setFolderFilterValue("", { silent: true });
  const profile = d.profile || d.person || "";
  document.getElementById("personFilter").value = profile;
  document.getElementById("drawerPersonFilter").value = profile;
  window.hubSyncSelects?.();
  document.getElementById("search").value = "";
  buildKindChips();
  renderLibrary();
  select(d, null, { pushUrl: true });
  // Scroll the library card into view once thumbs paint.
  requestAnimationFrame(() => {
    const el = document.querySelector(`.thumb[data-path="${CSS.escape(d.path)}"]`);
    if (el) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
  return true;
}

/** Deep-link: /?palette=slate-ink&mode=dark — used by /recipes "Try in Hub". */
function openPaletteFromQuery() {
  const params = new URLSearchParams(location.search);
  const id = params.get("palette");
  if (!id) return false;
  const mode = params.get("mode") || "dark";
  const idx = PALETTES.findIndex(p => p.id === id && p.mode === mode);
  if (idx < 0) {
    document.getElementById("status").textContent = "palette not found: " + id + " · " + mode;
    return false;
  }
  paletteSel.value = String(idx);
  if (drawerPaletteSel) drawerPaletteSel.value = paletteSel.value;
  window.hubSyncSelects?.();
  applyPalette(main);
  document.querySelectorAll(".thumb iframe, .hub-home-preview iframe").forEach(f => applyPalette(f));
  document.getElementById("status").textContent = "palette: " + (PALETTES[idx].name || id);
  return true;
}

document.getElementById("folderFilter").addEventListener("change", () => {
  const v = document.getElementById("folderFilter").value;
  try { localStorage.setItem(HUB_FOLDER_KEY, v); } catch (_) {}
  const d = document.getElementById("drawerFolderFilter");
  if (d) d.value = v;
  const label = folderDisplayName(v);
  const lab = document.getElementById("folderFilterLabel");
  const dlab = document.getElementById("drawerFolderFilterLabel");
  if (lab) { lab.textContent = label; lab.title = label; }
  if (dlab) { dlab.textContent = label; dlab.title = label; }
  renderLibrary();
});
function applyProfileChange() {
  const v = document.getElementById("personFilter").value;
  try { localStorage.setItem(HUB_PROFILE_KEY, v); } catch (_) {}
  const d = document.getElementById("drawerPersonFilter");
  if (d) d.value = v;
  window.hubSyncSelects?.();
  setFolderFilterValue("", { silent: true });
  reconcileKindForProfile();
  buildKindChips();
  buildFolderSelect();
  renderLibrary();
}
document.getElementById("personFilter").addEventListener("change", applyProfileChange);
document.getElementById("hubHomeLink").addEventListener("click", (ev) => {
  if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
  ev.preventDefault();
  goHome({ resetProfile: true });
});
function readOutdir() {
  const a = document.getElementById("outdir");
  const b = document.getElementById("outdirDrawer");
  return (a && a.value) || (b && b.value) || null;
}
function syncOutdir(fromId) {
  const a = document.getElementById("outdir");
  const b = document.getElementById("outdirDrawer");
  if (!a || !b) return;
  if (fromId === "outdir") b.value = a.value;
  else a.value = b.value;
}
["outdir", "outdirDrawer"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => syncOutdir(id));
});

function syncSelectPair(primaryId, drawerId, onChange) {
  const a = document.getElementById(primaryId);
  const b = document.getElementById(drawerId);
  if (!a || !b) return;
  a.addEventListener("change", () => {
    b.value = a.value;
    window.hubSyncSelects?.();
    onChange?.();
  });
  b.addEventListener("change", () => { a.value = b.value; a.dispatchEvent(new Event("change")); });
}
syncSelectPair("fmt", "drawerFmt");
syncSelectPair("palette", "drawerPalette", () => {
  applyPalette(main);
  document.querySelectorAll(".thumb iframe, .hub-home-preview iframe").forEach(f => applyPalette(f));
});
(function wireDrawerPersonFolder() {
  const dp = document.getElementById("drawerPersonFilter");
  const df = document.getElementById("drawerFolderFilter");
  if (dp) dp.addEventListener("change", () => {
    document.getElementById("personFilter").value = dp.value;
    document.getElementById("personFilter").dispatchEvent(new Event("change"));
    closeDrawer();
  });
  if (df) df.addEventListener("change", () => {
    document.getElementById("folderFilter").value = df.value;
    document.getElementById("folderFilter").dispatchEvent(new Event("change"));
    closeDrawer();
  });
})();

/* ---- Drawer + search overlay (responsive ≤991.98 / nav_switch lg) ---- */
function closeDrawer() {
  window.hubCloseDrawer?.();
}
function openSearchOvl() {
  const ovl = document.getElementById("hubSearchOvl");
  const input = document.getElementById("searchOvlInput");
  if (!ovl) return;
  closeDrawer();
  window.hubCloseContainedSelects?.();
  document.querySelectorAll(".hub-bar .hub-more[open]").forEach(menu => { menu.open = false; });
  if (!ovl.open) ovl.showModal();
  if (input) {
    input.value = document.getElementById("search").value || "";
    input.focus();
    input.select();
  }
  renderSearchOvl();
}
function closeSearchOvl() {
  const ovl = document.getElementById("hubSearchOvl");
  if (ovl?.open) ovl.close();
}
function renderSearchOvl() {
  const box = document.getElementById("searchOvlResults");
  const input = document.getElementById("searchOvlInput");
  if (!box || !input) return;
  const q = input.value.trim().toLowerCase();
  document.getElementById("search").value = input.value;
  const hits = !q ? [] : DOCS.filter(d => {
    const hay = `${d.path} ${d.name} ${d.label} ${d.group} ${d.kind}`.toLowerCase();
    return hay.includes(q);
  }).slice(0, 40);
  box.replaceChildren();
  box.hidden = !q;
  if (!q) return;
  if (!hits.length) {
    box.innerHTML = '<div class="hub-search-ovl-empty">No matches</div>';
    return;
  }
  for (const d of hits) {
    const row = document.createElement("button");
    row.type = "button";
    row.className = "hub-search-ovl-item";
    row.innerHTML = `<span class="name">${escapeMarkup(d.name)}</span><span class="path">${escapeMarkup(d.path)}</span>`;
    row.addEventListener("click", () => {
      closeSearchOvl();
      kindFilter = "all";
      buildKindChips();
      renderLibrary();
      select(d, null, { pushUrl: true });
    });
    box.appendChild(row);
  }
}
(function wireSearch() {
  const searchTrigger = document.getElementById("searchTrigger");
  const searchOvl = document.getElementById("hubSearchOvl");
  const searchOvlInput = document.getElementById("searchOvlInput");
  if (searchTrigger) searchTrigger.addEventListener("click", openSearchOvl);
  document.getElementById("searchOvlClose").addEventListener("click", closeSearchOvl);
  if (searchOvl) {
    searchOvl.addEventListener("close", () => {
      if (!searchOvl.open) searchTrigger.focus({ preventScroll: true });
    });
    const searchCard = searchOvl.querySelector(".hub-search-ovl-inner");
    searchOvl.addEventListener("pointerdown", (e) => {
      // The full-screen glass is the backdrop; any pointer action outside the card closes it.
      if (!searchCard?.contains(e.target)) closeSearchOvl();
    });
  }
  if (searchOvlInput) {
    searchOvlInput.addEventListener("input", () => {
      renderSearchOvl();
      renderLibrary();
    });
    searchOvlInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        const first = document.querySelector(".hub-search-ovl-item");
        if (first) first.click();
      }
    });
  }
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openSearchOvl();
    }
  });
  const url = new URL(location.href);
  if (url.searchParams.get("search") === "1") {
    url.searchParams.delete("search");
    history.replaceState(history.state, "", url);
    openSearchOvl();
  }
})();

document.getElementById("exportBtn").addEventListener("click", async () => {
  const status = document.getElementById("status");
  if (!selected) { status.textContent = "select a template first"; return; }
  if (selected.exportable === false) {
    status.textContent = "preview only · select an HTML source to export";
    return;
  }
  status.textContent = "exporting…";
  const idx = paletteSel.value;
  const body = {
    doc: selected.path,
    format: document.getElementById("fmt").value,
    outDir: readOutdir(),
    cssVars: idx === "" ? null : PALETTES[idx].vars,
  };
  try {
    const r = await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json();
    status.textContent = data.ok ? ("saved: " + data.outputs.join(" · ")) : ("error: " + data.error);
  } catch (e) {
    status.textContent = "error: " + e;
  }
});

buildStats();
buildProfileSelects();
(function restoreHubPrefs() {
  try {
    const sel = document.getElementById("personFilter");
    const drawer = document.getElementById("drawerPersonFilter");
    const stored = localStorage.getItem(HUB_PROFILE_KEY);
    let prof = stored;
    if (stored == null) {
      prof = PROFILE_IDS.includes("examples") ? "examples" : "";
    }
    if (sel && (prof === "" || [...sel.options].some(o => o.value === prof))) {
      sel.value = prof;
      if (drawer) drawer.value = prof;
    }
  } catch (_) {}
})();
reconcileLibraryPreferences();
reconcileKindForProfile();
buildKindChips();
buildFolderSelect();
renderLibrary();
if (!openFromQuery()) goHome();
openPaletteFromQuery();

/* ---- Auto-refresh watcher ----
   Polls /api/version; when the tree signature changes (a new resume exported,
   an HTML source edited), refresh the library, reload the open preview, and
   flash a subtle toast. No manual restart needed. */
(function autoRefresh() {
  let sig = null;
  let busy = false;
  const INTERVAL = 1500;

  function toast(msg) {
    let t = document.getElementById("refreshToast");
    if (!t) {
      t = document.createElement("div");
      t.id = "refreshToast";
      t.style.cssText =
        "position:fixed;bottom:16px;right:16px;z-index:9999;padding:8px 14px;" +
        "border-radius:999px;font:600 12px/1 'Inter',system-ui,sans-serif;" +
        "background:rgba(20,20,22,0.92);color:#fff;border:1px solid rgba(255,255,255,0.18);" +
        "box-shadow:0 6px 24px rgba(0,0,0,0.4);opacity:0;transition:opacity .25s;pointer-events:none;";
      document.body.appendChild(t);
    }
    t.textContent = msg;
    t.style.opacity = "1";
    clearTimeout(t._h);
    t._h = setTimeout(() => { t.style.opacity = "0"; }, 2200);
  }

  function applyDocs(data) {
    const prevCount = DOCS.length;
    const previousPath = selected?.path;
    DOCS = data.docs;
    PROFILE_IDS = Array.isArray(data.profiles) ? data.profiles : PROFILE_IDS;
    selected = previousPath ? DOCS.find(d => d.path === previousPath) || null : null;
    if (Array.isArray(data.palettes)) {
      PALETTES = data.palettes;
      buildPaletteSelects();
    }
    reconcileLibraryPreferences();
    const availableFolders = uniqueFolders(DOCS);
    const pins = loadPinnedFolders();
    const survivingFolders = pins.filter(folder => availableFolders.includes(folder));
    if (survivingFolders.length !== pins.length) savePinnedFolders(survivingFolders);
    buildProfileSelects();
    reconcileKindForProfile();
    buildKindChips();
    buildFolderSelect();
    renderLibrary();
    if (selected) {
      select(selected, null, { pushUrl: false, refresh: true });
    } else if (previousPath) {
      clearDocumentLocation();
      showHome();
    } else {
      buildHomeGrid();
    }
    return DOCS.length - prevCount;
  }

  let request = 0;
  async function refresh(force = false) {
    if (busy && !force) return;
    busy = true;
    const current = ++request;
    try {
      const r = await fetch(force ? "/api/version?refresh=1" : "/api/version", { cache: "no-store" });
      if (!r.ok) throw new Error("refresh failed");
      const data = await r.json();
      if (current !== request) return;
      const changed = sig !== data.sig;
      const first = sig === null;
      sig = data.sig;
      if (!changed && !force) return;
      if (first && !force && JSON.stringify(data.docs) === JSON.stringify(DOCS)
          && JSON.stringify(data.profiles) === JSON.stringify(PROFILE_IDS)) return;
      const delta = applyDocs(data);
      if (force) {
        toast(delta === 0 ? ("refreshed · " + DOCS.length + " docs")
              : (delta > 0 ? "＋" : "") + delta + " · " + DOCS.length + " docs");
      } else if (!first) {
        toast(delta ? (delta > 0 ? "＋" : "") + delta + " · " + DOCS.length + " docs" : "updated");
      }
    } catch (_) {
      if (force && current === request) toast("refresh failed");
    } finally {
      if (current === request) busy = false;
    }
  }

  const rb = document.getElementById("refreshBtn");
  if (rb) rb.addEventListener("click", () => refresh(true));

  refresh();
  setInterval(refresh, INTERVAL);
})();
</script>
<script src="/_hub/drawer-resize.js"></script>
<script src="/_hub/hub-select.js"></script>
<script src="/_hub/hub-chrome.js"></script>
<script src="/_hub/splash.js"></script>
<script src="/_hub/hub-modes.js"></script>
</body>
</html>
"""


def make_handler(root: Path, docs: list[dict], palettes: list[dict], *, theme_demo: Path | None = None):
    root = root.resolve()

    def library_page(documents, current_palettes, profiles):
        fields = {"__DOCS__": documents, "__PALETTES__": current_palettes, "__PROFILE_IDS__": profiles}
        fields = {key: json.dumps(value).replace("<", r"\u003c") for key, value in fields.items()}
        fields["__PROFILE_OPTIONS__"] = profile_options(profiles)
        return re.sub(r"__DOCS__|__PALETTES__|__PROFILE_IDS__|__PROFILE_OPTIONS__",
                      lambda match: fields[match[0]], APP_HTML).encode("utf-8")

    profiles = available_profile_ids(root, docs)
    app_page = library_page(docs, palettes, profiles)

    def resolve_asset(rel):
        return resolve_document_asset(root, rel)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str, *, document=False):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            page_url = f"http://{self.headers.get('Host', '')}{self.path}"
            self.send_header("Content-Security-Policy", document_csp(page_url) if document else "frame-ancestors 'self'")
            if document:
                self.send_header("X-DNS-Prefetch-Control", "off")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                # Browser refreshes and closed preview tabs can abandon an
                # in-flight poll. The response is no longer observable, so do
                # not turn a normal client disconnect into a server traceback.
                return

        def _allowed_request(self, *, write=False):
            port = self.server.server_address[1]
            authority = f"127.0.0.1:{port}" if port != 80 else "127.0.0.1"
            origins = self.headers.get_all("Origin", [])
            fetch_site = self.headers.get("Sec-Fetch-Site")
            if (
                self.headers.get_all("Host", []) != [authority]
                or not self.path.startswith("/") or self.path.startswith("//")
                or (origins and origins != [f"http://{authority}"])
                or (fetch_site not in (None, "none", "same-origin") and
                    (write or self.headers.get("Sec-Fetch-Mode") != "navigate" or
                     self.headers.get("Sec-Fetch-Dest") != "document" or
                     unquote(urlparse(self.path).path).startswith("/api/")))
            ):
                self._send(403, b'{"ok": false, "error": "local Hub request required"}', "application/json")
                return False
            if write and self.headers.get_content_type() != "application/json":
                self._send(415, b'{"ok": false, "error": "JSON required"}', "application/json")
                return False
            return True

        def do_GET(self):
            if not self._allowed_request():
                return
            path = unquote(urlparse(self.path).path)
            if path == "/theme-demo":
                if theme_demo is None or not theme_demo.is_file():
                    self.send_error(404)
                else:
                    self._send(200, theme_demo.read_bytes(), "text/html; charset=utf-8")
                return
            if path in ("/", "/index.html"):
                current_docs = scan_documents(root, servable_only=True)
                current_palettes = load_palettes(root)
                current_profiles = available_profile_ids(root, current_docs)
                body = (
                    app_page if (current_docs, current_palettes, current_profiles) == (docs, palettes, profiles)
                    else library_page(current_docs, current_palettes, current_profiles)
                )
                self._send(200, body, "text/html; charset=utf-8")
                return
            if path == "/api/version":
                # Auto-refresh poll: current tree signature + a fresh doc list.
                # Re-scanning docs here keeps the sidebar live when HTML sources
                # or generated output/_exports artifacts change, without restarting the server.
                sig = tree_signature(root)
                current_docs = scan_documents(root, servable_only=True)
                payload = {
                    "sig": sig,
                    "docs": current_docs,
                    "profiles": available_profile_ids(root, current_docs),
                }
                if parse_qs(urlparse(self.path).query).get("refresh") == ["1"]:
                    payload["palettes"] = load_palettes(root)
                self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
                return
            if path == "/api/vault-overview":
                qs = parse_qs(urlparse(self.path).query)
                profile = (qs.get("profile") or [None])[0]
                payload = build_vault_overview(root, profile=profile)
                for user in payload.get("users", []):
                    for pack in user.get("goToPacks", []):
                        if pack["htmlExists"]:
                            pack["htmlExists"] = resolve_document_asset(root, pack["html"]) is not None
                self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
                return
            if path == "/api/voice-card":
                qs = parse_qs(urlparse(self.path).query)
                # An omitted query is always the public Jane demo.  A local
                # profile is read only when the browser explicitly names it.
                profile = (qs.get("profile") or [None])[0]
                payload = build_voice_card(root, profile=profile)
                self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
                return
            if path == "/api/recipe-gallery":
                payload = build_recipe_gallery(root)
                self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
                return
            if path == "/api/starter-options":
                presets = _REPO_ROOT / "themes" / "presets"
                public = {file.stem for file in presets.glob("*.json")}
                public.add("default-resume")
                options = {}
                available = load_palettes(root)
                paper = {item["mode"]: item["vars"] for item in available if item["id"] == "default-resume"}
                for palette in available:
                    ident = palette["id"]
                    if ident in public or starter_brand_available(root, ident):
                        label = "Default Résumé" if ident == "default-resume" else palette["name"].rsplit(" · ", 1)[0]
                        option = options.setdefault(ident, {"id": ident, "label": label, "samples": {}})
                        mode = palette["mode"]
                        vars_ = palette["vars"]
                        option[mode] = vars_.get("--primary")
                        base = paper.get(mode, {})
                        option["samples"][mode] = {
                            "paper": base.get("--surface"),
                            "ink": base.get("--text"),
                            "primary": vars_.get("--primary"),
                            "secondary": vars_.get("--secondary"),
                            "accent": vars_.get("--accent"),
                            "support": vars_.get("--support"),
                        }
                self._send(200, json.dumps({
                    "palettes": [p for p in options.values() if p.get("light") and p.get("dark")],
                    "featuredPaletteIds": _FEATURED_STARTER_PALETTES,
                    "layouts": STARTER_LAYOUTS,
                    "maxImportBytes": MAX_IMPORT_BYTES,
                }).encode(), "application/json")
                return
            if path == "/api/pdf-info":
                qs = parse_qs(urlparse(self.path).query)
                target = resolve_asset((qs.get("doc") or [""])[0])
                if target is None or target.suffix.lower() != ".pdf":
                    self._send(404, b'{"ok": false, "error": "PDF not found"}', "application/json")
                    return
                try:
                    payload = {"ok": True, **pdf_preview_info(target)}
                    self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
                except Exception as exc:
                    payload = {"ok": False, "error": str(exc)}
                    self._send(500, json.dumps(payload).encode("utf-8"), "application/json")
                return
            if path == "/api/pdf-page":
                qs = parse_qs(urlparse(self.path).query)
                target = resolve_asset((qs.get("doc") or [""])[0])
                if target is None or target.suffix.lower() != ".pdf":
                    self._send(404, b"PDF not found", "text/plain")
                    return
                try:
                    page_index = int((qs.get("page") or ["0"])[0])
                    scale = float((qs.get("scale") or ["2"])[0])
                    self._send(200, render_pdf_preview_page(target, page_index, scale), "image/png")
                except (ValueError, IndexError) as exc:
                    self._send(400, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
                except Exception as exc:
                    self._send(500, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
                return
            if path in ("/vault", "/vault.html"):
                target = (_STATIC_DIR / "vault.html").resolve()
                if not target.is_file():
                    self._send(404, b"vault.html missing", "text/plain")
                    return
                self._send(200, target.read_bytes(), "text/html; charset=utf-8")
                return
            if path in ("/guide", "/guide.html"):
                target = (_STATIC_DIR / "guide.html").resolve()
                if not target.is_file():
                    self._send(404, b"guide.html missing", "text/plain")
                    return
                self._send(200, target.read_bytes(), "text/html; charset=utf-8")
                return
            if path in ("/wizard", "/wizard.html"):
                target = (_STATIC_DIR / "wizard.html").resolve()
                if not target.is_file():
                    self._send(404, b"wizard.html missing", "text/plain")
                    return
                self._send(200, target.read_bytes(), "text/html; charset=utf-8")
                return
            if path in ("/recipes", "/recipes.html"):
                target = (_STATIC_DIR / "recipes.html").resolve()
                if not target.is_file():
                    self._send(404, b"recipes.html missing", "text/plain")
                    return
                self._send(200, target.read_bytes(), "text/html; charset=utf-8")
                return
            if path in ("/pdf-viewer", "/pdf-viewer.html"):
                target = (_STATIC_DIR / "pdf-viewer.html").resolve()
                if not target.is_file():
                    self._send(404, b"pdf-viewer.html missing", "text/plain")
                    return
                self._send(200, target.read_bytes(), "text/html; charset=utf-8")
                return
            if path.startswith("/_hub/"):
                name = path[len("/_hub/") :]
                if not re.fullmatch(r"[A-Za-z0-9._-]+", name or ""):
                    self._send(404, b"not found", "text/plain")
                    return
                target = (_STATIC_DIR / name).resolve()
                if not str(target).startswith(str(_STATIC_DIR.resolve())) or not target.is_file():
                    self._send(404, b"not found", "text/plain")
                    return
                ctype = {
                    ".css": "text/css; charset=utf-8",
                    ".js": "text/javascript; charset=utf-8",
                    ".svg": "image/svg+xml",
                    ".png": "image/png",
                    ".woff2": "font/woff2",
                }.get(target.suffix.lower(), "application/octet-stream")
                self._send(200, target.read_bytes(), ctype)
                return
            target = resolve_asset(path.lstrip("/"))
            if target is None:
                self._send(404, b"not found", "text/plain")
                return
            suffix = target.suffix.lower()
            self._send(200, target.read_bytes(), DOCUMENT_TYPES[suffix], document=suffix in {".html", ".svg"})

        def do_POST(self):
            if not self._allowed_request(write=True):
                return
            path = urlparse(self.path).path
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError:
                length = 0
            if length < 0:
                self._send(400, b'{"ok": false, "error": "invalid body length"}', "application/json")
                return
            if length > 4 * ((MAX_IMPORT_BYTES + 2) // 3) + 120_000:
                self._send(
                    413,
                    json.dumps({"ok": False, "error": "payload too large"}).encode(),
                    "application/json",
                )
                return
            raw = self.rfile.read(length) if length else b"{}"
            if path == "/api/import-brand":
                try:
                    if length > 64_000:
                        raise ValueError("Choose a palette JSON smaller than 64 KB.")
                    ident = save_brand_palette(root, json.loads(raw))
                    payload = {"ok": True, "id": ident}
                except (ValueError, OSError, AttributeError) as error:
                    # JSON/validation errors are actionable. Filesystem details stay local.
                    payload = {"ok": False, "error": str(error) if isinstance(error, ValueError)
                               else "The local palette could not be saved."}
                self._send(200, json.dumps(payload).encode(), "application/json")
                return
            if path == "/api/import-resume":
                try:
                    req = json.loads(raw.decode("utf-8"))
                    draft = draft_from_uploads(req.get("files") or [])
                    if req.get("slug"):
                        draft["slug"] = str(req["slug"]).strip().lower()
                    self._send(200, json.dumps({"ok": True, "draft": draft}).encode(), "application/json")
                except Exception as exc:
                    self._send(200, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
                return
            if path == "/api/save-starter":
                try:
                    req = json.loads(raw.decode("utf-8"))
                    options = req.get("resumeOptions")
                    if options is not None and (not isinstance(options, dict) or options.get("reviewed") is not True):
                        raise ValueError("Review the imported entries before creating a résumé draft.")
                    result = save_starter(
                        root,
                        req.get("draft") or {},
                        slug=req.get("slug"),
                        overwrite=bool(req.get("overwrite")),
                        template_root=_REPO_ROOT,
                        resume_options=options,
                    )
                    self._send(200, json.dumps(result).encode(), "application/json")
                except Exception as exc:
                    self._send(200, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")
                return
            if path != "/api/export":
                self._send(404, b"{}", "application/json")
                return
            try:
                req = json.loads(raw.decode("utf-8"))
                doc = resolve_asset(req["doc"])
                if doc is None or doc.suffix.lower() != ".html":
                    raise ValueError(f"bad doc path: {req['doc']}")
                fmt = req.get("format", "pdf-light")
                pdf_theme = "dark" if fmt.endswith("-dark") else None
                with doc.open(encoding="utf-8", errors="replace") as source:
                    starter_resume = "data-starter-resume" in source.read(256)
                if starter_resume:
                    from .check_overflow import check_overflow

                    if check_overflow(
                        str(doc), pdf_theme=pdf_theme or "light", workspace=root,
                        resolve_asset=resolve_asset, content_width_px=STARTER_CONTENT_WIDTH_PX,
                    ):
                        raise ValueError("This résumé exceeds its page space. Shorten or move entries in the HTML draft before exporting.")
                out_dir = req.get("outDir") or None
                if fmt.startswith("png"):
                    outputs = [
                        str(p)
                        for p in render_to_png(str(doc), out_dir, pdf_theme=pdf_theme,
                                               workspace=root, resolve_asset=resolve_asset)
                    ]
                else:
                    pdf = export_html_to_pdf(
                        str(doc),
                        output_dir=out_dir,
                        pdf_theme="grayscale" if fmt == "pdf-grayscale" else pdf_theme,
                        css_vars=req.get("cssVars"),
                        workspace=root,
                        resolve_asset=resolve_asset,
                    )
                    outputs = [str(pdf)]
                self._send(200, json.dumps({"ok": True, "outputs": outputs}).encode(), "application/json")
            except Exception as exc:
                self._send(200, json.dumps({"ok": False, "error": str(exc)}).encode(), "application/json")

    return Handler


def _write_ready_file(path: str | Path | None, url: str) -> None:
    """Publish the bound loopback URL for a local desktop host, if requested."""
    if path is None:
        return
    ready_path = Path(path)
    ready_path.parent.mkdir(parents=True, exist_ok=True)
    ready_path.write_text(url + "\n", encoding="utf-8")


def serve(
    root: str | None = None,
    port: int = 8787,
    open_browser: bool = True,
    ready_file: str | Path | None = None,
    preferred_port: int = 0,
    dev_theme_demo: bool = False,
):
    root_path = Path(root).resolve() if root else _REPO_ROOT
    if not root_path.is_dir():
        raise FileNotFoundError(root_path)
    docs = scan_documents(root_path, servable_only=True)
    palettes = load_palettes(root_path)
    theme_demo = _REPO_ROOT / "storage/dev/theme-demo.html" if dev_theme_demo else None
    handler = make_handler(root_path, docs, palettes, theme_demo=theme_demo)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", preferred_port or port), handler)
    except OSError:
        if not preferred_port:
            raise
        server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{server.server_port}/"
    by_kind = {}
    for d in docs:
        by_kind[d["kind"]] = by_kind.get(d["kind"], 0) + 1
    kind_summary = ", ".join(f"{k}={v}" for k, v in sorted(by_kind.items()))
    print(f"Design Hub: {url}")
    print(f"  {len(docs)} templates ({kind_summary})")
    print(f"  {len(palettes)} palettes · root: {root_path}")
    print("  Filters: kind · folder · person · search — Ctrl+C to stop.")
    _write_ready_file(ready_file, url)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    args = sys.argv[1:]
    port = 8787
    preferred_port = 0
    open_browser = True
    dev_theme_demo = False
    root = None
    ready_file = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--port":
            port = int(args[i + 1])
            i += 1
        elif a.startswith("--port="):
            port = int(a.split("=", 1)[1])
        elif a == "--preferred-port":
            preferred_port = int(args[i + 1])
            i += 1
        elif a == "--dev-theme-demo":
            dev_theme_demo = True
        elif a == "--no-open":
            open_browser = False
        elif a == "--ready-file":
            ready_file = args[i + 1]
            i += 1
        elif a.startswith("--ready-file="):
            ready_file = a.split("=", 1)[1]
        elif a in ("-h", "--help"):
            print(__doc__)
            raise SystemExit(0)
        else:
            root = a
        i += 1
    serve(root, port=port, open_browser=open_browser, ready_file=ready_file,
          preferred_port=preferred_port, dev_theme_demo=dev_theme_demo)


if __name__ == "__main__":
    main()
