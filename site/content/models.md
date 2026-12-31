# Models

## Built-in models

| Model | Id | Size | Prompts | Access | License |
|---|---|---|---|---|---|
| FeyNobg (default) | `feynobg` | 0.3B parameters | No | Open | Apache-2.0 |
| SAM3 | `sam3` | 0.84B parameters | Text | Gated | SAM License |

Weights download on first use into the Hugging Face cache.

## SAM3 prompts

SAM3 keeps what you describe, such as "the dog". Its edges are softer than FeyNobg's.

SAM3 is gated. Do these steps once:

1. Accept the license at [huggingface.co/facebook/sam3](https://huggingface.co/facebook/sam3).
2. Create a Hugging Face access token.
3. Set the token in `HF_TOKEN`.

```sh
export HF_TOKEN=your_token_here
autonobg run clip.mp4 -o out --model sam3 --prompt "the dog"
```

In PowerShell, set the token with `$env:HF_TOKEN = "your_token_here"`.

## Search the Hub

You can use other models from the Hugging Face Hub if the [nobg](https://pypi.org/project/nobg/) library can load them: BiRefNet in nobg's format, or SAM3.

```sh
autonobg models search matting
autonobg models info owner/name
autonobg models add owner/name
```

In the desktop app, press [**Browse Hub**](app.md#add-models-from-the-hub). `info` and the app show the download size and the license. Check the license before you use a model.

## Compatibility levels

| Level | Meaning |
|---|---|
| `verified` | The repo has nobg's tag and, if it was checked, a matching `config.json` |
| `compatible` | The `config.json` was checked and matches, but the repo has no nobg tag |
| `likely` | Not checked. The tags suggest it may work, and many such repos do not load |
| `unknown` | No useful tag, or the config could not be read, for example because the repo is gated |
| `incompatible` | Checked, and nobg cannot load it |

A search checks each result's `config.json` and downloads no weights. By default it looks at repos with a BiRefNet or SAM3 tag and hides the `incompatible` ones. `--all` on the command line and **Show all** in the app search the whole Hub and list incompatible repos too. A matching config does not prove that the weights load.

You cannot add an `incompatible` repo. To add an `unknown` repo, pass `--force` to `models add`, or press **Add anyway** in the app.

## Use a Hub model

After `models add`, the model is in `models list` and in the app, with the id `hf:owner/name`.

```sh
autonobg run photo.jpg -o out --format png --model hf:owner/name
```

You can also pass `hf:owner/name` to `--model` without adding the repo first. The config is checked before any weights download.

## Your model list

Added models are saved in `models.user.json` in the [data folder](install.md#where-files-go). `autonobg models remove hf:owner/name` removes one. Built-in models cannot be removed.
