# FiberWeave Web

React / Vite interface for the shared CAD2GIS conversion API. See the [root installation guide](../README.md) for prerequisites and startup.

- `/`: input, evidence profile, CRS and optional model configuration.
- `/process/:jobId`: actual pipeline progress and logs.
- `/result/:jobId`: deliverables, model audit and spatial review.

Development: run `web/start-web.ps1` from PowerShell; port 5173 proxies `/api` to port 8000. Add `-Production` for the built site. Generated files, dependencies and runtime data stay outside Git.
