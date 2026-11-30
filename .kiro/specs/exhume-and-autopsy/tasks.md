# Tasks: Necromancer, Project Setup, Exhume and Autopsy

Each task lists the requirements it satisfies. Write tests alongside each task, then run `ruff check .` and `pytest` before marking it done.

- [x] 1. Project scaffolding
  - [x] 1.1 Create `pyproject.toml`: Python >=3.11; dependencies `typer`, `pydantic>=2`, `chromadb`, `httpx`, `packaging`; `dev` extra with `pytest` and `ruff`; script `necromancer = "necromancer.cli.main:app"`; ruff config (`E,F,I,UP,B`, line length 100, `extend-exclude = ["tests/fixtures"]`); pytest `testpaths = ["tests"]`. _Req 1.1, 1.5_
  - [x] 1.2 Create the package folders with `__init__.py` files: `necromancer/core/{sources,index,autopsy,llm}`, `necromancer/cli`, `tests/`. _Req 1.2_
  - [x] 1.3 Add `.gitignore` (Python artifacts, `.venv`, caches, `.ruff_cache`, `workspaces/`). _Req 1.4_
  - [x] 1.4 Add a `README.md` stub: description, install, Ollama setup (`ollama pull llama3.2`, `ollama pull nomic-embed-text`), usage for both commands, env vars. _Req 1.3_
  - [x] 1.5 Add a minimal Typer app with placeholder `exhume` and `autopsy` commands. Verify `pip install -e ".[dev]"` and `necromancer --help` work. _Req 1.6, 8.1_

- [x] 2. Core foundations
  - [x] 2.1 `core/errors.py`: `NecromancerError` and its subclasses as listed in the design. _Req 8.5_
  - [x] 2.2 `core/config.py`: `Settings` with `from_env()` and its defaults. Test the env overrides. _Req 6.3_
  - [x] 2.3 `core/workspace.py`: the `Workspace` path helpers and `WorkspaceMeta` load/save as JSON. Test the round trip. _Req 3.7_
  - [x] 2.4 `tests/test_architecture.py`: AST-scan `necromancer/core` for `typer` or `necromancer.cli` imports. _Req 2.1–2.4, 9.5_

- [x] 3. Fixture repo
  - [x] 3.1 Create `tests/fixtures/dead_repo/` with `README.md`, `requirements.txt`, a Python 2 `setup.py`, `package.json`, `graveyard/report.py`, and `graveyard/util.py`. Together they must cover every rule in the legacy table, plus negative cases (patterns inside strings, comments, and docstrings). _Req 9.1_
  - [x] 3.2 `tests/conftest.py` and `tests/helpers.py`: a `fixture_zip()` builder, a `fake_registry` stub with canned PyPI/npm JSON, an `offline_registry`, and `expected_findings()` that reads `# expect:` markers from the fixture. (The `fake_provider` fixture moved to 4.2, because it needs `FakeProvider`.) _Req 9.4_

- [x] F. Follow-ups to completed tasks for the Groq provider change (do these before task 4)
  - [x] F.1 Follow-up to 1.1 and 1.3: add `sentence-transformers` and `python-dotenv` to the runtime dependencies in `pyproject.toml`. Add `.env` to `.gitignore`. Create a committed `.env.example` with placeholders only (`GROQ_API_KEY=your-groq-api-key-here`, `NECROMANCER_GROQ_MODEL=your-groq-model-id`, and the other settings from the design). Reinstall and confirm `necromancer --help` still works. _Req 1.1, 1.4, 1.7_
  - [x] F.2 Follow-up to 1.4: update the `README.md` stub. Cover provider setup (copy `.env.example` to `.env`, set `GROQ_API_KEY` and `NECROMANCER_GROQ_MODEL`; or Ollama with `NECROMANCER_PROVIDER=ollama`), the local sentence-transformers embeddings and their one-time model download, and the privacy note: Groq receives repository code, Ollama keeps it local. Remove the `nomic-embed-text` pull step. _Req 1.3_
  - [x] F.3 Follow-up to 2.1: add `EmbeddingUnavailableError` to `core/errors.py` and the error tests. _Req 5.7_
  - [x] F.4 Follow-up to 2.2: extend `Settings`:
    - Add `provider` (`Literal["groq", "ollama"]`, default `groq`), `groq_model` (no default), `groq_api_key` (`SecretStr`, read from `GROQ_API_KEY`), `llm_max_retries` (5), `llm_max_input_tokens` (4000), and `llm_max_batches` (3).
    - Rename `llm_model` to `ollama_model`. Change the `embed_model` default to `sentence-transformers/all-MiniLM-L6-v2`.
    - Add `load_settings()`, which loads `.env` without overriding real environment variables.
    - Tests: provider validation, `.env` precedence (using `tmp_path`), and that `repr(settings)` hides the key. _Req 6.3, 6.6_
  - [x] F.5 Follow-up to 3.2: add an autouse `no_network` fixture to `conftest.py` that makes `socket.socket.connect` raise. Add a test proving that a real connection attempt fails while `httpx.MockTransport` still works. _Req 9.4, 9.7_

