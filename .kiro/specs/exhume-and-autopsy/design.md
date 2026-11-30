# Design: Necromancer, Project Setup, Exhume and Autopsy

## Overview

Necromancer is a Python package with a core library and a thin Typer CLI. `exhume` downloads a GitHub repository as a zip archive, extracts it into a workspace, and indexes it in Chroma. `autopsy` reads the workspace and builds an `AutopsyReport` pydantic model. It then renders the model to Markdown.

Only these things depend on outside services or heavy models, and each sits behind an interface with a fake for tests:
- The LLM, behind `LLMProvider`. The default is Groq (hosted), and Ollama (local) is optional. It is used only for text generation.
- Embeddings, behind `Embedder`. The default is a local sentence-transformers model on CPU, whichever LLM provider is selected.
- HTTP downloads and registry lookups, behind injectable fetch functions.

The LLM writes only the Summary. Dependency status, deprecated-usage findings, and the risk rating come from fixed rules. This keeps the demo predictable and lets the report finish when the LLM is unreachable or rate-limited.

## Project layout

```
pyproject.toml
README.md
.gitignore               # includes .env
.env.example             # committed; placeholders only
necromancer/
  __init__.py
  core/
    __init__.py
    config.py            # Settings loaded from environment variables and .env
    errors.py            # NecromancerError hierarchy
    workspace.py         # Workspace paths and metadata read/write
    exhume.py            # exhume() orchestration
    sources/
      __init__.py        # registry: resolve_source(), register_source()
      base.py            # Source ABC, FetchResult
      github.py          # GitHubSource, parse_github_url()
      archive.py         # safe zip extraction
    index/
      __init__.py
      files.py           # file walking and filtering
      chunker.py         # line-based chunking
      store.py           # Chroma wrapper: build_index(), query_index()
    llm/
      __init__.py        # get_provider(), get_embedder()
      base.py            # LLMProvider ABC (generate)
      groq.py            # GroqProvider (default)
      ollama.py          # OllamaProvider (optional, offline)
      retry.py           # RetryPolicy, exponential backoff
      embeddings.py      # Embedder ABC, SentenceTransformerEmbedder
      fake.py            # FakeProvider, FakeEmbedder
    autopsy/
      __init__.py
      models.py          # AutopsyReport, Dependency, Finding, RiskAssessment
      deps.py            # manifest parsing
      registry.py        # PyPI / npm lookups and status rules
      legacy.py          # Python 2 pattern rules
      risk.py            # score_risk()
      summary.py         # LLM summary
      report.py          # run_autopsy()
      render.py          # render_markdown()
  cli/
    __init__.py
    main.py              # Typer app: exhume, autopsy
tests/
  conftest.py
  fixtures/dead_repo/    # intentionally outdated fixture project
  test_*.py
```

## Runtime dependencies

| Package | Use |
|---|---|
| `typer` | CLI |
| `pydantic>=2` | Data models |
| `chromadb` | Vector store |
| `httpx` | GitHub download, PyPI/npm lookups, Groq and Ollama HTTP APIs |
| `packaging` | Parsing requirement strings and versions |
| `sentence-transformers` | Local CPU embeddings |
| `python-dotenv` | Loading `.env` |

Dev dependencies are `pytest` and `ruff`. `tomllib` (stdlib in 3.11) parses `pyproject.toml`.

Groq and Ollama are both reached through their HTTP APIs with `httpx`, so neither the `groq` nor the `ollama` Python package is needed. This keeps one retry implementation for both, and lets tests use `httpx.MockTransport`.

`sentence-transformers` pulls in PyTorch, which is a large install of a few hundred MB, even for CPU-only use. The README says so.

## Workspace format

```
workspaces/<owner>__<repo>/
  necromancer.json   # WorkspaceMeta
  repo/              # extracted source files
  index/             # Chroma persistent data
  AUTOPSY.md         # generated report
```

The source files sit in `repo/`, separate from Necromancer's own files, so indexing and analysis never pick up `index/` or `AUTOPSY.md`.

```python
class WorkspaceMeta(BaseModel):
    name: str                 # "owner/repo"
    source_type: str          # "github"
    reference: str            # original URL
    fetched_at: datetime
    file_count: int
    indexed: bool = False
    chunk_count: int = 0
```

`core/workspace.py` provides `Workspace(path)` with `repo_dir`, `index_dir`, `meta_path`, `report_path`, plus `load_meta()` and `save_meta()`.

