# Editorial Integration Boundary

**Status:** Accepted boundary (2026-12-01). The Balanced handoff policy stays a proposal owned by `video-editorial`.  
**Related repository:** udienz/video-editorial  
**Canonical editorial handoff proposal:** [Editorial-to-Engine Handoff Contract](https://github.com/udienz/video-editorial/blob/main/docs/architecture/editorial-to-engine-handoff.md)  
**Automated decision policy:** [Automated Editorial Handoff Policy](https://github.com/udienz/video-editorial/blob/main/docs/architecture/automated-editorial-handoff-policy.md)

## Purpose

This document records the responsibility boundary between editorial preparation and the production platform. It is an architecture note only. It does not define application code, database migrations, API endpoints, or final JSON Schemas.

## Ownership

- Video Editorial owns brand rules, taxonomy, topics, concepts, research, claims, sources, story treatments, scripts, storyboards, deliverable briefs, reviewer records, and editorial handoff decisions.
- Video Engines owns intake validation, operational episode/job records, workflow state, task orchestration, worker scheduling, artifact registration, QC, production approvals workflow, and publishing execution.
- Artifact Storage owns file bytes and storage replicas; Video Engines owns artifact metadata and lifecycle integration.
- Video Engines packages/contracts/ will own the technical API, event, job, task, artifact, and intake-decision receipt schemas.
- Video Editorial schemas/ and its architecture policy documents own editorial entity schemas, package content definitions, reviewer outputs, and handoff policy definitions.

Do not duplicate brand policies or keep two catalogs for one Video. For a Video with `owner = git`, Git holds the editorial record and commits are not runtime workflow state. For a Video with `owner = studio`, the Studio module in PostgreSQL holds the topic, deliverable, and handoff records and runs the editorial workflow state ([Studio module](../decisions/mvp-studio-module.md)).

## Integration unit

The expected intake unit is a versioned **Deliverable Package**. A topic or editorial concept alone is not a production job. One concept may generate multiple deliverables, each with different duration, aspect ratio, language, audience, and platform targets.

The engine must not assume:
- A universal 120-second duration
- A universal 9:16 aspect ratio
- YouTube Shorts or Instagram Reels as mandatory destinations
- A particular rendering engine or AI provider

These are deliverable/job parameters.

## Automated editorial handoff

The proposed default is the Balanced policy defined in Video Editorial. Editorial handoff can be automatic; a per-package human approval is not mandatory when the policy evaluator has returned AUTO_ACCEPT for the exact immutable package revision.

The editorial decision workflow is documented in the [Automated Editorial Handoff Workflow](https://github.com/udienz/video-editorial/blob/main/docs/architecture/automated-editorial-handoff-workflow.md) and includes:
1. Topic discovery and initial assessment, which do not by themselves authorize handoff.
2. Claim-level evidence review, editorial quality assessment, and AntiSlop checks.
3. A separate AI reviewer instance with isolated context when material reviewer disagreement is detected; a different provider/model is optional, not required.
4. An editorial quality score of at least 85/100, in addition to every hard gate.
5. Mandatory human review before handoff for substantive religious content: a knowledgeable subject-matter reviewer assesses the relevant religious context and sources, then the project owner records final approval. The reviewer need not belong to the religion being discussed. For the initial MVP, the project has one user/owner. Multi-user ownership, channel-level owner assignment, delegation, and reassignment are deferred design topics, not MVP requirements. Other configured high-risk categories follow their own designated approval authority.
6. Policy evaluation producing AUTO_ACCEPT, HOLD, or REJECT.
7. A durable decision record bound to package_id, package_revision, contract version, policy version, and rubric version.

Only AUTO_ACCEPT or an explicitly recorded authorized override may issue APPROVED_FOR_HANDOFF for that exact package revision. HOLD and REJECT are never eligible for intake. A material package change requires a new immutable revision and new evaluation.

Reviewer agreement is not proof of factual correctness. Factual claims must be decided from traceable evidence, not majority vote. If a material factual disagreement remains unresolved after the independent second review, the package stays on HOLD. An editorial score of 85 or above does not override failed hard gates or mandatory human review. For religious content, owner approval is the final human authorization and does not replace the required subject-matter review.

## Expected intake behavior

The eventual intake design should:
1. Validate the package contract family and version.
2. Validate the handoff decision reference, outcome, policy version, and binding to the exact package revision.
3. Validate required fields, references, revisions, and package contents.
4. Preserve source package identity, reviewer provenance, decision record, and policy version.
5. Create engine-owned operational records without modifying editorial source files.
6. Resolve all required assets through Artifact Storage and verify their immutable identity and integrity metadata.
7. Return a structured intake result, including validation errors, warnings, decision correlation, and engine identifiers.

Every required asset must already be registered in Artifact Storage before automatic editorial handoff. Engine intake must independently verify that references resolve; it must not trust an editorial assertion alone.

Re-importing the same package revision should be idempotent. A new editorial revision must not silently overwrite a running or completed production. An editorial AUTO_ACCEPT is not a command to skip engine intake validation.

## Lifecycle separation

Editorial handoff approval is distinct from Video Engines production QC and publishing authorization. Video Engines owns production state transitions and must retain its separate approval controls before publication. Automatic editorial handoff does not authorize automatic publication.

## Audit and security requirements

- Preserve immutable reviewer reports and decision records, including policy version and reason codes.
- For religious content, retain the subject-matter reviewer's identity, relevant expertise/context, findings, and recommendation, plus the project owner's identity, final decision, timestamp, rationale, and exact package revision. Multi-user assignment/delegation audit details are deferred.
- Record any human override or policy exception with actor, timestamp, reason, scope, and package revision.
- Treat package content, reviewer output, prompts, URLs, and metadata as untrusted input.
- Never execute embedded package scripts or commands.
- Do not allow reviewer disagreement to be resolved by repeated attempts until a favorable result appears.
- Keep all intake decisions and retries attributable and idempotent.

## Technical contract work to be done by Claude Code

Before implementation, Claude Code should:
- Review the editorial handoff contract and Balanced policy; identify ambiguities.
- Propose versioned machine-readable schemas under packages/contracts/.
- Define intake API and response semantics, including AUTO_ACCEPT, HOLD, REJECT, and authorized override references.
- Define reviewer/decision provenance and policy-version binding.
- Define idempotency, immutable revision, and stale-decision behavior.
- Define Artifact Storage transfer, immutable reference, and integrity semantics.
- Define security validation and authorization requirements.
- Keep identity and authorization boundaries extensible so future multi-user support is possible, but do not implement user invitations, role management, per-channel ownership, delegation, or approval hierarchy in the MVP.
- Add contract tests only after the design is approved.

**Decision (2026-12-01).** We accepted the ownership split, the Deliverable Package as the unit that crosses over, idempotent import by package ID and revision, and the separation between editorial approval and publishing. Packages reach the engine automatically from a pipeline in `video-editorial` through a service credential. See [MVP Editorial Intake](../decisions/mvp-editorial-intake.md). Intake is designed and built in issue #71 (Milestone 6). We first planned to merge its design note before any intake code, and later decided to ship both in one pull request. The note is [Editorial Intake](editorial-intake.md): it answers authentication, synchronous intake with retries, the mapping of a decision record, and correlation IDs.

## Remaining design questions

Exact per-deliverable required files, reviewer independence and calibration, high-risk categories requiring human review, and rights metadata by asset class remain open. Authentication, synchronous intake, and correlation are answered in [Editorial Intake](editorial-intake.md).
