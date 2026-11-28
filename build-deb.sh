#!/usr/bin/env bash
set -euo pipefail
exec ./packaging/build-debs.sh "thinkflow-update" "${1:-1.0.0}" "${2:-./dist}"