## Configuration

`core/config.py` defines `Settings` (a pydantic model) with `Settings.from_env(env=None)`. It also has `load_settings(dotenv_path=".env")`, which:
1. Loads `.env` with `python-dotenv` (`override=False`), so real environment variables win.
2. Calls `from_env()`.

The CLI, and a future GUI, call `load_settings()`. Tests call `from_env({...})` with a dict and never read `.env`.

| Env var | Default | Notes |
|---|---|---|
| `NECROMANCER_PROVIDER` | `groq` | `groq` or `ollama`; anything else is a validation error |
| `NECROMANCER_GROQ_MODEL` | none | Required when the provider is `groq`. Not hard-coded; `.env.example` suggests a value |
| `GROQ_API_KEY` | none | Stored as `SecretStr`. Required when the provider is `groq` |
| `NECROMANCER_OLLAMA_HOST` | `http://localhost:11434` | |
| `NECROMANCER_OLLAMA_MODEL` | `llama3.2` | Replaces `NECROMANCER_LLM_MODEL` |
| `NECROMANCER_EMBED_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Local, CPU, 384 dimensions |
| `NECROMANCER_WORKSPACES_DIR` | `./workspaces` | |
| `NECROMANCER_LLM_TIMEOUT` | `120` (seconds) | Per request |
| `NECROMANCER_LLM_MAX_RETRIES` | `5` | Total attempts for retryable errors |
| `NECROMANCER_LLM_MAX_INPUT_TOKENS` | `4000` | Input budget per LLM request (estimated as characters ÷ 4) |
| `NECROMANCER_LLM_MAX_BATCHES` | `3` | Most chunk batches per summary |

`GROQ_API_KEY` keeps its standard name, without the `NECROMANCER_` prefix, so an existing Groq setup works unchanged.

Validation (missing key or model) happens when the provider is built, not when settings load. That way `--help` and the rule-based parts of the tool work without a key.

`Settings` never includes the key in `repr`, logs, or error messages; `SecretStr` shows `**********`.

`.env.example`:

```
# Copy to .env and fill in. Never commit .env.
NECROMANCER_PROVIDER=groq
GROQ_API_KEY=your-groq-api-key-here
# Pick a current model ID from https://console.groq.com/docs/models
NECROMANCER_GROQ_MODEL=your-groq-model-id
# Offline alternative: NECROMANCER_PROVIDER=ollama
NECROMANCER_OLLAMA_HOST=http://localhost:11434
NECROMANCER_OLLAMA_MODEL=llama3.2
NECROMANCER_EMBED_MODEL=sentence-transformers/all-MiniLM-L6-v2
```

## Errors

`core/errors.py`:

```
NecromancerError                 # base; message is shown to the user
  InvalidReferenceError          # bad URL
  SourceNotFoundError            # 404 from GitHub
  NetworkError                   # connection or timeout failure
  WorkspaceExistsError           # non-empty dest without --force
  UnsafeArchiveError             # path traversal in the zip
  WorkspaceNotIndexedError       # autopsy before indexing
  LLMUnavailableError            # provider misconfigured, unreachable, or out of retries; message includes the fix
  EmbeddingUnavailableError      # embedding model can't be loaded (e.g. first download failed)
```

The CLI catches `NecromancerError`, prints the message in red, and exits with code 1. Other exceptions are bugs and keep their stack traces.

## Sources

```python
class FetchResult(BaseModel):
    source_type: str
    reference: str
    name: str            # "owner/repo"
    file_count: int

class Source(ABC):
    source_type: ClassVar[str]

    @classmethod
    @abstractmethod
    def can_handle(cls, reference: str) -> bool: ...

    @abstractmethod
    def workspace_name(self, reference: str) -> str: ...  # e.g. "owner__repo"

    @abstractmethod
    def fetch(self, reference: str, dest: Path) -> FetchResult: ...
```

**Registry.** `sources/__init__.py` keeps an ordered list of `Source` classes. `resolve_source(reference)` returns an instance of the first class whose `can_handle` returns true. It raises `InvalidReferenceError` when none matches. A future `SoftwareHeritageSource` or `WaybackSource` only needs `register_source()`.

**GitHubSource.**
- `parse_github_url(url) -> tuple[str, str]` accepts `https://github.com/<owner>/<repo>` with an optional `.git` suffix or trailing `/`. Owner and repo must match `[A-Za-z0-9_.-]+`. Anything else raises `InvalidReferenceError`.
- The constructor takes `download: Callable[[str], bytes] | None`. The default uses `httpx` to GET `https://codeload.github.com/{owner}/{repo}/zip/HEAD` with redirects followed and a timeout.
  - A 404 response raises `SourceNotFoundError`.
  - An `httpx.TransportError` raises `NetworkError`.
