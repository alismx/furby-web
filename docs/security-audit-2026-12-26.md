# Security audit: 2026-12-26

- Commit audited: `13514962ef36a7199e7a2c5bbce1d5d6a98cdede`
- Scope: the whole repository as tracked at that commit. 2 review units, 6 source and config files.
- Method: source review only. No target code was executed. Each finding was re-checked by a second independent reviewer before it appears here.
- Result: 12 findings. 1 high, 4 medium, 7 low. No critical findings. No finding was refuted.

Every finding is conditional. Each depends on one fact that source review cannot see, named in its `Holds if` line. Check that fact before you treat the finding as live.

## The one control that matters most

`app.py:1350` creates the FastAPI application with no middleware. There is no authentication, no `Origin` validation, and no `Host` allowlist anywhere in the application. The README starts the service with `uvicorn app:app --reload`, which binds loopback only, so the practical exposure is a browser-driven one:

- A malicious web page can send simple `POST` requests to the loopback service. Simple requests do not trigger a CORS preflight, so the absence of CORS configuration is not a protection.
- With DNS rebinding, a remote page can also make same-origin `GET` requests, which reads `GET /api/log`.

That single gap accounts for 6 of the 12 findings. It also gates the remote path to 4 more.

Two facts make `GET /api/log` worth protecting. Log entries include conversation transcripts (`app.py:238`, `app.py:277`) and nearby BLE device addresses (`app.py:1089`).

## Findings

| # | Finding | Severity | Location |
|---|---------|----------|----------|
| 1 | Unauthenticated loopback API permits cross-site device control and log disclosure | high | `app.py:1350` |
| 2 | Action scanner accepts unbounded ranges and timing values | medium | `app.py:1363` |
| 3 | WAV upload is read without a size limit | medium | `app.py:1450` |
| 4 | Action scanner grows `silent_candidates.json` without a cap | medium | `app.py:68` |
| 5 | `wav_path` accepts an arbitrary local path and acts as a file oracle | medium | `app.py:1469` |
| 6 | Path-based playback buffers an unlimited WAV | low | `app.py:1470` |
| 7 | Cross-site `/api/connect` selects an arbitrary BLE target | low | `app.py:1394` |
| 8 | Cross-site multipart upload plays attacker-supplied audio | low | `app.py:1440` |
| 9 | Cross-site wake-word routes control microphone capture | low | `app.py:1510` |
| 10 | Cross-site `/api/random-action` triggers the Furby | low | `app.py:1478` |
| 11 | Cross-site `/api/action-scan/stop` interrupts a running scan | low | `app.py:1497` |
| 12 | BLE audio helper reads an unlimited A18 file | low | `app.py:1050` |

### 1. Unauthenticated loopback API permits cross-site device control and log disclosure

**Holds if:** real mode is enabled (`MOCK_MODE=false`) with a connected Furby for the device-control impact, and no upstream proxy supplies the authentication or `Host` check that the application omits.

`POST /api/disconnect` (`app.py:1403`) and `POST /api/reset` (`app.py:1412`) call `CTRL.disconnect()` and `CTRL.reset()` directly. Under DNS rebinding, `GET /api/log` (`app.py:1543`) returns `LOG.dump()` to the attacker's page.

**Impact:** a remote web page can disconnect or reset a real Furby, read recent conversation transcripts and nearby BLE addresses, and reach the remaining JSON routes.

**Fix:** require authentication on every route, and reject requests whose `Host` or `Origin` is not expected. Keep the service bound to loopback. Do not rely on CORS.

### 2. Action scanner accepts unbounded ranges and timing values

**Holds if:** a principal that is not you can reach the API, for example another local user or a non-loopback deployment.

`ActionScanBody` (`app.py:1363`) declares types and defaults, not bounds. `_run` iterates the supplied ranges and passes `cooldown` and `silence_window` to `time.sleep` and `measure_environment_volume` (`app.py:520` to `app.py:526`).

**Impact:** one request keeps the background scanner, microphone, BLE device, and state file busy for an extended period.

**Fix:** bound each range, cap total combinations and total scan duration, and reject invalid scans.

### 3. WAV upload is read without a size limit

**Holds if:** a principal that is not you can reach the API.

`await file.read()` at `app.py:1450` takes no size argument and the whole buffer is written to a temporary file. Conversion then reads all audio frames (`audio_converter.py:59` to `audio_converter.py:67`). The `.wav` extension check at `app.py:1444` bounds nothing.

**Impact:** a large upload exhausts memory and disk and stops the service.

**Fix:** enforce a maximum WAV size before and during reading, stream to disk in bounded chunks, and remove temporary files on every error path.

### 4. Action scanner grows `silent_candidates.json` without a cap

**Holds if:** the scanner can open its audio input and a principal that is not you can reach the API.

`append_silent_candidate` (`app.py:68`) reads the whole file, appends one record, and rewrites the whole file. `list_silent_candidates` (`app.py:81`) limits only what it returns, not what is stored. A `silence_window` of zero makes `measure_environment_volume` return `0.0`, so with a high `silence_threshold` and a zero `cooldown` every iteration appends a record.

**Impact:** disk and memory exhaustion, plus repeated whole-file reads and writes.

**Fix:** require authentication and rate-limit scan starts. Enforce a fixed record or byte cap with eviction in `append_silent_candidate`.

