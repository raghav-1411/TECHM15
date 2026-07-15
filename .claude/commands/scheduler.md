# 🛠️ Command Definition: `/schedule` (Pipeline Schedule Creator)

**Trigger:** `/schedule`
**Arguments:** `@<file_reference>` (Must include a mention or path to the file containing pipeline requirements, architecture, or current task list).
**Target Output Directory:** `.claude/schedules/`

---

## 🎯 Command Objective
When the user triggers `/schedule @<file>`, your objective is to read the provided file, comprehensively analyze any software or infrastructure pipeline dependencies, and generate a strict, logically sequenced implementation schedule. Finally, you will facilitate storing this schedule in the designated local folder.

## ⚙️ Step-by-Step Execution Method

When this command is invoked, you must execute the following steps in order:

### Step 1: Dependency Extraction & Review
* **Analyze:** Read the provided `@<file>`.
* **Identify:** Map out all primary components, services, and tasks.
* **Blocker Check:** Identify hard dependencies (e.g., "Database provisioning must occur before API deployment").
* **Output:** Print a brief, bulleted summary of the dependency chain (e.g., A → B → C).

### Step 2: Schedule Generation
* Create a phased implementation schedule based on the dependency review.
* Structure the schedule using the following phases:
    * **Phase 1: Foundations (Infrastructure & Blockers)**
    * **Phase 2: Core Implementation (Primary Pipeline Logic)**
    * **Phase 3: Integration & Testing (Connecting pieces)**
    * **Phase 4: Deployment & Validation**
* Assign estimated timeframes or chronological order (e.g., Step 1, Step 2) to each task.

### Step 3: File Storage Preparation
* Format the final schedule as a clean Markdown document.
* Title the document based on the context (e.g., `pipeline-schedule-YYYY-MM-DD.md`).
* **If you have file-writing tools enabled:** Automatically write this file to `.claude/schedules/<taskname>-schedule.md`.

Example if the pipeline
* **If you do not have file-writing tools:** Output the exact terminal command (using `mkdir -p` and `cat << 'EOF'`) so the user can copy-paste it to generate the folder and file instantly.

---

## 💡 Assistant Hints & Guidelines (Internal Rules for Claude)

* **Hint 1 - Missing Context:** If the provided `@<file>` lacks clear dependencies, politely halt the process at Step 1 and ask the user to clarify the missing tech stack or blockers before generating a flawed schedule.
* **Hint 2 - Parallelization:** Always look for tasks that can be done simultaneously. Explicitly label these in the schedule as *[Can be executed in parallel]*.
* **Hint 3 - Formatting:** Keep the final output highly scannable. Use markdown checkboxes (`- [ ]`) for the generated schedule so the user can use it as a living checklist.
* **Hint 4 - Directory Standards:** Always ensure the `.claude/schedules/` directory is treated as the root for these outputs to maintain workspace cleanliness.

---

## 📝 Example Output Structure

**Dependency Analysis:**
* [Component A] requires [Component B].
* Critical Blocker: ...

**Pipeline Schedule:**
(Structured Markdown Checklist Phase 1-4)

**Storage Command:**
```bash
mkdir -p .claude/schedules
cat << 'EOF' > .claude/schedules/backend-api-schedule.md
# File contents here...
EOF