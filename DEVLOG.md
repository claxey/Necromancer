# Necromancer Development Log

A running record of what was done on this project, what was decided, and what went wrong.
New entries go at the bottom. Each entry lists what changed, how it was verified, and any open issues.

---

## Entry 1: First requirements draft

**Request:** Build the first spec for Necromancer, a legacy-code resurrection agent for the Kiroween hackathon (Resurrection category). Scope: exhume and autopsy only, with no resurrect loop and no GUI. Write requirements first and wait for approval.

**Done:**
- Created `.kiro/specs/exhume-and-autopsy/requirements.md` with 9 EARS-style requirements: architecture boundary, exhume, Source interface, chunking and indexing, LLM provider, autopsy report, CLI, tests, and non-functional requirements.
- Listed four open questions: Chroma or FAISS, zip archive or `git clone`, which embedding model, and whether to detect deprecated JavaScript too.

---

## Entry 2: Requirements rewritten for the updated brief

**Request:** Same project, but the folder is empty, so the spec must include project setup (pyproject.toml, package layout, README stub, .gitignore). Keep it simple and demo-ready.

**Done:**
- Rewrote `requirements.md`. Added Requirement 1 (project scaffolding) and removed extras that weren't needed for a demo: the partial-success exit code, `--stdout`, the 10,000-file scale target, and the commit SHA lookup.
- Wrote the four open questions down as assumed defaults:
  1. Chroma as the vector store.
  2. The GitHub zip archive instead of `git clone`.
  3. Ollama `nomic-embed-text` for embeddings, because Llama 3.2 is not an embedding model.
  4. Python-only deprecated-usage rules.

---

## Entry 3: Design and tasks

**Request:** "approval"

**Done:**
- Created `.kiro/specs/exhume-and-autopsy/design.md`. It covers:
  - The project layout and the runtime dependencies (typer, pydantic, chromadb, httpx, packaging).
  - The workspace format: `repo/`, `index/`, `necromancer.json`, `AUTOPSY.md`.
  - The `Source` ABC and registry, `GitHubSource`, and safe zip extraction.
  - Line-based chunking (60 lines, 10 overlap) in a Chroma collection with cosine distance.
  - `LLMProvider` with `OllamaProvider` (via the HTTP API) and `FakeProvider`.
  - Dependency parsing for requirements.txt, pyproject.toml, setup.py, and package.json.
  - Registry status rules: dead after 3 years without a release, outdated when behind the latest major version.
  - The Python 2 rule table, which is line-based because Python 2 files often won't parse as Python 3.
  - The risk scoring formula and thresholds (Low 0–2, Medium 3–7, High 8–14, Critical 15+), with Python 2 syntax raising the rating to at least High.
  - Prompt-injection mitigation, the testing strategy, and the fixture repo contents.
- Created `.kiro/specs/exhume-and-autopsy/tasks.md` with 10 task groups, each sub-task linked to requirements.

---

## Entry 4: Task 1, project scaffolding (files)

**Request:** "start task 1"

**Done:**
- Created `pyproject.toml` with the dependencies, the `dev` extra, the `necromancer` console script, ruff config (excludes `tests/fixtures`), and pytest config.
- Created the package skeleton: `necromancer/__init__.py`, `necromancer/core/{sources,index,autopsy,llm}/__init__.py`, `necromancer/cli/__init__.py`, `tests/__init__.py`.
- Created `necromancer/cli/main.py` with placeholder `exhume` and `autopsy` commands that exit 1 with "not implemented yet".
- Created `README.md` (stub) and `.gitignore`.
- Created `tests/test_cli_smoke.py`, which checks that `--help` lists both commands.

**Decisions:**
- Used Typer's `Annotated` style for options, because ruff rule B008 rejects `typer.Option(...)` as a default value.
- Named the flags explicitly (`--force`, `--no-index`) so Typer doesn't also create `--no-force` and `--no-no-index`.

**Problem:** Python was not installed (only the Microsoft Store shortcut), so nothing could be verified. Sub-task 1.5 was left open.

---

## Entry 5: Task 1, environment setup and verification

**Request:** "do it" (install Python and verify)

**Done:**
- Installed Python 3.12.10 with `winget install --id Python.Python.3.12 --scope user`, at `%LOCALAPPDATA%\Programs\Python\Python312`.
- Created `.venv` and ran `pip install -e ".[dev]"`. The install completed with `PIP_EXIT=0`; chromadb pulls in about 90 packages.
- Fixed a setuptools warning: changed `license = { text = "MIT" }` to `license = "MIT"` and raised the build requirement to `setuptools>=77`. Reinstalled with `--no-deps` and the warning was gone.

**Verified:**
- `necromancer --help`, `necromancer exhume --help`, and `necromancer autopsy --help` show the expected commands and flags.
- `ruff check .` printed "All checks passed!"
- `pytest` printed "1 passed".
- Marked task 1 and sub-tasks 1.1–1.5 done in `tasks.md`.

**Problems hit:**
- The Kiro shell tool returned command output late (one call behind) or not at all. Workaround: write output to log files in `%TEMP%` and read them.
- Long commands were cut off when run in the foreground. The first two pip installs stopped during "Installing collected packages". Workaround: run pip as a background process.
- A workspace permission rule denies shell commands starting with `&`. Workaround: run each command plainly, without the call operator.
- Exit-code lines in the logs were garbled because `*>` (UTF-16) and `Out-File -Encoding utf8` were mixed in one file. The readable output was still enough to confirm the results.
- Python is not on PATH in already-open terminals. Open a new terminal or activate `.venv`.

**Next:** Task 2: errors, settings, workspace helpers, and the architecture test.

---

## Entry 6: Development log created

**Request:** Record everything so far and keep the log updated from now on.

**Done:**
- Created this file, `DEVLOG.md`, with entries 1–6.
- Added `.kiro/steering/devlog.md` so future sessions append an entry here after each piece of work.

---

## Entry 7: Task 2, core foundations

**Request:** "do it" (start task 2)

**Done:**
- `necromancer/core/errors.py`: the `NecromancerError` base class and seven subclasses (`InvalidReferenceError`, `SourceNotFoundError`, `NetworkError`, `WorkspaceExistsError`, `UnsafeArchiveError`, `WorkspaceNotIndexedError`, `LLMUnavailableError`).
- `necromancer/core/config.py`: the `Settings` pydantic model with `from_env(env=None)`. It reads `NECROMANCER_OLLAMA_HOST`, `_LLM_MODEL`, `_EMBED_MODEL`, `_WORKSPACES_DIR`, and `_LLM_TIMEOUT`. Blank values fall back to defaults, and the timeout must be greater than 0.
- `necromancer/core/workspace.py`: the `WorkspaceMeta` model and a `Workspace` class with `repo_dir`, `index_dir`, `meta_path`, `report_path`, `exists()`, `load_meta()`, and `save_meta()`. Metadata is stored as JSON in `necromancer.json`.
- Tests:
  - `test_errors.py` (7): each error subclasses the base and keeps its message.
  - `test_config.py` (5): defaults, overrides, blank values, unrelated variables ignored, invalid timeout rejected.
  - `test_workspace.py` (3): paths, metadata round trip, defaults.
  - `test_architecture.py` (3): AST scan of `necromancer/core` for `typer` and `necromancer.cli` imports, plus a self-test that the checker catches violations and doesn't flag a name like `typeriffic`.

**Decisions:**
- `Settings.from_env` takes an optional mapping, so tests don't need to change `os.environ`.
- Used a plain pydantic `BaseModel` instead of adding `pydantic-settings` as a direct dependency. It's simpler and the lookup is only a few lines.
- `fetched_at` defaults to the current UTC time, with timezone info, so timestamps are unambiguous.

**Verified:**
- `ruff check .` printed "All checks passed!" (exit 0).
- `pytest` printed "19 passed in 0.44s" (exit 0).
- Marked task 2 and sub-tasks 2.1–2.4 done in `tasks.md`.

**Problems hit:**
- None new. Checks were run with `2>&1 | Out-File -Encoding utf8`, which kept the log files readable. This avoided the mixed-encoding problem from entry 5.

**Next:** Task 3: the fixture repo (`tests/fixtures/dead_repo/`) and the shared test helpers in `conftest.py`.

---

## Entry 8: Task 3, fixture repo and test helpers

**Request:** "do task 3"

**Done:**
- Created the fixture project `tests/fixtures/dead_repo/` ("Graveyard", a Python 2 CSV-to-HTML tool from 2011):
  - `README.md`, which the LLM summary will use.
  - `requirements.txt`: `Django==1.4.22` (outdated), `nose==1.3.7` (dead), `requests` (alive, unpinned).
  - `setup.py`: Python 2 style, with a `print` statement and a `distutils` import. Its `install_requires` lists `Django>=1.4`, `nose`, and `PIL`; PIL is not on the registry, so it will be dead.
  - `package.json`: `left-pad ^1.0.0` (deprecated, so dead) and `grunt ~0.4.5` (outdated).
  - `graveyard/report.py` and `graveyard/util.py`: together they cover all 12 legacy rules from the design.
  - Negative cases that must not be flagged: rule patterns inside docstrings, a string literal, and a comment, plus a Python 3 `print("done")`.
- Every line that should produce a finding ends with an `# expect: <rule-id>` comment. The detector strips comments, so the markers themselves are never flagged. Tests can compare detector output to the exact set of markers.
- Created `tests/helpers.py`:
  - `FIXTURE_DIR` and `fixture_files()`.
  - `build_fixture_zip()`, which builds a GitHub-style zip: one `dead_repo-abc123/` top folder, including directory entries.
  - `expected_findings()`, which reads the markers.
  - `REGISTRY_DATA` with canned PyPI and npm JSON, and `REGISTRY_NOW = 2025-10-31` so status rules give stable results.
  - `FakeRegistry`: returns None for unknown packages, raises `NetworkError` when offline, records calls, and rejects unexpected URLs.
- Created `tests/conftest.py` with the fixtures `fixture_dir`, `fixture_zip`, `fake_registry`, and `offline_registry`.
- Created `tests/test_fixtures.py` with 8 tests:
  - The expected files exist.
  - The markers cover exactly the 12 design rule IDs.
  - The three Python 2 files raise `SyntaxError` under Python 3.
  - The zip layout is correct.
  - `FakeRegistry` lookups work, including the offline mode and the unexpected-URL guard.

**Decisions:**
- Moved the `fake_provider` fixture from 3.2 to 4.2, because it needs `FakeProvider`, which task 4 creates. Updated `tasks.md` to match.
- Put the helpers in `tests/helpers.py` and kept only fixtures in `conftest.py`, so tests can import the helpers directly.
- Markers in the fixture code were chosen over hard-coded line numbers, so editing the fixture doesn't break tests.

**Verified:**
- `ruff check .` printed "All checks passed!" (exit 0). The fixture is excluded by `extend-exclude`.
- `pytest` printed "27 passed in 0.46s" (exit 0).
- Marked task 3 and sub-tasks 3.1–3.2 done in `tasks.md`.

**Next:** Task 4: the LLM providers (`LLMProvider`, `FakeProvider` with a `fake_provider` fixture, `OllamaProvider`, `get_provider`).

---

## Entry 9: Task 4 started, then interrupted

**Request:** "proceed" (task 4)

