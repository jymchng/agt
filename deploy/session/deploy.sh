#!/usr/bin/env bash
set -euo pipefail

app_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source_dir="$app_dir/../../src/agt"
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT

cp "$app_dir"/{app.yaml,main.py,requirements.txt} "$stage/"
mkdir -p "$stage/agt"/{auth,config,providers}
mkdir -p "$stage/agt/session_api/assets"
cp "$source_dir/session_api/"*.py "$stage/agt/session_api/"
cp "$source_dir/session_api/assets/"* "$stage/agt/session_api/assets/"
cp "$source_dir"/{__init__,utils}.py "$stage/agt/"
cp "$source_dir/auth"/{__init__,credentials,device,http,refresh}.py "$stage/agt/auth/"
cp "$source_dir/config/paths.py" "$stage/agt/config/"
cp "$source_dir/providers"/{__init__,anthropic,base,chatgpt,codex_models,fake,http,openai,registry}.py "$stage/agt/providers/"
wasmer deploy --non-interactive --build-remote --dir "$stage" "$@"
