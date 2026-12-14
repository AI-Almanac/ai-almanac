#!/usr/bin/env bash
# Regenerate web/src/lib/api-types.gen.ts from the FastAPI OpenAPI schema.
# Run via `pixi run generate-api-types`. CI fails if the output is stale.
#
# The generator has its own pinned install in scripts/api-types: openapi-typescript
# only runs on TypeScript 5, while web/ is on the TypeScript major SvelteKit needs.
set -euo pipefail
cd "$(dirname "$0")/.."

python -c "
from ai_almanac.server.app import app
import json, pathlib

pathlib.Path('web/openapi.json').write_text(json.dumps(app.openapi()))
"
npm ci --prefix scripts/api-types --ignore-scripts --no-audit --no-fund --silent
scripts/api-types/node_modules/.bin/openapi-typescript web/openapi.json -o web/src/lib/api-types.gen.ts
rm web/openapi.json
