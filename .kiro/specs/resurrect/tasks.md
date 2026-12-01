# Implementation Plan: Necromancer, Resurrect

## Overview

Build `necromancer resurrect` in dependency order. Spec-1 additive changes, settings, error types, and the `hypothesis` dev dependency come first. Next come the pure pieces (rule fixes, manifest bumps, plan, discovery, working copy, integrity checker, LLM edit validation). Then the sandbox, the runner, the smoke test generator, the fix loop, the report, the orchestration, and the CLI. Fixtures, edge-case tests, and the documentation rewrite finish the plan.

Rules for every task:
- Write the tests with the code. Run `ruff check .` and `pytest` before marking a task done.
- Every test runs offline under the autouse `no_network` guard and uses `FakeProvider`, `FakeRegistry`, and fake runners. Real-subprocess tests carry the `subprocess` marker and skip (not fail) when a virtual environment cannot be created.
- No new runtime dependency. `hypothesis` is a dev-only dependency.
- Do not edit anything under `.kiro/specs/exhume-and-autopsy/`, and do not edit `tests/fixtures/dead_repo/`.
- Spec 1 had no optional test tasks, so no task here is optional. The property tests and the canary test are required.
- `discovery.py` (task 5) comes before the integrity checker and the edit validator because both import `is_test_file`.

## Tasks

- [x] 1. Spec-1 additive changes, settings, errors, and dev dependency
  - [x] 1.1 Add `AutopsyEnvelope` (`schema_version: int`, `report: AutopsyReport`) to `necromancer/core/autopsy/models.py` and export it from `necromancer/core/autopsy/__init__.py`. Test the JSON round trip of an envelope built from the `dead_repo` autopsy.
    - _Requirements: 2.2, 2.8_
  - [x] 1.2 Add the `Workspace.autopsy_json_path` property. Make `run_autopsy` write `autopsy.json` next to `AUTOPSY.md`, and add `json_path` to `AutopsyResult`. Add one assertion to `test_autopsy.py` that `autopsy.json` parses back to an equal report. Existing spec-1 tests must still pass unchanged.
    - _Requirements: 2.1, 2.2, 2.9_
  - [x] 1.3 In `legacy.py`, extract the inline iteritems-exclusion regex fragment into the module constant `_IGNORED_ITERITEMS_PREFIXES`. Keep the regex text unchanged. `test_legacy.py` must pass without edits.
    - _Requirements: 4.2, 4.4_
  - [x] 1.4 Add `GroqProvider.last_usage()`, which returns `usage.total_tokens` from the last response or `None`. Do not change the `LLMProvider.generate` signature. Add one assertion to `test_llm.py` using `httpx.MockTransport`, covering a response with usage and one without.
    - _Requirements: 10.6_
  - [x] 1.5 Add the six settings to `Settings` in `core/config.py` with the defaults and bounds from the design (`resurrect_max_attempts`, `resurrect_max_llm_calls`, `resurrect_max_context_tokens`, `sandbox_test_timeout`, `sandbox_install_timeout`, `sandbox_max_output_bytes`). Write `test_resurrect_config.py`: env var names, defaults, `.env` loading, and invalid values rejected with a message that names the variable.
    - _Requirements: 16.1, 16.3, 16.5_
  - [x] 1.6 Add `ResurrectExistsError`, `SandboxCreationError`, `StagingWriteError`, and `ResurrectInternalError` to `core/errors.py`, each a `NecromancerError` subclass. Extend the error tests.
    - _Requirements: 3.5, 8.12, 15.8, 3.9_
  - [x] 1.7 Add `hypothesis>=6.100` to the `dev` extra in `pyproject.toml` and reinstall with `pip install -e ".[dev]"`. Confirm `import hypothesis` works and that `necromancer --help` still runs. Do not touch `[project].dependencies`.
    - _Requirements: 18.12_

