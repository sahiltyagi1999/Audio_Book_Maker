# Audiobook Creator

Audiobook Creator is a local Flask web app that turns a text-based PDF into a downloadable audiobook. It can use ElevenLabs for high-quality MP3 narration, or fall back to the built-in macOS `say` voice engine.

## Features

- Upload a PDF from the browser
- Extract embedded PDF text with `pypdf`
- Generate narration with ElevenLabs when `ELEVENLABS_API_KEY` is configured
- Fall back to local macOS voices when ElevenLabs is not configured
- Split long PDFs into chunks before sending text to ElevenLabs
- Download generated audio from the app

## Requirements

- Python 3.11+
- macOS for the local fallback voice engine
- Optional: ElevenLabs API key for better voices and MP3 output

## Setup

From the project folder:

```bash
cd /Users/sahil.tyagi/Desktop/audioBookCreator
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Environment

Create a `.env` file in the project root:

```bash
ELEVENLABS_API_KEY=your_elevenlabs_api_key_here
```

Notes:

- `.env` is ignored by git and should not be committed.
- If you change the API key, restart the Flask server.
- Without this key, the app still runs with local macOS voices.

## Run

```bash
cd /Users/sahil.tyagi/Desktop/audioBookCreator
.venv/bin/python app.py
```

Open this URL in your browser:

```text
http://127.0.0.1:5001
```

To stop the server, press `Ctrl+C` in the terminal running Flask.

## Usage

1. Open the app in your browser.
2. Drop a PDF into the upload area or browse for one.
3. Choose `ElevenLabs` or `Local Mac Voice`.
4. Pick a voice and model.
5. Click `Create Audiobook`.
6. Download the generated audio when the job finishes.

## Output

Generated files are written to:

```text
storage/outputs
```

ElevenLabs jobs generate `.mp3` files. Local macOS voice jobs generate `.m4a` files.

## Limitations

- Scanned/image-only PDFs need OCR first.
- Very large PDFs can take time and may consume significant ElevenLabs credits.
- Job state is stored in memory, so running jobs are lost if the Flask server restarts.
- The app currently runs as a local development server, not a production deployment.
