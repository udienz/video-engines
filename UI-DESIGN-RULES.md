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

## 8. Design From the Existing Interface

Before adding or changing a screen, look at the screens next to it and at what they are built from:
shared primitives in `apps/dashboard/src/components/ui/`, shared parts in `src/ui/parts.tsx` and
`src/ui/views/SectionCard.tsx`, theme tokens in `src/style.css`, and the icons in `src/ui/icons.tsx`.

- Reuse those components. Extend a shared primitive only when a real need justifies it; do not
  copy it, start a second design system, add a UI or CSS framework, or redesign a working page.
- No visibly unstyled browser-default controls, raw placeholders, debug output or temporary
  layouts treated as finished. A semantic native control is fine when it is styled like the rest.

## 9. Visual and Interaction Standards

- Use the theme tokens for type, spacing, borders, colors and states. Keep light and dark themes;
  no hardcoded theme colors.
- Labels, actions, focus, validation, loading, empty and error states must be understandable. No
  decoration or copy without a practical use.
- Every dropdown is searchable. Use `NativeSelect` (`components/ui/native-select.tsx`) for a list of
  choices: it adds the search and keeps the native value, label and validation. Never a bare
  `<select>`. A free-text field with suggestions may use a `<datalist>`.
- Desktop and mobile without clipping or page overflow; keyboard and touch; meaningful labels;
  sufficient contrast; status never by color alone.
- All visible text goes through the translation function, in both languages.

Traps that have happened here:

- `.panel-head p` is hidden on phones, so information a user needs cannot live only in a card
  header note.
- An unknown icon name draws a circle without an error. Look at the rendered icon.
- A control disabled while its request runs loses the keyboard focus, and a closing dialog returns
  focus to a trigger that may be gone. jsdom shows neither.
- With the sidebar open, three columns wrap their labels at 768 px. Check that width too.
- A `<details>` whose open state follows data closes when the data is deleted.
- A refusal because of the user's role is a sentence, not an error code.
- Put a secret next to the address it is sent to.

## 10. Definition of Done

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
- The changed screens were looked at in a real browser. For broad UI work use phone and desktop,
  light and dark, English and Indonesian; for a local change test the cases that matter and say
  which were left out.
- Known gaps are written down. If no browser or environment was available, say that the visual
  check did not happen; passing code tests does not establish it.

## Final Rule

**Do not optimize for how the UI looks before establishing what the system actually supports.**

Understand the backend contract first, design the UI second, and implement it third.

Never create a new problem while trying to improve the design.
