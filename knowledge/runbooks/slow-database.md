# Slow database
The service waits for its database. Most of the time of a request is spent on queries.

## Symptoms
- database_ms is more than half of duration_ms.
- Several services that share the database become slow together.
- Connections in the pool run out.

## What to check
1. Compare database_ms with duration_ms in the logs.
2. List the longest running queries and the locks they wait for.
3. Look at the plan of the slow query. A scan of a large table suggests a missing index.
4. Check disk space and the number of connections.

## Likely causes
- A missing index or outdated statistics.
- A long transaction that holds locks.
- A query that returns far too many rows.

## Remediation
In the sandbox, choose Restore service. In a real system, end the blocking transaction after asking its owner. Add an index without locking the table. Never delete data to make a query faster.

## Verify the recovery
database_ms falls below half of the duration, and no query waits for a lock.
