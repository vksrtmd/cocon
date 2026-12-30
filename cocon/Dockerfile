# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
# cocon: Node/TS dev image with Claude Code and gh, plus the extras a session asks for
# (`cocon --with`): each one a stage after the base, switched on by a WITH_<NAME>=1 build arg.
# Unselected extras cost nothing: BuildKit skips the stages the chosen path doesn't reach.
# Like the base build, an extras build doesn't go through the egress proxy.
# Multi-arch: builds natively on Apple Silicon (arm64) and x86_64.

ARG WITH_CASSANDRA=0 WITH_CLICKHOUSE=0 WITH_DOCKER=0 WITH_GO=0 WITH_HELM=0 WITH_KAFKA=0 WITH_PLAYWRIGHT=0 WITH_POSTGRES=0 \
    WITH_PYTHON=0 WITH_RUST=0 WITH_TAURI=0

FROM golang:1.27.5-bookworm@sha256:d545147393d9f53226bb60624f0f53a6173493c9d3eb456ec800e15b9152036e AS go-src
FROM clickhouse/clickhouse-server:26.12.5.12@sha256:30aaf1793584875cc525690af0bb7c8efe96523fc1346e03a29fd9345e1a292d AS clickhouse-src
FROM cassandra:5.0.9@sha256:f65a731d1f9cb554205ef5af05ee62b7607076b4b63e4606f52319e84b53db6f AS cassandra-src
FROM docker:29.10.2-cli@sha256:cc8dfc3346c62e18fef4a763004e6a4a09edbe23c2796b5a531bc416fea27439 AS docker-src
FROM astral/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv-src
FROM rust:1.100.1-slim-bookworm@sha256:47145dcd375f5f2a29b245a79009b5a341c6001cf42e9bff5f5e5ab9f4abf16a AS rust-src

# The Go tools: actionlint for the base, gopls for the go extra. Static binaries, so the base ships no
# Go toolchain. One module per `go install`: a single call rejects modules at different versions.
FROM go-src AS go-tools
# Renovate bumps the pins through the `# renovate:` comments.
# renovate: datasource=go depName=golang.org/x/tools/gopls
ARG GOPLS_VERSION=v0.25.0
# renovate: datasource=go depName=github.com/rhysd/actionlint
ARG ACTIONLINT_VERSION=v1.7.12
RUN export CGO_ENABLED=0 GOBIN=/out \
 && go install "golang.org/x/tools/gopls@${GOPLS_VERSION}" \
 && go install "github.com/rhysd/actionlint/cmd/actionlint@${ACTIONLINT_VERSION}"

# The global npm tools, every transitive version from the kit's lockfile (npm-tools/, which Renovate's
# npm manager updates). Install scripts run only for the manifest's allowScripts; the check catches
# a postinstall that left Claude Code's stub in place.
FROM node:26.15.1-bookworm@sha256:46b1474ea201f33d5e7e48161021d9951de265d886ec0e638ebfb430ac3e84be AS npm-tools
WORKDIR /npm-tools
COPY npm-tools/package.json npm-tools/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund \
 && npm rebuild @anthropic-ai/claude-code --ignore-scripts=false \
 && v="$(node -p 'require("./package-lock.json").packages["node_modules/@anthropic-ai/claude-code"].version')" \
 && node_modules/.bin/claude --version | grep -qxF "$v (Claude Code)"

FROM node:26.15.1-bookworm@sha256:46b1474ea201f33d5e7e48161021d9951de265d886ec0e638ebfb430ac3e84be AS base