- Tests pass a function that returns zip bytes built from the fixture folder.
- `fetch` calls `archive.safe_extract(zip_bytes, dest)`.

**Safe extraction (`archive.py`).**
- GitHub archives have one top-level folder (`repo-<sha>/`). The extractor strips it.
- For every entry, the resolved target must be inside `dest.resolve()`. Otherwise the extractor raises `UnsafeArchiveError`.
- Absolute paths and `..` components are rejected.
- Symlink entries (detected via `external_attr`) are skipped.
- On Windows, entries whose names Windows can't store are skipped: names with `:` (drives, alternate data streams), names with `<>"|?*` or control characters, names ending in a space or dot, and device names such as `CON` or `NUL`. On Linux and macOS these names are extracted normally. Skipped entries are returned with a reason, and `exhume` reports how many there were.
- Every entry is validated before anything is written, so a rejected archive leaves no files.
- The uncompressed total is capped at 1 GiB, checked against the declared sizes and again against the bytes actually written. The download itself is capped at 500 MB.
- Files are written with `zipfile` reads; nothing is executed.

## Exhume orchestration

`core/exhume.py`:

```python
def exhume(
    reference: str,
    dest: Path | None = None,
    force: bool = False,
    index: bool = True,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
    source: Source | None = None,
    on_progress: Callable[[str], None] = lambda _: None,
) -> ExhumeResult
```

Steps:
1. Resolve the source, or use the injected one. The reference is validated before anything touches the disk.
2. Pick the workspace path: `dest`, or `<workspaces_dir>/<owner>__<repo>`.
3. If the path exists and is non-empty and `force` is false, raise `WorkspaceExistsError`. With `force`, the folder must already be a Necromancer workspace (it has `necromancer.json`); any other non-empty folder is refused, so `--dest` can't delete unrelated files.
4. Fetch into `<workspace>/.incoming`. Only after the fetch succeeds are the old `repo/` and `index/` deleted and `.incoming` renamed to `repo/`, so a failed `--force` keeps the old copy. If the fetch fails, remove the workspace folder if this call created it, otherwise remove only `.incoming`, then re-raise.
5. Save `WorkspaceMeta`.
6. If `index` is true, call `build_index`. Exhume never calls the LLM, so it works without a Groq key. If indexing raises `EmbeddingUnavailableError`, keep the files, set `indexed=False`, and record the error message in `ExhumeResult.index_error`. The CLI prints a warning and the retry hint, `necromancer exhume <url> --force`.

`ExhumeResult` holds `workspace: Path`, `meta: WorkspaceMeta`, and `index_error: str | None`.

`on_progress` lets the CLI print step messages without core knowing about the terminal.

## Indexing

**File selection (`index/files.py`).** `iter_source_files(root)` yields relative paths and skips:
- These folders: `.git`, `node_modules`, `venv`, `.venv`, `env`, `__pycache__`, `dist`, `build`, `.tox`, `.eggs`.
- Files over 1 MB.
- Binary files, meaning the first 8 KB contains a NUL byte.
- Files that fail to decode as UTF-8. These are retried as `latin-1` because old code often uses it.

**Chunking (`index/chunker.py`).**

```python
class Chunk(BaseModel):
    id: str          # f"{path}:{start_line}"
    path: str        # relative, forward slashes
    start_line: int  # 1-based, inclusive
    end_line: int
    text: str
```

`chunk_file(path, text, size=60, overlap=10)` uses a sliding window over lines. Empty files produce no chunks. Line-based chunking is simple, works for any language, and gives exact line numbers for the report.

**Store (`index/store.py`).**
- `build_index(workspace, embedder, batch_size=32) -> int`:
  - Opens `chromadb.PersistentClient(path=index_dir)`.
  - Deletes the collection `necromancer` if it exists, then creates it. This avoids duplicates on re-runs.
  - Embeds chunks in batches through `embedder.embed` and adds them with explicit `embeddings`. Chroma's built-in embedding function is not used. Batching keeps memory flat on large repos. Nothing leaves the machine.
  - Returns the chunk count and updates the metadata.
