# Studio user guide

For the person using the dashboard. It follows one Video from creation to the publishing
decision. Labels are the English ones; the Indonesian interface shows the same screens. The short
guide in Indonesian is [Panduan pengguna](panduan/README.md).

## Create a Video

Open **Studio**, then **Create a Video**.

| Field | What it does |
|---|---|
| Input type | **Video brief**: an idea or question. **Raw script**: a narration you already wrote, which Studio splits into scenes. Your wording is kept |
| Preset | Sets the brand and the format (short: 15 to 180 seconds; long: 60 seconds up to the limit in **Settings > Video**, 15 minutes at first). The form opens on the preset you used last, and on a short one the first time |
| Editorial profile (optional) | Fills category, style, duration, language and production skill from a saved profile. Every filled field stays editable |
| Language | Empty follows the preset |
| Mode | **Automatic**: script and handoff pass by themselves. **Assisted**: you approve the script. **Manual**: you approve the script and the handoff. In every mode publishing waits for you |
| Production skill | **Automatic** follows the built-in flow. A skill lists the styles it fits, and a skill that is not available cannot be chosen |
| Visual style | Automatic, 2D cartoon, 2.5D cartoon or full 3D |
| Advanced settings | Target duration and editorial direction |

Facts you write in either field are used as you wrote them: Studio does not check them, and the
QA note says so. It only looks up what the script needs and your text does not say. To have
something checked, ask for it in the text ("verify the numbers"). Videos from a schedule, and
briefs sent by an agent, are always checked.

A style is marked **not available** when no online render worker can make it, or when the
setting that opens it is off. **Check the plan** shows the style, size, length, language and
skill the server will use, and lists what blocks production, without creating anything.
**Create a Video** runs the same checks.

You can also write the length or the language in the brief ("duration 60 seconds", "in 55 seconds", "dalam 45 detik", "in English"); a span under 20 seconds inside a sentence is read as part of a scene, not as the length.
When you left that field empty, Studio takes it from the brief, within what the preset allows. When
you filled the field, the field wins. Studio tells you what it did in both cases and goes on. A
different orientation still stops the request, because the preset decides it: choose another preset.

## After "Request accepted"

The Video does not exist until its script is written. Until then the request is on the
**Studio** page under **New videos being written**, with its stage, and on **Summary**.

- The panel says when the runner was last active. If the runner has not taken work for
  10 minutes while something is waiting, it warns you: the work stays queued, and someone
  has to check the runner service.
- **Cancel** stops the request. A request the runner already holds can be cancelled too; its
  result is then refused.

## Held tasks

A task is held when it failed and the system will not repeat it by itself. Held tasks show on
**Studio** (tasks without a Video), on the Video's **Task** tab, and are counted in
**Needs action** on **Summary**. The reason is shown with the task. Fix the cause, then
**Try again**, or **Cancel**.

## Review a Video

Open the Video. Its tabs are grouped into content (summary, script, storyboard), media
(assets, visuals, scenes, voice), process (task, production) and publishing. The summary tab
says what happens now and who has to act.

- **Approve the script**, **Request a revision** or **Reject**, when the mode asks for it.
- **Approve the handoff** in manual mode.
- **Fix automatically** and **Assemble the package again** appear when a package failed its
  checks.

The summary tab also shows what the Video cost so far: the AI tokens read and written, and the
amount. When the provider reports no price, the amount is an estimate in rupiah: those tokens
times **Price of a million tokens** under **Settings > AI & Cost**. A new price also changes
the estimates of older Videos, and 0 hides them. Attempts that recorded neither tokens nor a price
are counted apart. **Studio > Production** lists the same for every Video.

## Decide on publishing

After the render and QC, the Video waits for you on its publishing tab: pick a destination,
read the QC result, and approve, override a failed QC with a reason, or reject. Nothing is
published without this decision, except a private upload to a destination where you turned
that on. Videos that Studio does not own are decided under **QC & Approval**.

## Calendar, Inventory, Visual Assets

- **Calendar** has tabs for all events, schedules, runs that already happened, manual
  requests and publications. A manual request shows its task status, and the hold reason when
  it is held.
- **Inventory** lists every package the engine or a producer knows, by package or by Video,
  with editorial and engine status.
- **Visual Assets** is the library of reusable pictures and 3D models: import or acquire an
  asset, preview it, and approve it before productions use it.

## Finding things and arranging lists

- **Ctrl+K** (**Cmd+K** on a Mac) opens search: go to a page, or find a video, package, asset,
  skill or schedule.
- Lists let you choose **Columns**, **Per page** and sorting. The choice is saved to your
  account; **Reset view** removes it.

## Users and roles

Under **Settings**, **Users** (owner only): invite an identity or create a local account.
**owner** can do everything. **operator** runs production but cannot manage users or
credentials or approve publishing. **viewer** only reads. See
[Authentication and accounts](runbooks/authentication.md).

## When something is wrong

To ask someone for help, open Settings, **Advanced**, **Problem report** and choose **Make a report**. You see the whole text before you copy or download it. It holds error codes, counts and states, and none of your scripts, names, addresses or keys. You can paste it to a person or to an AI agent together with the [agent guide](agents/README.md).

[Studio in production](runbooks/studio-production.md) has the recovery steps for operators.
