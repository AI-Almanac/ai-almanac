#!/usr/bin/env bash
# Resolve with the same Linux Pixi and git toolchain as the worker.
set -euo pipefail
pushd "$(dirname "$0")/.." >/dev/null
case "${1:---check}" in
  --check|--update) mode=${1:---check} ;;
  *) echo "Usage: $0 [--check|--update]" >&2; exit 2 ;;
esac

stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
for name in benchmark blending forecast; do
  mkdir "$stage/$name"
  cp "src/ai_almanac/envs/$name.pixi.toml" "$stage/$name/pixi.toml"
  cp "deploy/aws-batch/$name/pixi.lock" "$stage/$name/pixi.lock"
done

image=${WORKER_IMAGE:-$(docker build --platform linux/amd64 --target runtime -q -f deploy/aws-batch/Dockerfile .)}
flags=()
if [[ "$mode" == --check ]]; then flags+=(--check); fi
docker run --platform linux/amd64 --rm --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e CONDA_OVERRIDE_CUDA=13.0 -v "$stage:/work" --entrypoint bash "$image" -euc '
  for name in benchmark blending forecast; do
    echo "Checking $name"
    pixi lock --manifest-path "/work/$name/pixi.toml" "$@"
  done
' bash "${flags[@]}"

for name in benchmark blending forecast; do
  target="deploy/aws-batch/$name/pixi.lock"
  if [[ "$mode" == --update ]]; then
    cp "$stage/$name/pixi.lock" "$target"
  else
    cmp "$stage/$name/pixi.lock" "$target" || { echo "Refresh $target with $0 --update" >&2; exit 1; }
  fi
done
