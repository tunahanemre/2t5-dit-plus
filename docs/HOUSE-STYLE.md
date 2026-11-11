# House document style of the DIT+ documents (dit/reportdoc.py)

Every document DIT+ makes (card, clips, thumbnails, volume, day, project, clip, contact print, shooting day) is a document model (a dict of sections) drawn by ONE generator, `dit/reportdoc.py`, as one self-contained HTML file and as a PDF. `reports.render_html/render_pdf` and `reports2.render_html/render_pdf` are thin wrappers.

Style source: `agent-hub/reference/visual-style.md` (the 2T5 house document style): cream page, white card surfaces, Montserrat + JetBrains Mono (system fallback; the PDF uses Helvetica), wide-tracked uppercase labels, the brand red only for warnings, base64 images, print rules. Dark mode follows `prefers-color-scheme` with the white logo. Branding is the logo and the website only: logo + "DIT+ report" in the header, `2t5.co` once in the footer (`dit/brand.py`).

## Document model additions
`kind` (eyebrow, "Card report"), `name` (the big title), `meta` (title block pairs), `appendix` (sections after a divider: "Full paths and names", "All files and checksums", "How the camera was identified"). Sections: `paras`, `links`, `kv`, `table` (+ `fmt` per column: `path`, `mhl`, `hash`, `mono`, `state`, `wrap`; `hide` = columns left out of HTML/PDF but kept in JSON/CSV), `clips` (+ `group`: video, sound, still), `thumbs`, `tree`, `gallery`, `stats`, `clipblocks`.

## Rules the generator enforces
- One grid: every block spans the same left and right edge.
- No word is broken inside a cell: HTML cells do not wrap (`white-space:nowrap`, `hyphens:none`, never `overflow-wrap:anywhere`), long text cells (`wrap`) wrap at spaces only; PDF columns are fitted to their longest word (`fit_widths`; `reportdoc.AUDIT` collects violations in tests).
- Paths and MHL names are shown short with a Copy button (full path = tooltip = what copying a selection gives = the appendix); a checksum shows 8 characters with Copy; the PDF has the short form and the appendix.
- Empty rows are not printed; a fact is shown once (decode, gaps, cleared, volume, UUID, capacity); times are local ("11 Nov 2026, 12:26"), the zone is said once in the title block.
- Clips: one row per take; chapter files, proxies and thumbnails never in the row (a note says "with low-res proxies and thumbnails"); stills and sound files in their own tables; non-media files only in the appendix list; columns that are the same on every clip are said once under the table; a narrow window moves Codec/Resolution/Camera, then Timecode/fps, to the second line.
- A heading stays with its content (PDF: small sections are kept whole, large ones start where there is room); a row never splits.

## Copy buttons and the CSP
The HTML carries ONE inline script (the Copy buttons). `GET /api/report/<id>` sends a CSP that allows exactly that script by its sha256 (`reportdoc.SCRIPT_HASH`) and the Google font sheet; offline files work the same without the font.

## Tests
`tests/test_report_house_style.py` (model + HTML + PDF), `tests/ui_report_nobreak.py` (browser: no word broken at 5 widths, light and dark, the Copy button, a mutation that must fail), `tests/ui_tables_nobreak.py` (every app tab).
