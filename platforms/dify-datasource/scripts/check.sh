#!/usr/bin/env bash
# The gate for the Dify data source plugin. It runs the plugin's own unit tests,
# builds the .difypkg the way Dify's CLI builds it, and runs the Marketplace's
# own package checks over the result, because the gate that decides whether this
# plugin may be published is theirs.
#
#   bash platforms/dify-datasource/scripts/check.sh
#
# Env:
#   OFFLINE=1   pass --offline to the validator, which skips the one check that
#               queries the vulnerability database. Everything else still runs.
#
# This machine needs Docker and network access; it needs no Python of its own
# (the repo's runners have 3.9, and the plugin targets 3.12) and no credentials.
# Nothing here calls the Zenrows API.
#
# Run npm run render first; this checks the committed render is current.
set -euo pipefail

repo="$(cd "$(dirname "$0")/../../.." && pwd)"
(cd "$repo" && node scripts/render.mjs --check >/dev/null)

host="$repo/platforms/dify-datasource"
dist="$repo/dist/dify-datasource"
vars="$host/vars.yaml"

pin() {
  local value
  value="$(sed -n "s/^$1: *\"\{0,1\}\([^\"]*\)\"\{0,1\} *$/\1/p" "$vars")"
  [ -n "$value" ] || { echo "$vars has no $1: <value>" >&2; exit 1; }
  printf '%s' "$value"
}

image="$(pin python_image)"
cli="$(pin dify_cli)"
toolkit_sha="$(pin marketplace_toolkit)"
version="$(sed -n 's/^version: *\([0-9][0-9A-Za-z.+-]*\) *$/\1/p' "$dist/manifest.yaml" | head -1)"
[ -n "$version" ] || { echo "$dist/manifest.yaml has no version:" >&2; exit 1; }

cache="$repo/.cache/dify-datasource"
mkdir -p "$cache"

# The plugin's unit checks, on the Python its runner declares. They stub the two
# SDKs, so they need nothing installed and run in under a second.
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$dist:/plugin:ro" -w /plugin \
  "$image" python tests/test_units.py

# What the stubs leave unproven: that the names the modules import exist in the
# packages requirements.txt resolves to. The pip cache is a named volume, so a
# rerun installs nothing.
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$dist:/plugin:ro" \
  -v "$host/scripts/import_probe.py:/import_probe.py:ro" \
  -v dify-datasource-pip:/root/.cache/pip \
  "$image" sh -ec '
    pip install --quiet --disable-pip-version-check --root-user-action=ignore -r /plugin/requirements.txt
    python /import_probe.py /plugin
  '

# The run above resolves every floor to the newest release that satisfies it, so
# a floor that is too low passes while the version a user actually installs does
# not. This pins each requirement at its own floor and probes again.
floors=$(sed -n 's/^\([A-Za-z0-9_.-]*\)>=\([0-9][^,]*\).*/\1==\2/p' "$dist/requirements.txt")
[ -n "$floors" ] || { echo "no >= floors found in requirements.txt" >&2; exit 1; }
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 \
  -e FLOORS="$floors" \
  -v "$dist:/plugin:ro" \
  -v "$host/scripts/import_probe.py:/import_probe.py:ro" \
  -v dify-datasource-pip-floor:/root/.cache/pip \
  "$image" sh -ec '
    echo "$FLOORS" | pip install --quiet --disable-pip-version-check --root-user-action=ignore -r /dev/stdin
    python /import_probe.py /plugin
    echo "the declared floors import too:"
    echo "$FLOORS" | sed "s/^/  /"
  '

case "$(uname -m)" in
  aarch64 | arm64) arch=arm64 ;;
  x86_64 | amd64) arch=amd64 ;;
  *) echo "no Dify CLI release for $(uname -m)" >&2; exit 1 ;;
esac

# Their packager, which is what reads .difyignore and decides what lands in the
# archive. Downloading the release asset is the only way to get it.
bin="$cache/dify-plugin-$cli-linux-$arch"
if [ ! -x "$bin" ]; then
  curl -fsSL -o "$bin.part" \
    "https://github.com/langgenius/dify-plugin-daemon/releases/download/$cli/dify-plugin-linux-$arch"
  chmod +x "$bin.part"
  mv "$bin.part" "$bin"
fi

pkg="$cache/zenrows_datasource-$version.difypkg"
rm -f "$pkg"
"$bin" plugin package "$dist" -o "$pkg"

toolkit="$cache/marketplace-toolkit"
if [ "$(git -C "$toolkit" rev-parse HEAD 2>/dev/null)" != "$toolkit_sha" ]; then
  rm -rf "$toolkit"
  git init -q "$toolkit"
  git -C "$toolkit" fetch -q --depth 1 \
    https://github.com/langgenius/dify-marketplace-toolkit.git "$toolkit_sha"
  git -C "$toolkit" checkout -q FETCH_HEAD
fi

# Their manifest check shells out to yq, and the yq it expects is the jq wrapper
# (it reads `yq -r '.field // ""'`), so jq comes with it. The pip cache is a
# named volume, so a rerun installs nothing.
#
# --pr-body-file is what their sensitive-capability check needs to compare what
# the package does against what the submission says it does; without it that
# check is skipped, and it is the one a reviewer reads first.
docker run --rm \
  -v "$toolkit:/toolkit:ro" \
  -v "$cache:/cache" \
  -v "$host/scripts/pr-body.md:/pr-body.md:ro" \
  -v dify-datasource-pip:/root/.cache/pip \
  "$image" sh -ec '
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends jq >/dev/null
    pip install --quiet --disable-pip-version-check yq
    python /toolkit/validator/validate-difypkg.py "$1" \
      --toolkit-dir /toolkit --pr-body-file /pr-body.md ${2:+--offline}
  ' sh "/cache/$(basename "$pkg")" "${OFFLINE:-}"

echo "dify-datasource: unit checks, packaging and the Marketplace validator all passed."
