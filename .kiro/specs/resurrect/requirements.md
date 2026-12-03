# Requirements Document

## Introduction

Spec name: Necromancer, Resurrect.

This is the second spec for Necromancer, the legacy-code resurrection agent for the Kiroween hackathon (Resurrection category). Spec 1 (`exhume-and-autopsy`) downloads a repository, indexes it, and reports on its condition. This spec adds the command that acts on that report: `necromancer resurrect <workspace>`.

`resurrect` reads the autopsy results, builds a fix plan, applies fixes to a copy of the code, runs the project's tests in a sandbox, and loops until the tests pass or a limit is reached. It then re-runs the rule-based autopsy on the copy and writes `RESURRECTION.md` with the before and after picture.

The order of work is fixed. Deterministic rule-based fixes run first and need no LLM. LLM fixes run only for failures the rules cannot handle, through the existing `LLMProvider` interface, and only as validated structured edits. Free-tier LLM quotas are small, so every LLM use is capped.

This spec is the first one in which Necromancer executes code from a downloaded repository. Spec 1 never did. That change is a security change, and it is treated as one: the secrets rules, the honest limits of the sandbox, and the README updates are requirements, not afterthoughts.

### Out of scope
- Any GUI.
- New sources (Software Heritage, Wayback Machine).
- Private repositories and authentication.
- Resurrecting languages other than Python. `package.json` dependencies are analyzed by the autopsy but are not fixed or executed here.
- OS-level isolation (containers, VMs, Windows job-object or AppContainer restrictions, firewall rules). See Requirement 8 for what is and is not guaranteed.
- Editing `repo/`, `index/`, or `AUTOPSY.md` in the workspace.

### Technology
- Python 3.12, Typer, Rich, pydantic, pytest, ruff, as in spec 1.
- Standard-library `subprocess`, `venv`, `ast`, `difflib`, and `tempfile`. No new runtime dependency is required by this spec.
- The sandbox installs `pytest` into its temporary virtual environment. That install is the only network use by sandboxed code.

### Reused components (defined in spec 1, not redefined here)
- Architecture rule: all logic in `necromancer/core`, CLI in `necromancer/cli/main.py` as a thin wrapper, enforced by `tests/test_architecture.py`.
- `AutopsyReport` and its models (`necromancer/core/autopsy/models.py`), `run_autopsy` (`report.py`), the legacy rules (`legacy.py`), dependency parsing, registry lookup, and risk scoring (`deps.py`, `registry.py`, `risk.py`).
- Workspace layout `workspaces/<owner>__<repo>/{necromancer.json, repo/, index/, AUTOPSY.md}` (`necromancer/core/workspace.py`).
- `Settings` and `load_settings` (`necromancer/core/config.py`).
- `LLMProvider` and `UnavailableProvider` (`necromancer/core/llm/base.py`), `get_provider` (`necromancer/core/llm/__init__.py`), `RetryPolicy` (`necromancer/core/llm/retry.py`), and `FakeProvider` (`necromancer/core/llm/fake.py`).
- Test support: `tests/fixtures/dead_repo/`, `tests/helpers.py` (`FakeRegistry`, `make_indexed_workspace`), and the autouse `no_network` guard in `tests/conftest.py`.
- Exit codes: 0 for success (including warnings), 1 for an expected error with a clean message and no traceback.

## Glossary
- **Resurrect run**: one execution of `necromancer resurrect` against one workspace.
- **Original tree**: the `repo/` folder of the workspace. It is read-only for this spec.
- **Working copy**: the folder `<workspace>/resurrected/`, a copy of the original tree that receives fixes.
- **Staging copy**: the folder `<workspace>/resurrected.tmp/`, where a run builds the working copy before it replaces the final folder.
- **Fix plan**: the ordered list of fix items derived from the autopsy results (Requirement 2).
- **Fix item**: one finding from the autopsy (a legacy-usage finding, or a dependency with status `dead` or `outdated`) with its severity tier.
- **Rule-based fix**: a fix made by a deterministic pure function with no LLM involvement.
- **LLM fix**: a change made by applying validated edits proposed by an LLM provider.
- **Edit**: a structured LLM proposal with three fields: `file` (path relative to the working copy), `old` (text to replace), and `new` (replacement text).
- **Sandbox**: the best-effort environment used to run third-party code: a temporary virtual environment, a restricted environment-variable allowlist, a temporary home folder, timeouts, and output limits. It is not an OS-level isolation boundary (Requirement 8).
- **Sandbox environment**: the environment-variable mapping given to every child process the sandbox starts.
- **Install step**: the sandbox step that creates the virtual environment and runs `pip install`. It is the only step that may use the network.
- **Test step**: the sandbox step that runs the tests. It never runs together with the install step in one process.
- **Test file**: a Python file whose name matches `test_*.py` or `*_test.py`, a `conftest.py`, or any Python file under a folder named `test` or `tests`. The generated smoke test is also a test file.
- **Smoke test**: the test file `test_necromancer_smoke.py` generated by Necromancer when the project has no usable tests (Requirement 9).
- **Usable tests**: at least one test file, found by a lexical scan, that contains a `def test` function or a class that subclasses `unittest.TestCase` or is named `Test*`. The scan is lexical so that Python 2 files that do not parse still count.
- **Attempt**: one cycle of applying a set of fixes and running the test step on the working copy (Requirement 10). The baseline run on the original code is not an attempt.
- **Baseline**: the test step run on an unmodified scratch copy of the original tree, before any fix.
- **Environmental failure**: a test failure caused by the sandbox limits and not by the code, such as a missing network connection or a missing API key or credential variable (Requirement 15).
- **Weakening**: any change that makes the tests easier to pass without fixing the code. Requirement 11 defines it as a checkable list.
- **RESURRECTION.md**: the Markdown report this spec produces.
- **Resurrection report**: the pydantic model the report is built from before it is rendered.

