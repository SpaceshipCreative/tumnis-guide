# Link Google files to a project

In **Project → Knowledge → Link Google Docs**, you can link Docs, Sheets and Slides that your Google app already has permission to read. On a phone, open **Context** to find Knowledge. Edits stay in Google. Tumnis checks for new versions every ten minutes.

**Current limit.** Pasting a URL cannot grant access to a new file. The interactive Google Picker needs Google-hosted scripts. Tumnis keeps its [same-origin script policy](../adr/0012-visual-design.md), so the live chooser is unavailable. Configuring a Picker key alone will not enable it. If your app has never been authorized for a file, use a local upload or, on a self-hosted installation, consider the separate folder permission below.

## Set up Google

1. Use the same Google Cloud project and web application OAuth client as Calendar. Enable the Calendar and Drive APIs. Register the full callback URL for this installation, for example `https://tumnis.example.org/v1/calendar/oauth/callback`. Follow [Google's web app OAuth guide](https://developers.google.com/identity/protocols/oauth2/web-server).
2. In **Settings → Calendar**, save the client ID and secret, then connect a Google account. If Calendar is already working, keep that client. Server credentials stay encrypted in Tumnis.
3. Open **Link Google Docs** in the project, choose the account and select **Allow file access**. Confirm the same account in Google. The additional [`drive.file` scope](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) applies to files authorized for this app. Tumnis only reads from Drive. A different account or partial grant leaves existing Calendar credentials intact.
4. Select **Return to Google Docs** after consent. Allow a moment for verification. Paste the original `https://docs.google.com/…` URL for an authorized document, spreadsheet or presentation and choose **Link file**. Tumnis saves the file ID and drops URL query and sharing parameters. The worker verifies access and fetches the title from Google.
5. Check **Linked sources** for permission or size issues. **Synced** means the source was fetched. The project's Knowledge section shows scanning and extraction progress. Use **Open in source** to edit the original. **Unlink** moves the local copy to Tumnis trash. To revoke the app's grant, manage the connection in Google, bearing in mind that Calendar shares the client.

## Optional folder sync for self-hosted installations

**Link a folder** requests `drive.readonly`, which grants read access to the whole Drive. Only use this with your own OAuth client if that broader permission is appropriate. Hosted deployments reject this option.

Choose **Allow folder access**, approve the grant, then paste the Drive folder URL or ID. Only direct children of the selected folder are imported. Subfolders are skipped. Ordinary files go through the upload pipeline. If a child leaves the folder, its project copy moves to trash once a complete folder listing confirms the change. A file already linked elsewhere keeps its original project and history.

## What sync does

- The worker follows [Drive changes](https://developers.google.com/workspace/drive/api/guides/manage-changes) for linked files. It skips unchanged revisions. A removed or trashed item moves to Tumnis trash. A missing item may also mean that Google has withdrawn access.
- [Exports](https://developers.google.com/workspace/drive/api/guides/ref-export-formats) use Markdown for Docs, XLSX for every tab of a Sheet and plain text for Slides. Google [limits exports to 10 MB](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/export). Reduce the original or split it if it exceeds the limit.
- Every imported version goes through scanning and extraction. Files without a verified owner among the connected accounts are treated as untrusted.

## First live verification

Tests use synthetic Google responses. With a test account, check permission upgrades, token renewal, one edit, an unchanged poll, a removal and a file shared by someone else. Check that other projects and unlinked files stay out of the import. On a self-hosted test instance, also try adding and removing a direct child of a linked folder.

For a future [Google Picker](https://developers.google.com/workspace/drive/picker/guides/web-picker) test, enable its API in the same Cloud project, add the Tumnis origin to the client's authorized JavaScript origins, and use a browser key restricted to the Picker API and approved website referrers. The optional **Google Docs** settings take the numeric Cloud project number and that browser key. These values are visible to the signed-in browser. Keep the OAuth client secret separate. The simulated Picker tests use a short-lived browser token and send only selected file metadata to Tumnis.
