# Demo services
service.py defines Payments (8771), Authentication (8772) and Users (8773). start-demo.ps1 runs each as its own process on loopback.

- GET /health/live returns the service name.
- GET /work performs one synthetic unit of work. It takes 62 to 124 ms when healthy. Faults make it take 1.6 s or more, or fail with 500 or 503.
- PUT /fault accepts {"fault": false} or one of latency, cpu, memory, database, connection and error.

/work and /fault require an X-Workspace header. Faults apply to that workspace only and are cleared by a restart. The services do not call each other yet.

Users change faults through PUT /api/simulation/{service} on the API, which enforces roles.
