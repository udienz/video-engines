# Editorial Packages from Outside Agents

- Status: Accepted
- Decision date: 2026-12-25
- Scope: How an agent that runs outside Video Engines hands over finished editorial work
- Issue: [#658](https://github.com/udienz/video-engines/issues/658)
- Guide: [Editorial Submission](../architecture/editorial-submission.md)

## Context

A `develop` task needs an editor session on the runner host, with that host's CLI and AI connection. An agent on another machine can already do the same writing. The existing `POST /v1/studio/requests` only asks Studio to write; it cannot take a finished script.

## Decision

We added one API for finished packages, `/v1/studio/editorial`, inside the Studio module.

- **Studio stays the only catalog.** A submission becomes an ordinary Video with `owner = studio`. From the package step on, nothing in the code knows that it came from outside.
- **The `develop` task is born claimed and completed in one transaction.** It has a real attempt, with runner `external:<name>`, so history, audit and the workflow code are the same as for a session. It is never `queued`, so no runner can claim it.
- **The checks are the runner's checks.** The API image carries `runner/scripts/studio_check.py` and runs it in a bounded subprocess. We rejected a second implementation in the API, because the two would drift apart.
- **All or nothing.** A refused submission leaves no Video, request or used key.
- **A credential scope of its own, `editorial_submit`.** The name of the credential is the sender. The owner makes and revokes tokens in the dashboard; only a hash is stored.
- **The QA note belongs to the sender.** Studio needs the file for its handoff and stores it as the sender's statement.
- **A picture is its own request, before the package.** The package stays text of at most 2 MiB, which is what the edge proxy lets through, and a failed upload costs one picture. Base64 inside the envelope would have needed a larger limit at the edge for every request. The upload is a `POST` because the edge forwards only `GET` and `POST` to these routes.
- **Studio writes the picture's paperwork.** The sender names the scene and the source; Studio writes the scene's `assets`, the asset manifest and the credit line, in the form its own sessions use. A sender who had to write a checksum table by hand would get it wrong.
- **Publishing rules do not change.** A sender has no field that touches them.

## Consequences

- Creating Videos from outside no longer needs a CLI on our hosts. Studio's own sessions, scene pictures, repairs and revisions still do.
- An outside agent decides by itself whether two topics mean the same. Studio only refuses equal titles.
- It takes short and long presets (long since 2026-12-25). The first version took short presets and text documents only; pictures were added on the same day.
- A picture that was uploaded and never used stays in artifact storage, as one a runner uploaded does. Nothing removes either today.
- Production serves `/api/v1/studio/editorial/` on the LAN and over WireGuard since 2026-12-25. The edge nginx of the host forwards that one path to the API and refuses every other source. The public address still answers 404, and so does the rest of `/api/v1/studio/`.
- The runner's `scripts`, `schemas`, `config` and `templates` folders are now part of the API image, so a change to the checks needs a new API image as well as a new runner bundle.
