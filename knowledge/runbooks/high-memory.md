# High memory
A service holds much more memory than usual. If nothing is done, the operating system can stop the process.

## Symptoms
- Logs show memory_mb above zero, for example 64, together with a long duration.
- The process grows steadily, or is killed and starts again.
- Messages about running out of memory appear.

## What to check
1. Check memory_mb in the logs of the affected service.
2. See whether memory grows with the number of requests or with time. Growth with time suggests a leak.
3. Look for unusually large requests or results.

## Likely causes
- A leak: objects that are kept although nobody needs them.
- A cache without a limit.
- Loading a whole file or result set at once.

## Remediation
In the sandbox, choose Restore service. In a real system, a restart buys time after a leak, but take a memory dump first or the evidence is lost. Then set limits for caches and read large data in parts.

## Verify the recovery
memory_mb is zero again in new logs and the size of the process stays level for an hour.