- [x] 2. Package skeleton and rule-based fixes
  - [x] 2.1 Create `necromancer/core/resurrect/` (with `__init__.py` and an empty `sandbox/` subpackage). Confirm `tests/test_architecture.py` passes unchanged and now covers the new package.
    - _Requirements: 1.1, 1.3, 18.11_
  - [x] 2.2 Create `resurrect/rules.py` with the `RULE_FIXES` mapping, the `apply_rule_fixes(text) -> (text, rule_ids)` shell, and a helper that uses `legacy.clean_lines` to find real-code matches and edit the original line. Implement `fix_print` for `print x`, multi-value print, `print >>f, x`, and the trailing-comma form. Create `test_resurrect_rules.py` with positive cases, negative cases inside strings and comments, and idempotence cases.
    - _Requirements: 4.1, 4.2, 4.4, 4.6_
  - [x] 2.3 Implement `fix_except_comma` (`except X, e:` becomes `except X as e:`), with unit tests.
    - _Requirements: 4.1, 4.2, 4.4_
  - [x] 2.4 Implement the word-boundary fixes `fix_raw_input`, `fix_xrange`, `fix_unicode`, and `fix_basestring`, with unit tests for each, including names that merely contain the word.
    - _Requirements: 4.1, 4.2, 4.4_
  - [x] 2.5 Implement `fix_iteritems` for `.iteritems()`, `.iterkeys()`, and `.itervalues()`, reusing `_IGNORED_ITERITEMS_PREFIXES` from `legacy.py`. Add unit tests, including the `six` exclusion.
    - _Requirements: 4.1, 4.2, 4.4_
  - [x] 2.6 Implement `fix_has_key` (`d.has_key(k)` becomes `k in d`). Leave a match with nested parentheses unchanged. Add unit tests for both cases.
    - _Requirements: 4.1, 4.2, 4.4_
  - [x] 2.7 Implement `fix_removed_module` with the per-module template table (`urllib2`, `ConfigParser`, `cPickle`, `Queue`, `StringIO`, `cStringIO`). Keep `as` aliases. Leave `asyncore` unchanged and out of `RULE_FIXES`. Add unit tests, including `import urllib2 as u2` and `from urllib2 import urlopen`.
    - _Requirements: 4.2, 4.3, 4.4_
  - [x] 2.8 Implement `fix_octal` (`0755` becomes `0o755`; `0`, `0.5`, `0x1`, and identifiers stay untouched) and `fix_ur_literal` (`ur"..."` becomes `r"..."`), with unit tests.
    - _Requirements: 4.1, 4.2, 4.4_
  - [x] 2.9 Finish `apply_rule_fixes`: a fixed application order, the rule ids that changed, and a per-rule lines-changed count for the change record. Test the combined behavior on a multi-construct sample and on a second application returning the text unchanged.
    - _Requirements: 4.1, 4.5, 4.6, 4.10, 4.11_
  - [x] 2.10 Write the property-based test for **Property 1: Rule-based fixes are idempotent**. Use `hypothesis` with `max_examples=100`, parameterized over every function in `RULE_FIXES`, and add the tag comment `# Feature: resurrect, Property 1: Rule-based fixes are idempotent`.
    - **Property 1: Rule-based fixes are idempotent**
    - **Validates: Requirements 4.6**
  - [x] 2.11 Write the property-based test for **Property 2: Rule-based fixes do not touch strings or comments**, with `max_examples=100` and the tag comment. Generate text with each rule's pattern only inside a string literal or a comment.
    - **Property 2: Rule-based fixes do not touch strings or comments**
    - **Validates: Requirements 4.4**
  - [x] 2.12 Write the property-based test for **Property 3: Fixed Python 2 constructs parse as Python 3**, with `max_examples=100` and the tag comment. Generate valid Python 3 context around exactly one detectable construct per rule, and assert `ast.parse` accepts the fixed text.
    - **Property 3: Fixed Python 2 constructs parse as Python 3**
    - **Validates: Requirements 4.1, 4.2**

- [x] 3. Manifest version bumps
  - [x] 3.1 Create `resurrect/manifests.py` with `bump_requirements_txt`, `bump_pyproject_dependency`, and `bump_setup_py_install_requires`. They are text-level edits, match names with `packaging.utils.canonicalize_name`, change only the version token after `==`, and return the text unchanged for an unpinned dependency. Never execute `setup.py`. Write `test_resurrect_manifests.py` with a case per manifest kind, an unpinned case, and a case-insensitive name case.
    - _Requirements: 4.7, 4.9_
  - [x] 3.2 Write the property-based test for **Property 7: Manifest version bumps touch only the version token**, with `max_examples=100` and the tag comment. Assert that the name, operator, and trailing comment stay byte-for-byte identical.
    - **Property 7: Manifest version bumps touch only the version token**
    - **Validates: Requirements 4.7, 4.9**
  - [x] 3.3 Add the compatible-release selection: use `Dependency.latest` filtered by the registry's `requires_python` against the running interpreter, with an injectable `fetch_json` and a per-run cache. A failed lookup leaves the dependency unchanged and marks it `needs-review`. `dead` and `unknown` dependencies are never bumped. Test with `FakeRegistry`, including the lookup-failure path.
    - _Requirements: 4.7, 4.8, 4.9_

