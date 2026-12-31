# Worker protocol

This is the contract between the Blood app (`core/worker.blood`) and the Python worker (`worker/src/auto_nobg_worker`). Change it here first, then on both sides.

## Launching

The app starts the worker as a child process with piped stdin, stdout and stderr:

```
uv run --project <worker_dir> --frozen --no-dev --extra <accel> python -m auto_nobg_worker
```

- `<accel>` is `cu130` when an NVIDIA GPU is present on Windows or Linux, otherwise `cpu`. On macOS, `cpu` resolves to the PyPI torch build, which has MPS. Intel Macs are not supported: the last x86_64 macOS torch is 2.2.2, and transformers 5 (required by nobg) disables torch below 2.4.
- `UV_PROJECT_ENVIRONMENT` points at `<data_dir>/worker-venv`, so the install folder stays read-only.
- `AUTONOBG_MODELS_JSON` points at `<resource_dir>/models.json`, so an installed layout finds the registry.
- `HF_HOME` is left alone unless the user sets it. Model weights go to the normal Hugging Face cache.
- `AUTONOBG_ALLOW_FAKE=1` in the environment enables the `fake` model (tests and CI only).

## Framing

- JSON-RPC 2.0. One JSON object per line, UTF-8, `\n` terminated. No pretty printing.
- **stdout carries only protocol messages.** Logs, warnings and tracebacks go to stderr.
- The app sends requests with integer `id`s. The worker answers each request exactly once, with `result` or `error`.
- The worker may send notifications (no `id`) at any time.
- `job.run` and `models.pull` run one at a time. The worker keeps reading stdin while they run and answers every other request right away, so responses can arrive out of request order.

## Stalls

The app gives up on a worker that is alive but writes no stdout line: after 600 s, or after 120 s when the last `progress` had `stage: "infer"`. `AUTONOBG_WORKER_STALL_S` (whole seconds) replaces both limits. The app then kills the worker.

## Requests

### `hello`

Params: `{}`.

Result:

```json
{"worker_version": "0.1.0", "nobg_version": "0.3.2", "torch_version": "2.11.0", "python_version": "3.12.8",
 "devices": ["cuda", "cpu"], "default_device": "cuda", "gpu_name": "NVIDIA GeForce RTX 5080 Laptop GPU"}
```

`devices` lists usable devices from this set, best first: `cuda`, `mps`, `cpu`. `gpu_name` is `null` without a GPU.

### `models.status`

Params: `{"model_id": "feynobg"}`. Result: `{"model_id": "feynobg", "downloaded": true, "gated": false, "size_bytes": 885000000}`. `size_bytes` is `null` when unknown.

### `models.pull`

Params: `{"model_id": "feynobg"}`. Downloads the weights into the Hugging Face cache. A download cannot be cancelled with `job.cancel`; only `shutdown` or closing stdin stops it. It sends `progress` notifications with `job_id: "pull:<model_id>"`, `stage: "download"`, and `done`/`total` in bytes. Result: `{"model_id": "feynobg", "downloaded": true}`.

### `models.search`

Live Hugging Face Hub search, in the spirit of the HF quicksearch box. Params: `{"query": "birefnet", "limit": 20, "only_compatible": true, "check": true}`. `limit` is 1 to 50. `check` defaults to the value of `only_compatible`. The app sends `check: true` for every search, also with `only_compatible: false`. Result:

```json
{"query": "birefnet", "results": [
  {"repo": "ZhengPeng7/BiRefNet", "model_id": "hf:ZhengPeng7/BiRefNet", "downloads": 1200000, "likes": 450,
   "tags": ["birefnet", "image-segmentation"], "pipeline_tag": "image-segmentation", "gated": false,
   "loader": null, "compat": "incompatible",
   "reason": "original BiRefNet format (remote code), not nobg format; convert with nobg's re-parameterize tool",
   "prompts": false, "last_modified": "2026-10-01T12:00:00Z"}
]}
```

