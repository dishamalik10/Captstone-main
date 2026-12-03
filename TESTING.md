# Testing AURA (joint session on the hosted app)

**Format:** testers use the app the owner hosts, on their own phones. Nobody installs the backend. One session takes about 30 minutes, with 2–3 testers at the same time on a call, while the owner watches the host. (Decided 2026-12-03; see the ENGINEERING_PLAN decision log, "Testing without 8 GB machines".)

- **Part A** is for the owner: how to host the session.
- **Part B** is for testers: what to check and what to send back.

---

## Part A: hosting the session (owner)

### A1. Before the domain is live: temporary addresses

The web app goes on Cloudflare Pages' free `pages.dev` address, and the API on a temporary Cloudflare address. The APK is not tested in this phase: its API address is built in, and the temporary one changes on every restart.

1. **API.** Start it with the host settings (`AURA_TRYON_ENABLED=1`, `AURA_PRELOAD_VISION=1`) and no `--reload`:
   ```bash
   cd Capstone_Agents && source .venv/bin/activate
   python -m uvicorn main:app --host 127.0.0.1 --port 8000
   ```
2. **Temporary tunnel** (no Cloudflare account needed), in a second terminal:
   ```bash
   cloudflared tunnel --url http://127.0.0.1:8000
   ```
   It prints `https://<random>.trycloudflare.com`; call it `API` below. Keep this terminal open: closing it, or restarting, gives a new address and means a new web build.
3. **Web build** pointing at it. The security headers only allow `api.aurastylist.in`, so swap the host in the **built copy** only, never in `public/_headers`:
   ```bash
   cd Capstone-App
   EXPO_PUBLIC_API_URL=https://<random>.trycloudflare.com npx expo export -p web
   sed -i '' 's/api\.aurastylist\.in/<random>.trycloudflare.com/g' dist/_headers
   grep -c "trycloudflare" dist/_headers   # must print 1 (the policy line)
   ```
4. **Deploy:** `npx wrangler login` once (it opens the browser for your Cloudflare account), then `npx wrangler pages deploy dist --project-name aura`. Testers use the project address (`https://aura.pages.dev`, or whatever name Pages gives the project), not the per-deploy `https://<hash>.aura.pages.dev` link, because CORS allows exactly one origin.
5. **Allow that origin.** In `Capstone_Agents/.env`, set `AURA_ALLOWED_ORIGINS=https://aura.pages.dev` (the exact project address, no trailing slash), then restart the API from step 1. The tunnel can keep running.
6. **Smoke test** from your phone on mobile data (not your Wi-Fi): open the Pages address, sign up, and add one wardrobe photo.

### A2. During the session

- [ ] The Mac is plugged in, with `caffeinate -dims` running in a terminal so it doesn't sleep.
- [ ] Only the API, the tunnel and Activity Monitor are open: no browser tabs, Expo or IDE.
- [ ] Send testers the Pages address and Part B.
- [ ] Every few minutes, and straight after anyone's try-on render, run:
  ```bash
  python -m scripts.machine_check --server
  ```
  Note `server_resources.api_peak_rss_mb`, `swap_used_gb`, and the Activity Monitor → Memory → **Memory Pressure** colour.
- [ ] Partway through, ask two testers to press **Try it on** and send a chat message at the same moment, to see queueing under load.
- [ ] Afterwards, check `Capstone_Agents/logs/aura.log` for errors during the session.

**Concerns:**
- red memory pressure;
- more than 3 GB of swap;
- a chat reply slower than 30 s;
- any 500 error in the log.

### A3. After the domain is live: 10-minute recheck

Do this once `RELEASE.md` §1–§4 are done.
- [ ] `AURA_ALLOWED_ORIGINS=https://app.aurastylist.in`, then restart the API.
- [ ] `https://app.aurastylist.in`: sign in, add a photo, chat once.
- [ ] `https://aurastylist.in` redirects to the app.
- [ ] The APK (built against `api.aurastylist.in`) on one Android phone: sign in, add a photo, chat once, and **Try it on** once.
- [ ] Send a test mail to `support@aurastylist.in` and check that it arrives.

---

## Part B: checks for testers

Use the address the owner sends you:
- **Android:** Chrome.
- **iPhone:** Safari. Add it to your Home Screen first (Share → **Add to Home Screen**) and open it from the icon, as users will.

Sign up with a **new** account. For each check, note **pass/fail**, **roughly how long it took**, and anything confusing.

| # | What to do | Expected |
|---|---|---|
| 1 | Sign up, finish the profile steps (including "Suggest clothes from"), log out, log in | Works. Five wrong passwords give "too many attempts" |
| 2 | Add a wardrobe photo of one garment | A preview with the detected name, category and colour appears within a few seconds. Fix anything wrong, then save |
| 3 | Add a photo of someone wearing a top and jeans | The preview offers a cut-out of one piece; "Pick a different piece" works |
| 4 | Paste a shop product link (Myntra, Ajio, H&M…) in "Add to wardrobe" | A preview appears, with a size if the shop page names one. The link field and **Import** button don't overlap |
| 5 | Item detail: add a size (for example M) | Saved. "How it should fit you" appears once you have measurements or a usual size |
| 6 | Get outfit recommendations for two occasions | Outfits appear within a few seconds |
| 7 | Chat: "what should I wear for Diwali?", then "something for an interview" | A reply in 10–20 s, of 2–4 sentences, naming only clothes you own. If you own nothing suitable, it describes the classic look instead |
| 8 | My Virtual Look: add a full-body front photo (consent screen first) | The avatar and body-shape analysis appear |
| 9 | Body measurements: enter your height, add a side photo | Estimates shown as ranges ("roughly …"), or a clear reason why not |
| 10 | Type your own chest/waist/hip | They replace the estimates and are labelled "measured by you" |
| 11 | Press **Try it on** on an outfit | A progress indicator, then the render within a few minutes. Note the time |
| 12 | Marketplace: list an item; open another tester's listing | "Will it fit you?" shows on others' listings, not on yours |
| 13 | Message another tester's listing; report a listing; block a user | Messages arrive live; a blocked user disappears from the feed and marketplace |
| 14 | Help and support; Forgot password | Both show `support@aurastylist.in` |
| 15 | Privacy → **Delete my body data** | Photos, measurements and height are gone |

Also note:
- anything that looked broken on your screen size (text cut off, overlapping buttons, a sheet that's too narrow or too wide);
- anything you couldn't find without help.

### What to send back

No screenshots of personal photos, please.

```
Phone and browser:            <e.g. Pixel 7, Chrome / iPhone 13, Safari Home Screen>
Checks 1–15:                  <pass/fail + time + notes for each>
Try-on render time (check 11):
Slow, broken or confusing:
```
