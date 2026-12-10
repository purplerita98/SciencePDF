# SciencePDF

Layered Python pipeline for extracting, visually reviewing, indexing, and evaluating scientific PDFs with strict provenance tracking.

## Architecture

The package uses a `src/` layout under `src/sciencepdf/`:

| Module | Responsibility |
|---|---|
| `sciencepdf.extraction.core` | Native PDF text/table extraction, Poppler page rendering, OCR/Pepper client, and raster layout detection |
| `sciencepdf.review.core` | Loopback-only web review server, semantic reconstruction, preflight checks, and math region inspection |
| `sciencepdf.pipeline.v4` | Multi-stage v4 pipeline, Q2E/Q2F/Q2G review interfaces, and versioned knowledge store |
| `sciencepdf.knowledge.core` | Derived SQLite/FTS5 knowledge index, spatial/math binding, and local agent tools |
| `sciencepdf.logic.core` | Read-only logic pilot and structured knowledge queries |

## Installation

Requires Python 3.11+ (tested with Python 3.13) and [Poppler](https://poppler.freedesktop.org/) (`pdftoppm`) for page rendering. Scanned pages without a text layer additionally need [Tesseract](https://github.com/tesseract-ocr/tesseract) (`tesseract`) plus the matching language packs — `--mode ocr --lang deu` fails without them. The runtime dependencies (`pdfplumber`, `pdfminer.six`, `Pillow`, `numpy`, `scipy`, `psutil`) are declared in `pyproject.toml`; the `test` extra adds pytest.

Poppler is resolved in one place (`sciencepdf.paths`) and used by extraction, knowledge and the v4 pipeline alike: `--poppler` → `SCIENCEPDF_PDFTOPPM` (file) → `SCIENCEPDF_POPPLER_BIN` (directory) → `PATH` → a `poppler-*` installation next to the checkout. A path you set explicitly but that does not exist is reported as an error instead of silently falling back. Tests that need `pdftoppm` or `tesseract` skip when the binary is missing, so a fresh clone stays green without them.

```powershell
git clone https://github.com/purplerita98/SciencePDF.git
cd SciencePDF
py -3.13 -m pip install -e ".[test]"
```

## Configuration

External tools, book directories, and local model endpoints are configured via environment variables (no hardcoded machine paths required):

| Variable | Purpose | Default |
|---|---|---|
| `SCIENCEPDF_PDFTOPPM` | Path to `pdftoppm` executable (wins over `PATH` and auto-detection) | Auto-detected |
| `SCIENCEPDF_POPPLER_BIN` | Directory containing Poppler binaries | Auto-detected |
| `SCIENCEPDF_WEBUI` | Directory holding the web UI resources (`assets/`, `bindings/`); needed when the package is installed outside a checkout | Installed `data-files`, else the checkout |
| `SCIENCEPDF_BOOKS_DIR` | Directory containing source PDFs | `./books` |
| `SCIENCEPDF_PEPPER_URL` | Base URL for local OCR model server | `http://127.0.0.1:8085` |
| `SCIENCEPDF_PEPPER_PORT` | Port for local OCR model server | `8085` |
| `SCIENCEPDF_TUTOR_URL` | Base URL for local tutor model server | `http://127.0.0.1:8086` |
| `SCIENCEPDF_SYMPY_PYTHON` | Interpreter for the bounded SymPy helper behind `science_polynomial` | `py -3.13` on Windows when the launcher exists, otherwise the running interpreter |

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

Tests that need local work directories (`ui-work/`, `v4-work/`, `knowledge-work/`, `benchmark_v32`, `pepper_pilot`) are skipped when those directories are absent, so a fresh clone is green (`tests/conftest.py`). `unittest discover` is not supported; use pytest.

### Local agent pilot (optional)

`tools/run-agent52.ps1` starts the isolated V5.2 pilot against a local OpenAI-compatible endpoint (ports 8081–8084, 8086). It resolves the installed Hermes interpreter from `%LOCALAPPDATA%\hermes\installs\*\facts.json`, sets `HERMES_DISABLE_LAZY_INSTALLS=1` and `PYTHONPATH=<repo>\src`, and requires a local Hermes installation (the worker imports `run_agent` from it). Plain `python` from a user shell usually points at a base interpreter without that stack — the worker then fails within ~0.3 s with `status: worker_error`, and the traceback is in `<run>/worker.log`.

```powershell
.\tools\run-agent52.ps1 -FrozenSha256 <64-hex-dataset-digest> -Case S01 -Arm C -Port 8081 -Notebook
```

## Provenance and Trust Levels

- **Immutable source bundles:** Extraction outputs are hash-bound (`SHA-256`) to the source PDF, physical page number, and rendered crop image.
- **Separated review state:** Human review decisions (`approved`, `corrected`, `rejected`) are stored separately from raw extraction outputs and never overwrite original drafts.
- **No automatic verification claims:** Automatic extraction and model drafts remain unverified until explicitly confirmed in review.
- **Attested region approvals:** A regional approval (`map_approve`) requires a server-verified preview claim. The two-step path proposal → confirmation cannot approve a region on its own; it is rejected with `422`.
- **Signed execution receipts:** `test_checked` requires an HMAC-signed receipt produced by `SharedNotebook.run_check()`. Self-reported check results are rejected, and the signature is never persisted, so notebook files stay byte-reproducible.
- **One-time validation tokens:** `commit()` only accepts evidence that `validate_with_token()` bound to it; a token is consumed on first use.