### Decisions (assumed defaults, change them during review if needed)
1. **Work on a copy, build in a staging folder.** The original tree is never modified. The run builds `resurrected.tmp/` and swaps it into `resurrected/` only after the run finishes without an unexpected error.
2. **"Success" for replacement means the run finished and wrote its report**, not that the tests pass. A run that ends with failing tests still replaces the old copy (when `--force` was given) and exits 0 with a warning, because the partial result and the report are the useful output.
3. **Rule-based fixes also apply to test files.** They are deterministic and cannot weaken a test. LLM edits to test files are always rejected.
4. **No `.env*` files are copied into the working copy.** A `.env`, `.env.local`, `.env.example`, or any file whose name starts with `.env` is skipped during the copy and listed in the report. This is stricter than needed for `.env.example`, and it keeps the rule simple and checkable.
5. **The sandbox uses the interpreter that runs Necromancer** to create the virtual environment. The target is Python 3.12 or later, and the report records the interpreter version.
6. **Proxy variables are not forwarded to the install step.** Users behind a proxy that `pip` needs will see an install failure. This is the safer default, and the limit is documented.
7. **No confirmation prompt.** The command prints a notice that it will execute third-party code, then continues. The brief fixes the flag list, and a prompt would break scripted demos.

---

## Requirements

### Requirement 1: Scope and architecture boundary

**User Story:** As a developer, I want the resurrect logic in `necromancer/core`, so that a future GUI can reuse it without the CLI.

#### Acceptance criteria
1. THE system SHALL place all resurrect logic (planning, fixing, sandboxing, looping, reporting) in a new `necromancer/core/resurrect` package.
2. THE `necromancer/cli` package SHALL only parse arguments, call core functions, and print results for the `resurrect` command.
3. THE `necromancer/core` package SHALL NOT import Typer or anything from `necromancer/cli`, and `tests/test_architecture.py` SHALL keep enforcing this for the new package.
4. Core functions SHALL take and return pydantic models or plain Python types.
5. THE system SHALL reuse the components listed under "Reused components" and SHALL NOT define a second `AutopsyReport`, `LLMProvider`, `Settings`, or workspace-layout implementation.

### Requirement 2: Fix plan

**User Story:** As a user, I want an ordered fix plan built from the autopsy, so that the most damaging problems are handled first.

#### Acceptance criteria
1. WHEN a workspace has no stored autopsy result, THE system SHALL run the autopsy on the original tree (through `run_autopsy`) before planning, and SHALL write `AUTOPSY.md` as `necromancer autopsy` does.
2. WHEN a workspace already has a stored autopsy result, THE system SHALL use it instead of running the autopsy again.
3. IF the autopsy cannot run (for example, the workspace has no index), THEN THE system SHALL exit non-zero with the same message the `autopsy` command gives and SHALL change no files.
4. THE system SHALL build the fix plan from the legacy-usage findings and the dependencies with status `dead` or `outdated` in the autopsy result.
5. THE system SHALL order fix items by severity tier, most severe first, using this documented order:
   1. findings that are syntax errors in Python 3 (`py2-print`, `py2-except-comma`, `py2-octal`, `py2-ur-literal`);
   2. findings for removed modules (`py2-removed-module`, `py-removed-asyncore`);
   3. dependencies with status `dead`;
   4. findings that fail at run time on Python 3 (`py2-raw-input`, `py2-xrange`, `py2-unicode`, `py2-basestring`, `py2-iteritems`, `py2-has-key`);
   5. dependencies with status `outdated`.
6. THE system SHALL order items inside one tier by file path, then by line number.
7. THE system SHALL mark each fix item as `rule-fixable` when a rule-based fix exists for it, or `needs-review` otherwise. Dependencies with status `dead` SHALL be marked `needs-review`.
8. THE fix plan SHALL be a pydantic model that the resurrection report includes.
9. THE system SHALL NOT modify the stored autopsy result or `AUTOPSY.md` when it only reads them.

### Requirement 3: Working copy

**User Story:** As a user, I want fixes applied to a copy, so that the original download stays untouched and I can compare the two.

