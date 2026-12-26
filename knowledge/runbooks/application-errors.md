# Application errors
The code of the service fails with an exception. Requests end with status 500.

## Symptoms
- Logs at level error report an unhandled error while processing work.
- The error field names the exception, for example ValueError.
- Requests end with status 500 Internal Server Error, usually faster than normal.

## What to check
1. Find the first error of this kind and note its time.
2. Compare that time with the last deployment.
3. Follow the trace id of a failed request to its logs, and read the traceback.
4. Check whether all requests fail or only those with certain input.

## Likely causes
- A defect in new code.
- Input that nobody expected.
- Data that does not fit the new version.

## Remediation
In the sandbox, choose Restore service. In a real system, roll back the deployment if the errors began with it. Otherwise reject the harmful input until the defect is fixed, and add a test for it.

## Verify the recovery
Requests succeed again and the error does not return with the input that caused it.
