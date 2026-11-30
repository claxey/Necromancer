# Requirements: Necromancer, Project Setup, Exhume and Autopsy

## Introduction

Necromancer is a legacy-code resurrection agent for the Kiroween hackathon (Resurrection category). It exhumes dead or abandoned code, performs an autopsy on it, and in a later spec brings it back to life.

This spec covers three things:

- **Project setup**: scaffolding for an empty folder.
- **Exhume**: download a GitHub repository into a local workspace and index it for retrieval (RAG).
- **Autopsy**: analyze the workspace and write a Markdown report.

The goal is a simple, demo-ready tool. When a choice comes up, this spec favors the smaller option that works reliably in a live demo.

### Out of scope
- The resurrect (auto-fix) loop.
- Any GUI.
- Software Heritage and Wayback Machine sources. The `Source` interface must allow them later.
- Private repositories and authentication.

### Technology
- Python 3.11+, Typer, pydantic, pytest, ruff.
- Packaging with `pyproject.toml`. The CLI installs as the `necromancer` command.
- Vector store: Chroma (assumed; see Decisions).
- LLM: Groq (hosted) by default for text generation, with Ollama as an optional offline provider. Both sit behind one provider interface.
- Embeddings: computed locally on CPU with sentence-transformers, whichever LLM provider is selected.

### Glossary
- **Workspace**: a local folder holding one exhumed repository, its metadata, its index, and its report.
- **Source**: a component that fetches code from an origin into a workspace.
- **Chunk**: a piece of a source file stored in the vector store with its metadata.
- **Autopsy report**: the Markdown report produced by `necromancer autopsy`.
- **Finding**: one detected use of deprecated or removed language or API features.
- **LLM provider**: a backend that generates text (Groq or Ollama).
- **Embedder**: a component that turns text into vectors for the index. It always runs locally.
- **Hosted provider**: an LLM provider that runs on a third party's servers (Groq). Code sent to it leaves the user's machine.

### Decisions (assumed defaults, change them during review if needed)
1. **Vector store: Chroma.** It persists to disk and stores metadata itself, so there is less code to write than with FAISS.
2. **Download: GitHub zip archive over HTTPS.** No git install is needed, and nothing in the repository runs.
3. **Embeddings: local sentence-transformers (`all-MiniLM-L6-v2` by default).** It is small enough to run on CPU. Groq is not used for embeddings. Embeddings don't depend on the LLM provider, so switching providers doesn't invalidate an index. The model downloads once from Hugging Face on first use, then runs offline.
4. **Deprecated-usage rules: Python only** for this spec. Dependency parsing still covers `package.json`.
5. **LLM: Groq by default, Ollama optional.** Groq needs no local model and is fast for a live demo. Ollama keeps all code on the user's machine.

---

## Requirements

### Requirement 1: Project scaffolding

**User story:** As a developer starting from an empty folder, I want the project skeleton in place, so that I can install the tool and run tests right away.

#### Acceptance criteria
1. THE project SHALL include a `pyproject.toml` that declares Python 3.11+, the runtime dependencies, dev dependencies (pytest, ruff), and a console script entry point named `necromancer`.
2. THE project SHALL use this package layout: `necromancer/core/sources`, `necromancer/core/index`, `necromancer/core/autopsy`, `necromancer/core/llm`, `necromancer/cli`, and `tests/`.
3. THE project SHALL include a `README.md` stub covering what Necromancer is, how to install it, how to set up the LLM provider (a Groq API key by default, or Ollama for offline use), and how to run both commands. THE README SHALL state that hosted providers such as Groq send repository code to a third party, while Ollama keeps it on the local machine.
4. THE project SHALL include a `.gitignore` covering Python build artifacts, virtual environments, caches, the default workspaces folder, and `.env`.
5. THE project SHALL include ruff configuration in `pyproject.toml`.
6. WHEN a developer runs `pip install -e ".[dev]"`, THE `necromancer --help` command SHALL work.
7. THE project SHALL include a committed `.env.example` that lists every supported setting with placeholder values, including `GROQ_API_KEY`. It SHALL NOT contain a real key.

### Requirement 2: Architecture boundary

**User story:** As a developer, I want all logic in `necromancer/core`, so that a future GUI can reuse it without the CLI.

#### Acceptance criteria
1. THE `necromancer/core` package SHALL contain all fetching, indexing, analysis, LLM, and report logic.
2. THE `necromancer/cli` package SHALL only parse arguments, call core functions, and print results.
3. THE `necromancer/core` package SHALL NOT import Typer or anything from `necromancer/cli`.
4. Core functions SHALL take and return pydantic models or plain Python types.

### Requirement 3: Exhume a GitHub repository

