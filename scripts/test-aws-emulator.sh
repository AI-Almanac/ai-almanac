#!/usr/bin/env bash
# Isolated AWS API test. Neither the container nor the SDK uses the host's AWS profile.
set -euo pipefail
pushd "$(dirname "$0")/.." >/dev/null
port=19297
state=$(mktemp -d)
container=""
cleanup() {
  if [[ -n "$container" ]]; then docker stop "$container" >/dev/null; fi
  rm -rf -- "$state"
}
trap cleanup EXIT
docker build -t ai-almanac-aws-emulator:local - < deploy/aws-batch/emulator.Dockerfile
container=$(docker run --rm --detach --memory=2g --memory-swap=2g \
  --user "$(id -u):$(id -g)" -p "127.0.0.1:$port:$port" \
  -v "$state:/home/emulator/.aws/emulator" ai-almanac-aws-emulator:local -p "$port")
export AWS_ENDPOINT_URL="https://127.0.0.1:$port"
export AWS_SHARED_CREDENTIALS_FILE="$state/$port/emulator_credentials"
export AWS_CONFIG_FILE="$state/$port/config" AWS_CA_BUNDLE="$state/$port/ca.pem"
export AWS_EC2_METADATA_DISABLED=true AWS_DISABLE_HOST_PREFIX_INJECTION=true
export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE AWS_DEFAULT_PROFILE
unset AWS_WEB_IDENTITY_TOKEN_FILE AWS_ROLE_ARN AWS_CONTAINER_CREDENTIALS_FULL_URI AWS_CONTAINER_CREDENTIALS_RELATIVE_URI
for _ in {1..60}; do
  if curl --silent --fail --cacert "$AWS_CA_BUNDLE" "$AWS_ENDPOINT_URL/__admin/health" >/dev/null; then break; fi
  sleep 1
done
curl --silent --show-error --fail --cacert "$AWS_CA_BUNDLE" "$AWS_ENDPOINT_URL/__admin/health" >/dev/null
ALMANAC_AWS_EMULATOR=1 pixi run -e dev pytest -q tests/test_aws_emulator.py
