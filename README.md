# Stillframe

Stillframe is a self-hosted photo delivery gallery. A photographer uploads JPEG or PNG files, arranges a mosaic and shares a private link. Clients can browse, select and download originals without an account. The editor and gallery share the same layout, including mobile cover crops and tile proportions. Under **Publishing and access → Gallery language**, the photographer chooses Automatic, English or Russian for each gallery. Automatic follows the visitor's preferred supported browser language and falls back to English.

![Paper Studies in English](docs/paper-studies.jpg)

<details><summary>Русская версия / Russian preview</summary>

![Демонстрационная галерея на русском](docs/paper-studies-ru.jpg)

</details>

## Quick start

Install Git, Python 3.10+ and Docker with the Compose plugin (Linux containers). Allow at least 6 GiB of free disk **plus** room for your photos, previews and container images.

    git clone https://github.com/survive-in-night/stillframe.git
    cd stillframe
    python setup.py
    docker compose up -d --build

Use python3 if that is your Python executable. Setup prompts for the owner password, hashes it locally in the backend container, generates a private encryption key and writes .env. Running setup again preserves existing credentials.

Open [the owner dashboard](http://localhost:8080/admin). In settings, set the service name and optional photographer signature. Choose **New gallery** to create a gallery, drag in the six JPEG files from **examples/paper-studies**, resolve any similarity suggestions with **Add separately** to keep each composition, then select a cover, adjust the tiles and save. Publish and copy the link. Test it in a private browser window. Localhost links work on the same computer; configure a public HTTPS origin before sharing with clients.

## Client downloads and re-exports

Tap an image to open it. On a phone, hold to start selecting a set. Download individual originals, the selection or the entire shoot. ZIP64 downloads preserve the original bytes. For remote storage the server stages verified batches of up to three originals (128 MiB) and streams the ZIP to the browser.

Re-uploading identical bytes skips the transfer. Re-exporting identical displayed pixels updates the original in place. Ambiguous edits appear in the dashboard for comparison before replacement.

## Configuration

| Setting | Purpose |
| --- | --- |
| SITE_ORIGIN | Browser origin, including scheme and port. No trailing slash. |
| DEFAULT_STORE | local by default. Choose ftp for new galleries on explicit FTPS. |
| OWNER_PASSWORD_HASH | Argon2 owner password hash. Preserve its single quotes in .env. |
| GALLERY_KEY | Private encryption key for saved credentials and share links. Keep with your backups. |
| DISK_RESERVE_BYTES | Minimum free space on the data filesystem. Default 6442450944 (6 GiB). |

The bundled application data limit is 6 GiB. SQLite, preview images, working files and local originals use the named gallery-data volume. FTP originals live on the remote service. The built-in FTP quota is 25 GB with a 10 percent margin.

**Public HTTPS.** Point your domain at the host, terminate TLS and forward requests to 127.0.0.1:8080. Set SITE_ORIGIN to your HTTPS origin and run docker compose up -d. Keep the API and data volume private. Disable response buffering for streamed downloads in any outer proxy. Forward the real client address only through trusted proxies and configure the bundled web proxy to trust only that proxy address if per-client rate limiting is needed. Secret gallery links are bearer credentials; closing a gallery or rotating its link revokes client access.

**FTPS.** Provision a private account with access to /gallery-originals. Configure FTP_HOST, FTP_USER, FTP_PASSWORD and optionally FTP_CERT_BASE64 (base64 of a privately trusted PEM certificate for a self-signed endpoint) in .env, then set DEFAULT_STORE=ftp and recreate the services. Use port 21 with explicit TLS and allow passive data connections. Existing galleries retain their assigned store.

**Optional image analysis.** In owner settings choose OpenAI, Anthropic, Gemini, OpenRouter or Custom. Enter an image-capable model ID, your own key and rates in rubles per million input, cached input and output tokens. Custom accepts an HTTPS base URL for an OpenAI-compatible chat completions endpoint. Paid requests require global consent and a separate gallery budget. Enabling analysis sends small previews to the selected service. Configure accounts and model limits directly with your provider. Local editing and mosaic layout work without external credentials.

## Backup, restore and upgrade

Stop the stack with docker compose stop for a consistent backup. Archive the complete gallery-data volume and .env in an encrypted backup. With FTPS enabled, also copy all remote originals with their relative paths. Restart with docker compose start. To restore, recreate the volume on the target host, restore its contents and .env, restore the FTPS directory if applicable, then run docker compose up -d --build. Verify gallery viewing and an original download. Avoid docker compose down -v on an installation with data.

Before upgrading, record the current Git commit and take a backup. Run git pull --ff-only followed by docker compose up -d --build. Restore the matching commit and data backup if rollback is needed.

## Development

The frontend uses React, TypeScript and Vite. The API and serial image worker use FastAPI, SQLite and libvips. Run npm ci and npm run build in site/. To run backend tests, install backend/requirements.txt and the libvips shared library, then run python -m pytest tests. The test suite uses isolated temporary storage.

The six example images are original geometric compositions. Regenerate them with Python, Pillow and python examples/generate.py.

## License

[MIT](LICENSE). Commercial use is permitted under the license terms.

## Administrator apps

The [Android WebView project](Android%20App/) and [Windows WebView2 project](Windows%20App/) open the photographer dashboard at `/admin`. Deploy Stillframe with a valid HTTPS certificate first. Replace `https://photos.example.com` below with your installation’s origin. Both apps embed this address at build time. Changing servers requires rebuilding the app. Sign in with the usual administrator password on first launch. Never include a password or gallery link in the build parameter.

### Android

Install JDK 21, Android SDK Platform 36 and the SDK build tools. Set `ANDROID_HOME` to the SDK directory. From the repository root in PowerShell:

```powershell
cd "Android App"
.\gradlew.bat assembleDebug "-PStillframeSiteUrl=https://photos.example.com"
adb install -r (Get-ChildItem build/outputs/apk/debug/*.apk).FullName
```

On macOS or Linux use `sh gradlew` in place of `.\gradlew.bat`. The example supports Android 8 and later. For distribution, set the same Gradle property in your local Gradle configuration and use Android Studio’s **Generate Signed Bundle / APK** with your own signing key.

### Windows

Install the .NET 8 SDK or a newer compatible SDK on Windows. From the repository root run:

```powershell
cd "Windows App"
dotnet publish -c Release -r win-x64 --self-contained true "-p:StillframeSiteUrl=https://photos.example.com"
```

Copy the entire `bin/Release/net8.0-windows/win-x64/publish` directory to the administrator’s PC and launch `Stillframe.Admin.exe`. The PC needs the Microsoft Edge WebView2 Evergreen Runtime. The dashboard uses the native browser file picker for uploads and stores the sign-in session in the current Windows user’s profile.

