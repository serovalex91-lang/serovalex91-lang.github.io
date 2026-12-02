# Serov Studio Publisher — upload tool

The complete code of the private tool described at https://serovalex91-lang.github.io/ (internal, single user: the
owner of the YouTube channel «Алёша Серов», UCwcjaYbTNsEiX1I8EwfRL0g).

- `yt_studio.py` — Google sign-in (OAuth 2.0, device flow), token storage (owner's private server, file mode 600),
  revoke, and a thin wrapper over YouTube Data API v3.
  `python3 yt_studio.py auth start` / `auth finish` / `status` / `revoke`
- `yt_publish.py` — publishing: upload the owner's finished video (`videos.insert`, resumable upload), set title,
  description with chapters, tags, category and custom thumbnail (`videos.update`, `thumbnails.set`), add to the
  owner's playlist (`playlistItems.insert`) and change visibility when the owner decides (`videos.update`).
  `python3 yt_publish.py show <video>` / `meta <video> <publish.json>` / `publish <video>` / `upload <file> <publish.json>`

Credentials (client id and secret) come from environment variables; no keys or tokens are stored in this repository.
Comments in the code are in Russian (the owner's language).