#### Acceptance criteria
1. WHEN a resurrect run starts, THE system SHALL copy the original tree into the staging copy and apply all fixes there.
2. THE system SHALL NOT create, modify, or delete any file or folder under `repo/`, including bytecode caches. THE system SHALL NOT run any process with `repo/` as its working directory.
3. WHEN copying, THE system SHALL skip the folders `.git`, `node_modules`, `venv`, `.venv`, `__pycache__`, `dist`, and `build`, and SHALL skip symbolic links.
4. WHEN copying, THE system SHALL skip every file whose name starts with `.env`, and SHALL list the skipped paths in the resurrection report.
5. WHEN the working copy folder `resurrected/` already exists and the user did not pass `--force`, THE system SHALL exit non-zero with a message that names `--force`, before creating any file.
6. WHERE the user passes `--force`, THE system SHALL replace `resurrected/` with the staging copy only after the run finishes without an unexpected error. IF the run fails with an unexpected error, THEN THE system SHALL leave the previous `resurrected/` folder intact and remove the staging copy.
7. WHEN the user interrupts the run (Ctrl-C), THE system SHALL stop child processes, remove the staging copy and the temporary virtual environment, and leave any previous `resurrected/` folder intact.
8. THE working copy SHALL NOT contain a file whose name starts with `.env`, so exhumed code never finds a `.env` in its working directory.
9. THE system SHALL compare a content hash of every file under `repo/` before and after the run, and SHALL treat a difference as an internal error. The test suite SHALL assert that the hashes match after a run.

### Requirement 4: Rule-based fixes

**User Story:** As a user, I want common Python 2 problems fixed by deterministic rules first, so that the result is predictable, free, and does not use my LLM quota.

#### Acceptance criteria
1. THE system SHALL provide each rule-based fix as a pure function that takes source text and returns source text, with no file, network, or LLM access, and with its own unit tests.
2. THE system SHALL provide rule-based fixes for these autopsy rule ids:
   - `py2-print`: `print x` becomes `print(x)`, including `print >>f, x` and a trailing-comma print;
   - `py2-except-comma`: `except X, e:` becomes `except X as e:`;
   - `py2-raw-input`: `raw_input` becomes `input`;
   - `py2-iteritems`: `.iteritems()`, `.iterkeys()`, and `.itervalues()` become `.items()`, `.keys()`, and `.values()`;
   - `py2-removed-module`: renamed standard-library imports such as `urllib2` to `urllib.request`, `ConfigParser` to `configparser`, `cPickle` to `pickle`, and `Queue` to `queue`;
   - `py2-octal`: `0755` becomes `0o755`;
   - `py2-xrange`: `xrange` becomes `range`;
   - `py2-unicode`: `unicode` becomes `str`;
   - `py2-basestring`: `basestring` becomes `str`;
   - `py2-has-key`: `d.has_key(k)` becomes `k in d`;
   - `py2-ur-literal`: `ur"..."` becomes `r"..."`.
3. WHERE a removed module has no one-to-one replacement (for example `py-removed-asyncore`), THE system SHALL mark the fix item `needs-review` and leave the code unchanged.
4. THE system SHALL NOT change text inside string literals or comments when it applies a rule-based fix.
5. WHEN a rule-based fix produces a change, THE system SHALL record the rule id, the file, and the number of lines changed.
6. WHEN a rule-based fix is applied to the same text twice, THE second application SHALL return the text unchanged (idempotence).
7. THE system SHALL bump dependency versions in `requirements*.txt` entries pinned with `==`, in `pyproject.toml` dependency strings, and in `setup.py` `install_requires` string literals, for dependencies with status `outdated`. THE new version SHALL be the latest release that the registry metadata marks as compatible with the sandbox interpreter.
8. IF the registry lookup for a bump fails, THEN THE system SHALL leave that dependency unchanged, mark it `needs-review`, and continue.
9. THE system SHALL NOT bump dependencies declared without a pinned version, and SHALL NOT bump or remove dependencies with status `dead` or `unknown`.
10. THE system SHALL apply all rule-based fixes before it makes any LLM request.
11. THE system SHALL apply rule-based fixes to test files as well as source files (Requirement 11 limits what else may change in a test file).

### Requirement 5: LLM fixes as validated structured edits

**User Story:** As a user, I want the LLM used only for what the rules cannot fix, and only through edits the code checks, so that a bad answer cannot damage the project.

#### Acceptance criteria
1. WHEN tests still fail after the rule-based fixes, THE system SHALL ask the configured `LLMProvider` for edits, unless `--no-llm` was given or the call cap is reached (Requirement 6).
2. THE system SHALL ask the provider to answer with JSON in this shape: `{"edits": [{"file": "...", "old": "...", "new": "..."}]}`.
3. THE system SHALL reject a response that is not valid JSON in that shape, record it as an invalid response, and apply nothing from it.
4. THE system SHALL validate each edit separately, and SHALL apply an edit only when all of these hold:
   1. `file` is a relative path that, after resolving, lies inside the staging copy (no absolute path, no `..` escape, no symbolic-link escape);
   2. the file exists and is a text file;
   3. the file is not a test file and its name does not start with `.env`;
   4. `old` is not empty and occurs exactly once in the file;
   5. `old` spans at most 40 lines and covers less than half of the file's lines, so a whole-file rewrite is rejected;
   6. `new` differs from `old`.
