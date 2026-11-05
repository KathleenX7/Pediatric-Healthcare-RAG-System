# Chunking quick start

Turn crawler JSONL into smaller, source-linked passages for RAG. The default method uses document sections first, then splits oversized text into smaller pieces while preserving tables and lists.

Use **`structure_400.json`** for normal runs: a 400-token target and a 500-token maximum, including headings and context. Supplied image text is included as-is.

The target is a preference; the maximum is the hard limit. Up to 40 tokens of prose overlap count **inside** that limit. Oversized source units still need splitting. Image-text token fallback is informational; ordinary prose fallback still requires review.

Run all commands from the **repository root**: the folder containing `WebCrawler/` and `Chunking/`.

## 1. Set up once

Use Python 3.12 and activate your project environment:

```bash
source .venv/bin/activate
python -m pip install -r Chunking/requirements.lock.txt
python -m pip install --no-deps --no-build-isolation -e ./Chunking
python -m pediatric_chunking prepare
```

For a fresh checkout, create the environment with `python3 -m venv .venv` first. After activating it, also install `requirements.txt` to run the crawler integration tests.

`prepare` downloads the tokenizer once. After that, chunking and tests work offline. No GPU, API key, or embedding model weights are needed.

## 2. Run chunking

```bash
python -m pediatric_chunking build \
  --input WebCrawler/example_output/hc_5.jsonl \
  --registry WebCrawler/source_registry.csv \
  --config Chunking/configs/structure_400.json \
  --output data/chunking/hc-run-01 \
  --offline --strict
```

Change these arguments for your run:

| Argument | What to provide |
| --- | --- |
| `--input` | Your normalized crawler `.jsonl` file. Repeat this argument for multiple input files. |
| `--config` | The chunking settings; normally `structure_400.json`. |
| `--output` | A **new** folder for this run. Use `hc-run-02` next time. |

Keep `--registry` pointed at the source registry. `--strict` makes blocking data or quality problems return a failure.

Health Canada is enabled by default. To process CPS, add `"CPS_DOCUMENTS"` to the config's `source_allowlist`; CPS-specific regression testing and chunk review are still needed. Use JSONL exports, rather than the human-readable `.pretty.json` files.

## 3. Check the result

```bash
python -m pediatric_chunking validate \
  --run data/chunking/hc-run-01 --offline --strict
```

Look for **`Validation: PASS`**, **zero audit errors**, and **100% source coverage**. Coverage tells you the selected source text was retained; review the preview to check whether each chunk has enough context.

The build already creates `preview.html`. Open it in your browser!

To print the summary and regenerate the preview later:

```bash
python -m pediatric_chunking inspect \
  --run data/chunking/hc-run-01 --preview
```

## 4. Run the tests

```bash
# All crawler and chunking tests:
python -m pytest -q

# Chunking tests only:
python -m pytest Chunking/tests -q
```

## What gets saved?

Everything goes into the folder you passed to `--output`.

| File | Purpose |
| --- | --- |
| `preview.html` | Read source sections beside their chunks. Start here. |
| `chunks.jsonl` | The chunks, embedding text, token counts, and source metadata. |
| `documents.jsonl` | Original normalized documents used for this run. |
| `audit.json` | Coverage, chunk counts, token statistics, and audit errors. |
| `issues.jsonl` | Individual notices and blocking problems. |
| `manifest.json` | Run status, configuration, versions, hashes, and chunk IDs. |

For indexing, use a `ready` run and chunks with `index_eligible=true`. Archived chunks are retained for inspection but excluded from the default index.

## Which config should I use?

| Config | Purpose |
| --- | --- |
| **`structure_400.json`** | Default structure-aware method. |
| `structure_300.json` | Same method with a smaller target; for experiments. |
| `structure_500.json` | Same method with a larger target; for experiments. |
| `fixed_400.json` | Fixed-window prose baseline; for comparison. |

All currently use a 500-token hard ceiling. Only the config selected with `--config` runs.

## Common messages

- **Output already exists:** choose a fresh `--output` folder. Existing runs are protected from overwriting.
- **No PyTorch/TensorFlow/Flax:** harmless for chunking; only the tokenizer is needed.
- **Tokenizer not prepared:** run `python -m pediatric_chunking prepare` after setup.