- The worker ranks a candidate pool that is much larger than `limit`, because many of the most-downloaded tagged repos do not load. Each query is `huggingface_hub.HfApi.list_models(search=query, sort="downloads", limit=100, expand=[...])`, narrowed by `filter=` (a tag) or `author=`, and the worker merges the results:
  - With `only_compatible`, or an empty query: one query per compatibility tag (`nobg-birefnet`, `birefnet`, `nobg-sam3`, `sam3`).
  - Otherwise: one query with no tag, one for `nobg-birefnet` and one for `nobg-sam3`.
  - Always: one query each for the authors `nobg` and `feyninc`, so their repos are candidates however few downloads they have.
- With `check`, the worker reads `config.json` of every candidate, 8 at a time: nobg's own repos (those authors and tags) first, then by downloads. It downloads no weights. A repo with no `config.json` in its file list needs no request. A cached `config.json` of the listed commit needs none either.
- All checks of one search share a budget of 10 s, after the listing queries. A repo whose check fails, or has not finished in the budget, is `unknown`, with the failure in `reason`.
- Measured: with a warm cache a search takes about 1 s. With nothing cached it takes about 1 s for `matting`, 3 to 5 s for `birefnet` and `sam3` (about 70 configs), and 6 to 11 s for an empty query (about 170 configs). A slow connection or repo can use up the budget, and the unfinished repos are then `unknown`. The worker sends no progress for it.
- `check_limit` (a positive integer) checks only that many candidates, in the order above. Without it, all are checked. Unchecked candidates, and all of them without `check`, carry the tag-based guess.
- With `only_compatible`, `incompatible` repos are left out. The results are then sorted by `compat` in the order below, then downloads, and cut to `limit`.
- `compat`, best first:
  - `verified`: the `config.json` matches nobg's format and the repo has the matching `nobg-birefnet` or `nobg-sam3` tag. An unchecked row is `verified` on the tag alone.
  - `compatible`: checked, the `config.json` matches, and there is no matching nobg tag.
  - `likely`: unchecked, a `birefnet` or `sam3` tag. It is a guess, and many such repos do not load.
  - `unknown`: unchecked with none of these tags (`reason` is `null`), or checked and the config could not be read (no `config.json`, gated without access, check failed; `reason` says which).
  - `incompatible`: checked and nobg cannot load it. `reason` says why. The app should not offer it.
- The config matches when `model_type` is `sam3` or `sam3_video`, or when there is no `model_type` and it has `vision_hidden_size` and `default_prompt` (SAM3) or `embed_dim` and `depths` (BiRefNet). The repo must also have `model.safetensors`. A matching config does not prove that the weights load.
- `reason` is a string or `null`. It is `null` for `verified`, `compatible` and `likely`.
- `loader` is `auto` (BiRefNet) or `sam3`. A checked row takes it from the config, an unchecked or `unknown` row from the tags. It is `null` for `incompatible`, and when an unchecked or `unknown` row has no such tag. `prompts` is true when `loader` is `sam3`.
- Network errors map to `DOWNLOAD_FAILED`.

### `models.inspect`

Params: `{"repo": "owner/name"}`. It reads `model_info(repo)` (tags, gated, card data, safetensors size) without downloading weights. Result: the same object as one checked search result (it also reads `config.json`), plus `size_bytes`, `license`, and `description` (the first paragraph of the model card, or `null`). It is used before adding a model, so the UI can show what the user is about to download.

### Hub model ids

Anywhere a `model_id` is accepted (`models.status`, `models.pull`, `job.run`), it may also be `hf:<owner>/<name>`. The worker resolves it without `models.json`: it runs the `models.search` config check, takes the loader from the config, and takes `gated` from `model_info`. `models.status`, `models.pull` and `job.run` all do this before any weights download. A repo that is `incompatible`, or `unknown` for any reason but gating, fails `MODEL_UNKNOWN` with the message `<owner>/<name>: <reason>`. For a gated repo whose config cannot be read, the loader comes from the tags and the download fails `MODEL_GATED`. Weights that do not match a matching config also fail `MODEL_UNKNOWN` at load, because loading is strict. When the Hub is unreachable, the tags come from the cached model card and the config from the cache. The app keeps user-added models in `<data_dir>/models.user.json` (same schema as `models.json`, with `"source": "user"`), merged after the built-ins. It passes their ids to the worker in `hf:` form.

