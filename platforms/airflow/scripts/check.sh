#!/usr/bin/env bash
# The gate for the Airflow provider package. It builds the wheel the way PyPI
# will receive it and then installs that wheel into every Airflow release the
# package claims to support, running the unit suite and Airflow's own provider
# discovery in each.
#
#   bash platforms/airflow/scripts/check.sh
#
# Env:
#   AIRFLOW_VERSIONS="3.4.1"   check one release instead of every one in
#                              vars.yaml. For a quick local loop only; the
#                              workflow runs the full list.
#
# Installing each release with its own official constraints file is not
# belt-and-braces: a bare `pip install apache-airflow==3.1.0` fails to resolve.
#
# This machine needs Docker and network access. It needs no Python of its own
# and no credentials: nothing here calls the Zenrows API.
#
# Run npm run render first; this checks the committed render is current.
set -euo pipefail

repo="$(cd "$(dirname "$0")/../../.." && pwd)"
(cd "$repo" && node scripts/render.mjs --check >/dev/null)

host="$repo/platforms/airflow"
dist="$repo/dist/airflow"
vars="$host/vars.yaml"

pin() {
  local value
  value="$(sed -n "s/^$1: *\"\{0,1\}\([^\"]*\)\"\{0,1\} *$/\1/p" "$vars")"
  [ -n "$value" ] || { echo "$vars has no $1: <value>" >&2; exit 1; }
  printf '%s' "$value"
}

python_image="$(pin python_image)"
versions="${AIRFLOW_VERSIONS:-$(pin airflow_versions)}"
version="$(sed -n 's/^version = "\([0-9][0-9A-Za-z.+-]*\)".*$/\1/p' "$dist/pyproject.toml" | head -1)"
[ -n "$version" ] || { echo "$dist/pyproject.toml has no version" >&2; exit 1; }

# The Python the containers run. The constraints files are published per minor
# version, so this and python_image have to name the same one.
python_minor="$(printf '%s' "$python_image" | sed -n 's/^python:\([0-9]*\.[0-9]*\).*$/\1/p')"
[ -n "$python_minor" ] || { echo "$vars python_image must look like python:3.11-slim" >&2; exit 1; }

cache="$repo/.cache/airflow"
wheels="$cache/wheels"
rm -rf "$wheels"
mkdir -p "$wheels"

# Built in the plain Python image, not the Airflow one: the Airflow image's pip
# refuses to run as root, and the wheel is pure Python, so the interpreter that
# builds it does not reach the artifact.
docker run --rm \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$dist":/dist:ro -v "$wheels":/wheels \
  -v airflow-pip-build:/root/.cache/pip \
  "$python_image" sh -ec '
    cp -r /dist /tmp/build
    cd /tmp/build
    pip wheel --quiet --disable-pip-version-check --no-deps --wheel-dir /wheels .
  '

wheel="$(basename "$(ls "$wheels"/airflow_provider_zenrows-*.whl | head -1)")"
case "$wheel" in
  airflow_provider_zenrows-"$version"-*) ;;
  *) echo "built $wheel, but $dist/pyproject.toml says $version" >&2; exit 1 ;;
esac
echo "airflow: built $wheel"

for airflow_version in $versions; do
  echo "airflow: checking against apache-airflow==$airflow_version"
  docker run --rm \
    -e PYTHONDONTWRITEBYTECODE=1 \
    -e AIRFLOW_VERSION="$airflow_version" \
    -e PYTHON_MINOR="$python_minor" \
    -e WHEEL="$wheel" \
    -e EXPECTED_VERSION="$version" \
    -v "$dist":/work:ro \
    -v "$host/scripts/check_discovery.py":/check_discovery.py:ro \
    -v "$wheels":/wheels:ro \
    -v "airflow-pip-$airflow_version":/root/.cache/pip \
    "$python_image" sh -ec '
      constraints="https://raw.githubusercontent.com/apache/airflow/constraints-$AIRFLOW_VERSION/constraints-$PYTHON_MINOR.txt"
      pip install --quiet --disable-pip-version-check --root-user-action=ignore \
        "apache-airflow==$AIRFLOW_VERSION" --constraint "$constraints"
      # --no-deps so pip cannot re-resolve apache-airflow and undo the
      # constraints the line above just applied.
      pip install --quiet --disable-pip-version-check --root-user-action=ignore \
        --no-deps "/wheels/$WHEEL"
      # Under the same constraints, so the test tools cannot move httpx, which
      # is what the hook and the trigger talk to the API through.
      pip install --quiet --disable-pip-version-check --root-user-action=ignore \
        "pytest>=8.3" "pytest-asyncio>=1.0" "respx>=0.22" --constraint "$constraints"

      export AIRFLOW_HOME=/tmp/airflow
      # From the package root, so pytest reads the asyncio settings in its
      # pyproject.toml. -p no:cacheprovider because /work is read-only.
      cd /work
      python -m pytest -q -p no:cacheprovider

      # What the unit suite cannot prove: that Airflow itself finds the package
      # through its entry point and validates what it declares.
      airflow providers get airflow-provider-zenrows --full -o json | python /check_discovery.py
      # The hook under its connection type, and the trigger module the triggerer
      # resolves a deferral through. The triggers listing names the module, not the class.
      airflow providers hooks | grep -q "zenrows_provider.hooks.zenrows.ZenrowsHook"
      airflow providers triggers | grep -q "zenrows_provider.triggers.zenrows"
    '
done

echo "airflow: the wheel builds and passes on $(printf '%s' "$versions" | tr ' ' ',')."