- [x] 4. Fix plan
  - [x] 4.1 Create `resurrect/plan.py` with `FixItem`, `FixPlan`, and `build_fix_plan`. Cover the `rule_id` to tier table, the five tiers in the documented order, sorting by path and then line inside a tier, `rule-fixable` versus `needs-review` taken from `RULE_FIXES`, `dead` dependencies always `needs-review`, `outdated` dependencies `rule-fixable` only when a bump exists, and the empty plan. Write `test_resurrect_plan.py`. The function must not modify the report it reads.
    - _Requirements: 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 4.3_

- [x] 5. Test discovery and working copy
  - [x] 5.1 Create `resurrect/discovery.py` with `is_test_file`, `has_usable_tests` (a lexical scan that works on files that do not parse), and `choose_runner` (always `"pytest"`). Write `test_resurrect_discovery.py` covering Python 2 syntax test files, `tests/` subfolders, `conftest.py`, and `*_test.py`.
    - _Requirements: 9.1, 9.8, 11.2_
  - [x] 5.2 Create `resurrect/copytree.py` with `copy_working_tree(src, dst, on_skip)`. Skip the folders `.git`, `node_modules`, `venv`, `.venv`, `__pycache__`, `dist`, and `build`, skip symbolic links, and skip and report every file whose name starts with `.env`. Write `test_resurrect_copytree.py` for each exclusion.
    - _Requirements: 3.1, 3.3, 3.4, 3.8_
  - [x] 5.3 Add `hash_tree(root)` (relative posix path to sha256, skipping nothing) and the swap helper that replaces `resurrected/` with the staging copy using `os.replace`. Cover these cases: a `resurrected/` that already exists without `--force` raises `ResurrectExistsError` before any write; `--force` replaces it; a failure leaves the previous `resurrected/` intact and removes the staging copy; a hash mismatch raises `ResurrectInternalError`.
    - _Requirements: 3.2, 3.5, 3.6, 3.9, 15.8_

- [x] 6. Test-integrity checker
  - [x] 6.1 Create `resurrect/integrity.py` with `snapshot_test_file` and `check_integrity`, both using lexical scans. Report violations for a missing or renamed file, a removed test name or class, a reduced assertion count, and each skip or expected-failure marker from Requirement 11.4 (one test per marker string). Report none for a rule-based-only diff, such as `except X, e:` becoming `except X as e:`. Report a change that deselects tests through pytest configuration. Write `test_resurrect_integrity.py` with a case for each weakening kind.
    - _Requirements: 11.1, 11.3, 11.4, 11.5, 11.6, 11.7, 18.5_
  - [x] 6.2 Write the property-based test for **Property 6: The integrity checker flags any loss, never a gain**, with `max_examples=100` and the tag comment. Removing a test name, class, or assertion, or adding a skip marker, yields a violation. Only adding tests, names, or assertions yields none.
    - **Property 6: The integrity checker flags any loss, never a gain**
    - **Validates: Requirements 11.3, 11.4, 11.5, 11.7**

- [x] 7. LLM edit protocol
  - [x] 7.1 Create `resurrect/llm_edit.py` with the `Edit`, `RejectedEdit`, and `EditResponse` models and `parse_response`. It returns `None` for invalid JSON or the wrong shape. Define the `UsageReportingProvider` runtime-checkable Protocol and a helper that reads `last_usage()` when present and returns `None` otherwise. Write `test_resurrect_llm_edit.py` for malformed and well-formed responses and for the usage helper with `GroqProvider` and `FakeProvider`.
    - _Requirements: 5.2, 5.3, 10.6_
  - [x] 7.2 Implement `validate_edit`, enforcing in order: containment (no absolute path, no `..`, no symlink escape), file exists and is text, not a test file and not `.env*`, `old` non-empty and exactly once, at most 40 lines and under half the file, and `new != old`. Add one test per rejection reason, including an edit to the generated smoke test and a symlink planted inside the staging copy.
    - _Requirements: 5.4, 5.5, 9.5, 11.2, 18.4_
  - [x] 7.3 Implement edit application by exact `text.replace(old, new, 1)`. After applying, re-parse each changed `.py` file with `ast.parse` and revert only the files that parsed before and fail now. Return applied changes, rejected edits, and reverted files. Accept edits to `requirements*.txt`, `pyproject.toml`, and `setup.py` under the same validation. Test the partial revert, and that edits to other files in the same response are kept.
    - _Requirements: 5.5, 5.6, 5.7, 5.11, 15.7_
  - [x] 7.4 Implement prompt building. Use the untrusted-content tags and the tag-escaping convention from `summary.py`. Build file excerpts from the files that pytest or unittest tracebacks name (about 40 lines around each reported line). Include the unresolved fix items and a `<previous-rejections>` block on a retry. Estimate tokens with the `summary.py` rule, and truncate the test output first, then the file excerpts, recording `truncated`. Never include environment variables, API keys, or `.env` content. Test the tag escaping, both truncation stages, and that a planted key never appears in the prompt.
    - _Requirements: 5.8, 5.9, 6.3, 6.8, 15.2, 15.6_
  - [x] 7.5 Write the property-based test for **Property 4: Edit validation never writes outside the staging copy**, with `max_examples=100` and the tag comment. Generate relative-path-shaped strings including `..` segments, absolute paths, and a planted symlink pointing outside.
    - **Property 4: Edit validation never writes outside the staging copy**
    - **Validates: Requirements 5.4**

