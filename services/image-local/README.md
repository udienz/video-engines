# image-local

Local image generation on the host's Intel iGPU (UHD Graphics 630, Gen9.5) through OpenVINO
GenAI, served over the same OpenAI image contract the Studio runner already calls.

- `server.py`: HTTP server. `GET /v1/models`, `POST /v1/images/generations` (synchronous,
  `b64_json` only, one image at a time), `GET /healthz`, `GET /readyz`. Standard library only;
  OpenVINO is imported when the model loads so the request handling can be tested without it.
- `Dockerfile`: Ubuntu 22.04 with the legacy Intel compute runtime pinned to the last release
  that supports Gen9, and `openvino-genai==2025.3.0`.

It is not a uv workspace member: no shared package is imported, and the container installs the
engine itself. Tests live in `tests/unit/test_image_local_server.py`.

Run it through the `image-local` Compose profile, not by hand; the runbook
(`docs/runbooks/image-generation-local.md`) has the commands, the Studio settings, the measured
benchmark and the rollback.
