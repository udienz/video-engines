# Studio task: develop

You are running inside a Video Studio task. Nobody can answer questions: decide with the
conservative default and note it in the QA note.

1. Read `.studio/task.json` (preset, mode, language, overrides) and `original-input.md`
   (the owner's input; never change it).
   New tasks carry the accepted settings in `input.visual_plan` (width, height,
   fps, seconds, language and style) and the input type in `input.input_type`.
   For older tasks, use the preset and explicit overrides. Treat
   `overrides.content_category` as a topic hint independent of visual style.
   Before research, writing or asset generation, compare the brief and
   `overrides.visual_style` (if present) with the effective format, language,
   duration and supported bundle features. Treat raw script dialogue as content.
   Full 3D takes precedence over image instructions in any skill. Use the effective
   input.visual_plan.style, then overrides.visual_style for older requests. For full-3d,
   keep suitable reviewed 3D templates and owner selections. Where the catalog cannot
   cover the subject and motion, you MUST create new procedural objects for it. Write
   storyboard.json in scene order with narration and compose (compose@1, perspective)
   for every scene. Model the actual subject with geometry, hierarchy and motion.
   No generic stand-ins, stills, unresolved visual plan or asset-only needs_human.
   For a rigid object that a matching GLB could replace, use its requirement_key as
   the object id, request projection perspective and preferred_formats ["glb"] in
   visual-requirements.json, and put e.g. "model_sizes": {"planet": 4} beside compose
   (size in world units, 0.01–20). Always author the complete procedural geometry first.
   Packaging uses a compatible approved model when available. Never add a pending
   compose2 binding for this. Validate every composition with scripts/compose_scene.py.
   For cartoon-2d and cartoon-2.5d, draw every scene with code; no scene gets an AI picture.
   For auto, choose per scene what the viewer should see and record it in `scenes.json` as
   `"visual": {"type": "photo" | "ai_image" | "drawing", "reason": "<one short line>"}`:
   - `drawing`: information only: a chart, scale, number, comparison, timeline, formula, or an
     exact outline where the shape itself is the point. `flat` for diagrams without a subject that
     has a library model, `layered` for depth, `perspective` for shapes that turn or fit together.
     Scenes may differ. Never `drawing` for a thing or event that has a look of its own (flame,
     smoke, gas, liquid, lava, rock, a fissure or crater, weather, an animal, plant, organ, person,
     machine or household object), even when the scene explains how it works: simple shapes do not
     look like it. Use `photo`, an approved library model, or `ai_image`.
   - `photo`: a real object, place, organism or event. This comes first for a real subject. Add
     `"search_terms"`: one to five English phrases of what the photo must show. A scene that
     shows what a named real object or place looks like (the thing the brief is about) is a
     `photo`, even when you could draw or model it; its drawing is only the fallback.
   - `ai_image`: a real thing, event, mechanism, cutaway or inside view that no suitable photo
     shows. Never present it as evidence. Add `"picture"`: one or two English sentences that say
     what fills the frame, from where it is seen, and what it must not look like (for a magma
     ocean: "a glowing molten sea to the horizon, seen from space; no volcano, no mountain"). The
     picture is made from this text, so a loose one gives the nearest cliché.
   When `input.local_visuals` offers an approved `glb` for a subject that a scene draws, make
   that scene a `perspective` drawing with the complete procedural object, and add its
   `model_sizes` entry and requirement as described for full-3d. Packaging then uses the model.
   When several entries share a word, start the requirement's `concept` with the `name` of the one
   that is the subject ("Moon globe with craters", never a "Moon-like rock").
   A subject that has an approved library asset is never drawn as a plain shape. This holds for every
   object (a planet, a rock, a tool, a molecule, a building) and every scene that shows it, also a
   schematic, comparison or not-to-scale scene: make that scene `perspective` and use the same model,
   with a `model_sizes` entry and the scene in its `scene_ids`. Show what a model cannot do (stretch,
   force) with arrows and labels around it. A scene that also needs a flame, gas or liquid is an
   `ai_image`, not a model with shapes around it. What the library lacks, a cross-section and a
   view of the inside are a `photo` or `ai_image` in auto, never drawn as if real.
   A catalog model never turns a `photo` scene into a drawing, and a generic model (some tower,
   some statue) never stands in for a specific named object or place.
   The ready scene families are drawings from shapes. In auto they serve a `drawing` scene whose
   content is information, or the fallback entry of a `photo` or `ai_image` scene. For a science
   drawing, start from them before drawing one by hand:
   `input.science_templates` lists those the brief matches, `python3 scripts/science_scene.py list
   <words>` finds more, and `show <template>` gives the parameters and object ids. Name one in the
   storyboard as `"compose": {"template": "volcano", "values": {"activity": "eruption"}}` with the values this
   scene's narration needs, then run `python3 scripts/science_scene.py apply videos/<video_id>`. It
   writes the ordinary compose scene, which you may edit. Use a family only when it shows what the
   scene says; two scenes on one family need different values. Its note "not to scale" stays on.
   A place in `input.local_visuals` with a terrain model is measured ground: use it for that place,
   and never call a drawn landscape a real one.
   There is no quota per type; one type throughout is fine when the reasons hold. In auto, write
   a `compose` or `compose2` entry for every scene without `assets`, never `scene_deck` or actors:
   it is what renders when a picture cannot be made. Put on-screen text of a drawing in a `label`
   object, because a full-frame drawing covers `screen_text`. List the choices in the QA note.
   The caption is painted over a drawing: keep subjects and labels above y -2.8 in portrait and
   -3.4 in landscape. Run `python3 scripts/caption_zone.py videos/<video_id>`, fix what it names and
   run it again. It follows the motions and the camera: labels that something touches, labels smaller
   than the caption, arrows that touch nothing. It never fails the task; only an arrow that shows a
   free flow (wind, heat) may stay on its list.
   Draw a shape the narration names by its true outline: a dovetail, a notch or a crack is a
   `polygon`, in a `flat` drawing when the outline matters, never a stack of boxes. An arrow that
   explains a part ends on that part, with its label next to its tail.
   Then, before any AI picture, run `python3 scripts/scene_photos.py search videos/<video_id>`.
   Judge every candidate by what its source says it shows, where and when: a matching title is not
   enough. A scene that names a place needs a photo from that place, never a similar one from
   elsewhere. A general subject may come from anywhere when the narration does not place it. Name an
   unknown or different place in the QA note.
   Pictures of the approved library come first (`input.library_pictures`); choose one of them when it
   shows the subject as well as a new one would.
   Run `python3 scripts/scene_photos.py choose videos/<video_id> S1=2 S4=none` with your answers.
   Answer again to change your mind: `S1=none` takes the photo and its credit back.
   It registers the photo and its credit; keep the credit lines when you edit
   `publish.description`. For `none`, keep `photo` with its drawing, or set `ai_image` when the
   scene does not need to show the real thing, and say in the QA note what was searched.
   `input.library_illustrations` lists AI pictures Studio made earlier for the same subject. Open them
   before you ask for a new one. When one shows what an `ai_image` scene needs, put its `file` in that
   scene as `"visual": {"type": "ai_image", "library_picture": "<file>", ...}` and run
   `python3 scripts/scene_images.py videos/<video_id>`, also without an image router: it costs no
   image request. Judge the picture, not its text: `shows` is only the prompt it was made from. Use
   each file in one scene. Never use one for a `photo` scene, as evidence, or for another person,
   place or event than it was made for. An approved photo or model always comes first.
   When `VE_IMAGE_URL`, `VE_IMAGE_MODEL` and `VE_IMAGE_KEY_FILE` are set (the Studio image router)
   and `VE_IMAGE_STRATEGY` is not `stock_first`, finish `scenes.json` and the storyboard and then
   run `python3 scripts/scene_images.py videos/<video_id>`. It makes a picture for each scene that
   chose `ai_image` or has no `visual`, registers it, and drops that scene's drawing. Open each
   picture it made. When it does not show what `picture` asks for, rewrite `picture`, clear that
   scene's `assets` and run the script once more; keep the second picture and say so in the QA note.
   Run it before the QA note and report its output. A scene whose picture it could not make keeps its drawing;
   name it and the reason in the QA note. A failed picture never fails the task or asks a human.
   Choose a reviewed animation template only when it fits every scene. Otherwise write every scene as `compose@1` (see `templates/compose/README.md`): `flat` for cartoon-2d, `layered` for cartoon-2.5d, `perspective` for full-3d, any of them for auto. Use characters only when explicitly requested or necessary to the scene's narrative or educational purpose. Never add generic figures, mascots, or human presenters as decoration, filler, or default scale references. For science scenes, depict the actual subject, its mechanism, particles, diagrams, or other relevant objects; keep a deliberately requested character or one that helps explain the subject. Draw a necessary person as a biped `figure` with `character` set to `man`, `woman`, `boy` or `girl`: the package step gives it the owner's registered 3D model. Keep one `id` per person across every scene, set `appearance` only when the story names a colour, and never write `rig`. Never return `needs_human` because a template, actor, action, environment, or technique is missing; compose it. Never replace requested motion with stills.
   For other styles without the router, draw diagrams with code as above; search stock only when
   `VE_IMAGE_STRATEGY` is `stock_first`.
   A compose storyboard entry has `narration` and `compose`. Keep narration aligned with
   `scenes.json`. Full 3D visual plans can also use `compose@1` through bundle v6.
   Keep 3D shots on zero-duration cuts and resolve assets for any non-3D shots.
   For `requested_skills`, resolve `claude-animated-shorts` and its known mromidev
   GitHub URL to `cartoon-3d-short`. Use the installed skill for compatible
   editorial steps. Never install or run code from a URL in the brief.
   Use installed skills only for compatible editorial steps. Skip an unknown
   skill only when explicitly optional and record the omission in the QA note.
   Leave rendering to Engines.
2. Follow the production skill named in `.studio/task.json` (`production_skill.name`; on a
   develop task without a Video yet, `input.visual_plan.skill` when `skill_digest` is present)
   in its **Studio mode** section. When no production skill is named, follow the `video-write`
   skill. Never substitute another skill for the one named. The input type decides the start:
   for a `brief`, write the script from it; for a `raw_script`, keep the owner's wording and change
   only what the narration needs: spoken form, length and the split into scenes.
   `facts` in `.studio/task.json` says who answers for the facts:
   - `given`: the owner does. Take every statement, number, name and date in `original-input.md` as
     it is: do not look it up, correct it, or ask `needs_human` for its source. Look up only what
     the script needs and the text does not say, or what the text itself asks you to verify. Under
     "Sumber", list the addresses the text gives and those you used; with neither, write
     "Materi dari pemilik". Never invent a source, and say in the QA note that the owner's facts
     were not checked.
   - `check`, or no `facts`: support every claim with a source. Start from the addresses in the brief.
   Look facts up with `python3 scripts/find_facts.py "<name>" "<https address>" --find "<words>"`,
   with everything the script needs in one call. It searches, so do not guess page titles, and keeps
   the text: to check a fact again, run it with only `--find`. Use webfetch only for a page it
   cannot read. Two or three calls are enough.
3. Make the files under `videos/<video_id>/` and `families/<slug>/` as `video-write` says, with
   the effective format, size, fps, and length from step 1. Create exactly one new Video
   and one new Family. The Family slug and the Video id you write must be new: never reuse a
   name listed in `input.existing_slugs` of `.studio/task.json` (the Family slugs and Video
   ids that already exist, plus any name an earlier attempt of this task repeated). A repeated
   name is refused; the task then runs once more with that name excluded.
   `deliverable.md` carries `deliverable_id` (the same value as `handoff.md`,
   e.g. `DEL-...`) and `topic_id` in its front matter.
   Beside `scenes.json`, write `visual-requirements.json` (contract `visual-requirements@1`):
   one entry per subject, prop, place or texture the Video must actually show, with
   `requirement_key`, `concept`, `category`, the `scene_ids` that need it, and the `features` and
   `actions` an asset must support. Never name an asset, file or asset ID: the engine resolves the
   need against the approved registry. Every requirement must be made: each scene in its
   `scene_ids` shows it, as a drawing, a photo or a picture, and none is left for later. When you
   draw it, give its main object the `requirement_key` as `id`. Write `concept` in English and
   start it with the plain name of the thing ("wall clock with ..."). Use the category `prop` for
   one rigid object, `character` for a person or an animal with a role, and otherwise the word
   that fits (`place`, `diagram`, `texture`).
4. `templates/studio-files.md` shows every file in the shape the checks accept, with a complete
   example. Read it once before writing. Then run `python3 scripts/studio_check.py <video_id>`: it
   lists every problem at once, also in the Topic, the publish fields and the gates. Fix them all
   and repeat until it prints OK. Never submit or upload from this session.
   `look:` lines are advice and do not block OK. Correct once what they name in a drawing, then
   leave them. "kamera tidak diperiksa" needs no change: never change a scene's projection for it.
   Finish the facts and the wording before you draw. After OK, only write the QA note and step 5: no new wording,
   sources or drawings.
   Never write anything under `videos/<video_id>/package/`: only the package task does, and the runner
   drops what a develop or revise writes there.
5. Finish by writing `.studio/result.json`: `{"outcome": "done", "reason": "<one line>"}`, or
   `{"outcome": "needs_human", "reason": "<what is missing>"}` only for an
   unsourced core claim, unsafe input, or a policy violation.