- [x] 8. Checkpoint - pure pieces complete
  - Run `ruff check .` and `pytest`. Ensure `tests/test_architecture.py` still passes and that no new module under `necromancer/core/resurrect/` imports `chromadb` or `sentence_transformers`. Ask the user if questions arise.

- [x] 9. Sandbox
  - [x] 9.1 Register a `subprocess` pytest marker in `pyproject.toml`. Add a helper in `tests/conftest.py` that skips (with a clear reason, not a failure) when a temporary virtual environment or child process cannot be created. Confirm the `no_network` autouse fixture stays on.
    - _Requirements: 18.7, 18.10_
  - [x] 9.2 Create `resurrect/sandbox/env.py` with `build_env(venv_scripts_dir, tmp_home, test_step)`. Build the mapping from the explicit allowlist only (never from `os.environ`), with a fixed `PATH` tail, fixed `LANG` and `LC_ALL`, the temporary home variables, and the Python and pip variables. Add the proxy settings and `PIP_NO_INDEX=1` only when `test_step=True`, and never forward parent proxy, `PIP_*`, or credential variables to the install step. Write `test_resurrect_sandbox_env.py` for the Windows and POSIX branches (using a platform seam) and for the two step variants.
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 8.7, 8.8, 16.5_
  - [x] 9.3 Write the property-based test for **Property 5: The sandbox environment never contains a planted secret**, with `max_examples=100` and the tag comment. Plant arbitrary extra names, `NECROMANCER_*` names, `GROQ_API_KEY`, and `GEMINI_API_KEY`, and assert neither the names nor the values appear in `build_env` output.
    - **Property 5: The sandbox environment never contains a planted secret**
    - **Validates: Requirements 7.1, 7.2, 7.3**
  - [x] 9.4 Create `resurrect/sandbox/proc.py` with `SandboxResult` and `run_sandboxed(argv, env, cwd, timeout, max_output_bytes)`. It starts the child with `Popen`, combines stdout and stderr, reads the pipe on a daemon thread, stops the child at the byte cap or the timeout, ends the whole process tree (`taskkill /T /F` on Windows, `os.killpg` with `start_new_session=True` elsewhere), and reaps the child. Every sandbox child process goes through this one function.
    - _Requirements: 7.6, 8.3, 8.4, 8.5_
  - [x] 9.5 Create `resurrect/sandbox/venv.py` with `create_venv` and `venv_python`. Return `Scripts\python.exe` on Windows and `bin/python` elsewhere, create the environment outside `repo/` and the workspace, remove it on error or interrupt, and raise `SandboxCreationError` on failure. Test the path resolution for both OS branches without a real venv. Add a `subprocess`-marked test that creates a real venv with `--without-pip`.
    - _Requirements: 8.1, 8.6, 8.11, 8.12, 18.7_
  - [x] 9.6 Create `resurrect/sandbox/classify.py` with `is_environmental_failure` and the documented pattern set (connection errors, name-resolution failures, `URLError`, proxy errors, `KeyError` or `os.environ[...]` for an unset key or token variable). Test each pattern and a negative case with an ordinary assertion failure.
    - _Requirements: 15.1, 15.2_
  - [x] 9.7 Add the real-subprocess canary test to `test_resurrect_sandbox_env.py`, marked `subprocess`. Set canary values for `GROQ_API_KEY`, `GEMINI_API_KEY`, `NECROMANCER_GROQ_MODEL`, and an extra variable in the parent environment, and place a `.env` file with a canary value in the parent working directory. Run a three-line stdlib script through `run_sandboxed` (not a mock) that dumps its environment to a file. Assert that no canary name or value appears in the child's environment or captured output. The test must run offline and must not be skipped except for the venv or process-spawn skip condition.
    - _Requirements: 7.3, 7.4, 7.5, 7.7, 7.8, 18.7_
  - [x] 9.8 Write `test_resurrect_sandbox_proc.py`, marked `subprocess`, with real child processes: normal exit passes through the return code; a timeout ends a process that has spawned its own child (both die); a script that prints without end is stopped at the byte cap with `output_limit_hit` set and the captured output kept.
    - _Requirements: 8.3, 8.4, 8.5, 15.4, 18.7_