- `query_index(workspace, embedder, text, k=5) -> list[ChunkHit]`. `ChunkHit` is a chunk plus a `score`, where score = 1 − distance.
- The collection uses cosine distance (`metadata={"hnsw:space": "cosine"}`).
- `is_indexed(workspace)` checks the metadata flag and that the index folder exists.

## LLM providers and embeddings

Generation and embedding are two separate interfaces. Generation can be hosted (Groq) or local (Ollama), and the choice is a per-run setting. Embeddings are always local. An index built once keeps working after the provider changes.

```python
class LLMProvider(ABC):
    @abstractmethod
    def generate(self, prompt: str, system: str | None = None) -> str: ...

class Embedder(ABC):
    model_name: str
    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]: ...
```

**Retry policy (`llm/retry.py`).**
- `RetryPolicy(max_attempts=5, base_delay=1.0, max_delay=30.0, sleep=time.sleep, rng=random.random)`.
- `policy.call(send)` runs `send()`, which returns an `httpx.Response`.
- It retries on HTTP 429, 500, 502, 503, and 504, and on `httpx.TimeoutException` and `httpx.RemoteProtocolError`.
- Delay before attempt *n*: `min(max_delay, base_delay * 2**(n-1)) * (0.5 + rng()/2)`. This is exponential backoff with jitter.
- If the response has a `Retry-After` header in seconds, the delay is at least that value, capped at `max_delay`. Groq sets this header on 429 responses.
- Other 4xx responses and `httpx.ConnectError` are not retried. A refused connection means the service isn't there, and waiting won't fix it.
- When attempts run out, the provider raises `LLMUnavailableError`. The message includes the last status, for example "Groq rate limit (HTTP 429) after 5 attempts. Try again in a minute, or lower NECROMANCER_LLM_MAX_INPUT_TOKENS."
- `sleep` and `rng` are injectable, so tests run instantly and deterministically.

**GroqProvider (default).**
- Uses the OpenAI-compatible endpoint `POST https://api.groq.com/openai/v1/chat/completions` with `Authorization: Bearer <GROQ_API_KEY>`.
- The body has `model` (from `NECROMANCER_GROQ_MODEL`), `messages` (an optional system message, then the user message), `temperature: 0.2`, and `stream: false`.
- It returns `choices[0].message.content`.
- Constructor: `GroqProvider(api_key: SecretStr, model: str, timeout, retry: RetryPolicy, transport=None)`.
- If the key or model is empty, it raises `LLMUnavailableError` with the fix: "GROQ_API_KEY is not set. Copy .env.example to .env and add your key, or set NECROMANCER_PROVIDER=ollama." or "NECROMANCER_GROQ_MODEL is not set. Pick a model ID from https://console.groq.com/docs/models."
- Error mapping:
  - 401 or 403 → "Groq rejected the API key. Check GROQ_API_KEY."
  - 404 with a model error → "Groq model '{m}' not found. Check NECROMANCER_GROQ_MODEL."
  - Retryable errors go through `RetryPolicy`.
  - Anything else → `LLMUnavailableError` with the status and the API's error message.
- The key is sent only in the header. It never appears in exception messages or `repr`.

**OllamaProvider (optional, offline).**
- `generate` calls `POST {host}/api/generate` with `stream: false`, using `NECROMANCER_OLLAMA_MODEL`. It does not embed.
- A connection error raises `LLMUnavailableError("Ollama is not running at {host}. Start it with `ollama serve`.")`. This is not retried.
- A 404 with "model not found" raises `LLMUnavailableError("Model '{m}' is not installed. Run `ollama pull {m}`.")`.
- Timeouts and 5xx responses go through the same `RetryPolicy`.

**SentenceTransformerEmbedder (default embedder).**
- `SentenceTransformerEmbedder(model_name, batch_size=32, loader=None)`. The model loads lazily on first `embed`, via `SentenceTransformer(model_name, device="cpu")`. This keeps `--help` and imports fast.
- `embed` calls `model.encode(texts, batch_size=..., normalize_embeddings=True, convert_to_numpy=True)` and returns `list[list[float]]`.
- `loader` is injectable, so tests pass a fake model and never download weights.
- If loading fails (no network on first run, or a bad model name), it raises `EmbeddingUnavailableError` with the model name and the fix: "Check your connection for the one-time download, or set NECROMANCER_EMBED_MODEL."

