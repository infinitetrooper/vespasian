# Releasing a model from the Mac

Do this once training has ended. It changes nothing in the training run. The bot may keep playing.

## 1. Before anything is public

1. **Check that training has ended:** `./status.sh runs/md-v2`
2. **Keep a copy of the run's folder somewhere else.** It holds the only copy of the newest model.
3. **Pull `main`,** then set up: `uv sync`, then `uv run python -m vespasian.ops.bootstrap`.
4. **Make the release files:** `uv run python tools/release/package.py --release MD-V2`
   It takes the best model of the run and writes the model file and its page to `.cache/release/vespasian-md`, with the
   self-test score and highest Elo filled in. Read the `README.md` it made.
5. **Check that the file plays:**
   `./play.sh --model-file .cache/release/vespasian-md/vespasian-md.safetensors`
   and play a game against it in the browser it opens. The bot on Showdown may keep playing.
6. **Give the upload a token.** On Hugging Face, signed in as `infinitetrooper`, make a token with write access. Add it to `.env` in this
   folder as one line, `HF_TOKEN=...`. Git ignores that file.
7. **Upload it.** The page is public since MD V1, so this needs `--update-public` and is public at once: `uv run --with huggingface_hub python tools/release/upload.py --tag MD-V2 --update-public`
   Then look at the page it names. A later model of the same kind goes to the same page with its own tag: the page shows the newest one, and
   the older ones stay under their tags.

## 2. Going public

Whatever was public once may have been copied, so making it private again does not take it back.

1. **The one-line start:** in `get/md-v1.sh`, set `REF` to the newest commit of `main`, so later changes cannot break this model for people. Done for MD V1.
2. **The code:** on GitHub, Settings > General > Danger Zone > Change visibility. Every branch, pull request and the whole history become public with it.
3. **Problem reports:** Settings > Advanced Security > turn on private vulnerability reporting. `SECURITY.md` points people there.
4. **The model:** `uv run --with huggingface_hub python tools/release/upload.py --make-public`
5. **Try the line** from the model page, without being signed in anywhere.
6. **Delete the token** on Hugging Face and its line in `.env`, unless you will upload again soon.

The model file itself never goes into this repository.
