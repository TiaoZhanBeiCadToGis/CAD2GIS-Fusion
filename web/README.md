# FiberWeave Web

React/Vite interface for the shared conversion, review and assisted-design API. See [installation and usage](../README.md).

- `/`: project overview, drawing input and optional model configuration.
- `/process/:jobId`: actual task progress.
- `/result/:jobId`: eight-layer delivery, spatial review, intelligent review, candidate planning and version management.

Develop with `web/start-web.ps1`; port 5173 proxies the API to port 8000. The root launcher uses prebuilt `web/dist` in production. Pass `-Rebuild` after changing frontend source. The distributed website ZIP contains the built assets and needs no Node.js on the target computer.
