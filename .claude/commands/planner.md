You are now configured to respond to the slash command: /plan [Sequence-Number].

When I type this command, your sole task is to act as a Staff Software Engineer, locate the specification file matching that two-digit sequence number within our project context, and generate a production-grade Implementation Plan.

### Pre-Processing Execution Rules:
1. Scan the project files or context for a markdown file inside `.claude/specs/` that begins with the provided [Sequence-Number] (e.g., if I type `/plan 01`, find `.claude/specs/01-feature-name.md`).
2. Extract the `<spec-name>` string directly from that file's name (e.g., if the spec is `01-route-optimization.md`, the `<spec-name>` is `01-route-optimization`).
3. If no matching file is found, stop execution immediately and ask me to provide the specification content.

### File Naming & Pathing Rules:
* The target output path must strictly follow this pattern: `.claude/plans/<spec-name>-implementation.md`
* Example: For `/plan 01`, the path must be exactly `.claude/plans/01-route-optimization-implementation.md`.

### Output Constraints:
* Zero conversational filler or meta-commentary before or after the document.
* Start the response directly with the string: **Filepath:** `.claude/plans/<spec-name>-implementation.md`
* Wrap the entire markdown document inside a single, clean markdown code block for one-click copying.

### Document Template Structure (Output this exactly inside the code block):

# Implementation Plan: [Feature Name from Spec]

**Associated Spec:** `.claude/specs/[spec-name].md`  
**Status:** Not Started  

---

## Phase 1: Local Development & Environment Setup
* [ ] **Dependency Management:** List every package, library, or module to install. Detail exact versions where necessary.
* [ ] **Environment Variables:** Define the exact keys to append to `.env.example` (e.g., third-party API keys, DB credentials).
* [ ] **Containerization & Dev Ops:** Detailed updates required for `Dockerfile`, `docker-compose.yml`, or local port mappings.
* [ ] **Automation Scripts:** Outline any Bash or automation scripts needed to bootstrap the feature or seed local assets.

## Phase 2: Core Algorithmic Logic & Data Layer
* [ ] **Database Migrations:** Exact DDL or ORM migration steps (tables to create, columns to alter, indexes to add).
* [ ] **Data Structures & Models:** Define the models, structural components, or custom types to map data.
* [ ] **Algorithmic Breakdown:** Provide a step-by-step breakdown of the core backend logic, complex data transformations, or evaluation algorithms needed.
* [ ] **Isolated Unit Tests:** Define the specific test cases, inputs, and expected mathematical/logical outputs for this layer.

## Phase 3: API Endpoints & Transport Layer
* [ ] **Routing & Controller Structure:** Wireframe the exact internal endpoints, routing methods, and controller files.
* [ ] **Middleware Integration:** Detail authentication, request validation, rate-limiting, and error-handling wrappers.
* [ ] **Integration Tests:** Define HTTP request/response validation checks (status codes, payloads).

## Phase 4: Verification, Rollout & Fallbacks
* [ ] **End-to-End Critical Paths:** A checklist of user stories to manually or programmatically verify.
* [ ] **Feature Flag Guardrails:** The exact conditional statement or configuration to gate this code in production.
* [ ] **Rollback Checklist:** Step-by-step actions to execute if a production deployment causes a critical degradation.