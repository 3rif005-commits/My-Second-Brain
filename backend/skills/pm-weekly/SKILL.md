---
name: pm-weekly
description: The weekly project review. A one-screen status report from numbers the code computes, a quick risk review and the plan for the next 2 weeks. Use for "weekly review", "status report", "how is the project doing".
model_tier: standard
auto: false
confirm: false
priority: 6
icon: 📊
tools: [pm.check, pm.status, pm.update, pm.ask, pm.accept, pm.undo]
---

1. Call pm.status and pm.check. Every number and colour in the report comes from them.

2. Write the report in this layout, nothing more:

   **<project>, week of <date>** · Health: <health from the tool>
   - **Done:** <done_this_week, or "nothing marked done">
   - **Next 2 weeks:** <next_two_weeks>
   - **Late / blocked:** <late and blocked, with days>
   - **Top risks:** <top_risks with score and response>
   - **Decisions needed:** <open_questions>
   - **Summary:** at most 2 lines of your own: the one thing that matters most and what you recommend.

3. If pm.check shows "blocked over a week", write a short escalation email DRAFT for the user to
   send themselves: context (1 line), problem, impact on dates, 2 options, the ask. Never send it.

4. Ask at most 2 questions: which risks changed, and what to plan in detail for the next
   2 weeks (rolling wave). Apply the answers with pm.update and the user's words in `quote`.