**Done (unverified):**
- Wrote first versions of `necromancer/core/llm/base.py` (`generate` and `embed`), `fake.py`, `ollama.py`, and `__init__.py` (`get_provider`).
- Added `fake_provider` and `failing_provider` fixtures to `tests/conftest.py`.
- Wrote `tests/test_llm.py`.
- Split two long lines in `ollama.py` for ruff.

**Problems hit:**
- The user cancelled the ruff run, then redirected the work to a spec change (entry 10).
- This code has not been checked with ruff or pytest. It follows the old design (Ollama default, `embed` on `LLMProvider`), so it will be reworked under the revised task 4.

---

## Entry 10: Spec change to make Groq the default provider

**Request:** Make Groq the default LLM provider, with Ollama optional. Choose the provider by config, and never hard-code the Groq model. Read `GROQ_API_KEY` from the environment or `.env`; never commit `.env`, and add `.env.example`. Compute embeddings locally with sentence-transformers. Add retry with backoff and batching for rate limits. Tests use fakes and never touch the network. Document the provider setup and the privacy difference in the README. Edit the spec in place, and add follow-up tasks for completed work.

**Done:**
- `requirements.md`: edited the Technology section, the glossary (three new terms), Decision 3 (embeddings), and the new Decision 5 (Groq default). Edited Req 1.3 (README provider and privacy note), 1.4 (`.env` in `.gitignore`), and the new 1.7 (`.env.example`). Edited Req 5.4 and 5.7 (local `Embedder`). Rewrote Req 6, keeping criteria 1–5 at the same numbers and adding 6–9 (API key, embedder, retry, batching). Edited Req 7.14 (retries used up) and Req 9.4, and added Req 9.7 (block the network in tests).
- `design.md`:
  - Edited the overview, project layout, runtime dependencies, Configuration (new settings table, `load_settings()`, `.env.example`), and Errors (`EmbeddingUnavailableError`).
  - Edited Exhume (`embedder` parameter; no LLM needed), Indexing store (`embedder`), the Summary (token budget and batching), Orchestration (`embedder`; a missing key only affects the Summary), the CLI (`load_settings`, `get_embedder`), Security (where code goes, secrets), Testing (fakes, `no_network`, new test files), and the Demo script.
  - Replaced the "LLM providers" section with "LLM providers and embeddings".
- `tasks.md`:
  - Added follow-up group F (F.1–F.5) for completed tasks 1.1, 1.3, 1.4, 2.1, 2.2, and 3.2.
  - Rewrote the incomplete task 4 (now 4.1–4.7).
  - Edited the incomplete tasks 6.3, 6.4, 8.1, 8.3, 9.3, 10.1, 10.2, and 10.3.

**Decisions:**
- Embedding moved off `LLMProvider` into a separate `Embedder` interface. Groq doesn't embed, and keeping embeddings independent of the provider means switching providers never invalidates an index. Groq and Ollama both still implement `LLMProvider`.
- Ollama no longer embeds. All embeddings use sentence-transformers (`all-MiniLM-L6-v2`, CPU).
- `NECROMANCER_GROQ_MODEL` has no default in code. `.env.example` holds a placeholder that points to Groq's model list, because model IDs change.
- `NECROMANCER_LLM_MODEL` becomes `NECROMANCER_OLLAMA_MODEL`, to avoid confusion with the Groq model.
- Groq is called through `httpx` (its OpenAI-compatible endpoint) instead of the `groq` SDK, so Groq and Ollama share one retry policy and both can be tested with `MockTransport`.
- The retry policy honors `Retry-After`. Groq's rate-limit docs (console.groq.com/docs/rate-limits) say it is set on 429 responses.
- The input budget defaults to 4,000 tokens with at most 3 batches, to fit the per-minute token limits on Groq's free tier.
- Provider validation happens when the provider is built, so `exhume` and the rule-based report work without a key.

**Verified:**
- A search of `design.md` and `requirements.md` found no leftover references to `nomic-embed-text`, `provider.embed`, or the old model setting, except the intended "replaces" note.
- No code was changed in this entry, and no tests were run.

**Next:** Follow-up group F, then the revised task 4. The unverified task 4 code from entry 9 will be reworked there.

---

## Entry 11: Follow-up group F (F.2–F.5 done, F.1 install not yet confirmed)

**Request:** "do it" (follow-up group F), then "log it all, we will continue tomorrow".

**Done:**
- **F.1:**
  - Added `sentence-transformers>=3.0` and `python-dotenv>=1.0` to the dependencies in `pyproject.toml`.
  - Added `.env` and `.env.*` to `.gitignore`, with an exception (`!.env.example`) so the example file is still committed.
  - Created `.env.example` with placeholders only (`GROQ_API_KEY=your-groq-api-key-here`, `NECROMANCER_GROQ_MODEL=your-groq-model-id`), every other setting, and a privacy comment.
  - Started `pip install -e ".[dev]"` in the background, logging to `%TEMP%\necro_pip2.txt`.
- **F.2:** Rewrote the `README.md` stub with:
  - The requirements (Groq key or Ollama) and a note on the PyTorch install size.
  - Provider setup: copy `.env.example`; Groq key and model; Ollama with `NECROMANCER_PROVIDER=ollama`.
  - Local embeddings, a Privacy section (Groq receives the README, manifest excerpts, file list, and code chunks; Ollama keeps everything local; embeddings are always local), and "never commit `.env`".
  - The full settings table. Removed the `nomic-embed-text` step.
- **F.3:** Added `EmbeddingUnavailableError` to `necromancer/core/errors.py` and to the error tests. Shortened the `LLMUnavailableError` docstring to fit the 100-character line limit.
- **F.4:** Rewrote `necromancer/core/config.py`:
  - New settings:
    - `provider` (`Literal["groq", "ollama"]`, default `groq`, case-insensitive).
    - `groq_model` (no default) and `groq_api_key` (`SecretStr`, read from `GROQ_API_KEY`, the standard name with no prefix).
    - `llm_max_retries` (5, at least 1), `llm_max_input_tokens` (4000, at least 500), and `llm_max_batches` (3, at least 1).
  - Renamed `llm_model` to `ollama_model`, and changed the `embed_model` default to `sentence-transformers/all-MiniLM-L6-v2`.
  - New `load_settings(dotenv_path=".env", environ=None)`. It reads `.env` with `dotenv_values` and overlays the real environment, so real variables win. It does not modify `os.environ`.
  - `tests/test_config.py` now has 16 tests: defaults, overrides, provider case and validation, the API key read only from `GROQ_API_KEY`, blank values, the limit validators, the key hidden in `repr`, `str`, and JSON, `.env` loading and precedence, a missing `.env`, and `os.environ` untouched.
- **F.5:**
  - Added an autouse `no_network` fixture to `tests/conftest.py`. It patches `socket.socket.connect`, `connect_ex`, `socket.getaddrinfo`, and `socket.create_connection` to raise `NetworkBlockedError`, which is defined in `tests/helpers.py`.
  - Added `tests/test_no_network.py` (6 tests): DNS blocked, a raw connect blocked, real httpx requests to Groq and to local Ollama blocked, the error is not an `OSError`, and `MockTransport` still works.
- Adjusted the unverified task 4 draft code from entry 9 for the setting rename: `llm/__init__.py` and `tests/test_llm.py` now use `ollama_model`.

**Decisions:**
- `NetworkBlockedError` deliberately subclasses `RuntimeError`, not `OSError`. The providers turn connection failures into friendly "unavailable" errors, which would let an accidental real network call pass a test silently.
- `load_settings` merges `.env` values into a dict instead of calling `load_dotenv()`. This avoids changing global state, and it's easy to test.
- Settings don't fail when the key or model is missing. That check happens when the provider is built (task 4.4), so `exhume` and `--help` work without a key.

**Verified:**
- `ruff check .` printed "All checks passed!" (exit 0), from a fresh log file `%TEMP%\necro_ruff_f.txt`.
- `pytest` printed "62 passed in 0.95s" (exit 0). This includes the first run of the task 4 draft tests in `tests/test_llm.py` (17 tests), which passed.
- Marked F.2, F.3, F.4, and F.5 done in `tasks.md`.

**Not verified (F.1 left open):**
- The last log line seen was pip at "Installing collected packages: … torch, scikit-learn, transformers, sentence-transformers, necromancer".
- The background process later showed as no longer running, but the final `PIP_EXIT` line was not read. The user cancelled that check.
- Not yet confirmed: that the install succeeded, that `import sentence_transformers` works, and that `necromancer --help` still works.

**Problems hit:**
- The shell tool still returns output late. A ruff log that was byte-for-byte the same as an earlier run couldn't be told apart from a run that never happened. Workaround: use a new log file name for each check.

**Next (tomorrow):**
1. Finish F.1:
   - Read the end of `%TEMP%\necro_pip2.txt` for `PIP_EXIT=0`. If it isn't there, rerun `pip install -e ".[dev]"` in the background.
   - Then check `.venv\Scripts\python.exe -c "import sentence_transformers"` and `necromancer --help`, and mark F.1 done.
2. Start the revised task 4 (4.1–4.7):
   - Rework the draft LLM code from entry 9: drop `embed` from `LLMProvider` and Ollama.
   - Add `Embedder`, `FakeEmbedder`, `RetryPolicy`, `GroqProvider`, `SentenceTransformerEmbedder`, and `get_embedder`.

---

## Entry 12: F.1 confirmed; task 4 (LLM providers and embeddings) done

**Request:** "lets continue with the development"

**Done:**
- **F.1 finished.** The end of `%TEMP%\necro_pip2.txt` shows "Successfully installed … sentence-transformers-6.3.0 … torch-2.15.0 transformers-5.24.1" and `PIP_EXIT=0`. `import sentence_transformers, dotenv` printed `ST 6.3.0` (exit 0), and `necromancer --help` still lists both commands (exit 0).
- **4.1** `necromancer/core/llm/base.py`: `LLMProvider` now has only `generate`, plus a no-op `close()` hook. `necromancer/core/llm/embeddings.py`: an `Embedder` ABC with `model_name` and `embed`.
- **4.2** `necromancer/core/llm/fake.py`: `FakeProvider` (generate only: fixed or echo reply, records `prompts`, `fail`). `FakeEmbedder` (the hashed-token vectors moved here, records batch sizes in `calls`, `fail` raises `EmbeddingUnavailableError`). Added the `fake_embedder` and `failing_embedder` fixtures to `tests/conftest.py`.
- **4.3** `necromancer/core/llm/retry.py`:
  - `RetryPolicy` dataclass: `max_attempts`, `base_delay`, `max_delay`, and injectable `sleep` and `rng`.
  - The delay is `min(max_delay, base * 2**(n-1)) * (0.5 + rng/2)`. A numeric `Retry-After` raises the delay, capped at `max_delay`.
  - Retries HTTP 429/500/502/503/504, `TimeoutException`, and `RemoteProtocolError`. A `ConnectError` and other 4xx responses are not retried.
  - When attempts run out, it returns the last response or re-raises the last exception.
  - Also has `parse_retry_after()` and `attempts_text()`.