- [x] 4. LLM providers and embeddings
  - [x] 4.1 `llm/base.py`: the `LLMProvider` ABC with `generate` only. `llm/embeddings.py`: the `Embedder` ABC with `embed` and `model_name`. _Req 6.1, 6.7_
  - [x] 4.2 `llm/fake.py`: `FakeProvider` (fixed or echo reply, records prompts, `fail` option) and `FakeEmbedder` (deterministic hashed vectors, `fail` option raising `EmbeddingUnavailableError`). Add the `fake_provider`, `failing_provider`, `fake_embedder`, and `failing_embedder` fixtures to `conftest.py`. Test determinism and that similar text ranks closer. _Req 6.5_
  - [x] 4.3 `llm/retry.py`: `RetryPolicy` with exponential backoff, jitter, the `max_delay` cap, `Retry-After` support, the retryable status and exception sets, and an injectable `sleep` and `rng`. Test the delays, the cap, `Retry-After`, no retry on 400/401/404 or `ConnectError`, and running out of attempts. _Req 6.8_
  - [x] 4.4 `llm/groq.py`: `GroqProvider` calling the OpenAI-compatible chat completions endpoint with `httpx`. It takes the model from settings and sends the key only in the `Authorization` header. Map a missing key or model, 401/403, and an unknown model to `LLMUnavailableError` with fixes, and send retryable errors through `RetryPolicy`. Test the request shape and every error path with `httpx.MockTransport`, and check that the key never appears in error messages. _Req 6.2, 6.3, 6.4, 6.6, 6.8_
  - [x] 4.5 `llm/ollama.py`: `OllamaProvider` with `generate` only (`/api/generate`), the timeout, and `RetryPolicy` for timeouts and 5xx. A refused connection is not retried. Map connection errors and missing models to `LLMUnavailableError` with fix hints. Test with `httpx.MockTransport`. _Req 6.2, 6.4, 6.8_
  - [x] 4.6 `llm/embeddings.py`: `SentenceTransformerEmbedder` with lazy loading on CPU, batched `encode` with normalized output, an injectable `loader`, and load failures mapped to `EmbeddingUnavailableError`. Test with a fake loader only. _Req 5.4, 5.7, 6.7_
  - [x] 4.7 `llm/__init__.py`: `get_provider(settings)`, which picks Groq or Ollama from `settings.provider`, and `get_embedder(settings)`. Test both choices and that no network call is made at construction. _Req 6.2, 6.3_

- [x] 5. Sources and exhume
  - [x] 5.1 `sources/base.py`: the `Source` ABC and `FetchResult`. _Req 4.1_
  - [x] 5.2 `sources/archive.py`: `safe_extract` with top-folder stripping, traversal and absolute-path rejection, and symlink skipping. Test with crafted zips. _Req 3.8, 3.9_
  - [x] 5.3 `sources/github.py`: `parse_github_url` and `GitHubSource` with an injectable `download`. Map 404 to `SourceNotFoundError` and transport errors to `NetworkError`. Test the URL forms and fetch with `fixture_zip()`. _Req 3.1, 3.2, 3.4, 3.5, 4.2, 4.4_
  - [x] 5.4 `sources/__init__.py`: `register_source` and `resolve_source`. Test resolution and the unknown-reference error. _Req 4.3_
  - [x] 5.5 `core/exhume.py`: `exhume()` orchestration (default path, `--force`, cleanup on failure, metadata, optional indexing, keeping files when indexing fails, `on_progress`). Leave the index call pluggable until task 6 is done. _Req 3.3, 3.5, 3.6, 3.7, 3.10, 5.7_

- [x] 6. Indexing
  - [x] 6.1 `index/files.py`: `iter_source_files` with the skip folders, size limit, binary detection, and UTF-8 then latin-1 decoding. _Req 5.2_
  - [x] 6.2 `index/chunker.py`: the `Chunk` model and line-window `chunk_file` (defaults 60/10). Test the boundaries, overlap, and empty files. _Req 5.1, 5.3_
  - [x] 6.3 `index/store.py`: `build_index(workspace, embedder)` (recreate the collection, batch embeddings through the `Embedder`, cosine space), `query_index(workspace, embedder, ...)`, `is_indexed`. Use `FakeEmbedder` in tests. Test the build, the query ranking on the fixture, and that re-indexing gives no duplicates. _Req 5.4, 5.5, 5.6_
  - [x] 6.4 Connect `build_index` into `exhume()` with an injectable `embedder`. Test the full exhume on the fixture with the fake embedder, and the failing-embedder path (files kept, `index_error` set). Confirm exhume needs no Groq key. _Req 3.10, 5.7_

