# One image recipe for every Python service and worker.
#   SERVICE_PACKAGE: uv workspace member to install (ve-api, ve-orchestrator, ve-worker-gateway,
#                    ve-dispatch-agent, ve-worker-dev)
#   SERVICE_MODULE:  module started with `python -m` (ve_api, ve_orchestrator, ve_worker_gateway,
#                    ve_dispatch_agent, ve_worker_dev)
#   EXTRA_APT_PACKAGES: optional Debian packages for the service that needs them (the API installs
#                    ffmpeg so a preview's poster and contact sheet are cut from the render).
# Only the chosen package and its own dependencies are installed, so a worker image holds no
# database or broker client.
# Build context is the repository root.

ARG PYTHON_IMAGE=python:3.13.18-slim-bookworm
ARG RUST_IMAGE=rust:1.91-bookworm

# The other engines the API makes assets with (ve_api.visual_assets.engines), all MIT: releases
# pinned by SHA-256, and the two without a release built from a pinned commit. Every other service
# gets an empty directory. The releases are for x86-64 only, and Jolteon does not compile for ARM64
# with this Rust; another processor goes without them and the API reports them as not installed.
FROM ${RUST_IMAGE} AS engines
ARG SERVICE_PACKAGE
ARG ROOTCAUSE_COMMIT=3c993c50bb1ac86576d937660b1fc7a65131b9a1
ARG JOLTEON_COMMIT=69f0825a118a519257e09b38261cd80d39f4ec34
ARG HULLYEAH_VERSION=0.4.0
ARG HULLYEAH_SHA256=772c232a56312ce4855d66f5ea34df7d39a2e8681815933a3aedc187dc7eaf94
ARG BONEDRY_VERSION=0.2.0
ARG BONEDRY_SHA256=bfde84eb3750ac05fd2ba50cca4dab8423e83b8ca3776bfcbca9ad2a5cafb1d1
ARG CLIPEN_VERSION=0.6.0
ARG CLIPEN_SHA256=db6864b8a6d522de1b142918a99ecf3ff94fedf2669e8523538e1358ebd7b0b5
RUN mkdir /opt/engines && if [ "${SERVICE_PACKAGE}" = "ve-api" ]; then \
        set -e; \
        base="https://github.com/wrong-nebula"; cd /tmp; \
        fetch() { curl -fsSL -o "$1.tgz" "$2" && echo "$3  $1.tgz" | sha256sum -c -; }; \
        if [ "$(uname -m)" = "x86_64" ]; then \
        fetch hullyeah "$base/hullyeah/releases/download/v${HULLYEAH_VERSION}/hullyeah-v${HULLYEAH_VERSION}-linux-x86_64.tar.gz" "${HULLYEAH_SHA256}"; \
        tar -xzf hullyeah.tgz -C /opt/engines --strip-components=1 "hullyeah-v${HULLYEAH_VERSION}-linux-x86_64/hullyeah"; \
        fetch bonedry "$base/bonedry/releases/download/v${BONEDRY_VERSION}/bonedry-linux-x86_64.tar.gz" "${BONEDRY_SHA256}"; \
        tar -xzf bonedry.tgz -C /opt/engines bonedry; \
        fetch clipen "$base/clipen/releases/download/v${CLIPEN_VERSION}/clipen-linux-x86_64-musl.tar.gz" "${CLIPEN_SHA256}"; \
        tar -xzf clipen.tgz -C /opt/engines clipen; \
        else echo "hullyeah, bonedry, clipen and jolteon are left out on $(uname -m)"; fi; \
        for engine in "rootcause ${ROOTCAUSE_COMMIT} rootcause-cli" "jolteon ${JOLTEON_COMMIT} jolteon-cli"; do \
            case "$(uname -m) $engine" in x86_64*) ;; *" jolteon "*) continue ;; esac; \
            set -- $engine; \
            git clone --quiet --filter=blob:none "$base/$1" "$1"; \
            git -C "$1" checkout --quiet "$2"; \
            (cd "$1" && cargo build --quiet --release --locked -p "$3" --bin "$1"); \
            cp "$1/target/release/$1" /opt/engines/; \
        done; \
    fi


