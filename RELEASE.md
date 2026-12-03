# Releasing AURA (ENGINEERING_PLAN 4.9 and 4.10)

The code side is ready:
- `Capstone-App/app.json` has the Android package `com.aurastylist.app`.
- `Capstone-App/eas.json` has APK build profiles.
- `Capstone-App/public/_headers` holds the web security headers.

What's left needs accounts that only the owner has. Do the steps in order.

**Domain: `aurastylist.in`** (bought from GoDaddy). GoDaddy stays the registrar; Cloudflare runs the DNS, because both the tunnel and Pages need the zone on Cloudflare.

| Address | What it serves |
|---|---|
| `app.aurastylist.in` | The web app (Cloudflare Pages). The only origin the API allows (CORS) |
| `api.aurastylist.in` | The API on the host Mac (Cloudflare Tunnel) |
| `aurastylist.in`, `www.aurastylist.in` | Redirect to `https://app.aurastylist.in` |

## 0. Before releasing

- [ ] **Host settings.** The 16 GB host's `Capstone_Agents/.env` has the host profile:
  - `AURA_TRYON_ENABLED=1`
  - `AURA_PRELOAD_VISION=1`
  - a stable `AURA_MEDIA_SIGNING_KEY`
  - `AURA_ALLOWED_ORIGINS=https://app.aurastylist.in`

  Check with `python -m scripts.machine_check`: it should say `"profile": "16 GB host"`.
- [ ] **Joint test session.** `TESTING.md` Part A2 done with 2–3 testers on their phones: no red memory pressure, no 500s in the log, and Part B reports reviewed.
- [ ] **Measurement accuracy check.** Run it (`Capstone_Agents/training/MEASUREMENT_ACCURACY_PROTOCOL.md`), or accept that estimates are shown as ranges until then. The release doesn't wait for it (VQ12).
- [ ] **SegFormer licence.** Read NVIDIA's SegFormer licence (https://github.com/NVlabs/SegFormer/blob/master/LICENSE) and confirm non-commercial use is fine (LQ11).
- [ ] **Privacy policy.** Review the privacy policy text in `Capstone-App/src/screens/legal/privacyPolicy.ts`.

## 1. Domain: GoDaddy → Cloudflare DNS

1. Buy `aurastylist.in` on GoDaddy. Skip GoDaddy's add-ons (hosting, website builder, email, SSL): Cloudflare provides HTTPS for free. Turn on auto-renew. `.in` domains need correct registrant details; keep the registrar's privacy option on if offered.
2. In Cloudflare: **Add a site** → `aurastylist.in` → Free plan. Cloudflare shows two nameservers (`xxx.ns.cloudflare.com`).
3. In GoDaddy: **My Products → aurastylist.in → DNS → Nameservers → Change → "I'll use my own nameservers"**, and enter the two Cloudflare nameservers. Remove any other nameservers.
4. Wait until Cloudflare shows the site as **Active** (minutes to 24 hours). Check with `dig NS aurastylist.in +short`.
5. In Cloudflare: **SSL/TLS → Full (strict)**, and **Always Use HTTPS** on.
6. Redirect the bare domain: add proxied DNS records for `aurastylist.in` and `www` (an `AAAA` record to `100::` works), then a **Redirect Rule**: hostname is `aurastylist.in` or `www.aurastylist.in` → `https://app.aurastylist.in` (301, keep the path).

7. **Support email:** in Cloudflare, **Email → Email Routing**: enable it (it adds the MX records), then forward `support@aurastylist.in` to the inbox that answers support. Send it a test mail. The app shows this address for password resets and help.

Do all later DNS changes in Cloudflare, not GoDaddy: after step 3, GoDaddy's DNS page no longer has any effect.

## 2. API at `api.aurastylist.in` (Cloudflare Tunnel)

1. The domain is active on Cloudflare (section 1).
2. On the host:
   ```bash
   cloudflared tunnel login
   cloudflared tunnel create aura
   ```
   Then route the API host to it, and point the tunnel at uvicorn:
   ```bash
   cloudflared tunnel route dns aura api.aurastylist.in
   ```
   In `~/.cloudflared/config.yml`: `ingress` with `hostname: api.aurastylist.in` → `service: http://127.0.0.1:8000`, then a final `service: http_status:404`.
3. Start the API (no `--reload`) and the tunnel.
4. From another network, run:
   ```bash
   curl https://api.aurastylist.in/health
   ```
   It must return only `{"status":"ok"}`. The detailed view is for the host itself.

## 3. Android APK (4.9)

1. Create an Expo account, then run:
   ```bash
   npm install -g eas-cli
   cd Capstone-App
   eas login
   ```
2. `eas.json` already points both profiles at `https://api.aurastylist.in`.
3. Build:
   ```bash
   eas build -p android --profile preview
   ```
   Let EAS create and keep the signing key. Download the `.apk` when the build finishes.
4. Install it on a real Android phone and run a few of the feature checks in `TESTING.md` Part B against the public API (`TESTING.md` A3).
5. Create a GitHub Release (for example `v1.0.0`), attach the `.apk`, and use these install notes:

   > **Installing AURA on Android**
   > 1. Download `aura.apk` on your phone.
   > 2. Open it. If Android asks, allow your browser to **install unknown apps** (Settings → Apps → your browser → Install unknown apps).
   > 3. Tap **Install**, then open AURA.
   >
   > AURA is not on the Play Store, which is why this permission is needed. You can turn it off again after installing.

## 4. Web app at `app.aurastylist.in` (4.10)

1. `Capstone-App/public/_headers` already allows `api.aurastylist.in` in its Content-Security-Policy.
2. Build:
   ```bash
   cd Capstone-App
   EXPO_PUBLIC_API_URL=https://api.aurastylist.in npm run export:web
   ```
   The output goes to `dist/`. `export:web` runs `expo export -p web` and then `scripts/prepare-web-dist.js`, which moves the fonts out of `dist/assets/node_modules` (Wrangler's Pages upload skips any `node_modules` folder; without this the live site never gets past its loading spinner).
3. Check the build:
   - `dist/_headers` exists;
   - `grep -c "<script>" dist/index.html` prints `0` (no inline scripts, which the CSP would block).
4. Create a Cloudflare Pages project, upload `dist/` (or run `npx wrangler pages deploy dist --project-name aura --branch main`; the first `npx wrangler pages project create aura --production-branch main` needs `--force`, because new Wrangler versions create a Worker otherwise), and add the custom domain `app.aurastylist.in` (Pages creates the DNS record itself, because the zone is on Cloudflare).
5. Open the site and repeat a few of the feature checks.

**iPhone users ("Add to Home Screen"):**

> 1. Open **app.aurastylist.in** in Safari.
> 2. Tap the **Share** button, then **Add to Home Screen**.
> 3. Open AURA from the new icon. It runs full screen, like an app.

## 5. After release

- Watch `Capstone_Agents/logs/aura.log` and `/health` on the host for the first days.
- Review reports: `python -m scripts.review_reports`.
- Password reset requests (sent to support; AURA can't send reset emails yet): check that the request really comes from the account's owner, then run `python -m scripts.reset_password --email ...` and reply with the new password.
- Do the 10-minute recheck in `TESTING.md` A3 once the domain is live.
