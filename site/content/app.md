# Desktop app

Run `autonobg` with no arguments to open the window. To open it with files already queued, run `autonobg open clip.mp4 shots/`.

[![The window while the first of two clips is processing, with a progress bar, frame rate, and time left](img/app-progress.png)](img/app-progress.png)

Some screenshots on this page use a test model named Fake. It is hidden in normal use, and the frame rate it shows is not the speed of a real model.

## Queue files

- Press **Add files...** or **Add folder...**, or paste a path and press **Add**.
- Turn on **Include subfolders** before you add a folder to take the folders inside it.
- Turn on **Skip if outputs exist** to leave finished files alone.
- Press **x** on a row to remove it.

## Choose the model and outputs

Pick a model under **MODEL**. A model that takes text, such as SAM3, also shows a box for a prompt. A gated model says whether `HF_TOKEN` was found.

[![SAM3 selected, with the prompt box and a warning that the model needs HF_TOKEN](img/app-sam3.png)](img/app-sam3.png)

| Control | What it does |
|---|---|
| **OUTPUT** | Turn on any of ProRes 4444, PNG sequence, and matte |
| **DEVICE** | **Auto**, **CUDA**, **MPS**, or **CPU** |
| **Batch size** | Frames per model call. Lower it if memory runs out |
| **Half precision (CUDA)** | Use fp16 |
| **Refine foreground colour** | Estimate the foreground color under soft edges |
| **Temporal smoothing** | Smooth the matte across frames. Off by default |
| **OUTPUT FOLDER** | Where results go. The default is `auto-nobg` in your Videos folder (Movies on macOS) |

## Run and check

Press **Start**. The bar at the bottom shows overall progress, frames per second, and the time left. Press **Cancel** to stop.

A file that fails shows the reason on its row, and the other files still run. Press **Retry failed** to run the failed files again, or **Clear finished** to tidy the queue.

[![A finished batch with two files done and one unreadable file marked as failed](img/app-batch-done.png)](img/app-batch-done.png)

## Add models from the Hub

Press **Browse Hub** and type a search. Each result shows a [compatibility level](models.md#compatibility-levels). **Show all** searches the whole Hub, not just nobg-tagged repos. Incompatible repos rank last, so they appear only when fewer than 20 better matches exist.

[![Hub search results for birefnet: nobg/BiRefNet and nobg/BiRefNet-Finetuned labelled compatible, then repos labelled unknown because they have no config.json](img/app-hub-search.png)](img/app-hub-search.png)

The results above are sorted by compatibility, then downloads, so repos that are known to load come first.

Press **Add** to see the download size and license, then press **Add model**. For a repo that could not be checked, the button reads **Add anyway**. The model appears next to the built-in ones. Press **Remove** to drop a model you added.

[![The confirmation card for a Hub model, showing its download size and license](img/app-hub-confirm.png)](img/app-hub-confirm.png)

## From DaVinci Resolve

When you open the app from [Resolve](resolve.md), the queue lists timeline clips instead of files. Press **Reload timeline** after you move the playhead.
