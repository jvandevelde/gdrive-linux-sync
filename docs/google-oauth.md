# Setting up the Google OAuth client

gdrivesync has no shared Google app behind it: you create your own OAuth client, and it's
used only by you. It's free, and you do it once.

Google offers two ways that suit gdrivesync:

| | [Personal mode](#personal-mode-recommended) | [External app, published](#external-app-in-production) |
|---|---|---|
| Who can sign in | Only the Google account that created it | Any Google account (up to 100 while unverified) |
| "Unverified app" warning | No | Yes, when you sign in |
| Sign-in expires after 7 days | No | Only until you publish it |
| Homepage and privacy policy needed | No | Google may ask for them before you can publish |

Use Personal mode unless you want to sync several Google accounts with one client. You can't
convert one into the other later, but [switching](#switching-an-existing-setup) only takes a
new project and a new sign-in.

> Google changes these pages now and then, so a label may differ slightly from what's written
> here. Last checked against Google's documentation in December 2026.

## Personal mode (recommended)

Sign in to the console with **the Google account whose Drive you want to sync**: no other
account will be able to use the client.

1. Open the [Personal mode setup page](https://console.cloud.google.com/auth/overview/personal)
   and create a new project (or select one that's already in Personal mode).
2. Choose **Desktop app** as the application type and give it a name, such as `gdrivesync`.
   Leave *Use this client for an AI-powered agent* off.
3. Accept the terms and click **Continue**.
4. In the **OAuth client created** dialog, click **Download JSON**. Do it now: Google
   doesn't show the full secret again.
5. Open the [Google Drive API page](https://console.cloud.google.com/apis/library/drive.googleapis.com),
   check that the new project is selected at the top, and click **Enable**.

Then [save the file and sign in](#save-the-file-and-sign-in).

Personal mode is new. Google's documentation says it has no 7-day limit, but doesn't
say which permissions it allows. If Google refuses the sign-in, use an External app instead.
With a work or school account, your administrator may also have to allow it.

## External app in production

### 1. Create a project and enable the Drive API

1. In [Google Cloud Console](https://console.cloud.google.com/), open the project menu at the
   top and create a **New project**, such as `gdrivesync`. Make sure it's selected afterwards.
2. Open the [Google Drive API page](https://console.cloud.google.com/apis/library/drive.googleapis.com)
   and click **Enable**.

### 2. Configure the consent screen

1. Open **Menu → Google Auth platform → Branding** and click **Get started**.
2. Enter an app name and pick your address as the support email.
3. Under **Audience**, choose **External**. (*Internal* is only for Google Workspace
   organizations. It needs no publishing and has no 7-day limit, but only members can sign in.)
4. Enter your address as the contact, agree to the user data policy, and click **Create**.
5. Open **Data Access → Add or remove scopes**, add
   `https://www.googleapis.com/auth/drive`, and save. This is the full Drive permission:
   gdrivesync needs it to sync files that it didn't create itself.

### 3. Create the client

1. Open **Clients → Create client**.
2. Choose **Desktop app** as the application type, name it, and click **Create**.
3. **Download the JSON** right away: Google doesn't show the full secret again.

### 4. Publish it to production

A new External app starts in **Testing**. There, only the test users you list can sign in,
and each sign-in **expires after 7 days**. To avoid that:

1. Open **Audience**. The publishing status says *Testing*.
2. Click **Publish app** and confirm. The status changes to *In production*.

You don't need to submit the app for Google's verification: apps used by fewer than 100
people can skip it. Being published doesn't give anyone access to your Drive. It only means
that other people could sign in to *their own* Drive if they had your client file.

**If *Publish app* is greyed out,** Google wants more details on the **Branding** page, usually
a homepage, a privacy policy and the domain they're on. People report mixed results with a
simple site of their own, such as GitHub Pages. Personal mode avoids this altogether.

### Or stay in Testing

To try things out first, skip step 4 and add your own address under **Audience → Test users →
Add users**. You'll have to run `gdrivesync login` again every 7 days.

## Save the file and sign in

Move the downloaded file to where gdrivesync looks for it, and make it readable only by you:

```sh
mkdir -p ~/.config/gdrivesync
mv ~/Downloads/client_secret_*.json ~/.config/gdrivesync/client_secret.json
chmod 600 ~/.config/gdrivesync/client_secret.json
```

If `mv` complains that the target isn't a directory, there's more than one such file in
Downloads: use the full name of the newest.

```sh
gdrivesync login       # opens your browser
gdrivesync whoami      # shows the account
```

With an External app, Google warns that it hasn't verified the app. That's your own app, so
continue: click **Advanced**, then **Go to … (unsafe)**. On the next page, allow access to
Google Drive.

Don't share the JSON file or commit it to Git. The sign-in itself is stored separately, in
`~/.local/share/gdrivesync/token.json`, and that file does give access to your Drive.

Next: [install gdrivesync](installation.md#2-install-the-package) if you haven't yet, or
[choose what to sync](installation.md#3-choose-what-to-sync).

## Switching an existing setup

- **From Testing to production:** [publish the app](#4-publish-it-to-production), then run
  `gdrivesync login` once more. Your current sign-in was issued in Testing, so it may still
  expire after its 7 days.
- **To Personal mode, or any other new client:** create it as above, replace
  `client_secret.json`, and run `gdrivesync login` with the same Google account.

A running service picks up the new sign-in by itself. Your synced folders stay as they are,
and nothing is downloaded again.

## Common problems

| Problem | What to do |
|---|---|
| `Missing OAuth client file` | The JSON isn't at `~/.config/gdrivesync/client_secret.json`. Check the name and folder |
| `403: access_denied` in the browser | External app in Testing: add your account as a test user, or publish the app. Personal mode: sign in with the account that created it |
| `Google Drive API has not been used in project … or it is disabled` | [Enable the API](https://console.cloud.google.com/apis/library/drive.googleapis.com) in the same project as the client, then wait a few minutes |
| *Sign in to Google Drive again* every week | The app is still in Testing: [publish it](#4-publish-it-to-production), then sign in again |
| `invalid_client` or `deleted_client` | The client or its secret was deleted. Google removes clients that go unused for six months, and they can be restored for 30 days. Otherwise create a new one |
| You lost the JSON file | Open the client under **Clients**, use **Add secret**, and download the new one. Or create a new client |

## Google's own documentation

- [Get started with the Google Auth platform](https://support.google.com/cloud/answer/15544987) (includes Personal mode)
- [Manage app audience](https://support.google.com/cloud/answer/15549945): Testing, production and user limits
- [When verification isn't needed](https://support.google.com/cloud/answer/13464323)
- [Manage OAuth clients](https://support.google.com/cloud/answer/15549257)
