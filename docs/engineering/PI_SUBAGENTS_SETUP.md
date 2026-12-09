# ARTEMIS Pi Subagents Setup

**Status:** Operational configuration  
**Pinned package:** npm:pi-subagents@0.90.0  
**Minimum Pi version:** 1.2.0

## 1. Purpose and authority

This setup provides the Pi runtime profiles for ARTEMIS engineering work. It does not create a second engineering workflow.

- Superpowers Skills provide development methods.
- AGENTS.md is the repository entry point and selects the active responsibility.
- ARTEMIS_AGENT_WORKFLOW.md remains the authority for roles, approvals, phase gates, and evidence.
- The Product Plan, Test Plan, ADRs, QA reports, GitHub Issue/PR, and commit SHAs remain the engineering sources of truth.
- Engineering Lead is the human user. No Subagent may approve on that person's behalf.

There are three logical engineering roles: Architect, Developer, and QA. QA has two execution profiles because test design and read-mostly independent verification require different tool permissions. This is not a fourth engineering role.

## 2. Installation after repository sync

The project-level Pi package declaration is committed in .pi/settings.json:

    npm:pi-subagents@0.90.0

After pulling the repository:

1. Confirm Pi is version 1.2.0 or newer with pi --version.
2. Start Pi from the ARTEMIS repository root.
3. On first use, review and grant trust to this repository's project configuration. Pi does not load project packages/settings until project trust is granted.
4. Pi resolves and installs the pinned npm package from the project package declaration. The installed package cache is local and ignored by Git.
5. Run pi list to confirm pi-subagents is installed. The Subagent tool should then be available to the main session.

No global plugin install is required. The exact package version is pinned in the repository so all users of this project request the same version.

If the project package is not loaded, do not silently continue a Standard or High Risk task as though Subagent isolation and role-specific settings were active. Report the setup blocker.

## 3. Role profiles

| Logical role | Pi profile | Purpose | Skills |
|---|---|---|---|
| Architect | architect | Investigation, Product Plan, technical review/acceptance | brainstorming, writing-plans, systematic-debugging, requesting-code-review |
| Developer | developer | Approved implementation and repair | executing-plans, test-driven-development, systematic-debugging, receiving-code-review, finishing-a-development-branch |
| QA | qa-planner | Test Plan, AC mapping, test authoring before freeze | test-driven-development, systematic-debugging, verification-before-completion, requesting-code-review |
| QA | qa-verifier | Fresh-context verification of committed DEV_SHA | verification-before-completion, requesting-code-review |

Every profile sets inheritSkills: false and names only its required Superpowers Skills. The names must match the name field in each locally installed Superpowers SKILL.md. The project does not copy or vendor your personal Superpowers Skill files.

The using-superpowers bootstrap Skill belongs to the main Pi session. It is intentionally not assigned to child profiles: dispatched Subagents receive their explicit role Skills instead.

## 4. Model assignment

Role profiles currently use model: inherit. This is a deliberate safe default because provider/model IDs are specific to each user's Pi model registry and cannot be inferred from the repository.

Consequences:

- Profiles work immediately with the current parent-session model.
- They do not yet use different models until actual model IDs are assigned.
- Do not insert guessed or illustrative model IDs into committed configuration.

To assign different models, choose exact IDs from the model selector in your Pi installation and replace model: inherit in each profile with the exact provider/model ID. Example syntax:

    model: provider/registered-model-id

Suggested policy:

- Architect: strongest available reasoning model, high thinking.
- Developer: strongest reliable coding/tool-use model, medium or high thinking.
- QA: a different model family from Developer where practical, high thinking.

After selecting exact IDs, consider adding subagents.modelScope with enforce and strict enabled and a separate allow-list for each profile. Do not enable strict modelScope while profiles still use inherit unless that is the intended policy.

## 5. QA execution and Worktree

For Standard and High Risk tasks, QA verification must use a fresh context. The parent should launch qa-verifier with managed Worktree isolation after Developer has committed DEV_SHA.

The v0.90.0 Worktree API accepts HEAD or supported named refs for baseRef; it does not accept a full commit SHA as baseRef. Therefore:

1. Ensure the source task branch is clean and points to DEV_SHA.
2. Launch qa-verifier with worktree enabled and baseRef set to the task branch ref, not a raw SHA.
3. qa-verifier must independently run git rev-parse HEAD and compare it to DEV_SHA before testing.
4. A mismatch is BLOCKED; do not test the branch tip and report it as the requested DEV_SHA.

Worktree isolates tracked working changes from the Developer's workspace, but it is not an operating-system security sandbox. qa-verifier has no Pi write/edit tools; Bash remains capable of writing files, so its prompt explicitly prohibits changes to tracked files. Use OS-level sandboxing if stronger enforcement is required.

Example launch shape (the parent must substitute the actual task branch and SHA values):

    subagent({
      agent: "qa-verifier",
      task: "Verify Task <id>. DEV_SHA=<full SHA>. VERIFICATION_APPROVED_SHA=<full SHA>. Follow the frozen Test Plan.",
      worktree: true,
      options: { baseRef: "refs/heads/work/<issue>-<task>" }
    })

The source checkout must be clean for managed Worktree allocation. Do not use a floating integration branch as a substitute for the task-specific ref.

## 6. Role memory

Each role opts into project-scoped persistent memory:

- Architect: .pi/agent-memory/architect/
- Developer: .pi/agent-memory/developer/
- QA planner and verifier: .pi/agent-memory/qa/

The runtime memory is local-only and ignored by Git. Use it for short, reusable, verified role experience (for example, a confirmed test setup gotcha or a stable architecture investigation pointer).

Do not store authoritative project facts in role memory:

- Architecture decisions belong in ADRs and ARCHITECTURE_CONTRACT.md.
- Current task state and approvals belong in GitHub Issue/PR and workflow records.
- Requirement and acceptance baselines belong in Product Plans and Test Plans.
- Verification results belong in QA reports and must identify the tested SHA.

Memory may summarize where to find an authoritative record, but it must not replace or override it.

## 7. Project package settings

The project settings intentionally disable features that would duplicate ARTEMIS governance or are not currently required:

- Agent management: role definitions are reviewed files in Git.
- Missions: GitHub Issue and ARTEMIS workflow records remain authoritative.
- Watchdog and panes: no automatic monitoring or extra UI dependency.
- External machines: Subagents run locally.
- Session sharing: disabled to keep child session exports from being shared through Gists.

Parallel workflow scripts, automatic merge, schedules, and extra orchestration are not part of the initial deployment.

## 8. Upgrade policy

Do not use an unpinned npm spec or track the package main branch. Upgrade only through an explicit review:

1. Review the release notes and source diff.
2. Check Pi minimum version and configuration compatibility.
3. Test role discovery, model selection, Skill selection, tool allow-lists, fresh context, Worktree SHA checks, and output evidence.
4. Update the exact package version in .pi/settings.json.
5. Record the upgrade and validation result in the relevant engineering change.

## 9. Known configuration boundary

Agent frontmatter and tool allow-lists are runtime policy, not a complete filesystem sandbox. In particular, Bash can write files even when Pi write/edit tools are absent. ARTEMIS QA independence is based on fresh context, explicit SHA verification, a separate managed Worktree, restricted Pi tools, and reviewable test evidence. Treat stronger OS-level isolation as a separate hardening task if required.