- [x] 10. Runner
  - [x] 10.1 Create `resurrect/runner.py` with `run_install` (create the venv, install `pytest` and the declared dependencies in one process, with its own timeout) and `run_tests` (a separate pytest process with the test-step environment). Parse the final pytest summary line into passed, failed, and errored counts without a new plugin. Map outcomes to `passed`, `failed`, `timeout`, `output-limit`, or `install-failed`. Run the test step with the staging copy as the working directory and the install step with the temporary folder. Record the interpreter version and the venv and install results. Make both functions injectable so loop tests can replace them.
    - _Requirements: 7.5, 8.1, 8.2, 8.3, 8.11, 10.6, 10.7_
  - [x] 10.2 Write `test_resurrect_runner.py` using fake `run_sandboxed` results: summary-line parsing for passed, failed, errored, and no-summary output; timeout and output-limit mapping; the install-failed path skipping the test step; and the two environments differing only as Requirement 8.7 says. Keep one `subprocess`-marked test that skips cleanly when a venv cannot be created.
    - _Requirements: 8.2, 8.7, 10.6, 15.5, 18.10_

- [x] 11. Smoke test generation
  - [x] 11.1 Create `resurrect/smoke.py` with `generate_smoke_test(repo_dir)`. Find top-level modules and packages and entry points (`__main__.py`, console scripts in `pyproject.toml` or `setup.py`, and `if __name__ == "__main__"` scripts) by lexical scan only. Return the file text with one import check per module and an entry-point `--help` check with a 30 second timeout and closed standard input. Write `test_resurrect_smoke.py` covering each of the three entry-point forms and a project with none. Assert that generation never imports or runs project code, using an import side effect that would be detectable. Assert that the generated file passes `is_test_file`.
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5_

- [x] 12. Checkpoint - sandbox, runner, and smoke test complete
  - Run `ruff check .` and `pytest`. Confirm the `subprocess`-marked tests pass or skip with a clear reason, and that `tests/test_architecture.py` passes. Ask the user if questions arise.

- [x] 13. Fix loop
  - [x] 13.1 Create `resurrect/loop.py` with the attempt models (`AppliedChange`, `AttemptRecord`) and the baseline step. Run the baseline in a scratch copy that is always deleted, and when the original tree has no usable tests, copy the generated smoke test in first. Write `test_resurrect_loop.py` using an injected fake runner, `FakeProvider`, and synthetic trees.
    - _Requirements: 9.7, 10.1, 10.6_
  - [x] 13.2 Implement attempt 1: apply `apply_rule_fixes` and the manifest bumps to the staging copy (test files included), add the smoke test when it applies, run the install step, then the test step, and record the rule ids, files, and line counts. Attempt 1 always runs, including when the plan is empty and the baseline passed. Test pass-on-attempt-1.
    - _Requirements: 4.5, 4.10, 4.11, 9.1, 10.2, 15.11_
  - [x] 13.3 Implement later attempts: build the prompt, call the provider, validate and apply the edits, re-run the install step only when a manifest changed, run the test step, then run the integrity check. On a violation, revert every file the attempt touched, record the violation, skip the test step, and count the attempt as failed. Count one LLM call per `generate`, whatever the retries. Record rejected edits and feed them into the next prompt. Record an attempt even when it ends with an error, and never discard earlier records. Test pass-on-attempt-2 after one scripted LLM edit and an integrity revert.
    - _Requirements: 5.1, 5.10, 6.2, 6.4, 10.3, 10.6, 10.10, 11.7, 11.8, 15.5, 15.6, 15.7_
  - [x] 13.4 Implement the stop conditions in the documented order: tests passed; `max_attempts` reached; LLM disabled, unavailable, or capped (checked before calling, covering `--no-llm`, a cap of 0, and `UnavailableProvider`, with the warning and skipped-work list); the last two LLM attempts applied no edit; and only environmental failures remain (never sent to the LLM as defects). Emit progress messages for the baseline, each attempt, the install and test steps, and the re-autopsy. Test the attempt cap (including a limit of 1), the LLM call cap, the provider unavailable mid-run, `--no-llm`, the two-empty-attempts stop, and the environmental-only stop.
    - _Requirements: 6.1, 6.5, 6.6, 6.7, 10.4, 10.5, 10.8, 10.9, 15.2, 15.3, 18.6_

