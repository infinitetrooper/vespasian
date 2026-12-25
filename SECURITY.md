# Security

Please report a problem privately through **Security > Report a vulnerability** on GitHub, not in a public issue.

- **Model files** are read as plain data in the safetensors format, never as code. Do not load a training run's `.pt` files from people you don't trust.
- **The bot's password** is read from `showdown-live/.env`, which git ignores. Keep that file readable by you alone (`chmod 600`). The password is sent only to Showdown's login server, and is never printed or saved anywhere else.
- **The tests start a Showdown server with its login checks off.** It listens on 127.0.0.1 only. Do not expose it to a network.
- **Showdown is pinned** to one version, so its later fixes do not arrive by themselves. Packages it pulls in are updated separately in `pnpm-workspace.yaml`.
