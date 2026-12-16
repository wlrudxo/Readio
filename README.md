[한국어](README.ko.md)

# Readio

Turn EPUBs into Japanese audiobooks with **Readio Studio** on Windows, then listen on your PC or follow the highlighted text in **Readio** on Android.

Turn on sound for the **28-second Studio demo** and hear [three synthetic voices](docs/README_MEDIA.md) in *名探偵が多すぎる*.

https://github.com/user-attachments/assets/861a896b-4fb7-4db3-8dc8-8f3eb41ead0f

![Import an EPUB in Studio, prepare the text and voices, and copy the exported .abk to Android. Private builds can also use Google Drive.](docs/images/pc-phone-flow.svg)

- **Prepare the narration.** Correct readings, check ruby annotations and assign a voice to each speaker. Studio generates audio one segment at a time with Irodori-TTS.
- **Listen as you work.** Check a passage, regenerate selected lines and export finished chapters. You can also make a reading-only package before any audio is ready.
- **Take a book with you.** Copy the `.abk` file to your phone and open it in Readio. It carries the text, ruby and any included audio. You can read and listen offline. Google Drive library access and position sync are optional in private Android builds.

## Screenshots

![Readio Studio playing a chapter of 名探偵が多すぎる, with the current sentence highlighted above an illustration](docs/images/studio-player.png)

| Studio library | Voice production |
| --- | --- |
| ![Sample books with generation and playback progress](docs/images/studio-library.png) | ![A selected sentence and the controls for generating a range of segments](docs/images/studio-production.png) |

The screenshots show [sample books](samples/README.md) and silent test audio. The public sample builder uses placeholders for the detective story’s illustrations.

## Requirements

Studio uses Electron, Vue and a Python API. These versions were tested on Windows. Other desktop operating systems are untested.

- **Windows** with CPython **3.14** for the backend, Node **24**, npm **11** and a separate CPython **3.12** environment for Irodori.
- **Speech synthesis** requires an NVIDIA CUDA GPU with BF16 support. VRAM use varies with model, batch size and sentence length. With 8 GB, start with Small and reduce the batch size if you run out of memory.
- **Android 16 (API 36)** or later for the phone app.

## Install Studio