- [x] 14. Resurrection report
  - [x] 14.1 Create `resurrect/report_model.py` with `ResurrectionReport`, `RiskDelta`, `TestResultSummary`, and the stop-reason and result literals from the design. Include the working copy path, the skipped `.env*` files, and the `healthy_short_form` flag. Test model validation and the JSON round trip.
    - _Requirements: 13.2, 13.3, 13.4_
  - [x] 14.2 Create `resurrect/render.py` with `render_resurrection_md`. Render the sections Result, Risk Before and After, Fix Plan, Changes (rule-based and LLM changes labeled separately, with totals), Test Results (baseline and final side by side), Attempts, Test File Changes (separate section, with the smoke test shown as "added" and labeled "smoke test only"), Not Fixed, Skipped, and Security Notice (best-effort wording, the limits from Requirement 8.9, and the working directory). Render the shortened form for a healthy project. Never print an API key, an environment value, or `.env` content. Write `test_resurrect_report.py`, including a test that a report built with a fake key in `Settings` never contains the key, and tests for the worse-rating wording and the sandbox wording.
    - _Requirements: 8.9, 8.10, 9.6, 9.7, 9.9, 11.9, 11.10, 11.11, 12.6, 13.1, 13.3, 13.5, 13.6, 13.7, 13.8, 13.9, 13.10, 13.11, 13.12, 18.9_
  - [x] 14.3 Implement the after-autopsy in the orchestration helpers: run `scan_repo`, `parse_dependencies`, `check_dependencies`, and `score_risk` on the staging copy with no LLM, no index, and no write to `AUTOPSY.md`. Compute the finding-count delta and the dependency status deltas with the same scoring function. A failed registry lookup marks the dependency `unknown` and adds the "after rating may be affected" note. Test with `FakeRegistry`.
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6_

- [x] 15. Orchestration
  - [x] 15.1 Implement the autopsy loading in `resurrect/__init__.py`: load `autopsy.json`, and treat it as stale when it is missing, fails to parse, has an unknown `schema_version`, or has a `generated_at` older than the newest file under `repo/`. A stale or missing result triggers `run_autopsy` (which also writes `AUTOPSY.md`). A failure to run the autopsy surfaces the same error `autopsy` gives, with no files changed. Test each staleness case and that a fresh result is reused without calling `run_autopsy` again.
    - _Requirements: 2.1, 2.2, 2.3, 2.9_
  - [x] 15.2 Implement `resurrect()` and `ResurrectResult` with the flow from the design: workspace validation, the `resurrected/` exists check, plan, hash of `repo/` before, copy, loop, re-autopsy, report, hash check after (in a `finally`), and the swap. Add the cleanup path: on any error remove the staging copy and the temporary venv and leave a previous `resurrected/` intact. On `KeyboardInterrupt`, stop sandbox children, run the same cleanup, and re-raise. Write `test_resurrect_orchestration.py` with injected fakes for the runner, provider, and registry, and assert that the `repo/` hashes match after every run, including a failing one.
    - _Requirements: 1.4, 3.1, 3.2, 3.5, 3.6, 3.7, 3.9, 8.1, 8.12, 13.1_
  - [x] 15.3 Implement the healthy short circuit: when the plan is empty and the baseline passes, make no LLM request, do not create or replace `resurrected/`, write the shortened report, and return with `working_copy=None`. When the plan is empty and the baseline fails, continue to the LLM stage on a staging copy. When the plan is not empty and the baseline passes, still apply the fixes and run attempt 1. Test all three.
    - _Requirements: 13.12, 15.9, 15.10, 15.11, 18.6_

- [x] 16. CLI
  - [x] 16.1 Add the `resurrect` command to `cli/main.py` as a thin wrapper: the `--max-attempts`, `--max-llm-calls`, `--no-llm`, and `--force` options; flag range checks before anything else; the start-up notice about executing third-party code in a best-effort sandbox, naming the README section; a provider built as in `autopsy` (skipped for `--no-llm`); `NecromancerError` mapped to exit 1 through `_fail()`; flags that override settings; and the closing summary (before and after risk, before and after test result, attempts used, LLM calls used, working copy path, report path, a warning when tests still fail, the LLM was skipped, or the rating got worse, and "already healthy" for the short circuit). Exit 0 whenever the report was written.
    - _Requirements: 1.2, 14.1, 14.2, 14.3, 14.5, 14.6, 14.7, 14.8, 16.2_
  - [x] 16.2 Write `test_resurrect_cli.py` with `CliRunner` and a monkeypatched core function: a success summary; a missing workspace and a workspace without `repo/` (message suggests `necromancer exhume`); an existing `resurrected/` without `--force`; invalid `--max-attempts` and `--max-llm-calls`; an invalid setting value naming its variable; the notice printed; and no traceback in the output for expected errors.
    - _Requirements: 14.3, 14.4, 14.6, 16.3, 18.8_