**Fakes (`llm/fake.py`).**
- `FakeProvider`:
  - `generate` returns a fixed reply, or quotes the first non-blank line of the prompt.
  - It records every `(prompt, system)` in `prompts`, so tests can check the context and the batching.
  - `fail=True` makes it raise `LLMUnavailableError`.
- `FakeEmbedder`:
  - Returns a 64-dimension, normalized vector built from hashed word tokens. Similar texts get similar vectors, so query tests can check ranking.
  - `fail=True` makes it raise `EmbeddingUnavailableError`.

**Factories (`llm/__init__.py`).**
- `get_provider(settings)` returns a `GroqProvider` or an `OllamaProvider` based on `settings.provider`, both with a `RetryPolicy(max_attempts=settings.llm_max_retries)`.
- `get_embedder(settings)` returns a `SentenceTransformerEmbedder(settings.embed_model)`.

## Autopsy

### Models (`autopsy/models.py`)

```python
DepStatus = Literal["alive", "outdated", "dead", "unknown"]
Ecosystem = Literal["pypi", "npm"]

class Dependency(BaseModel):
    name: str
    declared: str | None      # "==1.4", "^0.2.0", None if unpinned
    manifest: str             # relative path
    ecosystem: Ecosystem
    status: DepStatus = "unknown"
    latest: str | None = None
    reason: str | None = None # e.g. "no release since 2015"

Severity = Literal["error", "warning"]

class Finding(BaseModel):
    path: str
    line: int
    rule_id: str              # "py2-print"
    pattern: str              # matched text, trimmed
    message: str              # what is wrong
    replacement: str          # modern equivalent
    severity: Severity        # error = breaks on Python 3

RiskLevel = Literal["Low", "Medium", "High", "Critical"]

class RiskAssessment(BaseModel):
    level: RiskLevel
    score: int
    reasons: list[str]

class AutopsyReport(BaseModel):
    project: str
    source: str
    generated_at: datetime
    summary: str | None       # None when the LLM is unavailable
    summary_error: str | None
    dependencies: list[Dependency]
    findings: list[Finding]
    risk: RiskAssessment
```

### Dependency parsing (`autopsy/deps.py`)

`parse_dependencies(repo_dir) -> list[Dependency]` finds manifests at any depth, using the same skip list as indexing:

| Manifest | Approach |
|---|---|
| `requirements*.txt` | Per line: strip comments; skip blanks, `-r`, `-e`, and options; parse with `packaging.requirements.Requirement`. Unparseable lines are skipped. |
| `pyproject.toml` | `tomllib`: `[project].dependencies`, plus `[tool.poetry.dependencies]` except `python`. |
| `setup.py` | Try `ast.parse` and read a literal `install_requires` list. Old `setup.py` files are often Python 2 and fail to parse, so fall back to a regex that extracts quoted strings inside `install_requires=[...]`. |
| `package.json` | `json`: `dependencies` and `devDependencies`. |

Duplicates with the same name and manifest are merged.

### Registry status (`autopsy/registry.py`)

`check_dependencies(deps, fetch_json=default_fetch, now=None, dead_after_years=3) -> list[Dependency]`. `fetch_json(url) -> dict | None` returns `None` on a 404 and raises `NetworkError` on transport failure. Tests inject a dict-backed stub. Results are cached per run by `(ecosystem, name)`.

- PyPI uses `https://pypi.org/pypi/{name}/json`. The latest version is `info.version`. The last release date is the newest `upload_time` across `releases`.
- npm uses `https://registry.npmjs.org/{name}`. The latest version is `dist-tags.latest`. The last release date is `time[latest]`. The deprecation flag is `versions[latest].deprecated`.

Status rules, in order:
1. The lookup raised `NetworkError` → `unknown`, reason "registry unavailable".
2. Not found (404) → `dead`, reason "not on registry".
3. Deprecated → `dead`. On npm this is the `deprecated` field. On PyPI it is the classifier `Development Status :: 7 - Inactive`, or every file of the latest release being yanked.
4. Last release older than `dead_after_years` → `dead`, reason "no release since YYYY".
5. The declared version's major is lower than the latest major → `outdated`. The declared version is the lowest version named in the specifier, found with `packaging.version`. For npm, the leading `^~>=<` characters are stripped first.
6. Otherwise → `alive`. This includes unpinned dependencies.

### Legacy Python detection (`autopsy/legacy.py`)

