# Editorial Integration Boundary

**Status:** Proposed baseline  
**Related repository:** `udienz/video-editorial`  
**Canonical editorial handoff proposal:** [Editorial-to-Engine Handoff Contract](https://github.com/udienz/video-editorial/blob/main/docs/architecture/editorial-to-engine-handoff.md)

## Purpose

This document records the responsibility boundary between editorial preparation and the production platform. It is an architecture note only. It does not define application code, database migrations, API endpoints, or final JSON Schemas.

## Ownership

- Video Editorial owns brand rules, taxonomy, topics, concepts, research, claims, sources, story treatments, scripts, storyboards, and deliverable briefs.
- Video Engines owns intake validation, operational episode/job records, workflow state, task orchestration, worker scheduling, artifact registration, QC, approvals workflow, and publishing execution.
- Artifact Storage owns file bytes and storage replicas; Video Engines owns artifact metadata and lifecycle integration.
- Video Engines `packages/contracts/` will own the technical API, event, job, task, and artifact schemas.
- Video Editorial `schemas/` will own editorial entity schemas and editorial package content definitions.

Do not create a second topic catalog, duplicate brand policies, or use Git commits as runtime workflow state.

## Integration unit

The expected intake unit is a versioned **Deliverable Package**. A topic or editorial concept alone is not a production job. One concept may generate multiple deliverables, each with different duration, aspect ratio, language, audience, and platform targets.

The engine must not assume:
- A universal 120-second duration
- A universal 9:16 aspect ratio
- YouTube Shorts or Instagram Reels as mandatory destinations
- A particular rendering engine or AI provider

These are deliverable/job parameters.

## Expected intake behavior

The eventual intake design should:
1. Validate the package contract family and version.
2. Validate required fields, references, revisions, and package contents.
3. Preserve source package identity and provenance.
4. Create engine-owned operational records without modifying editorial source files.
5. Register transferred files through Artifact Storage.
6. Return a structured intake result, including validation errors and warnings.

Re-importing the same package revision should be idempotent. A new editorial revision must not silently overwrite a running or completed production.

## Lifecycle separation

Editorial approval for production handoff is distinct from Video Engines' production approval and publishing approval. Video Engines owns production state transitions and must preserve an explicit human approval gate before publication.

## Technical contract work to be done by Claude Code

Before implementation, Claude Code should:
- Review the editorial handoff proposal and identify ambiguities.
- Propose versioned machine-readable schemas under `packages/contracts/`.
- Define intake API and response semantics.
- Define idempotency and revision behavior.
- Define Artifact Storage transfer and reference semantics.
- Define security validation and authorization requirements.
- Add contract tests only after the design is approved.

**No implementation is authorized by this document.** Do not create endpoints, database tables, migrations, workers, or runtime code based solely on this proposal.

## Open decisions

Transport mechanism, authentication, required package files, editorial eligibility states, synchronous/asynchronous validation, and asset-rights requirements remain open until reviewed and accepted.
