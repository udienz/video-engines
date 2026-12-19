# Declarative Studio scenes

Accepted on 2026-12-16 for [issue #412](https://github.com/udienz/video-engines/issues/412), following the [W9 survey](2026-12-15-studio-any-idea-w9-survey.md).

We chose a single versioned scene format for 2D, 2.5D and Full 3D. The same Three.js renderer draws flat, layered and perspective scenes. The existing v5 and v6 bundle contracts carry Compose as an additional template. Existing templates keep their current contracts.

Editorial chooses a reviewed template when it covers the requested scene. Otherwise it writes declarative geometry, hierarchy and motion. A v5 bundle with any scene that needs Compose uses Compose throughout. A v6 bundle may mix Compose with its existing shot types. Missing library coverage is a reason to compose the scene. Editorial still escalates unsourced core claims, invalid or unsafe input and policy violations.

The [render bundle contract](../architecture/render-bundle.md#compose1-schema-5-and-6) defines the data, resolution limits and routing. Procedural figures cover characters outside the fixed cast when the brief or scene requires a character. Generic mascots and presenters are not a default for scientific or other subject-focused scenes; depict the subject and its mechanism instead. This is an authoring policy, not a bundle validation rule, so existing figures and intentional storytelling remain supported. Images attached to a character are deferred. The owner scene picker excludes Compose because its scalar form cannot author a graph.

Engines owns the standard library validator. Editorial ships a byte-identical copy and shared fixtures. The renderers share byte-identical source files in both Remotion trees. The worker checks for static motion and records a warning without blocking the workflow.

Production rollout follows green, merged Engines, Editorial and cache fixes. Acceptance retries the existing Studio task and uses the required QC and clip review evidence, with publication excluded.
