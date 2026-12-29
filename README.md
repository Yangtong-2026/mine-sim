# Hybrid Mine Energy Flow — Streamlit Deployment Package

This package is prepared for Streamlit Community Cloud or another Linux Streamlit host.

## Files

- `requirements.txt`: Python dependencies.
- `packages.txt`: Linux system packages, including FFmpeg and fonts.
- `.gitignore`: prevents secrets, generated outputs, caches and local data from being committed.
- `.streamlit/config.toml`: Streamlit server and visual configuration.
- `.streamlit/secrets.toml.example`: secret template; never commit the real `secrets.toml`.
- `.env.example`: local environment-variable template; never commit `.env`.
- `download_guard.py`: download filename, extension, MIME, path and size validation.

## Before Uploading

1. Copy the main application file into this folder:

   ```text
   mine_dispatch_pdf_embedded.py
   ```

2. Copy required runtime assets into this folder, for example:

   ```text
   yangtong_logo.png
   ```

3. If the application reads local data files, include only files that are safe to publish. Do not include private engineering data, credentials, `.env`, `secrets.toml`, source archives or generated MP4/PDF files unless they are intentionally published.

4. If the application uses secrets, add them in Streamlit Cloud under **Settings → Secrets**, or create `.streamlit/secrets.toml` locally and keep it out of Git.

## GitHub Deployment

1. Create a GitHub repository.
2. Upload all files in this folder, including the main Streamlit file and required assets.
3. Open Streamlit Community Cloud and choose **Create app**.
4. Select the repository, branch and main file:

   ```text
   mine_dispatch_pdf_embedded.py
   ```

5. If needed, configure secrets and deploy.

## Download Integration

For generated in-memory bytes:

```python
from download_guard import download_button_kwargs

kwargs = download_button_kwargs(
    data=pdf_bytes,
    filename="mine_dispatch_report.pdf",
    allowed_filenames=["mine_dispatch_report.pdf"],
)

st.download_button(
    "Download PDF",
    **kwargs,
)
```

For a generated file stored on disk:

```python
from download_guard import read_safe_download

data, filename, mime_type = read_safe_download(
    base_dir="./outputs",
    filename="mine_dispatch_report.pdf",
    allowed_filenames=["mine_dispatch_report.pdf"],
)

st.download_button(
    "Download PDF",
    data=data,
    file_name=filename,
    mime=mime_type,
)
```

The guard currently permits only:

- `.mp4`
- `.pdf`
- `.png`
- `.jpg`
- `.jpeg`
- `.webp`

It also rejects path traversal, empty files, oversized files and files outside the allowed output directory.

## Important Notes

- `st.file_uploader(type=...)` is only a browser-side filter. For uploaded files, call `validate_uploaded_file()` on the server.
- Streamlit Community Cloud may have ephemeral storage. Generated videos and PDFs should be produced on demand or stored in a persistent object store if they must survive restarts.
- If the app needs login, use Streamlit Authenticator, a reverse proxy authentication layer, or a private deployment.
- If FFmpeg or fonts are missing, `packages.txt` installs them for Linux deployment.
