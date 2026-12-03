# N.E.X.U.S.

N.E.X.U.S. is a Windows desktop assistant built with Python and CustomTkinter. It uses Groq for fast cloud chat and vision by default, with local Ollama fallback; Ollama can also be selected for local-only chat and vision. OpenAI is another optional cloud provider. It also provides Python-based system and file tools, optional desktop controls, saved conversations, reusable workflows, voice input, and class-audio notes.

## Requirements and setup

- Windows
- Python 3.10 or newer
- Ollama installed and running locally for no-API-key chat and vision
- Optional: a Groq or OpenAI API key for cloud chat and audio transcription

From the repository directory, create and activate a virtual environment, then install dependencies:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python .\nexus_desktop.py
```

Installations without a saved provider selection default to Groq. Configure a Groq API key in Settings or set `GROQ_API_KEY` in the same PowerShell process used to launch the app; if a Groq request fails or no key is configured, chat falls back to local Ollama. Groq and OpenAI keys entered in Settings are stored in Windows Credential Manager. Environment keys take precedence over saved keys. N.E.X.U.S. does not read a `.env` file. Select **Ollama (local)** in Settings to use local models directly without a cloud provider.

## Model routing and offline fallback

- Groq chat and vision refresh the active model catalog hourly, try the newest chat-capable model first, and skip candidates rejected by the current account. Keep the Groq account on its $0 Free plan for no-cost use; the model API does not expose a separate free/paid flag. Cloud speech transcription continues to use `whisper-large-v3-turbo`.
- If a Groq chat or vision request fails, N.E.X.U.S. tries Ollama at `http://localhost:11434/api/chat`. Local text requests use the selected installed model, otherwise preferring `qwen3:4b` and `llama3.2:3b` before other installed models. Settings can refresh and show installed models and select a vision-capable model. Every Ollama request uses `keep_alive: "90s"`.
- Cloud requests are not retried by default before falling back to Ollama; adjust network retries in Settings if preferred.
- Selecting **Ollama (local)** uses local models directly for chat, vision, and class-note summaries without contacting a cloud chat provider. Local chat sends only tool descriptions relevant to the prompt, reducing the work required from small CPU-run models.
- Ollama models are not downloaded automatically. Install chat models in a terminal, for example:

```powershell
ollama pull qwen3:4b
ollama pull llama3.2:3b
```

- **Local speech recognition** is the default transcription mode. N.E.X.U.S. uses faster-whisper on the CPU with int8 computation; Whisper `base` is selected by default and requires about 148 MB of model files. `tiny` (~78 MB) and `small` (~486 MB) are also available in Settings. Press **Download** and confirm to download the chosen model; it is not downloaded at startup. Microphone and class-audio chunks then remain on this computer for transcription. Cloud transcription is an optional setting for Groq or OpenAI.
- The default Ollama vision model is `qwen2.5vl:3b` (~3.2 GB). Settings can install it after a separate confirmation; downloads are never automatic. Vision models already installed in Ollama are detected by their reported capabilities. This model requires Ollama 0.7.0 or newer.
- Network and model requests run in background workers rather than blocking the Tkinter UI.

`pywin32` is used for Windows Credential Manager, clipboard support, and selecting and focusing a target window for approved typing actions. Audio input and system-audio recording use `pyaudiowpatch`.

## Features

- Search, load, export, and delete locally saved conversations. Saving is on by default and can be disabled or given a retention period in Settings.
- Browse and search class transcripts, review summaries, and remove notes.
- Edit saved class notes and ask follow-up questions about a selected note.
- Select a microphone, set system-audio chunk length, and choose whether notes are summarized automatically.
- Select local Whisper or cloud transcription, choose a local model size, and view Ollama chat/vision model availability.
- Create locally saved workflow prompts. Review a workflow before running it; N.E.X.U.S. still asks before typing into another window or closing an app.
- Copy or retry text responses, switch appearance, control whether the floating assistant stays on top, and configure keyboard shortcuts.
- Configure request timeouts and retry counts for provider network calls.
- Ask for CPU/RAM/battery status, disk space, bounded file listings and reads, local time, web search, or text-only URL fetches.
- Capture an explicitly requested screen in memory and send it to the selected cloud or local vision model; screenshots are not saved to disk.
- Run `write_file` and `run_powershell` only after a one-time approval dialog.

## Privacy and controls

- Chat history is stored locally in SQLite under `%LOCALAPPDATA%\N.E.X.U.S.`. Images, recognized API-key strings, the system prompt, recent class-transcript tool results, class-note follow-up prompts and responses, file-read and PowerShell output, file-write contents, PowerShell commands, and text passed as a direct typing-tool argument are omitted or redacted. Other user-entered text is saved when chat history is enabled.
- In local transcription mode, captured audio is transcribed on this computer and is not sent to a cloud transcription API. In cloud mode, microphone and captured class/system audio are sent to the selected provider. Class transcripts and summaries are saved as plain text under `Desktop\N.E.X.U.S._Class_Notes`.
- An attached image is sent only when submitted with a prompt. Screen inspection is sent only after an explicit request. When Groq is unavailable, image and chat content is sent to the local Ollama server instead.
- The app shows a recording indicator and provides Stop controls. Typing into another app and closing an app require a one-time approval. For typing, choose a visible target window in the approval dialog; N.E.X.U.S. focuses it and verifies focus before sending keystrokes. Closing an app may lose unsaved work.
- Use Settings to clear saved conversations, recent in-memory class context, or class-note files. Saved data is local, not encrypted by N.E.X.U.S.; API keys are stored separately in Windows Credential Manager.
- Launch-at-login and automatic updates are not enabled. Updates are manual.

## Build a Windows installer

The GitHub Actions **Windows installer** workflow builds a single-file executable and per-user installer on a tag beginning with `v` or when manually triggered. The installer does not require administrator privileges. To build locally:

```powershell
python -m pip install -r requirements-build.txt
python -m PyInstaller --noconfirm --clean --windowed --onefile --name NEXUS --collect-all customtkinter --collect-all tkinterdnd2 --collect-all AppOpener --collect-all pyaudiowpatch --collect-all faster_whisper --collect-all ctranslate2 --collect-all av --collect-all onnxruntime nexus_desktop.py
```

Then compile `installer.iss` with Inno Setup 6. The app does not install a background updater; download and run a newer installer manually when one is published.

## Tests

Run the unit tests locally:

```powershell
python -m unittest discover -s tests
```

GitHub Actions runs tests and compiles the Python modules on pushes and pull requests.
