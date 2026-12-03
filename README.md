# 🪦 Necromancer

Necromancer is a legacy-code resurrection agent, built for the Kiroween hackathon (Resurrection category).
It exhumes dead or abandoned code, performs an autopsy on it, and tries to bring it back to life.

There are three commands:

- `necromancer exhume <github-url>` downloads a public GitHub repository into a local workspace and indexes its code
  for retrieval.
- `necromancer autopsy <workspace>` writes `AUTOPSY.md`, a report with four sections:
  - what the project does,
  - each dependency's status (alive, outdated, dead, unknown),
  - Python 2 and removed-API usage,
  - an overall risk rating.
- `necromancer resurrect <workspace>` fixes a copy of the code, runs its tests in a best-effort sandbox, and writes
  `RESURRECTION.md`. See [Resurrect](#resurrect).

Only the summary is written by an LLM. Dependency status, code findings, and the risk rating come from fixed rules, so
they give the same answer every time and still work when the LLM is unavailable.

## Demo walkthrough

This is a real run on [`facebookarchive/python-instagram`](https://github.com/facebookarchive/python-instagram), a
Python 2/3 Instagram client that GitHub marks "not actively maintained".

```
> necromancer exhume https://github.com/facebookarchive/python-instagram
> Downloading https://github.com/facebookarchive/python-instagram
> Extracted 55 files into workspaces\facebookarchive__python-instagram\repo
> Indexing source files
> Indexed 256 chunks
Exhumed facebookarchive/python-instagram into workspaces\facebookarchive__python-instagram
  55 files
  256 chunks indexed
Next: necromancer autopsy workspaces\facebookarchive__python-instagram
```

```
> necromancer autopsy workspaces\facebookarchive__python-instagram
> Reading dependency manifests
> Checking 10 dependencies on PyPI and npm
> Scanning for Python 2 and removed APIs
> Writing the summary
> Wrote workspaces\facebookarchive__python-instagram\AUTOPSY.md
Autopsy report: workspaces\facebookarchive__python-instagram\AUTOPSY.md
Overall risk: High (score 8)
  - 1 dead dependency (+3)
  - 2 outdated dependencies (+2)
  - 3 Python 2 / removed-API errors (+3)
```

The first `exhume` also downloads the embedding model once, which takes a little longer.

### Example report excerpt

From the `AUTOPSY.md` written in that run, with the summary written by Groq (`openai/gpt-oss-20b`). The summary and
both tables are trimmed here; the full report lists all 10 dependency entries and all 3 findings.

```markdown
# 🪦 Autopsy Report: facebookarchive/python-instagram

- **Source:** https://github.com/facebookarchive/python-instagram
- **Overall risk:** 🟠 High

## Summary

The project is a Python client library that wraps Instagram's REST and Search APIs, providing convenient
access to the platform's endpoints from both Python 2 and Python 3. It includes OAuth 2 support for
authenticated requests, helper scripts for obtaining access tokens, and a small Bottle-based sample web
application ...

_Written by an LLM from the repository's own files. Check it before relying on it._

## Dependencies

| Name | Declared | Latest | Status | Manifest | Notes |
|---|---|---|---|---|---|
| python-instagram | ==1.1.3 | 1.3.2 | 💀 dead | requirements.txt | no release since 2015 |
| redis | ==2.10.3 | 8.2.0 | ⚠️ outdated | requirements.txt | declared 2.10.3, latest 8.2.0 |
| simplejson | ==3.6.3 | 4.3.0 | ⚠️ outdated | requirements.txt | declared 3.6.3, latest 4.3.0 |
| six | ==1.8.0 | 1.17.0 | ✅ alive | requirements.txt | - |

## Deprecated and Removed Usage

3 findings in 2 files.

| File | Line | Pattern | Problem | Replacement | Severity |
|---|---|---|---|---|---|
| instagram/models.py | 26 | `unicode(` | unicode was removed | str() | error |
| tests.py | 73 | `raw_input(` | raw_input was renamed | input() | error |

## Overall Risk

**High** (score 8)
```

## Try it in your browser (GitHub Codespaces)

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/claxey/Necromancer?quickstart=1)

The Codespace installs Necromancer (CPU-only PyTorch) and builds a demo workspace from the bundled Python 2 fixture.
The first start takes several minutes. Then, in the terminal:

```bash
necromancer --help

# Resurrect the bundled Python 2 project with rule-based fixes only (no API key needed).
# One test still fails afterwards: it needs the LLM fix shown in the demo.
necromancer resurrect workspaces/demo__py2_failing_repo --no-llm

# Diagnose a real archived project (the summary needs an API key; the rest doesn't).
necromancer exhume https://github.com/facebookarchive/python-instagram
necromancer autopsy workspaces/facebookarchive__python-instagram
```

To use the LLM, add `GROQ_API_KEY` as a Codespaces secret (GitHub Settings, Codespaces, Secrets, scoped to this
repository) before creating the Codespace. The model is preset to `openai/gpt-oss-20b`. Then run the full loop:

```bash
necromancer resurrect workspaces/demo__py2_failing_repo --force --max-attempts 3 --max-llm-calls 2
```

`scripts/make_demo_workspace.py --force` rebuilds the demo workspace. Development and the recorded runs were on
Windows; the Codespace runs Linux.

## Install

Requires Python 3.11 or newer. Get the code with `git clone https://github.com/claxey/Necromancer.git` (or download
the zip from GitHub and extract it), then from the project folder:

```powershell
cd Necromancer
python -m venv .venv
.venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -e .              # add ".[dev]" for the test and lint tools
necromancer --help
```

If PowerShell refuses to run `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or skip
activation and call `.venv\Scripts\necromancer.exe` directly. Activate again in each new terminal.

The install includes `sentence-transformers`, which pulls in PyTorch. On a clean Windows install with Python 3.12
the virtual environment came to about 1.3 GB and `pip install` took about 5.5 minutes.

## Set up the LLM provider

The LLM writes the autopsy summary and, in `resurrect`, the fixes the rules can't make. Pick Groq (hosted, the
default) or Ollama (local, offline).

Settings are read from environment variables and from a `.env` file in the folder where you run `necromancer`.
Real environment variables take precedence over `.env`.

```powershell
copy .env.example .env        # macOS/Linux: cp .env.example .env
```

Copy the file rather than renaming it: `.env.example` is part of the project and should stay. Save `.env` after
editing it; Necromancer reads the file on disk, not your editor's unsaved changes.

### Groq (default)

1. Create a free API key at <https://console.groq.com/keys>. Groq's Free plan needs no payment method.
2. In `.env`, set `GROQ_API_KEY` to your key (it starts with `gsk_`).
3. In `.env`, set `NECROMANCER_GROQ_MODEL` to a model ID from <https://console.groq.com/docs/models>.
   There is no built-in default, because Groq's model list changes.
   `openai/gpt-oss-20b` is a fast production model on the Free plan and works well here.

On the Free plan, Groq limits each model to about 8,000 tokens per minute. A typical autopsy sends one request of up to
4,000 tokens. A large repository can need up to four requests. If Groq rate-limits a request, Necromancer waits and
retries, waiting as long as Groq's `Retry-After` asks (up to 90 seconds), so the run takes longer but usually still
finishes. A daily-quota limit asks for hours; Necromancer gives up on that at once and writes the report without a
summary. Check your account's
[limits page](https://console.groq.com/docs/rate-limits) for exact numbers.

**Never commit `.env`.** It is listed in `.gitignore`. Only `.env.example`, which holds placeholders, is committed.

### Ollama (offline)

Install [Ollama](https://ollama.com), keep the app running, and pull the model:

```
ollama pull llama3.2
```

Then set `NECROMANCER_PROVIDER=ollama` in `.env`. To try it without editing `.env`, set it for the current terminal
session only:

```powershell
$env:NECROMANCER_PROVIDER = "ollama"
necromancer autopsy workspaces\<owner>__<repo>
Remove-Item Env:NECROMANCER_PROVIDER    # back to the .env setting
```

Local models are slower than Groq and can get details wrong. In the demo run, `llama3.2` called the main package
`python_instagram`, while the real package is `instagram`.

### Embeddings

The code index always uses local embeddings from `sentence-transformers`, whichever LLM provider you pick. The default
model is `sentence-transformers/all-MiniLM-L6-v2`, which runs on CPU. It downloads once from Hugging Face on the first
`exhume` and is read from the local cache after that.

### Privacy

- **Groq is a hosted service.** With the provider set to `groq`, `autopsy` sends parts of the repository to Groq to
  write the summary: the README, excerpts of the dependency manifests, the top-level file list, and the retrieved code
  chunks. `resurrect` also sends failing test output and file excerpts to the provider when it asks for an edit (see
  [Security and sandbox limits](#security-and-sandbox-limits)). Don't use Groq on code you aren't allowed to share with
  a third party.
- **Ollama keeps everything on your machine.** Use it for private or sensitive code.
- **Embeddings are always local.** `exhume` and the rule-based report sections never send code to an LLM provider.
  `resurrect --no-llm` sends nothing either.
- **Other network calls:** GitHub (the download), PyPI and npm (dependency status), and Hugging Face (the one-time
  model download). `resurrect` also downloads the project's dependencies from PyPI.
- **Untrusted content:** repository text is sent to the LLM inside tags labeled untrusted, with instructions not to
  follow anything written in it. Headings in the LLM's output are escaped, so it can't add or fake report sections.
- **Your API key** is only sent in the request header to Groq. It is never printed or written to the workspace or the
  report. `resurrect` also keeps it out of the sandbox environment and redacts it from prompts.
- **`exhume` and `autopsy` execute nothing.** They never run code from a downloaded repository, and `setup.py` is read
  as text. **`resurrect` executes third-party code:** it installs the project's dependencies and runs its tests.

## Usage

```
necromancer exhume https://github.com/<owner>/<repo> [--dest PATH] [--force] [--no-index]
necromancer autopsy <workspace> [--output PATH]
necromancer resurrect <workspace> [--max-attempts N] [--max-llm-calls N] [--no-llm] [--force]
```

| Option | What it does |
|---|---|
| `exhume --dest PATH` | Create the workspace at `PATH` instead of `workspaces/<owner>__<repo>`. |
| `exhume --force` | Replace an existing workspace. The old copy is kept until the new download succeeds. |
| `exhume --no-index` | Download only. `autopsy` needs an index, so you'll have to exhume again later. |
| `autopsy --output PATH` | Write the report to `PATH` instead of `<workspace>/AUTOPSY.md`. If `PATH` is an existing folder, the report goes inside it. |
| `resurrect --max-attempts N` | Try at most `N` fix attempts (at least 1). Default `NECROMANCER_RESURRECT_MAX_ATTEMPTS`. |
| `resurrect --max-llm-calls N` | Make at most `N` LLM requests (0 turns the LLM off). Default `NECROMANCER_RESURRECT_MAX_LLM_CALLS`. |
| `resurrect --no-llm` | Use only the rule-based fixes. |
| `resurrect --force` | Replace an existing `resurrected/` folder. The old one is kept until the new run finishes. |

A workspace looks like this:

```
workspaces/<owner>__<repo>/
  necromancer.json   # where it came from, when, file and chunk counts
  repo/              # the downloaded source (resurrect never changes it)
  index/             # the local vector index (Chroma)
  AUTOPSY.md         # the autopsy report
  autopsy.json       # the same report as data, written by autopsy and read by resurrect
  resurrected/       # the fixed copy, written by resurrect
  RESURRECTION.md    # the resurrection report, written by resurrect
```

Every command starts by printing the Necromancer logo (from `logo.txt`) when run in a terminal. It's left out of piped or
redirected output, it goes to stderr so command output stays clean, and `NECROMANCER_NO_BANNER=1` turns it off.
`--help` prints without it.

**Exit codes:**
- `0`: the command finished, including when it printed a warning. For example, `exhume` can download the files but fail
  to index them, and `autopsy` can write the report without a summary.
- `1`: an expected error, such as a bad URL, a missing repository, a network failure, an existing workspace without
  `--force`, or a workspace that isn't indexed. The message says how to fix it, and no Python traceback is shown.

`resurrect` follows the same rules: it exits `0` whenever it wrote `RESURRECTION.md`, even if the tests still fail
(it prints a warning), and `1` for an expected error such as an existing `resurrected/` folder without `--force`.

## Resurrect

`resurrect` runs the project's own code and tests, so read [Security and sandbox limits](#security-and-sandbox-limits)
first. It prints a notice that links there on every run.

Typical flow: `exhume`, then `autopsy`, then `resurrect`:

```
necromancer exhume https://github.com/<owner>/<repo>
necromancer autopsy workspaces\<owner>__<repo>
necromancer resurrect workspaces\<owner>__<repo>
```

How it works:

1. It reads the stored `autopsy.json` and makes a fix plan from it. If that file is missing or older than the
   downloaded files, it runs the autopsy again first.
2. It copies `repo/` to a working copy. The original is never changed.
3. It applies the rule-based fixes first: Python 2 syntax and removed APIs, and outdated dependency pins.
4. It runs the tests in a sandbox (a fresh virtual environment, installs, then `pytest`). If the project has no tests,
   it generates a small import and start-up check instead.
5. If the tests still fail, it asks the LLM for small edits, within the call limit, and tries again. Each attempt is
   capped by `--max-attempts`.
6. It runs the autopsy rules again on the result and writes `resurrected/` and `RESURRECTION.md`. The report lists each
   attempt, every change, what was not fixed, and the risk rating before and after.

A project that is already healthy gets a short report and no `resurrected/` folder.

### Real run: the `py2_failing_repo` fixture

This is the small test project in `tests/fixtures/py2_failing_repo`, run with the real sandbox and Groq. The run took
about 49 seconds and exited with code 0. Only the figures from that run are shown; the command output isn't reproduced
here.

- The tests could not run at first, because the project pins `PyYAML==3.10`, which doesn't install on Python 3.12.
- Attempt 1: the rule fixes were applied and PyYAML was bumped to 6.0.4. One test still failed.
- Attempt 2: after one LLM edit (`/` changed to `//` in `ledger.py`), all 7 tests passed.
- Risk went from High (score 8) to Low (score 0).

### Resurrect limits

- **Old pinned dependencies can stop the tests from running.** A pin that won't install on Python 3.12 means the tests
  never run. In a run on `python-instagram`, `bottle==0.12.7` imports the removed `imp` module and `beaker==1.6.4`
  needs `use_2to3`. The report says the install failed.
- **A lower risk score doesn't mean the project works.** The score is rule-based and drops once the findings and
  outdated pins are fixed, even when the tests can't run. That `python-instagram` run ended at Low (score 0) with the
  tests never run. Read `RESURRECTION.md` for the test result.
- **The LLM edits are limited.** They are capped by `--max-llm-calls`, and an edit is rejected if its text doesn't match
  the file or the file stops parsing.
- **The sandbox is best-effort.** See [Security and sandbox limits](#security-and-sandbox-limits).

## Security and sandbox limits

`exhume` and `autopsy` execute nothing. `resurrect` runs the project's own code, which you didn't write. The sandbox is
best-effort and is not a full sandbox. It limits accidents, not a hostile project. Treat a resurrected repository like
any code you downloaded and ran.

What the sandbox does:

- **Fresh environment.** Installs and tests run in a new virtual environment in the system temp folder, outside
  `repo/` and the workspace. Each command has a time limit and an output cap, and its whole process tree is ended if it
  runs over.
- **Environment allowlist.** Child processes get a fixed list of variables (a `PATH`, a temporary home folder, a few
  Python and pip settings, and on Windows five OS-location variables). The parent environment is not copied. API keys,
  `NECROMANCER_*` settings, and anything from your `.env` file or your shell are not passed on. A test starts a real
  child process with planted values and checks that none of them show up in its environment or output.
- **No `.env*` files in the working copy.** The working copy leaves out every file whose name starts with `.env`, plus
  symlinks and the `.git`, `node_modules`, and virtual environment folders. The report lists what was left out.
- **`repo/` is never modified.** Necromancer hashes it before and after the run and fails if anything changed.

What it does not do:

- **The install step has network access.** It runs `pip install` against PyPI, and installing runs the packages' own
  build code (for example `setup.py`), which can reach any host.
- **The test step is only asked to stay offline.** Its proxy variables point at an unreachable local port. Only code
  that honors proxy settings respects that. Raw sockets still work.
- **Exhumed code can read and write your files.** It runs as your user account, so it can read and write any file that
  account can reach, including a `.env` file in another folder. The allowlist keeps secrets out of the environment, not
  out of the file system.

For repositories you don't trust, run Necromancer inside a container or a virtual machine.

With a hosted provider (Groq), `resurrect` sends failing test output and excerpts of the project's files to a third
party when it asks for an edit. Secret values from your settings and environment are redacted from prompts first, but
the project's own text is sent as it is. `--no-llm` or the Ollama provider keeps all of it on your machine.

## How the report is built

### Dependency status

Dependencies are read from `requirements*.txt`, `setup.py`, `pyproject.toml` (PEP 621 and Poetry), and `package.json`,
at any depth. Each one is looked up on PyPI or npm, and these rules apply in order:

1. The registry can't be reached: **unknown** ("registry unavailable").
2. The package isn't on the registry: **dead**.
3. The package is marked deprecated (npm `deprecated`, or PyPI's "Development Status :: 7 - Inactive" classifier, or
   every file of the latest release yanked): **dead**.
4. No release in 3 years: **dead** ("no release since YYYY").
5. The declared version's major number is lower than the latest major: **outdated**.
6. Otherwise: **alive**. Unpinned dependencies count as alive.

A package listed in several manifests appears once per manifest in the table, but is counted once for the risk score.

### Python 2 and removed APIs

Python 2 files often don't parse as Python 3, so the scanner works line by line. It blanks out string contents,
comments, and docstrings first, so patterns that only appear in text aren't flagged. Then it applies these rules:

| Rule | Example | Replacement | Severity |
|---|---|---|---|
| `py2-print` | `print "hi"` | `print(...)` | error |
| `py2-except-comma` | `except IOError, e:` | `except X as e:` | error |
| `py2-raw-input` | `raw_input()` | `input()` | error |
| `py2-xrange` | `xrange(10)` | `range()` | error |
| `py2-unicode` | `unicode(x)` | `str()` | error |
| `py2-basestring` | `basestring` | `str` | error |
| `py2-iteritems` | `d.iteritems()` (not `six.iteritems(d)`) | `.items()` / `.keys()` / `.values()` | error |
| `py2-has-key` | `d.has_key(k)` | `k in d` | error |
| `py2-removed-module` | `import urllib2`, `ConfigParser`, `cPickle`, `StringIO`, ... | the Python 3 module | error |
| `py2-ur-literal` | `ur"..."` | `r"..."` | error |
| `py2-octal` | `0755` | `0o755` | error |
| `py-removed-asyncore` | `import imp`, `asyncore`, `asynchat`, `distutils` | `importlib`, `asyncio`, `setuptools` | warning (removed in Python 3.12) |

### Risk rating

```
score = 3 × dead dependencies
      + 1 × outdated dependencies
      + min(error findings, 10)
      + min(warning findings, 5) ÷ 2   (rounded down)
```

| Score | Level |
|---|---|
| 0–2 | Low |
| 3–7 | Medium |
| 8–14 | High |
| 15+ | Critical |

Any error finding raises the level to at least **High**, because that code won't run on Python 3. The report lists
every contribution to the score. Unknown dependencies add no points, and they are listed so you know the rating may be
too low.

### Summary

The LLM gets the README, manifest excerpts, the top-level file list, and the 12 code chunks most relevant to "main
entry point and purpose of this project". Each request stays within `NECROMANCER_LLM_MAX_INPUT_TOKENS`. If the code
doesn't fit in one request, it's split into up to `NECROMANCER_LLM_MAX_BATCHES` batches. Each batch gets a short notes
request, and a final request combines the notes. The lowest-ranked chunks are dropped if they still don't fit.

If the LLM can't be used, the report is still written with the rule-based sections and the summary marked unavailable.
That happens with no key, an unreachable provider, rate limits that outlast the retries, or a failed embedding model.

## Known limits

- **Python only.** The deprecated-usage rules cover Python. JavaScript dependencies in `package.json` get a status, but
  JavaScript code isn't scanned.
- **Line-based detection.** The scanner can't see `if six.PY2:` style branches, so Python 2 code inside a guarded branch
  is still reported. In the demo, `unicode(self)` in `instagram/models.py` is flagged even though it only runs on
  Python 2.
- **0.x versions.** "Outdated" compares major versions only. `httplib2 ==0.9` against latest `0.32.1` shows as alive,
  even though 0.x packages often break between minor versions.
- **Stable but finished libraries.** "No release in 3 years" marks some finished, stable libraries as dead. The reason
  column always names the year, so you can judge.
- **GitHub only, public only.** The download is the zip of the default branch's latest commit. Private repositories
  aren't supported.
- **File names on Windows.** Entries Windows can't store are skipped and listed after `exhume`: names with `:` or
  `<>"|?*`, names ending in a space or dot, and device names like `CON`. Symlinks are skipped on every system.
- **LLM summaries can be wrong.** Check the summary before relying on it, especially with small local models.

## Troubleshooting

| Message | Fix |
|---|---|
| `GROQ_API_KEY is not set` | Add your key to `.env` and save the file, or set `NECROMANCER_PROVIDER=ollama`. |
| `NECROMANCER_GROQ_MODEL is not set` | Add a model ID from <https://console.groq.com/docs/models>, for example `openai/gpt-oss-20b`. |
| `Groq rejected the API key` | Check the key in `.env`. |
| `Groq rate limit reached ... after 5 attempts` | Wait a minute and run again, or lower `NECROMANCER_LLM_MAX_INPUT_TOKENS`. |
| `Ollama is not running` | Start the Ollama app, or run `ollama serve`. |
| `Model 'llama3.2' is not installed in Ollama` | Run `ollama pull llama3.2`. |
| `... has not been indexed` | Run `necromancer exhume <url> --force`. |
| `Workspace ... already exists` | Add `--force` to replace it, or `--dest` to use another folder. |
| `resurrected/ already exists` (the message names the full path) | Run `resurrect` again with `--force`. The old folder is replaced only if the new run finishes. |
| "The tests still fail" warning | Read `RESURRECTION.md`. Old pins that don't install on Python 3.12 are a common cause. |
| `--max-attempts must be at least 1` / `--max-llm-calls must be 0 or more` | Use a value within those bounds. |

In PowerShell, `$env:GROQ_API_KEY = ''` deletes the variable rather than making it empty. Necromancer then falls back
to the key in `.env`.

## Configuration

| Environment variable | Default | Notes |
|---|---|---|
| `NECROMANCER_PROVIDER` | `groq` | `groq` or `ollama` |
| `GROQ_API_KEY` | none | Required for Groq |
| `NECROMANCER_GROQ_MODEL` | none | Required for Groq |
| `NECROMANCER_OLLAMA_HOST` | `http://localhost:11434` | |
| `NECROMANCER_OLLAMA_MODEL` | `llama3.2` | |
| `NECROMANCER_EMBED_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Local, CPU |
| `NECROMANCER_WORKSPACES_DIR` | `./workspaces` | |
| `NECROMANCER_LLM_TIMEOUT` | `120` | Seconds per request |
| `NECROMANCER_LLM_MAX_RETRIES` | `5` | Attempts on rate-limit and transient errors |
| `NECROMANCER_LLM_MAX_INPUT_TOKENS` | `4000` | Input budget per LLM request (estimated as characters ÷ 4) |
| `NECROMANCER_LLM_MAX_BATCHES` | `3` | Maximum code-chunk batches per summary |
| `NECROMANCER_RESURRECT_MAX_ATTEMPTS` | `5` | Maximum fix attempts per run (at least 1) |
| `NECROMANCER_RESURRECT_MAX_LLM_CALLS` | `6` | Maximum LLM requests per run. `0` turns the LLM off |
| `NECROMANCER_RESURRECT_MAX_CONTEXT_TOKENS` | `3000` | Code context sent per LLM edit request (at least 500, estimated as characters ÷ 4) |
| `NECROMANCER_SANDBOX_TEST_TIMEOUT` | `120` | Seconds allowed for one test run |
| `NECROMANCER_SANDBOX_INSTALL_TIMEOUT` | `300` | Seconds allowed for one dependency install |
| `NECROMANCER_SANDBOX_MAX_OUTPUT_BYTES` | `200000` | Most output kept from one command (at least 1000) |
| `NECROMANCER_NO_BANNER` | `false` | Set to `1` to hide the start-up banner |

## Development

```
ruff check .
pytest
```

Tests never touch the network. They use a fake LLM provider, a fake embedder, a fake package registry, and mocked
HTTP. A test fixture blocks real socket connections, so an accidental network call fails the test.

All logic lives in `necromancer/core`. The CLI in `necromancer/cli` only parses arguments, calls core, and prints
results, so a future GUI can reuse core. A test checks that core never imports the CLI or Typer.

```
necromancer/
  core/
    sources/   # GitHub download and zip extraction with path checks (Software Heritage and Wayback later)
    index/     # file selection, line-based chunking, the Chroma index
    llm/       # Groq and Ollama providers, retry with backoff, local embeddings, fakes
    autopsy/   # dependency parsing, registry status, Python 2 scanner, risk, summary, report
    resurrect/ # fix plan, rule fixes, LLM edits, integrity checks, sandbox, fix loop, report
  cli/         # the Typer commands
tests/
  fixtures/dead_repo/            # an intentionally outdated Python 2 project
  fixtures/py2_rules_only_repo/  # fixed by the rules alone
  fixtures/py2_failing_repo/     # needs one LLM edit after the rules
```

Tests marked `subprocess` start real child processes (offline). The one test that runs a real `pip install` is
skipped unless `NECROMANCER_ONLINE_TESTS=1` is set.

## License

[MIT](LICENSE)
