"""Code Sandbox — isolated Docker execution for untrusted code.

Each task runs in a disposable container with:
- Resource limits (CPU, memory, disk, time)
- Network isolation (optional)
- Read-only filesystem (optional)
- Automatic cleanup after execution
"""
import json
import time
import uuid
import logging
import tempfile
from pathlib import Path
from typing import Optional, Dict, Any
from dataclasses import dataclass, asdict

logger = logging.getLogger(__name__)

# Pre-built images for different languages
LANGUAGE_IMAGES = {
    "python": "python:3.11-slim",
    "node": "node:20-slim",
    "bash": "bash:5",
    "go": "golang:1.21-alpine",
    "rust": "rust:slim",
    "java": "eclipse-temurin:21-jre",
}


@dataclass
class SandboxConfig:
    image: str = "python:3.11-slim"
    timeout: int = 60
    memory_limit: str = "256m"
    cpu_quota: int = 100000
    network_enabled: bool = False
    read_only: bool = True
    working_dir: str = "/workspace"
    env_vars: Optional[Dict[str, str]] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SandboxResult:
    success: bool = False
    stdout: str = ""
    stderr: str = ""
    exit_code: int = -1
    duration: float = 0.0
    container_id: str = ""
    image: str = ""
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class CodeSandbox:
    """Manages Docker-based code execution sandbox."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self.sandbox_dir = self.base_dir / "memory" / "sandbox"
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)
        self._client = None

    def _get_client(self):
        if self._client is None:
            try:
                import docker
                self._client = docker.from_env()
                self._client.ping()
            except Exception as e:
                logger.warning(f"Docker not available: {e}")
                return None
        return self._client

    def is_available(self) -> bool:
        return self._get_client() is not None

    def execute(self, code: str, language: str = "python",
                config: Optional[SandboxConfig] = None) -> SandboxResult:
        """Execute code in an isolated Docker container."""
        client = self._get_client()
        if client is None:
            return SandboxResult(error="Docker not available")

        if config is None:
            config = SandboxConfig(image=LANGUAGE_IMAGES.get(language, LANGUAGE_IMAGES["python"]))

        start_time = time.time()
        container = None

        try:
            # Write code to a temp file
            ext_map = {"python": ".py", "node": ".js", "bash": ".sh",
                       "go": ".go", "rust": ".rs", "java": ".java"}
            ext = ext_map.get(language, ".py")

            with tempfile.NamedTemporaryFile(mode='w', suffix=ext,
                                             delete=False, dir=str(self.sandbox_dir)) as f:
                f.write(code)
                code_file = f.name

            # Mount code file
            code_path = Path(code_file)
            mount_path = f"{config.working_dir}/code{ext}"

            # Build run command based on language
            cmd_map = {
                "python": f"python {mount_path}",
                "node": f"node {mount_path}",
                "bash": f"bash {mount_path}",
                "go": f"sh -c 'cd {config.working_dir} && go run code.go'",
                "rust": f"sh -c 'cd {config.working_dir} && rustc code.rs -o /tmp/out && /tmp/out'",
                "java": f"sh -c 'cd {config.working_dir} && javac code.java && java code'",
            }
            cmd = cmd_map.get(language, f"python {mount_path}")

            # Run container
            container = client.containers.run(
                image=config.image,
                command=cmd,
                volumes={str(code_path.resolve()): {"bind": mount_path, "mode": "ro"}},
                working_dir=config.working_dir,
                mem_limit=config.memory_limit,
                cpu_quota=config.cpu_quota,
                network_disabled=not config.network_enabled,
                read_only=config.read_only,
                remove=False,
                detach=True,
                labels={"aegis": "sandbox", "language": language},
            )

            # Wait for completion
            result = container.wait(timeout=config.timeout)
            exit_code = result.get("StatusCode", -1)

            stdout = container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace")
            stderr = container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace")

            duration = time.time() - start_time

            return SandboxResult(
                success=exit_code == 0,
                stdout=stdout,
                stderr=stderr,
                exit_code=exit_code,
                duration=duration,
                container_id=container.id[:12],
                image=config.image,
            )

        except Exception as e:
            duration = time.time() - start_time
            return SandboxResult(
                error=str(e),
                duration=duration,
                image=config.image,
            )
        finally:
            # Cleanup
            try:
                if container:
                    container.remove(force=True)
            except Exception:
                pass
            try:
                if 'code_path' in locals():
                    code_path.unlink(missing_ok=True)
            except Exception:
                pass

    def list_images(self) -> list:
        """List available sandbox images."""
        return [
            {"lang": lang, "image": img, "available": True}
            for lang, img in LANGUAGE_IMAGES.items()
        ]

    def pull_image(self, image: str) -> bool:
        """Pull a Docker image."""
        client = self._get_client()
        if not client:
            return False
        try:
            client.images.pull(image)
            return True
        except Exception:
            return False

    def cleanup(self, max_age_hours: int = 24) -> int:
        """Remove old sandbox containers."""
        client = self._get_client()
        if not client:
            return 0
        try:
            containers = client.containers.list(
                all=True,
                filters={"label": "aegis=sandbox"}
            )
            removed = 0
            for c in containers:
                try:
                    c.remove(force=True)
                    removed += 1
                except Exception:
                    pass
            return removed
        except Exception:
            return 0

    def get_status(self) -> Dict[str, Any]:
        """Get sandbox status."""
        docker_ok = self.is_available()
        return {
            "docker_available": docker_ok,
            "images": self.list_images() if docker_ok else [],
            "sandbox_dir": str(self.sandbox_dir),
        }