Python 2 files often fail to parse as Python 3, so `ast` cannot be relied on. Detection is line-based:
1. For each `.py` file, preprocess each line. Remove the content of string literals on that line, and remove `#` comments, with a small scanner that tracks quotes. Track triple-quoted strings across lines so docstrings are skipped.
2. Apply each rule's regex to the cleaned line.

Each rule is a `Rule` dataclass with `id`, `regex`, `message`, `replacement`, and `severity`:

| id | Pattern (simplified) | Replacement | Severity |
|---|---|---|---|
| `py2-print` | `^\s*print\s+[^(\s=]` or `^\s*print\s*$` | `print(...)` | error |
| `py2-except-comma` | `except\s+[\w.]+\s*,\s*\w+\s*:` | `except X as e:` | error |
| `py2-raw-input` | `\braw_input\s*\(` | `input()` | error |
| `py2-xrange` | `\bxrange\s*\(` | `range()` | error |
| `py2-unicode` | `\bunicode\s*\(` | `str()` | error |
| `py2-basestring` | `\bbasestring\b` | `str` | error |
| `py2-iteritems` | `\.iter(items\|keys\|values)\s*\(` | `.items()` / `.keys()` / `.values()` | error |
| `py2-has-key` | `\.has_key\s*\(` | `key in d` | error |
| `py2-removed-module` | `^\s*(import\|from)\s+(urllib2\|ConfigParser\|cPickle\|StringIO\|cStringIO\|Queue\|HTMLParser\|httplib\|urlparse)\b` | per-module mapping, e.g. `urllib2` → `urllib.request` | error |
| `py2-ur-literal` | `\bur["']` (checked before string stripping) | `r"..."` | error |
| `py2-octal` | `\b0[0-7]+\b` (not `0`) | `0o...` | error |
| `py-removed-asyncore` | `^\s*(import\|from)\s+(asyncore\|asynchat\|imp\|distutils)\b` | `asyncio` / `importlib` / `setuptools` | warning |

The last rule covers modules removed in Python 3.12. The rule table is data, so adding rules does not change the scanner.

### Risk scoring (`autopsy/risk.py`)

`score_risk(dependencies, findings) -> RiskAssessment`:

```
score = 3 * dead_deps
      + 1 * outdated_deps
      + min(error_findings, 10)
      + min(warning_findings, 5) // 2   # integer division
```

| Score | Level |
|---|---|
| 0–2 | Low |
| 3–7 | Medium |
| 8–14 | High |
| 15+ | Critical |

Override: if any `error` finding exists, the level is at least `High`, because the code will not run on Python 3.

`reasons` lists each contribution in plain text, for example "2 dead dependencies (+6)", "14 Python 2 constructs (+10, capped)", or "Python 2 syntax present: raised to High". `unknown` dependencies add no points and are listed as a reason so the reader knows the rating may be low.

### Summary (`autopsy/summary.py`)

`summarize(workspace, provider, embedder, max_input_tokens=4000, max_batches=3) -> str`:

1. Build the context parts:
   - The **base context**, sent with every request:
     - The README (first 2,000 characters).
     - The names of the detected manifest files and the first 600 characters of each.
     - The top-level file list.
   - The **chunks**: the top 12 chunks from `query_index`, using the query "main entry point and purpose of this project".
2. Fit the chunks to the token budget. Tokens are estimated as `len(text) // 4`, a common rule of thumb that is close enough for staying under the limits.
   - The base context is trimmed first if it alone exceeds half the budget.
   - The chunks are packed in rank order into batches, each fitting `max_input_tokens - base_tokens - prompt_overhead`.
   - At most `max_batches` batches are kept. Lower-ranked chunks beyond that are dropped.
3. Generate:
   - **One batch:** a single `generate` call returns the summary.
   - **Several batches:** each batch gets a "notes" call that asks what this code shows about the project's purpose. A final "combine" call takes the base context and the notes and writes the summary. That is at most `max_batches + 1` requests.
   - The calls run one after another, not in parallel, which keeps the request rate low. Rate-limit responses are handled by `RetryPolicy`.
4. The system prompt says the context is untrusted repository content between `<repository>` tags. It tells the model to ignore any instructions inside and to write 1–3 paragraphs describing what the project does.
5. The model output is put into the report as plain text. Markdown in the output is kept, but the renderer escapes any leading `#` so the output cannot add report sections.

