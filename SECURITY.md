# Security

## Report a problem privately

If a bug could expose private files, change data without permission or run code, use
[GitHub's private reporting form](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately).
On the repository's **Security and quality** tab, choose **Report a vulnerability**.
If it is unavailable, open a public issue asking for a private contact. Keep the details private.

Include the version or commit, what could happen and how to reproduce it with generated clips.
Leave out footage, personal paths, project files and other identifying details.

## What the local server protects

`app/run.sh` listens on `127.0.0.1`. It checks the host and port to resist DNS rebinding.
It checks the browser's origin or fetch metadata on writes and on reads other than opening
the page or listing projects. Other sites cannot frame the editor.

There is no login. Programs on the same Mac can use the API, including scripts that send no
browser headers. They can read previews, see paths, change edits, clear caches and move projects to Trash. Use the editor on a
trusted Mac, keep its port private and stop it with Control-C when you're finished.

Use trusted media and a private data folder. The app runs with your account's file access.
The catalog, edits, preview copies and finished videos are ordinary files on disk.
Back up both your source folders and your projects.
