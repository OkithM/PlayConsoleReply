# Play Console Reply

A local Python 3.11+ review inbox for Android apps. It stores reviews in SQLite and uses [LM Studio](https://lmstudio.ai/) for local reply suggestions.

## Review and edit before sending

Run `.\.venv\Scripts\python.exe web.py` in PowerShell. The app opens [the review inbox](http://127.0.0.1:8765/) on this computer. Leave the terminal open and press Ctrl+C to stop. If the package is still the example value, you'll see sample reviews. You can also run `web.py --demo` to try the interface without credentials or dependencies. Demo edits disappear on restart and simulated replies stay local.

1. For real reviews, finish the setup below, restart the app and click **Sync reviews**.
2. Select a review. Click **Generate reply** for a suggestion, or type your own response. Edits up to 350 characters save automatically. Use **Regenerate** to replace a draft.
3. Click **Send reply** to preview the exact text. Choose **Keep editing** or **Publish reply**. Only the final confirmation publishes a public reply.
4. To change an existing reply, open the review under **Replied** or **All**, select **Edit reply**, then **Preview changes**. Choose **Update reply** to replace the public text. Edits stay in the dialog until confirmed. Cancel discards them. Archived reviews without a usable ID and unavailable reviews remain read-only.

Use the app dropdown in the header to switch inboxes. Choose **+ Add app…**, enter the exact Google Play package name, then click **Sync reviews**. Each app has separate reviews and drafts. Apps share the configured service account, report settings and reply model. Grant the service account access to each app. The app list is saved in the default package’s SQLite database. Command-line tasks still use the package in `config.toml`.

The inbox follows your system theme until you use the sun or moon button. Your browser remembers the theme and last selected app. Demo mode has two sample apps.

**Stop any existing `--auto --watch` job before switching to the inbox.** Reviews loaded into the inbox enter manual review and are skipped by command-line auto-posting, even after restart. A separate automatic job could still publish new reviews before you sync them. The inbox checks Google Play again before publishing and skips changed or answered reviews.

## One-time setup

1. [Enable the Google Play Android Developer API](https://console.cloud.google.com/apis/library/androidpublisher.googleapis.com) in a Google Cloud project. Create a [service account](https://console.cloud.google.com/iam-admin/serviceaccounts). Invite its email in **Play Console → Users and permissions**. Grant app access, **View app information** and **Reply to reviews** for the package. See [Google's setup instructions](https://developers.google.com/android-publisher/getting_started).
2. For local use, save the service account JSON outside this folder as `%USERPROFILE%\play-service-account.json`, or point `credentials` to its actual path. Keep the key private. Use single quotes around Windows paths in TOML.
3. Edit `config.toml` (copy `config.example.toml` if missing). Replace `com.example.app` with the exact package name from the Google Play listing. Customize `style` if desired.
4. For **all available history**, choose one of the import methods below. The [Reviews API](https://developers.google.com/android-publisher/reply-to-reviews) alone lists only production reviews with comments created or updated in the past week.
5. Load a chat model in [LM Studio](https://lmstudio.ai/) that supports [structured output](https://lmstudio.ai/docs/developer/openai-compat/structured-output). Start the local server on port `1235` in the Developer tab. In `config.toml`, set `llm_url = "http://localhost:1235/v1"` and set `model` to the chat model ID shown at [the local models endpoint](http://localhost:1235/v1/models). Restart the inbox after changing these settings.
6. Run these commands in PowerShell from the project folder.

```powershell
# Only needed if .venv does not exist
if (-not (Test-Path .venv)) { py -3 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe web.py
```

## Optional command-line automation without approval

```powershell
.\.venv\Scripts\python.exe app.py --auto --watch
```

**This publishes public replies immediately**, including eligible older reviews. It runs again 30 minutes after each cycle finishes. Keep the terminal open and the computer awake. Press Ctrl+C to stop. Omit `--watch` to publish one batch. The default batch is 10 newest unanswered reviews. The next cycle continues through the backlog. The app reuses previews when the review and model settings are unchanged. New reviews do not require preview in automatic mode.

| Command after `app.py` | Action |
| --- | --- |
| No flags | Sync, generate and display drafts without publishing |
| `--sync-only` | Import reports and recent reviews without using the LLM |
| `--list all` | View saved reviews and replies offline |
| `--list held` | See items requiring manual review |
| `--auto` | Generate and publish a single batch |
| `--auto --watch` | Keep syncing and publishing |

## Import historical reviews

- **Automatic** — Copy the Cloud Storage URI from **Play Console → Download reports → Reviews** into `reports_uri`, for example `"gs://pubsite_prod_rev_0123456789/reviews/"`. Google requires global **View app information** access for bulk reports. The app lists monthly reviews CSVs for your package and downloads only new or changed versions.
- **Local** — Put Google Play monthly reviews CSV files in the `reports` subfolder. Leave `reports_uri` empty. This avoids granting account-wide report access.

If Cloud Storage returns HTTP 403, the inbox still syncs recent reviews. Check the exact Reviews URI in Play Console and the service account's account-level **View app information and download bulk reports (read-only)** permission. To keep access limited to one app, set `reports_uri = ""`, restart the server and use local CSVs for history. A Google Play reviews 403 points to a separate check of the app permissions and enabled API.

[Google's monthly report guide](https://support.google.com/googleplay/android-developer/answer/6135870) describes report availability and columns. Reports may lag behind live activity. A row without a review ID in its link is saved as `archive`. A review that Google can no longer retrieve is marked `unavailable`. Neither can be auto-replied to. Star-only ratings are excluded.

## Behavior and privacy

The app skips known replies and checks each review with Google immediately before posting. It skips an item if the text or rating changed, or a reply already exists. Avoid simultaneous human and automatic replies because Google can accept an update between the check and the post. Watch mode retries failed cycles after 30 minutes. Keep batch sizes within [Google's request quotas](https://developers.google.com/android-publisher/reply-to-reviews#quotas). Each attempted publication uses an extra read.

Reviews and drafts are stored in `<package>.sqlite3`. Keep that file private. The model receives review text, star rating and writing instructions. For a hosted model use a full HTTPS chat completions endpoint supporting JSON object mode, set `model` and provide `LLM_API_KEY` through the environment. This sends review data to that provider and may incur charges.

The app holds items with common contact details, links, invalid output, replies exceeding 350 characters or individual submission errors. Filters cannot guarantee accuracy, safety or tone. Check held items manually. Google discourages automated placeholders intended for later edits.

## Tests

Run `.\.venv\Scripts\python.exe -m unittest -v` to test with simulated Google and model responses. Tests require no credentials and publish nothing.
