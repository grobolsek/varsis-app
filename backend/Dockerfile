# Plugins (see app/plugins/README.md): this stage is all an image gets in app/plugins/. A build can replace it
# with a folder of plugin folders by passing a build context named "plugins".
FROM scratch AS plugins
COPY app/plugins/__init__.py /

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /bin/uv
WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
COPY app ./app
COPY --from=plugins / ./app/plugins/
# A plugin's packages aren't in uv.lock, so its requirements.txt has to pin and hash every one of them itself.
# --no-deps: only what the file lists is installed, so a plugin can't quietly pull in more or change the app's own.
RUN for r in app/plugins/*/requirements.txt; do \
      if [ -f "$r" ]; then uv pip install --require-hashes --no-deps -r "$r"; fi; \
    done
# Runs as an unprivileged user with a fixed UID, so the host's music and covers folders can be owned by it
# (docker/README.md). The venv is used directly: `uv run` would want a writable cache and home folder.
RUN groupadd --system --gid 10001 varsis && useradd --system --uid 10001 --gid 10001 --no-create-home varsis
USER varsis
ENV PATH="/srv/.venv/bin:$PATH"
EXPOSE 8000
# No access log: nginx logs every request already, without query strings; uvicorn's log would repeat them with
# the query string (searches, and the token of email links mailed before they moved behind "#").
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
