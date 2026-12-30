# Browser evidence: TikTok destination card in Studio

Recorded 2026-12-31 from the dashboard build of the change that removed
`publish.tiktok.zernio.enabled` and restructured the TikTok destination card. The card is described in
[Publishing adapters](../../architecture/publishing-adapters.md) and the
[Zernio TikTok contract](../../architecture/zernio-tiktok-contract-v1.md).

## How it was recorded

- The built dashboard (`apps/dashboard/dist`) was served locally together with read-only fixture
  API responses. No real Zernio request was made and no credential was entered.
- Fixtures: three destinations (`youtube-science`, `ig-science`, `tiktok-science`, all enabled),
  a stored Zernio API key, a Zernio profile with one verified account `@sains.id`, and two binding
  states: bound to `tiktok-science`, and no binding at all. The locale was set in the fixture session,
  once in Indonesian and once in English.
- Playwright Chromium at 1440 × 900, 768 × 1024 and 390 × 844. On each page all three destination
  cards were opened through the **Kelola** / **Manage** button before the screenshot, so the open
  (Manage) state is what is captured.
- No console error or page error was reported in any of the 12 page loads. The script also asserts
  that the TikTok card contains no credential form and no YouTube defaults (`Simpan default`,
  `Kredensial belum ada`, and their English labels).

## Bound state

The TikTok card shows `TikTok — @sains.id`, the rows Provider, Account, Connection, Binding,
Destination and Publishing, the **Periksa koneksi** / **Check connection** and **Kelola akun** /
**Manage account** buttons, and the card's enable/disable button. There is no credential input and no
YouTube defaults section.

Indonesian, desktop:

![Bound TikTok card, Indonesian, desktop](id-bound-desktop-tiktok-science.png)

English, desktop:

![Bound TikTok card, English, desktop](en-bound-desktop-tiktok-science.png)

Connected, but the account has used up its TikTok posting quota: the badge and the Publishing row say
that it is not ready, and why.

![TikTok card with the quota used up](id-quota-desktop-tiktok-science.png)

## Review: one click

With QC passed, the text above the button lists every destination, and one click approves them all.

![Review with one approval button, Indonesian, desktop](id-review-desktop.png)

## Unbound state

With the Zernio key stored but no binding, the card shows **Pilih akun TikTok dari Zernio** /
**Choose the TikTok account from Zernio** and directs the owner to the account choice in the Zernio
section. It never says that no credential exists, and it sends no profiles/check request.

![Unbound TikTok card, Indonesian, desktop](id-unbound-desktop-tiktok-science.png)

![Unbound TikTok card, English, mobile](en-unbound-mobile-tiktok-science.png)

## Files

- `*-desktop-full.png`: the whole Publikasi tab with all three cards open (Indonesian and English).
- `*-{desktop,tablet,mobile}-youtube-science.png`, `*-ig-science.png`: the unchanged YouTube and
  Instagram cards at the same viewports for comparison.
- `*-{desktop,tablet,mobile}-tiktok-science.png`: the TikTok card.

The TikTok card, quota and Review images were recorded again after the review fixes, with the same
method. The full-page, YouTube and Instagram images are from the first run and still show the earlier
TikTok badge wording.

## Limits

- The fixtures stand in for the owner API; no live Zernio workspace, TikTok authorization, upload or
  publish was involved.
- Saving a binding and toggling the destination is covered by the unit and integration tests
  (`apps/dashboard/src/ui/App.test.tsx`, `tests/integration/test_zernio_profiles.py`), not by this
  browser run.
