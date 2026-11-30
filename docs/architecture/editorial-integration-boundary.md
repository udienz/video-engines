# Editorial Integration Boundary

**Status:** Proposed baseline  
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

Do not create a second topic catalog, duplicate brand policies, or use Git commits as runtime workflow state.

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
5. Mandatory human review before handoff for substantive religious content: a knowledgeable subject-matter reviewer assesses the relevant religious context and sources, then the single explicitly designated owner for that channel records final approval. The reviewer need not belong to the religion being discussed. Other managers/operators may assist but cannot provide final approval unless assigned as that channel's owner in channel configuration. Channel configuration is the authoritative source for resolving the active owner; the approval record must retain the channel ID and exact owner-assignment/configuration revision or stable assignment reference. Any owner reassignment or time-bounded delegation must be an explicit, scoped, auditable channel-configuration change. The technical design will determine which service owns the configuration record. Other configured high-risk categories follow their own designated approval authority.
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
- For religious content, retain the subject-matter reviewer's identity, relevant expertise/context, findings, and recommendation, plus the channel ID, designated owner's identity, exact owner-assignment/configuration revision or stable assignment reference, final decision, timestamp, and rationale. Retain any explicit delegation or reassignment reference and its scope/validity.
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
- Define the channel-configuration contract used to resolve one active owner, including assignment revisioning, explicit reassignment/delegation, and immutable approval-time snapshots.
- Add contract tests only after the design is approved.

**No implementation is authorized by this document.** Do not create endpoints, database tables, migrations, workers, or runtime code based solely on this proposal.

## Remaining design questions

Exact per-deliverable required files, reviewer independence and calibration, high-risk categories requiring human review, rights metadata by asset class, authentication, synchronous/asynchronous intake, and detailed correlation semantics remain to be reviewed before implementation.