### `job.run`

Params:

```json
{
  "job_id": "j1",
  "model_id": "feynobg",
  "prompt": null,
  "device": "auto",
  "batch_size": 1,
  "half": true,
  "refine_foreground": false,
  "temporal_smooth": 0.0,
  "width": 1920,
  "height": 1080,
  "frames": 240,
  "decode_argv": ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", "0.000000", "-i", "in.mp4", "-frames:v", "240", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
  "outputs": [
    {"kind": "prores4444", "pix_fmt": "rgba", "path": "out/clip_nobg.mov",
     "encode_argv": ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "1920x1080", "-r", "24000/1001", "-i", "pipe:0", "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", "-vendor", "apl0", "out/clip_nobg.mov"]},
    {"kind": "matte", "pix_fmt": "gray", "path": "out/clip_matte.mov", "encode_argv": ["..."]}
  ]
}
```

Rules:

- `device`: `auto`, `cuda`, `mps` or `cpu`. `auto` takes `hello.default_device`.
- `half` asks for fp16 and applies only on `cuda`.
- `prompt` applies only to models with `prompts: true` in `models.json`. Other models ignore it.
- `temporal_smooth` is an EMA weight in `[0, 1)` on the matte: `m_t = (1 - a) * raw_t + a * m_{t-1}`. `0` turns it off.
- The worker runs `decode_argv` as one child process. Its stdout is raw `rgb24`, `width * height * 3` bytes per frame. Blood has already put the scaling and the frame limit in the argv.
- For each output, the worker runs `encode_argv` as a child process and writes raw frames to its stdin. For `pix_fmt: "rgba"` it writes `width * height * 4` bytes per frame: RGB from the source, alpha from the matte. When `refine_foreground` is true, the worker estimates the foreground colour first. For `pix_fmt: "gray"` it writes `width * height` bytes per frame: the matte only.
- `frames` is the number of frames the app expects. The worker stops at end of stream from the decoder, even when fewer frames arrive. It reports the real count.
- When the source has audio, the ProRes 4444 `encode_argv` has a second input after `-i pipe:0`: `[-ss <start>] -t <length> -i <source>`, then `-map 0:v -map 1:a? -c:a pcm_s16le`. It covers the same frames as `decode_argv`, with `-ss` at the exact start of the first frame. Mattes and PNGs carry no audio.
- **Staged outputs.** `path` is the final file. For `png_seq` it is the final folder's printf pattern (`dir/name_%06d.png`, a literal `%` written `%%`). The encoder never writes `path` directly: the last item of `encode_argv` is `staging`, a sibling with the same extension. For a movie that is `dir/.name.partial.mov`. For `png_seq` it is a pattern inside a sibling staging folder, `dir/.name_nobg_png.partial/name_%06d.png`. Each output object carries `staging` next to `path`.
  - On success, the worker renames each `staging` onto `path`, after every encoder has exited 0. A movie uses an atomic replace. For a PNG folder it renames the old final folder aside, renames the staging folder into place, then deletes the old one.
  - On failure or cancel, the worker deletes only the `staging` files and staging folders. An existing output at `path` is never touched until a job succeeds.
  - The worker creates the staging parent folders, and removes the staging folders it created.
  - The app never pre-creates output folders. Leftover `.partial` items from a killed process are safe to delete and are ignored by `--skip-existing`.