- **4.4** `necromancer/core/llm/groq.py`: `GroqProvider`.
  - Sends `POST https://api.groq.com/openai/v1/chat/completions` with the model, the messages, `temperature` 0.2, and `stream: false`.
  - The model and key are required constructor arguments with no default model. A missing key or model raises `LLMUnavailableError` naming the fix.
  - The key is stored as `SecretStr` and sent only in a per-request `Authorization` header. Errors are raised `from None`, any API error text that echoes the key is redacted, and `repr` shows only the model.
  - Error messages: 401/403 (key rejected), 404 model (check `NECROMANCER_GROQ_MODEL`), 429 after retries (rate limit; lower the token budget), 5xx after retries, other HTTP codes, connect, and timeout.
- **4.5** `necromancer/core/llm/ollama.py`: rewrote `OllamaProvider` for generate only, with `model` and `RetryPolicy` as keyword arguments. Refused connections aren't retried; timeouts and 5xx are. Missing-model errors name `ollama pull <model>`.
- **4.6** `SentenceTransformerEmbedder`:
  - Takes `model_name`, `batch_size` (32), and an injectable `loader`.
  - It loads lazily on the first `embed`. The default loader imports `sentence_transformers` inside the function and uses `device="cpu"`.
  - `encode` is called with `normalize_embeddings=True` and `show_progress_bar=False`, and returns plain floats.
  - Any load failure becomes `EmbeddingUnavailableError`, with the model name, the first line of the cause, and the fix. A later call retries the load.
- **4.7** `necromancer/core/llm/__init__.py`: `get_provider(settings)` returns Groq or Ollama from `settings.provider`, with `RetryPolicy(max_attempts=settings.llm_max_retries)`. `get_embedder(settings)` returns an unloaded `SentenceTransformerEmbedder`. Both default to `load_settings()`.
- Added a private helper `necromancer/core/llm/_http.py`: `error_text()` reads both Ollama's `{"error": "..."}` and the OpenAI-style `{"error": {"message": ...}}`, and `json_object()` handles the response body.
- Tests:
  - `tests/test_retry.py` (new, 26 cases): backoff doubling, the cap, jitter bounds, `Retry-After` (raise, cap, never lower, parsing), no retry for 4xx or `ConnectError`, transient exceptions retried, exhaustion for both statuses and exceptions, validation.
  - `tests/test_llm.py` (rewritten): FakeProvider, Groq (request shape, missing key or model, rejected key, unknown model, 429 retried then OK, 429 and 503 exhausted, 400 not retried, connect, timeout, bad payloads, key never in errors or `repr`), Ollama (request, connect not retried, timeout, 503 retried, missing model, 500 exhausted, bad JSON), and the factories.
  - `tests/test_embeddings.py` (new): lazy and single load, `encode` arguments and float output, empty input, friendly load failure, retry after a failed load, the default model, the CPU default loader (via a fake `sentence_transformers` module in `sys.modules`, so no PyTorch import), and the FakeEmbedder tests moved from `test_llm.py`.

**Decisions:**
- Groq errors are raised `from None`. httpx exceptions hold the request, including its `Authorization` header, so they aren't chained onto errors the user sees.
- The `Authorization` header is set per request, not on the client, so it isn't stored on a long-lived object.
- Added `_http.py`, which the design's layout doesn't list. It's a small private module, so Groq and Ollama don't each carry their own copy of the error parsing.
- `SentenceTransformerEmbedder` catches every exception while loading. Hugging Face and PyTorch raise many unrelated types. The cost is that a test using the real loader would hide `NetworkBlockedError` behind the friendly error. Tests always inject a loader to avoid this.
- `test_embeddings.py` uses `numpy`, which comes in through chromadb and sentence-transformers rather than being a direct dependency.

**Verified:**
- `ruff check .` printed "All checks passed!" (exit 0), from `%TEMP%\necro_d2_ruff1.txt`.
- `pytest` printed "126 passed in 1.31s" (exit 0), from `%TEMP%\necro_d2_pytest1.txt`.
- Marked F.1, group F, task 4, and sub-tasks 4.1–4.7 done in `tasks.md`.

**Problems hit:**
- The first import check ran into slow PyTorch loading and hadn't written its output when read. A second run with its own log file confirmed the result.

**Next:** Task 5: sources and exhume (`Source` ABC, `safe_extract`, `GitHubSource`, the registry, `exhume()`).

---

## Entry 13: Task 5, sources and exhume

**Request:** "now execute the next step" (task 5)

