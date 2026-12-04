# CI/CD & Release Engineering Audit — ShiftVoice

**Branch Strategy:** `main` (stable) <- `dev` (integration) <- `feature/*` (development)  
**Workflow:** `.github/workflows/ci.yml`

---

## 1. CI Workflow Configuration
- Triggers on `push` (`main`, `dev`, `feature/**`) and `pull_request` (`main`, `dev`).
- Runs `pip check`, `node --check frontend/app.js`, `python -m pytest -v -m "not vertex_integration"` (`GOOGLE_GENAI_USE_VERTEXAI=false`), and `eval.run_eval --component-only`, publishing summary results to `$GITHUB_STEP_SUMMARY`.
- Authenticated `@pytest.mark.vertex_integration` tests (7 tests: 1 Vertex embedding index check + 6 Gemini Live tests) are kept separate and **never** reported as passed in offline CI.

## 2. Creating `dev` from `main` (Manual Command — Not Auto-Created)
```bash
git checkout main && git pull origin main
git checkout -b dev
git push -u origin dev
```

## 3. Recommended GitHub Branch Protection (`main` & `dev`)
- Require a pull request before merging (at least 1 approving review on `main`).
- Require status checks to pass (`Offline Tests, Migrations, Security & Component Eval`).
- Require branches to be up to date before merging.
- Restrict/block force pushes and direct pushes to `main`.