### 5. `wav_path` accepts an arbitrary local path and acts as a file oracle

**Holds if:** content exfiltration requires an attacker-controlled Furby to be connected and a PyFluff upload method to succeed. Response-based probing requires the attacker to reach the API.

`POST /api/play-audio-path` (`app.py:1469`) passes the caller's path straight to `CTRL.play_wav`. In real mode, a missing file and an unconvertible file produce different `HTTP 400` details, which gives the caller an existence oracle for any readable path.

**Impact:** arbitrary local file existence probing, and an attempt to send local WAV or A18 content to a connected device.

**Fix:** remove this endpoint, which the web UI does not use. If it stays, accept only server-generated temporary paths and return a generic error.

### 6 to 12: the same root causes, found by variant search

Findings 7 to 11 are the missing caller check at individual routes: `/api/connect` (`app.py:1394`), `/api/play-audio` (`app.py:1440`), `/api/wake-word/start` and `/stop` (`app.py:1510`), `/api/random-action` (`app.py:1478`), `/api/action-scan/stop` (`app.py:1497`). Each is a cross-site `POST` that performs a real operation. Their impact is limited: the second check downgraded several of them because the gain is a transient nuisance on your own device, and modern browser private-network policy may block the request outright. Note that `AutoConnectManager` restarts a stopped detector within about two seconds (`app.py:1259` to `app.py:1262`).

Findings 6 and 12 are the same missing size limit at two more read sites: `convert_wav_to_a18` via `readframes` (`audio_converter.py:66`) and the whole-file `f.read()` in `_upload_a18_via_ble` (`app.py:1049`), which runs before a `NotImplementedError`.

**Fix for all six:** the same caller check and the same shared size cap.

## Remediation plan

Ordered by how much each change closes.

1. Add a middleware at `app.py:1350` that rejects unexpected `Host` and `Origin` values and requires a bearer token on every route. Closes findings 1, 7, 8, 9, 10, 11, and blocks the remote path to 2, 3, 4, 5.
2. Add one maximum-bytes check in `audio_converter.py` before conversion. Closes findings 3 and 6, and bounds 12.
3. Bound `ActionScanBody` and cap `silent_candidates.json`. Closes findings 2 and 4.
4. Delete `/api/play-audio-path`. Closes finding 5.

Sketch for step 1:

```python
from urllib.parse import urlsplit
import secrets

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
API_TOKEN = os.getenv("FURBY_API_TOKEN", "").strip()

@app.middleware("http")
async def guard(request, call_next):
    host = request.url.hostname or ""
    if host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    origin = request.headers.get("origin")
    if origin and (urlsplit(origin).hostname or "") != host:
        return JSONResponse({"detail": "forbidden"}, status_code=403)
    if request.url.path != "/" and not secrets.compare_digest(
        request.headers.get("authorization", ""), f"Bearer {API_TOKEN}"
    ):
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    return await call_next(request)
```

Three notes on this sketch:

- The `Host` allowlist is what stops DNS rebinding. During a rebinding attack the `Host` header is the attacker's domain, so it fails the allowlist even though `Origin` and `Host` agree with each other.
- Compare `Origin` against the request host instead of rejecting every request that carries an `Origin`. Browsers send `Origin` on same-origin `POST` fetches too, so a blanket rejection breaks the bundled control panel.
- `GET /api/log` is a read and still needs the token, so the token has to cover every path except the panel itself. The token is the control for a non-browser client that can reach the socket, such as another local user or a non-loopback bind. Do not inject it into the served panel page: anything that can read that page can read the token, which defeats it. For the browser path, the `Host` allowlist is the control that does the work.

## Dependency status

`requirements.txt` previously used only lower bounds (`>=`), with an unpinned Git dependency. That is not reproducible: a clean install today can resolve different versions than the ones that were tested, and it can pick up a compromised release the day it appears.

The file is now pinned: exact versions for the 10 PyPI packages, and a commit SHA for PyFluff. Selected versions are the newest that satisfy both rules below.

- Python 3.11 compatibility. `numpy` 2.5.5 requires Python 3.12, so `numpy` stays at 2.4.6.
- A 10-day minimum release age, so a same-day release with an undiscovered problem is not adopted.
- PyPI and OSV were queried for all 10 pinned versions: 0 known advisories.

| Package | Pinned |
|---------|--------|
| fastapi | 0.168.1 |
| uvicorn[standard] | 0.57.0 |
| bleak | 3.1.0 |
| python-dotenv | 1.2.4 |
| pvporcupine | 4.0.3 |
| pyaudio | 0.2.14 |
| openai | 3.69.1 |
| pydub | 0.25.1 |
| requests | 2.34.2 |
| numpy | 2.4.6 |
| PyFluff | `f2df440a331f7124596ed4840d9f36dc7da3f978` |

Not covered: transitive dependencies and the PyFluff Git source. A lockfile with hashes would cover both. The pin set has not been install-tested.

## Limits of this audit

- Source claims only. Nothing was reproduced in a running instance, so every finding needs the fact in its `Holds if` line confirmed by an owner.
- No threat model file exists in the repository, so each reviewer assumed its own attacker. A `THREAT-MODEL.md` would focus the next pass.
- One pass per unit finds part of what repeated passes find. A second full run merged with the first would add coverage.
- Not run: entry-point pass, lifecycle pass, history lens, dependency parsers.
