# Aegis Docker Setup

Your Aegis project is now containerized with Docker. This setup includes:

## Services

- **Ollama**: Local LLM backend (qwen2.5-coder:7b model server on port 11434)
- **Aegis**: Python daemon application (port 8765 for web console)

## Quick Start

1. **Build the Docker image** (if not already built):
   ```bash
   docker build -t aegis:latest -f Dockerfile .
   ```

2. **Start both services**:
   ```bash
   docker compose up -d
   ```

   First run will pull the Ollama image and start Aegis. The Ollama container will be marked unhealthy until Ollama is ready.

3. **Pull the Ollama model** (run this inside the Ollama container):
   ```bash
   docker exec ollama-server ollama pull qwen2.5-coder:7b
   ```

4. **Access Aegis**:
   - Web console: http://localhost:8765
   - CLI (attach to daemon): `docker attach aegis-app` (Ctrl-P Ctrl-Q to detach)
   - Direct command: `docker exec -it aegis-app python main.py run "your task"`

## Key Files

- **Dockerfile**: Multi-stage build, python:3.11-slim runtime, venv for dependencies
- **docker-compose.yml**: Defines Ollama + Aegis services with healthchecks and volumes
- **.dockerignore**: Excludes __pycache__, .venv, logs, etc.
- **entrypoint.sh**: Updates config.yaml to point to Ollama service endpoint

## Volumes

- `ollama-models`: Persists downloaded models
- `./logs`: Aegis logs
- `./memory`: Aegis tool index and memory
- `./tools`: Live bind-mount for development

## Troubleshooting

- **Aegis fails to connect to Ollama**: Wait for Ollama health check to pass (~30s), or manually pull the model: `docker exec ollama-server ollama pull qwen2.5-coder:7b`
- **Check logs**: `docker logs aegis-app` or `docker logs ollama-server`
- **Restart services**: `docker compose restart`
- **Full reset**: `docker compose down && docker volume rm aegis_ollama-models`

## Next Steps

- Push the `aegis:latest` image to a registry (Docker Hub, private registry)
- Set up CI/CD to rebuild on code changes
- Run Aegis tasks: `docker exec aegis-app python main.py run "system health check"`
- Scale with Docker Swarm or Kubernetes
