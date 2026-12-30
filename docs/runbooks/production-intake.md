# Production Workflow and Intake

From a running engine to packages that arrive on their own. Background: [Editorial Intake](../architecture/editorial-intake.md), [Intake Reachable from Outside](../decisions/mvp-public-intake.md). These steps have not been run on a deployed host yet; the parts were tested separately, as [the roadmap](../implementation-roadmap.md#milestone-9-hands-off-production) records.

Needs: [owner access](owner-access.md) configured, the production control plane up (`make up-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`), the FFmpeg worker (`make up-production-media SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`), and for render-bundle packages the render worker (`make up-production-render SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=`, [resource needs](../../workers/render/README.md#resources)). The production overlay must be configured with a dedicated artifact disk before this step.

## 1. Publish the production workflow

A new installation needs none of the steps on this page: with no workflow named, the API publishes the shipped definitions when the first owner exists and points intake at them ([First start](../architecture/studio.md#first-start)). Use this page to choose another definition or to take a newer version of a file.

Intake starts `intake.workflow_key` for a package, and `intake.render_workflow_key` instead when the package carries an asset with the role `render-bundle` and that key is set. So one engine can take finished videos and render bundles at the same time: publish both definitions, put `production-master` in the first and `production-render` in the second. Without the second key, every package starts the first one, and a package of the other kind is refused. Pick the definition that matches what packages carry:

| Definition | Package asset | Steps |
|---|---|---|
| [`production-master`](../../config/workflows/production-master.json) | a finished video with role `master` | transcode portrait to 1080x1920 or preserve supported landscape dimensions, quality check |
| [`production-render`](../../config/workflows/production-render.json) | a render bundle with role `render-bundle` | narrate, render at bundle size (600 seconds by default), quality check |

Deploy compatible render and media workers before publishing both updated definitions under their respective keys. Existing instances retain their original definitions. Both workflows enable `allow_landscape` for QC. The master workflow also enables it for transcoding. For landscape deliveries the workers accept even 16:9 dimensions up to 2560x1440 and reject other wide frames. Portrait QC still expects 1080x1920. For example, a 1920x1080 master remains 1920x1080. The render worker checks its output against the requested bundle size before upload.

```bash
make publish-workflow-production WORKFLOW=production-master SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=
```

It publishes the file as the active version of the key `production`, owned by `VE_OWNER_SUBJECT`, or by the local owner when OIDC is not configured. Switching to the other definition later publishes a new version; running productions keep theirs.

## 2. Point intake at it

In the dashboard settings choose `production` as the intake workflow, or set
`VE_INTAKE_WORKFLOW_KEY=production` in `.env`. `VE_INTAKE_RENDER_WORKFLOW_KEY` is optional: a
package that carries a render bundle is routed by what the bundle draws either way.

### How a bundle picks its definition

Intake reads `bundle.json` from the uploaded bundle and looks at the templates its shots name:

- a shot on an animation template (`story-run@1`, `story-run-2.5d@1`, `scene-deck@1`, `chase@1`,
  `compose@1`) starts the sibling definition whose render task advertises
  `media.render.animation`;
- any other template starts the sibling advertising `media.render.3d`, except the development chase
  preview;
- a bundle a 2D worker can draw starts the 2D definition, which is the intake or render key itself.

The sibling is found by key prefix and by the capability its render task requires, so the rule does
not depend on a list of names. When no published definition advertises the capability the bundle
needs, the package keeps the workflow it would have started anyway: a renderer that cannot draw it
reports the missing capability, the task goes to `HOLD`, and the scheduler resumes it as soon as a
worker that validated the capability is online. Routing is best effort; intake never refuses a
package for the renderer its shots name.

## 3. Issue the submitter token

`make submitter-production SECRETS_DIR=/etc/video-engines/secrets SECRETS_MODE=` writes `ve_submitter_token` to the production secrets directory. To rotate or revoke it, see [Editorial Intake](../architecture/editorial-intake.md#authentication).

## 4. Prove it with a sample package

With the `production-master` workflow, send one short video from a checkout of `video-editorial`, as its [sending guide](https://github.com/udienz/video-editorial/blob/main/docs/workflows/kirim-intake.md) describes. Replace `PH-DEMO-001` with an existing handoff ID and `sample.mp4` with the master file. Transfer the submitter token and ingress CA certificate to the editorial runtime through a secure channel; do not commit either file:

```bash
cd /path/to/video-editorial
python3 scripts/send_handoff.py PH-DEMO-001 --master sample.mp4 \
  --url https://HOST:8443/api \
  --ca-file /etc/video-editorial/video-engines-root.crt \
  --token-file /etc/video-editorial/ve_submitter_token \
  --root .
```

Expect 201, then a production that reaches `SUCCEEDED` and appears under reviews with a passing check. Record the result in [the roadmap](../implementation-roadmap.md#milestone-9-hands-off-production). The current editorial scheduler sends a master MP4 through `send_handoff.py --master`, so `production-master` is the workflow to publish for the MVP. Publish `production-render` only for a package that contains role `render-bundle`; that path requires the render worker (`make up-production-render SECRETS_MODE=`) and a separately tested editorial handoff.

## 5. Let the cloud scheduler reach intake

Only on a host that is published through nginx ([temporary VPS](temporary-vps.md#publish)):

```bash
sudo install -m 0644 infrastructure/networking/nginx-intake.conf.example /etc/nginx/snippets/ve-intake.conf
# add the ve_intake zone and the include line from nginx-owner-api.conf.example to the site
sudo nginx -t && sudo systemctl reload nginx
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<public-host>/api/v1/intake   # 401
curl -s -o /dev/null -w '%{http_code}\n' https://<public-host>/api/v1/intake/PH-X/1.0       # 401, never a 404 with an empty body
curl -s -o /dev/null -w '%{http_code}\n' https://<public-host>/api/v1/videos/some-video_id_short_std  # 401, never a 404 with an empty body
```

The second check matters: a proxy that does not forward the status route answers 404 with an empty body, which a sender can mistake for "the engine has no record" ([#226](https://github.com/udienz/video-engines/issues/226)). The API's own answer for an unknown package is a JSON `intake.not_found`.

The API must listen on `127.0.0.1:8000`. Hand the token to the scheduler as a secret, with `--url https://<public-host>/api`; no `--ca-file` is needed there. To close the path again, remove the include line and reload, and revoke the token.

## 6. Connect the YouTube destination once

In the dashboard, add the destination and sign in with Google yourself; it cannot be automated ([Publishing Adapters](../architecture/publishing-adapters.md)). Publishing still needs your approval for each video.
