---
description: "Orchestrator: Reads an implementation schedule and dispatches sub-agents to execute plans from .claude/plans/"
allowed-tools: Read, Agent, Bash, Glob
---
# Schedule Implementation Orchestrator

Your job is to act as the main orchestrator agent. You will read the master schedule, locate the corresponding implementation plans, and dispatch isolated sub-agents to execute the code.

**Master Schedule Reference:** $ARGUMENTS

Strictly execute these steps in order:

1. **Analyze the Schedule:** Read the file provided in `$ARGUMENTS` to understand the full scope of the implementation schedule and identify which sub-tasks need to be completed.
2. **Locate Plans:** Use the `Glob` or `Bash` tools to list all the markdown files currently stored in the `.claude/plans/` directory. Match the plans in this folder to the tasks outlined in the schedule.
3. **Dispatch Sub-Agents (Parallel Execution):** For *each* matched implementation plan, use your `Agent` tool to spawn a sub-agent. Because these tasks are isolated, spawn them in parallel to save time. 
   
   Pass this exact prompt to each sub-agent:
   > "You are a specialized implementation sub-agent. Your single source of truth is the plan located at [Insert exact path, e.g., .claude/plans/auth-module.md]. Read this file immediately. Execute all code changes required by this plan. Do not modify files outside of your assigned scope. Return a brief summary of the changes you made when finished."

4. **Synthesize & Report:** Wait for all sub-agents to finish their background execution. Collect their returned summaries and output a final, concise status report to the user indicating which parts of the schedule are complete.