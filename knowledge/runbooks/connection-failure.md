# Connection failure
The service cannot reach something it depends on. Requests fail quickly with status 503.

## Symptoms
- Logs at level error say that the connection to a dependency failed.
- The error field names the kind, such as ConnectionRefusedError or TimeoutError.
- Requests end with status 503 Service Unavailable.

## What to check
1. Read the error field. Refused means that nothing listens on the port. A timeout suggests a firewall, the network or an overloaded host.
2. Check that the dependency is running and that its address and port are right.
3. Check whether a password, certificate or DNS name changed or expired.

## Likely causes
- The dependency stopped or is restarting.
- A wrong address after a configuration change.
- A firewall rule or an expired certificate.

## Remediation
In the sandbox, choose Restore service. In a real system, start the dependency again or undo the configuration change. Retry with growing pauses, so that a recovering dependency is not flooded.

## Verify the recovery
New requests succeed with status 200 and no further connection errors are logged.
