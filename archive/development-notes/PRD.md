Product Requirements Document: Incident Response Agent
Code Relay 5.0, Web2 Track: Agentic AI & Automation | Built on TrueForge | Draft v1 | Team: Crusaders
1. Overview
The Incident Response Agent takes over the repetitive first hour of an on-call incident. When an alert fires, it investigates logs, metrics and recent deploys in parallel, ranks the likely root causes, proposes a fix, and pauses for human approval before any irreversible action. After approval it applies the fix, verifies recovery, and produces a one-page report an engineer can act on in under 2 minutes. It remembers past incidents so repeat issues are diagnosed faster.
This PRD defines the product for Round 1 of the hackathon. It supports both submission tiers: Blueprint (deck + Agent Card) and Prototype (adds a working agent, a repo and a demo video of at most 3 minutes).
2. Problem Statement
On-call engineers lose 30 to 60 minutes per incident sifting through thousands of log lines and dashboards across several tools before they can even name a cause. The steps are repetitive: check recent deploys, scan error spikes, compare metrics, match against past incidents. Delay in this phase extends downtime, while rushed manual fixes risk making the outage worse.
3. Goals and Non-Goals
Goals
• Complete a real job of 5+ steps across 2+ tools or data sources, from alert to final report.
• Plan, act, and recover from at least one failure without human help.
• Pause for human approval before every irreversible action.
• End with a report that can be read and acted on in under 2 minutes.
• Use at least 4 of the 6 TrueForge core capabilities, with Tool Approval as compulsory.
• Improve on repeat incidents through memory.
Non-Goals
• Connecting to real production infrastructure. All data is synthetic.
• Fully autonomous remediation with no human in the loop.
• Replacing on-call engineers or incident management platforms.
• A general Q&A chatbot over logs. The agent must act, not just answer.
• Paid tools or keys in Round 1.
4. Users and Personas
Persona
Need
How the agent helps
On-call engineer
Find the cause fast at 3 a.m. and avoid making it worse
Delivers ranked causes, a proposed fix and a one-page report
Engineering lead
Confidence that risky actions are controlled
Every irreversible action needs an explicit approval
Incident reviewer
Understand what happened afterwards
Report and memory record evidence, decision and outcome
5. User Stories
1.  As an on-call engineer, I want the agent to investigate an alert automatically so that I start from a diagnosis, not a blank screen.
2.  As an on-call engineer, I want to see evidence, confidence and blast radius before approving a fix so that I can decide quickly and safely.
3.  As an engineering lead, I want no rollback, restart or config change to happen without approval so that production is protected.
4.  As an on-call engineer, I want the agent to verify recovery after a fix and try the next likely cause if it fails so that I am not left guessing.
5.  As an incident reviewer, I want a report of the cause, action and outcome so that the team can learn from it.
6.  As a team, we want repeat incidents to be resolved faster so that experience accumulates.
6. Scope
In scope
• Alert-triggered investigation across logs, metrics and deploy history (synthetic).
• Three synthetic incident types: bad deploy, database connection leak, memory leak.
• Ranked root-cause analysis with confidence.
• Fix proposal with blast radius, human approval, action, and post-fix verification.
• Final one-page report and memory write.
Out of scope
• Real cloud accounts, real paging systems and real customer data.
• Multi-tenant access control and production deployment.
• Automated postmortem authoring beyond the final report.
7. End-to-End Workflow
1.  Trigger: a synthetic alert fires (for example, checkout API error rate at 18%).
2.  Plan: the orchestrator reads the alert, checks memory for similar incidents and splits the investigation.
3.  Investigate in parallel: log analyst, metrics analyst and deploy analyst each return structured findings.
4.  Analyze in sandbox: scripts parse large logs and detect anomalies, so only patterns and counts reach the model.
5.  Rank causes: the orchestrator merges findings into ranked candidate causes with confidence.
6.  Plan the fix: the remediation planner proposes a fix and its blast radius.
7.  Approval pause: a human approves, edits or rejects.
8.  Act and verify: on approval, apply the fix, then re-check metrics to confirm recovery.
9.  Report and remember: write the final report and save the incident signature and outcome to memory.
8. Functional Requirements
ID
Requirement
Priority
FR-1
The agent starts from an alert input and records the alert details.
Must
FR-2
The orchestrator creates an investigation plan and assigns work to sub-agents.
Must
FR-3
Each sub-agent returns a structured result (findings, evidence, confidence) to the orchestrator.
Must
FR-4
Large logs are processed by sandboxed scripts; only summaries enter the model context.
Must
FR-5
The orchestrator outputs at least two ranked candidate causes with confidence and evidence.
Must
FR-6
The remediation planner proposes a fix with its expected effect and blast radius.
Must
FR-7
The agent pauses for human approval before any rollback, restart, scale-down or config change.
Must (compulsory)
FR-8
The approval card shows evidence, chosen cause, confidence, exact action and blast radius, with Approve, Edit and Reject options.
Must
FR-9
After an approved action, the agent re-checks metrics and confirms or denies recovery.
Must
FR-10
If verification fails, the agent re-plans with the next candidate cause.
Must
FR-11
If the approval is rejected, the agent takes no action and escalates with a full summary.
Must
FR-12
If a tool fails or times out, the agent falls back, lowers stated confidence and records the failure.
Must
FR-13
The agent produces a one-page final report readable in under 2 minutes.
Must
FR-14
The agent stores incident signatures and the fixes that worked, and uses them on later runs.
Should
FR-15
The agent uses custom runbook Skills (SKILL.md) per incident type.
Should
FR-16
The agent shows its steps and tool results so a reviewer can follow what it did.
Should
9. Agent Architecture
Agent
Role
Tools
Hands back
Orchestrator
Plans, delegates, merges findings, ranks causes, runs the approval pause and the report
Memory, sub-agents
Ranked causes, final report
Log analyst
Finds error patterns in large logs
Log tool, sandbox
Patterns with timestamps and counts
Metrics analyst
Detects anomalies and their start time
Metrics tool
Anomalies and onset time
Deploy analyst
Checks recent deploys and config changes
Deploy history tool
Suspect changes with timing
Remediation planner
Proposes fixes and blast radius
Runbook Skills
Ranked fix options
If time is short, merge the deploy analyst into the metrics analyst and build four agents.
10. TrueForge Capability Requirements
The submission uses five of the six capabilities. Each must state where it is used and why the agent fails without it.
Capability
Where it is used
Why the agent fails without it
Tool Approval (compulsory)
Before rollback, restart, scale-down or config change
The agent could take down production on a wrong diagnosis
Sub-Agents
Parallel log, metrics and deploy investigation, plus fix planning
A single agent is slower and mixes unrelated evidence
Memory
Stores incident signatures and effective fixes; read at the start of each run
Every incident starts from zero, so repeats are no faster
Context Engineering
Compaction and large tool results for logs and metric tables
Raw logs overflow the context and hide the signal
Sandboxed Code Execution
Python scripts parse logs and check that a proposed fix matches the observed pattern
The model could miscount or act on an unverified guess
MCP Tools and Skills are used as the integration layer (logs, metrics, deploy history, notifier, and runbook Skills) and can be counted as a sixth capability if declared.
11. Irreversible Actions and Approval Spec
Irreversible actions
• Rolling back a deployment
• Restarting a service
• Scaling a service down
• Changing configuration
Where the agent pauses
After the remediation planner proposes the fix and before the action is applied. Read-only investigation steps never need approval.
Approval card contents
• Alert summary and top candidate causes with confidence
• Evidence for the chosen cause (log patterns, metric onset, suspect deploy)
• The exact action to be taken and the target service
• Blast radius (what else may be affected) and how to undo it
• Buttons: Approve, Edit, Reject
12. Failure Handling
Failure
Agent behavior
Metrics tool times out
Retry once, fall back to logs only, lower confidence and flag it in the report
Top hypothesis is wrong (verification fails)
Re-plan with the next candidate cause and seek approval again
Approval is rejected
Take no action, escalate to a human with a full summary and record the reason
Logs are too large
Summarize through sandbox scripts instead of loading raw text
Conflicting evidence
Show both explanations, present ranked candidates and avoid a single overconfident claim
13. Data Requirements
• All data is synthetic. No real logs, customer data or credentials.
• Build datasets for three incidents: a bad deploy, a database connection leak and a memory leak.
• Each incident has: an alert, application logs with realistic noise, metric time series, and a deploy history.
• Include at least one repeat incident to demonstrate memory.
• Include one injected failure (a tool timeout) to demonstrate recovery.
• API keys are never committed. Use environment variables and a .gitignore.
14. Final Report Specification
One page, readable in under 2 minutes:
1.  Incident summary and severity
2.  Timeline (alert, investigation, decision, action, recovery)
3.  Ranked causes with evidence and confidence
4.  Action taken, who approved it and the outcome of verification
5.  What failed or degraded during the run, and how the agent handled it
6.  Follow-up recommendations
15. Non-Functional Requirements
• Safety: no irreversible action without explicit approval, with no exceptions.
• Explainability: every conclusion links to evidence.
• Reliability: failure of one tool never halts the whole investigation.
• Cost: runs on free tiers or open-source models.
• Privacy: synthetic data only.
• Performance target (proposed): diagnosis and approval card ready within a few minutes on the synthetic incidents.
16. Declarations
• Models: to be chosen from free-tier or open-source options. Rationale: cost and privacy, using a faster model for log summarizing and a stronger model for ranking causes if available.
• Tools: MCP servers for logs, metrics, deploy history and a notifier, plus custom runbook Skills (SKILL.md) per incident type.
• Interface: TrueForge chat UI for the first version, with the approval card shown in the conversation. The SDK or embeddable UI is optional.
17. Success Metrics (proposed targets)
Metric
Target
Correct root cause appears in the top two candidates
3 of 3 synthetic incidents
Irreversible actions executed without approval
0
Failure drills recovered correctly
3 of 3
Time for a reader to act on the final report
Under 2 minutes
Repeat incident diagnosed faster than first run
Demonstrated in the demo
18. Risks and Mitigations
Risk
Mitigation
Weak or trivial synthetic data makes the demo unconvincing
Build realistic datasets first, with noise and ambiguity
Sub-agents look decorative
Give each its own tools and a structured output
Approval looks like a rubber stamp
Show evidence, confidence, exact action and blast radius
Overbuilding
Ship one thin end-to-end path before adding anything else
Deck and Agent Card disagree
Write the Agent Card first and build the deck from it
Demo fails live
Rehearse and keep a recorded fallback
19. Milestones
1.  Generate synthetic logs, metrics and deploy history for three incidents.
2.  Build the log analyst with sandbox scripts.
3.  Add the metrics and deploy analysts.
4.  Add the orchestrator ranking and the approval pause.
5.  Add post-fix verification and the re-plan loop.
6.  Add memory and a repeat-incident demo.
7.  Rehearse the failure drills.
8.  Write the Agent Card, then the deck, then record the demo (Prototype only).
20. Deliverables Checklist
• Pitch deck PDF: max 10 slides, max 10 MB, official template
• Agent Card PDF: one page, official template, named AgentCard_<TeamName>.pdf
• Prototype only: demo video (max 3 minutes, one live approval and the final report) and a GitHub repo
• Synthetic or anonymized data only, with no committed keys
21. Open Questions
• Blueprint or Prototype tier?
• Which model(s) will the team use, and for which tasks?
• Final team name and agent name?
• Four or five agents (merge the deploy analyst or not)?
22. Differentiators (Addendum)
Many teams will pick Incident Response, so this project is built around three differentiators, with a fourth if time allows.
ID
Differentiator
Requirement
Priority
D-1
Hypothesis elimination
The agent lists 3 to 4 candidate causes, then uses sandbox scripts to confirm or rule out each one. The report shows eliminated causes with the evidence that ruled them out.
Must
D-2
Memory of human decisions
Memory stores past incidents and also what the approver approved, edited or rejected. On a repeat incident the agent proposes the fix the human previously preferred. The demo shows the first run and the repeat run side by side.
Must
D-3
Relatable domain story
The demo scenario is a synthetic university registration portal failing during peak registration, so the problem is instantly familiar to the audience. The architecture does not change.
Must
D-4
Evaluation scoreboard
The agent runs against 8 to 10 labeled synthetic incidents and reports top-2 cause accuracy, unapproved actions (target 0) and failures recovered.
Could (cut first if time is short)
Optional extension: risk-tiered approvals. Read-only steps run freely, a restart needs one approval, and a rollback or config change shows a dry-run result and an undo plan before approval.
23. Sandbox Verification Check
The sandbox is used for two checks, so that no conclusion rests on the model's reading alone:
1.  Onset check: a script computes when error rates first exceeded the normal range and compares it to the timestamp of the suspect deploy or config change. A candidate cause is only kept if the onset falls within a set window of that change (proposed: 5 minutes).
2.  Pattern check: a script counts the dominant error signature in the logs and confirms that the proposed fix targets that signature (for example, connection-pool errors map to a pool or restart fix, not to a rollback).
Candidates that fail either check are marked as eliminated and listed in the report with the numbers that ruled them out.
24. Worked Scenario (synthetic)
All names, times and numbers below are invented for the demo.
Setting: a university registration portal at the opening of course registration.
1.  Alert: at 09:02 the alert "registration-api error rate 21% (normal below 1%)" fires.
2.  Plan: the orchestrator checks memory and finds no close match, then dispatches the log, metrics and deploy analysts.
3.  Findings:
    ◦ Log analyst: 3,400 "connection pool exhausted" errors since 09:00, plus a smaller group of timeouts to the payments service.
    ◦ Metrics analyst: database connections climbed to the limit at 09:00, while CPU stayed normal.
    ◦ Deploy analyst: a config change at 08:58 reduced the connection pool size from 50 to 10.
