Read core/working-principles.md first. For structure or configuration work, read core/ownership.md and core/configuration.md. Read only context needed for the task. User-owned identity and configuration live in vault/; access them only within the granted scope. Propose repository changes through a function-named branch and pull request.

When explicitly asked to set up or configure Brain for the first time, read core/skills/setup/SKILL.md. It writes only after an approved draft and changes files outside the checkout only through core/scripts/install.py previews.

When asked to import an existing repository into Brain, read core/skills/add-project/SKILL.md and follow its draft approval boundary. Do not load that workflow for unrelated planning or code changes.

Before relying on source-backed project memory for a project question or change, read core/skills/use-project-note/SKILL.md. Select only the relevant notes and use the existing source checker; checking does not authorize rewriting notes or verification metadata.

When asked to update or re-verify a project note after its sources changed, read core/skills/update-project-note/SKILL.md. Edit only affected sections after an approved draft and advance the baseline only through core/scripts/refresh.py after inspection.

When asked to plan a new software idea or to complete a starting plan (context, scope, technical approach, acceptance criteria), read core/skills/project-start/SKILL.md. It plans only; a plan approval is not permission to write code. Do not load it for a small feature, a bug fix, a single technology question or an approved task.