**User story:** As a user, I want to give Necromancer a GitHub URL and get the code in a local folder, so that I can analyze it.

#### Acceptance criteria
1. WHEN the user runs `necromancer exhume <github-url>` with a public repository URL, THE system SHALL download the repository into a new workspace folder.
2. THE system SHALL accept `https://github.com/<owner>/<repo>`, with or without a trailing `.git` or `/`.
3. THE system SHALL create the workspace at `./workspaces/<owner>__<repo>` by default, or at the path given by `--dest`.
4. IF the URL is not a valid GitHub repository URL, THEN THE system SHALL exit non-zero with a clear message and create no files.
5. IF the repository is not found or the network fails, THEN THE system SHALL exit non-zero with a clear message and remove any partial workspace.
6. IF the workspace folder already exists and is not empty, THEN THE system SHALL refuse to continue unless the user passes `--force`.
7. THE system SHALL save workspace metadata (source type, URL, fetch time) as a JSON file in the workspace.
8. THE system SHALL reject archive entries that would write outside the workspace (path traversal).
9. THE system SHALL NOT execute any code from the downloaded repository.
10. WHEN the download finishes, THE system SHALL index the workspace (Requirement 5) unless the user passes `--no-index`, and SHALL print the workspace path and file count.

### Requirement 4: Pluggable Source interface

**User story:** As a maintainer, I want fetching behind an interface, so that Software Heritage and the Wayback Machine can be added later without changing callers.

#### Acceptance criteria
1. THE system SHALL define a `Source` interface in `necromancer/core/sources` with a method that fetches a reference into a destination folder and returns a pydantic result.
2. THE system SHALL provide a `GitHubSource` implementation.
3. THE system SHALL choose the `Source` for a given reference through a simple registry, so adding a source does not change the exhume code.
4. THE `GitHubSource` SHALL allow its HTTP download to be replaced in tests, so tests need no network.

### Requirement 5: Chunk and index

**User story:** As a user, I want the code indexed locally, so that the autopsy can retrieve relevant code for the LLM.

#### Acceptance criteria
1. THE system SHALL split text source files into chunks by line count with overlap, using documented defaults.
2. THE system SHALL skip binary files, very large files, and folders such as `.git`, `node_modules`, `venv`, `.venv`, `dist`, and `build`.
3. EACH chunk SHALL store its relative file path, start line, and end line.
4. THE system SHALL create embeddings locally through the `Embedder` interface (Requirement 6.7), in batches, and store chunks in a Chroma collection persisted inside the workspace.
5. THE system SHALL provide a query function that returns the top-k matching chunks with their metadata.
6. WHEN indexing runs again on the same workspace, THE system SHALL replace the old index instead of adding duplicates.
7. IF the embedding model cannot be loaded (for example, the first-time download fails), THEN THE system SHALL keep the downloaded files, report that indexing failed, and let the user retry.

### Requirement 6: LLM provider interface

**User story:** As a developer, I want the LLM behind an interface, so that I can switch between Groq and a local Ollama model, or add another backend.

#### Acceptance criteria
1. THE system SHALL define an `LLMProvider` interface in `necromancer/core/llm` with a `generate` operation. Embedding is a separate interface (criterion 7).
2. THE system SHALL provide a `GroqProvider` as the default and an `OllamaProvider` as an optional offline provider. Both SHALL implement `LLMProvider` and be used only for text generation.
3. THE system SHALL select the provider from the `provider` setting (`"groq"` or `"ollama"`, default `"groq"`). The Groq model name, the Ollama model name, and the Ollama host SHALL be configurable settings. THE Groq model name SHALL come only from configuration and SHALL NOT be hard-coded.
4. IF the selected provider cannot be used, THEN THE system SHALL show an error that names the fix. Examples: `GROQ_API_KEY` is missing or rejected, the Groq model is not set, Ollama is not running, or an Ollama model is missing (`ollama pull <model>`).
5. THE system SHALL provide a fake LLM provider and a fake embedder with deterministic output for tests.
6. THE system SHALL read the Groq API key from the `GROQ_API_KEY` environment variable, loading a `.env` file in the working directory if one exists. Variables already set in the environment SHALL take precedence over `.env`. THE key SHALL NOT be logged, printed, or written to the workspace or the report.
7. THE system SHALL define an `Embedder` interface with an `embed` operation and provide a default implementation that runs a small sentence-transformers model locally on CPU. THE embedding model name SHALL be configurable.
8. WHEN a provider request fails with a rate-limit error (HTTP 429) or a transient error (HTTP 500, 502, 503, 504, a timeout, or a dropped connection), THE system SHALL retry with exponential backoff and jitter, up to a configurable number of attempts. It SHALL wait at least as long as a `Retry-After` header asks. Other errors SHALL NOT be retried.
9. THE system SHALL keep each LLM request within a configurable input-size budget. WHEN the retrieved chunks exceed the budget, THE system SHALL split them into batches that each fit, up to a configurable maximum number of batches, and combine the batch results.

