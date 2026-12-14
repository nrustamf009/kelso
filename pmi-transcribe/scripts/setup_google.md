# Google setup (one time, ~30 minutes)

Everything here is free. You need a Google account that can manage the chapter's Drive.
Keys and tokens stay **on the hub only** (`secrets/` folder, git-ignored). Never email or commit them.

Choose **A** if the chapter has Google Workspace (for Nonprofits), otherwise **B**.

---

## A. Google Workspace + Shared Drive + service account (recommended)

Files belong to the chapter, not to a volunteer; tokens never expire; handover is easy.

> Google for Nonprofits eligibility differs by country. In Canada it has required registered-charity status;
> many PMI chapters are not-for-profit corporations instead. Check at google.com/nonprofits. If the chapter
> is not eligible, use **B**.

1. **Create a Google Cloud project** — https://console.cloud.google.com → project picker → *New project* →
   name `pmi-transcribe-hub`. No billing account is needed for the APIs below.
2. **Enable APIs** — *APIs & Services → Library*: enable **Google Drive API** and **Google Sheets API**.
3. **Create the service account** — *IAM & Admin → Service accounts → Create*: name `pmi-transcribe-hub`,
   no roles. Open it → *Keys → Add key → JSON*. A file downloads.
   - If Google says key creation is disabled: a Workspace admin must allow it for this project
     (*Organization policies → "Disable service account key creation"* → override for the project).
4. **Put the key on the hub** (never anywhere else):
   ```bash
   mkdir -p secrets && mv ~/Downloads/pmi-transcribe-hub-*.json secrets/service-account.json
   chmod 600 secrets/service-account.json
   ```
5. **Create the Shared Drive** — drive.google.com → *Shared drives → New* → `PMI Transcripts`.
   *Manage members* → add the service account email (`pmi-transcribe-hub@<project>.iam.gserviceaccount.com`)
   as **Content manager**. Add editors (people) as Content manager too.
6. **Copy the Shared Drive ID** from the URL `https://drive.google.com/drive/folders/<THIS_PART>`.
7. **Edit `.env` on the hub:**
   ```
   STORAGE_BACKEND=google_drive
   GOOGLE_AUTH_MODE=service_account
   GOOGLE_SERVICE_ACCOUNT_FILE=secrets/service-account.json
   GOOGLE_SHARED_DRIVE_ID=<id from step 6>
   ```
8. **Test:** `cd hub && uv run python ../scripts/google_e2e.py --cleanup` → must end with `GOOGLE E2E OK`.
   It creates `E2E-TEST <time>` and `Inbox/Room A` in the Shared Drive.

---

## B. Normal Google account + OAuth

1. Steps 1–2 from A.
2. *APIs & Services → OAuth consent screen*: User type **External**, app name `PMI Transcribe hub`,
   your email as support/developer contact. Add yourself as a test user.
   **Then press "Publish app" (status: In production).** In "Testing" status Google refresh tokens expire
   after 7 days and the hub would stop uploading. Google shows an "unverified app" warning at login:
   that is expected for a private tool (*Advanced → Go to PMI Transcribe hub*).
3. *Credentials → Create credentials → OAuth client ID → Desktop app*. Download the JSON →
   `secrets/oauth-client.json` (chmod 600).
4. In Drive create a folder `PMI Transcripts`; copy its ID from the URL.
5. `.env`:
   ```
   STORAGE_BACKEND=google_drive
   GOOGLE_AUTH_MODE=oauth
   GOOGLE_OAUTH_CLIENT_FILE=secrets/oauth-client.json
   GOOGLE_OAUTH_TOKEN_FILE=secrets/google-token.json
   GOOGLE_ROOT_FOLDER_ID=<folder id>
   ```
6. On the hub (with a browser): `make google-login` → log in with the chapter account → allow.
7. Test: `cd hub && uv run python ../scripts/google_e2e.py --cleanup`.

---

## C. Google Sign-In for editors and admins (both A and B)

1. *Credentials → Create credentials → OAuth client ID → **Web application***, name `PMI Transcribe sign-in`.
2. *Authorized JavaScript origins*: the hub's HTTPS address, e.g. `https://pmi-hub.<tailnet>.ts.net`
   (and `http://localhost:8000` for testing on the hub itself). Google requires HTTPS except for localhost.
3. Copy the **Client ID** (not a secret) into `.env`: `GOOGLE_SIGNIN_CLIENT_ID=...`
4. List people in `.env`: `HUB_ADMIN_EMAILS=a@x.org` and `HUB_EDITOR_EMAILS=b@x.org,c@x.org`.
5. Restart the hub (`make dev`) and log in at `/login`.

Until this works you can log in at `/login` with `HUB_ADMIN_PASSWORD` (use a long random password, only on the hub).

---

## What the hub creates in Drive

```
<Shared Drive or root folder>/
  Inbox/Room A, Inbox/Room B, ...      <- volunteers drop recordings here (Drive app: + → Upload)
  Inbox/_processed                      <- picked-up files; deleted after 60 days
  <event folder>/Room A/Private         <- full transcript doc, SRT, JSON (not for publication)
  <event folder>/Room A/Review          <- [DRAFT] Google Docs for editors
  <event folder>/Room A/Approved        <- approved Google Docs
  <event folder>/Index                  <- Google Sheet: one row per session with links
```

**Who sees what.** Every member of a Shared Drive sees every folder in it, including `Private`.
Make only editors and admins members. Volunteers who only upload recordings should get access to their
`Inbox/<Room>` folder alone: right-click the folder → *Share* → add them as Editor (if your Workspace
policy blocks sharing folders of a Shared Drive with non-members, ask them to send the file to an editor,
or use the web/app recorder instead).
