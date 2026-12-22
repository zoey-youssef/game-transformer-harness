# The recording receiver (`gth receive`) as a Linux container: docs/upload.md, "In a Linux
# container". Build it from the repo's root, for x86-64 (the Linux cores are built for nothing
# else):
#
#   docker build --platform linux/amd64 -f docker/receiver/Dockerfile -t gth-receiver .
#
# It holds code only. ROMs, BIOS files, cores, recordings and the certificate are mounted or
# fetched when it runs; Dockerfile.dockerignore lists what may go in, and tests/image_files.py
# checks what did.

# The cores' Linux builds need the glibc of cores.lock's `build` (docs/cores.md, "Linux builds"):
# move this only together with that. The tag it had: noble-20261120.1.
FROM ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391 AS base
# libstdc++: the cores. ca-certificates: fetching cores and settings from GitHub.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates libstdc++6 python3 tzdata \
 && rm -rf /var/lib/apt/lists/*

FROM base AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev rustup
# The uv that wrote uv.lock, as in ci.yml: bump both.
COPY --from=ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f /uv /usr/local/bin/uv
ENV UV_PYTHON=/usr/bin/python3 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /src
COPY rust-toolchain.toml ./
RUN rustup show
COPY . .
RUN uv sync --locked \
 && PYO3_BUILD_EXTENSION_MODULE=1 uv run --locked maturin build --release --locked \
      --compatibility linux --out /wheels
# The licences of the crates built into it, which a public image has to carry. The Python
# packages and Ubuntu's bring their own.
RUN for crate in "${CARGO_HOME:-$HOME/.cargo}"/registry/src/*/*; do \
      for text in "$crate"/LICEN[CS]E* "$crate"/COPYING* "$crate"/NOTICE*; do \
        [ ! -f "$text" ] || install -D -m 644 "$text" "/licences/${crate##*/}/${text##*/}"; \
      done; \
    done && [ -d /licences ]
RUN uv export --locked --no-dev --no-emit-project --output-file /requirements.txt \
 && uv venv /opt/gth \
 && uv pip install --python /opt/gth/bin/python --require-hashes -r /requirements.txt \
 && uv pip install --python /opt/gth/bin/python --no-deps /wheels/*.whl

FROM base
COPY --from=build /opt/gth /opt/gth
COPY --from=build /licences /usr/share/gth/licences
COPY games /usr/share/gth/games
COPY cores.lock LICENSE docker/receiver/healthy.py /usr/share/gth/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Any user will do, but not root: it runs emulators on files from the network.
USER 1000:1000
ENTRYPOINT ["/opt/gth/bin/gth"]
CMD ["receive", "serve", "--help"]
