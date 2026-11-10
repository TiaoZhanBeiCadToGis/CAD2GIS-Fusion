# FiberWeave 1.6.0 integration and release

Execution: native in this chat, followed by independent review. User requested packaging, a release branch and merge to main; version 1.6.0 confirmed on 2026-11-10.

Goal: publish the installed 1.5.15 capabilities plus the independently installed FTTH editor as one reproducible QGIS plugin, with a discoverable unified entry.

Architecture: restore installed, tested source modules into their canonical repository locations on top of main ef9aab5. Keep the cold solver runtime as a distinct pinned source runtime. Build the ZIP from repository sources; exclude local environments, secrets, downloaded imagery and model weights. Large project presets remain a separate local data pack, not copied into the code archive.

## Constraints and review focus

- Do not alter source DWG/GIS, open QGIS sessions, existing development checkouts or installed plugin.
- Git uses the original repository's invoke_project_git.ps1 wrapper, including author verification before committing.
- Preserve solver, prices and project constraints byte-for-byte from the installed snapshot; change only explicit integration/version/build paths.
- Empty engineering projects must open FTTH without requiring a conversion manifest.
- Menu, toolbar and workbench entry must reach the same FTTH editor instance; unloading must retain cancellation/unsaved-work protection.
- ZIP must contain one root metadata.txt, full FTTH code/schema, cold runtime and required vendored dependencies; no developer machine dependency for startup.
- External models and optional survey caches must be described accurately. Do not claim full route recomputation if only regression checks run.
- No broad staging, history rewrite, forced push or direct main push. Merge only after review and checks.

## Tasks

- [x] Inventory and pin installed 1.5.15 source; restore canonical source paths, FTTH tests and regression suites.
- [x] Add a failing native test for unified FTTH entry, then implement the callback entry without duplicating editor state.
- [x] Add deterministic release builder and archive completeness tests; prepare 1.6.0 metadata and notes.
- [x] Run FTTH native behavior suite, packaged startup/integration tests and relevant routing/review regressions.
- [x] Review staged source, archive content and build provenance independently; fix important findings.
- [ ] Commit verified source as configured local author, push release branch, create PR, check CI and merge to main if allowed.

## Ledger

Investigation: installed plugin is 1.5.15, remote main is 1.4.0. FTTH is installed as a separate menu/toolbar extension, but the unified workbench has no FTTH entry. The local root and topology worktrees contain unrelated uncommitted changes; they remain untouched.

Ruling: use a managed C-drive worktree to avoid disturbing current work and filling D. Keep large imagery/model caches outside the code release; ship a separately identified optional local preset pack if needed.

Validation: 31 native FTTH behavior tests, 5 installer/archive tests, 70 routing unit checks and 97 review regression tests passed. Native clean-package entry passed. A real, synthetic UTM48S two-PM import/QProcess/dual-candidate/native-reopen test passed in 464.187 seconds; it is not a new full real-Plan/EJA optimization run. 798 frozen runtime files match the installed source bytes.

Review: independent reviewer found early FTTH teardown before legacy review cancellation; a dirty-workspace native regression reproduced it, then passed after preflight decisions were separated from teardown. Import-without-workspace now offers creation before importing. Focused fix review reports both findings resolved. Final archive is regenerated after source changes.

Ruling: upgrading QGIS may replace plugin-local survey caches. Make one local C-drive backup ZIP, keep it outside Git and document restoring it as external project data. Do not modify the currently installed plugin.