FROM ${PYTHON_IMAGE} AS build
ARG UV_VERSION=0.13.10
RUN pip install --no-cache-dir "uv==${UV_VERSION}"
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
COPY workers ./workers
ARG SERVICE_PACKAGE
RUN test -n "${SERVICE_PACKAGE}" \
    && uv sync --locked --no-dev --no-editable --package "${SERVICE_PACKAGE}"
# The API builds a missing 3D model with the pinned Sculta release (ve_api.studio.sculta, which
# also checks the binary's digest before each use). Every other service gets an empty directory.
ARG SCULTA_VERSION=0.5.1
ARG SCULTA_SHA256=21dab1a66b001a521b266c1b82877d50501f5e684f0ff15185d5ae989104d10d
RUN mkdir /opt/sculta && if [ "${SERVICE_PACKAGE}" = "ve-api" ] && [ "$(uname -m)" = "x86_64" ]; then \
        base="https://github.com/wrong-nebula/sculta" \
        && python -c 'import sys,urllib.request as u; u.urlretrieve(sys.argv[1], "/tmp/sculta.tgz")' \
            "$base/releases/download/v${SCULTA_VERSION}/sculta-linux-x86_64-musl.tar.gz" \
        && echo "${SCULTA_SHA256}  /tmp/sculta.tgz" | sha256sum -c - \
        && tar -xzf /tmp/sculta.tgz -C /opt/sculta sculta \
        && echo "Sculta ${SCULTA_VERSION}, GPL-3.0-or-later, source: $base" > /opt/sculta/NOTICE; \
    fi

FROM ${PYTHON_IMAGE}
# The API opts in to ffmpeg for the stills of a rendered preview; every other service leaves this
# empty and keeps the base image.
ARG EXTRA_APT_PACKAGES=""
RUN if [ -n "${EXTRA_APT_PACKAGES}" ]; then \
        apt-get update \
        && apt-get install -y --no-install-recommends ${EXTRA_APT_PACKAGES} \
        && rm -rf /var/lib/apt/lists/*; \
    fi
# Mount points of the artifact store and local scratch. A new named volume copies their owner.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ve \
    && install -d -o ve /var/lib/video-engines/artifacts \
        /var/lib/video-engines/artifacts/staging /var/lib/video-engines/artifacts/objects \
        /var/lib/video-engines/scratch
COPY --from=build /opt/venv /opt/venv
COPY --from=build /opt/sculta /opt/video-engines/sculta
COPY --from=engines /opt/engines /opt/video-engines/engines
COPY workers/render/remotion/src/three/templates /opt/video-engines/scene-templates
ARG SERVICE_MODULE
ENV PATH=/opt/venv/bin:${PATH} \
    PYTHONUNBUFFERED=1 \
    VE_SERVICE_MODULE=${SERVICE_MODULE} \
    VE_HTTP_HOST=0.0.0.0
COPY assets/3d-library/asset-manifest.json /opt/video-engines/assets/3d-library/asset-manifest.json
# The approved characters the API registers at start (ve_api.visual_assets.humanoids).
COPY assets/humanoid/manifest.json assets/humanoid/*.glb /opt/video-engines/assets/humanoid/
# The typeface of drawing labels (ve_api.visual_assets.engines), SIL Open Font License 1.1.
COPY assets/fonts/PlusJakartaSans-Bold.ttf /opt/video-engines/assets/fonts/PlusJakartaSans-Bold.ttf
# The reviewed list of the scientific visual library (ve_api.visual_assets.science).
COPY assets/science/catalogue.json /opt/video-engines/assets/science/catalogue.json
# The verified production skills the Studio discovers and the runner bundle follows. The same
# files travel in the runner release, pinned by runner/provenance.json.
COPY runner/content/.claude/skills /opt/video-engines/runner/content/.claude/skills
COPY runner/provenance.json /opt/video-engines/runner/provenance.json
# The checks a Studio session runs on its own files; the API runs the same ones on an external
# submission (ve_api.studio.external).
COPY runner/scripts /opt/video-engines/runner/scripts
COPY runner/schemas /opt/video-engines/runner/schemas
COPY runner/config /opt/video-engines/runner/config
# The definitions a new installation publishes (ve_api.seed).
COPY config/workflows /opt/video-engines/config/workflows
COPY runner/templates /opt/video-engines/runner/templates

USER ve
CMD ["sh", "-c", "exec python -m \"$VE_SERVICE_MODULE\""]
