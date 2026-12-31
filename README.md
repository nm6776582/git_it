# Evidence Loop — PLE engineering agent harness

**Development release. This repository is not yet a complete competition submission.**
The complete 29-task evaluations, measured figures, final writeup and genuine
unpacked artifacts are pending. No engineering score gain is claimed.

Evidence Loop solves physical-engineering tasks through a WebSocket bridge to
an isolated task environment. One declared model reads original project inputs,
keeps source and calculation records, runs task-local tools, packages deliverables,
and performs a fresh review with bounded repair. Gates check file structure and
handoff consistency; they do not certify engineering safety or correctness.

![Architecture](docs/architecture.png)

## Runtime

- `serve.py` and `bridge.py`: task protocol, WebSocket service and cancellation.
- `harness.py`, `prompts.py`, `workflow.py`: budgets, staged work and persistent records.
- `document_tools.py`, `geometry_tools.py`: document/spreadsheet and IFC extraction.
- `numerics.py`, `numerical_tools.py`: generic membrane/bar/spring numerics and installation.
- `package_tools.py`, `completion.py`: real output files, archive checks and completion gates.
- `model.py`: streaming OpenAI-compatible calls, usage accounting and bounded retries.

Early ZIP rendering is reserved for ZIP-only output contracts. Direct Python,
IFC, PDF and mixed deliverables retain the ordinary calculation/package flow.
The numerical kernel stores no task geometry, material values or answer tables.
Input units, coordinate basis, signs, acceptance limits and engineering judgment
remain the responsibility of the task-solving workflow.

## Run with the official competition kit

Clone the official `google-research/ple` repository and follow the setup in
`physical-engineerings-last-exam`. From that kit directory, run:

```sh
uv run python -m kit validate /path/to/git_it
uv run python -m kit check /path/to/git_it
uv run python eval/run.py /path/to/git_it
uv run python -m kit artifacts /path/to/git_it
```

The root `submission.yaml` provisionally declares
`google-cloud/gemini-3.1-pro-preview`. It has not been called during this local
study. A compatible authorized evaluation proxy is required to test that
sponsored declaration; no personal keys are included. The kit injects the model
name, URL and key through `MODEL_*` / `OPENAI_*` environment variables.

For local development, use a separate checkout/copy with the example
`examples/submission.local.yaml` as its root `submission.yaml`, then follow the
kit's `--model-base-url` and private `--env-file` instructions. The example is a
local Qwen profile; its placeholder URL is not a live server. Keep credentials
outside the repository. The Splash thinking-budget extension appears only in
that local profile, not the sponsored declaration.

## Verification and research status

Run the included synthetic protocol, completion and workflow tests:

```sh
uv run --with 'openai>=1.75,<3' --with 'websockets>=14,<16' python -m unittest discover -s tests
```

The independent numerical fixture needs NumPy/SciPy in a disposable environment:

```sh
uv run --with numpy --with scipy python scripts/check_numerics.py
```

The unchanged runtime source passed local Qwen kit build, endpoint, listen,
smoke and MCP checks. That is not a runtime test of the declared sponsored model,
a complete dev evaluation, or validation of engineering deliverables. Runtime
file hashes are recorded in `docs/source-provenance.json`.

The ongoing study freezes the same runtime files for Qwen4-35B-A3B and locally
quantized Google Gemma 4 26B A4B QAT at 64- and 100-call budgets. Both use the
same local Gemma vision-capable rubric judge. Local scores approximate official
judging and will be disclosed with actual measured coverage and token/runtime
proxies once complete. Interrupted/setup-only trials have no measured score.

A preceding full wind trial scored 0.000 and left numerical schedules empty.
Generic numerical diagnostics and file-format checks do not establish a PLE
score improvement. Full-dev comparisons and failure figures are still pending.

Gated original task inputs, private task-specific probes, credentials and local
working directories are excluded. Artifacts will be included only through the
official evaluator's export, preserving the actual outputs and failures.

For the local transport and ARM/amd64 setup repairs and their synthetic checks,
see [Local kit fixes](docs/local-kit-fixes/README.md). The kit's full-dev runtime
needs at least 16.25 GB allocated to Docker; our approved setting is 17 GiB.

Software is MIT licensed (LICENSE). Original documentation/research figures are
CC BY 4.0 (LICENSE-DOCUMENTATION). Upstream kit patch portions retain Apache-2.0.