# --- System toolchain: build basics and core utils --------------------------
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential pkg-config \
      git curl ca-certificates gnupg jq ripgrep fd-find less procps vim-tiny shellcheck \
 && rm -rf /var/lib/apt/lists/*

# --- GitHub CLI ---------------------------------------------------------------
# The keyring's keys, as docs/install_linux.md in cli/cli lists them: a key it adds fails the build
# until it's pinned here. A key doesn't version, so Renovate has nothing to bump.
ARG GH_CLI_FINGERPRINTS="2C6106201985B60E6C7AC87323F3D4EA75716059 7F38BBB59D064DBCB3D84D725612B36462313325"
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /tmp/gh.gpg \
 && GNUPGHOME="$(mktemp -d)" && export GNUPGHOME \
 && gpg --show-keys --with-colons /tmp/gh.gpg | awk -F: -v pinned=" $GH_CLI_FINGERPRINTS " ' \
      $1 == "pub" { p = 1 } \
      $1 == "fpr" && p { p = 0; n++; if (!index(pinned, " " $10 " ")) { print "GitHub CLI keyring: key " $10 " is not pinned" > "/dev/stderr"; bad = 1 } } \
      END { if (!n) print "GitHub CLI keyring: no keys" > "/dev/stderr"; exit bad || !n }' \
 && install -m 0644 /tmp/gh.gpg /usr/share/keyrings/githubcli-archive-keyring.gpg && rm -r /tmp/gh.gpg "$GNUPGHOME" \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list \
 && apt-get update && apt-get install -y --no-install-recommends gh \
 && rm -rf /var/lib/apt/lists/*

# --- actionlint (the go-tools stage)
COPY --from=go-tools /out/actionlint /usr/local/bin/actionlint

# --- Claude Code + TS tooling (the npm-tools stage), their bins on PATH as with npm install -g ----
COPY --from=npm-tools /npm-tools /usr/local/lib/cocon-npm
# Node 25+ no longer bundles corepack, so it comes from the lockfile too.
# ln -s would make a dangling link for a tool the lockfile lost: fail the build instead.
RUN for b in claude corepack tsc typescript-language-server pyright-langserver; do \
      t="/usr/local/lib/cocon-npm/node_modules/.bin/$b"; test -x "$t" || { echo "$t missing" >&2; exit 1; }; \
      ln -s "$t" /usr/local/bin/; done \
 && corepack enable --install-directory /usr/local/bin

# --- Git: GitHub over HTTPS via gh's credential helper (SSH remotes rewritten) --
RUN git config --system credential.https://github.com.helper '!gh auth git-credential' \
 && git config --system url."https://github.com/".insteadOf "git@github.com:" \
 && git config --system --add url."https://github.com/".insteadOf "ssh://git@github.com/" \
 && git config --system --add safe.directory '*'

# The base image's user is "node" (UID 1000); rename it, keeping the UID so
# existing volumes stay readable. Pre-create mount points so volumes inherit ownership.
RUN groupmod -n claude node && usermod -l claude -d /home/claude -m node \
 && mkdir -p /home/claude/.claude /home/claude/.cache /home/claude/go/pkg/mod /home/claude/.npm \
 && chown -R claude:claude /home/claude

ENV CLAUDE_CONFIG_DIR=/home/claude/.claude \
    DISABLE_AUTOUPDATER=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1

# ============================ Extras (root, after the base) ============================
# Each is `<name>-0` (nothing) or `<name>-1` (installs), and the stage `<name>` picks one by
# its WITH_ arg and carries on from the previous extra.

# --- cqlsh, from the server image (it brings its driver as zips; python3 is the base's)
FROM base AS cassandra-0
FROM base AS cassandra-1
COPY --from=cassandra-src /opt/cassandra/bin/cqlsh /opt/cassandra/bin/cqlsh.py /usr/local/lib/cassandra/bin/
COPY --from=cassandra-src /opt/cassandra/pylib /usr/local/lib/cassandra/pylib
COPY --from=cassandra-src /opt/cassandra/lib/*.zip /usr/local/lib/cassandra/lib/
RUN ln -s /usr/local/lib/cassandra/bin/cqlsh /usr/local/bin/cqlsh
FROM cassandra-${WITH_CASSANDRA} AS cassandra

# --- ClickHouse client (single binary)
FROM cassandra AS clickhouse-0
FROM cassandra AS clickhouse-1
COPY --from=clickhouse-src /usr/bin/clickhouse /usr/local/bin/clickhouse
RUN ln -s /usr/local/bin/clickhouse /usr/local/bin/clickhouse-client
FROM clickhouse-${WITH_CLICKHOUSE} AS clickhouse

# --- Docker CLI (static) + buildx/compose plugins; the daemon is the docker sidecar
FROM clickhouse AS docker-0
FROM clickhouse AS docker-1
COPY --from=docker-src /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-src /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins
FROM docker-${WITH_DOCKER} AS docker

# --- Go: the toolchain from the official image, and gopls (the go-tools stage); modules go to the
# gomod volume, the build cache to the cache volume
FROM docker AS go-0
FROM docker AS go-1
COPY --from=go-src /usr/local/go /usr/local/go
COPY --from=go-tools /out/gopls /usr/local/bin/gopls
ENV PATH=/usr/local/go/bin:/home/claude/go/bin:$PATH \
    GOPATH=/home/claude/go \
    GOTOOLCHAIN=local
FROM go-${WITH_GO} AS go

# --- Helm, from its release, checked against the release's signature: the signer's primary key must be one of
# HELM_SIGNERS, keys from helm's KEYS file (each release's notes name its signer's fingerprint). The keys come from
# KEYS at the release's tag, so a Renovate bump needs no other edit; a release by a signer not pinned here
# fails the build until its fingerprint, checked against KEYS and the release notes, joins the list.
FROM go AS helm-0
FROM go AS helm-1
# renovate: datasource=github-releases depName=helm/helm
ARG HELM_VERSION=v4.3.3
# Scott Rigby, George Jenkins
ARG TARGETARCH \
    HELM_SIGNERS="208DD36ED5BB3745A16743A4C7C6FBB5B91C1155 BF888333D96A1C18E2682AAED79D67C9EC016739"
RUN f="helm-${HELM_VERSION}-linux-${TARGETARCH}.tar.gz" \
 && curl -fsSL -o /tmp/helm.tgz "https://get.helm.sh/$f" \
 && curl -fsSL -o /tmp/helm.tgz.asc "https://github.com/helm/helm/releases/download/${HELM_VERSION}/$f.asc" \
 && curl -fsSL -o /tmp/helm-keys "https://raw.githubusercontent.com/helm/helm/${HELM_VERSION}/KEYS" \
 && GNUPGHOME="$(mktemp -d)" && export GNUPGHOME \
 && gpg --batch -q --no-default-keyring --keyring /tmp/helm-keys.kbx --import /tmp/helm-keys \
 && gpg --batch --no-default-keyring --keyring /tmp/helm-keys.kbx --status-fd 1 --verify /tmp/helm.tgz.asc /tmp/helm.tgz \
      | awk -v pinned=" $HELM_SIGNERS " ' \
          $2 == "GOODSIG" { good = 1 } \
          $2 == "VALIDSIG" && index(pinned, " " $12 " ") { ok = 1 } \
          END { if (!(good && ok)) print "helm: the release is not signed by a key in HELM_SIGNERS" > "/dev/stderr"; exit !(good && ok) }' \
 && tar -xzf /tmp/helm.tgz -C /usr/local/bin --strip-components=1 --no-same-owner "linux-${TARGETARCH}/helm" \
 && rm -r /tmp/helm.tgz /tmp/helm.tgz.asc /tmp/helm-keys /tmp/helm-keys.kbx "$GNUPGHOME"
FROM helm-${WITH_HELM} AS helm

# --- kcat, the Kafka client
FROM helm AS kafka-0
FROM helm AS kafka-1
RUN apt-get update && apt-get install -y --no-install-recommends kcat \
 && rm -rf /var/lib/apt/lists/*
FROM kafka-${WITH_KAFKA} AS kafka

# --- Playwright: Chromium's system libs (apt needs root, so not at runtime)
# Browsers themselves are per-version: a launch with `--with playwright` downloads the
# repo's build into ~/.cache/ms-playwright (cache volume).
FROM kafka AS playwright-0
FROM kafka AS playwright-1
# The lockfile's Playwright (npm-tools stage), so this root step runs no freshly resolved package.
RUN /usr/local/lib/cocon-npm/node_modules/.bin/playwright install-deps chromium \
 && rm -rf /var/lib/apt/lists/*
FROM playwright-${WITH_PLAYWRIGHT} AS playwright

# --- psql
FROM playwright AS postgres-0
FROM playwright AS postgres-1
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client \
 && rm -rf /var/lib/apt/lists/*
FROM postgres-${WITH_POSTGRES} AS postgres

# --- Python: uv + pip and venv
FROM postgres AS python-0
FROM postgres AS python-1
RUN apt-get update && apt-get install -y --no-install-recommends python3-pip python3-venv \
 && rm -rf /var/lib/apt/lists/*
COPY --from=uv-src /uv /uvx /usr/local/bin/
FROM python-${WITH_PYTHON} AS python

# --- Rust: the toolchain under /usr/local; crates go to CARGO_HOME, a per-repo volume
# rustup and the toolchain come from the official image (minimal profile); rustup adds the other
# components, checking each against the sha256s in the toolchain's installed channel manifest,
# which comes from the digest-pinned image. The cmp fails the build if rustup replaced that manifest
# with one fetched from the server. The image leaves both trees world-writable, so rust-tree makes
# them root-only writable before they copy in root-owned: a symbolic `COPY --chmod=u=rwX,go=rX`
# left rustup unexecutable under GitHub's 20261028 runner image. cmake is for the build scripts of
# -sys crates that call it (aws-lc-sys, rustls's default crypto, among them). protoc, for prost-build
# and tonic-build, comes from protobuf's release with its include/ tree: Debian's 3.21 lacks the well-known
# types' .proto files. protoc and cargo-nextest: Renovate bumps each arch's tag and sha256 together
# (github-release-attachments, renovate.json), one line per arch, as one regex match can't share a line with another. cargo.sh moves the
# build and target dirs off the bind mount; it goes first on PATH. RUSTUP_AUTO_INSTALL=0: a rust-toolchain.toml naming a target or component the
# image lacks would otherwise make every cargo call try to install it, which the root-owned tree and
# the allowlist (no static.rust-lang.org) refuse.
FROM rust-src AS rust-tree
RUN chmod -R go-w /usr/local/rustup /usr/local/cargo
FROM python AS rust-0
FROM python AS rust-1
COPY --from=rust-tree --chown=0:0 /usr/local/rustup /usr/local/rustup
COPY --from=rust-tree --chown=0:0 /usr/local/cargo /usr/local/cargo
RUN apt-get update && apt-get install -y --no-install-recommends cmake unzip \
 && rm -rf /var/lib/apt/lists/*
# renovate-digest: depName=protocolbuffers/protobuf versioning=regex:^v(?<major>\d+)\.(?<minor>\d+)(\.(?<patch>\d+))?$
ARG PROTOC_TAG_AMD64=v37.1 PROTOC_SHA256_AMD64=46f17ec11a31c78aee697c1e588924b8a3c85d72ffbd10690f6b617a331e4bd8
# renovate-digest: depName=protocolbuffers/protobuf versioning=regex:^v(?<major>\d+)\.(?<minor>\d+)(\.(?<patch>\d+))?$
ARG PROTOC_TAG_ARM64=v37.1 PROTOC_SHA256_ARM64=9a7af4dd2e1fbfd72d84cf8c98733198d0aae28966871e57dca5e90236cc7462
# renovate-digest: depName=nextest-rs/nextest versioning=regex:^cargo-nextest-(?<major>\d+)\.(?<minor>\d+)\.(?<patch>\d+)$
ARG NEXTEST_TAG_AMD64=cargo-nextest-0.9.155 NEXTEST_SHA256_AMD64=57a03a92e0777006803c182d1008645f63970ee1a6ccba205f06ae9971d3ded3
# renovate-digest: depName=nextest-rs/nextest versioning=regex:^cargo-nextest-(?<major>\d+)\.(?<minor>\d+)\.(?<patch>\d+)$
ARG NEXTEST_TAG_ARM64=cargo-nextest-0.9.155 NEXTEST_SHA256_ARM64=5465383920850ab756b0f60e7fabac597413be404d0dc06eb1019553d8f579e5
ARG TARGETARCH
RUN case "$TARGETARCH" in amd64) p=x86_64 pt="$PROTOC_TAG_AMD64" n=x86_64 nt="$NEXTEST_TAG_AMD64";; arm64) p=aarch_64 pt="$PROTOC_TAG_ARM64" n=aarch64 nt="$NEXTEST_TAG_ARM64";; esac \
 && curl -fsSL -o /tmp/protoc.zip \
      "https://github.com/protocolbuffers/protobuf/releases/download/${pt}/protoc-${pt#v}-linux-${p}.zip" \
 && echo "$(case "$TARGETARCH" in amd64) echo "$PROTOC_SHA256_AMD64";; arm64) echo "$PROTOC_SHA256_ARM64";; esac)  /tmp/protoc.zip" \
      | sha256sum -c \
 && curl -fsSL -o /tmp/nextest.tgz \
      "https://github.com/nextest-rs/nextest/releases/download/${nt}/${nt}-${n}-unknown-linux-gnu.tar.gz" \
 && echo "$(case "$TARGETARCH" in amd64) echo "$NEXTEST_SHA256_AMD64";; arm64) echo "$NEXTEST_SHA256_ARM64";; esac)  /tmp/nextest.tgz" \
      | sha256sum -c \
 && unzip -q /tmp/protoc.zip -d /usr/local bin/protoc 'include/*' \
 && tar -xzf /tmp/nextest.tgz -C /usr/local/bin --no-same-owner cargo-nextest \
 && chmod -R go-w /usr/local/bin/protoc /usr/local/include/google \
 && rm /tmp/protoc.zip /tmp/nextest.tgz
COPY --chmod=0755 cargo.sh /usr/local/lib/cocon/cargo/cargo
ENV RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/home/claude/.cargo RUSTUP_AUTO_INSTALL=0 \
    PATH=/usr/local/lib/cocon/cargo:/usr/local/cargo/bin:/home/claude/.cargo/bin:$PATH
RUN m="$(echo /usr/local/rustup/toolchains/*/lib/rustlib/multirust-channel-manifest.toml)" && cp "$m" /tmp/ \
 && CARGO_HOME=/usr/local/cargo rustup component add clippy rustfmt rust-analyzer \
 && cmp /tmp/multirust-channel-manifest.toml "$m" && rm /tmp/multirust-channel-manifest.toml \
 && mkdir /home/claude/.cargo && chown claude:claude /home/claude/.cargo
