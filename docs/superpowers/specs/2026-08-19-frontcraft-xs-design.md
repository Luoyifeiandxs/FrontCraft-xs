# FrontCraft-xs Design Specification

- Date: 2026-08-19
- Status: Awaiting final specification review
- Supersedes: The product decisions in the 2026-08-16 design specification. The older file remains as historical context.

## 1. Product Purpose

FrontCraft-xs is a local desktop application that turns a product requirement into a runnable, editable frontend demo. Its first release removes the work of building a frontend demo from scratch; it does not promise production-ready frontend delivery.

The application generates two views of the same result:

1. An interactive demo preview inside FrontCraft-xs.
2. A complete Vue project that users can export and continue developing.

## 2. MVP Scope

The MVP accepts product requirements only. It deliberately excludes API specifications, backend source code, real API integration, authentication, and production deployment.

Requirements can be entered in either of two ways:

- A conversational requirement editor, which is the primary path.
- An uploaded requirement document, whose content is incorporated into the same conversation.

The main agent turns the input into a structured, editable requirement summary. The user changes it by talking to the main agent, such as "change the home page to a dashboard," and explicitly confirms it before generation begins.

The confirmed summary contains at least:

- Product goal and target users.
- Page inventory and navigation.
- Core features and interactions.
- Roles and permissions when applicable.
- Mock data entities, fields, and example data.
- User-described visual preferences plus the agent's industry-aware visual recommendations.
- Assumptions and unresolved questions.

## 3. Generated Project Contract

Every generated demo is a complete, runnable frontend project with this fixed MVP stack:

- Vue 3.
- TypeScript.
- Vite.
- Element Plus.
- Local mock data and a mock API abstraction.
- Standard scripts: `dev`, `build`, and `test`.

The generated project must not call a real backend in the MVP. The mock API layer is the future replacement boundary for real integration.

An export contains source code, installation and run instructions, the confirmed requirement summary, the design specification, and the latest verification report.

## 4. Desktop and Harness Architecture

FrontCraft-xs is an Electron desktop application. It reuses the proven runtime and packaging patterns from `D:\Project\AI_Projects\dsh-desktop`, including starting DeepSeek Harness as a local child process, using a random loopback port, local profile and credential storage, process logs, graceful shutdown, and Windows packaging.

The FrontCraft UI is independent from the standard Harness Web UI. Harness runs in the background and is not the end-user workspace.

```text
FrontCraft Electron App
|- Product UI
|  |- Requirement conversation
|  |- Project and version history
|  |- Task board and execution log
|  |- Interactive demo preview
|  `- Source export
|- Product orchestrator
|  |- Version lifecycle and artifact directories
|  |- Explicit generation and repair state machine
|  |- Pass/fail decision and human intervention
|  `- Workspace permission policy
|- DSH adapter
|  |- Harness child-process lifecycle
|  |- Agent event subscription
|  `- Main-agent task submission
`- FrontCraft DSH plugin
   |- Agent presets and instructions
   |- Workflow definitions
   |- Product-specific tools
   `- Structured artifact contracts

DeepSeek Harness
|- Model providers and credentials
|- Agent loop, goals, subagents, and workflows
|- Filesystem, terminal, subprocess, and permission capabilities
`- Durable sessions and event log
```

FrontCraft owns product decisions: whether to proceed, where output is written, whether validation passes, the repair limit, and delivery. DeepSeek Harness owns agent execution, tool calls, workflows, session state, and model-provider access. This boundary limits the effect of breaking Harness changes to the DSH adapter and FrontCraft plugin.

## 5. Agent Responsibilities

The main agent coordinates specialists. It creates task assignments, enforces artifact contracts, merges results, decides when to ask the user a question, and reports status. It does not absorb all frontend implementation work.

| Agent | Inputs | Required outputs | Explicitly excluded |
| --- | --- | --- | --- |
| Requirements analyst | User requirement and conversation history | Page inventory, flows, functional specification, mock-data model, questions | Frontend code |
| UI and visual designer | Confirmed specification | Design tokens, layout description, component inventory, page structure | Changing requirements, running tests |
| Frontend implementer | Confirmed specification and design artifacts | Vue project, components, interactions, mock API layer | Declaring its own work accepted |
| Quality and repair agent | Generated code, runtime logs, validation report | Test result, issue list, narrowly scoped fixes | Changing confirmed requirements or visual direction |

If an implementer finds an ambiguity, it returns the issue to the main agent. The main agent either applies an already-recorded default or asks the user; specialists must not silently invent a new product requirement.

## 6. Generation and Repair Loop

The product uses an explicit, observable state machine rather than an unrestricted agent conversation:

```text
Input requirement
  -> Main agent creates requirement summary
  -> User revises through conversation
  -> User confirms specification
  -> Main agent creates execution plan
  -> Specialists receive tasks
  -> Generated project is assembled
  -> Local demo starts
  -> Automated validation
  -> Repair when validation fails
  -> Revalidation
  -> Preview and export, or stopped-with-report
```

