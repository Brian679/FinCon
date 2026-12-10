# Penetration test – December 2026

**System:** Chipinge RDC council system (staff website, residents' website, council app and client app API)
**Tested:** a local copy of the system running the current code with the demo data. The live server was not touched.
**Method:** attacks were run against the running server as an outside attacker, as a registered resident attacking
another resident, and as junior staff trying to do senior staff's work. The code was also reviewed for risky patterns.

## Summary

No way was found for a resident to see or change another resident's records, or to reach staff functions. Staff could
not act outside their permissions or approve their own work. Six weaknesses were found. Five were fixed, and the sixth
is a recommendation.

| # | Finding | Risk | Status |
|---|---------|------|--------|
| 1 | On a fresh live install, collectstatic failed: three bundled libraries pointed to missing source-map files, so every page would show "Server error" | High (site down) | Fixed |
| 2 | If `DJANGO_DEBUG` was left unset on the server, debug pages would show the code, settings and every web address to anyone | Medium | Fixed: debug is off unless the server still uses the development key |
| 3 | No Content-Security-Policy or Permissions-Policy header | Low | Fixed: plug-ins blocked, no framing, forms post only to the council site, camera and microphone off |
| 4 | Role and contract forms put data inside a `<script>` without escaping `</script>` | Low (only staff-controlled data) | Fixed |
| 5 | Building-plan uploads (DWG, DXF, ZIP) opened in the browser instead of downloading | Low | Fixed: only PDFs and photos open; everything else downloads |
| 6 | Account lockout is per user, so one guess against each of many accounts ("password spraying") is not slowed down | Low | Recommendation: limit failed logins per IP at the web server (PythonAnywhere / nginx) |

## What was attacked and held

**Residents' data (one resident attacking another)**
- Opening another resident's receipts, letters, permits, statements and properties by changing the ID in the address: refused (404).
- The pay page with another resident's bill ID: shows nothing of theirs.
- The app's data download (sync): contains none of the other resident's records.
- Printable-letter links for another resident's certificates and permits: refused.
- Through the app: adding a family member to their property, requesting a letter for their property, deleting their
  certificate or permit, billing a permit to their account: all refused.
- Guessing 12-digit property codes: stopped after 10 wrong tries per hour. The codes also carry a check digit, and the
  owner gets an SMS when someone links their property.

**Staff functions**
- A resident opening 289 staff pages: all refused. The only staff pages a resident can open are their own
  notifications and password form.
- A resident calling staff API reports (audit, finance, executive, contracts, CEO desk, data): refused.
- A resident sending staff operations through the app (approve a stand, issue a receipt): refused.
- A cashier approving payroll, changing salaries, approving stands, managing users or opening the payroll: refused.
- A cashier and a land officer opening every page other officers use: only pages their role allows. Lists show only
  their own or their department's items.

**Segregation of duties** – enforced in the code for receipt voids, cash-ups, requisitions, vouchers, payments,
fines, building plans, payroll and leave. A cashier cannot approve the void of a receipt they issued; the Treasurer can.

**Logins and sessions**
- 5 wrong passwords lock the account for 15 minutes, on the website and the app alike.
- The same message for an unknown user and a wrong password, so usernames cannot be discovered.
- Staff cannot log in to the client app, and residents cannot log in to the council app.
- App logins stop working at once when an account is switched off or its password is changed (both the access and
  the refresh token).
- Unsigned (`alg: none`) and forged tokens, and forged letter links: refused.
- Login redirects to other sites (`?next=https://…`): not followed.
- Forms without the CSRF token: refused.

**Injection**
- A complaint with `<script>` and `onerror=` in it shows as plain text on staff pages.
- SQL injection strings in search boxes: handled safely (Django ORM, no raw SQL).
- File uploads accept only PDF, Word, Excel, JPG and PNG. The file's first bytes must match its type, and size is limited.

**Payments**
- Negative and fractional-cent amounts: refused.
- The Paynow callback is never trusted: the server re-checks the payment with Paynow before recording it.

**Live-server configuration** (checked with debug off)
- The server will not start on the development key or with `ALLOWED_HOSTS = *`.
- Cookies are secure-only. HSTS and the HTTPS redirect are on.
- Headers sent: X-Frame-Options DENY, nosniff, same-origin referrer and opener policies, and now Content-Security-Policy
  and Permissions-Policy.
- Error pages show a plain message with no details.
- Requests for other host names are refused (400).
- Uploaded files are not served publicly. They are sent only after permission checks, or through one-hour signed links.

## Before going live (checklist for the server)
1. Set `DJANGO_SECRET_KEY` (long, random) and `DJANGO_ALLOWED_HOSTS` – the server refuses to start without them.
2. Do not set `DJANGO_DEBUG=True` on the live server.
3. Run `python manage.py collectstatic` after every update.
4. Do not map `/media/` as a public static folder on PythonAnywhere – uploads must go through the system's checks.
5. Limit failed logins per IP at the web server if the host offers it (finding 6).
6. Keep Django and the other packages up to date (`pip install -U -r requirements.txt`) and re-run the tests.