1. Clone the repository to a local disk. Keep the source, virtual environments and model cache outside synced folders.
2. Install Python 3.14, Node 24, [uv](https://docs.astral.sh/uv/getting-started/installation/), FFmpeg and ffprobe. On Windows, Irodori’s torchcodec needs **shared FFmpeg DLLs**. A static build containing only executables will not work. FFmpeg is installed separately.
3. Run the following in PowerShell from the repository root. **Skip the last command if you already have a local configuration.**

```powershell
py -3.14 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements-lock.txt
npm --prefix frontend ci
Copy-Item backend/config/local_config.example.json backend/config/local_config.json
```

Set `data_dir` and `irodori_tts_dir` in `local_config.json` to **absolute paths**. The data directory can be new. To override either path for a session, set `AI_AUDIOBOOK_DATA_DIR` or `AI_AUDIOBOOK_IRODORI_TTS_DIR`. Git ignores the local configuration.

### Install Irodori and download models

Install [Irodori-TTS](https://github.com/Aratako/Irodori-TTS) outside this repository. Replace the example paths for Irodori and shared FFmpeg below. Use the same Irodori path in your local configuration.

```powershell
git clone https://github.com/Aratako/Irodori-TTS.git C:/tts/Irodori-TTS-v5
git -C C:/tts/Irodori-TTS-v5 checkout 2cb61fbec0594815809cb59ed01487b1c7157060
uv sync --project C:/tts/Irodori-TTS-v5 --python 3.12 --frozen --extra cu128 --no-install-package silentcipher
$env:HF_HOME = "$env:LOCALAPPDATA/huggingface"
$env:AI_AUDIOBOOK_FFMPEG_SHARED_BIN = 'C:/tools/ffmpeg-shared/bin'
backend/.venv/Scripts/python.exe backend/scripts/check_tts_cuda.py
```

Install GPU packages only in Irodori’s separate `.venv`. Keep torch out of the backend environment. This setup omits SilentCipher, so it applies no SilentCipher watermark. Disclose that the audio is synthetic when you demonstrate or share it.

The default [Irodori v5 Small MF4](https://huggingface.co/Aratako/Irodori-TTS-v5-Small-MF) uses four steps per segment. Existing RF40 settings are preserved. On first synthesis, Studio downloads the model, tokenizer and codec revisions pinned in the [model catalog](shared/tts_models.json) from Hugging Face and passes local paths to the runtime. Allow several GB of free space in addition to the Python and CUDA environments. The first download needs internet access. Later runs reuse the same revisions from the `HF_HOME` cache. Neither the source nor the APK includes model weights.

The v5 Small model card restricts voice cloning without consent, impersonation and deceptive use. See the [model guide in Korean](docs/TTS_MODELS_KO.md) for settings and terms.

## Make your first audiobook

```powershell
npm --prefix frontend run dev
```

Electron starts the backend. For web development alone, run `backend/.venv/Scripts/python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8710` and `npm --prefix frontend run dev:renderer` in separate terminals. When finished, close the app and press Ctrl+C in the development terminals.

1. Import an EPUB you have permission to use. Follow the [sample instructions](samples/README.md) to build the original short story *名探偵が多すぎる* or Miyazawa Kenji’s *風の又三郎*. Automated tests create minimal EPUBs themselves.
2. In the voice library (음성함), add your own recording or a recording you have permission to use for voice cloning. Synthesis requires a reference recording.
3. Add speakers and assign them to sentences. For command-line labeling, see the [labeling workflow](AI_LABELING_WORKFLOW.md).
4. Generate a short passage first. Check pronunciation, volume and speaker assignments. Export finished chapters as an `.abk` file and import it on your PC or in Readio on Android.

### Storage and backups

Back up both locations. Local folders work without Drive.

- `data_dir` holds source EPUBs, labels and the voice library.
- `%LOCALAPPDATA%/AI_AudioBookMaker` holds production WAVs, imported packages and caches. **Do not delete this entire folder as a cache.** Some original WAVs may be impossible to reproduce.

### Publish a reading library

In Studio’s Add book menu, choose **Readio 서재 발행** to publish books even before they have audio. Choose all books or a selection. Studio writes only changed books to `data_dir/readio_library/`. The next publication includes newly completed chapter audio. If audio is queued for regeneration, Studio keeps the previous audio when sentence order is unchanged. Publishing leaves the export history of finished packages intact.

See [library publishing](docs/PACKAGE_INCREMENTAL_EXPORT_KO.md#readio-서재-발행) for the CLI, read-only dry runs and how Studio handles illustrations for phones. With sync enabled, the current reading sentence syncs separately from the listening position. If another device has a newer conflicting reading position, you choose which one to keep.

## Build Readio for Android

Install JDK 21 and Android SDK 36. Set `JAVA_HOME` and `ANDROID_HOME`. Use the backend and FFmpeg installed above to build the two reading packages needed by unit and device tests.

```powershell
backend/.venv/Scripts/python.exe mobile/scripts/make_package_fixtures.py --reading-only
./mobile/gradlew.bat -p mobile :app:assembleDebug :app:testDebugUnitTest :app:lintDebug --console plain
```

Google Drive is off by default in public builds. The full Drive scope is restricted and requires Google verification for public sign-in. For a private build with sign-in, sync and the cloud library, add `-Preadio.drive=true` to the Gradle command, for example `./mobile/gradlew.bat -p mobile -Preadio.drive=true :app:assembleDebug`.

The debug APK is written to `mobile/app/build/outputs/apk/debug/app-debug.apk`. No release key is included. See the [Android guide](mobile/README.md) for signing, device checks and optional Drive OAuth setup. The package name stays `com.audiobookmaker.player` to preserve existing data and update compatibility.

## Tests and limitations

```powershell
$env:AI_AUDIOBOOK_DATA_DIR = "$env:TEMP/audiobook-test-data"
backend/.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider
npm --prefix frontend run typecheck
node --experimental-strip-types --test frontend/tests/*.test.mjs frontend/scripts/*.test.mjs
```

Pushes run the public tree check. Pull requests and manual runs also run backend tests, frontend type checks and builds, Node tests, the Android debug build, unit tests and lint. These checks need no GPU, personal books, Drive account or release signing key. Test actual synthesis and device behavior separately.

Studio is a local, single-user tool for trusted EPUBs and app-generated ABKs. It has not been tested as a public upload service against malicious HTML or archive bombs. The backend binds to `127.0.0.1`. The frontend’s `npm run dist` packages the frontend only. Install the backend, Irodori and FFmpeg separately.

For DLL loading errors, missing CUDA devices or insufficient VRAM, see [Windows troubleshooting](WINDOWS_PC_SETUP.md).

## License

Readio is a free, noncommercial personal project. The [MIT license](LICENSE) allows commercial use of the app code. Models, fonts and libraries have [separate terms](THIRD_PARTY_NOTICES.md). Bring your own books, reference recordings and model weights. Personal settings are excluded.