### Requirement 7: Autopsy report

**User story:** As a user, I want a Markdown report on the code's condition, so that I can judge whether it is worth resurrecting.

#### Acceptance criteria
1. WHEN the user runs `necromancer autopsy <workspace>`, THE system SHALL write `AUTOPSY.md` in the workspace, or to the path given by `--output`.
2. THE report SHALL have a header (project name, source URL, generation time) and these sections: Summary, Dependencies, Deprecated and Removed Usage, Overall Risk.
3. THE Summary SHALL describe what the project does. The LLM SHALL write it from the README, manifest files, and chunks retrieved from the index.
4. THE system SHALL parse dependencies from `requirements*.txt`, `setup.py`, `pyproject.toml`, and `package.json`.
5. THE Dependencies section SHALL list each dependency with its name, declared version, manifest file, and a status of `alive`, `outdated`, `dead`, or `unknown`.
6. THE system SHALL decide dependency status from PyPI and npm metadata using documented rules: `dead` if the package is missing, deprecated, or has had no release in a set number of years; `outdated` if the declared version is older than the latest major version; otherwise `alive`.
7. IF a registry lookup fails, THEN THE system SHALL mark that dependency `unknown` and still finish the report.
8. THE system SHALL detect at least these Python 2 patterns: `print` statements, `except X, e`, `raw_input`, `xrange`, `unicode`, `basestring`, `.iteritems()`, `.has_key()`, and imports of removed modules such as `urllib2`, `ConfigParser`, and `cPickle`.
9. THE Deprecated and Removed Usage section SHALL list each finding with file path, line number, the pattern found, and a suggested modern replacement.
10. Dependency status and deprecated-usage detection SHALL be rule-based and SHALL NOT depend on the LLM.
11. THE Overall Risk section SHALL give a rating of `Low`, `Medium`, `High`, or `Critical` with the reasons behind it.
12. THE risk rating SHALL come from a documented scoring function over dependency statuses and finding counts. The LLM SHALL NOT set the rating.
13. IF the workspace has no index, THEN THE system SHALL exit non-zero and tell the user to run `necromancer exhume` first.
14. IF the LLM is unavailable, including after retries are used up, THEN THE system SHALL still write the report with the rule-based sections, mark the Summary as unavailable, and print a warning.
15. THE system SHALL build the report as a pydantic model before rendering it to Markdown, so a GUI can reuse the data.
16. THE system SHALL treat repository text sent to the LLM as data and SHALL NOT follow instructions found in it.

### Requirement 8: CLI

**User story:** As a user, I want two simple commands, so that I can run the workflow from a terminal during a demo.

#### Acceptance criteria
1. THE CLI SHALL be built with Typer and expose `necromancer exhume <github-url>` and `necromancer autopsy <workspace>`.
2. THE `exhume` command SHALL support `--dest`, `--force`, and `--no-index`.
3. THE `autopsy` command SHALL support `--output`.
4. THE CLI SHALL show progress messages for download, indexing, and analysis.
5. THE CLI SHALL exit 0 on success and non-zero on failure, and SHALL print readable errors instead of stack traces for expected failures.

### Requirement 9: Tests and fixture repo

**User story:** As a developer, I want offline tests against a known-bad fixture repo, so that I can trust the results and the demo.

#### Acceptance criteria
1. THE project SHALL include a fixture repo under `tests/fixtures/` with a README, Python 2 code covering the patterns in Requirement 7.8, and a `requirements.txt` with at least one outdated and one dead dependency.
2. THE tests SHALL cover URL parsing, `GitHubSource` with a fake download, chunking, indexing and querying, dependency parsing, status rules, deprecated-usage detection, risk scoring, and report rendering.
3. THE tests SHALL include CLI tests for both commands using Typer's `CliRunner`, with at least one failure case each.
4. ALL tests SHALL run offline, using the fake LLM provider, the fake embedder, and stubbed registry responses. Groq and Ollama SHALL be tested only against mocked HTTP transports, and the sentence-transformers embedder only with an injected model.
5. THE tests SHALL include a check that `necromancer/core` does not import Typer or `necromancer/cli`.
6. `ruff check .` and `pytest` SHALL both pass.
7. THE test suite SHALL block real network connections, so any accidental network call fails the test instead of reaching Groq, Ollama, or any other service.
