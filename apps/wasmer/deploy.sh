#!/usr/bin/env bash
set -euo pipefail

deploy_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source_dir="$deploy_dir/../../src/agt"
app_dir="$deploy_dir/../agt_session"
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT

cp "$deploy_dir"/{app.yaml,main.py} "$stage/"
cat "$app_dir/requirements.txt" "$deploy_dir/requirements.txt" > "$stage/requirements.txt"
mkdir -p "$stage/agt"/{auth,config,providers}
mkdir -p "$stage/agt_session/assets"
cp "$app_dir/"*.py "$stage/agt_session/"
cp "$app_dir/assets/"* "$stage/agt_session/assets/"
cp "$source_dir"/{__init__,utils}.py "$stage/agt/"
cp "$source_dir/auth"/{__init__,credentials,device,http,refresh}.py "$stage/agt/auth/"
cp "$source_dir/config/paths.py" "$stage/agt/config/"
cp "$source_dir/providers"/{__init__,anthropic,base,chatgpt,codex_models,fake,http,openai,registry}.py "$stage/agt/providers/"
wasmer deploy --non-interactive --build-remote --dir "$stage" "$@"