5. IF an edit fails validation, THEN THE system SHALL skip that edit, keep the edits that passed, and record the file, the reason, and the first 200 characters of `old`.
6. WHEN a Python file parsed under Python 3 before an edit and does not parse after it, THE system SHALL revert that file to its state before the edit and record the revert.
7. THE system SHALL apply edits by exact text replacement and SHALL NOT write a whole file from LLM output.
8. THE system SHALL treat repository text sent to the LLM (source, test output, README) as data, and SHALL state this in the prompt. Validation in this requirement applies whatever the LLM was told.
9. THE system SHALL build each prompt from: the failing test output (truncated to the context budget), the content of the files the failure names (truncated), and the fix items still unresolved. WHEN the failure names only test files, THE prompt SHALL also include, as editable files and after the files the failure names, the project modules those test files import, found by reading the test files without running them and cut first when the context budget is exceeded. THE prompt SHALL NOT contain environment variables, API keys, or `.env` content.
10. WHEN a response yields no applicable edit, THE system SHALL count the attempt, skip the test step for it, and record the reason.
11. THE system SHALL accept edits to dependency manifests (`requirements*.txt`, `pyproject.toml`, `setup.py`) subject to the same validation.

### Requirement 6: LLM budget and degradation

**User Story:** As a user on a free-tier quota, I want hard caps on LLM use and graceful behavior when the LLM is unavailable, so that a run never burns my quota or fails because of it.

#### Acceptance criteria
1. THE system SHALL limit the number of LLM requests per run to the value of `--max-llm-calls`, or the setting `resurrect_max_llm_calls` when the flag is absent (default 6). A value of 0 SHALL behave like `--no-llm`.
2. THE system SHALL count each request sent through `LLMProvider.generate` as one call, whatever the number of internal retries the `RetryPolicy` makes.
3. THE system SHALL limit the estimated input size of each LLM request to the setting `resurrect_max_context_tokens` (default 3000), using the same token estimate as the autopsy input budget. WHEN the content exceeds the limit, THE system SHALL truncate the test output first, then the file excerpts, and SHALL record that truncation happened.
4. THE system SHALL send only one request at a time.
5. WHERE `--no-llm` is given, THE system SHALL NOT build or call a provider, and SHALL run only rule-based fixes.
6. IF the provider is unavailable (a `UnavailableProvider`, a missing key, or retries used up), THEN THE system SHALL keep the rule-based fixes, stop making LLM requests for the rest of the run, print a warning, and list the skipped LLM work in the report.
7. WHEN the call cap is reached, THE system SHALL stop making LLM requests, print a warning, and list the unresolved items in the report as skipped because of the cap.
8. THE system SHALL NOT log, print, or write the Groq or Gemini API key, in the report, in attempt records, or in prompts.

### Requirement 7: Sandbox environment and secrets

**User Story:** As a user, I want exhumed code to run without seeing my API keys, so that a malicious or careless repository cannot steal them.

