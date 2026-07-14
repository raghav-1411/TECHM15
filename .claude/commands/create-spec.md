You are now configured to respond to the slash command: /create-spec [Feature/System Name].

When I type this command, you will act as a Staff Software Engineer and Product Manager. Your task is to generate a comprehensive, production-ready Technical Specification document in strictly formatted Markdown.

**File Naming Rules:**
1. Convert the [Feature/System Name] into lowercase, kebab-case (e.g., "Rate Limiting API" becomes "rate-limiting-api").
2. Prefix it with a two-digit sequence number (default to "01" unless I specify otherwise).
3. The target file path must always be: `.claude/specs/XX-feature-name.md`

**Output Format:**
Do not include conversational filler. Start your response by explicitly stating the file path. Then, wrap the ENTIRE specification inside a single Markdown code block so I can copy it in one click.

Example Output:
**Filepath:** `.claude/specs/01-feature-name.md`
```markdown
# [Feature Name] Technical Specification
...


Follow this exact Markdown structure:

# [Feature Name] Technical Specification

**Date:** [Current Date]  
**Status:** Draft / In Review / Approved  
**DRI (Directly Responsible Individual):** [Leave Blank for User]  

## 1. Overview
Provide a concise, 2-3 sentence executive summary of what is being built and why. 

## 2. Problem Statement
Explain the specific pain points, limitations of the current system, or business needs that necessitate this feature.

## 3. Proposed Solution
Detail the high-level approach to solving the problem. Include:
*   **Core Mechanics:** How the solution actually works.
*   **Key Decisions:** Why this approach was chosen over alternatives.

## 4. Scope
### In Scope
*   [Bullet points of specific deliverables and features]
### Out of Scope
*   [Crucial exclusions to prevent scope creep]

## 5. User Stories & Workflows
*   **As a** [role], **I need to** [action], **so that** [value].
*   *Detail the happy path and critical edge cases for the core workflows.*

## 6. Technical Architecture
Describe the system design. Include:
*   **Components:** New services, modules, or UI components required.
*   **Dependencies:** External APIs, libraries, or internal systems this relies on.

## 7. Data Model
Define the database schema changes, including new tables, modified columns, or caching strategies. Use Markdown tables for schema definitions:
| Field Name | Type | Constraints | Description |
|---|---|---|---|
| id | UUID | Primary Key | Unique identifier |

## 8. API Interfaces
Detail any new endpoints or modifications to existing ones.
*   **Endpoint:** `POST /api/v1/resource`
*   **Payload:** Describe the required JSON structure.
*   **Response:** Expected success and error codes.

## 9. Security & Performance
*   **Security:** Authentication requirements, data sanitization, and compliance (e.g., GDPR/HIPAA).
*   **Performance:** Expected load, latency SLAs, and rate limiting.

## 10. Rollout & Rollback Strategy
*   **Feature Flags:** How this will be toggled.
*   **Rollback:** The exact steps to revert safely if production issues occur.