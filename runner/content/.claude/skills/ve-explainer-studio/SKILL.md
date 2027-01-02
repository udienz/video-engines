---
name: ve-explainer-studio
description: >
  A short, Studio-ready way to plan an explainer video: one idea per scene, a few
  labels, the state the sentence names, and motion only where it explains. Use when
  a Studio request asks to explain a concept, process, mechanism or phenomenon and
  the owner chose this skill. Same output as ve-explainer in a fraction of the text.
user-invocable: true
---

# VE Explainer (Studio)

A trial replacement for `ve-explainer`: the same job, with only the rules that changed
the result in real videos. It assumes only the Studio host contract (`prompts/studio-develop.md`,
`templates/studio-files.md`, the Studio schemas). Where this file and the host contract differ,
the host contract wins. Read `ve-explainer` and its `references/` only for a case this file
does not cover.

## 1. Script

- Open with the question the viewer already has, in the first sentence.
- One claim per sentence, with a source for each factual claim. A sentence that hides two
  changes is split into two.
- Spoken Indonesian (or the request language): units the audience says (derajat Celsius,
  kilometer), a number only with its unit, no English units copied from a source.

## 2. One scene, one idea

- A scene shows the one thing its sentences explain. If a picture needs more than three
  labels, split the scene.
- Labels name only what the picture shows, in the narration's words. A word the picture
  contradicts is not used (a "surut" label on a high tide is wrong).
- Say the state exactly: cut open, cooked, frozen, side view, cross-section. Never leave the
  state to the image maker: "boiled egg cut in half, white around a solid yolk", not "egg".

## 3. Choose the picture by what the sentence needs

| The sentence is about | The picture must show |
|---|---|
| Something real that happened, a place, a person | The real subject, from a verified photo or footage (evidence stays real) |
| A mechanism, a cause and effect, a change over time | The real parts and the movement that explains it |
| A shape or an object seen from all sides | The object from that side, recognisable at once |
| A comparison or a quantity | One frame, same scale, shared baseline |
| A map | A real map, never an AI-drawn one; no text baked into a generated image |

Pick the medium per scene — photo, authentic footage, AI-generated illustration, `vector`,
`model`/`render`, or a composition — by what shows the claim most faithfully and clearly within the
authorized budget and capabilities; no medium comes first. Premium AI generation may be the first
choice when it is best. Exact data and labels go in verified deterministic overlays, even over an
AI picture; synthetic visuals are illustrative, not evidence. Respect explicit owner choices and
style limits. If the first choice cannot be had, use another feasible medium and write the reason
in the QA note; the video is never held for it.

## 4. Motion

One beat is one visible change of one part in one direction, said in the same words as the
narration. Never move everything together, never fade the whole picture, never move what the
narrator says stays still. A part moves once per beat; two movements of one part are two beats.
A still is right for context and evidence. After a still has run about four seconds, change
the shot (a closer crop, another detail) instead of holding it.

## 5. Describing an object for the engines

Name it plainly, then give its identifying parts and the view that shows them. Say what it is
not when a look-alike is likely (a boiled egg, not a fried one; a hemisphere cut-away, not a
flat disc). Ask for detail the viewer can recognise at once, never for a few plain boxes, balls
or cylinders.

## 6. Check before finishing

Each scene has: the sentence, the one idea, the picture type and why, the state, at most three
labels, and the beats. Read it as the viewer: could they say what changed, from the picture
alone? If not, fix the scene before the files.