4.  Hypotheses and elimination:
    ◦ H1, pool size reduced by the 08:58 config change: onset within 2 minutes of the change, so kept (confidence high).
    ◦ H2, bad code deploy: no code deploy in the last 24 hours, so eliminated.
    ◦ H3, traffic spike: traffic rose but stayed within capacity and errors began at the config change, so eliminated.
    ◦ H4, payments service outage: timeouts are a downstream effect, appearing after pool exhaustion, so eliminated.
5.  Fix proposed: revert the config change (pool size back to 50). Blast radius: a brief reconnect on the registration service only. Undo: reapply the previous config.
6.  Approval pause: the card shows the evidence, the eliminated causes, the exact action and the blast radius. The approver edits the plan to "revert config and restart during a low-traffic minute" and approves.
7.  Act and verify: after the action, the agent re-checks metrics. Error rate falls from 21% to below 1% within a few minutes, so recovery is confirmed.
8.  Report and memory: the report is written, and memory stores the signature (pool exhaustion after config change), the fix that worked and the approver's edit.
9.  Repeat run (demo): a similar incident later is matched from memory. The agent checks the config change first, proposes the edited fix the human preferred, and reaches the approval card faster.
Injected failure for the demo: during step 3 the metrics tool times out. The agent retries once, continues on logs and deploy history, lowers the stated confidence, and flags the gap in the report.
25. Rubric Mapping
Rubric criterion
Where this PRD addresses it
Agent design depth (30)
Sections 9, 10, 22 (hypothesis elimination, memory of decisions) and 23
Problem and agent fit (20)
Sections 2, 7 and 24
Safety and failure design (20)
Sections 11, 12 and 24
Architecture and feasibility (15)
Sections 9, 16, 19 and 22 (D-4 is cut first)
Report and UX (10)
Sections 11 and 14
Clarity (5)
Single set of facts shared by the deck and the Agent Card