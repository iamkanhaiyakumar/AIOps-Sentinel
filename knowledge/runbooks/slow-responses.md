# Slow responses
Requests succeed but take much longer than usual, and neither the processor, the memory nor the database explains it.

## Symptoms
- Logs at level warning say that work exceeded its time budget.
- The duration is far above normal, while cpu_ms, database_ms and memory_mb stay low.
- Users report that pages load slowly or time out.

## What to check
1. Compare duration_ms with cpu_ms and database_ms in the latest logs. If most of the time is in neither, the service was waiting.
2. Open the trace of one slow request and look for the longest span.
3. Check whether one service or all of them are slow. If all are slow, suspect the host or the network.

## Likely causes
- Waiting for a lock, a queue or a slow dependency.
- Too few workers for the number of requests.
- Retries that hide a failing dependency.

## Remediation
In the sandbox, choose Restore service for the affected service. It ends the simulated fault and changes nothing else. In a real system, first shed load or add workers, and then remove the cause of the waiting.

## Verify the recovery
Healthy work takes about 124 ms in Payments, 62 ms in Authentication and 83 ms in Users. The alert closes by itself after the first healthy log.