FROM rust-${WITH_RUST} AS rust

# --- Tauri: the system libs a Tauri app's CI installs for cargo check, clippy and test (WebKitGTK brings GTK 3,
# libsoup 3, JavaScriptCore); the toolchain is the rust extra's.
FROM rust AS tauri-0
FROM rust AS tauri-1
RUN apt-get update && apt-get install -y --no-install-recommends \
      libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev patchelf pkg-config \
 && rm -rf /var/lib/apt/lists/*
FROM tauri-${WITH_TAURI} AS tauri

FROM tauri AS final
# Claude Code policy + entrypoint: often edited, so here, after the extras, an edit rebuilds none of them.
COPY claude/managed-settings.json /etc/claude-code/managed-settings.json
COPY claude/container-notes.md /opt/cocon/container-notes.md
# Language servers as Claude Code plugins, cocon's manifests (claude/lsp-plugins/README.md); the entrypoint loads those whose server is on PATH.
COPY claude/lsp-plugins /opt/cocon/lsp-plugins
COPY --chmod=0755 entrypoint.sh /usr/local/bin/cocon-entrypoint
COPY --chmod=0755 workflow-split.sh /usr/local/bin/workflow-split
# No setuid or setgid files (su, mount, passwd...): inert under no-new-privileges and no
# capabilities, and kept out so a change to either can't open a root path. Last root step, after
# every extra; the build fails if one survives.
RUN find / -xdev -type f -perm /6000 -exec chmod a-s {} + \
 && left="$(find / -xdev -type f -perm /6000)" \
 && { [ -z "$left" ] || { echo "setuid/setgid files remain: $left" >&2; exit 1; }; }
USER claude
ENTRYPOINT ["cocon-entrypoint"]
CMD ["claude"]
