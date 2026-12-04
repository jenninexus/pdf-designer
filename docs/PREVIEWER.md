# Design Hub — Previewer & the App Roadmap

How you preview styles and pick winners in pdf-designer — today as a local
web app, eventually as a windowed desktop app. Design principle first, then
what exists, then the phased roadmap.

## The one rule that makes previews trustworthy

**The Python engine is the only renderer.** Every preview is the *same HTML
file* the exporter prints, shown in the same browser engine. The app layers
(gallery, palette swapper, future canvas editor) are thin shells that never
re-implement rendering — so the preview you pick is byte-for-byte what
exports, this year and in five years. UI layers may come and go; documents
and the CLI keep working without them (headless parity).

## What exists now: `pdf_tool.preview`

```powershell
pip install -e .                          # one-time: makes pdf_tool importable from the repo root
python -m pdf_tool.preview                # scan the repo, open http://127.0.0.1:8787
python -m pdf_tool.preview path/to/dir    # scan any directory (e.g. one application folder)
python -m pdf_tool.preview examples        # exact public-seed library (no local workspace documents)
python -m pdf_tool.preview --port 9000 --no-open
```

### What a new user sees

`python -m pdf_tool.preview` scans the **current checkout** — root nouns (`resumes/`,
`_job-apps/`, `collages/`, `users/`, `vaults/`, `profiles/`, `brands/`) plus tracked
`examples/` and `layouts/`. The `storage/` directory was retired 2026-08-17; `pdf_tool.paths`
still maps old `storage/<user>/…` preview URLs to `resumes/<user>/…` when the live file exists.
A fresh clone contains only tracked files, so it has no personal cards to discover. To inspect
the release experience exactly, run `python -m pdf_tool.preview examples`: the library contains
only the tracked default resume, cover letter, letter, work samples, collage, and gallery examples.
The [résumé studio walkthrough](../examples/README.md#resume-studio) links to the renderable examples.

Library, Recipes, Vault, and Wizard open with a **PDF Designer** title screen: the
iridescent crystal D, the "Local document design studio" line, floating glass pages,
slow liquid light and rainbow-rim buttons on a dedicated navy launch palette. Document
export colors continue to follow the selected document palette. The welcome waits for
**Open Design Hub** or **Start wizard**. Enter activates the focused action, and Escape
opens the Hub. A mouse moves the ambient highlight, tilts the D and shifts the pages.
Narrow or short windows drop the pages; phones pause the blurred layers. Reduced motion
leaves the welcome static and dismisses it instantly on activation. `?no-splash=1` opens the destination
directly, as do document, palette, and search links. `?splash=1` replays the welcome and is used by the packaged app.

Hub chrome buttons share one family in `hub.css`: `.hub-btn` with `is-liquid` (primary),
`is-glass`, `is-ice`, `is-violet` or `is-quiet`. Ice and violet outlines are the secondary actions in
Vault, Recipes and the Wizard. Hover only fades light and glow; nothing sweeps or moves. Recipes opens as a grid with live example previews,
category filters, search and a remembered Grid/List toggle; List keeps the ids, paths and commands.
Focus rings stay off for mouse and touch and appear once Tab or the arrow keys are used. Vault lists résumé packs first,
with skills and role tracks side by side from 992px. The Wizard shows validation beside the field.

The app mark and Windows icon are rebuilt from one master with
`python scripts/build-app-icons.py <master.png>`.
Settings shows Appearance and **Help & support** as open sections: the offline **User guide** (`/guide`,
`static/guide.html`, also exportable as the PDF manual), contact and privacy
([privacy notice](https://jenninexus.com/pdf-designer-privacy)), product information and the Library help block.
Inside the Windows app only, an **App** section adds Restart app and Close app (see [Windows desktop](WINDOWS-ELECTRON.md)).
Document previews are laid out at Letter width or wider and scale with their card or the Library sash.

The Hub links a generated Aesyna static adapter at `/_hub/hub-aesyna.css`; authoring
tokens live in the `syna-theme-kit` PDF Designer profile. The `www-theme-kit` profile and
breakpoint tokens remain the responsive breakpoint source of truth. The adapter supplies
the local Hub's Aesyna visual tokens and motion values; it does not replace the shared
breakpoint contract.

**No MCP / always-on server.** Optional temporary localhost only. CLI export works without it.

On compact layouts, the Design Hub drawer is a hamburger sheet through **991.98px**. **Phones** (≤575.98 and short landscape max-height 480) get a **full-bleed** sheet (no leftover strip). **Tablet / laptop hamburger** (576–991.98) gets an **almost-full flexible end-panel** (`min(92vw, 100vw - 24px)`) with the grab-edge sash on — a peek of the stage stays visible; never 100vw on a laptop. It closes with its top-right **X**, the
backdrop, or Escape. Its manual **Refresh** control sits beside that X. Library, Recipes, Vault, and Wizard share that drawer contract.

For the Windows-first browser launcher, see
[`GETTING-STARTED.md`](GETTING-STARTED.md#first-local-hub-session). The completed acceptance spike is kept in the local operations archive.

### Application identity and workspace modes

The D mark, **Search**, and the **Profiles** chooser stay in that order at the leading edge while
the workspace links scroll. Profiles are available in Library and Vault. Search opens the
Library search overlay from every workspace. The D mark opens the template landing page.
Returning via **Library** restores its selected document URL within the browser tab.

The workspace links run **Library**, **Recipes**, **Vault**, then **Wizard**. Each has an accessible
name, keyboard focus ring and current-page state. The desktop toolbar groups document type and
folder under **Filters**. **Export** runs with the current settings and its adjacent chevron opens
format, preview palette and output folder. Open **Settings → Appearance** on desktop, or
**Menu → Appearance** on compact screens, to choose light or dark Hub chrome. The choice is saved
for this browser and applies to the PDF reader too. Export format and document palette have their
own controls.

### Auto-refresh (no restart when you export)

The hub **refreshes itself** when documents change — you don't restart it after exporting a new resume
or editing a source. A client poller hits **`GET /api/version`** (~every 1.5s), which returns a cheap
tree *signature* (count + newest mtime + total size over `*.html` sources and generated-file trees)
plus a fresh document list. When the signature changes, the sidebar re-renders, the open preview reloads
(cache-busted), and a small toast flashes (`＋1 document`). So the loop is simply: **export or edit → the
hub updates on its own.** The signature is coarse and content-free (never reads file bytes), so it stays
fast on a large tree. If the server is briefly down mid-poll, the client just retries the next tick.

### HTTP freshness

The loopback Hub sends `Cache-Control: no-store` on its pages, static assets and API responses.
Reload an open tab to pick up changed Hub CSS or JavaScript. The document poller above refreshes
document content in an already open workspace. An installed desktop bundle receives shell updates
with an app release.

### Chrome vs document tokens

| Layer | Where | Purpose |
|---|---|---|
| **Hub chrome** | `src/pdf_tool/static/hub.css` | App shell (filters, library, stage). Vendored `--dash-*` from **www-theme-kit** dashboard tokens + glass. Official profile: [`www-theme-kit/profiles/pdf-designer.json`](../../www-theme-kit/profiles/pdf-designer.json). |
| **Document brands** | `themes/*.json` + `themes/presets/*.json` + `brands/brand-*.json` | Palette swapper / WYSIWYG export. Personal SSOT — see [`STORAGE.md`](STORAGE.md). |

### Breakpoints (one project reference)

| Pointer | Role |
|---|---|
| [`.config/mcp-pdf-designer.example.json#breakpoints`](../.config/mcp-pdf-designer.example.json) | Tracked seed for the gitignored local MCP config. The breakpoint block links to the set, profile and runtime sources. |
| [PDF Designer profile](../../www-theme-kit/profiles/pdf-designer.json) | Owns the selected navigation, library and short-landscape rules |
| `www-theme-kit/scss/_breakpoint-tokens.scss` | Shared numeric tokens / mixins (www-theme-kit is the consumer SSOT for this repo) |
| `hub.css` `@media` | Hard-codes the same `.98px` maxes (CSS cannot `var()` inside `@media`) |

Hub layout: **library left + viewer right** from **576px** up (desktop / tablet). Stacks only below
**575.98px** (phones) and in **short landscape** (`max-height: 480px`). The stacked library stays
scrollable and gives the preview more vertical space when a document is open. Drawer (hamburger) from
**≤991.98px** (`nav_switch: lg`) so desktop windows from 992px show Filters and the Settings gear in the toolbar.
The main action row is **52px**. Below **576px**, a labeled workspace row keeps all four destinations
reachable at 320px. From **576px to 1199px**, workspace links fit on the action row as icons.
Starting at **1200px**, the same row shows workspace, Search and Export labels. Header and drawer
icons share a 36px control that expands to 44px for coarse pointers. The drawer contains focus
and returns it to the trigger on dismissal. Reduced motion removes drawer travel.
The regression matrix covers 320, 390, 576, 768, 992, 1024, 1366, 1400, 1920, 2560, and 3840px.
**Vault + Recipes + Wizard** use the same switch points (shared `hub.css` + `Library | Recipes | Vault | Wizard` nav). Library is `body.hub-shell` (fixed panes); subpages are `body.hub-page` (document scroll). After ~280px of page scroll a discreet back-to-top chevron appears (bottom-right; `hub-chrome.js`). Tables get a horizontal scroll wrapper below md.

Each `.html` file is its **own template** in the library (one card = one file).

### Filters (Jobright-style library)

Local-first library + filters (Jobright-style UX inspiration — not cloud match scores):

- **Document type and folder:** open **Filters** on desktop or the menu drawer at compact widths. Document type chips show counts for the selected profile. The folder picker retains starred folders across refresh and reload. Open it and click a row's star to pin or unpin that folder.
- **Search and export:** use the leading Search control or Ctrl/Cmd+K in the Library. Search starts with a single field
  and a close button. Results appear as you type. Refresh and Export are pinned on the right on desktop. The compact drawer includes Refresh, and Export options remain available beside Export.
- **Palettes and dropdowns:** use a star beside a preview palette to keep that variant at the top.
  Favorites are saved per browser and shared between the desktop Export menu and compact drawer.
  Use the X to hide a variant, and **Restore hidden palettes** to bring back hidden choices.
  Profiles, format, preview palettes, Wizard style fields and PDF reading mode share the themed
  picker. The folder picker shows starred folders above the other folders.
- **Profiles** (was “Who”): `all profiles` plus **`examples` first** (Jane Example, from tracked `profiles/examples.json`) then every workspace id from `users/` + `profiles/`. Path ownership (`resumes/<id>/` · legacy `storage/<id>/` URLs resolve to the same files) or a hyphen-bounded token (`jenni-…`, `meet-jenni-bot`) tags the card. Preference: `pdf-designer.hub.profileFilter`. First visit with no stored preference selects `examples`. **PDF Designer** app icon/title returns to the home landing (kind cards) and clears `?doc=`.
  - Choosing a profile **scopes** the folder picker and kind-chip counts to that profile. Kind chips click the first matching card. A leftover folder filter is **not** restored across reload (that hid the library behind one template dir).
  - Copy `profiles/you-resume.example.json` → `profiles/you-resume.json` for yourself; keep `profiles/examples.json` so the public cards stay in the dropdown.
  - **Trap:** collage projects **without** a profile token (`profile: null`) still disappear when Profiles ≠ `all profiles`. Search the folder name, or pick All.
- **Search:** name or path substring
- **Library focus and pins:** **All** and **None** select or clear the current filtered set. Use
  **Focus N** to compare checked cards and **Edit all** to return to the full filtered set. Focus
  survives a reload in the same tab. Star individual documents to keep them in the **Pinned**
  group above other matching results across browser sessions. Refresh removes vanished paths
  from results and saved pins, rescans palettes, and returns to the start page if the selected
  document disappears.
- **Selected-document chips:** the stage bar's kind, profile, and root-folder pills are buttons. Click
  one to scope the left library to that dimension while leaving the selected preview open. For example,
  `Galleries` + `martian` + `collages` gives progressively broader/narrower comparison views without
  making the path text itself behave like a fragile filesystem link.

Sidebar is a **left column**; the stage / iframe viewer fills the rest of the viewport. Groups stay
collapsible by folder. Stage bar shows filterable kind · profile · root folder, then the exact path.
Use **Expand preview** beside the path to hide the Library while keeping the current document open.
The top navigation stays visible from 576px up. On narrower screens the preview uses that space
as well. **Restore Library** returns the usual layout.

### Features

- **Live thumbnails** for every renderable source `.html`; generated `output/` stays outside the library.
- **Export browser:** finished files are discovered beside their document family — any PDF under
  `resumes/`, images under `resumes/` (except `resources/`), files at a collage project root, plus
  everything under `_exports/**/*.{pdf,png,jpg,jpeg,webp}` — and appear as lightweight, read-only
  artifact cards. The folder filter offers a virtual **Exports (all finished files)** entry across
  every family, plus `_exports` itself labeled **_exports (fallback)**, or a nested application
  folder for one pack. The artifact opens in the main viewer only when selected and cannot
  be re-exported. `_archive` remains excluded. PDFs open in the Hub's dark, page-bounded preview with
  the same cyan scrollbar as the library; **Open original** is still available for the browser's native
  PDF toolbar. The preview rasterizes the actual PDF pages on demand rather than re-rendering source HTML.
  The reader offers **Continuous**, **Single page**, and **Two pages** modes, optional cover-alone
  pairing, page-number navigation, zoom and Fit controls. Control groups wrap at the available
  reader width. Icon buttons are compact with 44px targets on touch devices, and Fit uses an
  accent tint when selected. Open original uses a labeled icon at narrow reader widths.
  Paired pages stack below 576px of
  reader width, including in the Library iframe. Fit recalculates on resize. Manual zoom stays
  in place until Fit is selected. Ctrl/Cmd+wheel zooms over the page canvas. It displays the PDF's real raster pages;
  two-up is a reading layout, not editable spreads or PDF source editing. Reading mode and cover
  preference persist for that document in the browser tab.
- **Palette swapper** → injects CSS vars into the previewed document (and into export)
- **Export selected** → PDF light/dark or PNG pages
- **Vault overview** → [http://127.0.0.1:8787/vault](http://127.0.0.1:8787/vault) · `GET /api/vault-overview?profile=examples`
  — default card is public Jane Example (`users/examples.json`). Personal vaults (jenni / shade / studio) appear only when that profile is selected in the header. Pack **Open in library** links use `/?doc=<html-path>`.
- **Recipe gallery** → [http://127.0.0.1:8787/recipes](http://127.0.0.1:8787/recipes) · `GET /api/recipe-gallery`
  — browse tracked `layouts/{cover-letter,letter,resume,work-examples,collage}/` + `themes/presets/` (structure +
  public audition palettes). Copy collage CLI (`--recipe <id>`), open raw JSON, or
  **Try in Hub** via `/?palette=<id>&mode=dark|light` (selects the palette swapper).
  Discovery chrome only — still one renderer.
- **Start wizard** → [Open Wizard](http://127.0.0.1:8787/wizard). Import a text-based PDF, DOCX, TXT, Markdown, or HTML résumé, paste text, or start from scratch. Review and edit the claims, pick a public palette and section order, and save a private vault, profile, and editable two-page HTML draft. Imported records keep their `inferred` provenance. Open the draft in the Library for light and dark PDF export with the existing renderer. Scanned PDFs need pasted text or a text-based copy.
- **Optional Voice Seed preview** → the Wizard route includes a read-only, redacted local card preview. It defaults to Jane Example; an explicitly named local profile receives a generic skeletal card, never free-form local text. No card is saved, copied, exported, or synced.
- **Business-deck starters**: `python -m pdf_tool.deck --list-starters` lists six editable HTML flows
  (pitch, proposal, kickoff, status, case study, training); `--starter <name> --output <file.html>`
  creates one without overwriting an existing file. `python -m pdf_tool.check_deck <file.html>` checks
  palette, print fit, 16:9 PDF geometry, and slide-title text/order in both themes when run. This is
  an HTML-to-PDF workflow, not PPTX authoring. Deck geometry is separate from the Letter career-document
  contract and its `check_generation` gate.
- One lightweight PDF-view dependency: the server remains stdlib-based, packaged
  `pypdfium2` renders real PDF pages into the themed comparison surface, and
  Playwright remains the HTML export/render dependency. The Hub binds to
  `127.0.0.1` only.
- The PDF document surface is a first-class `/pdf-viewer` route; `/_hub/` remains
  static-asset-only. Acceptance requires the viewer toolbar and rendered page
  images inside the iframe—a dark empty shell is not a passing preview.

Typical flows:

- **"Hide old cover letters"** — click **Resumes** (or filter folder to one application track).
- **"Only collages"** — click **Collages**.
- **"Which resume style?"** — filter Examples / vault renders, audition palettes, export.
- **"Which collage?"** — Collages filter, or open `_candidates/index.html` (gallery kind).

## Lineage (D:\Resume → pdf-designer)

| Keep / adapt in pdf-designer | Leave private on D:\Resume |
|---|---|
| Engine, Design Hub, protocol docs, examples | Disney finals, personal vaults, Jobright screenshots |
| Jobright *library + filter* UX ideas | Jobright match scores / autofill / extension |
| Brand maps under `brands/` | Historical prompt logs |

## Roadmap

### Phase 2 — variant generation (`--variants`) — shipped

`python -m pdf_tool.variants <doc>.html` renders light PDFs per public palette into
`_variants/`, and the Hub can show the resulting alternatives without hand-copying files.
Resume color-combo shopping is: generate variants → open Hub → pick → export.

### Phase 3 — paid shell (Electron shell-over-Hub) — pre-release builder

**Product decision (2026-08-21):** the paid app is a thin Windows Electron/NSIS
installer around **this** Design Hub—not a second renderer. See
[`WINDOWS-ELECTRON.md`](WINDOWS-ELECTRON.md). pywebview stays **parked**.

| | Electron shell-over-Hub (chosen) | pywebview (parked) | Tauri (not selected) |
|---|---|---|---|
| Fits this stack | ✅ Hub already ships; bundled no-Python runtime | ✅ OS webview | unassessed |
| First milestone | x64 NSIS artifact + sandboxed local window | native window polish | not planned |
| Engine | same `pdf_tool.preview` HTTP | same | same |

Recipe gallery chrome: **shipped** at `/recipes` (see Features above). Packaging
precursor for installers: [`PACKAGING.md`](PACKAGING.md).

### Phase 4 — canvas editor (drag & drop)

The interactive collage/composition surface, still engine-backed:

- **Canvas with size presets** — full table in
  [`COLLAGE-DESIGN.md`](COLLAGE-DESIGN.md#default-canvas-sizes) (`letter-portrait`,
  `hd-landscape`, `hd-portrait`, `standard-landscape`, `standard-portrait`, `ig-portrait`,
  `square`, …) — pick a size, get a live canvas at that geometry.
- **Add images** by dragging files onto the canvas *or* pointing at a
  directory (the current `collage.py` input), thumbnails appear in a tray.
- **Arrange**: apply any layout family as the starting point, then drag to
  reorder, pick the hero, drop a text block in.
- **Persistence**: the editor reads/writes `collage-source.json` — the same
  file the CLI uses. Close the app, re-run the CLI, nothing is lost; the
  GUI is an editor for the data file, not a separate world.
- **Export panel**: format (PDF/PNG), light/dark, output folder — same
  `/api/export` endpoint.

### Phase 5 — collage books / multi-page projects

A project file listing multiple collage pages (each its own
`collage-source.json`) → render each page → `merge_pdfs.py` into one PDF
book. Same pattern as cover-letter + resume bundles.

### Workspace filters (live private tree)

Selecting a **header profile** must list that profile's documents. Restore the
profile chip **before** rebuilding folder options; scope folder + kind counts
to the selected profile or the library goes empty. README-only root-noun
scaffolds must not win over live root-noun payloads — `pdf_tool.paths._has_payload`
is the rule. Application identity is the path relative to `_job-apps/` (the runtime-only
`applications/` name is accepted as a compatibility alias), not the leaf folder name. Hub scan excludes `_archive/`
and `*.template.html`; stale `/storage/<user>/…` links resolve via `resolve_preview_file`.

`lesson-scaffold-readme-must-not-win-path-resolution.md` ·
`lesson-hub-archive-not-found.md`.

## See also

- [`COLLAGE-DESIGN.md`](COLLAGE-DESIGN.md) — layout families + canvas presets
- [`THEME-DESIGN.md`](THEME-DESIGN.md) — token contract the palette swapper relies on
- [`EXPORTS.md`](EXPORTS.md) — export command reference
- [`WORKSPACE-LAYOUT.md`](WORKSPACE-LAYOUT.md) — root nouns (`storage/` retired; URL resolver only)


### Mode navigation (2026-10-30)

The toolbar shows the D mark, with PDF Designer as its accessible name. Library, Recipes, Vault, and Wizard icons are present in the initial HTML. Mode links prefetch their destination on hover or keyboard focus. Same-origin cross-document view transitions keep the identity strip continuous in supporting browsers. Normal navigation and back/forward remain available, and reduced motion disables the transition. [Chrome implementation guidance](https://developer.chrome.com/docs/web-platform/view-transitions/cross-document)

Project facts live in `.config/mcp-pdf-designer.json` (portable seed beside it). The named breakpoint set is `bootstrap_5_3_8_extended_390_4k`, with `lg`/992 navigation and `xs-max`/575.98 stacking. `.vscode/mcp.json` configures VS Code servers only; it is not a second breakpoint registry. Cursor reads `.cursor/mcp.json`, Claude reads `.mcp.json`, and Codex uses its own TOML registration. Keep machine launch paths private; a public clone needs none of them. [VS Code configuration](https://code.visualstudio.com/docs/agents/reference/mcp-configuration), [Cursor configuration](https://prod.cursor.com/docs/mcp).
## Local document security

The Hub serves on `127.0.0.1`. Open the address printed at startup. It checks the
exact loopback Host and browser origin and accepts writes as JSON. Native local
clients can send JSON without an Origin header. Raw workspace URLs serve document
formats and their assets. Vault and profile data are available through the Hub's
own interfaces.

Previewed HTML and SVG are sandboxed, including when opened directly. Inline
styles, workspace CSS, images, and fonts remain available for preview and palette
switching. Document scripts, embedded frames, forms and remote subresources are
blocked. The one exception: a gallery `index.html` under `_candidates/` may frame files in its own folder. Use local assets or inline data images in documents. Hub PDF and PNG
exports use an isolated Chromium page that can request only permitted local
assets. The standalone CLI continues to render files with the caller's local
browser privileges. The Hub trusts native processes running as the same user.

### Workspace startup

In VS Code, copy `.vscode/tasks.json.example` to `.vscode/tasks.json` to opt in to the folder-open task. It starts or reuses the loopback Design Hub. Run **Design Hub: open in browser** to open the default browser on demand.
A maintainer workspace can run its local MCP preflight separately on demand.
For Form Helper, select the private extension folder itself in Edge's **Load unpacked**
folder chooser. The picker shows folders. Check for `manifest.json` in a regular File Explorer
window before choosing it. Form Helper stays outside the public application and its packages.
