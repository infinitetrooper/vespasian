# Security

Please report a problem privately through **Security > Report a vulnerability** on GitHub, not in a public issue.

- **The local server is for your own computer only.** `vespasian.bot play` turns off Showdown's login checks and listens on 127.0.0.1. Do not expose it to a network.
- **Model files** are read as plain data in the safetensors format, never as code. Do not load a training run's `.pt` files from people you don't trust.
- **The bot's password** is read from the environment or the macOS keychain when it starts, and is never saved.
- **Showdown is pinned** to one version, so its later fixes do not arrive by themselves. Packages it pulls in are updated separately in `pnpm-workspace.yaml`.