Rules:

- Before user confirmation, agents may produce analysis artifacts but do not write to the final project directory.
- A validation cycle checks the actual generated project, not just agent statements.
- Automated repair is capped at three cycles.
- Each repair must be tied to a recorded validation failure.
- Every cycle stores the agent outputs, commands, runtime logs, validation report, and a source snapshot.
- On success, FrontCraft marks the version previewable and exportable.
- After the third failed repair, FrontCraft stops automation and preserves the latest state, any runnable snapshot, and a report of unresolved issues. The user can continue, revise the requirement, or start another generation.
- The user can pause or cancel at any stage.

## 7. Validation and Delivery

A version becomes deliverable only when all conditions below pass:

1. Dependencies install successfully.
2. `npm run build` succeeds.
3. `npm run dev` starts and exposes a local preview address.
4. Every confirmed page is reachable.
5. No confirmed page is blank, crashed, or emits an unhandled error.
6. At least one path through each key interaction works, including relevant navigation, form submission, filtering, or dialog behavior.
7. The project runs entirely with repeatable mock data.
8. The export contains all required source and documentation artifacts.

The MVP explicitly does not require pixel-perfect visual comparison, real API tests, authentication tests, or full mobile-device compatibility.

## 8. User Experience

The main desktop workspace uses a three-column workflow layout:

```text
Project and version history | Requirement conversation and task progress | Demo preview and export
```

- The left column creates and switches projects or versions.
- The center column is the ongoing conversation with the main agent and displays the current state of the generation loop.
- The right column shows design and page plans before generation, then the interactive demo preview and delivery controls after generation.
- A persistent but collapsed bottom panel exposes Harness and product execution logs for traceability without distracting from the primary workflow.

After delivery, the user keeps using the same conversation to request changes. The main agent explains the affected pages, data, and design artifacts before it acts.

## 9. Project Versions and Artifacts

Users choose the project workspace directory. FrontCraft does not hide source projects under application data.

```text
project-workspace/
|- brief/                 # Confirmed summaries and conversational changes
|- versions/
|  |- v001/
|  |  |- app/             # Complete Vue source
|  |  |- design/          # Design and page artifacts
|  |  |- checks/          # Build, runtime, and test reports
|  |  |- snapshots/       # Repair-cycle source snapshots
|  |  `- manifest.json
|  `- v002/
|- exports/               # User-requested ZIP files
`- project.json           # Project metadata and current version
```

Each version has a mutable draft state while FrontCraft is generating and repairing it. A version becomes immutable only after it passes delivery validation. A request to change a delivered demo copies the last accepted version into a new draft version, normally applying a targeted change. A change that affects information architecture, data models, or global visual direction escalates to a whole-version regeneration. No new version overwrites an earlier one.

Within a draft version, repair snapshots are retained. Only the last validated snapshot becomes the previewable delivered state.

## 10. Security and Permissions

FrontCraft uses workspace-limited, graded permission control:

- Agents may access only the selected FrontCraft workspace and its generated directories.
- The MVP command allowlist includes package installation and the generated project's `dev`, `build`, and `test` scripts, plus their Vite and test child processes.
- The user confirms the destination when FrontCraft first creates or replaces a project.
- The task panel shows commands and their affected scope before package installation, development-server launch, and ZIP export. Routine checks do not interrupt the user command by command.
- Agents cannot read unrelated local files, call real APIs, execute arbitrary shell commands, or access user API keys.
- A request to expand scope must state the reason and requires explicit user approval.

DeepSeek Harness credential storage remains responsible for model-provider keys. Keys must never enter project source, task logs, generated output, or export archives.

## 11. External Prerequisites

The development and user runtime require:

- Windows x64 for the first packaged target.
- Node.js 22 or newer and npm.
- A compatible DeepSeek Harness runtime, initially pinned to the tested DSH Desktop dependency line.
- A configured model provider and API key in Harness credentials.
- Permission to launch local Node processes and listen on loopback addresses.

Chrome or Edge is required only when later adding external-browser validation. The Electron preview is sufficient for the MVP's embedded demo preview.

## 12. Risks and Compatibility Strategy

DeepSeek Harness is currently a developer preview with compatibility-breaking changes expected. FrontCraft will therefore:

- Pin a known-good DSH version.
- Isolate DSH imports and communication behind the adapter and plugin boundaries.
- Run a real-Harness startup, agent workflow, and generated-project validation check before upgrading DSH.
- Upgrade DSH intentionally, with compatibility notes and regression coverage, rather than automatically adopting a new release.

## 13. Explicitly Deferred

- API documents and backend-code inputs.
- Real API integration.
- React and additional generated frontend stacks.
- Authentication and authorization implementation.
- Cloud execution, team collaboration, CI integration, and remote projects.
- Pixel-level visual testing and broad mobile-browser compatibility.
