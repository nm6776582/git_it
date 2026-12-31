# Local kit setup repairs

These repairs target the official competition kit tree at source revision
`40357c967e22240509792623c54ffd4a61e044d3`. They change setup/transport handling, not task inputs,
grading logic, thresholds, model budgets or agent time limits.

- `resilient-local-setup.patch`: preserve partial pinned downloads, checkpoint
  completed task packages, bound transport retries and image-build retries,
  validate cached task-image architecture, and build explicitly for the kit's
  `linux/amd64` platform. ARM caches are rebuilt for the evaluator platform.
- `harbor-amd64-sidecar.patch`: build Harbor 0.20.0's egress sidecar for the same
  platform as its Compose services, rather than the Mac's native ARM platform.

From the matching kit directory, apply each patch with `git apply` using its
path in this repository. The combined setup patch includes the older resumable
fetch repair; do not apply that older download-only patch as well.

Copy the three synthetic tests into the kit's `local_checks/`. The download and
image checks run with the kit interpreter; the sidecar check runs with the
Python interpreter belonging to the installed Harbor environment. Seven
image/transport/platform checks, four download checks and one sidecar check
passed. The fixtures use fake paths/downloads and mocked builds; they contain
no original tasks, grader code, reference outputs or benchmark answers.

The real kit runtime check passed build/model/listen/smoke/MCP on the unchanged
local-model harness source. A real rebuilt task image was inspected as
`linux/amd64`. These are setup checks, not measured engineering scores.
The official kit recommends at least 6 CPUs and 16.25 GB Docker memory for the full
dev set. Our Desktop memory setting was raised to 17 GiB after user approval;
local runtime remains hardware-dependent, especially with amd64 emulation.

Upstream portions remain Apache-2.0; see LICENSE-UPSTREAM. The original
explanatory documentation is CC BY 4.0. No Docker image, volume or container is
removed by the patches. Existing successful layer caches are retained.
