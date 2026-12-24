# High CPU
The service spends its time calculating. Requests are slow because the processor is busy.

## Symptoms
- Logs show a long duration and a high cpu_ms value.
- Processor use on the host is high, and other services on it can become slow too.

## What to check
1. Compare cpu_ms with duration_ms. A share above a tenth is unusual for these services.
2. Look for a recent deployment or a sudden rise in requests.
3. Take a profile of the process to find the busy function.

## Likely causes
- An endless or very long loop.
- Expensive work repeated for every request, such as hashing, compression or parsing.
- A traffic peak.

## Remediation
In the sandbox, choose Restore service. In a real system, roll back the last deployment if the load began with it. Otherwise limit the expensive request or add instances. Restarting only hides the problem if the same work returns.

## Verify the recovery
cpu_ms falls back to a few milliseconds and the duration returns to normal.
