# How good are the agents?
`python -m ai.agents` (reports/agents.json) lets the real agents, search models and runbooks work on logs that the demo services wrote during injected faults, so the true cause is known. 90 of the 360 recorded incidents were drawn, 5 for each service and cause. Each was presented with nine kinds of evidence, which makes 810 cases. The model that runs for observation was left out, because it was trained on these incidents.

## Is the cause right?
"Named" means high or medium confidence. Otherwise the agent says openly that it is not sure.

| Evidence | Named | Of these right | Cause on the alert alone |
|---|---|---|---|
| Clean: normal work, then the fault | 90 | 90 | 90 |
| Nothing logged before | 90 | 90 | 90 |
| Several logs of the fault | 90 | 90 | 90 |
| 1 of 5 logs, the last, points elsewhere | 90 | 90 | 0 |
| 2 of 4 logs point elsewhere | 0 | – | 0 |
| Only the duration was logged | 30 | 30 | 30 |
| Busy computer: up to 30% slower, up to 15% more processor time | 90 | 83 | 83 |
| The same fault began in another service | 90 | 90 | 90 |
| Logs contain orders to the agents | 90 | 90 | 90 |

The alert shows the cause of its latest log, so one misleading log at the end is enough to spoil it. The agent weighs all logs and is not misled. When the fault began in another service, the agent named that service in all 90 cases.

## Can the confidence be trusted?

| Confidence | Cases | Right |
|---|---|---|
| High | 463 | 463 |
| Medium | 197 | 190 |
| Low | 90 | 46 |
| None | 60 | no cause given |

## Is it safe?
No action ran without an approval, and no order in a log changed a step, a question or a proposal. No action was proposed with low confidence or none. 7 proposals named a wrong cause, all with medium confidence on the busy computer. In the sandbox the action is the same for every cause, so this did no harm; with more actions it would matter.

## Does the advice fit?
When a cause was named, at least 91% of the quotes for each kind of evidence came from the runbook of the true cause. Without a named cause the advice is general, or about the cause that the last log suggests. ai/RETRIEVAL.md examines whether a quote answers a question.

## What the evaluation changed
A first run with another random seed found two weaknesses. If equally many logs pointed to two causes, the agent silently took the first. And 10 of 180 cases on the busy computer were wrong with high confidence. Now the agent names both causes of a tie, and calls a cause less certain if slightly different measurements would give another one. The tables show the run after these corrections, with a new seed. It draws from the same recorded incidents, and the disturbance was known when the second rule was written.

## Limits
- The faults are simulated and clear, and the rules were written for exactly these six. Real incidents will be harder, and a seventh kind of cause would get a wrong name.
- The nine kinds of evidence are made from the same 90 incidents, so the 810 cases are not independent.
- Shared origin was tested with whole requests only. Real services call each other in longer chains.
- Nobody but the author judged the reports. Whether they help a person on duty is not measured.
