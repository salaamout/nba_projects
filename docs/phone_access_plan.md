# Phone Access Plan

**Status:** Draft for review
**Goal:** Use the K.Y.L.E. app from my phone, at home or away, without moving it to a hosting service and without exposing it to the public internet.

---

## Recommendation: Tailscale (private network) + `tailscale serve`

Keep the app running on the Mac exactly as it does today. Install Tailscale on the Mac and the phone. Tailscale builds a private, encrypted network between devices signed in to my account (a "tailnet"). `tailscale serve` then makes the Flask app reachable from that private network at an HTTPS address like:

```
https://kyles-macbook.<tailnet-name>.ts.net
```

Nobody outside my tailnet can reach that address. It isn't on the public internet, there are no open router ports, and the URL leads nowhere for anyone else.

### Why this is the simplest *and* safest option

| Concern | How this plan handles it |
|---|---|
| **No hosting** | The app, `nba.db`, scraping and the Google Drive backup all stay on the Mac. Nothing to deploy and no data to sync. |
| **No public exposure** | Only my own signed-in devices can connect. This matters because the app has **no login** and has write/delete endpoints (`DELETE /api/watched_games/<id>`, `DELETE /api/seasons/<id>`, `POST /api/update`, etc.). |
| **Flask stays on localhost** | `tailscale serve` proxies to `127.0.0.1:5000`, so Flask doesn't have to listen on all network interfaces. Other devices on the same café or home Wi-Fi still can't reach it. |
| **Encryption** | WireGuard between devices, plus a real HTTPS certificate from `tailscale serve`. |
| **Works anywhere** | The phone can be on cellular or any Wi-Fi. |
| **Cost / effort** | Free personal plan. About 15 minutes of setup and roughly 5 lines of code changes. |

---

## Alternatives considered (and why not)

1. **Same Wi-Fi only (bind Flask to `0.0.0.0`, open `http://<mac-ip>:5000`)**
   Simplest of all, but it only works at home, uses plain HTTP, and lets *every* device on the network reach an unauthenticated app that can delete data. Combined with `debug=True` (see below), that's unsafe. Not recommended, even as a stopgap.

2. **Public tunnel (ngrok, Cloudflare Tunnel, Tailscale *Funnel*)**
   Puts the app on the public internet. That would require adding authentication first, because anyone who finds the URL could edit or delete the watch log, which can't be re-scraped. More work and more risk for no benefit here.

3. **Router port forwarding**
   Same public-exposure problem as (2), plus it changes router config and depends on my home IP address. Rejected.

4. **Cloud hosting (Render, Fly.io, a VPS)**
   Ruled out by the requirements. It would also mean moving SQLite, the scraper, and the Drive backup off the Mac.

---

## Required code changes

### 1. Turn off Flask debug mode by default (security fix)
`app.py` currently ends with `app.run(debug=True, port=5000)`. Debug mode turns on the Werkzeug interactive debugger, which can run arbitrary Python from the browser. It's only PIN-protected, and it shouldn't be reachable from another device at all.

Change it so debug is opt-in:

```python
debug = os.environ.get("FLASK_DEBUG") == "1"
app.run(debug=debug, host="127.0.0.1", port=5000)
```

- `host="127.0.0.1"` is already the default. Writing it out makes the intent explicit and guards against someone later changing it to `0.0.0.0`.
- For local development with auto-reload, run `FLASK_DEBUG=1 python app.py`.

### 2. (Optional) `start.sh` prints the phone URL
After starting, echo the tailnet URL if Tailscale is running, for example:

```bash
TS_URL=$(tailscale serve status 2>/dev/null | grep -o 'https://[^ ]*' | head -1)
[ -n "$TS_URL" ] && echo "Phone access: $TS_URL"
```

This is a convenience only. Skip it if I'd rather keep `start.sh` minimal.

No changes to routes, the DB, or the frontend are needed. All templates already have `<meta name="viewport" content="width=device-width, initial-scale=1.0">`.

---

## One-time setup steps (manual, done by me)

1. **Create a Tailscale account** at tailscale.com. Sign in with an existing Google or Apple account.
2. **Mac:** Install Tailscale (Mac App Store or `brew install --cask tailscale`), launch it and sign in.
3. **Phone:** Install the Tailscale app (iOS App Store / Google Play) and sign in with the **same account**.
4. **Enable HTTPS for the tailnet:** Tailscale admin console → *DNS* → turn on **MagicDNS** and **HTTPS Certificates**.
5. **Start serving the app** from the Mac (this setting persists across restarts):
   ```bash
   tailscale serve --bg 5000
   ```
   Check it with `tailscale serve status`. That command also prints the URL.
6. **On the phone:** Open the URL in Safari/Chrome and add it to the home screen ("Add to Home Screen") so it opens like an app.

To turn off phone access at any time, run `tailscale serve reset` or quit Tailscale on the Mac.

---

## Keeping the Mac reachable

The app is only reachable while the Mac is **on, awake, and running `start.sh`**.

- **Sleep:** In System Settings → Battery/Energy, enable *"Prevent automatic sleeping when the display is off"* (on power adapter). Alternatively, run the app under `caffeinate -i ./start.sh` so the Mac stays awake only while the app runs. **Recommendation: the `caffeinate` approach.** It's scoped to the app, so I don't change system-wide power settings.
- **Lid closed:** A closed MacBook sleeps unless it's connected to power *and* an external display. This plan assumes the Mac stays open or is docked.
- **Auto-start on login (optional, later):** A `launchd` agent could start the app at login. I'm leaving it out of this plan to keep things simple. Running `start.sh` by hand is fine to begin with.

---

## Security checklist

- [ ] `debug=True` removed from the default run path
- [ ] Flask bound to `127.0.0.1` only
- [ ] `tailscale serve` used, **not** `tailscale funnel` (Funnel is public)
- [ ] Only my own devices are in the tailnet (check the admin console → *Machines*)
- [ ] Turn on device approval or key expiry in the Tailscale admin console (default settings are fine for a single user)
- [ ] Keep the phone's lock screen secure. Anyone holding the unlocked phone has full app access, as they would on the Mac.

---

## Testing / verification

1. On the Mac: `curl -I http://127.0.0.1:5000` → 200.
2. On the Mac: `lsof -iTCP:5000 -sTCP:LISTEN` shows the listener on `127.0.0.1` only, not `*`.
3. Phone with **Wi-Fi off** (cellular only): open the tailnet URL and confirm the home page loads and the player search works.
4. Phone with Tailscale **disconnected**: confirm the URL does *not* load.
5. Another device on the home Wi-Fi that isn't in the tailnet: `http://<mac-lan-ip>:5000` should be refused.
6. Trigger an error page and confirm no Werkzeug debugger console appears.

---

## Possible follow-ups (out of scope)

- Mobile layout improvements. The wide stat tables will probably need horizontal scrolling on a phone. Review after using it for a while.
- `launchd` auto-start.
- Add an app-level password, if I ever want to share access with someone outside my tailnet.

---

## Open questions for review

1. Is it OK to keep the Mac awake while the app runs (via `caffeinate`), or do I only want phone access when I'm at the Mac anyway?
2. Do I want the optional `start.sh` URL echo?
3. iPhone or Android? This only changes which store the Tailscale app comes from.
