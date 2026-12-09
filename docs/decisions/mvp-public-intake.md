# Intake Reachable from Outside

- Status: Accepted
- Decision date: 2026-12-03
- Scope: how the editorial scheduler, which runs in the cloud, reaches intake
- Issues: [#161](https://github.com/udienz/video-engines/issues/161)
- Changes: [Temporary VPS Access](mvp-temporary-vps-access.md), which kept intake and assets unreachable from outside

## Context

The editorial scheduler may and must send accepted packages to intake, but it runs in the cloud and the engine published no intake route outside the LAN.

## Decision

We decided to forward exactly two routes through nginx to the API's loopback port: `POST /api/v1/intake` and `PUT /api/v1/assets/{sha256}` ([snippet](../../infrastructure/networking/nginx-intake.conf.example)). The snippet is opt-in: a host without the `include` line exposes neither route.

- Authentication is the submitter token, as on the LAN. It grants asset registration and intake and nothing else.
- nginx limits each client to 30 requests a minute with a burst of 10, and limits bodies to 1 MiB for intake and 100 MiB for an asset.
- Asset bodies are streamed to the API, which checks the token before it reads them.
- The Worker Gateway, health, metrics, and the Caddy listener stay as they were.

## Update, 2026-12-08: the status route (#226)

[MVP Intake Status](mvp-intake-status.md) says the status route is covered by these forwarding rules, but the snippet did not forward it: `GET /api/v1/intake/{package_id}/{revision}` fell through to the next listener and was answered 404 with an empty body. The editorial sender read that as "no record" for every accepted package. The snippet now forwards that route, `GET` only, with the same token and limits. The footage routes stay opt-in.

The snippet also forwards `GET /api/v1/videos/{video_id}` (read only, same token and limits), so a sender can read a video, its final revision, and where each package revision stands. Without it the proxy answers 404 with an empty body, the same trap as the status route. Added on the development VM on 2026-12-09, once the video model was installed there.

## Alternative we rejected

A sender inside the LAN that pulls approved packages from the editorial repository. It opens nothing, but it adds a second scheduler on the engine host.

## Consequences

- The token now lives outside the engine host, in the scheduler's environment. Store it as a secret there, never in Git, and rotate it with `--rotate` if it may have leaked. How the editorial scheduler holds it is [udienz/video-editorial#18](https://github.com/udienz/video-editorial/issues/18).
- Whoever holds the token can fill the artifact store, at the pace the limits allow, and can start productions with a decision record they wrote. Nothing is published without the owner's approval (this changes for private uploads once [Automatic Private Publishing](mvp-automatic-private-publishing.md) is implemented).
- The engine itself still has no rate limit or storage quota for a submitter.

## Revisit trigger

A second submitter, or any sign of use we did not make: `intake.rejected` audit events or unexplained assets.
