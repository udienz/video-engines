# Science Documentary profile

Applies when explicitly selected by `/video science short`,
`/video science long`, when a Deliverable names this profile, or when the
daily scheduler selects it for a Topic whose `taxonomy.primary_domain` is
`SCI` or a descendant domain beginning with `SCI.`. It is an editorial mode
within the existing `/video` workflow, not a new pipeline.

## Read only what the current stage needs

Do not load this whole reference in every sub-skill or agent context. Locate
the headings with `Grep` and read only the relevant section:

| Stage | Sections |
|---|---|
| Router | Format and duration |
| Researcher | No full profile; use the research capsule from video-brief |
| Brief | Storytelling; Scientific integrity and review; Format and duration only if the execution envelope is incomplete |
| Outline | Storytelling; Format and duration |
| Writer | Creative identity; Storytelling; Narration and voice direction |
| Scene | Visual direction; soundbites only when the brief includes one |
| Reviewer | Scientific integrity and review; Format and duration |

The orchestrator passes the selected format and explicit target duration in
the execution envelope. A child stage must not re-decide them.


## Creative identity: Conversational Intellectual Wonder

A popular-science narrator invites the audience to think alongside them:
intelligent, warm, curious, expressive, and clear. Avoid a formal lecture,
newsreader delivery, or continuous movie-trailer drama.

Use cinematic documentary imagery and purposeful scientific visualization,
conversational Indonesian narration, selective authentic expert soundbites,
progressive curiosity, conceptual escalation, and reflective payoffs. Adapt
visual language to the subject. Do not copy another creator's script, voice
identity, edit, or distinctive shot sequence.

## Storytelling

Use a flexible narrative grammar, not a mandatory formula:

1. Curiosity hook: a concrete observation, surprising question, paradox, or consequence.
2. Familiar anchor: connect the idea to something the audience knows.
3. Question and investigation: establish what the story is trying to understand.
4. Scientific explanation: reveal the mechanism in accessible steps.
5. Evidence: use observations, experiments, data, primary sources, or expert testimony.
6. Conceptual escalation: reveal a wider implication without exaggeration.
7. Wonder and reflection: let the idea land; use a purposeful pause or restrained visual beat.
8. Payoff or next curiosity: resolve the promise or open a genuinely connected question.

Useful transitions include familiarity → question → explanation → contradiction
→ reveal, and explanation → unexpected implication → wonder → new curiosity.
Do not force a twist or philosophical conclusion unsupported by evidence.

## Format and duration

### Science Short
- Vertical 9:16, 1080x1920, normally 30 fps.
- Hard maximum 180 seconds; no minimum duration.
- This profile overrides the shared 120-second Short default: make the shortest
  complete version that preserves the central question, necessary explanation,
  evidence, and payoff. There is no minimum duration; never pad toward 120 seconds.
- If it exceeds 180 seconds, tighten the story or propose Long-form. Do not
  unnaturally accelerate speech or remove essential context.

### Science Long
- Landscape 16:9, 1920x1080, normally 30 fps.
- Around 10 minutes is an editorial target, not a fixed acceptance threshold.
- Let evidence and narrative scope determine duration. Shorter is preferable
  to repetition or filler; longer is acceptable when genuinely needed.
- Organize by chapters for review and resumability.

## Narration and voice direction

Keep one consistent narrator identity. Vary delivery by rhetorical purpose:

| Mode | Direction |
|---|---|
| `conversational` | Natural and direct; establish familiarity |
| `curious` | Open a question; lift energy slightly |
| `explanatory` | Stable pace and precise articulation |
| `assertive` | Firmly state a supported fact, not aggressively |
| `wonder` | Measured and slightly slower for scale or surprise |
| `reflective` | Calm and restrained; give an implication room |
| `playful` | Light transition or gentle humor |
| `reveal` | Selective emphasis and purposeful pause |

Voice-direction notes are production intent, not spoken text. Store them in the
optional top-level `video.voice_direction` object in `scenes.json`, keyed by
scene ID (for example `video.voice_direction.S1`). This may coexist with
`video.visual_plan`. Keep voice direction separate from narration so transcript
matching and captions remain exact. Annotate only useful delivery, relative
pace, one or two emphasis targets, and pause intent. The existing bundle builder
projects only production fields into `bundle.json`; this editorial-only key
must never be copied into the bundle or sent to Video Engines.
Do not insert acting tags or SSML unless the current TTS contract explicitly
supports them. Do not claim F5-TTS supports emotion, pitch, or pause controls
without a verified contract and tested output. Production narration remains
owned and synthesized once by the existing Video Engines path.

## Third-party soundbites and archival voices

A soundbite is an authentic excerpt from an identifiable interview, lecture,
conference, documentary, archival recording, or other source. Use it only when
it adds expertise, first-hand experience, historical context, or a perspective
the narrator cannot supply. It is not decorative bilingual narration.

For every candidate, record speaker and verified role, source title/publisher
and canonical URL, exact transcript and original language, in/out timecodes,
surrounding context, rights holder, license or permission, allowed commercial
and derivative use, attribution, access date, and checksum/asset ID when
acquired. Preserve context; never splice words to alter meaning, fabricate a
quote, clone a speaker, or present synthetic/dubbed speech as the real person.
Use translated subtitles where useful and identify the original language.

Include source audio in the production master only if the current Video Engines
contract and implemented worker explicitly support ingestion, rights metadata,
synchronization, and mixing. Otherwise keep it as research material and omit it
from the master. Do not invent contract fields or fake a soundbite with TTS.

## Visual direction

Classify shots by editorial role:
- Hero footage: establishes scale, place, or atmosphere.
- Explanatory footage: shows a real process or phenomenon.
- Evidence/archival footage: documents the event, person, observation, or experiment.
- Scientific illustration: explains an abstract mechanism, relationship, equation, or scale.
- Procedural animation: demonstrates change, motion, geometry, or process.

Search for suitable real imagery before generating illustrative material, using
the repository's existing discovery and judging workflow. Assess relevance,
focus, exposure, composition, motion, authenticity, resolution, and rights;
do not select a weak match solely because its keywords fit. Use evidence-
appropriate assets for evidence claims. Label simulations, reconstructions,
and conceptual diagrams honestly. Prefer 4K when genuinely available; Full HD
is acceptable when it is the best verified source.

## Scientific integrity and review

Build the story from the Research Package claim ledger. Check definitions,
units, equations, assumptions, and scope. Distinguish mathematical idealization
from physical measurement, fact from hypothesis, and evidence from analogy.
Do not turn a model, correlation, or coincidence into proof of design,
intention, or causation. Preserve material uncertainty and competing
explanations.

The existing editorial and production gates remain authoritative. In addition,
review:
- whether the hook is specific and evidence-compatible;
- whether explanation progresses without unexplained jumps;
- whether voice direction changes purposefully rather than remaining dramatic;
- whether soundbites are authentic, contextualized, rights-cleared, and supported
  by an implemented Engine capability;
- whether evidence footage supports the actual claim;
- whether scientific claims, equations, and numbers are correctly scoped;
- whether the ending resolves or advances the question without unsupported certainty;
- whether Short duration is at most 180 seconds with no minimum, and Long-form
  duration is justified without padding. The 180-second ceiling and no-minimum
  rule are skill-level checks, not validator-enforced gates; measure the final
  MP4 duration and verify them during review.

A score never overrides a failed gate, missing rights, or missing runtime capability.
