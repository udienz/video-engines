# runbooks

Operational procedures for deployment, health checks, incident response, backup, restore, node and worker maintenance.

- [MVP host bring-up](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/mvp-host-bringup.md): empty host to first production, with troubleshooting and the MVP acceptance checklist.
- [Owner actions](owner-actions.md): everything only the owner can provide (credentials, infrastructure, decisions).
- [Authentication and accounts](authentication.md): the three sign-in modes, host bootstrap and recovery, roles, invitations, and how a password method is turned off.
- [Deployment, upgrade, and rollback](deployment.md)
- [PREPROD](preprod.md): the isolated acceptance copy, what it isolates, and how to bring it up and stop it.
- [Visual Lab](visual-lab.md): the persistent PREPROD copy (project `video-engines-visual-lab`) with bind-mounted data, its own OIDC client, and backup/restore.
- [Production workflow and intake](production-intake.md): publish the workflow, issue the submitter token, and open intake to the editorial scheduler.
- [Incident response and recovery](incident-response.md)
- [Worker onboarding and removal](workers.md)
- [Remote render worker](remote-render-worker.md): run, measure, and accept a render worker on another host; what only that host can prove.
- [Narration](narration.md): run the TTS worker, check that a production spoke once, recover from `tts.*` and `render.narration_mismatch`, and use Piper only as a named last resort.
- [Backup and restore](../../infrastructure/backup/README.md)
- [Release checklist](release-checklist.md): evidence, limitations, and resource needs.
- [PREPROD wave](preprod-wave.md): validate changes in the isolated stack and collect them in one summary pull request.
- [Owner Access](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/owner-access.md): configure the separate authentik clients and verify LAN and Cloudflare Access login.
- [Temporary VPS deployment](temporary-vps.md): publish the owner API without Cloudflare Access until the mini PC is ready.
- [Control plane on the Dell](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/dell-control-plane.md): the production overlay with the S3 store and the workers on the Dell, how it was moved from the VPS, and its backup.
- [Footage worker on the Dell node](https://github.com/udienz/claude-project/blob/main/project/video-engines/docs-dell/footage-worker.md): move the footage downloads to the Dell, turn them on, switch back, and what to watch.
- [Studio in production](studio-production.md): upgrade the control plane to the Studio schema, install the runner with two users, adopt Videos from Git, and recover a package that did not upload.
- [Local image generation](image-generation-local.md): run the optional OpenVINO image provider on the host's Intel iGPU, its settings in Studio, its failures and rollback, and the measured benchmark behind the choice.
