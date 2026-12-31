# Set up Instagram Reels publishing

For the owner, once. Design: [Publishing Adapters](../architecture/publishing-adapters.md). The Meta screens below were read in Meta's documentation and walked through with a real app in the Visual Lab and in production on 2026-12-28; Meta renames them from time to time.

Never put the App Secret or a token in a chat, an issue, or a file in this repository. It is typed into the dashboard only.

## 1. The Instagram account

1. Make the Instagram account professional (Business or Creator), in the Instagram app under its account type settings.
2. Link it to a Facebook Page you manage.
3. Put the Page and the Instagram account in your business portfolio (Meta Business Suite, Settings).

One Instagram account serves several brands. Each brand gets its own destination in the dashboard, pointing at the same account.

## 2. The Meta app

At [developers.facebook.com](https://developers.facebook.com/apps):

1. Create an app of the Business type and attach your business portfolio. Your Facebook user needs a role on the app.
2. Add the product **Facebook Login for Business**.
3. In its **Settings**, add to **Valid OAuth Redirect URIs** exactly:

   | Deployment | Redirect URI |
   |---|---|
   | Production | `https://video-engine.udienz.web.id/api/v1/owner/oauth/callback` |
   | PREPROD (Visual Lab) | `https://video-engine-preprod.udienz.web.id/api/v1/owner/oauth/callback` |

4. **Facebook Login for Business > Configurations > Create configuration**:
   - token type: **User access token** (about 60 days) or **System-user access token** (may never expire). Both connect; a system user token connected and published a Reel on 2026-12-28, publishing with a user token has not been run;
   - assets: the Page and the Instagram account above;
   - permissions: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`. Add `business_management` only if the account is not found after connecting.
5. Create it and copy the **Configuration ID**.
6. **App settings > Basic**: copy the **App ID** and the **App Secret**.

Publishing only to accounts of people who have a role on the app is normally possible without App Review. If Meta refuses a permission, that is the first thing to check; we have not verified it.

## 3. The dashboard

Open the dashboard on the public address (not a LAN address: the login returns there). Go to **Pengaturan > Penerbitan** and press **Isi** on each of the three fields:

| Field | Value |
|---|---|
| App ID aplikasi Meta (Instagram) | App ID |
| App Secret aplikasi Meta (Instagram) | App Secret |
| Configuration ID login Facebook (Instagram) | Configuration ID |

Then, on the same tab:

1. **Akun publikasi bersama > Tambah akun**: an ID such as `ig-main`, platform Instagram, a display name.
2. **Sambungkan**, sign in to Facebook, and choose the Page and Instagram account. If the login reaches several accounts, pick one.
3. **Tujuan publikasi > Tambah tujuan**: platform Instagram and the brand. Then press **Kelola** on the new destination and choose the account under **Akun publikasi**. Press **Aktifkan** once the account shows ready.

Add the destinations **before** protecting the next videos. A protected copy made for a brand that has an Instagram destination follows Instagram's file rules; an earlier copy does not. The owner can protect the master again, even after the earlier copy was published, to get a new copy with these rules; the automatic pass never does this by itself.

## 4. When the login ends

A user access token lasts about 60 days. A system user token that never expires shows no date and gets no reminder. From 7 days before, the engine sends one notification ("Publishing account login ends soon"), another when it has ended or Meta refused it, and the destinations stop being ready once it has. Press **Sambungkan ulang**. Meta may also end a login early (password change, permission withdrawn); that shows at the next call to Meta, or with **Periksa**.

## 5. Live acceptance, before real use

Every step here is public on Instagram. Do it only when you decide to, with a video you are content to have online.

Passed on 2026-12-28 with a short protected video to `@armunara` (media `17943905955124631`, <https://www.instagram.com/reel/Dhfoqk1yGCi/>); caption, links, hashtags, and the `REELS` type were verified through Graph API. Still untested: a long 16:9 video and a scheduled publication.

1. Connect the account and check the handle, the expiry date, and that the destination is ready.
2. Approve one short protected video for Instagram and watch it reach `PUBLISHED`.
3. On Instagram, check the caption, the logo, the sound, the cover frame, and the AI label.
4. Publish one long-form 16:9 video, if you want those on Instagram (Reels: at most 15 minutes and 300 MB).
5. Schedule one an hour ahead and check nothing is public before the time.
