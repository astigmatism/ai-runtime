# AI Runtime development and production boundary

## When someone asks for a model configuration

Start with [the agent recipe runbook](docs/recipe-runbook.md) and [the v2 field reference](docs/recipes.md). On the deployment host, read `.state/AGENTS.md` if present. It holds local conventions and examples. Resolve the user's model, engine and criteria from the live registry, prepared variants and physical devices. The historical examples below the README introduction are background.

- Preserve working settings outside the requested change, especially the designated vision GPU, client aliases and memory residency. Resolve UUIDs and engine pins on the target.
- A request to save a choice means register it and verify it appears in the picker. Activate it only when requested. For a live trial leave the requested choice serving unless the user asks for restoration.
- Use `python3 -m runtime.recipes` in the deployed controller. Stage, preview and install through the locked registry exchange. Keep a verified way back. Supported combinations are machine-local data changes. Do not edit tracked source, generated Compose, the prepared server JSON or release receipts to create a configuration.

## Application releases

Read `README.md` and `docs/deployment.md` before changing deployment behavior. Keep every production checkout on the revision that is actually serving. Use Service Portal for releases on each host.

- Develop and test in `/Users/astigmatism/Projects/ai-runtime` on the Mac.
- Commit and push reviewed source to this repository's `main`, then deploy using AI Runtime's **Update and restart** action in Service Portal.
- `/home/astigmatism/deployments/ai-runtime` on Rosalina is a production deployment checkout. Do not edit or commit application source there, modify running container files, or manually advance the checkout ahead of the deployed revision.
- Preserve the updater's clean-checkout, fast-forward, revision, validation, and workload-draining safeguards. Follow documented recovery procedures for exceptional recovery; do not manufacture active-release receipts.
- Every destructive transition must be survivable without human intervention, and the recovery path must be exercised by tests against the exact failures the deploy paths can produce. Never add a path that can leave the router drained with nothing serving, or a failed recovery resting instead of scheduling the next attempt: this house is run by agents, and a human with no lever is the failure mode. Changes to drain, recovery, or restoration go with `tests/test_restoration.py`.
- Model behavior, configuration rendering and validation, and UI belong in source, along with the rules a configuration record has to follow. Which configurations a machine offers, the bodies that say what each one launches and what it loads beside it, its own renames and retirements, its default, hardware UUIDs, paths, credentials, selected release, an operator's names for models (`.state/aliases.json`, keyed by model id), and other operational state belong in that machine's Git-excluded deployment settings (`.state/host.json` → `profiles_dir`, with `registry.json` beside the bodies). A configuration is a measurement of one machine, so the answer to "what configurations exist here" is reviewable on that machine and not in this repository. Never commit `.state`, `.env`, secrets, model weights, or production conversations.
- Run `python3 -m unittest discover -s tests -v` before publication. The Portal updater also tests its immutable candidate before deployment.