- [x] 17. Fixtures and end-to-end tests
  - [x] 17.1 Create `tests/fixtures/py2_rules_only_repo/`: a small Python 2 project with a `print` statement, an `except X, e:` clause, `raw_input`, and `.iteritems()`, plus a Python 2 test file whose tests fail on Python 3 only for reasons the rule-based fixes cover, and a `requirements.txt` with one outdated pinned dependency (add its entry to the `FakeRegistry` data as a read-only addition). Add a loader helper in `tests/helpers.py` that copies it into `tmp_path`. Do not edit `dead_repo/`.
    - _Requirements: 18.1_
  - [x] 17.2 Create `tests/fixtures/py2_failing_repo/`: the same kind of project, plus one failing test that no rule covers and that one scripted LLM edit fixes. Add a `.env` file and a symbolic link (where the platform allows it) to exercise the copy exclusions. Add the loader helper and a scripted `FakeProvider` reply holding the one-line fix.
    - _Requirements: 3.3, 3.4, 18.1_
  - [x] 17.3 Write the end-to-end tests with `CliRunner`, a fake `pip install`, a fake test runner that runs the fixture's tests in-process, `FakeRegistry`, and `FakeProvider`. Cover: the rules-only fixture passing at attempt 1 with no LLM call; the failing fixture passing at attempt 2 after one scripted edit; `RESURRECTION.md` written with every section; `.env*` and the symlink absent from `resurrected/` and listed in the report; the `repo/` hash unchanged; and `--no-llm` on the failing fixture ending with tests failing, exit code 0, and a warning.
    - _Requirements: 3.1, 3.2, 3.4, 4.5, 5.1, 6.5, 10.2, 10.3, 13.1, 14.5, 14.7, 18.1, 18.6, 18.8, 18.10_

- [ ] 18. Edge-case tests
  - [ ] 18.1 In `test_resurrect_loop.py`, add: an install failure with the LLM available (the pip tail is sent as the failure, the test step is not run, and the result is `install-failed`); an install failure without the LLM (stop, report in Not Fixed); a test `timeout` result that continues to the next attempt; an `output-limit` result with the LLM told only about the limit and the output tail; an LLM edit that breaks parsing (that file reverted, other edits kept); an edit whose `old` is missing or duplicated (rejected, reason fed into the next prompt); an LLM response with invalid JSON; a response with no applicable edit (attempt counted, test step skipped); and the provider failing after the first LLM call (rule fixes kept, warning, skipped work listed).
    - _Requirements: 5.3, 5.6, 5.10, 6.6, 6.7, 10.8, 15.4, 15.5, 15.6, 15.7_
  - [ ] 18.2 In `test_resurrect_orchestration.py` and `test_resurrect_report.py`, add: a staging write failure (exit through `StagingWriteError`, staging removed); a venv creation failure (`SandboxCreationError`, staging removed, previous `resurrected/` intact); a simulated `KeyboardInterrupt` (staging and temporary venv removed, previous `resurrected/` intact, no traceback through the CLI); an environmental-only stop reported as `stopped early` with the reason "only environmental failures remain" and listed in Skipped; the shortened healthy report; a drop in test count visible in the Test Results section; and a worse after rating shown in the report and the printed summary.
    - _Requirements: 3.6, 3.7, 8.12, 11.11, 12.6, 13.12, 15.3, 15.8, 15.9_

- [ ] 19. Checkpoint - feature complete
  - Run `ruff check .` and `pytest`. Confirm that all tests run offline under `no_network`, that the `subprocess`-marked tests pass or skip with a clear reason, that the architecture test passes, and that `repo/` hashes match in every end-to-end test. Ask the user if questions arise.

- [ ] 20. Documentation
  - [ ] 20.1 Add the six settings to `.env.example` as placeholders with their defaults (`NECROMANCER_RESURRECT_MAX_ATTEMPTS=5`, `NECROMANCER_RESURRECT_MAX_LLM_CALLS=6`, `NECROMANCER_RESURRECT_MAX_CONTEXT_TOKENS=3000`, `NECROMANCER_SANDBOX_TEST_TIMEOUT=120`, `NECROMANCER_SANDBOX_INSTALL_TIMEOUT=300`, `NECROMANCER_SANDBOX_MAX_OUTPUT_BYTES=200000`). Keep every provider key a placeholder. Add a test that parses `.env.example` and checks each setting is present.
    - _Requirements: 16.4_
  - [ ] 20.2 Add the six settings to the configuration table in `README.md`. Document the `resurrect` command: its options, its output files (`resurrected/` and `RESURRECTION.md`), its exit codes, and the demo flow from `exhume` through `autopsy` to `resurrect`.
    - _Requirements: 16.4, 17.5_
  - [ ] 20.3 Rewrite the README privacy and security text. Replace the sentence "Nothing is executed: Necromancer never runs code from a downloaded repository." with text stating that `exhume` and `autopsy` execute nothing and that `resurrect` executes third-party code. Describe: the best-effort sandbox that is not a full sandbox; the install step and its network access; the test step and the proxy-based restriction that only code honoring the proxy settings respects; the environment allowlist and the secrets it keeps out; that exhumed code can still read and write files the user account can access, including a `.env` file in another folder; the `.env*` exclusion from the working copy; the recommendation of a container or virtual machine for untrusted repositories; and that with a hosted provider, failing test output and file excerpts are sent to a third party, which `--no-llm` or the Ollama provider avoids. Do not call the sandbox secure, isolated, or safe for untrusted code.
    - _Requirements: 7.9, 8.9, 8.10, 17.1, 17.2, 17.3, 17.4_
  - [ ] 20.4 Write `test_readme.py` asserting that the README no longer contains "Nothing is executed", contains "best-effort" and "not a full sandbox", names the `resurrect` command and its options, and does not describe the sandbox as secure, isolated, or safe for untrusted code.
    - _Requirements: 8.10, 17.6_

