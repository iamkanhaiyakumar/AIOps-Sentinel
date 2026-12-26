# Operating AIOps Sentinel
What to do when the monitoring itself has a problem.

## Logs are missing from the dashboard
With Kafka in use, a separate log worker stores the logs. If it is stopped, logs wait in Kafka and are not lost for 24 hours. Start it with start-worker.ps1. Without Kafka, check that the demo services and the API share the same ingestion token.

## Storing older logs again
Run start-worker.ps1 with the option -ReplaySince and a time. Logs that are stored already are not added twice. Logs older than 15 minutes raise no alerts.

## The dashboard says that storage is unavailable
The API cannot reach PostgreSQL. Start the database, and the API recovers by itself. Until then it answers with status 503.

## No metrics in Grafana
Prometheus and Grafana run only when the infrastructure is started with the option -Monitoring. Prometheus reads the Collector every 10 seconds.

## Changing the model
List the versions with python -m ai.release list and select one with use, or go back with rollback. Restart the API and the log worker afterwards. The model only observes; rules decide.
