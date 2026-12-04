# Backend plugins

A plugin is a folder here, `app/plugins/<name>/`, with an `__init__.py`. The app imports every such folder at
startup; with none, it runs as it is. What a plugin can define is listed in [`__init__.py`](__init__.py).

Plugin folders are not part of this repository (git ignores them). They come from their own repository:

- **Local run:** link or copy the folder here. Install what it needs with
  `uv run --with-requirements app/plugins/<name>/requirements.txt uvicorn app.main:app --reload`.
- **Docker:** the image only takes plugins from the build context named `plugins` (a folder that holds plugin
  folders), never from this folder. A `requirements.txt` in a plugin is installed during the build. It has to list
  every package the plugin adds (their dependencies too) with an exact version and hashes
  (`uv pip compile --generate-hashes`). Nothing else is installed, and the build fails on a line without a hash.
  ```yaml
  build:
    context: ./backend
    additional_contexts:
      plugins: ../my-plugins/backend
  ```

**Settings:** in `docker/compose.yml` the backend container only gets the app's own variables, by name. A plugin
that reads its own (`PROWLARR_URL`…) adds them to the backend's `environment` in its compose file or an override file.

**Metrics and security events:** a plugin may define Prometheus metrics (`prometheus_client`) named
`varsis_<plugin>_…`, with labels that never hold user ids, emails, file names or IP addresses (see `app/metrics.py`),
and write security events with `app.audit.event()`. A `Limiter` gets a name for its metric and log lines:
`Limiter(5, 3600, "<plugin>_search")`.

A plugin usually has a second half for the web app: see `frontend/src/plugins/README.md`.
