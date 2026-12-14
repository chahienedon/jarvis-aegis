#!/bin/bash
# Entrypoint script for Aegis Docker container
# Allows environment variable override for Ollama base URL

set -e

# Use OLLAMA_BASE_URL env var if set, otherwise default to localhost
OLLAMA_URL="${OLLAMA_BASE_URL:-http://localhost:11434}"

# Modify config.yaml temporarily if running in Docker (when OLLAMA_BASE_URL is set)
if [ -n "$OLLAMA_BASE_URL" ]; then
    # Use sed to update the base_url in config.yaml
    sed -i "s|base_url:.*|base_url: \"$OLLAMA_URL\"|g" config.yaml
fi

# Pass through arguments to main.py
exec python main.py "$@"
