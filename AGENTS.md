# CAD2GIS agent instructions

## Git command entry point

On Windows, Codex may run commands with an isolated `HOME` such as
`SPB_Data`. Its default `.gitconfig` and `.ssh/config` can be unreadable or
can intentionally use the `codexsandboxoffline` identity. This is a sandbox
boundary, not a repository or GitHub failure.

- Prefer the GitHub connector/API for read-only remote inspection.
- Run repository Git commands through:
  `project/scripts/invoke_project_git.ps1`.
- Do not run a raw Git remote command first and then fall back after it fails.
- Do not edit or delete `SPB_Data`, disable the sandbox, or persistently change
  the user's Windows Git, SSH, proxy, or environment configuration.
- The wrapper changes environment only for its child Git process. Normal
  approval and authorization requirements still apply to pull, push, force
  updates, history rewrites, merges, and other state-changing operations.
- Before committing, verify the repository-local author identity with the
  wrapper. Do not replace it with an agent identity.

Examples from the repository root:

```powershell
& project/scripts/invoke_project_git.ps1 -Doctor
& project/scripts/invoke_project_git.ps1 status --short
& project/scripts/invoke_project_git.ps1 ls-remote --heads origin
& project/scripts/invoke_project_git.ps1 fetch --prune origin
```

These instructions apply to the entire repository. More specific nested
instructions may add constraints but must not bypass this Git entry point.