- **Liveness.** During `load_model`, `download` and `finalize`, the worker sends a `progress` notification at least every 15 s, even when nothing changed, as a heartbeat. During `download`, it reports byte progress when available. The app's stall limit therefore needs only to cover gaps between notifications, not whole downloads.
- **Interrupts.** The worker ignores SIGINT and the console Ctrl-C event. It stops only on `job.cancel`, `shutdown`, or stdin EOF, so the app controls cleanup.
- A decoder that yields no frames fails the job with `FFMPEG_FAILED`.
- ProRes 4444 is converted and tagged as BT.709. ffmpeg would otherwise use BT.601, which Resolve reads as a colour shift on HD.
- PNG sequences are numbered from 0 (`-start_number 0`), which is what `ImportResults` reports.
- `kind` is informational for the worker (`prores4444`, `png_seq`, `matte`). All format decisions live in `encode_argv`.
- After the decoder ends, the worker closes each encoder's stdin and waits for every child. Any nonzero exit fails the job with `FFMPEG_FAILED` and the last 4 KB of that child's stderr.

Result: `{"job_id": "j1", "frames": 240, "elapsed_s": 31.2, "fps": 7.7, "outputs": ["out/clip_nobg.mov", "out/clip_matte.mov"]}`.

### `job.cancel`

Params: `{"job_id": "j1"}`. Result: `{"job_id": "j1", "cancelled": true}`. `cancelled` is `false` if no job has that id. The running `job.run` then fails with `CANCELLED`, after it kills its ffmpeg children and deletes partial outputs.

### `shutdown`

Params: `{}`. Result: `{}`. The worker cancels any running job, answers, and exits 0. When stdin reaches EOF, the worker behaves the same way.

## Notifications

`progress`:

```json
{"jsonrpc": "2.0", "method": "progress", "params": {"job_id": "j1", "stage": "infer", "done": 120, "total": 240, "fps": 8.1}}
```

- `stage` is one of: `load_model`, `download`, `infer`, `finalize`.
- `total` is `null` when unknown. `fps` is `null` outside `infer`.
- The worker sends at most 10 per second per job, plus always the first and the last.

`log`: `{"level": "info"|"warn"|"error", "message": "..."}`. For messages the app should show to the user, such as "CUDA unavailable, falling back to CPU".

## Errors

Error object: `{"code": <int>, "message": "<human text>", "data": {"kind": "<KIND>", "detail": "..."}}`.

| code | kind | When |
|---|---|---|
| -32700 | `PARSE_ERROR` | A line is not JSON |
| -32600 | `BAD_REQUEST` | Not a valid request, or bad params |
| -32601 | `METHOD_NOT_FOUND` | Unknown method |
| 1001 | `MODEL_GATED` | HF returned 401/403 for a gated repo. The message says to accept the license at `https://huggingface.co/<repo>` and set `HF_TOKEN`. |
| 1002 | `MODEL_UNKNOWN` | `model_id` is not in `models.json`, `fake` without `AUTONOBG_ALLOW_FAKE=1`, or a Hub repo that is missing, has no `config.json`, or is not in nobg format |
| 1003 | `DOWNLOAD_FAILED` | Network or disk error while downloading |
| 1010 | `FFMPEG_FAILED` | A decode or encode child exited nonzero, or a pipe broke |
| 1011 | `OOM` | CUDA or MPS out of memory. The message suggests `batch_size: 1`, or the CPU device. |
| 1012 | `CANCELLED` | `job.cancel` or `shutdown` stopped the job |
| 1013 | `BUSY` | `job.run` or `models.pull` arrived while another one was running |
| 1099 | `INTERNAL` | Anything else. `detail` holds the traceback. |

## Model registry

The worker reads `models.json` from the repo root, or from the path in `AUTONOBG_MODELS_JSON`. It maps `loader` to an engine:

- `auto`: `nobg.BiRefNet.from_pretrained(hf_repo)`, so `auto` models must be BiRefNet.
- `sam3`: `nobg.Sam3.from_origin(hf_repo)`
- `fake`: `FakeEngine`, alpha `= 255` where luma `> 128`, else `0`