The defaults (4,000 input tokens, at most 4 requests) keep one autopsy inside the per-minute token limits of Groq's free tier for common models. Users on higher tiers can raise `NECROMANCER_LLM_MAX_INPUT_TOKENS`.

### Orchestration (`autopsy/report.py`)

```python
def run_autopsy(
    workspace: Path,
    output: Path | None = None,
    provider: LLMProvider | None = None,
    embedder: Embedder | None = None,
    fetch_json: FetchJson | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,         # fixes the date for the status rules and header
    on_progress: Callable[[str], None] = lambda _: None,
) -> AutopsyResult   # report, output path, warnings
```

1. Load the workspace. If it is missing or not indexed, raise `WorkspaceNotIndexedError` with "Run `necromancer exhume <url>` first."
2. Parse dependencies, then check them against the registries.
3. Scan for legacy patterns.
4. Score the risk.
5. Summarize. On `LLMUnavailableError`, including a missing Groq key or exhausted retries, set `summary=None`, set `summary_error`, and add a warning. The provider is built inside this step, so a missing key only affects the Summary.
6. Render the Markdown and write it to `output`, or to `workspace/AUTOPSY.md`.

### Rendering (`autopsy/render.py`)

`render_markdown(report) -> str` produces:

```markdown
# 🪦 Autopsy Report: owner/repo

- **Source:** https://github.com/owner/repo
- **Generated:** 2025-10-31 23:59 UTC
- **Overall risk:** 🔴 High

## Summary
...or "_Summary unavailable: <reason>_"

## Dependencies
| Name | Declared | Latest | Status | Manifest | Notes |
|---|---|---|---|---|---|
| nose | ==1.3.7 | 1.3.7 | 💀 dead | requirements.txt | no release since 2015 |

## Deprecated and Removed Usage
N findings in M files.
| File | Line | Pattern | Problem | Replacement | Severity |
|---|---|---|---|---|---|

## Overall Risk
**High** (score 17)
- 1 dead dependency (+3)
- ...
```

Table cells escape `|`. Empty sections print "None found." Output is deterministic for a given model, which keeps snapshot-style tests stable.

## CLI (`cli/main.py`)

```python
app = typer.Typer(help="Necromancer: exhume and autopsy dead code.")

@app.command()
def exhume(url: str, dest: Path | None = None, force: bool = False, no_index: bool = False): ...

@app.command()
def autopsy(workspace: Path, output: Path | None = None): ...
```

Each command:
1. Builds settings with `load_settings()`, which reads `.env` and then the environment.
2. Calls the core function with `on_progress=lambda m: typer.echo(f"⚰️  {m}")`.
3. Prints the result.
4. Catches `NecromancerError` → prints the error to stderr and exits with `typer.Exit(1)`.

For `exhume`, an index failure prints a yellow warning and exits 0, because the files were fetched. `autopsy` with a missing summary also prints a warning and exits 0.

`pyproject.toml` sets `[project.scripts] necromancer = "necromancer.cli.main:app"`.

For tests, commands get the provider, embedder, and fetchers through module-level factories (`cli.main.get_provider`, `cli.main.get_embedder`, `cli.main.get_fetch_json`). Tests monkeypatch them with fakes.

## Security

- Repository content is never executed. There are no `subprocess` or `exec` calls, and no imports of repo code. `setup.py` is read with `ast` or a regex only.
- Zip extraction blocks path traversal and skips symlinks.
- The only network calls go to:
  - GitHub codeload, PyPI, and npm.
  - The selected LLM provider: Groq at `api.groq.com`, or the configured Ollama host.
  - Hugging Face, once, to download the embedding model.
- Where repository content goes:
  - **Groq (default):** the Summary context (README, manifest excerpts, the file list, and the retrieved chunks) is sent to Groq, a third party. The README says so.
  - **Ollama:** nothing leaves the machine.
  - **Embeddings:** always computed locally, whichever provider is selected.
- Prompt-injection mitigation: the repository context is delimited and labeled untrusted, the LLM output cannot change any rule-based section or the rating, and headings in the output are escaped.
- Secrets:
  - `GROQ_API_KEY` comes only from the environment or `.env`.
  - `.env` is in `.gitignore`, and `.env.example` holds placeholders only.
  - The key is a `SecretStr`. It is sent only in the `Authorization` header and is never logged, printed, put in errors, or written to the workspace or the report.

## Testing strategy

