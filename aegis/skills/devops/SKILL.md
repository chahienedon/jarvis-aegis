---
name: devops
version: 1.0.0
description: Deployment, infrastructure, CI/CD, and container management
author: Aegis Team
tools: [bash, read, edit, glob, grep]
triggers: [deploy, docker, kubernetes, ci/cd, pipeline, infrastructure, terraform, ansible, nginx, server, build, release]
category: devops
---
# DevOps Skill

Use this skill for deployment, infrastructure management, CI/CD, and container orchestration.

## Deployment Checklist

1. **Pre-flight**: Verify all tests pass. Confirm build artifacts are up to date.
2. **Configuration**: Check environment variables, secrets, and config files.
3. **Backup**: Create backups or snapshots before destructive changes.
4. **Deploy**: Execute deployment with rollback plan ready.
5. **Verify**: Run smoke tests and health checks post-deployment.
6. **Monitor**: Watch metrics and logs for anomalies.

## Container Best Practices

- Use multi-stage builds to minimize image size.
- Pin base image versions, not just tags.
- Run as non-root user in containers.
- Use .dockerignore to exclude unnecessary files.
- Implement health checks in Dockerfile.

## CI/CD Guidelines

- Keep pipeline definitions version-controlled.
- Separate build, test, and deploy stages.
- Cache dependencies between runs.
- Use environment-specific deployment targets.
- Implement automated rollback on failure.

## Infrastructure as Code

- All infrastructure changes must go through code review.
- Use immutable infrastructure patterns where possible.
- Tag all resources for cost tracking.
- Document runbooks for manual operations.
