# Testing AURA (joint session on the hosted app)

**Format:** testers use the app the owner hosts, on their own phones. Nobody installs the backend. One session takes about 30 minutes, with the testers (2 expected) at the same time on a call, while the owner watches the host. (Decided 2026-12-03; see the ENGINEERING_PLAN decision log, "Testing without 8 GB machines".)

- **Part A** is for the owner: how to host the session.
- **Part B** is for testers: what to check and what to send back.

---

## Part A: hosting the session (owner)

### A1. Start the host

The app is live at `https://app.aurastylist.in` (web) and `https://api.aurastylist.in` (API), so testers need only that link. The web app is on Cloudflare Pages and keeps running on its own; the **API and the tunnel run on the host Mac** and must be started from your own terminal (Zed's is fine), not from an AI agent session, so they keep running when that session ends.

Three terminals:

```bash
# 1. Keep the Mac awake (leave running)
caffeinate -dims

# 2. API: host settings come from Capstone_Agents/.env (AURA_TRYON_ENABLED=1, AURA_PRELOAD_VISION=1,
#    AURA_ALLOWED_ORIGINS=https://app.aurastylist.in). Never use --reload.
cd Capstone_Agents && .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000

# 3. Tunnel: api.aurastylist.in → 127.0.0.1:8000 (config in ~/.cloudflared/config.yml)
cloudflared tunnel run aura
```

Check from the host: `curl https://api.aurastylist.in/health` prints `{"status":"ok"}`. Then, from your phone **on mobile data** (some Wi-Fi filters block new domains), open `https://app.aurastylist.in`, sign in and add one wardrobe photo.

If only one of the API or the tunnel stopped, restart just that one. If you change `.env`, restart the API.

### A2. During the session

- [ ] The Mac is plugged in, with `caffeinate -dims` running in a terminal so it doesn't sleep.
- [ ] Only the API, the tunnel and Activity Monitor are open: no browser tabs, Expo or IDE.
- [ ] Send testers `https://app.aurastylist.in` and Part B.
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

### A3. Before the pitch: 10-minute recheck

- [ ] A1 done; `https://aurastylist.in` redirects to the app.
- [ ] `https://app.aurastylist.in`: sign in, add a photo, chat once, **Try it on** once.
- [ ] The APK (built against `api.aurastylist.in`) on one Android phone: the same four steps.
- [ ] Send a test mail to `support@aurastylist.in` and check that it arrives.
- [ ] Open the app on the venue's Wi-Fi. If it is blocked, use a phone hotspot.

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
