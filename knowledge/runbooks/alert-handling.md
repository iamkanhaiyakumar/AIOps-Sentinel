# Working with alerts and incidents
How the team handles an alert from the first look to the end.

## First steps
1. Acknowledge the alert, so that others see that someone is working on it.
2. Read the likely cause and open the runbook with that name.
3. Read the logs of the service around the time of the alert. The suggested cause can be wrong.

## Using an investigation
Start an investigation at the alert. Agents collect facts from the logs, name the likely root cause and may propose an action. Read what speaks against the cause before you approve. Nothing is changed without an approval, and a change that does not help is undone.

## When to call for help
Ask a second person after 15 minutes without a clear cause, or at once if several services fail together or data may be lost. Say what you see, what you tried and what you think.

## Who may do what
Viewers can read alerts, logs and documents. Operators and administrators can acknowledge and close alerts, simulate and restore faults, and add documents. Only administrators manage members and delete documents.

## Closing an alert
An alert closes by itself when the service logs healthy work again. Close it by hand only if the service was retired or the alert was wrong. If the problem continues, the next log opens a new alert.

## After the incident
Write down what happened, when it was noticed, what helped and what should change. Describe the system, not the mistakes of a person.