- [ ] 21. Final checkpoint - ensure all tests pass
  - Run `ruff check .` and `pytest`; fix all failures. Confirm the `no_network` guard stayed active, no real `pip install` ran in a test, `tests/fixtures/dead_repo/` and `.kiro/specs/exhume-and-autopsy/` are unchanged (`git status`), and `pyproject.toml` gained no runtime dependency. Ask the user if questions arise.
    - _Requirements: 18.10, 18.11, 18.12_

## Notes

- No task is optional. Spec 1 had no optional test tasks, so the property tests and the canary test are required.
- Each property-based test uses `hypothesis` with `max_examples=100` and a `# Feature: resurrect, Property N: <title>` comment.
- Spec-1 changes are limited to the five listed in the design (tasks 1.1 to 1.4) plus the `Workspace` property in 1.2. Nothing else under `autopsy/`, `sources/`, `index/`, or `llm/` changes.
- Real-subprocess tests carry the `subprocess` marker. They skip with a reason when a virtual environment or child process cannot be created. The canary test is never skipped for any other reason.
- The generated end-to-end tests replace `pip install` and the test runner with fakes, so they run in milliseconds.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.3", "1.4", "1.5", "1.6", "1.7"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["2.2", "3.1", "5.1"] },
    { "id": 3, "tasks": ["2.3", "3.2", "5.2"] },
    { "id": 4, "tasks": ["2.4", "3.3", "5.3", "6.1"] },
    { "id": 5, "tasks": ["2.5", "6.2", "7.1"] },
    { "id": 6, "tasks": ["2.6", "7.2"] },
    { "id": 7, "tasks": ["2.7", "7.3"] },
    { "id": 8, "tasks": ["2.8", "7.4"] },
    { "id": 9, "tasks": ["2.9", "7.5"] },
    { "id": 10, "tasks": ["2.10", "4.1"] },
    { "id": 11, "tasks": ["2.11"] },
    { "id": 12, "tasks": ["2.12"] },
    { "id": 13, "tasks": ["8"] },
    { "id": 14, "tasks": ["9.1"] },
    { "id": 15, "tasks": ["9.2"] },
    { "id": 16, "tasks": ["9.3", "9.4"] },
    { "id": 17, "tasks": ["9.5", "9.6"] },
    { "id": 18, "tasks": ["9.7", "9.8"] },
    { "id": 19, "tasks": ["10.1"] },
    { "id": 20, "tasks": ["10.2", "11.1"] },
    { "id": 21, "tasks": ["12"] },
    { "id": 22, "tasks": ["13.1"] },
    { "id": 23, "tasks": ["13.2"] },
    { "id": 24, "tasks": ["13.3"] },
    { "id": 25, "tasks": ["13.4"] },
    { "id": 26, "tasks": ["14.1"] },
    { "id": 27, "tasks": ["14.2"] },
    { "id": 28, "tasks": ["14.3"] },
    { "id": 29, "tasks": ["15.1"] },
    { "id": 30, "tasks": ["15.2"] },
    { "id": 31, "tasks": ["15.3"] },
    { "id": 32, "tasks": ["16.1"] },
    { "id": 33, "tasks": ["16.2"] },
    { "id": 34, "tasks": ["17.1", "17.2"] },
    { "id": 35, "tasks": ["17.3"] },
    { "id": 36, "tasks": ["18.1"] },
    { "id": 37, "tasks": ["18.2"] },
    { "id": 38, "tasks": ["19"] },
    { "id": 39, "tasks": ["20.1", "20.2"] },
    { "id": 40, "tasks": ["20.3"] },
    { "id": 41, "tasks": ["20.4"] },
    { "id": 42, "tasks": ["21"] }
  ]
}
```