- [x] 7. Autopsy analysis (rule-based)
  - [x] 7.1 `autopsy/models.py`: `Dependency`, `Finding`, `RiskAssessment`, `AutopsyReport`. _Req 7.15_
  - [x] 7.2 `autopsy/deps.py`: parsers for `requirements*.txt`, `pyproject.toml`, `setup.py` (AST with regex fallback), and `package.json`. Test each against the fixture. _Req 7.4_
  - [x] 7.3 `autopsy/registry.py`: PyPI and npm lookups with an injectable `fetch_json`, a per-run cache, and the status rules in the order the design gives. Test every rule and the network-failure path. _Req 7.5, 7.6, 7.7, 7.10_
  - [x] 7.4 `autopsy/legacy.py`: the string- and comment-aware line scanner and the rule table. Test every rule positive on the fixture and the negative cases. _Req 7.8, 7.9, 7.10_
  - [x] 7.5 `autopsy/risk.py`: `score_risk` with caps, thresholds, the Python 2 override, and reasons. Test the boundaries at 2/3, 7/8, and 14/15. _Req 7.11, 7.12_

- [x] 8. Autopsy summary, report, and rendering
  - [x] 8.1 `autopsy/summary.py`:
    - Build the base context (README, manifests, file list) and the top chunks.
    - Estimate tokens and pack the chunks into batches within `max_input_tokens`, capped at `max_batches`.
    - Make one `generate` call, or one notes call per batch followed by a combine call. Calls run one at a time.
    - Use the untrusted-content system prompt.
    - Tests, with `FakeProvider.prompts`: the context contents, every request within budget, the single-call versus batched paths, and the batch cap dropping the lowest-ranked chunks. _Req 6.9, 7.3, 7.16_
  - [x] 8.2 `autopsy/render.py`: `render_markdown` with the header, the four sections, table escaping, "None found.", the summary-unavailable text, and heading escaping in the summary. _Req 7.2, 7.9, 7.11_
  - [x] 8.3 `autopsy/report.py`: `run_autopsy` orchestration with injectable `provider` and `embedder`, the not-indexed error, and writing to the default or `--output` path. The LLM fallback with a warning covers a provider failure, a missing Groq key, and exhausted retries. Write an end-to-end test on the fixture: the expected statuses, findings for each rule, and a rating of at least High. _Req 7.1, 7.13, 7.14, 7.15_

- [x] 9. CLI
  - [x] 9.1 `cli/main.py` `exhume`: the `--dest`, `--force`, and `--no-index` options, progress output, the index-failure warning, and `NecromancerError` mapped to exit 1. _Req 8.2, 8.4, 8.5_
  - [x] 9.2 `cli/main.py` `autopsy`: the `--output` option, progress output, the summary-unavailable warning, the report path printed. _Req 8.3, 8.4, 8.5_
  - [x] 9.3 `tests/test_cli.py`: `CliRunner` tests with `get_provider`, `get_embedder`, and the fetchers monkeypatched to fakes. Settings come from a test environment, not a real `.env`. Cover exhume success and invalid URL, and autopsy success and missing workspace. Check that no traceback appears in the output for expected errors. _Req 9.3_

- [x] 10. Finish
  - [x] 10.1 Complete the README:
    - The demo walkthrough, an example report excerpt, the status and risk rules, and known limits (Python-only legacy rules, line-based detection).
    - **Provider setup:**
      - Groq default: get a key, copy `.env.example` to `.env`, choose a model ID.
      - Ollama offline: `ollama pull`, `NECROMANCER_PROVIDER=ollama`.
      - Local embeddings: the one-time model download and the PyTorch install size.
      - The retry and batching settings.
    - **Privacy note:** hosted providers such as Groq send the README, manifest excerpts, the file list, and the retrieved code chunks to a third party. Ollama keeps everything on the local machine, and embeddings are always local.
    - Never commit `.env`. _Req 1.3, 6.3, 6.6_
  - [x] 10.2 Run `ruff check .` and `pytest`; fix all failures. Confirm that the `no_network` fixture is active and no test reached the network. _Req 9.6, 9.7_
  - [x] 10.3 (Done 2026-11-30 on facebookarchive/python-instagram: Groq, Ollama, and no-key runs.) Manual smoke test: exhume a real abandoned Python 2 repository and run autopsy, first with Groq (the default) and then with `NECROMANCER_PROVIDER=ollama`. Check that the report reads well for the demo, that a missing `GROQ_API_KEY` still produces the rule-based report with a clear warning, and that the key appears nowhere in the output or the workspace.