#### Acceptance criteria
1. THE system SHALL build the sandbox environment from a fixed allowlist, and SHALL NOT start from a copy of `os.environ` with names removed.
2. THE allowlist SHALL contain only: `PATH` (the virtual environment's script folder first, followed by the parent `PATH`), the system variables Python needs to start (`SYSTEMROOT`, `SYSTEMDRIVE`, `WINDIR`, `COMSPEC`, `PATHEXT` on Windows), `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `TMP`, `TEMP`, and `TMPDIR` (all set to a new temporary folder created for the run), `PYTHONIOENCODING=utf-8`, `PYTHONDONTWRITEBYTECODE=1`, and `PIP_DISABLE_PIP_VERSION_CHECK=1`.
3. THE sandbox environment SHALL NOT contain any variable whose name starts with `NECROMANCER_`, and SHALL NOT contain `GROQ_API_KEY`, `GEMINI_API_KEY`, or any other variable that the parent process holds and the allowlist does not name.
4. THE sandbox environment SHALL NOT contain any value read from a `.env` file, whether from the Necromancer working directory or from the repository.
5. THE system SHALL run every child process of the sandbox with `resurrected.tmp/` (the staging copy) as its working directory, or with the temporary folder as its working directory for the install step, and never with a folder that holds a `.env` file.
6. THE system SHALL route every child process the sandbox starts through one function, so that the allowlist, timeouts, and output limits apply to each process.
7. THE test suite SHALL include a canary test that sets values for `GROQ_API_KEY`, `GEMINI_API_KEY`, `NECROMANCER_GROQ_MODEL`, and an extra variable in the parent environment, places a `.env` file with a canary value in the parent working directory, runs a child process through that same function, and asserts that the child cannot read any canary value from its environment, and that the child's captured output contains none of them.
8. THE canary test SHALL run offline and SHALL use the real subprocess path, not a mock.
9. THE README SHALL state that the allowlist does not prevent exhumed code from reading files on disk that the user can read, including a `.env` file in another folder.

### Requirement 8: Sandbox execution limits

**User Story:** As a user, I want install and test runs to be bounded and honest about their limits, so that a hung or noisy repository cannot stall my machine and I know what protection I really have.

#### Acceptance criteria
1. WHEN a test run needs a clean environment, THE system SHALL create a temporary virtual environment outside `repo/` and outside the workspace, and SHALL delete it when the run ends, including after an error or an interrupt.
2. THE install step SHALL run `pip install` in its own process, for `pytest` and for the project's declared dependencies, before the test step starts. THE test step SHALL be a separate process.
3. THE system SHALL stop the install step after `sandbox_install_timeout` seconds (default 300) and the test step after `sandbox_test_timeout` seconds (default 120).
4. THE system SHALL capture at most `sandbox_max_output_bytes` bytes (default 200000) of combined output per child process. WHEN a process exceeds the limit, THE system SHALL stop it, keep the captured output, and mark the result `output-limit`.
5. WHEN a child process reaches its timeout or its output limit, THE system SHALL stop the process and all of its child processes. ON Windows, THE system SHALL use `taskkill /T /F` or an equivalent that ends the process tree. ON other platforms, THE system SHALL start the child in its own process group and end the group.
6. THE system SHALL find the virtual environment's Python at `Scripts\python.exe` on Windows and at `bin/python` elsewhere.
7. THE test step environment SHALL set `HTTP_PROXY`, `HTTPS_PROXY`, and `ALL_PROXY` to `http://127.0.0.1:9`, set `NO_PROXY` to an empty value, and set `PIP_NO_INDEX=1`. THE install step environment SHALL set none of these.
8. THE system SHALL NOT forward the parent's proxy variables, `PIP_*` variables, or credentials to the install step.
9. THE README and the notice printed at the start of the run SHALL state these limits:
   1. the sandbox is best-effort and is not a full sandbox;
   2. the test step cannot be blocked from the network by the environment alone: the proxy settings affect only code that honors them, and code that opens sockets directly can still connect;
   3. the install step has network access and runs third-party build code (for example `setup.py`), so it can reach any host;
   4. exhumed code can read and write files that the user account can access;
   5. users who run untrusted repositories should use a container or a virtual machine.
10. THE system SHALL NOT describe the sandbox, in code comments, output, the report, or the README, as secure, isolated, or safe for untrusted code.
11. THE system SHALL record in the report the interpreter version, the virtual environment creation result, and the install step result.
12. IF the temporary virtual environment cannot be created, THEN THE system SHALL exit non-zero with a clear message, remove the staging copy, and leave any previous `resurrected/` folder intact.

### Requirement 9: Smoke test for projects without tests

**User Story:** As a user, I want something to verify when the project has no tests, so that "resurrected" means more than "it was edited".

#### Acceptance criteria
1. WHEN the original tree has no usable tests, THE system SHALL generate a smoke test file `test_necromancer_smoke.py` at the top level of the working copy.
2. THE smoke test SHALL contain one import check per top-level module and package of the project, excluding test files, `setup.py`, and files that have no module name that Python can import.
3. WHERE the project has an entry point (a `__main__.py`, a console script in `setup.py` or `pyproject.toml`, or a top-level script with an `if __name__ == "__main__"` guard), THE smoke test SHALL run that entry point with `--help` in a child process with a 30 second timeout and closed standard input, and SHALL pass when the process ends within the timeout and its error output contains no Python traceback.
4. THE system SHALL find modules and entry points by lexical scan, not by importing project code, so that generation does not execute project code.
5. THE system SHALL treat the smoke test as a test file for Requirement 5 (LLM edits to it are rejected).
6. THE system SHALL list the smoke test in the report as generated, and SHALL show it separately from edits to existing files.
7. WHEN the original tree has no usable tests, THE baseline SHALL run the same smoke test against the unmodified scratch copy, and the report SHALL label both the before and after test results as "smoke test only".
8. WHEN the original tree has usable tests, THE system SHALL NOT generate a smoke test.
9. THE system SHALL NOT count smoke-test results as evidence that the project's own behavior is correct, and the report SHALL say so.

### Requirement 10: Fix loop and attempt records

**User Story:** As a user, I want a bounded loop that stops when the tests pass and records everything it tried, so that I can see what happened and trust the stopping behavior.

#### Acceptance criteria
1. THE system SHALL run the baseline before applying any fix, in a scratch copy of the original tree that is deleted afterwards.
2. THE system SHALL run attempt 1 as: apply all rule-based fixes (and generate the smoke test if Requirement 9 applies) to the staging copy, run the install step, and run the test step.
3. THE system SHALL run each later attempt as: build an LLM request from the latest failure, validate and apply the edits, and run the install step again only when a dependency manifest changed, then run the test step.
4. THE system SHALL stop the loop when any of these happens, and SHALL record which one in the report:
   1. the test step passes (stop early);
   2. the attempt count reaches `--max-attempts`, or `resurrect_max_attempts` (default 5) when the flag is absent;
   3. no further fix is possible because LLM use is disabled, unavailable, or capped;
   4. the last two LLM attempts applied no edit.
5. THE attempt limit SHALL count attempts 1 and later, and SHALL NOT count the baseline. A limit of 1 SHALL run only the rule-based fixes.
6. THE system SHALL record, for every attempt: the attempt number; the kind (`rule-based`, `llm`); the files and rule ids changed; the edits applied and rejected, with reasons; the install result; the test result (`passed`, `failed`, `timeout`, `output-limit`, `install-failed`, or `not-run`); the counts of passed, failed, and errored tests when pytest reports them; the duration; the estimated input tokens sent to the LLM; and the tokens the provider reported, when it reports them, or a null value when it does not.
7. THE system SHALL keep each attempt's test output in the record, truncated to the output limit.
8. WHEN a test run ends with a timeout or an output limit, THE system SHALL record it as a failure of that attempt, and SHALL tell the LLM only that the run timed out or exceeded the output limit, with the last part of the captured output.
9. THE system SHALL show progress messages for the baseline, each attempt, the install step, the test step, and the re-autopsy.
10. THE system SHALL keep a record for an attempt even when the attempt ended with an error, and SHALL never discard earlier attempt records.

### Requirement 11: Test integrity (no weakening)

**User Story:** As a user, I want a guarantee that tests were not deleted or weakened to get a green result, so that a pass means something.

#### Acceptance criteria
1. THE system SHALL NOT delete, rename, or move any test file that exists in the original tree.
2. THE system SHALL allow changes to a test file that exists in the original tree only from the rule-based fixes in Requirement 4, and SHALL reject every LLM edit that targets a test file.
3. THE system SHALL NOT remove or rename any test function, test method, or test class from a test file.
4. THE system SHALL NOT add a skip or expected-failure marker to a test file. These markers are: `pytest.mark.skip`, `pytest.mark.skipif`, `pytest.mark.xfail`, `pytest.skip(...)`, `pytest.importorskip(...)`, `pytest.xfail(...)`, `unittest.skip`, `unittest.skipIf`, `unittest.skipUnless`, and `unittest.expectedFailure`.
5. THE system SHALL NOT reduce the number of assertions in a test file. An assertion is an `assert` statement or a call to a `self.assert*` or `self.fail` method.
6. THE system SHALL NOT change the pytest configuration (`pytest.ini`, `tox.ini`, `setup.cfg`, `pyproject.toml` pytest settings, `conftest.py`) in a way that deselects, skips, or ignores tests.
7. THE system SHALL run an integrity check on the working copy after every attempt that changes files. THE check SHALL compare each original test file with its working-copy version, using the rule-based fixes as the only allowed difference, by comparing the sets of test names, the skip and expected-failure markers, and the assertion counts, all taken by lexical scan so that files that do not parse are still checked.
8. IF the integrity check fails, THEN THE system SHALL revert the offending files to their state before the attempt, record the violation, and count the attempt as failed.
9. THE report SHALL list every edit to a test file in its own section, separate from edits to other files, with the rule id for each.
10. THE report SHALL list the generated smoke test in that section as "added", not as an edit.
11. THE report SHALL state the number of tests that passed, failed, and errored before and after, so that a drop in test count is visible.

### Requirement 12: Before and after autopsy

**User Story:** As a user, I want to see the risk rating before and after, so that I can judge what the resurrection achieved.

#### Acceptance criteria
1. WHEN the loop ends, THE system SHALL run the rule-based autopsy sections (dependencies, deprecated and removed usage, risk) on the working copy.
2. THE re-autopsy SHALL NOT call an LLM, SHALL NOT need an index, and SHALL NOT write or change `AUTOPSY.md`.
3. THE system SHALL compute the after risk with the same scoring function that produced the before risk.
4. THE system SHALL report the before rating, the after rating, the change in finding count, and the change in dependency status counts (`alive`, `outdated`, `dead`, `unknown`).
5. IF a registry lookup fails during the re-autopsy, THEN THE system SHALL mark that dependency `unknown`, finish the run, and note in the report that the after rating may be affected.
6. WHEN the after rating is worse than the before rating, THE system SHALL say so in the report and in the printed summary.

### Requirement 13: RESURRECTION.md

**User Story:** As a user, I want one report that tells me what changed, what worked, and what did not, so that I can decide whether to keep the result.

#### Acceptance criteria
1. WHEN a run finishes, THE system SHALL write `RESURRECTION.md` into the workspace folder.
2. THE system SHALL build the resurrection report as a pydantic model before it renders it to Markdown.
3. THE report SHALL have a header (project name, source URL, generation time, interpreter version, provider name or "none") and these sections: Result, Risk Before and After, Fix Plan, Changes, Test Results, Attempts, Test File Changes, Not Fixed, Skipped, Security Notice.
4. THE Result section SHALL state one of: `tests pass`, `tests fail`, `no fixes needed`, or `stopped early`, with the stop reason from Requirement 10.4.
5. THE Changes section SHALL list every changed file with its source (`rule:<rule id>` or `llm`), the lines added, and the lines removed, and SHALL give a total. THE section SHALL label rule-based changes and LLM changes separately.
6. THE Test Results section SHALL show the baseline and the final results side by side, with counts of passed, failed, and errored tests.
7. THE Attempts section SHALL list every attempt record from Requirement 10.6.
8. THE Not Fixed section SHALL list each fix item that remains: findings still present in the re-autopsy, dependencies still `dead` or `outdated`, and tests still failing, each with the last error excerpt.
9. THE Skipped section SHALL list: LLM work skipped because of `--no-llm`, an unavailable provider, or the call cap; edits rejected, with reasons; files skipped during the copy (including `.env*` files); and environmental failures.
10. THE Security Notice section SHALL state that this run executed third-party code under a best-effort sandbox, repeat the limits in Requirement 8.9, and name the working directory.
11. THE report SHALL NOT contain any API key, any environment variable value, or the content of any `.env` file.
12. WHERE a run finds the project already healthy (Requirement 15.9), THE report SHALL be shorter: the header, Result, Risk Before and After, Test Results, and Security Notice.

### Requirement 14: CLI

**User Story:** As a user, I want one command with a few options, so that I can run the resurrection from a terminal during a demo.

#### Acceptance criteria
1. THE CLI SHALL be built with Typer and expose `necromancer resurrect <workspace> [--max-attempts N] [--max-llm-calls N] [--no-llm] [--force]`.
2. WHEN the command starts, THE CLI SHALL print a notice that the run executes third-party code in a best-effort sandbox, and name the README section that explains the limits.
3. IF `--max-attempts` is less than 1 or `--max-llm-calls` is less than 0, THEN THE CLI SHALL exit non-zero with a clear message.
4. IF the workspace folder does not exist, has no `repo/`, or is not a Necromancer workspace, THEN THE CLI SHALL exit non-zero with a clear message that suggests `necromancer exhume`.
5. THE CLI SHALL exit 0 when the run finishes and wrote its report, including when tests still fail or the LLM was skipped, and SHALL print a warning in those cases.
6. THE CLI SHALL exit non-zero for expected failures (workspace errors, existing `resurrected/` without `--force`, virtual environment creation failure, autopsy failure) and SHALL print a readable message instead of a stack trace.
7. WHEN a run finishes, THE CLI SHALL print: the before and after risk ratings, the test result before and after, the number of attempts used, the number of LLM calls used, the working copy path, and the report path.
8. THE CLI SHALL print Rich progress messages in the style of the `exhume` and `autopsy` commands.

### Requirement 15: Edge cases

**User Story:** As a user, I want the known awkward cases to behave predictably, so that a demo does not fail in a surprising way.

#### Acceptance criteria
1. WHEN a failing test needs the network or an API key or credential, THE system SHALL classify the failure as environmental, when the test output matches a documented set of patterns (connection errors, name-resolution failures, `URLError`, proxy errors, and a `KeyError` or `os.environ[...]` failure for an unset variable).
2. THE system SHALL NOT send environmental failures to the LLM as defects to fix, SHALL NOT count them toward the stop rule in Requirement 10.4.4, and SHALL list them in the Skipped section.
3. WHEN all remaining failures are environmental, THE system SHALL stop the loop, and the Result section SHALL say `stopped early` with the reason "only environmental failures remain".
4. WHEN a test hangs or loops forever, THE system SHALL end the process tree at the test timeout, record the attempt result `timeout`, and continue to the next attempt or stop under Requirement 10.4.
5. WHEN `pip install` fails, THE system SHALL record the attempt result `install-failed` with the tail of the pip output, SHALL NOT run the test step for that attempt, and SHALL pass the pip failure to the LLM as the failure to fix when LLM use is possible. WHEN LLM use is not possible, THE system SHALL stop and report the install failure in the Not Fixed section.
6. WHEN an LLM edit does not apply cleanly (the `old` text is missing, occurs more than once, or the edit is otherwise rejected), THE system SHALL skip the edit, record the reason, and feed the rejection reasons into the next LLM request.
7. WHEN an LLM edit leaves a previously parsing Python file unparseable, THE system SHALL revert that file as Requirement 5.6 requires.
8. WHEN the staging copy cannot be written (disk full or permission error), THE system SHALL exit non-zero with a clear message and remove the staging copy.
9. WHEN the fix plan is empty and the baseline tests pass, THE system SHALL make no LLM request, SHALL NOT create or replace `resurrected/`, SHALL write the shortened report from Requirement 13.12, print "already healthy", and exit 0.
10. WHEN the fix plan is empty and the baseline tests fail, THE system SHALL proceed to the LLM stage as in Requirement 5, on a staging copy.
11. WHEN the fix plan is not empty and the baseline tests already pass, THE system SHALL still apply the rule-based fixes and run attempt 1, and SHALL report the result.

### Requirement 16: Configuration

**User Story:** As a user, I want the caps and timeouts to be settings, so that I can tune them for my quota and my machine.

#### Acceptance criteria
1. THE system SHALL add the following settings to `Settings`, readable from environment variables and `.env` like the existing settings:

   | Environment variable | Field | Default | Meaning |
   |---|---|---|---|
   | `NECROMANCER_RESURRECT_MAX_ATTEMPTS` | `resurrect_max_attempts` | 5 | Maximum attempts (at least 1) |
   | `NECROMANCER_RESURRECT_MAX_LLM_CALLS` | `resurrect_max_llm_calls` | 6 | Maximum LLM requests per run (0 disables) |
   | `NECROMANCER_RESURRECT_MAX_CONTEXT_TOKENS` | `resurrect_max_context_tokens` | 3000 | Estimated input tokens per LLM request (at least 500) |
   | `NECROMANCER_SANDBOX_TEST_TIMEOUT` | `sandbox_test_timeout` | 120 | Seconds before the test step is stopped |
   | `NECROMANCER_SANDBOX_INSTALL_TIMEOUT` | `sandbox_install_timeout` | 300 | Seconds before the install step is stopped |
   | `NECROMANCER_SANDBOX_MAX_OUTPUT_BYTES` | `sandbox_max_output_bytes` | 200000 | Output bytes kept per child process before it is stopped |

2. WHEN a CLI flag and a setting both define a value, THE flag SHALL win.
3. IF a setting value is invalid (for example a non-positive timeout), THEN THE system SHALL exit non-zero with a message that names the variable.
4. THE system SHALL add every setting above to `.env.example` with its default value as a placeholder, and to the configuration table in `README.md`.
5. THE system SHALL NOT read `GROQ_API_KEY` or any provider key into the sandbox settings or the sandbox environment.

### Requirement 17: Documentation and security notice

**User Story:** As a user, I want the README to tell the truth about what Necromancer runs, so that I can decide whether to use it on a repository I do not trust.

#### Acceptance criteria
1. THE README SHALL replace the sentence "Nothing is executed: Necromancer never runs code from a downloaded repository." with text that states that `exhume` and `autopsy` execute nothing and that `resurrect` executes third-party code.
2. THE README privacy and security sections SHALL describe: the install step and its network access; the test step and the proxy-based network restriction; the environment allowlist and the secrets it keeps out; the fact that files on disk remain readable; the `.env*` exclusion from the working copy; and that the sandbox is best-effort.
3. THE README SHALL recommend a container or virtual machine for repositories the user does not trust.
4. THE README SHALL state that, with a hosted provider, failing test output and file excerpts are sent to a third party during `resurrect`, and that `--no-llm` or the Ollama provider avoids this.
5. THE README SHALL document the `resurrect` command, its options, its output files (`resurrected/`, `RESURRECTION.md`), and its exit codes.
6. THE test suite SHALL check that the README no longer contains the sentence "Nothing is executed" and that it contains the words "best-effort" and "not a full sandbox".

### Requirement 18: Tests and fixtures

**User Story:** As a developer, I want offline tests with a fixture repo that goes from failing to passing, so that I can trust the results and the demo.

#### Acceptance criteria
1. THE project SHALL include a fixture repo under `tests/fixtures/` (separate from `dead_repo/`) with Python 2 code and Python 2 tests that fail on Python 3 for reasons the rule-based fixes cover, plus one failure that no rule covers and that one scripted LLM edit fixes.
2. THE tests SHALL cover each rule-based fix function with unit tests, including idempotence and the no-change-inside-strings-or-comments cases.
3. THE tests SHALL cover plan ordering, copy exclusions (`.git`, `.env*`, symbolic links), the `--force` replacement and its failure case, and the `repo/` hash check.
4. THE tests SHALL cover edit validation: path escape, missing file, test-file target, `old` missing, `old` present twice, empty `old`, whole-file rewrite, and a revert after a syntax break.
5. THE tests SHALL cover the integrity check with a case for each weakening kind in Requirement 11.
6. THE tests SHALL cover the loop with `FakeProvider` and a replaceable test runner: pass on attempt 1, pass on attempt 2 after one LLM edit, the attempt cap reached, the LLM call cap reached, the provider unavailable, `--no-llm`, the environmental-only stop, and the healthy-repo exit.
7. THE tests SHALL cover the sandbox command function with real subprocesses for: the canary check (Requirement 7.7), a timeout that ends the process tree, an output-limit stop, and the Windows and non-Windows virtual environment paths.
8. THE tests SHALL cover the CLI with `CliRunner`, including a success case and failure cases (missing workspace, existing `resurrected/` without `--force`, invalid `--max-attempts`).
9. THE tests SHALL cover report rendering, including the separate test-file section and the shortened healthy report.
10. THE tests SHALL run offline: the autouse `no_network` guard SHALL stay on, `pip install` SHALL be replaced by a fake in the loop tests, and registry lookups SHALL use `FakeRegistry`.
11. THE tests SHALL include the architecture check from Requirement 1.3.
12. `ruff check .` and `pytest` SHALL both pass.
