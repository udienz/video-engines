# UI Design & Implementation Guardrails

## Core Principle

**Never invent UI inputs, options, defaults, constraints, or capabilities that are not supported by the actual backend, API contracts, configuration, or documented business rules.**

The UI must reflect the actual capabilities of the system.

The backend is the source of truth. The UI is responsible for presenting those capabilities accurately and preventing invalid user input.

A visually attractive UI is not acceptable if it introduces invalid configurations, unsupported workflows, or production failures.


## 1. Inspect Before Designing

Before creating or modifying any UI:

1. Inspect the existing backend implementation.
2. Inspect API endpoints, request/response schemas, and validation rules.
3. Inspect existing configuration and provider capabilities.
4. Identify which values are dynamically supplied by the server.
5. Identify required fields, optional fields, defaults, and dependencies.
6. Reuse existing components, API clients, and data models whenever possible.

Never assume an endpoint, capability, model, provider, or configuration exists without verifying it.

If the required information is unavailable, investigate the existing implementation first. Do not invent placeholder values to complete the design.

## 2. Field Classification

Every UI field must belong to one of these categories:

### A. Server-defined values

Examples:
- AI providers
- TTS models
- Voice IDs
- Image generation models
- Video rendering engines
- Supported codecs and formats

Rules:
- Fetch available options from the server or the authoritative provider capability endpoint.
- Use the server-provided identifier/value when submitting data.
- Display human-readable labels separately from internal identifiers.
- Never hardcode an independently maintained list of options.
- Never use arbitrary text input when the server already exposes a finite set of valid options.
- Do not invent fallback options when the server is unavailable.

### B. Constrained user inputs

Examples:
- Duration
- Scene count
- Frame rate
- Bitrate
- Timeout
- Concurrency

Rules:
- Follow actual backend validation and business rules.
- Respect minimum, maximum, step, units, and precision.
- Use suitable controls such as number inputs, sliders, or dropdowns.
- Do not introduce constraints that differ from backend rules.
- Validate before submission and handle backend validation errors.

### C. Free-form user inputs

Examples:
- Project name
- Video title
- Description
- Scene brief
- Prompt

Rules:
- Use text input or textarea where appropriate.
- Apply only documented validation constraints.
- Do not unnecessarily restrict legitimate user input.

### D. System-managed values

Examples:
- Job status
- Render progress
- Revision ID
- Pipeline state
- Resource availability

Rules:
- Display as read-only information unless the backend explicitly supports modification.
- Never present system-managed values as editable user inputs.

## 3. Dynamic Options and Server Integration

For all server-defined values:

- Use the existing API or configuration mechanism.
- Load options dynamically.
- Show loading, empty, error, and unavailable states.
- Handle stale or no-longer-supported selections.
- Do not silently substitute a different value.
- Do not silently submit a hardcoded default.
- Preserve existing valid selections when appropriate.
- Disable dependent actions when required configuration is invalid or unavailable.

If an authoritative options endpoint does not exist:

1. Inspect whether the backend already exposes the information elsewhere.
2. Determine whether a small backend capability endpoint is needed.
3. Prefer extending an existing API over introducing unnecessary endpoints.
4. Never solve missing backend capabilities by inventing frontend-only options.

## 4. Validation Must Exist at Both Layers

Frontend validation improves UX but does not replace backend validation.

Frontend:
- Prevent obviously invalid submissions.
- Explain validation errors clearly.
- Keep values consistent with server-defined capabilities.

Backend:
- Validate every submitted value.
- Reject unsupported providers, models, identifiers, and configurations.
- Return structured and actionable validation errors.

Never assume frontend validation alone guarantees production success.

## 5. Dependency-Aware UI

Some fields depend on other fields.

Examples:
- Available models depend on the selected provider.
- Available voices depend on the selected TTS model.
- Rendering options depend on the selected engine.
- Supported formats depend on the selected provider or engine.

Rules:
- Load dependent options using the actual dependency.
- Clear or revalidate selections when their parent configuration changes.
- Never retain a selection that is no longer valid.
- Avoid unnecessary API calls and duplicated state.

## 6. Design Without Introducing New Problems

The objective is to improve usability without introducing additional system complexity.

Rules:
- Preserve existing working workflows.
- Prefer existing components and patterns.
- Do not introduce unnecessary configuration fields.
- Do not duplicate settings already managed elsewhere.
- Do not create new APIs, abstractions, state management layers, or dependencies without a concrete need.
- Do not change backend behavior merely to accommodate an arbitrary UI design.
- Do not hide important configuration or validation requirements behind misleading UI defaults.
- Do not introduce controls that look functional but have no real backend implementation.

A simpler, accurate UI is better than a sophisticated but misleading UI.

## 7. Error Handling and Production Safety

Before allowing a production action:

- Ensure all required configuration is present.
- Ensure server-defined values are valid and available.
- Ensure dependent selections are compatible.
- Handle server-side validation errors.
- Explain failures in terms users can understand.

Invalid configurations must be detected before expensive production work begins whenever possible.

Never silently fall back to an unsupported configuration.

## 8. Definition of Done

A UI change is complete only when:

- Every field has an identified source of truth.
- Every server-defined option comes from an authoritative source.
- Every constrained input follows actual business rules.
- Frontend and backend validation are consistent.
- Dependent fields behave correctly.
- Loading, empty, error, and unavailable states are handled where applicable.
- No unsupported options or invented defaults have been introduced.
- Existing workflows remain functional.
- Relevant tests cover the critical validation and integration paths.

## Final Rule

**Do not optimize for how the UI looks before establishing what the system actually supports.**

Understand the backend contract first, design the UI second, and implement it third.

Never create a new problem while trying to improve the design.
