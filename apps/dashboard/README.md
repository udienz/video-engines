# Dashboard

The dashboard workspace is a React, Vite, and TypeScript shell for the Video Engines control plane. This scaffold has no live operational data, owner actions, or authentication flow yet. Summary values stay empty until the API integration is implemented.

The browser API client is typed from a checked-in OpenAPI snapshot. Regenerate it with `make dashboard-generate-api` after installing the Python and pnpm workspaces. CI regenerates both files and checks that they are committed up to date.

```bash
make setup
make dashboard-setup
make dashboard-generate-api
corepack pnpm --filter @video-engines/dashboard dev
```

The dev server binds to `127.0.0.1`. The eventual application session belongs to the API/BFF; browser code must not receive or store access tokens. Both LAN and remote access require application authentication. Remote access also uses Cloudflare Access. Do not expose the dashboard through public port forwarding. See [MVP Identity and Access Model](../../docs/decisions/mvp-identity-access-model.md).

Run the dashboard checks with `make dashboard-check`.