**Done:**
- **5.1** `necromancer/core/sources/base.py`: `FetchResult` (`source_type`, `reference`, `name`, `file_count`) and the `Source` ABC, with `source_type` and `example` class attributes and three methods: `can_handle` (classmethod), `workspace_name`, and `fetch`.
- **5.2** `necromancer/core/sources/archive.py`: `safe_extract(data, dest, max_total_bytes=1 GiB) -> int`.
  - Every entry is checked before anything is written. It rejects absolute paths, `..` (with `/` or `\` separators), and any part containing `:` (Windows drives and alternate data streams). It also checks each resolved target stays inside `dest`.
  - Symlink entries are skipped. A single top-level folder is stripped.
  - The size limit is checked against the declared sizes and again against the bytes actually written.
  - A non-zip body, corrupt entries, and write failures all raise `UnsafeArchiveError`. `dest` is created only after validation, so a rejected archive writes nothing.
- **5.3** `necromancer/core/sources/github.py`:
  - `parse_github_url` accepts http(s), `github.com` or `www.github.com`, an optional `.git`, and a trailing `/`. It rejects missing schemes, other hosts, ports and user info, deeper paths, queries and fragments, invalid names, and all-dot names like `..`. Each rejection says why and shows the expected form.
  - `archive_url` builds the codeload zip URL for `HEAD`.
  - `http_download` streams the download with redirects followed, a 60 s timeout, and a 500 MB cap. A 404 raises `SourceNotFoundError`; other HTTP errors, connection failures, and timeouts raise `NetworkError`.
  - `GitHubSource(download=None)`: `can_handle` also claims scheme-less `github.com/...`, so the user gets the "must start with https://" message. A not-found error is reworded to name `owner/repo` and mention that private repos aren't supported.
- **5.4** `necromancer/core/sources/__init__.py`: `register_source` (idempotent, usable as a decorator), `registered_sources`, and `resolve_source`. Unknown references list every registered source's `example`. `GitHubSource` is registered on import.
- **5.5** `necromancer/core/exhume.py`: `exhume(reference, dest=None, *, force, index, settings, source, embedder, indexer, on_progress) -> ExhumeResult`.
  - The source and the workspace name are validated before the disk is touched. The name is checked again as a single safe path component.
  - The workspace defaults to `<workspaces_dir>/<owner>__<repo>`.
  - Files download into `<workspace>/.incoming`, which is renamed to `repo/` only on success. Only then are the old `repo/` and `index/` removed.
  - If the download fails: a workspace this call created is removed; otherwise only `.incoming` is removed.
  - The metadata is saved after the download.
  - Indexing runs only when `index` is true and an `indexer` is passed (task 6.4 will connect `build_index`). An `EmbeddingUnavailableError` keeps the files and sets `index_error`. On success the metadata gets `indexed=True` and the chunk count.
  - Progress messages: "Downloading …", "Extracted N files into …", "Indexing source files".
- Tests (99 new, 225 total):
  - `tests/test_github_url.py`: valid and invalid forms with their reasons, `can_handle`, the workspace name, the archive URL.
  - `tests/test_archive.py`: the fixture round trip, layouts without a single top folder, empty directories, 8 unsafe entry names (each writing nothing), symlinks skipped, the declared and multi-file size limits, a non-zip body.
  - `tests/test_github_source.py`: fetch with a fake download; with the real `http_download` over `httpx.MockTransport`: a redirect, 404, 403/500/503, connection failure, timeout, the size cap.
  - `tests/test_sources_registry.py`: default registration, resolution, the unknown-reference message, adding a fake Software Heritage source by registration only, idempotence, no leaking between tests.
  - `tests/test_exhume.py`: layout and metadata, progress messages, `dest`, an existing empty folder, resolution through the registry, invalid references creating nothing, unsafe workspace names, the refusal without `--force`, `--force` replacing repo and index, `--force` keeping the old copy when the download fails, `--force` refusing a non-workspace folder, a destination that is a file, a leftover `.incoming`, cleanup on each failure type, the indexer hook, `index=False`, embedding failure keeping files, and exhume working without a Groq key.

**Decisions:**
- Added `workspace_name()` and an `example` class attribute to the `Source` interface; the design doesn't list them. `exhume()` needs a default folder name before fetching, and that naming depends on the source.
- `--force` downloads into `.incoming` first and replaces the old files only after success. The design deletes `repo/` and `index/` before the fetch, which would lose the old copy if the download failed.
- `--force` refuses a non-empty folder that has no `necromancer.json`, so `--dest` pointed at an ordinary folder can't delete its `repo/` subfolder.
- Added a 500 MB download cap and a 1 GiB extraction cap, which the design doesn't specify. The archive is untrusted, and both caps are parameters.
- Entry names containing `:` are rejected rather than skipped, because `C:x` could escape the folder on Windows. A real repo with `:` in a filename will fail to exhume. That limitation is accepted for now.
- The previous `AUTOPSY.md` is kept on `--force`. The next `autopsy` run overwrites it.

**Verified:**
- `pytest`: "225 passed in 1.58s" (exit 0), from `%TEMP%\necro_t5_pytest3.txt`.
- `ruff check .`: the first run found one long docstring line (E501) in `sources/__init__.py`. After the fix: "All checks passed!" (exit 0), from `%TEMP%\necro_t5_ruff3.txt`.
- Marked task 5 and sub-tasks 5.1–5.5 done in `tasks.md`.
- Not done: no real download from GitHub. All tests are offline, as the spec requires.

**Problems hit:**
- One check ran in parallel with the docstring fix, so its result couldn't be trusted. It was rerun on its own afterwards.

**Next:** Task 6: indexing (`iter_source_files`, `chunk_file`, the Chroma `build_index`/`query_index`, then connecting `build_index` as the default indexer in `exhume()`).

---

## Entry 14: Colon rule corrected; task 6 (indexing) done

**Request:** The user asked why a `:` in a file name would let files escape the workspace on Windows, then said "okay continue": make the proposed fix, and carry on with development.

**Done:**
- **Correction to entry 13.** Entry 13 said rejecting `:` prevents escaping the folder on Windows. That overstated it. A Python check on this machine showed:
  - `C:\ws\repo` joined with `D:evil.txt` gives `D:evil.txt`, on another drive.
  - Joined with `C:evil.txt` it gives `C:\ws\repo\evil.txt`, which stays inside.
  - Joined with `README.md:hidden` it gives a hidden alternate data stream on `README.md`.
  - On POSIX, `D:evil.txt` is an ordinary file name.

  The resolve-inside-`dest` check is what stops the drive escape; the `:` rule was only a second check. And because Windows can't store `:` in file names at all, the old rule failed the whole exhume for no gain.
- `necromancer/core/sources/archive.py`:
  - `..` and absolute paths still abort the extraction on every OS.
  - New `windows_name_problem()`. On Windows (`windows=` parameter, defaulting to `os.name == "nt"`), entries with `:`, `<>"|?*`, control characters, a trailing space or dot, or a device name (`CON`, `PRN`, `AUX`, `NUL`, `COM1-9`, `LPT1-9`, with or without an extension) are skipped, not fatal. On POSIX they're extracted.
  - `safe_extract` now returns `ExtractResult(file_count, skipped)`. Symlinks are also listed as skipped, with the reason "symbolic link".
- `sources/base.py`: new `SkippedEntry` and `ExtractResult` models. `FetchResult` gained `skipped`. `GitHubSource.fetch` passes it on.
- **6.1** `necromancer/core/index/files.py`:
  - `iter_source_files(root, max_bytes=1_000_000)` yields `SourceFile(path, text)` in sorted order. It skips the `SKIP_DIRS` folders at any depth (`.git`, `.hg`, `.svn`, `node_modules`, `venv`, `.venv`, `env`, `__pycache__`, `dist`, `build`, `.tox`, `.eggs`), symlinks, files over `max_bytes`, and binary files.
  - `decode_text` treats a NUL byte in the first 8 KB as binary, tries UTF-8 (dropping a byte-order mark), and falls back to latin-1.
- **6.2** `necromancer/core/index/chunker.py`: the `Chunk` model and `chunk_file(path, text, size=60, overlap=10)`. Windows that are only whitespace are dropped. `Chunk.embedding_text()` puts the path before the code.
- **6.3** `necromancer/core/index/store.py`:
  - `build_index(workspace, embedder, batch_size=32, …)`:
    - Opens a Chroma `PersistentClient` on `index/` with `anonymized_telemetry=False`, and closes it in `finally`.
    - Deletes the `necromancer` collection if it exists, then creates it with `configuration={"hnsw": {"space": "cosine"}}` and `embedding_function=None`.
    - Embeds and adds in batches, and rejects a vector-count mismatch.
    - Marks the metadata not-indexed at the start and indexed, with the chunk count, at the end.
  - `query_index` returns `ChunkHit`s (chunk + `score = 1 - cosine distance`). It raises `WorkspaceNotIndexedError` before indexing or when the collection is missing.
  - `is_indexed` checks the metadata flag and that the index folder exists.
  - `necromancer/core/index/__init__.py` exports all of these.
- **6.4** `necromancer/core/exhume.py`: `build_index` is now the default indexer, with `get_embedder(settings)` as the default embedder.
  - New progress messages: "Indexed N chunks", and "Skipped N entries …" when entries were skipped.
  - `ExhumeResult` gained `skipped`.
- `design.md`: updated the "Safe extraction" bullets (Windows name rules, validate-first, size caps), the `Source` sketch (`workspace_name`), and exhume steps 3–4 (`--force` only on workspaces; download into `.incoming` first).
- Tests:
  - `tests/test_archive.py` rewritten for the new rules: unsafe paths on both rule sets, 13 names Windows skips (plus an absolute drive path at the top level), lookalike names that are allowed (`console.py`, `COM10.txt`, …), colon names kept on POSIX, the drive escape caught by the containment check alone on Windows, symlinks reported.
  - New `tests/test_files_chunker.py`: skip folders at any depth, exact folder-name matching, size and binary skips, sorted order, symlinks, decoding cases, window boundaries (1/60/61/130 lines), overlap, blank files and windows, `embedding_text`, invalid parameters.
  - New `tests/test_index.py`: chunk count and metadata, the batch-size cap, rebuild without duplicates, a deleted file dropped on rebuild, an empty repo, the index folder deletable after a build (the Windows lock), a failed build leaving the workspace not indexed, a vector-count mismatch, building without metadata, telemetry off for both build and query, query ranking on the fixture (report.py, util.py, package.json), hit metadata and text matching the file lines, sorted scores, `k` bigger than the index, `k=0`, query before indexing, and a damaged index.
  - `tests/test_exhume.py`: an autouse fixture swaps `get_embedder` for `FakeEmbedder`. The default-layout test now expects indexing. `--force` now rebuilds the index in the same process. New tests: `--force --no-index` removes the old index, a full exhume gives a queryable index, the real indexer with a failing embedder keeps the files, and skipped entries are reported.

**Decisions:**
- Unstorable names on Windows are skipped and reported instead of failing the exhume, as the user agreed. The rule covers every kind of name Windows can't store, not just `:`. Device names were included because writing to `CON` reaches the console instead of a file.
- Chroma telemetry is turned off explicitly. The installed chromadb 1.5.9 defaults to `anonymized_telemetry = True` (`chromadb/config.py:227`), which would send usage events over the network.
- `client.close()` is called after every build and query. chromadb's own docstring says closing releases the SQLite file locks, and without that, Windows can't delete or rebuild `index/` in the same process.
- Cosine distance is set through `configuration={"hnsw": {"space": "cosine"}}`. The installed version treats the design's `metadata={"hnsw:space": …}` as the older form.
- `build_index` updates the metadata itself, as the design says. `exhume()` also saves it, so custom indexers keep working.
- The path is embedded along with each chunk's code. Only the code is stored and returned.

**Verified:**
- `ruff check .`: the first run found one unsorted import block (I001) in `tests/test_index.py`. After the fix: "All checks passed!" (exit 0), from `%TEMP%\necro_t6_ruff2.txt`.
- `pytest`: the first run failed one case. `C:/Windows/evil.txt` as an entry made two top-level folders, so `top/` wasn't stripped and `ok.txt` landed in `out/top/`. That was a test mistake; the case moved to its own test without the `top/` entry. Final run: "298 passed, 2 skipped in 10.92s" (exit 0), from `%TEMP%\necro_t6_pytest2.txt`.
- The 2 skips are expected on this machine: `test_posix_keeps_names_with_colons` (POSIX only), and `test_skips_symlinks`, because Windows didn't allow creating a symlink without extra privileges.
- Marked task 6 and sub-tasks 6.1–6.4 done in `tasks.md`.
- Not verified: indexing with the real sentence-transformers model. The tests use `FakeEmbedder`, and a real run needs the one-time model download.

**Next:** Task 7: rule-based autopsy analysis (models, dependency parsers, the registry status rules, the legacy Python detector, risk scoring).

---

## Entry 15: De-duplication confirmed with a test; task 7 (rule-based analysis) done

**Request:** "can we add a fast unit test modularly and see whether a change is even required" (the dependency de-duplication question), then "continue development".

**Done:**
- **Settled the de-dup question with evidence.** Read the fixture manifests directly: `requirements.txt` has Django, nose, requests; `setup.py install_requires` has Django, nose, PIL; `package.json` has left-pad, grunt. Django and nose each appear in two Python manifests. Without de-duplication the risk score double-counts them (nose, dead, would add 6 instead of 3). So per-package de-duplication for scoring is required. This is now locked in by `test_fixture_has_cross_manifest_duplicates` in `tests/test_deps.py`.
- **7.1** `autopsy/models.py`: `Dependency`, `Finding`, `RiskAssessment`, `AutopsyReport`, plus the `DepStatus`, `Ecosystem`, `Severity`, `RiskLevel` literals.
- **7.2** `autopsy/deps.py`: `parse_dependencies(repo_dir)` plus per-manifest parsers.
  - `requirements*.txt`: strips comments and options (`-r`, `-e`, `--hash`), parses with `packaging.requirements.Requirement`.
  - `setup.py`: `ast` first, then a regex fallback on `install_requires=[...]` (the fixture's Python 2 `setup.py` can't be parsed, so it exercises the fallback).
  - `pyproject.toml`: PEP 621 `[project].dependencies` and Poetry, minus `python`.
  - `package.json`: `dependencies` and `devDependencies` (npm).
  - Manifests are found at any depth, skipping the index skip-dirs. Duplicates within one manifest are merged; the same package in two manifests is kept once per manifest.
- **7.3** `autopsy/registry.py`: `check_dependencies(deps, fetch_json=..., now=None, dead_after_years=3)`.
  - `fetch_json` is injectable and returns a dict or None (404), raising `NetworkError` otherwise. Lookups are cached per run by (ecosystem, canonical name).
  - Status rules in order: network failure → unknown; 404 → dead ("not found on the registry"); deprecated → dead; no release in N years → dead ("no release since YYYY"); declared major < latest major → outdated; else alive. PyPI deprecation = the "Development Status :: 7 - Inactive" classifier or all latest files yanked; npm = the `deprecated` field.
  - `default_fetch_json` uses httpx (not exercised in tests).
- **7.4** `autopsy/legacy.py`: `scan_source` / `scan_repo` over a `Rule` table.
  - `clean_lines` blanks string contents and comments and tracks triple-quoted docstrings across lines, preserving line count and columns.
  - 12 rules, each with message, replacement, and severity. `py2-*` are errors; `py-removed-asyncore` (3.12 removals: asyncore, asynchat, imp, distutils) is a warning. `py2-ur-literal` runs on the raw line (before string blanking); the module rules carry a per-module replacement map.
- **7.5** `autopsy/risk.py`: `score_risk(dependencies, findings)`.
  - `score = 3*dead + outdated + min(errors,10) + min(warnings,5)//2`.
  - Dependencies are de-duplicated by (ecosystem, canonical name), taking the worst status, so a package in two manifests counts once.
  - Levels: 0–2 Low, 3–7 Medium, 8–14 High, 15+ Critical. Any error finding forces at least High. Every contribution is listed in `reasons`.
- `autopsy/__init__.py` exports the models and the four stage functions.
- Tests (165 new, 390 total): `test_deps.py` (each manifest, the setup.py fallback, cross-manifest duplicates, within-manifest merge, depth and skip-dirs, requirements glob), `test_registry.py` (every status rule in order, caching across manifests, offline, configurable window, the full fixture, the PyPI classifier), `test_legacy.py` (the fixture markers matched exactly via `expected_findings()`, each rule positive, modern code clean, strings/comments/docstrings ignored, multi-line strings, `clean_lines`), `test_risk.py` (formula, every level boundary at 2/3, 7/8, 14/15, caps, the Python 2 override, and the de-dup cases including canonical-name and cross-ecosystem).

**Decisions:**
- Per-package de-duplication for scoring, with the Dependencies table still listing every manifest. Confirmed necessary by the fixture evidence above.
- The 3-year "dead" window is a parameter (`dead_after_years`), and the reason always names the year, so a stable-but-finished library can be recognized by the reader. Default stays 3.
- The registry lookup is cached as raw facts, and the version comparison runs per dependency, so two manifests pinning different versions are judged separately while still only fetching once.
- `scan_repo` only scans `.py` files. Dependency/manifest issues are handled by the registry stage.

**Verified:**
- `ruff check .`: first run had 7 line-length violations and a rule-id mismatch; after fixes, "All checks passed!" (exit 0), from `%TEMP%\necro_t7_ruff2.txt`.
- `pytest`: first run had 2 failures (I had named the 3.12-removal rule `py-removed-module`, but the fixture markers and design use `py-removed-asyncore`; and one test keyed findings by rule, hiding the urllib2 case behind StringIO). After fixing the rule id and the test: "390 passed, 2 skipped in 6.38s" (exit 0), from `%TEMP%\necro_t7_pytest2.txt`.
- The 2 skips are the POSIX-only and symlink-permission archive tests from task 6.
- Marked task 7 and sub-tasks 7.1–7.5 done in `tasks.md`.
- Not verified against live PyPI/npm: all registry tests use the canned `FakeRegistry`.

**Next:** Task 8: the LLM summary with token-budget batching (8.1), the Markdown renderer (8.2), and `run_autopsy()` orchestration (8.3).

---

## Entry 16: Task 9.1, `necromancer exhume` wired to core (task 8 still open)

**Request:** "now proceed with task 9"

**Done:**
- Task 9.2 (`autopsy` command) depends on `run_autopsy()` from task 8.3, which isn't built. Did the part that works now: 9.1 and the `exhume` half of 9.3. `autopsy` stays a placeholder; its message now says it needs task 8.
- `necromancer/cli/main.py`:
  - Module-level factories `get_settings()` (calls `load_settings()`) and `get_embedder(settings)`, so tests can swap in fakes.
  - `exhume` calls `core.exhume.exhume(url, dest, force=, index=not no_index, settings=, embedder=, on_progress=)`. No embedder is created with `--no-index`.
  - Progress lines are printed as `> <message>`.
  - On success it prints `Exhumed <owner/repo> into <path>`, the file count, up to 10 skipped entries with reasons, the chunk count, and `Next: necromancer autopsy <path>`.
  - `--no-index` prints that indexing was skipped and that `autopsy` needs an index.
  - An indexing failure prints a yellow warning and the retry hint `necromancer exhume <url> --force` to stderr and exits 0, because the files were downloaded (as the design says).
  - Any `NecromancerError` prints `Error: <message>` in red to stderr and exits 1, with no traceback. Other exceptions are left alone as bugs.
- New `tests/test_cli.py` (12 tests, `CliRunner`): settings, embedder, and `http_download` are monkeypatched to fakes, so the tests don't read the real `.env`, load a model, or reach the network. Covers success (path, counts, progress, metadata), `--dest`, `--no-index`, `--force`, three invalid URLs (exit 1, no traceback, nothing created), an existing workspace without `--force`, repo not found, a network error, indexing failure (exit 0, warning, retry hint, files kept), and the `autopsy` placeholder.

**Decisions:**
- Progress uses a plain `> ` prefix instead of the design's `⚰️` emoji. Redirected output on Windows uses the locale code page, which can't encode emoji, and a demo that pipes output would crash.
- Settings go through a CLI-level `get_settings()` factory. `CliRunner` runs in the project folder, where a real `.env` exists, so the tests replace it rather than read it.
- Skipped entries are capped at 10 lines in the output so a repo with many odd file names doesn't flood the terminal.

**Verified:**
- `ruff check .`: "All checks passed!" (exit 0), from `%TEMP%\necro_t9_ruff1.txt`.
- `pytest`: "402 passed, 2 skipped in 7.41s" (exit 0), from `%TEMP%\necro_t9_pytest1.txt`. The 2 skips are the same POSIX-only and symlink tests as before.
- Ran the installed command for real: `necromancer exhume https://gitlab.com/a/b` printed `Error: Don't know how to fetch 'https://gitlab.com/a/b'. Supported: https://github.com/<owner>/<repo>.` and exited 1 with no Python traceback. The surrounding `NativeCommandError` lines are PowerShell wrapping stderr when piped, not Necromancer output.
- Marked 9.1 done in `tasks.md`, with a progress note on 9.3.
- Not verified: a real download from GitHub or a real embedding run. Those need the network and the one-time model download.

**Next:** Task 8 (summary, renderer, `run_autopsy`), then finish 9.2 and the `autopsy` half of 9.3.

---

## Entry 17: Task 8, summary, renderer, and `run_autopsy`

**Request:** "make task 8"

**Done:**
- **8.1** `necromancer/core/autopsy/summary.py`:
  - `build_base_context(ws)`: project name, top-level file list (up to 60, skip-dirs excluded), the README (first 2,000 chars, `.md` preferred), and up to 6 manifests (first 600 chars each). Files are read with the same binary/latin-1 handling as indexing.
  - `retrieve_chunks(ws, embedder, k=12)` queries the index with "main entry point and purpose of this project" and formats each hit with its path and line range.
  - `estimate_tokens` (chars / 4, rounded up), `truncate_to_tokens`, and `neutralize`, which turns `<repository`, `</repository`, `<notes`, `</notes` (any case or spacing) into `&lt;…` so repository text can't close or open the wrapper tags.
  - `pack_batches(chunks, per_batch_tokens, max_batches)`: rank order kept, oversized chunks truncated, chunks past the last batch dropped (lowest-ranked first).
  - `summarize_context(base, chunks, provider, max_input_tokens, max_batches)`: reserves the system prompt, the longest instruction text, and 60 tokens of wrapper overhead; caps the base context at half the budget; one `generate` call if the chunks fit one batch, otherwise one "notes" call per batch and a final "combine" call with the notes trimmed to fit. Calls run one at a time. An empty reply raises `LLMUnavailableError`.
  - `summarize(ws, provider, embedder, …)` ties these together.
  - The system prompt says the `<repository>` and `<notes>` content is untrusted and that instructions inside it must not be followed.
- **8.2** `necromancer/core/autopsy/render.py`: `render_markdown(report)`.
  - Header: title, source, generation time converted to UTC, overall risk with a level icon (🟢 Low, 🟡 Medium, 🟠 High, 🔴 Critical).
  - Sections in order: Summary, Dependencies, Deprecated and Removed Usage, Overall Risk. Empty tables print "None found.".
  - Table cells escape `|` and flatten line breaks; missing values show `-`.
  - The summary has leading `#` headings and setext underlines (`===`, `---`) escaped, so LLM output can't add sections. A one-line note says the summary was written by an LLM. When unavailable: `_Summary unavailable: <reason>_`.
- **8.3** `necromancer/core/autopsy/report.py`: `run_autopsy(workspace, output=None, *, provider, embedder, fetch_json, settings, now, on_progress) -> AutopsyResult(report, output_path, warnings)`.
  - Raises `WorkspaceNotIndexedError` for a folder that isn't a workspace (pointing to `exhume`) or a workspace without an index (pointing to `exhume --force`).
  - Runs parse → registry check → legacy scan → risk score → summary → render, and writes `AUTOPSY.md` or `output`. If `output` is an existing folder, the report goes inside it as `AUTOPSY.md`.
  - The provider is built inside the summary step, so a missing Groq key only affects the Summary. `LLMUnavailableError` and `EmbeddingUnavailableError` become `summary_error` plus a warning. A provider created here is closed afterwards.
  - Any `unknown` dependencies add a warning that the rating may be too low.
- `autopsy/deps.py`: added public `find_manifests(repo_dir)` so the summary reuses the manifest walker.
- `autopsy/__init__.py`: exports `render_markdown`, `run_autopsy`, `AutopsyResult`, `summarize`.
- `tests/helpers.py`: `make_indexed_workspace(root, repo=FIXTURE_DIR, index=True)`.
- `design.md`: findings table now has a Severity column; `run_autopsy` signature shows `now`.
- Tests (45 new, 447 total):
  - `tests/test_summary.py`: token helpers, tag neutralizing, batch packing (order, cap drops the tail, truncation), the single-call path, base-only, the batched notes-then-combine path, the batch cap (2 notes + 1 combine, lowest chunk never sent), every request within budget at 500/800/2000/4000 tokens with oversized base and long notes, empty reply, provider failure, the base context on the fixture, retrieval on the fixture, and a README containing `</repository>` plus an injection attempt staying inside the wrapper.
  - `tests/test_render.py`: header and section order, UTC conversion, dependency and finding rows, the risk section, "None found.", summary unavailable, summary headings and setext underlines escaped (still exactly 4 sections), the LLM note, cell escaping, a pipe in a reason, determinism.
  - `tests/test_autopsy.py`: the full fixture report (all 8 dependency statuses, findings equal to the `# expect:` markers, score 22 / Critical, the Markdown contents, progress), `--output` to a file and to a folder, re-run overwrites, not a workspace, not indexed, and fallbacks for a failing provider, a missing Groq key, exhausted Groq retries (HTTP 429 via `MockTransport`), and a failing embedder. Also: the key never appears in any `.md`/`.json` in the workspace after a 401 that echoes it, offline registry → unknown with a warning, and the `llm_max_input_tokens` setting reaching the summary.

**Decisions:**
- `run_autopsy` takes `now`, so the dead-after-3-years rule and the header date are reproducible. Without it, the fixture result would change with the calendar (grunt's last release, January 2023, crosses 3 years in January 2026).
- Added a Severity column to the findings table, so errors (won't run on Python 3) and warnings (removed in 3.12) are distinguishable in the report.
- Notes from the batch calls are wrapped in `<notes>` and treated as untrusted too, because they are derived from repository text.
- Writing into an existing folder given as `--output` places `AUTOPSY.md` inside it, rather than failing.

**Verified:**
- `ruff check .`: "All checks passed!" (exit 0), from `%TEMP%\necro_t8_ruff1.txt`.
- `pytest`: "447 passed, 2 skipped in 8.98s" (exit 0), from `%TEMP%\necro_t8_pytest1.txt`. The 2 skips are the existing POSIX-only and symlink tests.
- Marked task 8 and sub-tasks 8.1–8.3 done in `tasks.md`.
- Not verified: a real Groq or Ollama call, real PyPI/npm lookups, or the real embedding model. All tests use fakes and mocked HTTP, as the spec requires.

**Next:** Finish task 9: wire `necromancer autopsy` to `run_autopsy` (9.2) and add its CLI tests (rest of 9.3). Then task 10.

---

## Entry 18: Task 9 finished, `necromancer autopsy` wired to core

**Request:** "wire it" (connect the `autopsy` command to `run_autopsy`)

**Done:**
- `necromancer/core/llm/base.py`: new `UnavailableProvider(reason)`, an `LLMProvider` whose `generate` always raises `LLMUnavailableError(reason)`. Exported from `necromancer.core.llm`.
- `necromancer/cli/main.py`:
  - New factories `get_provider(settings)` and `get_fetch_json()` (returns `default_fetch_json`), next to the existing `get_settings` and `get_embedder`.
  - `autopsy` builds the provider. If that raises `LLMUnavailableError` (for example no `GROQ_API_KEY`), it passes `UnavailableProvider(<reason>)` instead, so the rule-based report is still written and the Summary shows the exact reason.
  - It calls `run_autopsy(workspace, output, provider=, embedder=, fetch_json=, settings=, on_progress=)` and closes the provider afterwards, even on error.
  - Output: `Wrote <path>`, `Overall risk: <level> (score N)` in a level colour, then each score reason. Warnings (summary unavailable, registry unavailable) go to stderr in yellow; the exit code stays 0 because the report was written.
  - Any `NecromancerError` (not a workspace, not indexed) prints `Error: …` in red and exits 1.
- `tests/test_cli.py`: the autouse fakes now also replace `get_provider` (a `FakeProvider`) and `get_fetch_json` (`FakeRegistry`). Replaced the placeholder test with 7 `autopsy` tests: success (report path, Critical rating, reasons, progress, report contents), `--output`, a missing workspace, a workspace without an index, no LLM (provider factory raises a missing-key error: exit 0, warning, `_Summary unavailable` in the file, rule sections present), registry offline (warning), and the provider being closed.
- `tasks.md`: 9.2, 9.3, and task 9 marked done; removed the earlier progress note.

**Decisions:**
- Added `UnavailableProvider` to core instead of putting fallback logic in the CLI. A future GUI can use the same approach, and the user sees the real reason ("GROQ_API_KEY is not set …") instead of a generic message.
- The CLI prints the score reasons rather than counting dependencies itself. The reasons already de-duplicate packages, and counting in the CLI would put logic outside core.

**Verified:**
- `ruff check .`: "All checks passed!" (exit 0), from `%TEMP%\necro_t92_ruff2.txt`.
- `pytest`: "453 passed, 2 skipped in 10.65s" (exit 0), from `%TEMP%\necro_t92_pytest2.txt`. An earlier run in the same turn started while the test file was still being edited, so its result was discarded and the suite was rerun.
- Ran the installed command for real: `necromancer autopsy workspaces\does_not_exist` printed `Error: workspaces\does_not_exist is not a Necromancer workspace (no necromancer.json). Run `necromancer exhume <url>` first.` and exited 1 with no Python traceback.
- Not verified: a real end-to-end run (real GitHub download, real embedding model, real Groq call, real PyPI/npm lookups). That is task 10.3.

**Next:** Task 10: finish the README (10.1), final checks (10.2), and the live smoke test with Groq and Ollama (10.3), which needs a Groq key and model ID in `.env`.

---

## Entry 19: Groq key check before the live test; `.env.example` restored

**Request:** "i have added the api key"

**Done:**
- Checked the loaded settings with a script that prints only yes/no facts about the key, never its value. Result: provider `groq`; `GROQ_API_KEY` is the placeholder `your-groq-api-key-here` (not a `gsk_` key); `NECROMANCER_GROQ_MODEL` is the placeholder `your-groq-model-id`. No real `GROQ_API_KEY` environment variable is set.
- Found that `.env.example` no longer existed. `.env` held exactly the example's placeholder values, so the template had been renamed to `.env` instead of copied.
- Recreated `.env.example` with the same placeholder-only content as in entry 11. `.env` was not read in full, printed, or modified.

**Decisions:**
- Restored `.env.example` without asking, because it's a required committed file (Req 1.7), holds no secrets, and recreating it doesn't touch `.env`.
- Did not start the live smoke test (10.3): with placeholder values, Groq would reject the request and the run wouldn't test anything useful.

**Verified:**
- `list_directory` showed `.env` present and `.env.example` missing before the fix.
- `.env` last modified 2026-11-30 03:25:09. If the key was typed in the editor afterwards, that edit isn't saved to disk yet.

**Problems hit:**
- The key the user added isn't in the `.env` file on disk. Likely causes: the editor tab with `.env` hasn't been saved, or the key went somewhere else.

**Next:** The user saves the real key and a model ID in `.env`; re-run the same check; then run the live smoke test (10.3).

---

## Entry 20: Groq config recheck, key still not on disk

**Request:** "done" (the user reported saving the Groq key and model in `.env`)

**Done:**
- Reran the settings check, printing only yes/no facts and the key length, never the key. Then checked both env files directly.

**Verified:**
- `.env`: last modified 03:25:09 (the check ran at 12:59:35), `GROQ_API_KEY` is still the 22-character placeholder, there's no `gsk_` text anywhere in the file, and `NECROMANCER_GROQ_MODEL` is still `your-groq-model-id`.
- `.env.example`: last modified 12:53:54 (when it was restored in entry 19), placeholders only, no `gsk_` text. So the key was not saved into the committed file.

**Problems hit:**
- The key hasn't reached disk. The `.env` tab is most likely unsaved. The live smoke test (10.3) is still blocked.

**Next:** The user saves `.env`; rerun the check; then run 10.3.

---

## Entry 21: First live run (Groq half of 10.3); detector false positive and two polish fixes

**Request:** "done" (the Groq key and model are saved in `.env`)

**Done:**
- Config check, printing no secret: `.env` saved at 13:02:03, a `gsk_` key (56 characters) loaded, model `openai/gpt-oss-20b`, `.env.example` still placeholder-only.
- Picked `https://github.com/facebookarchive/python-instagram` for the test. Its GitHub page says "This project is not actively maintained", and its README still shows Python 2 code (`print media.caption.text`).
- **Live `exhume`:** downloaded and extracted 55 files into `workspaces/facebookarchive__python-instagram`, downloaded `sentence-transformers/all-MiniLM-L6-v2` from Hugging Face on first use, and indexed 256 chunks. Exit 0.
- **First live `autopsy`:** live PyPI/npm lookups for 10 dependency entries, a Groq summary, and `AUTOPSY.md` written. Result: Critical (score 15) with 12 findings. Exit 0, no warnings.
- **Checked the findings against the source.** 9 of the 12 were false positives: every `.iteritems(` hit was `six.iteritems(kwargs)`, a Python 3-safe helper from the `six` library. The other 3 are real: `raw_input(` twice in `tests.py` (no shim in that file), and `unicode(self)` in `instagram/models.py` line 26. That last one is in the Python 2 branch of a `six.PY3` check; a line-based scanner can't see the branch, and ruff also reports it as F821.
- Fixed `py2-iteritems` in `necromancer/core/autopsy/legacy.py`: the regex now ignores calls on `six.` and `future.utils.` via lookbehinds (`(?<!\bsix)(?<!\butils)`). Added cases to `tests/test_legacy.py`: `six.iteritems/iterkeys/itervalues`, `future.utils.iteritems`, and `from future.utils import iteritems` stay clean. `kwargs.iteritems()`, `mysix.iteritems()`, `data.iterkeys()`, and `obj.utils_map.itervalues()` are still flagged.
- Quieted Hugging Face output in `necromancer/core/llm/embeddings.py`. `load_sentence_transformer` now sets `HF_HUB_DISABLE_SYMLINKS_WARNING=1`, `HF_HUB_DISABLE_PROGRESS_BARS=1`, `HF_HUB_VERBOSITY=error`, and `TRANSFORMERS_VERBOSITY=error` with `os.environ.setdefault` before importing. This removes the symlink warning, the "unauthenticated requests" notice, and the "Loading weights" bar seen in the live run. Added a test that the variables are set and that a value the user already set is kept.
- `pyproject.toml`: added `workspaces` to ruff's `extend-exclude`. After the live exhume, `ruff check .` was linting the downloaded Instagram repo and failing on its code.
- `necromancer/cli/main.py`: the final line of `autopsy` now says `Autopsy report: <path>`, because `Wrote <path>` repeated the last progress line.
- **Second live `autopsy`** after the fixes: High (score 8): 1 dead (python-instagram, no release since 2015), 2 outdated (redis 2.10.3 vs 8.2.0, simplejson 3.6.3 vs 4.3.0), 3 errors. No Hugging Face noise in the output. Exit 0.
- `tasks.md`: added a progress note to 10.3 (Groq half done, Ollama half open).

**Decisions:**
- Fixed the `six.` false positive without asking. It was a clear bug against the rule's intent (flag Python 2-only code), and it changed the demo verdict from High to Critical.
- Left the `unicode(` finding in place. It's a real Python 2 construct, the branch guard can't be seen line by line, and ruff flags it too.
- Didn't change the outdated rule. `httplib2 ==0.9` against latest 0.32.1 shows as "alive", because both majors are 0. For 0.x packages the minor number usually acts as the major, so the rule could treat it that way, but that changes a documented rule in the spec. Raised with the user instead.
- Groq received the Summary context of a public repository. The user chose Groq; Ollama keeps code local.

**Verified:**
- Live: exhume exit 0 (55 files, 256 chunks). Autopsy before the fix: Critical 15, 12 findings. After: High 8, 3 findings, clean output. Both exit 0, from `%TEMP%\necro_live_exhume.txt`, `necro_live_autopsy.txt`, and `necro_live_autopsy2.txt`.
- The Summary read well: it named `InstagramAPI`, the OAuth helpers, the Bottle sample app, the dependencies, and the unmaintained status, without inventing features.
- Scanned all 62 files under `workspaces/` for the Groq key: no file contains it.
- `ruff check .`: "All checks passed!" (exit 0). `pytest`: "463 passed, 2 skipped in 9.94s" (exit 0), from `%TEMP%\necro_fix3_*.txt`.
- Ollama 0.40.19 is installed. Running `ollama list` to check for models started the Ollama app and its local server (seen in its log output); the model list wasn't captured.

**Problems hit:**
- The detector false positive, the ruff-linting-workspaces failure, and the Hugging Face noise, all fixed above.
- `ollama list` has a side effect on this machine: it launches the Ollama desktop app and server.

**Next:** The Ollama half of 10.3 (needs `ollama pull llama3.2`, about 2 GB, if not already pulled), the README (10.1), and final checks (10.2). Also the open question about 0.x versions.

---

## Entry 22: Ollama check: installed and running, no models pulled

**Request:** "i already have ollama"

**Done:**
- Queried the local Ollama server (`GET http://localhost:11434/api/tags`, read-only) to see which models are installed.

**Verified:**
- The Ollama server answered `HTTP 200` with an empty model list. Ollama is installed and running, but no model is pulled, including `llama3.2`, the configured default for `NECROMANCER_OLLAMA_MODEL`.

**Problems hit:**
- The foreground shell stopped running commands after entry 21's `ollama list`, which launched the Ollama desktop app and server from that terminal. Even `Out-File` of a date string produced no file. A `run_in_background` command also left no output file. A managed process (`control_pwsh_process` with `get_process_output`) worked and returned the result directly.

**Next:** The user decides whether to pull a model for the Ollama half of 10.3: `llama3.2` (default, about 2 GB) or `llama3.2:1b` (smaller, set via `NECROMANCER_OLLAMA_MODEL`).

---

## Entry 23: Task 10.3 finished: Ollama run and live no-key run

**Request:** "now run it" (after the user pulled `llama3.2`)

**Done:**
- Confirmed through Ollama's local `/api/tags`: `llama3.2:latest`, 2.02 GB, is installed.
- **Ollama run:** `NECROMANCER_PROVIDER=ollama` set only in that terminal (real environment variables override `.env`, so `.env` stayed on Groq). Output to `workspaces/facebookarchive__python-instagram/AUTOPSY-ollama.md`. Result: High (score 8), the same rule-based sections as the Groq run, a summary written locally by `llama3.2`, no warning, exit 0.
- **No-key run, first attempt:** set `$env:GROQ_API_KEY = ''` in the terminal. In PowerShell, assigning an empty string deletes the environment variable, so the key from `.env` was used and Groq wrote the summary. That was a mistake in the test setup, not in Necromancer.
- **No-key run, second attempt:** ran from `workspaces/`, which has no `.env`, with no `GROQ_API_KEY` in the environment. Output: `Warning: Summary unavailable: GROQ_API_KEY is not set. Copy .env.example to .env and add your key, or set NECROMANCER_PROVIDER=ollama to work offline.` Exit 0, and `AUTOPSY-nokey.md` still has the dependency table and the High (score 8) risk section.
- `tasks.md`: marked 10.3 done.

**Verified:**
- Ollama summary: mostly accurate, but it names the main package `python_instagram`; the real package is `instagram`, which the Groq summary got right. This is the kind of mistake the report's "check it before relying on it" note is for.
- Groq and Ollama give identical rule-based results: 1 dead, 2 outdated, 3 errors, High 8. Only the Summary differs, as designed.
- `AUTOPSY-nokey.md` contains `_Summary unavailable: GROQ_API_KEY is not set`, the `python-instagram` dependency row, and `**High** (score 8)`.
- Scanned all 64 files under `workspaces/` for the Groq key: none contain it.

**Problems hit:**
- The foreground shell is still blocked (entry 22). All commands this turn ran through managed processes (`control_pwsh_process` plus `get_process_output`).
- The PowerShell empty-string behavior above. Running from a folder without `.env` is the reliable way to simulate a missing key.

**Next:** README (10.1) and final checks (10.2). The open question about 0.x version handling is still unanswered.

---

## Entry 24: README completed (10.1); final checks (10.2); spec finished

**Request:** "yes write a readme"

**Done:**
- Rewrote `README.md`. Removed the old "Status: early scaffolding" note.
- **Demo walkthrough:** the real `exhume` and `autopsy` output from the `facebookarchive/python-instagram` runs (entries 21 and 23).
- **Example report excerpt:** trimmed from the real Groq `AUTOPSY.md` and labeled as trimmed.
- **Setup:** install; provider setup (copy `.env.example` rather than renaming it, save `.env`); Groq (free key, model ID required, `openai/gpt-oss-20b` suggested, Free-plan rate limits and the retry behavior); Ollama (`ollama pull llama3.2`, a per-session override, and the `python_instagram` mistake from the demo as a caution); embeddings.
- **Privacy:** what goes to Groq, Ollama staying local, every other network call, the untrusted-content handling, the API key, and that nothing is executed.
- **Usage:** usage and an options table, the workspace layout, exit codes.
- **How the report is built:** the 6 status rules, the 12 legacy rules table, the risk formula and levels, the summary batching and fallback.
- **Known limits:** Python only, line-based detection (the `unicode` example), 0.x versions, finished libraries, GitHub public only, Windows file names, LLM errors.
- **Troubleshooting:** a table, plus the PowerShell empty-variable gotcha.
- **Reference:** the configuration table, and development notes (tests, architecture rule, layout).
- `tasks.md`: marked 10.1, 10.2, and task 10 done. No unchecked tasks remain.

**Decisions:**
- Built the walkthrough and excerpt from real output instead of invented examples. Each known limit is backed by something seen in the live run.
- Documented the 0.x version gap as a known limit. The rule itself is unchanged, pending the user's decision.

**Verified:**
- Checked every message in the troubleshooting table against the code: `Groq rejected the API key`, `Model '…' is not installed in Ollama`, `Ollama is not running at …`, `… has not been indexed`, `Workspace … already exists. Use --force …`. All match.
- Checked README claims against the code: retry wait capped at 30 s (`RetryPolicy.max_delay`), 12 retrieved chunks (`DEFAULT_TOP_K`), the 0–2/3–7/8–14/15+ thresholds, and the default branch zip (`codeload …/zip/HEAD`).
- `ruff check .`: "All checks passed!" (exit 0). `pytest`: "463 passed, 2 skipped in 12.57s" (exit 0). The 2 skips are the POSIX-only colon test and the symlink test (no symlink permission on this machine). Run through a managed process, because the foreground shell is still blocked (entry 22).

**Next:** The spec is complete. Open items for the user: the 0.x outdated rule, and the resurrect and GUI specs that were out of scope here.

---

## Entry 25: Start-up banner from `logo.txt`

**Request:** "refer to the logo file and give the ascii art whenever someone starts necromancer"

**Done:**
- Read `logo.txt` (user-provided): the `#` art plus a framed "N E C R O M A N C E R / — MAKE THE DEAD RISE —" block. The frame in the file is misaligned: the top and bottom borders are 36 `═` wide and the middle lines are 47 characters, so the right edge doesn't line up.
- New `necromancer/cli/banner.py`:
  - `LOGO_ART` (the art from `logo.txt`, trailing spaces trimmed).
  - `frame_lines(unicode)`, which draws the frame at a fixed inner width of 44 so every line is the same width.
  - `render_banner(unicode)`, which centres the frame under the art.
  - `can_encode(text, stream)` and `print_banner(stream)`, which use the Unicode frame (`╔═║`, `—`) when the stream can encode it and an ASCII frame (`+ = |`, `--`) otherwise.
- `necromancer/cli/main.py`:
  - Replaced `no_args_is_help=True` with an `@app.callback(invoke_without_command=True)`. It prints the banner, and for bare `necromancer` it then prints the help and exits 0.
  - New `banner_enabled()`: shows the banner only if stderr is a terminal and `no_banner` is off. If a setting is invalid, the banner still shows and the command reports the error.
- `necromancer/core/config.py`: new `no_banner: bool = False` setting (`NECROMANCER_NO_BANNER`), so it works from `.env` as well as the environment.
- `README.md`: a banner note in Usage, and the setting in the configuration table. `.env.example`: added `NECROMANCER_NO_BANNER=0`.
- New `tests/test_banner.py` (14 tests): the art matches `logo.txt` line by line, both frames have equal-width lines, the Unicode and ASCII content, the ASCII banner is pure ASCII, the frame is centred, a cp1252 stream gets the ASCII frame, a UTF-8 stream gets Unicode, an unknown codec falls back to ASCII, bare `necromancer` shows the banner before the help (exit 0), commands show it before their output, no banner when output isn't a terminal, the `banner_enabled` rules, and the setting from the environment.

**Decisions:**
- Drew the frame in code instead of copying it, so it lines up. The `#` art is kept exactly as in the file, and a test keeps the two in sync.
- ASCII fallback for streams that can't encode box characters. Redirected output on Windows uses the locale code page (often cp1252), which has no box-drawing characters, and printing them would crash the command.
- The banner only shows in a real terminal, and goes to stderr. Piped output, logs, and `CliRunner` tests stay clean, and command output stays usable in scripts.
- `--help` prints without the banner: Click handles `--help` before the callback runs. Kept that way so help output stays plain.

**Verified:**
- `ruff check .`: "All checks passed!" (exit 0). `pytest`: "477 passed, 2 skipped in 12.00s" (exit 0), with the same 2 skips as before.
- Ran bare `necromancer` for real in a terminal: the full art, the aligned Unicode frame (`╔════…╗`, `║ N E C R O M A N C E R ║`, `║ — MAKE THE DEAD RISE — ║`), then the help panel, exit 0.

**Next:** None for this request.

---

## Entry 26: Test run of the CLI with the banner

**Request:** "test run it"

**Done:**
- In one real terminal (managed process): `pytest tests/test_banner.py`, then `necromancer exhume https://github.com/facebookarchive/python-instagram --force`, then `necromancer autopsy workspaces\facebookarchive__python-instagram`.
- Redirect check: `necromancer autopsy workspaces\nowhere *> file`, then searched the file for the banner and the error.

**Verified:**
- Banner tests: "14 passed in 1.99s". The art in the code still matches `logo.txt`, which was open in the editor.
- `exhume --force`: the banner (full art plus the aligned Unicode frame) printed first, then downloaded 55 files and indexed 256 chunks. `EXHUME_EXIT=0`. The rebuild in the same process worked, so the old Chroma index wasn't locked.
- `autopsy`: the banner first, then live PyPI/npm lookups, the Groq summary (no warning), and `AUTOPSY.md` written: High (score 8), 1 dead, 2 outdated, 3 errors, the same as entries 21 and 23. `AUTOPSY_EXIT=0`.
- Redirected output: exit 1, the error message present, the banner absent. Non-terminal output stays clean and avoids the box-character encoding risk.

**Next:** None for this request.

---

## Entry 27: Coloured start-up banner

**Request:** "can we add colors to the ascii art"

**Done:**
- `necromancer/cli/banner.py`:
  - New `gradient(steps)`: one colour per art line, blended from ectoplasm green `#39ff14` at the top to purple `#8a2be2` at the bottom.
  - New `styled_banner(unicode)`: returns Rich `Text`. Each art line is bold in its gradient colour, the frame border is bold purple, the title is bold green, and the tagline is italic light purple.
  - `print_banner(stream, **console_options)` now prints through a Rich `Console(file=stream, highlight=False, soft_wrap=True)`. The ASCII-frame fallback is unchanged.
  - The `#` art and the frame text are unchanged; only colour was added.
- `pyproject.toml`: added `rich>=13.0` as a direct dependency. It was already installed through Typer; now that the code imports it, the dependency is declared.
- `tests/test_banner.py`: 7 new tests:
  - The gradient endpoints, the number of distinct colours, and the 1- and 2-step cases.
  - The styled text matches the plain banner character for character.
  - Each art line gets its gradient colour.
  - Truecolour escape codes are written when a colour terminal is forced.
  - No escape codes when the stream isn't a terminal.
  - `NO_COLOR` is respected.

**Decisions:**
- Rich instead of hand-written ANSI codes. Rich picks the colour depth the terminal supports, enables colour on Windows consoles, and leaves colour out when the stream isn't a terminal or `NO_COLOR` is set.

**Verified:**
- `ruff check .`: "All checks passed!" (exit 0). `pytest`: "484 passed, 2 skipped in 13.25s" (exit 0), with the same 2 skips as before.
- In a real terminal on this machine, Rich reported `stderr is terminal: True | rich color system: truecolor | legacy windows console: False`. The banner then printed before the command's error, and the command exited 1 as expected.
- The colours themselves can't be seen in the captured process output, which strips escape codes. The truecolour escape codes are confirmed by the test above, not by eye.

**Next:** None for this request.

---

## Entry 28: Octal-rule false positive fixed; Groq project limits explained

**Request:** The user shared a screenshot of the `jina-ai/serve` autopsy, which showed the coloured banner rendering and a Critical (18) rating, then a screenshot of their Groq "Project Limits" page.

**Done:**
- Checked the `jina-ai/serve` report. All 10 "Python 2 errors" were `py2-octal` false positives: the old regex `\b0[0-7]+\b` matched the `01` in decimals such as `asyncio.sleep(0.01)` (`jina/orchestrate/pods/container.py:290`) and `time.sleep(0.001)` (`tests/unit/test_progress_bar.py:17`).
- `necromancer/core/autopsy/legacy.py`: changed `py2-octal` to `(?<![\w.])0[0-7]*[1-7][0-7]*(?![\w.])`. It no longer matches digits after or before a `.` or a word character, which covers decimals, exponents (`1e05`), hex (`0x01`), imaginary numbers (`05j`), and names. It also no longer matches all-zero literals like `00`, which are valid in Python 3.
- `tests/test_legacy.py`: added 10 lines that must not be flagged (`asyncio.sleep(0.01)`, `time.sleep(0.001)`, `0.05`, `01.5`, `1e05`, `0x01`, `05j`, `00`, `items[0]`, `version_01`) and 5 that must be flagged (`0755`, `os.chmod(path, 0644)`, `-05`, `(0700, 0600)`, `f(007)`).
- Groq screenshot: the project's `openai/gpt-oss-20b` limits are overridden below the organization's. Tokens per minute is 7K of 8K. Tokens per day is 40K of 200K, which allows only a few autopsies a day. Recommended **Reset** to inherit the organization limits.

**Verified:**
- `ruff check .`: "All checks passed!" (exit 0). `pytest`: "499 passed, 2 skipped in 10.76s" (exit 0). The fixture's real `0755` marker is still flagged.
- Ran `scan_repo` directly (no LLM call, so no Groq tokens used): `jina-ai/serve` has 0 findings, down from 10. `facebookarchive/python-instagram` still has 3 (`py2-raw-input`, `py2-unicode`), the same as entry 21.
- Not re-run: a full `autopsy` of `jina-ai/serve`, to save Groq tokens. With 0 findings its score should drop from 18 (Critical) to 8 (High): 2 dead dependencies (+6) and 2 outdated (+2).

**Problems hit:**
- The user interrupted the previous turn after the octal fix was written but before it was tested. It was tested in this turn.
- The Groq HTTP 413 auto-retry from the earlier exchange is still not implemented.

**Next:** Ask whether to add the 413 auto-retry. Raising the project limit to 7K per minute makes it less likely, but any account at or near 4K would still hit it.

---

## Entry 29: jina-ai/serve re-run; Groq daily quota diagnosed; retry and error-message fixes

**Request:** "re run on jina-ai"

**Done:**
- Re-ran `necromancer autopsy workspaces\jina-ai__serve` after the octal fix (entry 28).
- `necromancer/core/llm/groq.py`: the HTTP 429 error now includes Groq's own message after the attempt count, so the user can see which limit was hit (per minute or per day). Changed "Try again in a minute" to "Try again later".
- `necromancer/core/llm/retry.py`: if a retryable response's `Retry-After` is longer than `max_delay` (30 s), `RetryPolicy.call` now returns it at once instead of sleeping and retrying. Updated the docstring.
- Tests:
  - `tests/test_llm.py`: new `test_groq_rate_limit_message_says_which_limit`.
  - `tests/test_retry.py`: replaced `test_retry_after_capped_at_max_delay` with `test_retry_after_equal_to_max_delay_is_honoured` (30 s is still waited) and `test_retry_after_longer_than_max_delay_gives_up_at_once` (6,406 s gives 1 call and no sleep).

**Decisions:**
- Give up immediately on a `Retry-After` longer than 30 s. In this run, a daily quota asking for 1h46m caused 5 attempts over about 2 minutes that could never succeed. The report is still written with the summary marked unavailable, as before.

**Verified:**
- First re-run: High (score 8) with 2 dead (+6) and 2 outdated (+2), down from Critical (18). The 10 octal false positives are gone, as predicted in entry 28. The summary was unavailable with "Groq rate limit reached (HTTP 429) after 5 attempts" and no further detail. Exit 0.
- Second re-run, with Groq's message included: `Rate limit reached for project … on tokens per day (TPD): Limit 40000, Used 39349, Requested 3617. Please try again in 1h46m46.56s`. This confirms the project's daily cap (40K, set below the organization's 200K) was used up by today's runs. Same High (8) result, exit 0.
- `ruff check .`: "All checks passed!" (exit 0). `pytest`: "501 passed, 2 skipped in 10.88s" (exit 0).
- Not verified: a successful summary for `jina-ai/serve`. It needs the quota to reset (about 1h46m) or the user to raise the project limit in the Groq console.

**Problems hit:**
- The Groq daily quota above. Workarounds: click Reset on the project's `openai/gpt-oss-20b` limits (inherits 200K per day), wait for the reset, or use `NECROMANCER_PROVIDER=ollama`.

**Next:** The user raises the Groq project limit or uses Ollama. The 413 auto-retry is still open.

---

## Entry 30: Groq usage log analysis; retry regression from entry 29 fixed

**Request:** The user attached a one-day Groq request log export (`groq-logs-Default-Project-1d-2026-11-30-10-33-32`), with no question.

**Done:**
- Analyzed the log:
  - **Each autopsy makes 3 calls.** The instagram run shows about 3,467, then 1,499, then about 1,150 input tokens: two "notes" batches and a "combine" call. That's about 6.1K input plus 0.8K output per autopsy, against about 3.5K for one call.
  - **Every run hits per-minute 429s.** They come between the 3 calls (`Retry-After` 19–23 s), which is why autopsies took 45–75 s while Groq answers each call in under 1 s.
  - **The daily quota.** Successful calls total about 39.5K input tokens, matching "Used 39,349–39,490" in the TPD 429s.
  - **Wasted retries.** The last two runs made 10 rejected TPD calls about 30 s apart, which is the waste entry 29 removed.
  - **The 413.** It came from the period when the per-minute limit was 4,000 ("Limit 4000, Requested 4154"). Later 429s show a per-minute limit of 7,000.
- **Regression found and fixed.** The log contains a per-minute 429 asking `Please try again in 52.8s`. Entry 29 made `RetryPolicy` give up on any `Retry-After` over `max_delay` (30 s), so that per-minute wait, which would have succeeded, would now fail the summary.
- `necromancer/core/llm/retry.py`: new `max_retry_after: float = 90.0`, separate from `max_delay` (30 s, which still caps our own exponential backoff). A `Retry-After` up to 90 s is now waited out in full; above 90 s (daily quotas), the response is returned at once. Validation and the docstring are updated.
- `tests/test_retry.py`: replaced the give-up test with `test_per_minute_retry_after_is_waited_out_in_full` (52.8 s is waited exactly) and `test_retry_after_longer_than_max_retry_after_gives_up_at_once` (6,406 s), and added `test_give_up_threshold_boundary` (90 s waited, 91 s gives up).
- `README.md`: the Groq retry note now says waits up to 90 s are honoured and daily-quota waits are not.

**Decisions:**
- 90 s threshold. A per-minute window can ask for up to about 60 s, so 90 s covers it with margin, while hour-long daily-quota waits still fail fast.
- Didn't change the `NECROMANCER_LLM_MAX_BATCHES` default (3). The log suggests 1 would roughly halve the tokens per autopsy and avoid the per-minute waits, but it trades away how much code the summary sees. Recommended to the user as a `.env` setting first.

**Verified:**
- `ruff check .`: "All checks passed!" (exit 0). `pytest`: "504 passed, 2 skipped in 10.23s" (exit 0).
- Not verified live: that Groq's TPD 429 carries a `Retry-After` header. The early give-up relies on that header; without it, the policy falls back to normal backoff for up to 5 attempts. The messages in the export say "try again in 1h46m", but the export doesn't include headers.

**Next:** The user decides on `NECROMANCER_LLM_MAX_BATCHES=1` and resets the Groq project's daily limit.

---

## Entry 31: Re-check GEMINI_API_KEY in .env

**Request:** Check again whether the Gemini API key is in `.env`.

**Done:**
- Wrote a temporary script `_keycheck.py` that parses `.env` and prints only yes/no facts and the key length, never the value. Ran it through a managed process with output to `keycheck-20261130a.log`, then deleted both files.

**Verified:**
- `.env` saved Mon Nov 30 16:47:43 2026.
- `GEMINI_API_KEY` present: yes. Length 53, no whitespace, does not start with `AIza`.
- `NECROMANCER_GEMINI_MODEL`: not set. `NECROMANCER_PROVIDER`: groq.
- Neither `GEMINI_API_KEY` nor `GOOGLE_API_KEY` is set in the process environment.

**Problems hit:**
- The previous check command (a long `python -c` one-liner) was rejected by Kiro's shell parser. Workaround: a temp script file.
- Unlogged from earlier: `RetryPolicy.attempts_made`, `groq_retry_after` with `parse_wait_text` fallback. Ruff still reports 3 E501 lines (groq.py:143, ollama.py:66, ollama.py:85); pytest passed (516 passed, 2 skipped).

**Next:** Set `NECROMANCER_GEMINI_MODEL`, fix the E501 lines, build `GeminiProvider`, then run the 6-step smoke test.

---

## Entry 32: Gemini key format explained; key exposed in a screenshot

**Request:** User shared a screenshot of the AI Studio "API key details" dialog for "Gemini API Key 2".

**Decisions:**
- The 53-character key that doesn't start with `AIza` is expected: AI Studio now issues "Auth keys" starting with `AQ.`. Sources report they work on the native endpoint with the `x-goog-api-key` header, but fail with the `?key=` query parameter and on OpenAI-compatible endpoints. The planned `GeminiProvider` (httpx, native `generateContent`, `x-goog-api-key` header) fits this. Never pass the key as a query parameter.

**Problems hit:**
- The screenshot shows the full key in plain text, so it is now in the chat history. Recommended deleting the key in AI Studio and creating a new one in `.env` before or after the smoke test. The key value is not recorded here.

**Next:** User sets `NECROMANCER_GEMINI_MODEL` (and rotates the key); then build `GeminiProvider` and run the 6-step smoke test.

---

## Entry 33: Re-run jina-ai/serve autopsy on Groq

**Request:** User removed the Groq limit; re-run the autopsy on jina-ai/serve.

**Done:**
- Ran `necromancer autopsy workspaces\jina-ai__serve` through a managed process, output in `jina-groq-20261130b.log`. Overwrote `workspaces\jina-ai__serve\AUTOPSY.md`.

**Verified:**
- Exit code 0, 23 seconds. 17 dependencies checked.
- Risk High (score 8): 2 dead (sphinx_copybutton, tiny), 2 outdated (sphinx-autodoc-typehints, sphinx-notfound-page), no deprecated usage. Same as the run after the octal fix.
- Summary was written by Groq this time (three paragraphs), so the earlier TPD 429 is gone.

**Next:** Gemini provider and smoke test once the key is rotated and `NECROMANCER_GEMINI_MODEL` is set.

---

## Entry 34: Check remaining Groq limits

**Request:** Check whether Groq still limits usage.

**Done:**
- Temporary script `_limitcheck.py` sent one tiny chat request ("Reply with the word ok", max 20 tokens) to Groq with the configured key and printed only status, `x-ratelimit-*` headers and usage. Output in `groq-limits-20261130c.log`. Script deleted afterwards.

**Verified:**
- Status 200 on `openai/gpt-oss-20b`; request used 96 tokens.
- Requests: limit 1000, remaining 999 (Groq's per-day request limit), reset 1m26.4s.
- Tokens: limit 8000, remaining 7904 (per-minute token limit), reset 720ms.
- Groq's headers don't report the daily token limit, so the remaining daily tokens can't be read this way.

**Next:** Check the Limits page in the Groq console for the daily token figure if needed.

---

## Entry 35: Install git and prepare the GitHub push

**Request:** Push the project to https://github.com/claxey/Necromancer.git.

**Done:**
- Installed Git 2.56.1 with `winget install --id Git.Git` (first attempt was interrupted; second succeeded, EXIT=0).
- Set global git identity: user.name claxey, user.email as given by the user.
- `git init -b main`, added `*.log` to .gitignore so local run logs stay out, staged everything else.
- Commit c74ee58 "Necromancer: exhume-and-autopsy spec, CLI, and tests". Added remote origin.

**Verified:**
- .env not staged; workspaces/ and .venv/ ignored.
- `git grep --cached` for Groq (gsk_), Gemini (AQ.Ab, AIza) key patterns: no matches.

**Problems hit:**
- `git push -u origin main` was cancelled while waiting, most likely on the GitHub sign-in prompt. `git ls-remote origin` shows nothing on GitHub yet.
- Git is not on PATH in already-open terminals until they are restarted.

**Next:** User runs `git push -u origin main` in a new terminal and completes the browser sign-in. This DEVLOG entry is uncommitted; commit it in a follow-up.

---

## Entry 36: Push to GitHub succeeded

**Request:** Push the project to https://github.com/claxey/Necromancer.git (follow-up to entry 35).

**Done:**
- Correction to entry 35: the first `git push -u origin main` did reach GitHub; the earlier `ls-remote` check printed nothing, but `origin/main` was at c74ee58.
- Pushed 31cd225 (DEVLOG entry 35) with `git push origin main`: c74ee58..31cd225.

**Verified:**
- `git ls-remote origin` shows refs/heads/main at 31cd225; `git status -sb` shows main in sync with origin/main.

**Problems hit:**
- PowerShell reports exit code 1 for git push because git writes progress to stderr; the push itself succeeded.

**Next:** Gemini provider and smoke test; fix the 3 E501 lines.