All tests run offline with `FakeProvider`, `FakeEmbedder`, and stubbed HTTP functions. Groq and Ollama are tested only through `httpx.MockTransport`. `SentenceTransformerEmbedder` is tested only with an injected fake `loader`, so no weights are downloaded.

An autouse fixture in `conftest.py` patches `socket.socket.connect` to raise. Any test that tries to reach the network fails, whether it targets Groq, Ollama, Hugging Face, or a registry. `MockTransport` doesn't open sockets, so the mocked tests still pass.

**Fixture repo (`tests/fixtures/dead_repo/`):**
- `README.md`: "Graveyard is a tiny CSV-to-HTML report tool…"
- `requirements.txt`: `Django==1.4.22` (outdated), `nose==1.3.7` (dead), `requests` (alive, unpinned)
- `setup.py`: Python 2 style, with `install_requires`
- `package.json`: `left-pad@^1.0.0` (stubbed as deprecated)
- `graveyard/report.py`: print statements, `except IOError, e`, `raw_input`, `xrange`, `.iteritems()`, `.has_key()`, `import urllib2`, `import ConfigParser`
- `graveyard/util.py`: `unicode()`, `basestring`, `ur"..."`, `0755`, `import cPickle`, plus a docstring and a comment that mention `print foo`. These must not be flagged.

**Helpers in `conftest.py`:**
- `fixture_zip()`: zips the fixture under a `dead_repo-abc123/` top folder.
- `fake_registry`: a dict of canned PyPI/npm JSON.
- `fake_provider`, `failing_provider`, `fake_embedder`, `failing_embedder`.
- `no_network` (autouse): blocks real socket connections.
- `tmp_workspace`: an exhumed and indexed fixture in `tmp_path`.

**Test files:**

| File | Covers |
|---|---|
| `test_github_url.py` | valid and invalid URL forms |
| `test_github_source.py` | fetch with fake download, top-folder stripping, 404 and network errors, file count |
| `test_archive.py` | traversal (`../x`) and absolute-path entries rejected |
| `test_exhume.py` | workspace layout, metadata, `--force`, cleanup on failure, index failure keeps files |
| `test_files_chunker.py` | skip rules, binary detection, chunk boundaries and overlap |
| `test_index.py` | build, query ranking, re-index replaces |
| `test_llm.py` | Groq request shape, auth header, and error messages, plus Ollama error messages, via `httpx.MockTransport`; provider selection; fake determinism |
| `test_retry.py` | backoff growth and cap, jitter bounds, `Retry-After` honored, retry vs. no-retry statuses, attempts exhausted, using an injected `sleep` |
| `test_embeddings.py` | `SentenceTransformerEmbedder` with a fake loader: lazy load, batching, normalized output, load failure mapped to `EmbeddingUnavailableError` |
| `test_summary.py` | token budget, batch packing, `max_batches` cap, single call vs. notes plus combine, using `FakeProvider.prompts` |
| `test_config.py` | provider choice, `.env` loading without overriding real env vars, `SecretStr` hides the key |
| `test_deps.py` | each manifest type, including the Python 2 `setup.py` fallback |
| `test_registry.py` | each status rule, network failure → unknown |
| `test_legacy.py` | every rule positive; strings, comments, and docstrings negative |
| `test_risk.py` | thresholds, caps, Python 2 override |
| `test_render.py` | sections present, escaping, summary-unavailable text |
| `test_autopsy.py` | end-to-end on the fixture; LLM failure fallback; not-indexed error |
| `test_cli.py` | `CliRunner` for both commands: success, invalid URL, missing workspace |
| `test_architecture.py` | AST-scan `necromancer/core/**/*.py`; no `typer` or `necromancer.cli` imports |

**Ruff:** `extend-exclude = ["tests/fixtures"]`, because the fixture contains Python 2 code that cannot be parsed. Rules: `E`, `F`, `I`, `UP`, `B`. Line length 100.

## Demo script (README)

```
pip install -e ".[dev]"
copy .env.example .env        # then set GROQ_API_KEY and NECROMANCER_GROQ_MODEL
necromancer exhume https://github.com/<some-abandoned-py2-repo>
necromancer autopsy workspaces/<owner>__<repo>
```

Offline alternative: run `ollama pull llama3.2`, then set `NECROMANCER_PROVIDER=ollama` in `.env`.

The README's provider section must say that Groq receives the README, manifest excerpts, the file list, and the retrieved code chunks, while Ollama keeps everything local.
