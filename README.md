# SciencePDF

Layered Python pipeline for extracting, visually reviewing, indexing, and evaluating scientific PDFs with strict provenance tracking.

## Architecture

The package uses a `src/` layout under `src/sciencepdf/`:

| Module | Responsibility |
|---|---|
| `sciencepdf.extraction.core` | Native PDF text/table extraction, Poppler page rendering, OCR/Pepper client, and raster layout detection |
| `sciencepdf.review.core` | Loopback-only web review server, semantic reconstruction, preflight checks, and math region inspection |
| `sciencepdf.pipeline.v4` | Multi-stage v4 pipeline, Q2E/Q2F/Q2H review interfaces, and versioned knowledge store |
| `sciencepdf.knowledge.core` | Derived SQLite/FTS5 knowledge index, spatial/math binding, and local agent tools |
| `sciencepdf.logic.core` | Read-only logic pilot and structured knowledge queries |

## Installation

Requires Python 3.11+ (tested with Python 3.13) and [Poppler](https://poppler.freedesktop.org/) (`pdftoppm`) for page rendering.

```powershell
git clone https://github.com/purplerita98/SciencePDF.git
cd SciencePDF
py -3.13 -m pip install -e .
```

## Configuration

External tools, book directories, and local model endpoints are configured via environment variables (no hardcoded machine paths required):

| Variable | Purpose | Default |
|---|---|---|
| `SCIENCEPDF_PDFTOPPM` | Path to `pdftoppm` executable | Auto-detected via `PATH` |
| `SCIENCEPDF_POPPLER_BIN` | Directory containing Poppler binaries | Auto-detected via `PATH` |
| `SCIENCEPDF_BOOKS_DIR` | Directory containing source PDFs | `./books` |
| `SCIENCEPDF_PEPPER_URL` | Base URL for local OCR model server | `http://127.0.0.1:8085` |
| `SCIENCEPDF_PEPPER_PORT` | Port for local OCR model server | `8085` |
| `SCIENCEPDF_TUTOR_URL` | Base URL for local tutor model server | `http://127.0.0.1:8086` |

## Usage

### Extract individual PDF pages

Extracts unverified page bundles (`page.json`, `page.png`, `page.md`, `formulas.tex`, `chunks.jsonl`, `manifest.json`) under a project-local output directory. Physical page numbers are 1-based.

```powershell
py -3.13 -X utf8 -B -m sciencepdf.extraction.core path/to/document.pdf 1 --out .\artifacts\my-run
```

### Start the local Review UI (Windows PowerShell)

The review interfaces bind strictly to loopback (`127.0.0.1`), require an explicit run copy under `ui-work/`, and never start an external OCR model server automatically.

```powershell
# Book library and integrated page review (default: http://127.0.0.1:18768/)
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1

# Standalone group review for an explicit run copy (default: http://127.0.0.1:18765/)
.\Start-SciencePDF-GroupReview.ps1 -Run .\ui-work\my-run-copy
```

### Run tests

```powershell
py -3.13 -m pytest -q
```

## Provenance and Trust Levels

- **Immutable source bundles:** Extraction outputs are hash-bound (`SHA-256`) to the source PDF, physical page number, and rendered crop image.
- **Separated review state:** Human review decisions (`approved`, `corrected`, `rejected`) are stored separately from raw extraction outputs and never overwrite original drafts.
- **No automatic verification claims:** Automatic extraction and model drafts remain unverified until explicitly confirmed in review.