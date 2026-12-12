# Google Drive storage setup (school portal)

This integration is optional and is isolated to the school portal. It does not
change the separate center portal or move structured exam data out of PostgreSQL.

## Google Cloud

1. Create/select a Google Cloud project for the school.
2. Enable **Google Drive API**.
3. Configure the OAuth consent screen for the account that will own the school
   files. If the app is in Testing, add that Google account as a test user.
4. Create an OAuth 2.0 **Web application** client.
5. Add this exact authorized redirect URI after the updated server is deployed:

   `https://thayduoc-nha-truong.onrender.com/api/drive/oauth/callback`

6. In Render, add these environment variables to the school web service:

   - `GOOGLE_DRIVE_CLIENT_ID`
   - `GOOGLE_DRIVE_CLIENT_SECRET`

   Optional: `GOOGLE_DRIVE_FOLDER_ID` to place newly uploaded files inside an
   existing Drive folder. Leave it unset to use the connected account's Drive
   root. Do not put credentials in GitHub or chat.

## Connect

After the server version containing the OAuth routes is deployed and the
environment variables are set, sign in as the school administrator and open:

`https://thayduoc-nha-truong.onrender.com/api/drive/oauth/start`

Complete Google's consent flow using the Drive account that should own the
school files. Then check:

`https://thayduoc-nha-truong.onrender.com/api/drive/status`

The status endpoint is administrator-only.

## Data and migration notes

- Structured exams, authored questions, answer keys, matrix/blueprint,
  variants' structured content, assignments, submissions and grading remain in
  the school's PostgreSQL database.
- New uploaded main exam PDFs, variant files and answer/solution resources use
  Drive after the administrator connects it.
- Existing database/R2 files are not migrated automatically by enabling Drive.
  Keep the old storage configured until a separate migration has been planned,
  verified and backed up.
- Teacher library files and student submission attachments are not yet moved
  to Drive by this integration.
- A database backup remains necessary. Google Drive file storage is not a
  replacement for PostgreSQL backups.

## Deployment gate

Do not merge/deploy solely because OAuth credentials exist. First verify the
school database role can create/use `school_integrations`, run the Python
compile and test suite, test OAuth connect/status, and test upload/download/
replace/delete for each supported exam file type on a non-production test
record. Preserve the existing Render service and database until those checks
pass.
