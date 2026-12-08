# Production Workflow and Intake

From a running engine to packages that arrive on their own. Background: [Editorial Intake](../architecture/editorial-intake.md), [Intake Reachable from Outside](../decisions/mvp-public-intake.md). These steps have not been run on a deployed host yet; the parts were tested separately, as [the roadmap](../implementation-roadmap.md#milestone-9-hands-off-production) records.

Needs: [owner access](owner-access.md) configured, the control plane up (`make up`), the FFmpeg worker (`make up-media`), and for rendered packages the render worker (`make up-render`, [resource needs](../../workers/render/README.md#resources)).

## 1. Publish the production workflow

Intake starts one workflow for every package. Pick the definition that matches what packages carry:

| Definition | Package asset | Steps |
|---|---|---|
| [`production-master`](../../config/workflows/production-master.json) | a finished video with role `master` | transcode to 1080x1920, quality check |
| [`production-render`](../../config/workflows/production-render.json) | a render bundle with role `render-bundle` | render, quality check |

```bash
make publish-workflow WORKFLOW=production-master
```

It publishes the file as the active version of the key `production`, owned by `VE_OWNER_SUBJECT`. Switching to the other definition later publishes a new version; running productions keep theirs.

## 2. Point intake at it

In the dashboard settings choose `production` as the intake workflow, or set `VE_INTAKE_WORKFLOW_KEY=production` in `.env`.

## 3. Issue the submitter token

`make submitter` writes `ve_submitter_token` to the secrets directory. To rotate or revoke it, see [Editorial Intake](../architecture/editorial-intake.md#authentication).

## 4. Prove it with a sample package

With the `production-master` workflow, send one short video from a checkout of `video-editorial`, as its [sending guide](https://github.com/udienz/video-editorial/blob/main/docs/workflows/kirim-intake.md) describes:

```bash
python3 scripts/submit_handoff.py --url https://HOST:8443/api --ca-file video-engines-root.crt \
  --token-file ve_submitter_token --package package.json --decision decision.json \
  --asset AST-DEMO-MASTER=sample.mp4
```

Expect 201, then a production that reaches `SUCCEEDED` and appears under reviews with a passing check. Record the result in [the roadmap](../implementation-roadmap.md#milestone-9-hands-off-production). Then publish `production-render` and send a real handoff with `scripts/send_handoff.py`.

## 5. Let the cloud scheduler reach intake

Only on a host that is published through nginx ([temporary VPS](temporary-vps.md#publish)):

```bash
sudo install -m 0644 infrastructure/networking/nginx-intake.conf.example /etc/nginx/snippets/ve-intake.conf
# add the ve_intake zone and the include line from nginx-owner-api.conf.example to the site
sudo nginx -t && sudo systemctl reload nginx
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<public-host>/api/v1/intake   # 401
curl -s -o /dev/null -w '%{http_code}\n' https://<public-host>/api/v1/intake/PH-X/1.0       # 401, never a 404 with an empty body
```

The second check matters: a proxy that does not forward the status route answers 404 with an empty body, which a sender can mistake for "the engine has no record" ([#226](https://github.com/udienz/video-engines/issues/226)). The API's own answer for an unknown package is a JSON `intake.not_found`.

The API must listen on `127.0.0.1:8000`. Hand the token to the scheduler as a secret, with `--url https://<public-host>/api`; no `--ca-file` is needed there. To close the path again, remove the include line and reload, and revoke the token.

## 6. Connect the YouTube destination once

In the dashboard, add the destination and sign in with Google yourself; it cannot be automated ([Publishing Adapters](../architecture/publishing-adapters.md)). Publishing still needs your approval for each video.
